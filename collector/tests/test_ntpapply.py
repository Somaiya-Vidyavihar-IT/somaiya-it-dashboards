"""ntpapply.apply_one: one switch, step by step, on the fake switch of tests/ntp_switch.py with fake time.
Invented names and 10.x addresses only."""
import logging
import os
import re
import tempfile
import threading
import time
import unittest
from unittest import mock

import paramiko

from netmon import config, ntpapply, ntpcmd, ntpread, ntpset
from netmon.store import Store
from tests.ntp_switch import A, ARCHIVE, B, OLD, OTHER, SERVERS, TYPES, FakeSwitch, serve
from tests.test_ntpcmd import GONE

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
    save = ["show privilege", "show running-config", "show startup-config", p.save[0], "\n" if ios else "Y", "show startup-config"]
    return reads + aging + ntp + clock_reads(fake) * polls + save


TWO_PORTS = ["interface gi1/0/2", " shutdown", "!", "interface gi1/0/3", " switchport access vlan 10", "!"]


def with_ports(fake):
    fake.extra[:] = TWO_PORTS
    fake.startup = fake.saved_lines()
    return fake


def moved(sw):
    """Someone moves `shutdown` to the other port and the VLAN with it: the same lines, in other places."""
    sw.extra[:] = ["interface gi1/0/2", " switchport access vlan 10", "!", "interface gi1/0/3", " shutdown", "!"]


def edited(sw):
    sw.extra[4] = " switchport access vlan 20"


def change_during_wait(change):
    """A hook: someone changes the running configuration at the second poll."""
    polls = []

    def hook(sw, cmd):
        if cmd in ("show sntp status", "show ntp status") and sw.on:
            polls.append(cmd)
            if len(polls) == 2:
                change(sw)
    return hook


def change_after_new_login(line):
    """A hook: someone adds `line` before the first read of a new login that follows a save."""
    def hook(sw, cmd):
        if cmd == "show privilege" and len(sw.sessions) >= 2 and sw.saves and line not in sw.extra:
            sw.extra.append(line)
    return hook


def netmiko_filters():
    return len(logging.getLogger("netmiko").filters)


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

    def apply(self, fake, login=("u", "pw-fixture"), version=None, ip="10.0.0.1", shown=None):
        device = {"ip": ip, "hostname": "asw-1", "platform": fake.platform, "version": version or fake.version}
        out = ntpapply.apply_one(device, login, self.cfg, self.stop, self.log, connect=fake.connect, sleep=fake.vm.sleep,
                                 now=fake.vm.now, by="tester", shown=shown)
        if out.held is not None:
            self.addCleanup(out.held.close)
        return out

    def log(self, ip, kind, text):
        self.lines.append((ip, kind, text))

    def journal(self):
        return Store(self.data).read("state", "ntp-journal.json", default={}) or {}

    def forget(self):
        """Between subtests on the same IP: a kept journal entry would make the next run 'Unfinished from an earlier run'."""
        try:
            os.remove(os.path.join(self.data, "state", "ntp-journal.json"))
        except FileNotFoundError:
            pass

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

    def test_removed_factory_servers_are_saved_with_our_lines(self):
        fake = self.switch("CBS350 3.5")
        self.assertEqual(self.apply(fake).result, "Done")
        self.assertEqual([l for l in fake.startup if l.startswith("no sntp server ")], sorted(GONE))

    def test_factory_servers_removed_before_the_run(self):
        fake = self.switch("CBS350 3.5")
        fake.model.run(["no sntp server"])
        fake.startup = fake.saved_lines()
        out = self.apply(fake)
        self.assertEqual((out.result, out.detail), ("Done", ""))

    def test_factory_servers_removed_before_the_run_stay_removed_after_an_undo(self):
        fake = self.switch("CBS350 3.5", never_sync=True)
        fake.model.run(["no sntp server", f"sntp server {OLD} poll"])
        fake.startup = fake.saved_lines()
        before = fake.time_lines()
        out = self.apply(fake)
        self.assertEqual(out.result, "Undone", out.detail)
        self.assertEqual(fake.time_lines(), before)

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


    def test_a_long_hostname_shortened_in_configuration_mode(self):
        for kind in ("SG350 2.5", "C9200L 17.9", "CBS350 3.5"):
            with self.subTest(kind):
                self.forget()
                fake = FakeSwitch(kind, hostname="asw-library-floor2-rack1")
                fake.config_name_max = 20
                self.assertEqual(len(fake.hostname), 24)
                want = expected(fake)
                out = self.apply(fake)
                self.assertEqual((out.result, out.detail), ("Done", ""))
                self.assertEqual(fake.received, want)
                self.assertEqual(len(fake.sessions), 2, "the first session and the new login: none was lost")


