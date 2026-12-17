"""termlogin against the fake SSH switch of test_sx_live (real netmiko + paramiko; no real device)."""
import logging
import socket
import threading
import time
import unittest
from unittest import mock

import paramiko
from netmiko.exceptions import NetmikoAuthenticationException

from netmon.config import validate
from tests import test_sx_live as fake


class RecordingSwitch(fake.FakeSwitch):
    """The fake switch, remembering the terminal request."""
    seen = None

    def check_channel_pty_request(self, channel, term, width, height, pixelwidth, pixelheight, modes):
        RecordingSwitch.seen["pty"] = (term.decode() if isinstance(term, bytes) else term, width, height)
        return True


class TermLogin(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.host_key = paramiko.RSAKey.generate(2048)

    def setUp(self):
        quiet = logging.getLogger("paramiko.transport")  # it logs the sockets that these tests close on purpose
        quiet.disabled = True
        self.addCleanup(setattr, quiet, "disabled", False)
        self.seen = RecordingSwitch.seen = {"pty": None, "lines": []}
        real_readline = fake.readline

        def recording_readline(chan, echo=True):
            line = real_readline(chan, echo)
            if line is not None:
                self.seen["lines"].append(line)
            return line

        for patcher in (mock.patch.object(fake, "FakeSwitch", RecordingSwitch),
                        mock.patch.object(fake, "readline", recording_readline)):
            patcher.start()
            self.addCleanup(patcher.stop)

    def serve(self, mode, state=None):
        listener = socket.socket()
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        self.addCleanup(listener.close)
        threading.Thread(target=fake.serve_one, args=(listener, mode, self.host_key, state), daemon=True).start()
        return listener.getsockname()[1]

    def open(self, platform, mode, password="right", cols=100, rows=30, state=None):
        from netmon import termlogin
        port = self.serve(mode, state)
        cfg = validate({"collector": {"switch_username": "u", "ssh_port": port, "command_timeout": 20},
                        "subnets": [{"cidr": "10.0.0.0/24"}]})
        sock = socket.create_connection(("127.0.0.1", port), timeout=10)
        self.addCleanup(sock.close)
        shell = termlogin.open_shell("127.0.0.1", platform, "fixture-user", password, cfg, cols, rows, sock)
        self.addCleanup(shell.close)
        return shell

    def read_until(self, shell, text, seconds=5):
        got, end = "", time.monotonic() + seconds
        while text not in got and time.monotonic() < end:
            if shell.channel.recv_ready():
                got += shell.channel.recv(4096).decode(errors="replace")
            else:
                time.sleep(0.05)
        return got

    def test_size_is_given_when_the_shell_opens(self):
        self.open("cisco_ios", "password", cols=100, rows=30)
        self.assertEqual(self.seen["pty"][1:], (100, 30))

    def test_no_setup_lines_are_sent(self):
        """The switch receives exactly the login and one newline, then only what the user types."""
        for platform, mode, login in (("cisco_s300", "inband", ["fixture-user", "right"]),
                                      ("cisco_ios", "password", []), ("cisco_nxos", "password", [])):
            with self.subTest(platform=platform):
                self.seen["lines"].clear()
                shell = self.open(platform, mode)
                self.read_until(shell, fake.PROMPT)
                time.sleep(0.3)
                self.assertEqual(self.seen["lines"], login + [""])
                shell.channel.send("show version\n")
                self.assertIn("Version: 3.2.1.1", self.read_until(shell, "Version"))
                self.assertEqual(self.seen["lines"], login + ["", "show version"])
                shell.close()
                time.sleep(0.3)
                self.assertEqual(self.seen["lines"], login + ["", "show version"], "closing sends nothing")

    def test_inband_login_reaches_the_prompt(self):
        shell = self.open("cisco_s300", "inband")
        self.assertIn(fake.PROMPT, self.read_until(shell, fake.PROMPT))
        self.assertFalse(shell.expired)

    def test_expired_password_is_declined(self):
        state = {}
        shell = self.open("cisco_s300", "expired", state=state)
        self.assertTrue(shell.expired)
        self.assertEqual(state.get("old_password_sent"), "")
        self.assertNotIn("change_dialog", state)
        self.assertIn(fake.PROMPT, self.read_until(shell, fake.PROMPT))

    def test_wrong_password(self):
        for platform, mode in (("cisco_s300", "inband"), ("cisco_ios", "password")):
            with self.subTest(platform=platform), self.assertRaises(NetmikoAuthenticationException):
                self.open(platform, mode, password="wrong")

    def test_closing_the_socket_stops_the_login(self):
        from netmon import termlogin
        listener = socket.socket()  # accepts the connection and never says anything
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        self.addCleanup(listener.close)
        port = listener.getsockname()[1]
        cfg = validate({"collector": {"switch_username": "u", "ssh_port": port, "command_timeout": 20},
                        "subnets": [{"cidr": "10.0.0.0/24"}]})
        sock = socket.create_connection(("127.0.0.1", port), timeout=10)
        outcome = {}

        def run():
            try:
                termlogin.open_shell("127.0.0.1", "cisco_s300", "fixture-user", "right", cfg, 80, 24, sock)
            except Exception as exc:
                outcome["error"] = exc

        worker = threading.Thread(target=run, daemon=True)
        worker.start()
        time.sleep(0.5)
        started = time.monotonic()
        sock.close()
        worker.join(3)
        self.assertFalse(worker.is_alive(), "open_shell is still waiting 3 seconds after the socket was closed")
        self.assertLess(time.monotonic() - started, 3)
        self.assertIn("error", outcome)

    # --- a login that is stopped, refused or dropped ---

    def stalling_switch(self, stage, drop=False):
        """In-band switch that goes quiet at `stage`: 0 before "User Name:", 1 after it, 2 after "Password:"
        was received (the answer never comes). With drop=True it ends the connection there instead."""
        listener = socket.socket()
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        self.addCleanup(listener.close)
        reached = threading.Event()

        def serve():
            client, _ = listener.accept()
            t = paramiko.Transport(client)
            t.add_server_key(self.host_key)
            server = RecordingSwitch("inband")
            try:
                t.start_server(server=server)
                chan = t.accept(20)
                if chan is None or not server.event.wait(10):
                    return
                if stage >= 1:
                    chan.send("\r\n\r\nUser Name:")
                if stage >= 2:
                    fake.readline(chan)
                    chan.send("\r\nPassword:")
                    fake.readline(chan, echo=False)
                reached.set()
                if not drop:
                    time.sleep(10)
            except (EOFError, OSError, paramiko.SSHException):
                pass
            finally:
                t.close()

        threading.Thread(target=serve, daemon=True).start()
        return listener.getsockname()[1], reached

    def assert_login_ends_quickly(self, port, act):
        from netmon import termlogin
        cfg = validate({"collector": {"switch_username": "u", "ssh_port": port, "command_timeout": 20},
                        "subnets": [{"cidr": "10.0.0.0/24"}]})
        sock = socket.create_connection(("127.0.0.1", port), timeout=10)
        outcome = {}

        def run():
            try:
                termlogin.open_shell("127.0.0.1", "cisco_s300", "fixture-user", "right", cfg, 80, 24, sock)
            except Exception as exc:
                outcome["error"] = exc

        worker = threading.Thread(target=run, daemon=True)
        worker.start()
        act(sock)
        started = time.monotonic()
        worker.join(3)
        self.assertFalse(worker.is_alive(), "open_shell was still waiting 3 seconds later")
        self.assertLess(time.monotonic() - started, 3)
        self.assertIsInstance(outcome.get("error"), termlogin.LoginClosed)
        return outcome["error"]

    def test_closing_the_socket_stops_a_login_that_is_waiting_in_the_cli(self):
        for stage, where in ((0, "before User Name:"), (1, "after User Name:"), (2, "after the password")):
            with self.subTest(where=where):
                port, reached = self.stalling_switch(stage)

                def close_it(sock):
                    self.assertTrue(reached.wait(5))
                    time.sleep(0.5)
                    sock.close()

                self.assert_login_ends_quickly(port, close_it)

    def test_a_switch_that_drops_the_connection_mid_login_ends_it_at_once(self):
        for stage in (0, 1, 2):
            with self.subTest(stage=stage):
                port, reached = self.stalling_switch(stage, drop=True)
                self.assert_login_ends_quickly(port, lambda sock: reached.wait(5))

    def test_a_refused_channel_or_terminal_leaves_nothing_open(self):
        from netmon import termlogin
        for refuse in ("channel", "pty"):
            with self.subTest(refuse=refuse):
                listener = socket.socket()
                listener.bind(("127.0.0.1", 0))
                listener.listen(1)
                self.addCleanup(listener.close)
                ended = {}

                class Refusing(RecordingSwitch):
                    def check_channel_request(self, kind, chanid):
                        return paramiko.OPEN_FAILED_ADMINISTRATIVELY_PROHIBITED if refuse == "channel" \
                            else super().check_channel_request(kind, chanid)

                    def check_channel_pty_request(self, *args):
                        return False

                def serve():
                    client, _ = listener.accept()
                    t = paramiko.Transport(client)
                    t.add_server_key(self.host_key)
                    t.start_server(server=Refusing("password"))
                    end = time.monotonic() + 5
                    while t.is_active() and time.monotonic() < end:
                        time.sleep(0.05)
                    ended["connection"] = not t.is_active()
                    t.close()

                thread = threading.Thread(target=serve, daemon=True)
                thread.start()
                port = listener.getsockname()[1]
                cfg = validate({"collector": {"switch_username": "u", "ssh_port": port, "command_timeout": 20},
                                "subnets": [{"cidr": "10.0.0.0/24"}]})
                sock = socket.create_connection(("127.0.0.1", port), timeout=10)
                with self.assertRaises(Exception):
                    termlogin.open_shell("127.0.0.1", "cisco_ios", "fixture-user", "right", cfg, 80, 24, sock)
                thread.join(6)
                self.assertTrue(ended.get("connection"), "the switch still sees the connection")
                self.assertEqual(sock.fileno(), -1, "the socket was not closed")

    # --- the password does not stay in memory ---

    @staticmethod
    def secret_filters():
        import logging
        from netmiko.base_connection import SecretsFilter
        return sum(isinstance(f, SecretsFilter) for f in logging.getLogger("netmiko").filters)

    def test_no_secrets_filter_is_left_behind(self):
        before = self.secret_filters()
        for platform, mode in (("cisco_s300", "inband"), ("cisco_ios", "password")):
            self.open(platform, mode).close()
        self.assertEqual(self.secret_filters(), before, "after open and close")
        for platform, mode in (("cisco_s300", "inband"), ("cisco_ios", "password")):
            with self.assertRaises(NetmikoAuthenticationException):
                self.open(platform, mode, password="wrong")
        port, reached = self.stalling_switch(2, drop=True)
        self.assert_login_ends_quickly(port, lambda sock: reached.wait(5))
        self.assertEqual(self.secret_filters(), before, "after failed logins")

    def test_a_silent_switch_is_a_timeout_not_a_closed_login(self):
        from netmiko.exceptions import ReadTimeout
        from netmon import termlogin
        for stage, where in ((0, "before User Name:"), (2, "after the password")):
            with self.subTest(where=where):
                port, reached = self.stalling_switch(stage)
                cfg = validate({"collector": {"switch_username": "u", "ssh_port": port, "command_timeout": 3},
                                "subnets": [{"cidr": "10.0.0.0/24"}]})
                sock = socket.create_connection(("127.0.0.1", port), timeout=10)
                before = self.secret_filters()
                with self.assertRaises(ReadTimeout):
                    termlogin.open_shell("127.0.0.1", "cisco_s300", "fixture-user", "right", cfg, 80, 24, sock)
                self.assertEqual(sock.fileno(), -1, "the socket was not closed")
                self.assertEqual(self.secret_filters(), before)

    def test_an_unknown_platform_closes_the_socket(self):
        from netmon import termlogin
        cfg = validate({"collector": {"switch_username": "u", "command_timeout": 20},
                        "subnets": [{"cidr": "10.0.0.0/24"}]})
        a, b = socket.socketpair()
        self.addCleanup(b.close)
        with self.assertRaises(ValueError):
            termlogin.open_shell("127.0.0.1", "cisco_wlc", "fixture-user", "right", cfg, 80, 24, a)
        self.assertEqual(a.fileno(), -1)


if __name__ == "__main__":
    unittest.main()
