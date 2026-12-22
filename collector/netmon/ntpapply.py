"""`netmon ntp-set --apply`, one switch: `apply_one` takes it through every step and stops safely when anything is not
as expected. This module CHANGES production switches with an admin account (the written exception to the "show
commands only" rule). A switch must never be left locked out, saved half-done, or saved with somebody else's changes.

What may be sent: the read commands of ntpset (SAMPLE_COMMANDS, clock.COMMANDS, ping to our servers), the lines of
ntpcmd.plan() (each checked by ntpcmd.allowed() first), the constants below (`configure terminal`, `end`, the answer to
the save question), `passwords aging <the switch's old value>` to put aging back before the clock was touched, and in
hold what a person types (HeldSession.send).

Steps (design 2026-12-17-netmon-ntp-tool.md section 5; procedure v1.5 sections 3, 4 and 9):
 1. Read. Login check: the `#` prompt, privilege level 15 (or not shown), no password question. Then the clock and
    NTP state, password aging (SG / CBS / C1300), time ranges, running and saved configuration (Catalyst: the archive
    differences), and a ping to each server. Skipped, with the reason, when anything is not known or not fine;
    "Already done" when the main server is configured and synced and nothing is unsaved. `stop` set before the first
    change: Skipped. A switch already in the journal (an earlier run) is Skipped before any login. `shown` (the lines
    the person approved) differs from the plan made now: Skipped "Plan changed since it was shown".
 2. Aging off, and save (SG / CBS / C1300 with aging on only): `passwords aging 0`; read back 0; the running
    configuration differs from step 1 only by that; save, answer the question; the saved configuration has
    aging off (saved_aging_off). Any failure: `passwords aging <before>` back, not saved again, Skipped. No clock line was sent.
    Except: the save was answered but the saved copy does not show it: aging is NOT put back (the saved copy
    may have it off), "Needs a person", session held, journal kept. The same when the save answer was sent and, after a
    lost session, the check finds a change: "Aging off may already be saved".
 3. NTP: the plan's lines in configuration mode; read back: our servers, the time zone and (1.x) the SNTP client
    lines are shown, old servers gone. A refused line or a missing setting: undo.
 4. Wait: every 30 s for up to 20 minutes, ntpread.synced twice in a row. Otherwise undo.
 5. New login: a second connection with the same login, 3 tries 10 s apart; `#`, level 15, no password question.
    Otherwise "Needs a person": the first session is kept open in Outcome.held. Nothing is saved, nothing undone.
    HeldSession.finish_run() runs steps 6 and 7 after HeldSession.retry_login() worked.
 6. Save: the running configuration differs from step 1 only by our lines (else "Works, not saved"); compared in
    order, so a line moved to another port or changed inside one counts; this check runs again before every save
    attempt (after a dropped session too). Ours = exactly the plan's lines (the time zone by meaning); only the old
    server lines we sent `no` for and the old time zone may go. The saved configuration is read too and compared in
    the same way with step 1's (only our own aging save may differ): a difference means someone saved meanwhile,
    "Works, not saved". Save, answer the question; the saved configuration shows our servers and time zone (else
    "Works, not saved"). A save answered, then a lost session and a change: "Needs a person", may already be saved.
 7. Done.
 Undo (after steps 3 and 4): leave configuration mode, the plan's undo lines, then the time lines must read back as in
 step 1 (aging aside). "Undone"; a refused undo line or other time lines: "Needs a person" (session held). Nothing is
 saved. Password aging stays off: it is never put back once a clock line was sent.
 A dropped session: one new login (at most MAX_NEW_LOGINS per switch), then a read is repeated and configuration
 continues at the first line the switch did not acknowledge. No new login: Skipped before any change, else
 "Needs a person" with no session left (held is None).
 A session is closed without netmiko's cleanup (which presses Enter): a question that may be waiting is never answered.

Journal and lock: state/ntp-journal.json holds {ip: {"step", "since", "by"}}. It is written before each step that
changes or may have changed the switch (aging, ntp, wait, new login, save, undo) and removed at Done, Already done,
Skipped and Undone; it stays at "Needs a person" and "Works, not saved", so later runs leave that switch alone.
Several apply_one calls run at once (threads of one process; ntp.lock keeps other processes out): every
read-modify-write of the journal holds one module lock, _JOURNAL_LOCK, so no call loses another's entry. A journal
that exists but cannot be read is never overwritten: the switch is skipped before any change.

No password and no configuration text is put in Outcome or the journal. `log(ip, kind, text)` gets every line sent
("sent"), every answer ("answer") and notes ("note"); the caller cleans and stores them (ntpclean).
"""
import difflib
import logging
import os
import re
import threading
import time
from collections import Counter
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone

from . import clock, devices, ntpcmd, ntpread, ntpset
from .store import Store
from .sx import PasswordExpired

DONE, ALREADY, SKIPPED, UNDONE, NOT_SAVED, PERSON = ("Done", "Already done", "Skipped", "Undone", "Works, not saved",
                                                     "Needs a person")
CONF_T, END = "configure terminal", "end"
ENTER = "\n"
SAVE_QUESTION = {"cisco_s300": re.compile(r"overwrite file \[startup-config\].*\(Y/N\)", re.I | re.S),
                 "cisco_ios": re.compile(r"destination filename \[startup-config\]\?", re.I)}
