"""Terminal sessions: limits, endings and what is written down. Fake clocks and a fake switch on a socket
pair, with the real threads; one class runs against the fake SSH switch of test_sx_live (real netmiko +
paramiko). No real device is contacted."""
import json
import logging
import os
import re
import socket
import tempfile
import threading
import time
import unittest
from unittest import mock

import paramiko
from netmiko.base_connection import SecretsFilter
from netmiko.exceptions import NetmikoAuthenticationException, NetmikoTimeoutException, ReadTimeout

from netmon import terminal, termlogin
from netmon.config import validate
from netmon.store import Store
from netmon.sx import PasswordExpired
from netmon.termlogin import LoginClosed
from tests import test_sx_live as fake

USER, OTHER = "lead@somaiya.edu", "net@somaiya.edu"
PASSWORD = "Fixture-Pass-91"
EPOCH = 1_800_000_000.0
NOT_OPEN = "This terminal is not open any more."
FULL = "3 terminals are already open. Close one first."
NOT_READING = "The switch is not taking input right now."
OUT_OF_ORDER = "Typing was sent out of order. Reconnect."
MESSAGES = {
    "user": "Disconnected.",
    "idle": "Closed after 5 minutes without typing.",
    "signed-out": "Your Google sign-in ended. Connect with Google again, then reconnect.",
    "browser-gone": "The browser stopped answering.",
    "no-answer": "No answer from 10.0.0.5 on SSH.",
    "refused": "The saved login no longer works on this switch. Use Refresh switch, then try again.",
    "expired": "The password for this account has expired on this switch, and the switch insists on a new one.",
    "login-slow": "The switch did not finish the login. Try again.",
    "switch": "The switch closed the session.",
    "restart": "The campus server restarted.",
    "failed": "The switch refused the session. It may have too many logins open. Try again later.",
}


class FakeSock:
    """The TCP connection handed to open_shell."""

    def __init__(self):
        self.closed = threading.Event()

    def close(self):
        self.closed.set()


class FakeChannel:
    """Like a paramiko Channel: one timeout for reading and writing, and a send window."""

    def __init__(self, sock):
        self.sock, self.timeout, self.window = sock, None, None

    def settimeout(self, seconds):
        self.timeout = seconds
        self.sock.settimeout(seconds)

    def recv(self, size):
        return self.sock.recv(size)

    def send(self, data):
        if self.window is None:
            return self.sock.send(data)
        if not self.window:
            if not self.timeout:
                raise AssertionError("this write would wait for ever")
            raise socket.timeout()
        taken = self.sock.send(data[:self.window])
        self.window -= taken
        return taken


class FakeShell:
    """A shell whose channel is one end of a socket pair; the test holds the other end (`switch`)."""

    def __init__(self, expired=False):
        near, self.switch = socket.socketpair()
        self.channel = FakeChannel(near)
        self.switch.settimeout(5)
        self.expired, self.sizes, self.closes = expired, [], 0
        self.resized = threading.Event()

    def resize(self, cols, rows):
        self.sizes.append((cols, rows))
        self.resized.set()

    def close(self):
        self.closes += 1
        self.channel.sock.close()

    def received(self, count):
        """The next `count` bytes that reached the switch."""
        got = b""
        while len(got) < count:
            got += self.switch.recv(count - len(got))
        return got

    def nothing_more(self):
        self.switch.settimeout(0.2)
        try:
            return self.switch.recv(100) == b""
        except TimeoutError:
            return True
        finally:
            self.switch.settimeout(5)


def eventually(condition, seconds=5):
    end = time.monotonic() + seconds
    while not condition():
        if time.monotonic() > end:
            return False
        time.sleep(0.01)
    return True


