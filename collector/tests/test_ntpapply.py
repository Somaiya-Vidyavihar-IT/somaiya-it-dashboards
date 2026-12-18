"""ntpapply.apply_one: one switch, step by step, on the fake switch of tests/ntp_switch.py with fake time.
Invented names and 10.x addresses only."""
import logging
import os
import tempfile
import threading
import time
import unittest
from unittest import mock

import paramiko

from netmon import config, ntpapply, ntpcmd, ntpread, ntpset
from netmon.store import Store
from tests.ntp_switch import A, ARCHIVE, B, OTHER, SERVERS, TYPES, FakeSwitch, serve

REFUSED = "% Unrecognized command"
READS = ntpset.SHOWS | {f"ping {A}", f"ping {B}"}


def make_cfg(data_dir, **collector):
    return config.validate({"collector": {"switch_username": "u", "command_timeout": 20, "data_dir": data_dir, **collector},
                            "subnets": [{"cidr": "10.0.0.0/24"}], "ntp": {"servers": SERVERS}})


def clock_reads(fake, first=False):
    if fake.family == "ios":
        return ["show clock detail", "show ntp status", "show ntp associations"]
    return ["show clock", "show sntp status"] + (["show sntp configuration"] if first and fake.family == "sg1" and not fake.hosts() else [])


def the_plan(fake):
    return ntpcmd.plan(fake.platform, fake.version, ntpread.time_lines(fake.running()), SERVERS)


def expected(fake, polls=3):
    """Every line a good run sends, in order. Call before the run."""
    ios = fake.family == "ios"
    p = the_plan(fake)
    reads = (["show privilege"] + clock_reads(fake, first=True) + ([] if ios else ["show passwords configuration"])
             + ["show time-range", "show running-config", "show startup-config"] + ([ARCHIVE] if ios else []) + [f"ping {A}", f"ping {B}"])
    aging = [] if ios or fake.aging == 0 else ["configure terminal", "passwords aging 0", "end", "show passwords configuration",
                                              "show running-config", "write memory", "Y", "show startup-config"]
    ntp = ["configure terminal", *p.set, "end", "show running-config"]
    save = ["show privilege", "show running-config", p.save[0], "\n" if ios else "Y", "show startup-config"]
    return reads + aging + ntp + clock_reads(fake) * polls + save


def change_during_wait(change):
    """A hook: someone changes the running configuration at the second poll."""
    polls = []

    def hook(sw, cmd):
        if cmd == "show sntp status" and sw.on:
            polls.append(cmd)
            if len(polls) == 2:
                change(sw)
    return hook


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.data, self.cfg = tmp.name, make_cfg(tmp.name)
        self.stop, self.lines = threading.Event(), []

    def switch(self, kind="SG350 2.5", **attrs):
        fake = FakeSwitch(kind)
        for key, value in attrs.items():
            setattr(fake, key, value)
        return fake

    def apply(self, fake, login=("u", "pw-fixture"), version=None, ip="10.0.0.1"):
        device = {"ip": ip, "hostname": "asw-1", "platform": fake.platform, "version": version or fake.version}
        out = ntpapply.apply_one(device, login, self.cfg, self.stop, self.log, connect=fake.connect, sleep=fake.vm.sleep,
                                 now=fake.vm.now, by="tester")
        if out.held is not None:
            self.addCleanup(out.held.close)
        return out

    def log(self, ip, kind, text):
        self.lines.append((ip, kind, text))

    def journal(self):
        return Store(self.data).read("state", "ntp-journal.json", default={}) or {}

    def only_reads(self, fake):
        self.assertEqual([c for c in fake.received if c not in READS], [])

    def assertSkipped(self, out, detail, fake):
        self.assertEqual((out.result, out.detail), ("Skipped", detail))
        self.only_reads(fake)
        self.assertIsNone(out.held)
        self.assertEqual(self.journal(), {})
        self.assertTrue(all(s.closed for s in fake.sessions))


