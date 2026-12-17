"""`netmon ntp-set`: read-only check of the switches that need NTP. Invented devices and output only."""
import os
import socket
import tempfile
import threading
import unittest
from unittest import mock

from netmon import clock, config, devices, ntpset
from netmon.store import Store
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

    def test_a_lower_privilege_level_is_no_admin_rights(self):
        row = self.check(FakeConn(answers={"show privilege": "Current privilege level is 5"}))
        self.assertEqual((row["result"], row["detail"]), ("No admin rights", "The saved login has privilege level 5, not 15"))
        row = self.check(FakeConn(answers={"show privilege": "Current privilege level is 15"}))
        self.assertEqual((row["result"], row["detail"]), ("OK so far", ""))

    def test_a_privilege_level_that_is_not_shown_is_mentioned(self):
        row = self.check(FakeConn())
        self.assertEqual((row["result"], row["detail"]), ("OK so far", "The switch does not show the privilege level"))

    def test_sntp_configuration_sample_hides_keys_in_any_layout(self):
        row = self.check(FakeConn(answers={"show sntp configuration": "Key ID   Key\n1    John123\nServer : 10.9.0.25"}), samples=True)
        self.assertNotIn("John123", repr(row))
        self.assertIn("Server : 10.9.0.25", row["samples"]["show sntp configuration"])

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


LAST_LINE = "Nothing was changed. Not checked yet: password aging, unsaved changes, time ranges."