class PromptPattern(unittest.TestCase):
    def test_at_least_16_characters_of_the_hostname_before_config(self):
        long = ntpapply._prompt_re("asw-library-floor2-rack1#")
        for prompt in ("asw-library-floor2-rack1#", "asw-library-floor2-rack1(config)#", "asw-library-floor2-r(config)#",
                       "asw-library-floo(config)#", "asw-library-floor2-rack1(config-if)#", "asw-library-floor2-rac(config-line)#"):
            self.assertRegex(prompt, rf"^{long}$")
        for prompt in ("asw-library-flo(config)#", "asw-library-floor2-r#", "asw-library-floor2-rack1x#", "asw-library-floor2-rackX(config)#",
                       "asw-library-floor2-rack1(config", "asw-1#"):
            self.assertIsNone(re.fullmatch(long, prompt), prompt)
        short = ntpapply._prompt_re("asw-1#")
        for prompt in ("asw-1#", "asw-1(config)#", "asw-1>"):
            self.assertRegex(prompt, rf"^{short}$")
        self.assertIsNone(re.fullmatch(short, "asw-(config)#"))
        exact = ntpapply._prompt_re("asw-library-floo1#")  # 16 characters: the whole name
        self.assertIsNone(re.fullmatch(exact, "asw-library-flo(config)#"))
        self.assertRegex("asw-library-floo1(config)#", rf"^{exact}$")