class GoodRun(Base):
    def test_each_type_receives_exactly_these_lines(self):
        self.assertEqual(len(TYPES), 14)
        for kind in TYPES:
            with self.subTest(kind):
                fake, self.lines = self.switch(kind), []
                want, offset_before = expected(fake), fake.clock_off
                out = self.apply(fake)
                self.assertEqual((out.result, out.detail), ("Done", ""))
                self.assertEqual(fake.received, want)
                self.assertEqual(fake.unknown, [])
                self.assertEqual(fake.ours(), SERVERS)
                saved = "\n".join(fake.startup)
                self.assertIn(A, saved)
                self.assertIn(B, saved)
                self.assertEqual(out.aging_before, TYPES[kind][3])
                self.assertAlmostEqual(out.clock_before, offset_before, delta=2)
                self.assertIsNone(out.held)
                self.assertEqual(self.journal(), {})
                self.assertTrue(all(s.closed for s in fake.sessions))
                sent = [t for ip, k, t in self.lines if k == "sent"]
                self.assertEqual(sent, [c if c != "\n" else "(Enter)" for c in want])
                self.assertNotIn("pw-fixture", repr(self.lines) + repr(out))

    def test_old_servers_are_reported(self):
        out = self.apply(self.switch("SG300 1.4"))
        self.assertEqual((out.result, out.servers_before), ("Done", ["10.1.1.1"]))
        out = self.apply(self.switch("SG350 2.5"))
        self.assertIn("pool.ntp.org", out.servers_before)

    def test_catalyst_noise_is_not_a_change(self):
        fake = self.switch("C9200L 17.9")
        out = self.apply(fake)
        self.assertEqual(out.result, "Done")
        self.assertIn("ntp clock-period 36029", fake.running())  # appeared after the sync, like a real Catalyst

    def test_a_slow_save_is_read_to_the_prompt(self):
        fake = self.switch("CBS350 3.5", slow_save=True)
        self.assertEqual(self.apply(fake).result, "Done")

    def test_a_backup_server_without_ping_is_a_note(self):
        fake = self.switch(ping={A: True, B: False})
        out = self.apply(fake)
        self.assertEqual(out.result, "Done")
        self.assertIn(f"Backup NTP server {B} did not answer a ping", out.detail)


class Aging(Base):
    def test_aging_is_off_read_back_and_saved_before_the_first_clock_line(self):
        fake = self.switch("SG350 2.5")
        p = the_plan(fake)
        self.assertEqual(self.apply(fake).result, "Done")
        first_clock_line = fake.received.index(p.set[0])
        startup_read = fake.received.index("show startup-config", fake.received.index("Y"))
        self.assertLess(startup_read, first_clock_line)
        self.assertIn("passwords aging 0", fake.saves[0])
        self.assertFalse([line for line in fake.saves[0] if A in line])
        self.assertEqual(fake.aging, 0)

    def test_aging_already_off_sends_no_aging_line_and_saves_once(self):
        fake = self.switch("CBS350 3.5")
        self.assertEqual(self.apply(fake).result, "Done")
        self.assertFalse([c for c in fake.received if c.startswith("passwords")])
        self.assertEqual(len(fake.saves), 1)

    def check_put_back(self, fake, out, detail_part, saves=0):
        p = the_plan(fake)
        self.assertEqual(out.result, "Skipped")
        self.assertIn(detail_part, out.detail)
        self.assertIn("passwords aging 180", fake.received)
        self.assertGreater(fake.received.index("passwords aging 180"), fake.received.index("passwords aging 0"))
        self.assertFalse([c for c in fake.received if c in p.set], "no clock line was sent")
        self.assertEqual(len(fake.saves), saves)
        self.assertEqual(self.journal(), {})
        self.assertEqual(out.aging_before, 180)

    def test_aging_still_on_after_the_command_is_put_back(self):
        fake = self.switch(aging_sticks=False)
        self.check_put_back(fake, self.apply(fake), "Password aging still on")

    def test_a_refused_aging_line_is_put_back(self):
        fake = self.switch(refuse={"passwords aging 0": REFUSED})
        self.check_put_back(fake, self.apply(fake), "refused")
        self.assertEqual(fake.aging, 180)

    def test_an_unconfirmed_aging_save_is_put_back_and_not_saved_again(self):
        fake = self.switch(fail_saves={1})
        out = self.apply(fake)
        self.check_put_back(fake, out, "not confirmed", saves=1)
        self.assertEqual(fake.received.count("write memory"), 1)
        self.assertEqual(fake.aging, 180)

    def test_another_change_before_the_aging_save_is_never_saved(self):
        def someone(sw, cmd):
            if cmd == "passwords aging 0":
                sw.extra.append("vlan 99")
        fake = self.switch(hooks=[someone])
        self.check_put_back(fake, self.apply(fake), "unexpected")
        self.assertNotIn("write memory", fake.received)

    def test_put_back_refused_too_needs_a_person(self):
        fake = self.switch(aging_sticks=False, refuse={"passwords aging 180": REFUSED})
        out = self.apply(fake)
        self.assertEqual(out.result, "Needs a person")
        self.assertIsNotNone(out.held)
        self.assertEqual(self.journal()["10.0.0.1"]["step"], "aging")