class Run(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cfg = make_cfg(data_dir=tmp.name)
        self.store = Store(tmp.name)
        self.lines = []
        self.devices = [dev(), dev(ip="10.0.0.2", hostname="asw-2"), dev(ip="10.0.0.3", hostname="core-1", role="core")]
        self.rows = {}

    def check(self, device, login, cfg, samples=False):
        row = {"ip": device["ip"], "hostname": device["hostname"], "institute": device["institute"], "type": "CBS350 3.5",
               "result": "OK so far", "detail": "", "clock": device["clock"], "samples": {"show privilege": "15"} if samples else {}}
        return {**row, **self.rows.get(device["ip"], {})}

    def run_it(self, check=None, sets=(("set2", "u2", "pw-fixture"),), **kw):
        if self.devices is not None:
            self.store.write({"devices": self.devices}, "latest.json")
        kw = kw or {"every": True}
        with mock.patch.object(ntpset, "check_one", side_effect=check or self.check) as self.checked, \
                mock.patch("netmon.creds.switch_sets", return_value=list(sets)):
            return ntpset.run(self.cfg, out=self.lines.append, **kw)

    def sheet(self):
        from openpyxl import load_workbook
        names = [n for n in os.listdir(self.store.path("ntp")) if n.endswith(".xlsx")]
        self.assertEqual(len(names), 1)
        return list(load_workbook(self.store.path("ntp", names[0])).active.iter_rows(values_only=True))

    def test_report_and_summary(self):
        self.rows["10.0.0.2"] = {"result": "No admin rights", "detail": "no #"}
        self.assertEqual(self.run_it(), 0)
        sheet = self.sheet()
        self.assertEqual(sheet[0], ("Institute", "Switch", "IP", "Type", "Login set", "Result", "Detail", "NTP now",
                                    "Servers now", "Clock off by (s)"))
        self.assertEqual(sheet[1:], [
            ("INST-A", "asw-1", "10.0.0.1", "CBS350 3.5", "set2", "OK so far", None, "Default servers only", "pool.ntp.org", 5),
            ("INST-A", "asw-2", "10.0.0.2", "CBS350 3.5", "set2", "No admin rights", "no #", "Default servers only", "pool.ntp.org", 5)])
        text = "\n".join(self.lines)
        self.assertIn("OK so far: 1", text)
        self.assertIn("No admin rights: 1", text)
        self.assertEqual(self.lines[-1], LAST_LINE)
        with open(self.store.path("audit.log"), encoding="utf-8") as fh:
            self.assertIn("ntp-check switches=2 ok=1 samples=no", fh.read())

    def test_each_switch_gets_only_its_own_login(self):
        self.devices[1]["credentialSet"] = "set9"
        self.run_it()
        self.assertEqual({c.args[0]["ip"]: c.args[1] for c in self.checked.call_args_list},
                         {"10.0.0.1": ("u2", "pw-fixture"), "10.0.0.2": None})

    def test_named_ip_out_of_scope_is_listed(self):
        self.assertEqual(self.run_it(ips=["10.0.0.3", "10.0.0.99"]), 0)
        self.checked.assert_not_called()
        self.assertEqual([(r[2], r[5], r[6]) for r in self.sheet()[1:]],
                         [("10.0.0.3", "Not in scope", "Not an access switch (core)"),
                          ("10.0.0.99", "Not in scope", "Not a switch on the dashboard")])

    def assert_stopped(self, code, text, **kw):
        self.assertEqual(self.run_it(**kw), code)
        self.assertIn(text, "\n".join(self.lines))
        self.checked.assert_not_called()
        self.assertFalse(self.store.running("ntp.lock") and code == 1)

    def test_nothing_to_do(self):
        self.devices = self.devices[2:]
        self.assert_stopped(1, "No switch needs NTP")

    def test_no_snapshot(self):
        self.devices = None
        self.assert_stopped(1, "Run a full discovery with the updated collector first.")

    def test_old_snapshot_without_clock(self):
        for d in self.devices:
            del d["clock"]
        self.assert_stopped(1, "Run a full discovery with the updated collector first.")

    def test_servers_not_set(self):
        self.cfg["ntp"]["servers"] = []
        self.assert_stopped(1, "[ntp] servers")

    def test_unknown_institute(self):
        self.assert_stopped(1, "INST-A", institutes=["NOPE"])

    def test_no_stored_password(self):
        from netmon.creds import CredentialError
        self.store.write({"devices": self.devices}, "latest.json")
        with mock.patch("netmon.creds.switch_sets", side_effect=CredentialError("No switch passwords stored.")):
            self.assertEqual(ntpset.run(self.cfg, every=True, out=self.lines.append), 1)
        self.assertIn("No switch passwords stored.", self.lines)
        self.assertFalse(self.store.running("ntp.lock"))

    def test_busy(self):
        self.store.acquire({}, "run.lock")
        self.assert_stopped(2, "discovery run")
        self.store.release("run.lock")
        self.store.acquire({}, "ntp.lock")
        self.assert_stopped(2, "Another ntp-set")
        self.assertTrue(self.store.running("ntp.lock"), "the other run keeps its lock")

    def test_one_crash_does_not_stop_the_rest(self):
        self.devices.append(dev(ip="10.0.0.4", hostname="asw-4"))

        def check(device, *rest, **kw):
            if device["ip"] == "10.0.0.2":
                raise RuntimeError("boom")
            return self.check(device, *rest, **kw)
        self.assertEqual(self.run_it(check), 0)
        self.assertEqual([r[5] for r in self.sheet()[1:]], ["OK so far", "Could not read", "OK so far"])
        self.assertFalse(self.store.running("ntp.lock"))

    def test_ctrl_c_keeps_what_was_read(self):
        def out(line):
            self.lines.append(line)
            if line.startswith("1/2"):
                raise KeyboardInterrupt
        self.store.write({"devices": self.devices}, "latest.json")
        with mock.patch.object(ntpset, "check_one", side_effect=self.check), \
                mock.patch("netmon.creds.switch_sets", return_value=[("set2", "u2", "p")]):
            self.assertEqual(ntpset.run(self.cfg, every=True, out=out), 1)
        self.assertIn("Stopped. The report has only the switches read so far.", self.lines)
        self.assertGreaterEqual(len(self.sheet()), 2)
        self.assertFalse(self.store.running("ntp.lock"))

    def test_ctrl_c_also_keeps_the_switches_being_read_at_that_moment(self):
        import time

        def slow(device, *rest, **kw):
            if device["ip"] == "10.0.0.2":
                time.sleep(1)
            return self.check(device, *rest, **kw)

        def out(line):
            self.lines.append(line)
            if line.startswith("1/2"):
                raise KeyboardInterrupt
        self.store.write({"devices": self.devices}, "latest.json")
        with mock.patch.object(ntpset, "check_one", side_effect=slow), \
                mock.patch("netmon.creds.switch_sets", return_value=[("set2", "u2", "p")]):
            ntpset.run(self.cfg, every=True, out=out)
        self.assertEqual([r[2] for r in self.sheet()[1:]], ["10.0.0.1", "10.0.0.2"])

    def test_two_runs_in_the_same_minute_keep_both_reports(self):
        with mock.patch.object(ntpset, "stamp", return_value="20261217-1700"):
            self.run_it(samples=True, every=True)
            self.run_it(samples=True, every=True)
        self.assertEqual(sorted(os.listdir(self.store.path("ntp"))),
                         ["check-20261217-1700-2.xlsx", "check-20261217-1700.xlsx", "samples-20261217-1700", "samples-20261217-1700-2"])

    def test_samples_files(self):
        self.assertEqual(self.run_it(every=True, samples=True), 0)
        folder = [n for n in os.listdir(self.store.path("ntp")) if n.startswith("samples-")]
        self.assertEqual(len(folder), 1)
        self.assertEqual(sorted(os.listdir(self.store.path("ntp", folder[0]))), ["CBS350_3.5-10.0.0.1.txt", "CBS350_3.5-10.0.0.2.txt"])
        with open(self.store.path("ntp", folder[0], "CBS350_3.5-10.0.0.1.txt"), encoding="utf-8") as fh:
            self.assertIn("===== show privilege =====\n15\n", fh.read())

    def test_samples_limit(self):
        self.devices = [dev(ip=f"10.0.0.{n}") for n in range(1, 22)]
        self.assert_stopped(1, "at most 20 switches", every=True, samples=True)

    def test_formula_text_is_safe(self):
        self.devices[0]["hostname"] = "=cmd()"
        self.run_it(ips=["10.0.0.1"])
        self.assertEqual(self.sheet()[1][1], "'=cmd()")


if __name__ == "__main__":
    unittest.main()
