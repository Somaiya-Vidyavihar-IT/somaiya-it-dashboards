"""The dashboard terminal's sessions on the switches, and the limits that end them.

Each session is an admin login on a production switch, and a switch allows only a few. So every session
ends, for one reason (the first one given), and its ending closes the SSH session and the TCP connection.

Threads of a session:
- `_run` logs in, then reads the switch's output into `_out`. It stops reading while MAX_WAITING bytes wait.
- `_write` sends typing and window sizes. It is separate because a write in paramiko can block (TCP stuck,
  key exchange): then only this thread waits, never a request.
- Requests call attach / events / type / alive / resize / end. The manager's thread calls check().

Locks:
- `Session._changed` (a Condition) protects everything in the session. It is never held while talking to the
  switch, writing the audit log or calling the manager.
- `Manager._lock` protects the list of sessions, `Manager._audit_lock` the lines written to the audit log.
  No thread takes one of these three locks while it holds another.

Why nothing waits for ever: every wait on `_changed` has a time limit or ends when the session ends, and
check() ends every session sooner or later. close_all() waits for other threads' closings with a time limit. A thread that is blocked on the switch is released when the
ending closes the TCP connection.

What is typed, what the switch prints and the password are never logged.
"""
import codecs
import hashlib
import logging
import secrets
import threading
import time
from socket import create_connection

from . import termlogin

log = logging.getLogger("netmon.terminal")

MAX_SESSIONS = 3  # for all users together
IDLE_SECONDS, IDLE_WARN_SECONDS = 300, 240  # without typing
LOGIN_SECONDS = 60  # connecting and logging in together
SILENT_SECONDS = 150  # without a sign of life from the browser
UNREAD_SECONDS = 30  # the browser never asked for the output
CHECK_SECONDS = 5
KEEP_SECONDS = 60  # an ended session can still be read
CONNECT_SECONDS = 5  # per IP
# Bytes of output that a session holds for the browser. After that it stops reading; paramiko then takes up to
# about 2 MB more (its receive window) before the switch has to wait.
MAX_WAITING = 256 * 1024
PIECE = 32 * 1024  # most output in one answer of events()
CHANNEL_SECONDS = 1.0  # one read or write on the channel
TYPE_WAIT = 2.0  # most that type() waits for the switch to take the text
CLOSE_SECONDS = 3.0  # most that closing the SSH session may take before its TCP connection is closed
STOP_SECONDS = 5.0  # most that close_all() waits for sessions that other threads are closing

MESSAGES = {
    "user": "Disconnected.",
    "idle": "Closed after 5 minutes without typing.",
    "signed-out": "Your Google sign-in ended. Connect with Google again, then reconnect.",
    "browser-gone": "The browser stopped answering.",
    "no-answer": "No answer from {ip} on SSH.",
    "refused": "The saved login no longer works on this switch. Use Refresh switch, then try again.",
    "expired": "The password for this account has expired on this switch, and the switch insists on a new one.",
    "login-slow": "The switch did not finish the login. Try again.",
    "switch": "The switch closed the session.",
    "restart": "The campus server restarted.",
    "failed": "The switch refused the session. It may have too many logins open. Try again later.",
}
EXPIRED_NOTE = "The password for this account has expired on this switch. The switch let us in."


class Refused(Exception):
    """A request that is not carried out: the HTTP status, a message for the user, and whether the same
    request may simply be sent again."""

    def __init__(self, status, message, retry=False):
        super().__init__(message)
        self.status, self.retry = status, retry


def _login_failure(exc):
    """The end reason for what open_shell raised. Imports are late: netmiko must not slow the API start."""
    from netmiko.exceptions import ReadTimeout
    from paramiko import AuthenticationException

    from .sx import PasswordExpired
    if isinstance(exc, AuthenticationException):
        # paramiko also reports a switch that does not answer the login in time this way
        return "login-slow" if "Authentication timeout" in str(exc) else "refused"
    if isinstance(exc, PasswordExpired):
        return "expired"
    if isinstance(exc, ReadTimeout):
        return "login-slow"
    if isinstance(exc, termlogin.LoginClosed):
        return "switch"
    return "failed"


def _close_connection(sock):
    try:
        sock.close()
    except OSError:
        pass


def _close(shell, sock):
    """Close the SSH session and then its TCP connection. shell.close() writes to the switch, which can
    block: after CLOSE_SECONDS the connection is closed under it, and that releases it."""
    if shell is not None:
        cut = threading.Timer(CLOSE_SECONDS, _close_connection, (sock,))
        cut.daemon = True
        try:
            cut.start()
        except RuntimeError:  # no thread to be had: close the connection first, then nothing can block
            _close_connection(sock)
        try:
            shell.close()
        except Exception:
            pass
        cut.cancel()
    if sock is not None:
        _close_connection(sock)