class Skips(Base):
    def test_no_saved_login(self):
        fake = self.switch()
        self.assertSkipped(self.apply(fake, login=None), "No saved login", fake)
        self.assertEqual(fake.connects, 0)

    def test_login_problems(self):
        for outcome, detail in (("auth", "Login failed: SSH authentication failed"), ("timeout", "Login failed: SSH timed out"),
                                ("expired", "Password already expired"), ("expired-flag", "Password already expired"),
                                ("user", "No admin rights: the login does not reach the # prompt"),
                                ("level5", "No admin rights: privilege level 5, not 15")):
            with self.subTest(outcome):
                fake = self.switch(logins=[outcome])
                self.assertSkipped(self.apply(fake), detail, fake)
                self.assertEqual(fake.connects, 1)

    def test_main_server_not_reached(self):
        fake = self.switch(ping={A: False, B: True})
        self.assertSkipped(self.apply(fake), f"The switch does not reach the main NTP server {A} (no ping reply)", fake)
        fake = self.switch(ping={A: REFUSED, B: True})
        self.assertSkipped(self.apply(fake), f"The ping to the main NTP server {A} was not recognised", fake)
        fake = self.switch("C1000 15.2", ping={A: False, B: True})
        self.assertSkipped(self.apply(fake), f"The switch does not reach the main NTP server {A} (no ping reply)", fake)

    def test_a_reader_that_cannot_tell_skips(self):
        cases = [
            ("SG350 2.5", "passwords", lambda: "Passwords aging is sleeping.", "Could not read the password aging setting"),
            ("SG350 2.5", "time_range", lambda: REFUSED, "Could not read the time ranges"),
            ("SG350 2.5", "time_range", lambda: "", "Could not read the time ranges"),
            ("SG350 2.5", "clock_text", lambda: "the clock is fine", "Could not read the clock and NTP state"),
            ("SG350 2.5", "sntp_status", lambda: "something new", "Could not read the clock and NTP state"),
            ("SG350 2.5", "running", lambda: REFUSED, "Could not read the running configuration"),
            ("C1000 15.2", "archive", lambda: "% Invalid input detected at '^' marker.", "Could not compare the running and the saved configuration"),
        ]
        for kind, name, answer, detail in cases:
            with self.subTest(detail):
                fake = self.switch(kind)
                setattr(fake, name, answer)
                self.assertSkipped(self.apply(fake), detail, fake)
        fake = self.switch()
        fake.startup = [REFUSED]
        self.assertSkipped(self.apply(fake), "Could not compare the running and the saved configuration", fake)

    def test_time_ranges(self):
        for kind in ("SG350 2.5", "C9200L 17.9"):
            fake = self.switch(kind, time_ranges=True)
            self.assertSkipped(self.apply(fake), "Uses time ranges: by hand", fake)

    def test_unsaved_changes(self):
        for kind in ("SG350 2.5", "SG300 1.3", "C9200L 17.18"):
            with self.subTest(kind):
                fake = self.switch(kind)
                fake.extra.append("vlan 99")
                self.assertSkipped(self.apply(fake), "Has unsaved changes: someone must look first", fake)

    def saved_extra(self, kind, line):
        fake = self.switch(kind)
        fake.extra.append(line)
        fake.startup = fake.saved_lines()
        return fake

    def test_ntp_authentication(self):
        for kind, line in (("SG300 1.4", "sntp authenticate"), ("SG350 2.5", "encrypted sntp authentication-key 1 md5 AbCdEf=="),
                           ("CBS350 3.5", "sntp trusted-key 1"), ("C9200L 17.9", "ntp authenticate")):
            with self.subTest(line):
                fake = self.saved_extra(kind, line)
                self.assertSkipped(self.apply(fake), "Uses NTP authentication: by hand", fake)

    def test_unusual_settings_or_firmware(self):
        fake = self.saved_extra("SG350 2.5", "clock summer-time IST recurring")
        self.assertSkipped(self.apply(fake), "Unusual NTP settings: by hand", fake)
        fake = self.switch()
        self.assertSkipped(self.apply(fake, version="9.9 beta"), "Unusual firmware text", fake)

    def test_already_done(self):
        for kind in ("SG350 2.5", "SG300 1.4", "SG300 1.2", "C9200L 17.9"):
            with self.subTest(kind):
                fake = self.switch(kind)
                fake.presync()
                out = self.apply(fake)
                self.assertEqual((out.result, out.detail), ("Already done", ""))
                self.only_reads(fake)
                self.assertEqual(self.journal(), {})

    def test_stopped_before_the_start(self):
        fake = self.switch()
        self.stop.set()
        self.assertSkipped(self.apply(fake), "Stopped before any change", fake)
        self.assertEqual(fake.connects, 0)

    def test_stopped_while_reading(self):
        fake = self.switch(hooks=[lambda sw, cmd: cmd == f"ping {B}" and self.stop.set()])
        self.assertSkipped(self.apply(fake), "Stopped before any change", fake)

    def test_a_stop_after_the_first_change_does_not_stop_the_switch(self):
        fake = self.switch(hooks=[lambda sw, cmd: cmd == "passwords aging 0" and self.stop.set()])
        self.assertEqual(self.apply(fake).result, "Done")