def session_threads():
    return [t for t in threading.enumerate() if t.name.startswith("terminal-")]


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cfg = validate({"collector": {"switch_username": "u", "data_dir": tmp.name, "command_timeout": 20},
                             "subnets": [{"cidr": "10.0.0.0/24"}]})
        self.store = Store(tmp.name)
        self.now, self.wall = 1000.0, EPOCH
        self.shells, self.socks, self.logins, self.dead = [], [], [], set()
        self.next_shell = FakeShell
        self.api_log = []
        handler = logging.Handler(logging.DEBUG)
        handler.emit = lambda record: self.api_log.append(logging.Formatter("%(name)s %(message)s").format(record))
        root, mine = logging.getLogger(), logging.getLogger("netmon.terminal")
        root.addHandler(handler)
        self.addCleanup(root.removeHandler, handler)
        mine.setLevel(logging.DEBUG)
        self.addCleanup(mine.setLevel, logging.NOTSET)
        self.manager = self.new_manager()

    def fresh(self):
        """Start again for the next subTest; the cleanups also check that no thread is left."""
        self.doCleanups()
        self.setUp()

    def new_manager(self, **kwargs):
        options = dict(open_shell=self.open_shell, connect=self.connect, clock=lambda: self.now,
                       wall=lambda: self.wall)
        options.update(kwargs)
        manager = terminal.Manager(self.cfg, self.store, **options)
        self.addCleanup(self.no_threads_left)
        self.addCleanup(manager.close_all, "restart")
        return manager

    def no_threads_left(self):
        left = not eventually(lambda: not session_threads())
        for shell in self.shells:
            shell.switch.close()
        self.assertFalse(left, f"still running: {session_threads()}")

    def connect(self, address, timeout):
        self.assertEqual((address[1], timeout), (22, 5))
        if address[0] in self.dead:
            raise TimeoutError("timed out")
        self.socks.append(FakeSock())
        return self.socks[-1]

    def open_shell(self, ip, platform, username, password, cfg, cols, rows, sock):
        self.logins.append((ip, platform, username, password, cols, rows))
        shell = self.next_shell()
        self.shells.append(shell)
        return shell

    def slow_login(self):
        """A manager whose logins wait for the returned event."""
        gate = threading.Event()
        self.addCleanup(gate.set)

        def slow(*args):
            gate.wait(5)
            return self.open_shell(*args)
        self.manager = self.new_manager(open_shell=slow)
        return gate

    def advance(self, seconds):
        self.now += seconds
        self.wall += seconds

    def start(self, email=USER, **kwargs):
        options = dict(client="10.0.9.9", row={"ip": "10.0.0.5", "hostname": "asw-test-01"}, ips=["10.0.0.5"],
                       login_set="set2", login=("fixture-user", PASSWORD), platform="cisco_ios", cols=100, rows=30,
                       expires=EPOCH + 3000)
        options.update(kwargs)
        sid = self.manager.open(email, **options)
        return sid, self.manager.get(sid, email)

    def start_open(self, **kwargs):
        """(session, shell) once the login is done and the state events are read. The output is attached."""
        _, session = self.start(**kwargs)
        session.attach()
        self.until(session, lambda got: len(got) == 2)
        return session, self.shells[-1]

    def until(self, session, condition, seconds=5):
        got, end = [], time.monotonic() + seconds
        while not condition(got):
            if time.monotonic() > end:
                self.fail(f"not seen in {seconds} s; got {got}")
            got += session.events(0.2)
        return got

    def until_end(self, session, seconds=5):
        return self.until(session, lambda got: got and got[-1]["t"] == "end", seconds)

    def text(self, events):
        return "".join(e["d"] for e in events if e["t"] == "out")

    def audit(self):
        try:
            with open(self.store.path("audit.log"), encoding="utf-8") as fh:
                return fh.read().split("\n")[:-1]
        except FileNotFoundError:
            return []

    def assert_refused(self, status, message, call, *args):
        with self.assertRaises(terminal.Refused) as ctx:
            call(*args)
        self.assertEqual((ctx.exception.status, str(ctx.exception)), (status, message))