class Session:
    """One terminal. Made by Manager.open()."""

    def __init__(self, manager, sid, email, ip, user, expires):
        self._manager, self._clock = manager, manager.clock
        self.sid, self.email, self.ip, self.user = sid, email, ip, user  # ip: the switch's main IP
        self.ended, self.ended_at = False, None
        self._changed = threading.Condition()
        self.freed = threading.Event()  # closed, and the terminal-close line is written
        self._started = self._seen = self._typed = self._clock()
        self._expires = expires
        self._attached = self._open = self._warned = False
        self._sock = self._shell = None
        # to the browser: state and warnings first, then the output, then the end
        self._events, self._out, self._end = [self._state("connecting", ip)], bytearray(), None
        self._decoder = codecs.getincrementaldecoder("utf-8")("replace")
        # to the switch
        self._size = None  # (cols, rows) still to be sent
        self._seq = 0  # the last typing that the switch took completely
        self._last = (0, None)  # the newest number in use (_seq or _seq + 1) and the hash of its text
        self._unsent = None  # what is left of number _seq + 1
        self._sending = False  # the writer is trying to send it

    def _state(self, state, ip, note=""):
        return {"t": "state", "state": state, "user": self.user, "ip": ip, "note": note}

    # --- requests ---

    @property
    def waiting(self):
        """Bytes of output that wait for events()."""
        return len(self._out)

    def attach(self):
        """Claim the output. One reader only."""
        with self._changed:
            if self._attached:
                raise Refused(409, "This terminal is already shown in another window.")
            self._attached = True

    def events(self, timeout):
        """The next events, or [] when there are none within `timeout` seconds. The last one ever is "end";
        after it, [] at once."""
        deadline = time.monotonic() + timeout
        with self._changed:
            while True:
                if self._events:
                    got, self._events = self._events, []
                    return got
                if self._out:
                    text = self._decoder.decode(bytes(self._out[:PIECE]))
                    del self._out[:PIECE]
                    self._changed.notify_all()  # there is room again: read on
                    if text:
                        return [{"t": "out", "d": text}]
                    continue  # only a part of a character
                if self._end:
                    rest = self._decoder.decode(b"", final=True)
                    got = ([{"t": "out", "d": rest}] if rest else []) + [self._end]
                    self._end = None
                    return got
                left = deadline - time.monotonic()
                if self.ended or left <= 0:
                    return []
                self._changed.wait(left)

    def type(self, seq, data):
        """Send what the user typed. Numbers count up from 1. The last request may be repeated (same number and
        text): it is not typed twice. When the switch does not take all of it in time, Refused 409: repeat the
        request, and only the part that the switch did not take yet is sent."""
        data = data.encode("utf-8", "ignore")  # "ignore": half of a surrogate pair
        digest = hashlib.sha256(data).digest()  # to recognise a repeat without keeping the text
        with self._changed:
            self._seen = self._clock()
            if self.ended:
                raise Refused(409, self._message)
            if not self._open:
                raise Refused(409, "The terminal is still connecting.")
            if seq == self._seq + 1 and self._last[0] == self._seq:
                self._last, self._unsent = (seq, digest), data
            elif (seq, digest) != self._last:
                raise Refused(409, "Typing was sent out of order. Reconnect.")
            if seq > self._seq and not self._sending:
                self._sending = True
                self._changed.notify_all()
            self._changed.wait_for(lambda: self._seq >= seq or self.ended or not self._sending, TYPE_WAIT)
            if self._seq >= seq:
                return
            if self.ended:
                raise Refused(409, self._message)
            raise Refused(409, "The switch is not taking input right now.", retry=True)

    def alive(self, expires):
        """The browser is still there. `expires`: when its Google sign-in ends (epoch seconds)."""
        with self._changed:
            self._seen = self._clock()
            self._expires = max(self._expires, expires)

    def resize(self, cols, rows):
        with self._changed:
            self._seen = self._clock()
            self._size = (cols, rows)
            self._changed.notify_all()

    def end(self, reason):
        """End the session for a reason in MESSAGES; only the first call counts. When that call returns, the
        connection to the switch is closed (a login that was still running stops by that) and the line is in
        the audit log. A later call returns at once, perhaps before that: `freed` tells when it is done."""
        with self._changed:
            freed = self._mark_ended(reason)
        self._free(freed)

    # --- limits ---

    def check(self, now, wall):
        """Apply the limits. now and wall: the manager's two clocks."""
        with self._changed:
            reason, freed = None, None
            if wall >= self._expires:
                reason = "signed-out"
            elif not self._open and now - self._started >= LOGIN_SECONDS:
                reason = "login-slow"
            elif now - self._seen >= SILENT_SECONDS or (
                    not self._attached and now - self._started >= UNREAD_SECONDS):
                reason = "browser-gone"
            elif self._open and now - self._typed >= IDLE_SECONDS:
                reason = "idle"
            elif self._open and now - self._typed >= IDLE_WARN_SECONDS and not self._warned and not self.ended:
                self._warned = True
                self._events.append({"t": "warn", "reason": "idle"})
                self._changed.notify_all()
            if reason:
                freed = self._mark_ended(reason)
        self._free(freed)

    # --- the ending ---

    def _mark_ended(self, reason):
        """(Holding _changed.) Returns what _free() has to close, or None when the session had ended already."""
        message = MESSAGES[reason].format(ip=self.ip)
        if self.ended:
            return None
        self.ended_at, self._message = self._clock(), message
        self.ended = True  # last: the manager reads it without this lock
        self._end = {"t": "end", "reason": reason, "message": message}
        self._unsent = None
        shell, self._shell = self._shell, None
        self._changed.notify_all()
        line = (f"terminal-close ip={self.ip} by={self.email} session={self.sid[:6]} reason={reason} "
                f"seconds={int(self.ended_at - self._started)}")
        return shell, self._sock, line

    def _free(self, freed):
        """(Without the lock: this talks to the switch.)"""
        if freed is None:
            return
        shell, sock, line = freed
        _close(shell, sock)
        try:
            self._manager.audit(line)
        except Exception as exc:
            log.error("could not write to the audit log (%s): %s", exc.__class__.__name__, line)
        self.freed.set()

    # --- the session's own threads ---

    def start(self, ips, platform, password, cols, rows):
        try:
            threading.Thread(target=self._run, args=(ips, platform, password, cols, rows), daemon=True,
                             name=f"terminal-{self.sid[:6]}").start()
        except RuntimeError:  # can't start new thread
            log.error("terminal %s: no thread for the login", self.sid[:6])
            self.end("failed")

    def _run(self, ips, platform, password, cols, rows):
        try:
            shell = self._login(ips, platform, password, cols, rows)
            if shell is None:
                return
            shell.channel.settimeout(CHANNEL_SECONDS)
            threading.Thread(target=self._write, args=(shell,), daemon=True,
                             name=f"terminal-{self.sid[:6]}-write").start()
            self._read(shell.channel)
        except Exception as exc:
            # the class only: the text can hold what the switch printed
            log.error("terminal %s stopped: %s", self.sid[:6], exc.__class__.__name__)
            self.end("failed")

    def _login(self, ips, platform, password, cols, rows):
        """The open Shell, or None when the session has ended."""
        ip, sock = self._connect(ips)
        if sock is None:
            return None
        try:
            shell = self._manager.open_shell(ip, platform, self.user, password, self._manager.cfg, cols, rows, sock)
        except Exception as exc:
            # After a cancel this is the result of our own closing: end() keeps the first reason.
            reason = _login_failure(exc)
            if reason == "failed" and not self.ended:
                log.warning("terminal %s: login to %s failed: %s", self.sid[:6], ip, exc.__class__.__name__)
            self.end(reason)
            return None
        with self._changed:
            if not self.ended:
                self._shell, self._open = shell, True
                self._typed = self._clock()
                self._events.append(self._state("open", ip, EXPIRED_NOTE if shell.expired else ""))
                self._changed.notify_all()
                return shell
        _close(shell, sock)  # ended just as the login finished: nobody else knows this shell
        return None

    def _connect(self, ips):
        """(ip, socket) of the first IP that answers, or (None, None) when the session has ended."""
        port = self._manager.cfg["collector"].get("ssh_port", 22)
        for ip in ips:
            if self.ended:
                return None, None
            try:
                sock = self._manager.connect((ip, port), timeout=CONNECT_SECONDS)
            except OSError:
                continue
            with self._changed:
                if not self.ended:
                    self._sock = sock  # from here the ending closes it
                    return ip, sock
            _close_connection(sock)
            return None, None
        self.end("no-answer")
        return None, None

    def _read(self, channel):
        while True:
            with self._changed:
                self._changed.wait_for(lambda: self.ended or len(self._out) < MAX_WAITING)
                if self.ended:
                    return
                room = MAX_WAITING - len(self._out)
            try:
                data = channel.recv(min(room, PIECE))
            except TimeoutError:
                continue
            except Exception:
                data = b""
            if not data:
                self.end("switch")
                return
            with self._changed:
                if self.ended:
                    return
                self._out += data
                self._changed.notify_all()

    def _write(self, shell):
        while True:
            with self._changed:
                self._changed.wait_for(lambda: self.ended or self._size or self._sending)
                if self.ended:
                    return
                size, self._size = self._size, None
                sending, data = self._sending, self._unsent
            if size:
                try:
                    shell.resize(*size)
                except Exception:
                    pass  # the size is a nicety; a dead connection shows up in _read
            if not sending:
                continue
            typed = bool(data)
            try:
                while data:
                    taken = shell.channel.send(data)
                    if not taken:
                        raise EOFError
                    data = data[taken:]
            except TimeoutError:
                pass  # the switch is not reading; type() is told, and may try again
            except Exception:
                self.end("switch")
                return
            with self._changed:
                if self.ended:
                    return
                self._sending = False
                if data:
                    self._unsent = data
                else:
                    self._unsent = None
                    self._seq += 1
                    if typed:
                        self._typed, self._warned = self._clock(), False
                self._changed.notify_all()