class Refused(Base):
    def test_any_refused_line_of_any_type_is_undone(self):
        for kind in TYPES:
            for line in the_plan(self.switch(kind)).set:
                with self.subTest(kind=kind, line=line):
                    fake = self.switch(kind)
                    fake.refuse = {line: fake.refused_text()}
                    time_before, aging_saves = fake.model.shown(), 0 if fake.aging in (0, None) else 1
                    out = self.apply(fake)
                    self.assertEqual(out.result, "Undone")
                    self.assertEqual(out.detail, f"Line refused: {line}" + (". Password aging stays off." if aging_saves else ""))
                    self.assertEqual(fake.received[fake.received.index(line) + 1], "end")
                    self.assertEqual(fake.model.shown(), time_before)
                    self.assertEqual(len(fake.saves), aging_saves)
                    self.assertEqual(fake.unknown, [])
                    self.assertIsNone(out.held)
                    self.assertEqual(self.journal(), {})
                    self.assertTrue(all(s.closed for s in fake.sessions))

    def test_the_refusal_words(self):
        line = "clock timezone IST +5 minutes 30"
        for answer in ("% bad parameter value", "Bad parameter value", "Wrong number of parameters", "% Incomplete command",
                       "% Ambiguous command", "Invalid input detected", "\n% something new\n", "unrecognized command"):
            with self.subTest(answer):
                out = self.apply(self.switch("CBS350 3.5", refuse={line: answer}))
                self.assertEqual(out.result, "Undone")
        self.assertEqual(self.apply(self.switch("CBS350 3.5", refuse={line: "\nWarning text\n"})).result, "Done")

    def test_catalyst_time_zone_refused_is_undone_without_a_second_form(self):
        fake = self.switch("C9200L 17.18", refuse={"clock timezone IST 5 30": "% Invalid input detected at '^' marker."})
        out = self.apply(fake)
        self.assertEqual((out.result, out.detail), ("Undone", "Line refused: clock timezone IST 5 30"))
        self.assertEqual(fake.received.count("clock timezone IST 5 30"), 1)  # no second form; the old zone was the same text

    def test_a_refused_undo_line_needs_a_person(self):
        fake = self.switch(refuse={"clock timezone IST +5 minutes 30": REFUSED, "sntp server default": REFUSED})
        out = self.apply(fake)
        self.assertEqual(out.result, "Needs a person")
        self.assertIn("sntp server default", out.detail)
        self.assertIsNotNone(out.held)
        self.assertFalse(fake.sessions[0].closed)
        self.assertEqual(self.journal()["10.0.0.1"]["step"], "undo")
        self.assertEqual(len(fake.saves), 1)  # the aging save only