class Opening(Base):
    def test_connecting_then_open_then_the_output(self):
        sid, session = self.start()
        session.attach()
        self.until(session, lambda got: got == [
            {"t": "state", "state": "connecting", "user": "fixture-user", "ip": "10.0.0.5", "note": ""},
            {"t": "state", "state": "open", "user": "fixture-user", "ip": "10.0.0.5", "note": ""}])
        self.shells[0].switch.sendall(b"\r\nasw-test-01#")
        got = self.until(session, lambda got: "#" in self.text(got))
        self.assertEqual(self.text(got), "\r\nasw-test-01#")
        self.assertEqual(self.logins, [("10.0.0.5", "cisco_ios", "fixture-user", PASSWORD, 100, 30)])
        self.assertFalse(session.ended)
        self.assertRegex(self.audit()[0], r'^\S+ terminal-open ip=10\.0\.0\.5 switch="asw-test-01" set=set2 '
                                          rf"by=lead@somaiya\.edu from=10\.0\.9\.9 session={sid[:6]}$")

    def test_the_id_is_long_random_and_fits_a_url(self):
        a, b = self.start()[0], self.start()[0]
        self.assertNotEqual(a, b)
        self.assertRegex(a, r"^[0-9a-f]{32}$")

    def test_a_fourth_session_waits_for_a_free_place(self):
        sessions = [self.start()[1] for _ in range(3)]
        self.assert_refused(409, FULL, self.start, OTHER)
        self.assertEqual(len(self.audit()), 3, "a refused terminal leaves no line")
        sessions[1].end("user")
        self.start(OTHER)
        self.assert_refused(409, FULL, self.start)

    def test_three_places_when_many_open_at_once(self):
        results, gate = [], threading.Barrier(8)

        def one():
            gate.wait()
            try:
                results.append(self.start()[0])
            except terminal.Refused as exc:
                results.append(exc.status)
        threads = [threading.Thread(target=one) for _ in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(5)
        self.assertEqual((len(results), results.count(409)), (8, 5))

    def test_unknown_and_other_users_sessions_look_the_same(self):
        sid, _ = self.start()
        self.assert_refused(404, NOT_OPEN, self.manager.get, "0" * 32, USER)
        self.assert_refused(404, NOT_OPEN, self.manager.get, sid, OTHER)

    def test_one_reader_only(self):
        _, session = self.start()
        session.attach()
        self.assert_refused(409, "This terminal is already shown in another window.", session.attach)

    def test_the_next_ip_is_used_when_the_first_does_not_answer(self):
        self.dead = {"10.0.0.5"}
        _, session = self.start(ips=["10.0.0.5", "10.0.0.6", "10.0.0.7"])
        got = self.until(session, lambda got: len(got) == 2)
        self.assertEqual([(e["state"], e["ip"]) for e in got], [("connecting", "10.0.0.5"), ("open", "10.0.0.6")])
        self.assertEqual([login[0] for login in self.logins], ["10.0.0.6"])

    def test_a_refused_login_is_not_tried_on_the_next_ip(self):
        tried = []

        def refuse(ip, *args):
            tried.append(ip)
            raise NetmikoAuthenticationException("no")
        self.manager = self.new_manager(open_shell=refuse)
        _, session = self.start(ips=["10.0.0.5", "10.0.0.6"])
        self.until_end(session)
        self.assertEqual(tried, ["10.0.0.5"])

    def test_expired_password_that_lets_us_in_is_a_note(self):
        self.next_shell = lambda: FakeShell(expired=True)
        _, session = self.start()
        got = self.until(session, lambda got: len(got) == 2)
        self.assertEqual([e["note"] for e in got], [
            "", "The password for this account has expired on this switch. The switch let us in."])

    def test_the_switch_name_cannot_forge_an_audit_line(self):
        name = 'a"b\r\n2026-01-01 terminal-close\x1b[2J\x85 ‮c' + "x" * 500
        self.start(row={"ip": "10.0.0.5", "hostname": name})
        self.start(row={"ip": "10.0.0.5", "hostname": None})
        lines = self.audit()
        self.assertEqual(len(lines), 2)
        shown = re.search(r'switch="([^"]*)" set=set2 by=', lines[0]).group(1)
        self.assertTrue(shown.startswith("a'b") and shown.isprintable() and len(shown) <= 100, ascii(shown))
        self.assertIn('switch="" set=', lines[1])

    def test_no_terminal_without_an_audit_line(self):
        with mock.patch.object(self.store, "audit", side_effect=OSError("disk full")):
            for _ in range(4):
                with self.assertRaises(OSError):
                    self.start()
        self.assertEqual(self.logins, [])
        self.start()


class Typing(Base):
    def test_each_number_is_typed_once_and_in_order(self):
        session, shell = self.start_open()
        session.type(1, "a")
        session.type(1, "a")
        session.type(2, "b")
        self.assertEqual(shell.received(2), b"ab")
        self.assert_refused(409, OUT_OF_ORDER, session.type, 4, "x")
        session.type(3, "")
        session.type(4, "€\r")
        self.assertEqual(shell.received(4), "€\r".encode())
        self.assertTrue(shell.nothing_more())

    def test_a_number_used_again_for_other_text_is_refused(self):
        """Two texts under one number: dropping the second silently would lose typing."""
        session, shell = self.start_open()
        session.type(1, "a")
        self.assert_refused(409, OUT_OF_ORDER, session.type, 1, "b")
        session.type(1, "a")
        session.type(2, "c")
        self.assert_refused(409, OUT_OF_ORDER, session.type, 1, "a")  # older than the last: cannot be a retry
        self.assert_refused(409, OUT_OF_ORDER, session.type, 0, "")
        shell.channel.window = 2
        self.assert_refused(409, NOT_READING, session.type, 3, "defg")
        self.assert_refused(409, OUT_OF_ORDER, session.type, 3, "xyz")
        shell.channel.window = None
        session.type(3, "defg")
        self.assertEqual(shell.received(6), b"acdefg")
        self.assertTrue(shell.nothing_more())

    def test_typed_text_is_not_kept(self):
        session, shell = self.start_open()
        session.type(1, "TYPED-secret")
        self.assertNotIn("TYPED", repr(vars(session)))
        shell.channel.window = 0
        self.assert_refused(409, NOT_READING, session.type, 2, "TYPED-more")
        session.end("user")
        self.assertNotIn("TYPED", repr(vars(session)))

    def test_the_same_number_in_several_requests_at_once_is_typed_once(self):
        session, shell = self.start_open()
        for seq in range(1, 30):
            threads = [threading.Thread(target=session.type, args=(seq, "k")) for _ in range(4)]
            for t in threads:
                t.start()
            for t in threads:
                t.join(5)
        self.assertEqual(shell.received(29), b"k" * 29)
        self.assertTrue(shell.nothing_more())

    def test_half_a_character_does_not_raise(self):
        session, shell = self.start_open()
        session.type(1, "a\ud800b")
        self.assertEqual(shell.received(2), b"ab")

    def test_typing_before_the_login_is_done_is_refused_and_not_counted(self):
        gate = self.slow_login()
        _, session = self.start()
        self.assert_refused(409, "The terminal is still connecting.", session.type, 1, "a")
        gate.set()
        self.until(session, lambda got: len(got) == 2)
        session.type(1, "b")
        self.assertEqual(self.shells[-1].received(1), b"b")

    def test_typing_after_the_end_is_refused(self):
        session, _ = self.start_open()
        session.end("idle")
        self.assert_refused(409, MESSAGES["idle"], session.type, 1, "a")

    def test_a_switch_that_stops_reading(self):
        """The part it took is not typed again when the same number is sent again."""
        session, shell = self.start_open()
        shell.channel.window = 3
        self.assert_refused(409, NOT_READING, session.type, 1, "abcdefgh")
        self.assert_refused(409, NOT_READING, session.type, 1, "abcdefgh")
        self.assert_refused(409, OUT_OF_ORDER, session.type, 2, "x")
        self.assertEqual(shell.received(3), b"abc")
        self.assertTrue(shell.nothing_more(), "nothing goes out later on its own")
        shell.channel.window = 100
        session.type(1, "abcdefgh")
        session.type(2, "x")
        self.assertEqual(shell.received(6), b"defghx")

    def test_a_write_that_never_returns_holds_up_no_request(self):
        """paramiko can block in send() past the channel's timeout (TCP stuck, key exchange)."""
        session, shell = self.start_open()
        sock = self.socks[-1]
        shell.channel.send = lambda data: sock.closed.wait(30) and 0
        with mock.patch.object(terminal, "TYPE_WAIT", 0.2):
            for _ in range(2):
                started = time.monotonic()
                self.assert_refused(409, NOT_READING, session.type, 1, "a")
                self.assertLess(time.monotonic() - started, 2)
        started = time.monotonic()
        session.alive(0)
        session.resize(80, 24)
        self.manager.check()
        session.end("user")
        self.assertLess(time.monotonic() - started, 2)
        self.assertTrue(eventually(lambda: not session_threads()), "the blocked write was released")

    def test_a_write_that_ends_after_the_409_is_not_typed_twice(self):
        session, shell = self.start_open()
        go, send = threading.Event(), shell.channel.send
        shell.channel.send = lambda data: go.wait(5) and send(data)
        with mock.patch.object(terminal, "TYPE_WAIT", 0.1):
            self.assert_refused(409, NOT_READING, session.type, 1, "a")
        go.set()
        session.type(1, "a")
        session.type(2, "b")
        self.assertEqual(shell.received(2), b"ab")
        self.assertTrue(shell.nothing_more())

    def test_resize(self):
        session, shell = self.start_open()
        session.resize(132, 43)
        self.assertTrue(shell.resized.wait(5))
        self.assertEqual(shell.sizes, [(132, 43)])

    def test_a_resize_while_connecting_is_applied_when_the_shell_opens(self):
        gate = self.slow_login()
        _, session = self.start()
        session.resize(90, 20)
        session.resize(132, 43)
        gate.set()
        self.assertTrue(eventually(lambda: self.shells and self.shells[0].resized.is_set()))
        self.assertEqual(self.shells[0].sizes, [(132, 43)])

    def test_a_failed_resize_does_not_stop_the_typing(self):
        session, shell = self.start_open()
        shell.resize = mock.Mock(side_effect=paramiko.SSHException("no"))
        session.resize(90, 20)
        self.assertTrue(eventually(lambda: shell.resize.called))
        session.type(1, "a")
        self.assertEqual(shell.received(1), b"a")


class Limits(Base):
    def pass_time(self, session, seconds, step=20):
        """Time passes with a browser that is there: a sign of life every 20 seconds, limits checked."""
        for _ in range(seconds // step):
            self.advance(step)
            session.alive(0)
            self.manager.check()

    def test_warning_after_4_minutes_and_end_after_5_without_typing(self):
        session, shell = self.start_open()
        self.pass_time(session, 220)
        shell.switch.sendall(b"log line\r\n")  # output does not count
        self.until(session, lambda got: self.text(got) == "log line\r\n")
        self.advance(19)
        session.alive(0)
        self.manager.check()
        self.assertEqual(session.events(0), [])
        self.advance(1)
        self.manager.check()
        self.manager.check()
        self.assertEqual(session.events(0), [{"t": "warn", "reason": "idle"}])
        self.assertEqual(session.events(0), [], "warned once")
        self.advance(59)
        session.alive(0)
        self.manager.check()
        self.assertFalse(session.ended)
        self.advance(1)
        self.manager.check()
        self.assertEqual(session.events(0), [{"t": "end", "reason": "idle", "message": MESSAGES["idle"]}])

    def test_typing_starts_the_5_minutes_again(self):
        session, _ = self.start_open()
        self.pass_time(session, 240)
        self.assertEqual(session.events(0), [{"t": "warn", "reason": "idle"}])
        session.type(1, "a")
        self.pass_time(session, 220)
        session.type(1, "a")  # a repeated request is not typing
        self.assertEqual(session.events(0), [])
        self.pass_time(session, 20)
        self.assertEqual(session.events(0), [{"t": "warn", "reason": "idle"}], "warned again")
        self.pass_time(session, 60)
        self.assertEqual(session.events(0), [{"t": "end", "reason": "idle", "message": MESSAGES["idle"]}])

    def test_the_5_minutes_start_when_the_login_is_done(self):
        gate = self.slow_login()
        _, session = self.start()
        session.attach()
        self.pass_time(session, 40)
        gate.set()
        self.until(session, lambda got: len(got) == 2)
        self.pass_time(session, 280)
        self.assertFalse(session.ended)
        self.pass_time(session, 20)
        self.assertTrue(session.ended)

    def test_no_sign_of_life_for_150_seconds(self):
        for sign in (lambda s: s.alive(0), lambda s: s.type(1, "a"), lambda s: s.resize(90, 20)):
            session, _ = self.start_open()
            self.advance(100)
            sign(session)
            self.advance(149)
            self.manager.check()
            self.assertFalse(session.ended)
            self.advance(1)
            self.manager.check()
            self.assertEqual(self.until_end(session)[-1]["reason"], "browser-gone")

    def test_output_that_nobody_asks_for_in_30_seconds(self):
        unread, read = self.start()[1], self.start()[1]
        read.attach()
        self.advance(29)
        self.manager.check()
        self.assertFalse(unread.ended)
        self.advance(1)
        self.manager.check()
        self.assertTrue(unread.ended)
        self.assertFalse(read.ended)
        self.assertEqual(self.until_end(unread)[-1]["reason"], "browser-gone")

    def test_the_session_ends_with_the_sign_in(self):
        session, _ = self.start_open(expires=EPOCH + 100)
        self.advance(99)
        self.manager.check()
        self.assertFalse(session.ended)
        self.advance(1)
        self.manager.check()
        self.assertEqual(self.until_end(session)[-1]["reason"], "signed-out")

    def test_only_a_later_expiry_moves_it(self):
        session, _ = self.start_open(expires=EPOCH + 100)
        session.alive(EPOCH + 140)
        session.alive(EPOCH + 50)
        session.alive(0.0)
        self.advance(139)
        self.manager.check()
        self.assertFalse(session.ended)
        self.advance(1)
        self.manager.check()
        self.assertTrue(session.ended)

    def test_60_seconds_to_log_in(self):
        started = threading.Event()

        def hang(*args):
            started.set()
            args[-1].closed.wait(10)
            raise LoginClosed("closed")
        self.manager = self.new_manager(open_shell=hang)
        _, session = self.start()
        session.attach()
        self.assertTrue(started.wait(5))
        self.advance(59)
        self.manager.check()
        self.assertFalse(session.ended)
        self.advance(1)
        self.manager.check()
        self.assertTrue(self.socks[-1].closed.is_set())
        self.assertEqual(self.until_end(session)[-1],
                         {"t": "end", "reason": "login-slow", "message": MESSAGES["login-slow"]})
        self.assertTrue(eventually(lambda: not session_threads()))
        self.assertEqual(sum("terminal-close" in line for line in self.audit()), 1)

    def test_one_broken_session_does_not_stop_the_limits_of_the_others(self):
        broken, good = self.start()[1], self.start()[1]
        self.advance(30)
        with mock.patch.object(broken, "check", side_effect=RuntimeError(PASSWORD)):
            self.manager.check()
        self.assertTrue(good.ended)
        self.assertIn("RuntimeError", "\n".join(self.api_log))
        self.assertNotIn(PASSWORD, "\n".join(self.api_log))

    def test_the_thread_applies_the_limits_until_close_all(self):
        with mock.patch.object(terminal, "CHECK_SECONDS", 0.02):
            self.manager.start()
            _, session = self.start()
            self.advance(30)
            self.assertTrue(eventually(lambda: session.ended))
            self.manager.close_all("restart")
            self.assertTrue(eventually(lambda: not session_threads()))


class Endings(Base):
    def assert_ended(self, session, sid, reason, seconds):
        self.assertEqual(self.until_end(session)[-1], {"t": "end", "reason": reason, "message": MESSAGES[reason]})
        self.assertEqual(session.events(0), [])
        self.assertTrue(session.ended)
        self.assertTrue(eventually(lambda: not session_threads()), "a thread is still running")
        self.assertTrue(all(sock.closed.is_set() for sock in self.socks))
        closes = [line.split(" ", 1)[1] for line in self.audit() if "terminal-close" in line]
        self.assertEqual(closes, [f"terminal-close ip=10.0.0.5 by={USER} session={sid[:6]} reason={reason} "
                                  f"seconds={seconds}"])

    def assert_three_places_are_free(self):
        for _ in range(3):
            self.start()

    def hanging_login(self, then):
        """A manager whose login waits until its socket is closed and then does `then`; returns (manager, started)."""
        started = threading.Event()

        def hang(*args):
            started.set()
            args[-1].closed.wait(10)
            return then(*args)
        return self.new_manager(open_shell=hang), started

    def test_every_reason_for_an_open_session(self):
        for reason in MESSAGES:
            with self.subTest(reason=reason):
                self.fresh()
                sid, session = self.start()
                self.until(session, lambda got: len(got) == 2)
                self.advance(17.9)
                session.end(reason)
                session.end("user" if reason != "user" else "idle")  # the first reason wins
                self.assertEqual(self.shells[-1].closes, 1, "closed before end() returns")
                self.assert_ended(session, sid, reason, 17)
                self.assertEqual(self.shells[-1].closes, 1)
                self.assert_three_places_are_free()

    def test_a_login_that_fails(self):
        for exc, reason in ((NetmikoAuthenticationException("x"), "refused"),
                            (paramiko.AuthenticationException("x"), "refused"),
                            (NetmikoAuthenticationException("failed\nAuthentication timeout."), "login-slow"),
                            (PasswordExpired("x"), "expired"),
                            (ReadTimeout("x"), "login-slow"),
                            (LoginClosed("x"), "switch"),
                            (paramiko.ChannelException(4, "Resource shortage"), "failed"),
                            (NetmikoTimeoutException("x"), "failed"),
                            (ValueError(PASSWORD), "failed")):
            with self.subTest(exc=repr(exc)):
                self.fresh()
                self.manager = self.new_manager(open_shell=mock.Mock(side_effect=exc))
                sid, session = self.start()
                self.assert_ended(session, sid, reason, 0)
                self.assertNotIn(PASSWORD, "\n".join(self.api_log + self.audit()))
                self.assert_three_places_are_free()

    def test_no_ip_answers(self):
        self.dead = {"10.0.0.5", "10.0.0.6"}
        sid, session = self.start(ips=["10.0.0.5", "10.0.0.6"])
        self.assert_ended(session, sid, "no-answer", 0)
        self.assertEqual(self.logins, [])

    def test_the_switch_closes_the_session_after_its_last_words(self):
        sid, session = self.start()
        self.until(session, lambda got: len(got) == 2)
        self.shells[0].switch.sendall(b"bye\r\n")
        self.shells[0].switch.shutdown(socket.SHUT_WR)
        got = self.until_end(session)
        self.assertEqual([e["t"] for e in got], ["out", "end"])
        self.assertEqual((got[0]["d"], got[1]["reason"]), ("bye\r\n", "switch"))
        self.assertTrue(eventually(lambda: self.shells[0].closes == 1))

    def test_our_own_cancel_is_not_taken_for_the_switch(self):
        """Closing the socket makes open_shell raise; the reason stays the one of the cancel."""
        for exc in (LoginClosed("x"), NetmikoTimeoutException("x"), NetmikoAuthenticationException("x")):
            with self.subTest(exc=repr(exc)):
                self.fresh()
                self.manager, started = self.hanging_login(mock.Mock(side_effect=exc))
                sid, session = self.start()
                self.assertTrue(started.wait(5))
                session.end("user")
                self.assert_ended(session, sid, "user", 0)

    def test_a_login_that_finishes_after_the_end_is_closed(self):
        self.manager, started = self.hanging_login(self.open_shell)
        sid, session = self.start()
        self.assertTrue(started.wait(5))
        session.end("user")
        self.assertTrue(eventually(lambda: self.shells and self.shells[0].closes == 1))
        self.assert_ended(session, sid, "user", 0)
        self.assertEqual(self.shells[0].closes, 1)

    def test_ended_while_the_connection_is_made(self):
        started, go = threading.Event(), threading.Event()

        def slow_connect(address, timeout):
            started.set()
            go.wait(5)
            return self.connect(address, timeout)
        self.manager = self.new_manager(connect=slow_connect)
        sid, session = self.start(ips=["10.0.0.5", "10.0.0.6"])
        self.assertTrue(started.wait(5))
        session.end("user")
        go.set()
        self.assertTrue(eventually(lambda: self.socks and self.socks[0].closed.is_set()))
        self.assert_ended(session, sid, "user", 0)
        self.assertEqual((self.logins, len(self.socks)), ([], 1), "no login and no second IP after the end")

    def test_a_close_that_hangs_is_cut_off(self):
        """Closing writes to the switch, which can block: then the TCP connection is closed under it."""
        session, shell = self.start_open()
        real_close, sock = shell.close, self.socks[-1]

        def hanging_close():
            sock.closed.wait(10)
            real_close()
        shell.close = hanging_close
        started = time.monotonic()
        with mock.patch.object(terminal, "CLOSE_SECONDS", 0.2):
            session.end("user")
        self.assertLess(time.monotonic() - started, 2)
        self.assertEqual(shell.closes, 1)

    def test_a_close_that_fails_still_closes_the_connection(self):
        session, shell = self.start_open()
        real_close = shell.close

        def failing_close():
            real_close()
            raise EOFError()
        shell.close = failing_close
        session.end("user")
        self.assertTrue(self.socks[-1].closed.is_set())
        self.assertEqual(self.until_end(session)[-1]["reason"], "user")

    def test_many_endings_at_once(self):
        for _ in range(20):
            before = len(self.audit())
            session, shell = self.start_open()
            gate = threading.Barrier(5)

            def finish(reason):
                gate.wait()
                session.end(reason)
            threads = [threading.Thread(target=finish, args=(r,)) for r in ("user", "idle", "restart", "browser-gone")]
            for t in threads:
                t.start()
            gate.wait()
            shell.switch.close()  # and the switch hangs up
            for t in threads:
                t.join(5)
            self.assertTrue(eventually(lambda: len(self.audit()) == before + 2))
            self.assertEqual(shell.closes, 1)
            self.assertIn(f" reason={self.until_end(session)[-1]['reason']} ", self.audit()[-1])

    def test_an_audit_log_that_cannot_be_written_does_not_keep_the_switch(self):
        session, shell = self.start_open()
        with mock.patch.object(self.store, "audit", side_effect=OSError("disk full")):
            session.end("user")
        self.assertEqual(shell.closes, 1)
        self.assertIn("terminal-close", "\n".join(self.api_log))

    def test_the_last_event_can_be_fetched_for_60_seconds(self):
        sid, session = self.start()
        self.until(session, lambda got: len(got) == 2)
        session.end("user")
        self.advance(59)
        self.manager.check()
        self.assertIs(self.manager.get(sid, USER), session)
        session.attach()
        self.assertEqual(session.events(0)[0]["reason"], "user")
        self.advance(1)
        self.assert_refused(404, NOT_OPEN, self.manager.get, sid, USER)
        self.manager.check()
        self.assertEqual(self.manager._sessions, {}, "forgotten, so its memory is freed")

    def test_a_waiting_reader_gets_the_end_at_once(self):
        session, _ = self.start_open()
        got = []
        reader = threading.Thread(target=lambda: got.extend(session.events(30)))
        reader.start()
        session.end("user")
        reader.join(2)
        self.assertEqual([e["t"] for e in got], ["end"])

    def test_close_all(self):
        sessions = [self.start_open() for _ in range(3)]
        self.manager.close_all("restart")
        for session, shell in sessions:
            self.assertEqual(shell.closes, 1)
            self.assertEqual(self.until_end(session)[-1]["message"], MESSAGES["restart"])
        self.assert_refused(503, "The campus server is restarting. Try again in a minute.", self.start)

    def closing_elsewhere(self, session, shell, go):
        """Another thread ends the session; closing its shell waits for `go`."""
        closing, real_close = threading.Event(), shell.close

        def slow_close():
            closing.set()
            go.wait(10)
            real_close()
        shell.close = slow_close
        other = threading.Thread(target=session.end, args=("user",), daemon=True)
        other.start()
        self.assertTrue(closing.wait(5))
        return other

    def test_close_all_waits_for_a_close_in_another_thread(self):
        session, shell = self.start_open()
        go = threading.Event()
        self.closing_elsewhere(session, shell, go)
        threading.Timer(1, go.set).start()
        self.manager.close_all("restart")
        self.assertIn("terminal-close", self.audit()[-1])
        self.assertIn("reason=user", self.audit()[-1])
        self.assertEqual(shell.closes, 1)

    def test_close_all_does_not_wait_for_ever(self):
        sessions, go = [self.start_open() for _ in range(3)], threading.Event()
        others = [self.closing_elsewhere(session, shell, go) for session, shell in sessions]
        started = time.monotonic()
        with mock.patch.object(terminal, "STOP_SECONDS", 0.4):
            self.manager.close_all("restart")
        self.assertTrue(0.3 < time.monotonic() - started < 1, "one limit for all sessions together")
        self.assertEqual(sum("still closing" in line for line in self.api_log), 3)
        go.set()
        for other in others:
            other.join(5)

    def test_alive_and_resize_after_the_end_do_nothing(self):
        session, shell = self.start_open()
        session.end("user")
        session.alive(EPOCH + 9000)
        session.resize(90, 20)
        self.assertEqual(shell.sizes, [])

    def test_a_thread_that_cannot_start_ends_the_session(self):
        with mock.patch.object(threading.Thread, "start", side_effect=RuntimeError("can't start new thread")):
            _, session = self.start()
        self.assertEqual(self.until_end(session)[-1]["reason"], "failed")


class Output(Base):
    LIMIT = 256 * 1024

    def flood(self, shell, total):
        """The switch sends `total` bytes in the background."""
        def send():
            try:
                shell.switch.settimeout(60)
                for _ in range(total // 4096):
                    shell.switch.sendall(b"0123456789abcdef" * 256)
            except OSError:
                pass
        threading.Thread(target=send, daemon=True).start()

    def test_5_megabytes_that_nobody_reads(self):
        session, shell = self.start_open()
        total = 5 * 1024 * 1024
        self.flood(shell, total)
        self.assertTrue(eventually(lambda: session.waiting == self.LIMIT))
        time.sleep(0.3)
        self.assertEqual(session.waiting, self.LIMIT)
        session.type(1, "\x03")
        self.assertEqual(shell.received(1), b"\x03")
        size = 0
        while size < total:
            got = session.events(5)
            self.assertTrue(got, "the output stopped")
            self.assertLessEqual(session.waiting, self.LIMIT)
            self.assertLessEqual(len(self.text(got)), 32 * 1024, "one answer stays small")
            size += len(self.text(got))
        self.assertEqual(size, total)

    def test_ending_while_the_output_is_full(self):
        session, shell = self.start_open()
        self.flood(shell, 2 * 1024 * 1024)
        self.assertTrue(eventually(lambda: session.waiting == self.LIMIT))
        session.end("user")
        self.assertTrue(eventually(lambda: not session_threads()))
        self.assertEqual(shell.closes, 1)

    def test_a_character_split_over_two_reads(self):
        session, shell = self.start_open()
        shell.switch.sendall(b"a\xe2\x82")
        self.until(session, lambda got: self.text(got) == "a")
        self.assertEqual(session.events(0.05), [], "half a character waits for the rest")
        shell.switch.sendall(b"\xacb")
        got = self.until(session, lambda got: len(self.text(got)) == 2)
        self.assertEqual(self.text(got), "€b")

    def test_bytes_that_are_not_utf8(self):
        session, shell = self.start_open()
        shell.switch.sendall(b"\xff\xfeok\xe2")
        shell.switch.shutdown(socket.SHUT_WR)
        self.assertEqual(self.text(self.until_end(session)), "��ok�")

    def test_nothing_to_say_returns_an_empty_list_in_time(self):
        session, _ = self.start_open()
        started = time.monotonic()
        self.assertEqual(session.events(0.2), [])
        self.assertTrue(0.1 < time.monotonic() - started < 2)

    def test_nothing_typed_or_printed_and_no_password_is_written_down(self):
        sid, session = self.start()
        seen = self.until(session, lambda got: len(got) == 2)
        session.type(1, "TYPED-secret\r")
        self.shells[0].received(13)
        self.shells[0].switch.sendall(b"PRINTED-secret\r\n")
        seen += self.until(session, lambda got: "PRINTED" in self.text(got))
        self.assertNotIn(PASSWORD, repr(session) + repr(self.manager) + repr(vars(session)))
        session.end("user")
        seen += self.until_end(session)
        self.assertNotIn(PASSWORD, json.dumps(seen))
        written = "\n".join(self.api_log)
        for folder, _, names in os.walk(self.store.root):
            for name in names:
                with open(os.path.join(folder, name), encoding="utf-8") as fh:
                    written += fh.read()
        self.assertIn("terminal-close", written)
        for text in ("TYPED", "PRINTED", PASSWORD, sid):
            self.assertNotIn(text, written)


class RealSsh(Base):
    """The real open_shell over TCP and SSH to the fake switch."""

    @classmethod
    def setUpClass(cls):
        cls.host_key = paramiko.RSAKey.generate(2048)

    def setUp(self):
        super().setUp()
        quiet = logging.getLogger("paramiko")  # as in netmon.__main__
        self.addCleanup(quiet.setLevel, quiet.level)
        quiet.setLevel(logging.CRITICAL)

    def serve(self, mode):
        listener = socket.socket()
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        self.addCleanup(listener.close)
        self.switch = threading.Thread(target=fake.serve_one, args=(listener, mode, self.host_key), daemon=True)
        self.switch.start()
        self.use_port(listener.getsockname()[1])

    def use_port(self, port):
        self.cfg["collector"]["ssh_port"] = port
        self.manager = terminal.Manager(self.cfg, self.store)
        self.addCleanup(self.manager.close_all, "restart")

    def start(self, **kwargs):
        options = dict(row={"ip": "127.0.0.1", "hostname": "asw-test-02"}, ips=["127.0.0.1"],
                       login=("fixture-user", "right"), expires=time.time() + 3000)
        options.update(kwargs)
        return super().start(**options)

    def assert_switch_is_free(self):
        self.switch.join(5)
        self.assertFalse(self.switch.is_alive(), "the switch still has the session")
        self.assertTrue(eventually(lambda: not session_threads()))

    def test_a_whole_session(self):
        for platform, mode in (("cisco_s300", "inband"), ("cisco_ios", "password")):
            with self.subTest(platform=platform):
                self.serve(mode)
                _, session = self.start(platform=platform)
                session.attach()
                self.until(session, lambda got: fake.PROMPT in self.text(got), 20)
                session.resize(120, 40)
                session.type(1, "show version\r")
                self.until(session, lambda got: "Version: 3.2.1.1" in self.text(got))
                session.end("user")
                self.assertEqual(self.until_end(session)[-1]["reason"], "user")
                self.assert_switch_is_free()

    def test_a_refused_login(self):
        self.serve("password")
        _, session = self.start(login=("fixture-user", "wrong"))
        self.assertEqual(self.until_end(session, 20)[-1]["reason"], "refused")
        self.assert_switch_is_free()

    def serve_login_that_stops(self, at):
        """An SG/CBS switch that asks for `at` ("User Name:" or "Password:") and then never answers. Returns
        the Event set when it has asked; its thread ends when it sees the connection end."""
        listener = socket.socket()
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        self.addCleanup(listener.close)
        asked = threading.Event()

        def serve():
            client, _ = listener.accept()
            t = paramiko.Transport(client)
            t.add_server_key(self.host_key)
            server = fake.FakeSwitch("inband")
            try:
                t.start_server(server=server)
                chan = t.accept(20)
                server.event.wait(10)
                chan.send("\r\n\r\nUser Name:")
                if at == "Password:":
                    fake.readline(chan)
                    chan.send("\r\nPassword:")
                asked.set()
                while fake.readline(chan, echo=False) is not None:
                    pass
            finally:
                t.close()
        self.switch = threading.Thread(target=serve, daemon=True)
        self.switch.start()
        self.use_port(listener.getsockname()[1])
        return asked

    def test_ending_during_the_login(self):
        for at in ("User Name:", "Password:"):
            with self.subTest(at=at):
                asked = self.serve_login_that_stops(at)
                _, session = self.start(platform="cisco_s300")
                self.assertTrue(asked.wait(10))
                session.end("browser-gone")
                self.assertEqual([(e["t"], e.get("state") or e.get("reason")) for e in self.until_end(session)],
                                 [("state", "connecting"), ("end", "browser-gone")])
                self.assert_switch_is_free()
                self.assertEqual(session.events(0), [])

    def test_ending_just_as_the_login_finishes(self):
        """The shell arrives after the end: it is closed too, with the netmiko filter that holds the password."""
        def password_filters():
            return sum(isinstance(f, SecretsFilter) for f in logging.getLogger("netmiko").filters)
        before, finished, ended = password_filters(), threading.Event(), threading.Event()
        self.serve("inband")

        def login(*args):
            shell = termlogin.open_shell(*args)
            finished.set()
            ended.wait(10)
            return shell
        self.manager.open_shell = login
        _, session = self.start(platform="cisco_s300")
        self.assertTrue(finished.wait(20))
        self.assertEqual(password_filters(), before + 1)
        session.end("browser-gone")
        ended.set()
        self.assertEqual([e["t"] for e in self.until_end(session)], ["state", "end"])
        self.assert_switch_is_free()
        self.assertEqual(password_filters(), before)

    def test_no_answer(self):
        silent = socket.socket()
        silent.bind(("127.0.0.1", 0))  # not listening
        self.addCleanup(silent.close)
        self.use_port(silent.getsockname()[1])
        _, session = self.start()
        self.assertEqual(self.until_end(session, 10)[-1]["message"], "No answer from 127.0.0.1 on SSH.")


if __name__ == "__main__":
    unittest.main()