SAVE_ANSWER = {"cisco_s300": "Y", "cisco_ios": ENTER}
REFUSED_RE = re.compile(r"^\s*%|invalid input|unrecognized command|incomplete command|ambiguous command|bad parameter value"
                        r"|wrong number of parameters", re.I | re.M)
ARCHIVE = "show archive config differences nvram:startup-config system:running-config"
WAIT_SECONDS, POLL_SECONDS, GOOD_IN_A_ROW = 20 * 60, 30, 2
LOGIN_TRIES, LOGIN_GAP_SECONDS = 3, 10
MAX_NEW_LOGINS = 3  # after dropped sessions, per switch
KEEPALIVE_SECONDS = 240  # a held session reads the clock this often (ASSUMPTION: exec-timeout 10 minutes on IOS and SG/CBS)
# the last line of an answer that asks for a secret: typed answers to it are logged as "(hidden)"
PASSWORD_QUESTION_RE = re.compile(r"(?:password|passwd|secret|key)(?:.*[:?])?\s*$", re.I)
STOPPED = "Stopped before any change"
EXPIRED = "Password expired"
AUTH_WORDS = {"authenticate", "authentication-key", "trusted-key"}
SG1_SHOWN = ("clock source sntp", "sntp unicast client enable", "sntp unicast client poll")
SERVER_RE = re.compile(r"(?:sntp|ntp) server (\S+)(?: .*)?")
GONE_RE = re.compile(r"no sntp server (\S+)")  # 2.x-4.x shows this for each factory server that was removed
ZONE_RE = re.compile(r'clock timezone ("[^"]*"|\S+) ([+-]?)(\d{1,2})(?: (?:minutes )?(\d{1,2}))?')
CERT_RE = re.compile(r"crypto pki certificate chain\b", re.I)
NOISE_RE = re.compile(r"Building configuration\.\.\.|Current configuration : \d+ bytes|ntp clock-period \d+", re.I)
KEPT_RE = re.compile(r"passwords aging \d+|ntp clock-period \d+|ntp update-calendar")  # not compared after an undo
JOURNAL = ("state", "ntp-journal.json")
_JOURNAL_LOCK = threading.Lock()
assert ARCHIVE in ntpset.SHOWS


@dataclass
class Outcome:
    result: str
    detail: str = ""
    aging_before: object = None  # days, 0 = off, None = not read or not an SG / CBS / C1300
    servers_before: list = field(default_factory=list)
    clock_before: object = None  # offsetSec at the start
    held: object = None  # HeldSession, for "Needs a person" when a session is open


class _Dropped(Exception):
    """The session ended (or timed out) in the middle of a line."""


class _Lost(Exception):
    """A dropped session and no new login."""


class _JournalError(Exception):
    pass


class HoldError(Exception):
    """HeldSession.finish_run cannot run; the message says why."""


def _utc_now():
    return datetime.now(timezone.utc)


CONFIG_NAME_MIN = 16  # IOS shortens the hostname in configuration mode (to 20 characters); SG may too


def _prompt_re(prompt):
    """The pattern of the exec prompt, also in configuration mode, where a long hostname may be shortened: there the
    first 16 characters at least (all of a shorter name) come before "(config...)"."""
    base = re.sub(r"\([^)]*\)$", "", prompt.strip().rstrip("#>").strip())
    mode = r"\([\w-]{1,20}\)"
    if len(base) <= CONFIG_NAME_MIN:
        return re.escape(base) + rf"(?:{mode})?[#>]"
    rest = base[CONFIG_NAME_MIN:]
    shortened = "".join(f"(?:{re.escape(c)}" for c in rest) + ")?" * len(rest)  # any first part of the rest
    return rf"(?:{re.escape(base)}(?:{mode})?|{re.escape(base[:CONFIG_NAME_MIN])}{shortened}{mode})[#>]"


def _server_host(line):
    m = SERVER_RE.fullmatch(line.strip())
    return m.group(1) if m and m.group(1) != "default" else None


def _zone(line):
    m = ZONE_RE.fullmatch(line.strip())
    if not m:
        return None
    hours = int(m.group(3)) * (-1 if m.group(2) == "-" else 1)
    return m.group(1).strip('"').strip().lower(), hours, int(m.group(4) or 0)


def _uses_auth(running):
    for line in running.splitlines():
        words = set(line.lower().split())
        if words & AUTH_WORDS and words & {"ntp", "sntp"}:
            return True
    return False


def _rejected(text):
    return not (text or "").strip() or bool(devices.REJECTED.search("\n".join(text.splitlines()[:3])))


def _compare_lines(text):
    """The configuration lines that count: no '!' lines, no Catalyst headers or clock-period, no certificate blocks."""
    out, in_cert = [], False
    for raw in (text or "").splitlines():
        line = raw.rstrip()
        if in_cert and (raw[:1].isspace() or line.strip() == "quit"):
            continue
        in_cert = False
        if CERT_RE.match(line):
            in_cert = True
            continue
        if not line.strip() or line.strip().startswith("!") or NOISE_RE.fullmatch(line.strip()):
            continue
        out.append(line)
    return out