class Sync(Base):
    def assertUndone(self, fake, out, reason):
        self.assertEqual(out.result, "Undone")
        self.assertIn("Not synchronised within 20 minutes", out.detail)
        self.assertIn(reason, out.detail)
        self.assertEqual(fake.ours(), [])
        self.assertEqual(len(fake.saves), 1 if TYPES[fake.kind][3] else 0)  # the aging save only
        self.assertEqual(self.journal(), {})

    def test_no_sync_in_20_minutes(self):
        fake = self.switch(never_sync=True)
        out = self.apply(fake)
        self.assertUndone(fake, out, "Not synchronised")
        self.assertEqual(fake.vm.slept, [30] * 40)
        self.assertIn("Password aging stays off", out.detail)

    def test_synchronised_months_ago(self):
        self.assertUndone(*self.run_it("SG350 2.5", stale=True), "No answer from our server since")
        self.assertUndone(*self.run_it("SG300 1.2", stale=True), "No answer from our server since")
        self.assertUndone(*self.run_it("C9200L 17.9", stale=True), "No answer from our server for 200d")

    def run_it(self, kind, **attrs):
        fake = self.switch(kind, **attrs)
        return fake, self.apply(fake)

    def test_the_wrong_server_in_use(self):
        self.assertUndone(*self.run_it("CBS350 3.4", wrong_server=True), f"Synchronised to another server ({OTHER})")
        self.assertUndone(*self.run_it("C1000 15.2", wrong_server=True), f"Synchronised to another server ({OTHER})")

    def test_the_clock_5_minutes_off(self):
        self.assertUndone(*self.run_it("SG300 1.3", off_after=300), "Clock 300 s off")
        self.assertUndone(*self.run_it("C9200L 17.18", off_after=-300), "Clock 300 s off")

    def flaky(self, pattern):
        reads = []

        def hook(sw, cmd):
            if cmd == "show sntp status" and sw.on:
                reads.append(cmd)
                sw.never_sync = pattern[min(len(reads), len(pattern)) - 1] == "-"
        return hook

    def test_two_good_answers_in_a_row(self):
        fake = self.switch(sync_after=1, hooks=[self.flaky("+-++")])
        self.assertEqual(self.apply(fake).result, "Done")
        self.assertEqual(fake.vm.slept, [30] * 4)
        fake = self.switch(sync_after=1, hooks=[self.flaky("+-" * 30)])
        self.assertEqual(self.apply(fake).result, "Undone")


class NewLogin(Base):
    def test_a_failed_new_login_holds_the_first_session(self):
        for kind in ("SG350 2.5", "C9200L 17.9"):
            with self.subTest(kind):
                fake = self.switch(kind, expire_on_jump=True)
                p = the_plan(fake)
                out = self.apply(fake)
                self.assertEqual(out.result, "Needs a person")
                self.assertIn("first session is kept open", out.detail)
                self.assertEqual(fake.connects, 4)
                self.assertEqual(fake.vm.slept.count(10), 2)
                self.assertEqual(fake.vm.slept[-2:], [10, 10])
                self.assertFalse(fake.sessions[0].closed)
                self.assertFalse([c for c in fake.received[fake.received.index(p.set[-1]):] if c in p.undo + p.save + ["Y"]])
                self.assertEqual(len(fake.saves), 0 if kind.startswith("C9") else 1)
                self.assertEqual(self.journal()["10.0.0.1"]["step"], "new login")
                held = out.held
                self.assertIn(":", held.send("show clock" if kind.startswith("SG") else "show clock detail"))
                self.assertIn(("10.0.0.1", "sent", "show clock" if kind.startswith("SG") else "show clock detail"), self.lines)
                self.assertFalse(held.retry_login())
                fake.expired = False
                self.assertTrue(held.retry_login())
                self.assertFalse(fake.sessions[0].closed)
                held.close()
                self.assertTrue(fake.sessions[0].closed)

    def test_the_new_login_must_reach_admin_rights_without_a_password_question(self):
        for outcome in ("user", "level5", "expired-flag", "expired", "auth"):
            with self.subTest(outcome):
                fake = self.switch("CBS350 3.5", logins=["ok", outcome, outcome, outcome])
                out = self.apply(fake)
                self.assertEqual(out.result, "Needs a person")
                self.assertIsNotNone(out.held)

    def test_the_second_try_works(self):
        fake = self.switch(logins=["ok", "auth"])
        self.assertEqual(self.apply(fake).result, "Done")
        self.assertEqual((fake.connects, fake.vm.slept.count(10)), (3, 1))