class ShownPlan(Base):
    """The lines a person approved are the lines sent: apply_one plans again and compares."""

    def shown(self, fake):
        p = the_plan(fake)
        return {"aging": list(p.aging), "set": list(p.set), "save": list(p.save)}

    def test_the_plan_that_was_shown_goes_on(self):
        fake = self.switch("SG300 1.4")
        out = self.apply(fake, shown=self.shown(fake))
        self.assertEqual((out.result, out.detail), ("Done", ""))

    def test_a_plan_that_differs_from_the_one_shown_is_skipped_before_any_change(self):
        fake = self.switch("SG300 1.4")
        shown = self.shown(fake)
        fake.model.run(["sntp server 10.1.1.2 poll"])  # someone adds a server between the check and the change, and saves
        fake.startup = fake.saved_lines()
        self.assertNotEqual(self.shown(fake), shown)
        self.assertSkipped(self.apply(fake, shown=shown), "Plan changed since it was shown", fake)
        for part in ("aging", "set", "save"):
            with self.subTest(part):
                self.forget()
                fake = self.switch("CBS350 3.5")
                shown = self.shown(fake)
                shown[part] = shown[part][:-1] + ["something else"]
                self.assertSkipped(self.apply(fake, shown=shown), "Plan changed since it was shown", fake)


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

    def aging_on_where_off_is_hidden(self, kind="CBS350 3.5", days=90, **attrs):
        """CBS350 3.2 and later and C1300: aging off is the default there, so the configuration shows no aging line for it."""
        fake = self.switch(kind, aging=days, **attrs)
        fake.startup = fake.saved_lines()
        self.assertIn(f"passwords aging {days}", fake.startup)
        return fake

    def test_aging_off_is_saved_where_the_switch_shows_no_line_for_it(self):
        for kind in ("CBS350 3.2", "CBS350 3.4", "CBS350 3.5", "C1300 4.1"):
            with self.subTest(kind):
                self.forget()
                fake = self.aging_on_where_off_is_hidden(kind)
                out = self.apply(fake)
                self.assertEqual((out.result, out.detail), ("Done", ""))
                self.assertEqual((fake.aging, len(fake.saves)), (0, 2))
                self.assertFalse([line for line in fake.startup if line.startswith("passwords")])
                self.assertEqual(self.journal(), {})

    def test_an_aging_line_still_in_the_saved_configuration_needs_a_person(self):
        fake = self.aging_on_where_off_is_hidden(fail_saves={1})
        out = self.apply(fake)
        self.assertEqual(out.result, "Needs a person")
        self.assertIn("Aging off may not be saved", out.detail)
        self.assertEqual(self.journal()["10.0.0.1"]["step"], "aging")

    def test_a_saved_configuration_without_the_aging_line_must_be_whole(self):
        """No aging line proves the save only when nothing else is missing or new: not in an empty or a cut answer."""
        for name, change in (("empty", lambda lines: []), ("cut", lambda lines: lines[:-4]), ("a new line", lambda lines: lines + ["vlan 99"])):
            with self.subTest(name):
                self.forget()

                def hook(sw, cmd, change=change):
                    if cmd == "show startup-config" and len(sw.saves) == 1:
                        sw.startup = change(sw.startup)
                out = self.apply(self.aging_on_where_off_is_hidden(hooks=[hook]))
                self.assertEqual(out.result, "Needs a person")
                self.assertIn("Aging off may not be saved", out.detail)

    def test_no_aging_line_before_or_after_the_save_needs_a_person(self):
        """1.3 and 2.x hide 180 days, not off: a saved configuration without the line still has aging on."""
        fake = self.switch("SG350 2.5", fail_saves={1})
        self.assertFalse([line for line in fake.startup if line.startswith("passwords")])
        out = self.apply(fake)
        self.assertEqual(out.result, "Needs a person")
        self.assertIn("Aging off may not be saved", out.detail)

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

    def test_an_answered_aging_save_that_is_not_confirmed_needs_a_person(self):
        fake = self.switch(fail_saves={1})
        p = the_plan(fake)
        out = self.apply(fake)
        self.assertEqual(out.result, "Needs a person")
        self.assertIn("Aging off may not be saved", out.detail)
        self.assertNotIn("passwords aging 180", fake.received)
        self.assertFalse([c for c in fake.received if c in p.set], "no clock line was sent")
        self.assertEqual(fake.received.count("write memory"), 1)
        self.assertEqual(self.journal()["10.0.0.1"]["step"], "aging")
        self.assertIsNotNone(out.held)

    def test_an_unknown_aging_save_question_is_not_answered_and_aging_is_put_back(self):
        fake = self.switch()
        with mock.patch("tests.ntp_switch.SG_QUESTION", "Proceed? [confirm]"):
            out = self.apply(fake)
        self.check_put_back(fake, out, "unexpected question")
        self.assertNotIn("Y", fake.received)
        self.assertNotIn("", fake.received)
        self.assertEqual(fake.aging, 180)

    def test_an_answered_aging_save_is_never_put_back(self):
        """The save answer was sent, then a question, a new login and somebody's change: the save may have run."""
        fake = self.switch(after_save={1: "\nSomething else? (Y/N)[N] ?"}, hooks=[change_after_new_login("logging host 10.0.0.9")])
        p = the_plan(fake)
        out = self.apply(fake)
        self.assertEqual(out.result, "Needs a person")
        self.assertIn("Aging off may already be saved", out.detail)
        self.assertIn(ntpcmd.AGING_OFF, fake.startup)
        self.assertNotIn("passwords aging 180", fake.received)
        self.assertFalse([c for c in fake.received if c in p.set], "no clock line was sent")
        self.assertEqual((fake.answered, len(fake.saves)), ([], 1))
        self.assertEqual(self.journal()["10.0.0.1"]["step"], "aging")
        self.assertIsNotNone(out.held)

    def test_a_line_moved_before_the_aging_save_is_never_saved(self):
        fake = with_ports(self.switch(hooks=[lambda sw, cmd: cmd == "passwords aging 0" and moved(sw)]))
        self.check_put_back(fake, self.apply(fake), "unexpected")
        self.assertNotIn("write memory", fake.received)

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

    def test_already_done_with_unsaved_changes_is_not_done(self):
        for kind in ("SG350 2.5", "C9200L 17.9"):
            with self.subTest(kind):
                fake = self.switch(kind)
                fake.presync()
                fake.extra.append("vlan 99")
                self.assertSkipped(self.apply(fake), "Has unsaved changes: someone must look first", fake)

    def test_unfinished_from_an_earlier_run(self):
        fake = self.switch()
        entry = {"10.0.0.1": {"step": "new login", "since": "2026-12-16T10:00:00Z", "by": "someone"}}
        Store(self.data).write(entry, "state", "ntp-journal.json")
        out = self.apply(fake)
        self.assertEqual((out.result, out.detail), ("Skipped", "Unfinished from an earlier run"))
        self.assertEqual((fake.connects, fake.received), (0, []))
        self.assertEqual(self.journal(), entry)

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
                    self.forget()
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
                self.forget()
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
                self.forget()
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

    def held(self, kind="SG350 2.5", **attrs):
        fake = self.switch(kind, expire_on_jump=True, **attrs)
        out = self.apply(fake)
        self.assertEqual(out.result, "Needs a person")
        return fake, out.held

    def test_finish_run_after_the_login_works_again(self):
        for kind in ("SG350 2.5", "C9200L 17.9"):
            with self.subTest(kind):
                self.forget()
                fake, held = self.held(kind)
                with self.assertRaises(ntpapply.HoldError):
                    held.finish_run()  # the login has not worked yet
                fake.expired = False
                self.assertTrue(held.retry_login())
                out = held.finish_run()
                self.assertEqual((out.result, out.detail, out.held), ("Done", "", None))
                self.assertIn(A, "\n".join(fake.startup))
                self.assertEqual(self.journal(), {})
                self.assertTrue(fake.sessions[0].closed)
                with self.assertRaises(ntpapply.HoldError):
                    held.finish_run()  # the session is gone

    def test_finish_run_checks_the_configuration_first(self):
        fake, held = self.held()
        with_ports(fake)  # (also in the saved copy)
        fake.expired = False
        self.assertTrue(held.retry_login())
        moved(fake)
        out = held.finish_run()
        self.assertEqual(out.result, "Works, not saved")
        self.assertEqual(len(fake.saves), 1)  # the aging save only

    def test_finish_run_refuses_after_another_step(self):
        fake, held = self.held()
        fake.expired = False
        self.assertTrue(held.retry_login())
        Store(self.data).write({"10.0.0.1": {"step": "save", "since": "x", "by": "y"}}, "state", "ntp-journal.json")
        with self.assertRaises(ntpapply.HoldError):
            held.finish_run()
        held.close()
        with self.assertRaises(ntpapply.HoldError):
            held.finish_run()

    def test_the_held_session_is_kept_alive(self):
        with mock.patch.object(ntpapply, "KEEPALIVE_SECONDS", 0.05):
            fake, held = self.held()
            start = len(fake.received)
            deadline = time.monotonic() + 5
            while fake.received[start:].count("show clock") < 3 and time.monotonic() < deadline:
                time.sleep(0.02)
            self.assertGreaterEqual(fake.received[start:].count("show clock"), 3)
            self.assertIn(("10.0.0.1", "sent", "show clock"), self.lines)
            self.assertIn("Passwords aging", held.send("show passwords configuration"))
            held.close()
            time.sleep(0.2)
            count = len(fake.received)
            time.sleep(0.2)
            self.assertEqual(len(fake.received), count)

    def test_a_failed_keep_alive_read_keeps_the_session(self):
        from netmiko.exceptions import ReadTimeout
        failed = []

        def slow_once(sw, cmd):
            if cmd == "show clock" and len(sw.sessions) and not failed:
                failed.append(cmd)
                raise ReadTimeout("Pattern not detected")
        with mock.patch.object(ntpapply, "KEEPALIVE_SECONDS", 0.05):
            fake, held = self.held()
            fake.hooks.append(slow_once)
            deadline = time.monotonic() + 5
            while not failed and time.monotonic() < deadline:
                time.sleep(0.02)
            time.sleep(0.2)
            self.assertTrue(failed)
            self.assertFalse(fake.sessions[0].closed, "the held session stays open")
            self.assertTrue(any(kind == "note" and "Keep-alive" in text for _, kind, text in self.lines))
            self.assertIn("Passwords aging", held.send("show passwords configuration"))
            start = fake.received.count("show clock")
            deadline = time.monotonic() + 5
            while fake.received.count("show clock") < start + 2 and time.monotonic() < deadline:
                time.sleep(0.02)
            self.assertGreaterEqual(fake.received.count("show clock"), start + 2, "the keep-alive goes on")
            held.close()
            self.assertTrue(fake.sessions[0].closed)

    def test_a_failed_line_in_hold_keeps_the_session(self):
        fake, held = self.held()
        from netmiko.exceptions import ReadTimeout

        def fail(sw, cmd):
            if cmd == "show version":
                raise ReadTimeout("no prompt")
        fake.hooks.append(fail)
        self.assertTrue(held.send("show version").startswith("No answer"))
        self.assertFalse(fake.sessions[0].closed)
        self.assertIn("Passwords aging", held.send("show passwords configuration"))
        held.close()
        self.assertTrue(fake.sessions[0].closed)

    def test_a_line_typed_at_a_password_question_is_not_logged(self):
        fake, held = self.held(texts={"passwd": "\nEnter old password:"})
        for question in ("Enter old password:", "New Password", "Enter secret :", "Confirm password?", "Enter password again:",
                         "Password (again):", "Retype password:", "Confirm password:", "New key:", "Enable secret:",
                         "Enter new passwd ?", "Key :"):
            with self.subTest(question):
                fake.texts["passwd"] = "\n" + question
                self.assertIn(question, held.send("passwd"))
                held.send("S3cret-typed!")
                self.assertEqual(self.lines[-2][1:], ("sent", "(hidden)"))
        self.assertNotIn("S3cret-typed!", repr(self.lines))
        for question in ("Destination filename [startup-config]?", "Enter the host name:"):
            with self.subTest(question):
                fake.texts["ask"] = "\n" + question
                held.send("ask")
                held.send("plain")
                self.assertEqual(self.lines[-2][1:], ("sent", "plain"))
        held.send("show clock")
        self.assertEqual(self.lines[-2][1:], ("sent", "show clock"))

    def test_the_new_login_must_reach_admin_rights_without_a_password_question(self):
        for outcome in ("user", "level5", "expired-flag", "expired", "auth"):
            with self.subTest(outcome):
                self.forget()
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

    def test_a_line_moved_between_ports_during_the_wait_is_not_saved(self):
        for kind in ("SG350 2.5", "C9200L 17.9", "CBS350 3.5"):
            with self.subTest(kind):
                self.forget()
                fake = with_ports(self.switch(kind))
                fake.hooks = [change_during_wait(moved)]
                out = self.apply(fake)
                self.assertEqual(out.result, "Works, not saved")
                self.assertRegex(out.detail, r"^[24] unexpected lines in the running configuration: not saved$")
                self.assertEqual(len(fake.saves), 1 if TYPES[kind][3] else 0)
                self.assertNotIn(" switchport access vlan 10", fake.startup[fake.startup.index("interface gi1/0/2"):][:2])

    def test_a_line_changed_inside_a_port_during_the_wait_is_not_saved(self):
        fake = with_ports(self.switch("C9200L 17.18"))
        fake.hooks = [change_during_wait(edited)]
        out = self.apply(fake)
        self.assertEqual((out.result, out.detail), ("Works, not saved", "2 unexpected lines in the running configuration: not saved"))
        self.assertEqual(fake.saves, [])

    def test_the_check_runs_again_after_a_drop_in_the_save(self):
        fake = self.switch()
        at = [i for i, c in enumerate(expected(fake)) if c == "write memory"][1]
        fake.drop_at = at
        fake.hooks = [lambda sw, cmd: cmd == "show privilege" and len(sw.received) > at + 1 and sw.extra.append("vlan 99")]
        out = self.apply(fake)
        self.assertEqual(out.result, "Works, not saved")
        self.assertEqual(len(fake.saves), 1)
        self.assertEqual(fake.received[at + 1:at + 3], ["show privilege", "show running-config"])

    def test_a_question_after_the_save_answer_is_never_answered(self):
        fake = self.switch("C9200L 17.9", after_save={1: "\nOverwrite the previous NVRAM configuration?[confirm]"})
        out = self.apply(fake)
        self.assertEqual(fake.answered, [], "closing the session typed nothing")
        self.assertTrue(fake.sessions[0].closed)
        self.assertEqual((out.result, out.detail), ("Done", ""))
        self.assertEqual(len(fake.saves), 2)
        first = fake.received.index("copy running-config startup-config")
        self.assertEqual(fake.received[first + 2:first + 4], ["show privilege", "show running-config"])

    def test_an_answered_final_save_then_a_change_may_already_be_saved(self):
        fake = self.switch("C9200L 17.9", after_save={1: "\nOverwrite the previous NVRAM configuration?[confirm]"},
                           hooks=[change_after_new_login("logging host 10.0.0.9")])
        out = self.apply(fake)
        self.assertEqual(out.result, "Needs a person")
        self.assertIn("may already be saved", out.detail)
        self.assertIn(f"ntp server {A}", fake.startup)
        self.assertEqual((fake.answered, len(fake.saves)), ([], 1))
        self.assertEqual(self.journal()["10.0.0.1"]["step"], "save")

    def test_someone_adds_a_line_with_our_server_during_the_wait(self):
        fake = self.switch("C9200L 17.9")
        fake.hooks = [change_during_wait(lambda sw: sw.extra.append(f"ntp server {A} key 7"))]
        out = self.apply(fake)
        self.assertEqual((out.result, out.detail), ("Works, not saved", "1 unexpected line in the running configuration: not saved"))
        self.assertEqual(fake.saves, [])

    def test_a_question_on_a_configuration_line_is_never_answered(self):
        fake = self.switch("C9200L 17.9", questions={"ntp server 10.9.0.25": "Really? [confirm]"})
        out = self.apply(fake)
        self.assertEqual(fake.answered, [])
        self.assertEqual(out.result, "Needs a person")

    def test_a_save_by_someone_else_during_the_change_is_not_saved_over(self):
        def someone_saves(sw):
            sw.startup = sw.saved_lines()  # the running configuration with our NTP lines, saved before the switch synced
        for kind in ("SG350 2.5", "C9200L 17.9", "CBS350 3.5", "SG300 1.4"):
            with self.subTest(kind):
                self.forget()
                fake = self.switch(kind, hooks=[change_during_wait(someone_saves)])
                ours = 1 if TYPES[kind][3] else 0  # the aging save before the clock
                out = self.apply(fake)
                self.assertEqual((out.result, out.detail), ("Works, not saved", "The saved configuration changed during the change"))
                self.assertEqual(len(fake.saves), ours, "our final save was not made")
                self.assertEqual(fake.received[-1], "show startup-config")
                self.assertEqual(self.journal()["10.0.0.1"]["step"], "save")
                self.assertIsNone(out.held)
                self.assertTrue(all(s.closed for s in fake.sessions))

    def test_a_line_saved_by_someone_else_is_not_saved_over(self):
        fake = self.switch("C9200L 17.9", hooks=[change_during_wait(lambda sw: sw.startup.insert(-1, "logging host 10.0.0.9"))])
        out = self.apply(fake)
        self.assertEqual((out.result, out.detail), ("Works, not saved", "The saved configuration changed during the change"))
        self.assertEqual(fake.saves, [])

    def test_our_own_aging_save_is_not_a_change_by_someone_else(self):
        fake = self.switch("SG350 2.5")
        self.assertEqual(fake.aging, 180)
        out = self.apply(fake)
        self.assertEqual((out.result, len(fake.saves)), ("Done", 2))

    def test_an_unconfirmed_final_save(self):
        fake = self.switch(fail_saves={2})
        out = self.apply(fake)
        self.assertEqual(out.result, "Works, not saved")
        self.assertIn("Save not confirmed", out.detail)
        self.assertEqual(self.journal()["10.0.0.1"]["step"], "save")

    def test_an_unexpected_save_question_is_not_answered(self):
        for kind in ("CBS350 3.5", "C1000 15.2"):
            with self.subTest(kind):
                self.forget()
                fake = self.switch(kind)
                p = the_plan(fake)
                with mock.patch("tests.ntp_switch.SG_QUESTION", "Proceed? [confirm]"), \
                        mock.patch("tests.ntp_switch.IOS_QUESTION", "Overwrite the previous NVRAM configuration?[confirm]"):
                    out = self.apply(fake)
                self.assertEqual(out.result, "Works, not saved")
                self.assertEqual(fake.received[-1], p.save[0])
                self.assertEqual(fake.saves, [])
                self.assertTrue(all(s.closed for s in fake.sessions))