def _lines(n):
    return f"{n} unexpected line{'s' if n != 1 else ''}"


def _close(conn):
    """Close the SSH transport without netmiko's cleanup(): that presses Enter (check_config_mode) and types `exit`,
    which would answer a question that may be waiting (on IOS, Enter at "[confirm]" means yes). Closing the transport
    ends the session on the switch without typing anything."""
    try:
        close = getattr(conn, "paramiko_cleanup", None)
        (close if callable(close) else conn.disconnect)()
    except Exception:
        pass
    # the rest of netmiko's disconnect(), none of which types anything: the session log and the SecretsFilter (it
    # holds the password) that each connection adds to netmiko's logger
    try:
        if getattr(conn, "session_log", None):
            conn.session_log.close()
    except Exception:
        pass
    secrets = getattr(conn, "_secrets_filter", None)
    if secrets is not None:
        logging.getLogger("netmiko").removeFilter(secrets)


def apply_one(device, login, cfg, stop, log, *, connect=devices._connect, sleep=time.sleep, now=_utc_now, by="", shown=None):
    """One switch, every step (see the module text). Never raises; returns an Outcome.

    device: ip, platform, version (the dashboard's text). login: (user, password) or None. stop: threading.Event,
    honoured only before the first change. log(ip, kind, text). connect / sleep / now (aware UTC): for tests.
    by: who runs it, for the journal. shown: {"aging", "set", "save"}, the lines shown to the person and approved;
    when the plan made at step 1 differs, the switch is skipped before any change (None: not compared)."""
    return _Switch(device, login, cfg, log, connect, sleep, now, by, shown).go(stop)