class BeforeSave(Base):
    def test_a_line_added_during_the_wait_is_not_saved(self):
        fake = self.switch(hooks=[change_during_wait(lambda sw: sw.extra.append("vlan 99"))])
        out = self.apply(fake)
        self.assertEqual((out.result, out.detail), ("Works, not saved", "1 unexpected line in the running configuration: not saved"))
        self.assertEqual(len(fake.saves), 1)
        self.assertEqual(self.journal()["10.0.0.1"]["step"], "save")
        self.assertIsNone(out.held)
        self.assertTrue(all(s.closed for s in fake.sessions))

    def test_a_line_removed_during_the_wait_is_not_saved(self):
        fake = self.switch()
        fake.extra.extend(["vlan 98", "vlan 97"])
        fake.startup = fake.saved_lines()
        fake.hooks = [change_during_wait(lambda sw: sw.extra.clear())]
        out = self.apply(fake)
        self.assertEqual((out.result, out.detail), ("Works, not saved", "2 unexpected lines in the running configuration: not saved"))

    def test_an_unconfirmed_final_save(self):
        fake = self.switch(fail_saves={2})
        out = self.apply(fake)
        self.assertEqual(out.result, "Works, not saved")
        self.assertIn("Save not confirmed", out.detail)
        self.assertEqual(self.journal()["10.0.0.1"]["step"], "save")

    def test_an_unexpected_save_question_is_not_answered(self):
        for kind in ("CBS350 3.5", "C1000 15.2"):
            with self.subTest(kind):
                fake = self.switch(kind)
                p = the_plan(fake)
                with mock.patch("tests.ntp_switch.SG_QUESTION", "Proceed? [confirm]"), \
                        mock.patch("tests.ntp_switch.IOS_QUESTION", "Destination file? "):
                    out = self.apply(fake)
                self.assertEqual(out.result, "Works, not saved")
                self.assertEqual(fake.received[-1], p.save[0])
                self.assertEqual(fake.saves, [])
                self.assertTrue(all(s.closed for s in fake.sessions))


class Drops(Base):
    def test_a_drop_at_any_command_is_survived(self):
        for kind in ("SG350 2.5", "SG300 1.3", "C9200L 17.9"):
            good = expected(self.switch(kind))
            p = the_plan(self.switch(kind))
            for k in range(1, len(good)):
                with self.subTest(kind=kind, at=k, command=good[k]):
                    fake = self.switch(kind, drop_at=k)
                    out = self.apply(fake)
                    self.assertEqual((out.result, out.detail), ("Done", ""))
                    self.assertEqual(fake.ours(), SERVERS)
                    self.assertIn(A, "\n".join(fake.startup))
                    for line in p.set:
                        self.assertEqual(fake.received.count(line), 2 if line == good[k] else 1, line)
                    self.assertEqual(self.journal(), {})

    def test_a_drop_during_the_first_login_is_a_login_problem(self):
        fake = self.switch(drop_at=0)
        out = self.apply(fake)
        self.assertEqual(out.result, "Skipped")
        self.assertTrue(out.detail.startswith("Login failed"))

    def test_no_new_login_before_any_change_skips(self):
        fake = self.switch(drop_at=5, logins=["ok", "auth"])
        out = self.apply(fake)
        self.assertEqual(out.result, "Skipped")
        self.assertIn("the new login failed", out.detail)
        self.only_reads(fake)

    def test_no_new_login_after_a_change_needs_a_person(self):
        fake = self.switch()
        fake.drop_at = expected(fake).index(the_plan(fake).set[0])
        fake.logins = ["ok", "auth"]
        out = self.apply(fake)
        self.assertEqual(out.result, "Needs a person")
        self.assertIsNone(out.held)
        self.assertIn("No session is open", out.detail)
        self.assertEqual(self.journal()["10.0.0.1"]["step"], "ntp")