class Compare(unittest.TestCase):
    """_Switch.unexpected: only the exact lines we sent may appear; only the old server lines we sent `no` for may go."""

    def count(self, start, now, plan_set, old_hosts=("10.1.1.1",), servers_before=()):
        sw = object.__new__(ntpapply._Switch)
        sw.servers, sw.old_hosts, sw.aging_done = list(SERVERS), list(old_hosts), False
        sw.plan = ntpcmd.Plan(aging=[], set=list(plan_set), undo=[], save=["write memory"])
        sw.out = ntpapply.Outcome(ntpapply.SKIPPED, servers_before=list(servers_before))
        sw.start_running = "\n".join(start)
        return sw.unexpected("\n".join(now))

    IOS_SET = [f"ntp server {A}", f"ntp server {B}", "clock timezone IST 5 30"]
    SG_SET = ["clock source sntp", "no sntp server", f"sntp server {A} poll", f"sntp server {B} poll",
              "sntp unicast client enable", "sntp unicast client poll", "no clock dhcp timezone", "clock timezone IST +5 minutes 30"]

    def test_our_exact_lines(self):
        start = ["hostname x", "clock timezone ist 5 30", "interface Gi1/0/1", " shutdown", "end"]
        self.assertEqual(self.count(start, ["hostname x", *self.IOS_SET, "interface Gi1/0/1", " shutdown", "end"], self.IOS_SET), 0)

    def test_a_line_with_our_server_that_we_did_not_send(self):
        start = ["hostname x", "end"]
        now = ["hostname x", *self.IOS_SET, f"ntp server {A} key 7", "end"]
        self.assertEqual(self.count(start, now, self.IOS_SET), 1)
        now = ["hostname x", f"ntp server {A} prefer", f"ntp server {B}", "clock timezone IST 5 30", "end"]
        self.assertEqual(self.count(start, now, self.IOS_SET), 1)

    def test_the_zone_as_the_switch_shows_it(self):
        start = ["hostname x", "clock timezone IST 5 minutes 30", "end"]
        now = ["hostname x", f"sntp server {A} poll", f"sntp server {B} poll", "clock timezone IST 5 minutes 30", "end"]
        self.assertEqual(self.count(start, now, self.SG_SET), 0)
        now = ["hostname x", f"sntp server {A} poll", f"sntp server {B} poll", "clock timezone X 6", "end"]
        self.assertEqual(self.count(start, now, self.SG_SET), 2)

    def test_old_server_lines_go_only_when_we_sent_no(self):
        start = ["hostname x", "ntp server 10.1.1.1", "end"]
        now = ["hostname x", *self.IOS_SET, "end"]
        self.assertEqual(self.count(start, now, self.IOS_SET), 1)
        self.assertEqual(self.count(start, now, ["no ntp server 10.1.1.1", *self.IOS_SET]), 0)
        start = ["hostname x", "sntp server 10.1.1.1 poll", "end"]
        now = ["hostname x", f"sntp server {A} poll", f"sntp server {B} poll", "clock timezone IST +5 minutes 30", "end"]
        self.assertEqual(self.count(start, now, self.SG_SET), 0)

    def test_the_lines_a_switch_shows_for_its_removed_factory_servers(self):
        start = ["hostname x", "end"]
        ours = [f"sntp server {A} poll", f"sntp server {B} poll", "clock timezone IST +5 minutes 30"]
        now = ["hostname x", *ours, "no sntp server pool.ntp.org", "no sntp server time-pnp.cisco.com", "end"]
        both = ("pool.ntp.org", "time-pnp.cisco.com")
        self.assertEqual(self.count(start, now, self.SG_SET, servers_before=both), 0)
        self.assertEqual(self.count(start, now, self.SG_SET, servers_before=both[:1]), 1)  # the switch did not list it at the start
        self.assertEqual(self.count(start, now, [l for l in self.SG_SET if l != "no sntp server"], servers_before=both), 2)  # we did not remove them
        now = ["hostname x", *ours, "no sntp server pool.ntp.org extra", " no sntp server pool.ntp.org", "end"]
        self.assertEqual(self.count(start, now, self.SG_SET, servers_before=both), 2)
        now = ["hostname x", *ours, "no sntp server 10.1.1.1", "end"]  # an old server with its own line: not a hidden one
        self.assertEqual(self.count(start, now, self.SG_SET, servers_before=("10.1.1.1",)), 1)

    def test_our_server_line_from_before_may_not_go(self):
        start = ["hostname x", f"ntp server {A}", "end"]
        now = ["hostname x", f"ntp server {B}", "clock timezone IST 5 30", "end"]
        self.assertEqual(self.count(start, now, self.IOS_SET, old_hosts=(A,)), 1)