class _Switch:
    def __init__(self, device, login, cfg, log, connect, sleep, now, by, shown=None):
        self.ip, self.platform, self.version = device["ip"], device["platform"], device.get("version") or ""
        self.login, self.cfg, self._log = login, cfg, log
        self.connect, self.sleep, self.now, self.by = connect, sleep, now, by
        self.servers = list(cfg["ntp"]["servers"])
        self.timeout = cfg["collector"]["command_timeout"]
        self.store = Store(cfg["collector"]["data_dir"])
        self.conn = self.prompt_re = None
        self.in_config = self.changed = self.aging_done = self.wrote = False
        self.new_logins, self.step, self.notes = 0, "read", []
        self.plan, self.old_hosts, self.start_running, self.start_startup, self.shown = None, [], "", "", shown
        self.gone_before = []  # factory servers already removed at step 1
        self.out = Outcome(SKIPPED)

    # ----- records -----
    def log(self, kind, text):
        try:
            self._log(self.ip, kind, text)
        except Exception:
            pass  # a broken log must not leave a switch half-done

    def _journal_data(self):
        """The whole journal; the caller holds _JOURNAL_LOCK. _JournalError when the file exists and cannot be read."""
        data = self.store.read(*JOURNAL)
        if data is None and os.path.exists(self.store.path(*JOURNAL)) or data is not None and not isinstance(data, dict):
            raise _JournalError("The NTP journal file cannot be read")
        return data or {}

    def journal_entry(self):
        with _JOURNAL_LOCK:
            return self._journal_data().get(self.ip)

    def journal(self, step):
        """Write (step) or remove (None) this switch's entry, under the module lock. Only an entry this call wrote is removed."""
        with _JOURNAL_LOCK:
            data = self._journal_data()
            if step is None:
                if not self.wrote or self.ip not in data:
                    return
                data.pop(self.ip)
            else:
                data[self.ip] = {"step": step, "since": self.now().strftime("%Y-%m-%dT%H:%M:%SZ"), "by": self.by}
                self.wrote = True
            self.store.write(data, *JOURNAL)

    def begin(self, step):
        self.step = step
        self.journal(step)

    def finish(self, result, detail="", hold=False):
        if self.notes and result in (DONE, UNDONE, NOT_SAVED, PERSON):
            detail = ". ".join([detail] + self.notes if detail else self.notes)
        if result in (DONE, ALREADY, SKIPPED, UNDONE):
            try:
                self.journal(None)
            except Exception as exc:
                self.log("note", f"The journal entry could not be removed: {devices._short_error(exc)}")
        self.out.held = None
        if hold and self.conn is not None:
            self.out.held = HeldSession(self)
        else:
            if hold:
                detail += " No session is open."
            self.drop()
        self.out.result, self.out.detail = result, detail
        return self.out

    # ----- the session -----
    def open_session(self):
        """(conn, prompt pattern, problem). problem is "" for a login that reached # with level 15, no password question."""
        user, password = self.login
        try:
            conn = self.connect(self.platform, self.ip, user, password, self.cfg)
        except Exception as exc:
            return None, None, EXPIRED if isinstance(exc, PasswordExpired) else f"Login failed: {devices._short_error(exc)}"
        problem, prompt_re = "", None
        try:
            if getattr(conn, "password_expired", False) is True:
                problem = EXPIRED
            else:
                prompt = (conn.find_prompt() or "").strip()
                if not prompt.endswith("#"):
                    problem = "No admin rights: the login does not reach the # prompt"
                else:
                    prompt_re = _prompt_re(prompt)
                    self.log("sent", "show privilege")
                    answer = conn.send_command("show privilege", expect_string=prompt_re, read_timeout=self.timeout)
                    self.log("answer", answer)
                    level = ntpset.LEVEL_RE.search(answer or "")
                    if level and level.group(1) != "15":
                        problem = f"No admin rights: privilege level {level.group(1)}, not 15"
        except Exception as exc:
            problem = f"Login failed: {devices._short_error(exc)}"
        if problem:
            _close(conn)
            return None, None, problem
        return conn, prompt_re, ""

    def drop(self):
        if self.conn is not None:
            _close(self.conn)
        self.conn, self.in_config = None, False

    def new_login(self):
        """After a dropped session. _Lost when there is none."""
        self.drop()
        if self.new_logins >= MAX_NEW_LOGINS:
            raise _Lost("the session was lost too often")
        self.new_logins += 1
        conn, prompt_re, problem = self.open_session()
        if problem:
            raise _Lost(problem)
        self.conn, self.prompt_re = conn, prompt_re
        self.log("note", "New login after the session was lost")

    def send(self, line, timing=False):
        """One line on the open session, logged; its answer. _Dropped when the session is gone or does not answer."""
        if self.conn is None:
            raise _Dropped("no session")
        self.log("sent", "(Enter)" if line == ENTER else line)
        try:
            if timing:  # the save question is not a prompt: read until the switch is quiet
                answer = self.conn.send_command_timing(line, strip_prompt=False, read_timeout=self.timeout)
            else:
                answer = self.conn.send_command(line, expect_string=self.prompt_re, read_timeout=self.timeout)
        except Exception as exc:
            self.log("note", f"Session lost: {devices._short_error(exc)}")
            self.drop()
            raise _Dropped(str(exc)) from exc
        answer = answer if isinstance(answer, str) else ""
        self.log("answer", answer)
        return answer

    def on_conn(self, fn):
        """fn(connection) for netmiko's own reads; _Dropped when the session is gone."""
        try:
            return fn(self.conn)
        except Exception as exc:
            self.log("note", f"Session lost: {devices._short_error(exc)}")
            self.drop()
            raise _Dropped(str(exc)) from exc

    def read(self, cmd):
        """A read command; repeated after a new login when the session drops."""
        if not ntpset.allowed(cmd, self.servers):
            raise ValueError(f"not a read command of ntp-set: {cmd!r}")
        while True:
            try:
                return self.send(cmd)
            except _Dropped:
                self.new_login()

    def leave(self):
        if self.in_config:
            self.in_config = False
            try:
                self.send(END)
            except _Dropped:
                pass  # a new session starts outside configuration mode

    def configure(self, lines, check, keep_going=False):
        """configure terminal, the lines, end. Returns the refused lines (a line that fails `check` is not sent and
        counts as refused). Without keep_going it stops at the first. After a drop: new login, configuration mode again,
        and the first line without an answer is sent again; acknowledged lines are not."""
        refused, i = [], 0
        while True:
            try:
                if not self.in_config:
                    if REFUSED_RE.search(self.send(CONF_T)):
                        return [CONF_T]
                    self.in_config = True
                while i < len(lines):
                    line = lines[i]
                    if not check(line):
                        self.log("note", f"Not sent, not an allowed line: {line}")
                        refused.append(line)
                    elif REFUSED_RE.search(self.send(line)):
                        refused.append(line)
                    i += 1
                    if refused and not keep_going:
                        break
                self.leave()
                return refused
            except _Dropped:
                self.new_login()

    def allowed(self, line):
        return ntpcmd.allowed(line, self.servers, self.old_hosts + self.gone_before)

    def ends_with_prompt(self, text):
        return bool(re.search(self.prompt_re + r"\s*$", text or ""))

    def save(self, confirm, aging_only=False):
        """(status, info). Before every attempt (again after a dropped session) the running configuration is compared with
        step 1's: ("unexpected", count) and nothing is saved. For the final save (not aging_only), while no save answer
        was sent, the saved configuration is compared with step 1's too: ("saved changed", count), nothing saved.
        Then the save command and the answer to its known question:
        ("may be saved", count) when the check fails again after a save answer was sent (a question or a drop after it);
        ("not answered", why) when an unknown question came and nothing was ever answered; ("not confirmed", why) when
        confirm(saved configuration) is false; ("saved", "")."""
        command, answered = self.plan.save[0], False
        while True:
            n = self.unexpected(self.read("show running-config"), aging_only)
            if n:  # after an answered save the switch may have saved already: that is not "nothing saved"
                return ("may be saved" if answered else "unexpected"), n
            if not aging_only and not answered:  # someone else saved meanwhile: our save would take their lines along
                n = self.saved_changed(self.read("show startup-config"))
                if n:
                    return "saved changed", n
            try:
                answer = self.send(command, timing=True)
                if SAVE_QUESTION[self.platform].search(answer):
                    answered = True
                    answer = self.send(SAVE_ANSWER[self.platform], timing=True)
                    if not self.ends_with_prompt(answer):
                        self.log("note", "Waiting for the prompt after the save")
                        self.log("answer", self.on_conn(lambda c: c.read_until_pattern(pattern=self.prompt_re, read_timeout=self.timeout)))
                elif not self.ends_with_prompt(answer):
                    self.log("note", "Unexpected answer to the save command: nothing typed, session closed")
                    self.drop()  # closing the transport cancels a question nobody knows
                    return ("not confirmed" if answered else "not answered"), "the switch asked an unexpected question"
                self.on_conn(lambda c: c.find_prompt())  # takes up anything printed after the prompt
                break
            except _Dropped:
                self.new_login()
        if confirm(self.read("show startup-config")):
            return "saved", ""
        return "not confirmed", "the saved configuration does not show the change"

    # ----- reading -----
    def read_clock(self):
        """clock.COMMANDS as devices.read_clock_ntp reads them: (record, (synced, why))."""
        answers, at = {}, None
        for key, cmd in clock.COMMANDS[self.platform]:
            if self.platform == "cisco_s300" and key == "servers" and not clock.wants_config(answers.get("status")):
                continue
            before = self.now()
            text = clock.drop_keys(self.read(cmd))
            if key == "clock":
                at = before + (self.now() - before) / 2
            answers[key] = None if devices.REJECTED.search("\n".join(text.splitlines()[:3])) else text
        record = clock.build_record(self.platform, answers, at or self.now())
        return record, ntpread.synced(self.platform, answers.get("status"), answers.get("servers"), self.servers, record, self.now())

    def read_all(self):
        facts = {}
        facts["record"], facts["synced"] = self.read_clock()
        if self.platform == "cisco_s300":
            facts["aging"] = self.read("show passwords configuration")
        for key, cmd in (("ranges", "show time-range"), ("running", "show running-config"), ("startup", "show startup-config")):
            facts[key] = self.read(cmd)
        facts["archive"] = self.read(ARCHIVE) if self.platform == "cisco_ios" else None
        facts["pings"] = [self.read(f"ping {s}") for s in self.servers]
        return facts

    def judge(self, f):
        """Step 1's verdict: an Outcome for a switch that is left alone, or None to go on."""
        record, running, out = f["record"], f["running"], self.out
        out.servers_before = [s["host"] for s in record.get("servers") or []]
        out.clock_before = record.get("offsetSec")
        if self.platform == "cisco_s300":
            out.aging_before = ntpread.aging(f["aging"])
        if record.get("ntp") == "unknown" or out.clock_before is None:
            return self.finish(SKIPPED, "Could not read the clock and NTP state")
        if _rejected(running):
            return self.finish(SKIPPED, "Could not read the running configuration")
        lines = ntpread.time_lines(running)
        if self.platform == "cisco_s300" and out.aging_before is None:
            return self.finish(SKIPPED, "Could not read the password aging setting")
        unsaved = ntpread.unsaved(self.platform, running, f["startup"], f["archive"])
        if unsaved is None:
            return self.finish(SKIPPED, "Could not compare the running and the saved configuration")
        if unsaved:
            return self.finish(SKIPPED, "Has unsaved changes: someone must look first")
        if self.servers[0] in [_server_host(line) for line in lines] and f["synced"][0]:
            return self.finish(ALREADY)
        ranges = ntpread.has_time_ranges(self.platform, f["ranges"])
        if ranges is None:
            return self.finish(SKIPPED, "Could not read the time ranges")
        if ranges:
            return self.finish(SKIPPED, "Uses time ranges: by hand")
        if _uses_auth(running):
            return self.finish(SKIPPED, "Uses NTP authentication: by hand")
        try:
            ntpcmd.plan(self.platform, self.version, [], self.servers)
        except ValueError:
            return self.finish(SKIPPED, "Unusual firmware text")
        try:
            self.plan = ntpcmd.plan(self.platform, self.version, lines, self.servers)
        except ValueError:
            return self.finish(SKIPPED, "Unusual NTP settings: by hand")
        if self.shown is not None and self.shown != {"aging": list(self.plan.aging), "set": list(self.plan.set),
                                                     "save": list(self.plan.save)}:
            return self.finish(SKIPPED, "Plan changed since it was shown")
        main = ntpread.ping_ok(f["pings"][0])
        if main is False:
            return self.finish(SKIPPED, f"The switch does not reach the main NTP server {self.servers[0]} (no ping reply)")
        if main is None:
            return self.finish(SKIPPED, f"The ping to the main NTP server {self.servers[0]} was not recognised")
        for server, text in zip(self.servers[1:], f["pings"][1:]):
            if ntpread.ping_ok(text) is not True:
                self.notes.append(f"Backup NTP server {server} did not answer a ping")
                self.log("note", self.notes[-1])
        self.start_running, self.start_startup = running, f["startup"]
        self.old_hosts = [h for h in (_server_host(line) for line in lines) if h]
        self.gone_before = [m.group(1) for m in map(GONE_RE.fullmatch, lines) if m]
        return None

    # ----- the steps -----
    def go(self, stop):
        try:
            if self.journal_entry() is not None:  # a person has to finish it first; its entry is not touched
                return self.finish(SKIPPED, "Unfinished from an earlier run")
        except _JournalError as exc:
            return self.finish(SKIPPED, f"{exc}: nothing was changed")
        if stop.is_set():
            return self.finish(SKIPPED, STOPPED)
        if not self.login:
            return self.finish(SKIPPED, "No saved login")
        conn, prompt_re, problem = self.open_session()
        if problem:
            return self.finish(SKIPPED, "Password already expired" if problem == EXPIRED else problem)
        self.conn, self.prompt_re = conn, prompt_re
        return self.guard(lambda: self.steps(stop))

    def guard(self, run):
        """run() with the endings for a lost session, a journal fault and a fault in this code."""
        try:
            return run()
        except _Lost as exc:
            if not self.changed:
                return self.finish(SKIPPED, f"Session lost while reading, and the new login failed: {exc}")
            return self.finish(PERSON, f"Session lost at the step '{self.step}', and the new login failed: {exc}.", hold=True)
        except _JournalError as exc:
            if not self.changed:
                return self.finish(SKIPPED, f"{exc}: nothing was changed")
            return self.finish(PERSON, f"{exc} at the step '{self.step}'.", hold=True)
        except Exception as exc:  # a fault in this code: never leave a changed switch without a person
            self.log("note", f"Stopped by an error: {devices._short_error(exc)}")
            if not self.changed:
                return self.finish(SKIPPED, f"Could not read: {devices._short_error(exc)}")
            return self.finish(PERSON, f"Stopped by an error at the step '{self.step}': {devices._short_error(exc)}.", hold=True)

    def steps(self, stop):
        done = self.judge(self.read_all())
        if done:
            return done
        if stop.is_set():
            return self.finish(SKIPPED, STOPPED)
        if self.platform == "cisco_s300" and self.out.aging_before:
            done = self.aging_off()
            if done:
                return done
        return self.set_ntp() or self.wait() or self.second_login() or self.final_save()

    def aging_off(self):
        self.begin("aging")
        self.changed = True
        refused = self.configure(self.plan.aging, self.allowed)
        if refused:
            return self.aging_back(f"Password aging line refused: {refused[0]}")
        if ntpread.aging(self.read("show passwords configuration")) != 0:
            return self.aging_back("Password aging still on after the command")
        status, info = self.save(self.saved_aging_off, aging_only=True)
        if status == "unexpected":
            return self.aging_back(f"{_lines(info)} in the running configuration before the aging save")
        if status == "may be saved":
            return self.finish(PERSON, f"Aging off may already be saved: the save was answered, then the session was lost "
                                       f"and {_lines(info)} came into the running configuration. Password aging was not put "
                                       "back; the clock was not touched.", hold=True)
        if status == "not answered":
            return self.aging_back(f"Aging save not done: {info}")
        if status == "not confirmed":  # it may be saved: putting aging back could leave the saved copy different
            return self.finish(PERSON, f"Aging off may not be saved: {info}. Password aging was not put back; the clock was "
                                       "not touched.", hold=True)
        self.aging_done = True
        return None

    def saved_aging_off(self, startup):
        """The saved copy has aging off: it shows our line or, where off is the default and the switch shows no line for it
        (CBS350 3.2 and later, C1300), it is step 1's saved copy without the old aging line and with nothing else changed."""
        lines, before = _compare_lines(startup), _compare_lines(self.start_startup)
        if ntpcmd.AGING_OFF in lines:
            return True
        without = [line for line in before if not ntpcmd.AGING_OLD_RE.fullmatch(line)]
        return without != before and lines == without

    def aging_back(self, why):
        """Before any clock line: aging as it was, in the running configuration only. Skipped."""
        line = f"passwords aging {self.out.aging_before}"
        if self.configure([line], lambda l: l == line and bool(ntpcmd.AGING_OLD_RE.fullmatch(l))):
            return self.finish(PERSON, f"{why}. Putting password aging back was refused too.", hold=True)
        return self.finish(SKIPPED, f"{why}. Password aging put back to {self.out.aging_before} days (not saved again); "
                                    "the clock was not touched")

    def set_ntp(self):
        self.begin("ntp")
        self.changed = True
        refused = self.configure(self.plan.set, self.allowed)
        if refused:
            return self.undo(f"Line refused: {refused[0]}")
        missing = self.missing(self.read("show running-config"))
        if missing:
            return self.undo(f"Not shown after it was sent: {missing}")
        return None

    def missing(self, running):
        """What our NTP lines should show and the running configuration does not ("" = all there)."""
        lines = ntpread.time_lines(running)
        if sorted(h for h in (_server_host(line) for line in lines) if h) != sorted(self.servers):
            return "the NTP servers"
        ours = [_zone(line) for line in self.plan.set if _zone(line)]
        if [_zone(line) for line in lines if _zone(line)] != ours[-1:]:
            return "the time zone"
        sg1 = self.platform == "cisco_s300" and "no sntp server" not in self.plan.set
        if sg1 and not all(line in lines for line in SG1_SHOWN):
            return "the SNTP client settings"
        if "no clock dhcp timezone" in self.plan.set and "clock dhcp timezone" in lines:
            return "the time zone"
        return ""

    def wait(self):
        self.begin("wait")
        started, good, why = self.now(), 0, "no answer yet"
        while True:
            self.sleep(POLL_SECONDS)
            _, (ok, reason) = self.read_clock()
            good = good + 1 if ok else 0
            if good >= GOOD_IN_A_ROW:
                return None
            why = reason if not ok else "only one good answer in a row"
            if (self.now() - started).total_seconds() >= WAIT_SECONDS:
                return self.undo(f"Not synchronised within 20 minutes: {why}")

    def undo(self, why):
        self.begin("undo")
        self.leave()
        refused = self.configure(self.plan.undo, self.allowed, keep_going=True)
        aging = " Password aging stays off." if self.aging_done else ""
        if refused:
            return self.finish(PERSON, f"{why}. Undo line refused: {refused[0]}; nothing was saved.{aging}", hold=True)
        if self.time_counter(self.read("show running-config")) != self.time_counter(self.start_running):
            return self.finish(PERSON, f"{why}. After the undo the time settings differ from the start; nothing was saved.{aging}",
                               hold=True)
        return self.finish(UNDONE, why + "." * bool(aging) + aging)

    @staticmethod
    def time_counter(running):
        out = Counter()
        for line in ntpread.time_lines(running):
            if not KEPT_RE.fullmatch(line):
                out[_zone(line) or line] += 1
        return out

    def second_login(self):
        self.begin("new login")
        problem = ""
        for attempt in range(LOGIN_TRIES):
            if attempt:
                self.sleep(LOGIN_GAP_SECONDS)
            problem = self.try_login()
            if not problem:
                return None
        return self.finish(PERSON, f"The new login after the clock change failed {LOGIN_TRIES} times ({problem}). The first "
                                   "session is kept open; nothing was saved and nothing undone.", hold=True)

    def try_login(self):
        """One separate login with the same account; the first session stays open. "" = fine."""
        conn, _, problem = self.open_session()
        if conn is not None:
            _close(conn)
        self.log("note", f"New login: {problem or 'works'}")
        return problem

    def final_save(self):
        self.begin("save")
        status, info = self.save(self.saved_ours)
        if status == "unexpected":
            return self.finish(NOT_SAVED, f"{_lines(info)} in the running configuration: not saved")
        if status == "saved changed":
            return self.finish(NOT_SAVED, "The saved configuration changed during the change")
        if status == "may be saved":
            return self.finish(PERSON, f"The configuration may already be saved: the save was answered, then the session was "
                                       f"lost and {_lines(info)} came into the running configuration. Not saved again.",
                               hold=True)
        if status != "saved":
            return self.finish(NOT_SAVED, f"Save not confirmed: {info}")
        return self.finish(DONE)

    def saved_ours(self, startup):
        lines = [line.strip() for line in startup.splitlines()]
        hosts = {_server_host(line) for line in lines}
        zone = [_zone(line) for line in self.plan.set if _zone(line)][-1]
        return all(s in hosts for s in self.servers) and zone in {_zone(line) for line in lines}

    # ----- comparing configurations -----
    def unexpected(self, running, aging_only=False):
        """How many lines of the running configuration differ from step 1's and are not ours. The texts are compared in
        order, so a line moved to another place (another port) or changed inside a section counts twice: removed there,
        added here. Only our own top-level lines may be inserted or deleted."""
        start, now = _compare_lines(self.start_running), _compare_lines(running)
        ours = [_zone(l) for l in self.plan.set if _zone(l)]
        zone_shown = any(not l[:1].isspace() and _zone(l) is not None and _zone(l) in ours for l in now)
        n = 0
        for op, a1, a2, b1, b2 in difflib.SequenceMatcher(None, start, now, autojunk=False).get_opcodes():
            if op != "equal":
                n += sum(not self.expected_removed(line, aging_only, zone_shown) for line in start[a1:a2])
                n += sum(not self.expected_added(line, aging_only) for line in now[b1:b2])
        return n

    def saved_changed(self, startup):
        """How many lines of the saved configuration differ from step 1's, compared in order as unexpected() does. Only
        our own aging save may be there: `passwords aging 0` in place of the old aging line."""
        start, now = _compare_lines(self.start_startup), _compare_lines(startup)
        n = 0
        for op, a1, a2, b1, b2 in difflib.SequenceMatcher(None, start, now, autojunk=False).get_opcodes():
            if op != "equal":
                n += sum(not (self.aging_done and bool(ntpcmd.AGING_OLD_RE.fullmatch(line))) for line in start[a1:a2])
                n += sum(not (self.aging_done and line == ntpcmd.AGING_OFF) for line in now[b1:b2])
        return n

    def expected_added(self, line, aging_only):
        if line[:1].isspace():  # inside a section (a port, a VLAN): never ours
            return False
        if line == ntpcmd.AGING_OFF:
            return aging_only or self.aging_done
        if aging_only:
            return False
        if line in self.plan.set:  # exactly a line we sent
            return True
        gone = GONE_RE.fullmatch(line)  # our `no sntp server`, as the switch shows it: one line per hidden factory server
        if gone:
            return "no sntp server" in self.plan.set and gone.group(1) in self.out.servers_before and gone.group(1) not in self.old_hosts
        ours = [_zone(l) for l in self.plan.set if _zone(l)]  # the switch may show our time zone in its own form
        return _zone(line) is not None and _zone(line) in ours

    def expected_removed(self, line, aging_only, zone_shown):
        if line[:1].isspace():
            return False
        if ntpcmd.AGING_OLD_RE.fullmatch(line):
            return aging_only or self.aging_done
        if aging_only:
            return False
        host = _server_host(line)
        if host is not None:  # an old server line goes only when we sent `no` for it (or `no sntp server`, all of them)
            kind = line.split()[0]
            return host in self.old_hosts and (f"no {kind} server {host}" in self.plan.set
                                               or kind == "sntp" and "no sntp server" in self.plan.set)
        if _zone(line):  # the old time zone line, when ours is shown in its place
            return zone_shown
        if line == "clock dhcp timezone" and "no clock dhcp timezone" in self.plan.set:
            return True
        return line.startswith("no ") and line[3:] in self.plan.set


