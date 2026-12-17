"""`netmon ntp-set`: read-only check of the switches that need NTP. Invented devices and output only."""
import socket
import threading
import unittest
from unittest import mock

from netmon import clock, config, devices, ntpset
from netmon.sx import PasswordExpired
from tests.test_ntpselect import dev

SERVERS = ["10.9.0.25", "10.9.0.26"]
CLOCK = " 10:00:05 IST(UTC+5:30)  Dec 17 2026\nTime source is RTC\n"
STATUS = ("Clock is unsynchronized\n\nUnicast servers:\nServer          : pool.ntp.org\n  Source        : Static\n"
          "  Status        : Down\n")


def make_cfg(**collector):
    return config.validate({"collector": {"switch_username": "u", "command_timeout": 20, **collector},
                            "subnets": [{"cidr": "10.0.0.0/24"}], "ntp": {"servers": SERVERS}})


class FakeConn:
    """A logged-in switch: answers by command, "% Unrecognized command" for the rest."""
    def __init__(self, prompt="asw-1#", expired=False, answers=None, fail_on=None):
        self.prompt, self.password_expired, self.fail_on = prompt, expired, fail_on
        self.answers = {"show clock": CLOCK, "show sntp status": STATUS, **(answers or {})}
        self.sent, self.closed = [], 0

    def find_prompt(self):
        return self.prompt

    def send_command(self, cmd, read_timeout=None):
        self.sent.append(cmd)
        if cmd == self.fail_on:
            raise OSError("Socket is closed")
        return self.answers.get(cmd, "% Unrecognized command")

    def disconnect(self):
        self.closed += 1


class CheckOne(unittest.TestCase):
    def check(self, conn, login=("u", "pw-fixture"), samples=False, device=None):
        effect = {"side_effect": conn} if isinstance(conn, Exception) else {"return_value": conn}
        with mock.patch.object(devices, "_connect", **effect) as self.connect:
            return ntpset.check_one(device or dev(), login, make_cfg(), samples)

    def test_admin_prompt_is_ok_so_far(self):
        conn = FakeConn()
        row = self.check(conn)
        self.assertEqual((row["result"], row["type"], row["ip"], row["hostname"]), ("OK so far", "CBS350 3.5", "10.0.0.1", "asw-1"))
        self.assertEqual(row["clock"]["ntp"], "default-only")
        self.assertEqual((conn.closed, row["samples"]), (1, {}))

    def test_user_prompt_is_no_admin_rights(self):
        conn = FakeConn(prompt="asw-1>")
        row = self.check(conn, samples=True)
        self.assertEqual(row["result"], "No admin rights")
        self.assertNotIn("show running-config", conn.sent)
        self.assertEqual(conn.closed, 1)

    def test_expired_password(self):
        self.assertEqual(self.check(FakeConn(expired=True))["result"], "Password expired")
        self.assertEqual(self.check(PasswordExpired("the switch asks to change it"))["result"], "Password expired")

    def test_failed_login_tries_nothing_else(self):
        from netmiko.exceptions import NetmikoAuthenticationException
        row = self.check(NetmikoAuthenticationException("no"))
        self.assertEqual((row["result"], row["detail"]), ("Login failed", devices.AUTH_FAILED))
        self.assertEqual(self.connect.call_count, 1)

    def test_no_saved_login(self):
        self.assertEqual(self.check(FakeConn(), login=None)["result"], "No saved login")
        self.connect.assert_not_called()

    def test_drop_half_way(self):
        conn = FakeConn(fail_on="show sntp status")
        row = self.check(conn, samples=True)
        self.assertEqual(row["result"], "Could not read")
        self.assertIn("show sntp status", row["detail"])
        self.assertEqual((conn.closed, conn.sent[-1]), (1, "show sntp status"))

    def test_unknown_ntp_state_is_not_ok(self):
        row = self.check(FakeConn(answers={"show sntp status": "something new"}))
        self.assertEqual(row["result"], "Could not read")

    def test_samples_are_cleaned(self):
        conn = FakeConn(answers={"show running-config": "snmp-server community s3cretRO ro\nsntp server 10.9.0.25 poll",
                                 "show passwords configuration": "Passwords aging is enabled with aging time 180 days."})
        row = self.check(conn, samples=True)
        self.assertNotIn("s3cretRO", repr(row))
        self.assertNotIn("pw-fixture", repr(row))
        self.assertIn("sntp server 10.9.0.25 poll", row["samples"]["show running-config"])
        self.assertIn("180 days", row["samples"]["show passwords configuration"])
        self.assertEqual(sorted(row["samples"]), sorted(ntpset.commands("cisco_s300", SERVERS)))

    def test_a_refused_sample_is_kept(self):
        row = self.check(FakeConn(), samples=True)
        self.assertEqual(row["samples"]["show time-range"], "% Unrecognized command")
        self.assertEqual(row["result"], "OK so far")

    def test_a_drop_during_the_samples_keeps_what_was_read(self):
        row = self.check(FakeConn(fail_on="show running-config"), samples=True)
        self.assertEqual(row["result"], "OK so far")
        self.assertIn("show running-config", row["detail"])
        self.assertIn("show time-range", row["samples"])
        self.assertNotIn("show startup-config", row["samples"])


class ReadOnly(unittest.TestCase):
    def test_every_command_is_show_or_ping_to_our_servers(self):
        for platform in ("cisco_s300", "cisco_ios"):
            for cmd in ntpset.commands(platform, SERVERS) + [c for _, c in clock.COMMANDS[platform]]:
                with self.subTest(cmd):
                    self.assertTrue(ntpset.allowed(cmd, SERVERS))
                    self.assertTrue(cmd.startswith("show ") or cmd in ("ping 10.9.0.25", "ping 10.9.0.26"))

    def test_nothing_else_is_sent(self):
        conn = FakeConn()
        guarded = ntpset.ReadOnly(conn, SERVERS)
        for cmd in ("configure terminal", "write memory", "show clock\nreload", "ping 10.1.1.1", "passwords aging 0", ""):
            with self.subTest(cmd), self.assertRaises(ValueError):
                guarded.send_command(cmd, read_timeout=5)
        self.assertEqual(conn.sent, [])


class EndToEnd(unittest.TestCase):
    def test_real_login_code_against_the_fake_switch(self):
        import paramiko
        from tests.test_sx_live import serve_one
        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        sock.listen(1)
        self.addCleanup(sock.close)
        threading.Thread(target=serve_one, args=(sock, "inband", paramiko.RSAKey.generate(2048), None), daemon=True).start()
        row = ntpset.check_one(dev(ip="127.0.0.1"), ("fixture-user", "right"), make_cfg(ssh_port=sock.getsockname()[1]), True)
        self.assertEqual(row["result"], "Could not read")  # logged in; this switch knows no clock commands
        self.assertNotIn("'right'", repr(row))


if __name__ == "__main__":
    unittest.main()