class Manager:
    """All terminals of the server. `clock` runs the limits, `wall` is compared with the sign-in's expiry."""

    def __init__(self, cfg, store, open_shell=termlogin.open_shell, clock=time.monotonic, wall=time.time,
                 connect=create_connection):
        self.cfg, self.store, self.open_shell = cfg, store, open_shell
        self.clock, self.wall, self.connect = clock, wall, connect
        self._sessions, self._lock, self._audit_lock = {}, threading.Lock(), threading.Lock()
        self._stopped = threading.Event()

    def open(self, email, client, row, ips, login_set, login, platform, cols, rows, expires):
        """Start a terminal and return its id at once; the login goes on in its own thread.

        row: the switch in the dashboard data ("ip", "hostname"). ips: the addresses to try, in order; the
        caller has checked them. login: (user name, password) of the set named login_set."""
        user, password = login
        sid = secrets.token_hex(16)
        session = Session(self, sid, email, row["ip"], user, expires)
        with self._lock:
            if self._stopped.is_set():
                raise Refused(503, "The campus server is restarting. Try again in a minute.")
            if sum(not s.ended for s in self._sessions.values()) >= MAX_SESSIONS:
                raise Refused(409, f"{MAX_SESSIONS} terminals are already open. Close one first.")
            self._sessions[sid] = session
        # The name comes from the switch: it must not break or forge a line of the log.
        name = "".join(c if c.isprintable() else " " for c in str(row.get("hostname") or ""))[:100].replace('"', "'")
        try:
            self.audit(f'terminal-open ip={row["ip"]} switch="{name}" set={login_set} by={email} from={client} '
                       f"session={sid[:6]}")
        except BaseException:  # no admin login without a trace
            with self._lock:
                self._sessions.pop(sid, None)
            raise
        session.start(list(ips), platform, password, cols, rows)
        return sid

    def get(self, sid, email):
        with self._lock:
            session = self._sessions.get(sid)
        if session is None or session.email != email or self._old(session):
            raise Refused(404, "This terminal is not open any more.")
        return session

    def _old(self, session):
        return session.ended and self.clock() - session.ended_at >= KEEP_SECONDS

    def check(self):
        """Apply every limit to every session, and forget the ones that ended a while ago."""
        with self._lock:
            self._sessions = {sid: s for sid, s in self._sessions.items() if not self._old(s)}
            sessions = [s for s in self._sessions.values() if not s.ended]
        for session in sessions:
            try:
                session.check(self.clock(), self.wall())
            except Exception as exc:
                log.error("terminal %s: limits not checked: %s", session.sid[:6], exc.__class__.__name__)

    def start(self):
        """Call check() every CHECK_SECONDS, until close_all()."""
        threading.Thread(target=self._watch, daemon=True, name="terminal-limits").start()

    def _watch(self):
        while not self._stopped.wait(CHECK_SECONDS):
            try:
                self.check()
            except Exception as exc:
                log.error("terminal limits not checked: %s", exc.__class__.__name__)

    def close_all(self, reason):
        """The server stops: end every session and open no new one. Also waits, up to STOP_SECONDS, for
        sessions that other threads are closing, so that their lines reach the audit log."""
        with self._lock:
            self._stopped.set()
            sessions = list(self._sessions.values())
        for session in sessions:
            session.end(reason)
        deadline = time.monotonic() + STOP_SECONDS
        for session in sessions:
            if not session.freed.wait(max(0, deadline - time.monotonic())):
                log.error("terminal %s: still closing while the server stops", session.sid[:6])

    def audit(self, line):
        with self._audit_lock:
            self.store.audit(line)