class HeldSession:
    """The first session of a switch that "Needs a person". It stays open until close(): it may be the last way in.
    A thread reads the clock every KEEPALIVE_SECONDS so the switch does not close it for being idle (only while the
    session is at the prompt). One lock keeps that thread, send(), retry_login() and finish_run() apart. Only close()
    ends the session: a read or a line without an answer is logged and the session stays.
    send() is the one path not limited to the plan's lines: a person types; it is logged, except a line typed when the
    switch had just asked for a password or secret, which is logged as "(hidden)"."""

    def __init__(self, switch):
        self._switch, self.ip = switch, switch.ip
        self._lock, self._closed = threading.Lock(), threading.Event()
        self._login_ok, self._at_prompt, self._last, self._spent = False, True, "", False
        threading.Thread(target=self._keep_alive, name=f"ntp-hold-{self.ip}", daemon=True).start()

    def _keep_alive(self):
        command = clock.COMMANDS[self._switch.platform][0][1]  # show clock / show clock detail: an allowed read
        while not self._closed.wait(KEEPALIVE_SECONDS):
            with self._lock:
                if self._closed.is_set() or self._switch.conn is None:
                    return
                if not self._at_prompt:  # a question may be waiting: typing would answer it
                    continue
                sw = self._switch
                sw.log("sent", command)
                try:
                    answer = sw.conn.send_command(command, expect_string=sw.prompt_re, read_timeout=sw.timeout)
                except Exception as exc:  # the session stays: only close() ends a held session
                    sw.log("note", f"Keep-alive read failed, the session stays open: {devices._short_error(exc)}")
                    self._at_prompt = False  # not known to be at the prompt: no more keep-alive until a person types
                    continue
                sw.log("answer", answer if isinstance(answer, str) else "")

    def retry_login(self):
        """One more separate login with the same account. True when it reaches #, level 15, no password question.
        Nothing is saved; finish_run() does that."""
        with self._lock:
            self._login_ok = not self._switch.try_login()
            return self._login_ok

    def send(self, line):
        with self._lock:
            sw = self._switch
            if sw.conn is None or self._closed.is_set():
                return "No session is open"
            tail = self._last.rstrip().splitlines()[-1] if self._last.strip() else ""
            sw.log("sent", "(hidden)" if PASSWORD_QUESTION_RE.search(tail) else line)
            try:
                answer = sw.conn.send_command_timing(line, strip_prompt=False, read_timeout=sw.timeout)
            except Exception as exc:  # the session stays: only close() ends a held session
                sw.log("note", f"No answer: {devices._short_error(exc)}")
                self._last, self._at_prompt = "", False
                return f"No answer: {devices._short_error(exc)}. The session stays open until it is closed."
            answer = answer if isinstance(answer, str) else ""
            sw.log("answer", answer)
            self._last, self._at_prompt = answer, sw.ends_with_prompt(answer)
            return answer

    def finish_run(self):
        """After retry_login() worked: steps 6 and 7 (the check against step 1's configuration, the save, the check of
        the saved copy). Returns a new Outcome. HoldError when the session is gone or not at the exec prompt, the login has
        not worked since the hold, or the journal shows another step than the new login."""
        with self._lock:
            sw = self._switch
            if sw.conn is None or self._closed.is_set():
                raise HoldError("The held session is closed")
            if not self._login_ok:
                raise HoldError("The new login has not worked yet: try the login again first")
            try:
                step = (sw.journal_entry() or {}).get("step")
            except _JournalError as exc:
                raise HoldError(str(exc)) from exc
            if step != "new login":
                raise HoldError(f"The journal shows the step {step!r}, not the new login")
            if not self._at_prompt:
                raise HoldError("The session is not at the prompt")
            try:
                prompt = (sw.conn.find_prompt() or "").strip()
            except Exception as exc:  # the session stays for the person
                raise HoldError(f"The session does not answer: {devices._short_error(exc)}") from exc
            if not prompt.endswith("#") or "(" in prompt:
                raise HoldError("Leave configuration mode first (type end)")
            self._closed.set()
            self._spent = True  # from here the run owns the session (a new hold gets its own HeldSession)
            sw.out = replace(sw.out, held=None)
            return sw.guard(sw.final_save)

    def close(self):
        self._closed.set()
        with self._lock:
            if not self._spent:
                self._switch.drop()