class Journal(Base):
    def test_an_entry_before_each_step_and_none_after_done(self):
        seen = []
        fake = self.switch()
        p = the_plan(fake)
        marks = {"passwords aging 0": "aging", p.set[0]: "ntp", "write memory": None}

        def hook(sw, cmd):
            entry = self.journal().get("10.0.0.1")
            seen.append((cmd, entry and entry["step"]))
            if entry:
                self.assertEqual(entry["by"], "tester")
                self.assertRegex(entry["since"], r"^2026-12-17T\d\d:\d\d:\d\dZ$")
        fake.hooks = [hook]
        self.assertEqual(self.apply(fake).result, "Done")
        steps = dict((cmd, step) for cmd, step in seen if cmd in marks)
        self.assertEqual(steps["passwords aging 0"], "aging")
        self.assertEqual(steps[p.set[0]], "ntp")
        self.assertEqual([s for c, s in seen if c == "write memory"], ["aging", "save"])
        self.assertIn("wait", [s for c, s in seen if c == "show sntp status"])
        self.assertEqual([s for c, s in seen if c == "show privilege"][-1], "new login")
        self.assertEqual(seen[0][1], None)
        self.assertEqual(self.journal(), {})

    def test_concurrent_switches_keep_each_others_entries(self):
        real_read = Store.read

        def slow_read(store, *parts, default=None):
            value = real_read(store, *parts, default=default)
            time.sleep(0.005)
            return value
        fakes = []
        for n in range(5):
            fake = self.switch()
            fake.hooks = [change_during_wait(lambda sw: sw.extra.append("vlan 99"))]
            fakes.append(fake)
        outs = {}
        with mock.patch.object(Store, "read", slow_read):
            threads = [threading.Thread(target=lambda n=n: outs.__setitem__(n, self.apply(fakes[n], ip=f"10.0.0.{n + 1}")))
                       for n in range(5)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
        self.assertEqual({o.result for o in outs.values()}, {"Works, not saved"})
        self.assertEqual(sorted(self.journal()), [f"10.0.0.{n + 1}" for n in range(5)])

    def test_an_unreadable_journal_is_never_overwritten(self):
        os.makedirs(os.path.join(self.data, "state"), exist_ok=True)
        with open(os.path.join(self.data, "state", "ntp-journal.json"), "w") as fh:
            fh.write("{not json")
        fake = self.switch()
        out = self.apply(fake)
        self.assertEqual(out.result, "Skipped")
        self.only_reads(fake)
        with open(os.path.join(self.data, "state", "ntp-journal.json")) as fh:
            self.assertEqual(fh.read(), "{not json")


class OverRealSsh(Base):
    """netmiko itself against the fake behind SSH: configuration mode and the save questions."""
    host_key = None

    @classmethod
    def setUpClass(cls):
        cls.host_key = paramiko.RSAKey.generate(2048)

    def run_ssh(self, kind, mode):
        quiet = logging.getLogger("paramiko")  # the Catalyst driver's logout aborts the TCP connection; paramiko logs it
        self.addCleanup(quiet.setLevel, quiet.level)
        quiet.setLevel(logging.CRITICAL)
        fake = self.switch(kind)
        want = [c if c != "\n" else "" for c in expected(fake)]
        sock = serve(fake, self.host_key, mode)
        self.addCleanup(sock.close)
        cfg = make_cfg(self.data, ssh_port=sock.getsockname()[1])
        device = {"ip": "127.0.0.1", "hostname": "asw-1", "platform": fake.platform, "version": fake.version}
        out = ntpapply.apply_one(device, ("fixture-user", "right"), cfg, self.stop, self.log, sleep=fake.vm.sleep,
                                 now=fake.vm.now, by="tester")
        self.assertEqual((out.result, out.detail), ("Done", ""))
        self.assertEqual([c for c in fake.received if not c.startswith("terminal ")], want)
        self.assertEqual(len(fake.saves), 2 if TYPES[kind][3] else 1)
        self.assertNotIn("'right'", repr(self.lines))

    def test_sg350_with_aging_over_ssh(self):
        self.run_ssh("SG350 2.5", "inband")

    def test_catalyst_over_ssh(self):
        self.run_ssh("C9200L 17.9", "password")


if __name__ == "__main__":
    unittest.main()
