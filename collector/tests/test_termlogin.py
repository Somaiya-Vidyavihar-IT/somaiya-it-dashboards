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
        for platform, mode in (("cisco_s300", "inband"), ("cisco_ios", "password"), ("cisco_nxos", "password")):
            with self.subTest(platform=platform):
                self.seen["lines"].clear()
                shell = self.open(platform, mode)
                self.read_until(shell, fake.PROMPT)
                shell.channel.send("show version\n")
                self.assertIn("Version: 3.2.1.1", self.read_until(shell, "Version"))
                self.assertEqual([l for l in self.seen["lines"] if l.lower().startswith("terminal")], [])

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


if __name__ == "__main__":
    unittest.main()