class Drops(Base):
    def test_a_drop_at_any_command_is_survived(self):
        for kind in ("SG350 2.5", "SG300 1.3", "C9200L 17.9"):
            good = expected(self.switch(kind))
            p = the_plan(self.switch(kind))
            for k in range(1, len(good)):
                with self.subTest(kind=kind, at=k, command=good[k]):
                    self.forget()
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

    def test_netmiko_filters_are_removed(self):
        """netmiko adds a SecretsFilter (holding the password) to its logger per connection; closing removes it."""
        before = netmiko_filters()
        self.run_ssh("C9200L 17.9", "password")
        self.assertEqual(netmiko_filters(), before, "a good run")
        self.test_an_unknown_question_over_ssh_is_never_answered()
        self.assertEqual(netmiko_filters(), before, "a run that closed on a question")
        quiet = logging.getLogger("paramiko")
        self.addCleanup(quiet.setLevel, quiet.level)
        quiet.setLevel(logging.CRITICAL)
        fake = self.switch("C9200L 17.9", refuse={"ntp server 10.9.0.26": "% Invalid input detected", f"no ntp server {A}": "% Invalid input detected"})
        sock = serve(fake, self.host_key, "password")
        self.addCleanup(sock.close)
        cfg = make_cfg(self.data, ssh_port=sock.getsockname()[1])
        self.forget()
        out = ntpapply.apply_one({"ip": "127.0.0.1", "hostname": "asw-1", "platform": fake.platform, "version": fake.version},
                                 ("fixture-user", "right"), cfg, self.stop, self.log, sleep=fake.vm.sleep, now=fake.vm.now, by="tester")
        self.assertEqual(out.result, "Needs a person")
        self.assertIsNotNone(out.held)
        self.assertEqual(netmiko_filters(), before + 1, "the held session's connection")
        out.held.close()
        self.assertEqual(netmiko_filters(), before, "a held session's close()")

    def test_an_unknown_question_over_ssh_is_never_answered(self):
        logging.getLogger("paramiko").setLevel(logging.CRITICAL)
        self.addCleanup(logging.getLogger("paramiko").setLevel, logging.NOTSET)
        fake = self.switch("C9200L 17.9")
        sock = serve(fake, self.host_key, "password")
        self.addCleanup(sock.close)
        cfg = make_cfg(self.data, ssh_port=sock.getsockname()[1], command_timeout=10)
        device = {"ip": "127.0.0.1", "hostname": "asw-1", "platform": fake.platform, "version": fake.version}
        with mock.patch("tests.ntp_switch.IOS_QUESTION", "Overwrite the previous NVRAM configuration?[confirm]"):
            out = ntpapply.apply_one(device, ("fixture-user", "right"), cfg, self.stop, self.log, sleep=fake.vm.sleep,
                                     now=fake.vm.now, by="tester")
            time.sleep(0.5)  # anything typed after the close would reach the fake now
        self.assertEqual(out.result, "Works, not saved")
        self.assertEqual(fake.saves, [])
        self.assertEqual(fake.received[-1], "copy running-config startup-config")


if __name__ == "__main__":
    unittest.main()
