"""`netmon ntp-set --apply`: selection, limits, lock, confirmation, pilot, hold, journal and report. Fake switches
(tests/ntp_switch.py), fake time and fake input; no real switch or server is contacted. Invented names and 10.x
addresses only."""
import io
import json
import os
import re
import socket
import struct
import tempfile
import threading
import time
import unittest
from collections import deque
from datetime import datetime, timedelta, timezone
from unittest import mock

from netmon import config, devices, ntpapply, ntpcmd, ntpread, ntpset, run as run_mod, store as store_mod
from netmon.ntpapply import Outcome
from netmon.store import Store
from tests.ntp_switch import SERVERS, START, FakeSwitch, FakeTime

MODELS = {"SG350 2.5": "SG350-28P", "SG350 2.4": "SG350-10", "CBS350 3.5": "CBS350-24P-4G", "C9200L 17.9": "C9200L-24T-4X",
          "SG300 1.4": "SG300-28", "SG300 1.3": "52-Port", "C1300 4.1": "C1300-48P-4X", "C1000 15.2": "C1000-24FP-4X-L"}
LOGIN = ("u", "pw-fixture")
IST = timezone(timedelta(hours=5, minutes=30))


def make_cfg(data_dir, enabled=True):
    return config.validate({"collector": {"switch_username": "u", "command_timeout": 20, "data_dir": data_dir},
                            "subnets": [{"cidr": "10.0.0.0/24"}],
                            "ntp": {"servers": SERVERS, "enabled": enabled}})


def at_ist(hour, minute, second=0):
    return datetime(2026, 12, 18, hour, minute, second, tzinfo=IST).astimezone(timezone.utc)


class ThreadClock(FakeTime):
    """The VM's clock for several switches at once: each thread has its own time, moved on by its own sleep()."""

    def __init__(self, start=START):
        super().__init__(start)
        self.start, self._local = start, threading.local()

    def now(self):
        return self.start + timedelta(seconds=getattr(self._local, "s", 0))

    def sleep(self, seconds):
        self._local.s = getattr(self._local, "s", 0) + seconds


def device(n, kind="SG350 2.5", offset=5, institute="INST-A", **kw):
    version = {"SG350 2.5": "2.5.9.16", "SG350 2.4": "2.4.5.71", "CBS350 3.5": "3.5.4.05", "C9200L 17.9": "17.9.4",
               "SG300 1.4": "1.4.8.6", "SG300 1.3": "1.3.7.18", "C1300 4.1": "4.1.3.36", "C1000 15.2": "15.2(7)E4"}[kind]
    d = {"ip": f"10.0.0.{n}", "hostname": f"asw-{n}", "institute": institute, "role": "access",
         "platform": "cisco_ios" if kind.startswith("C9") or kind.startswith("C1000") else "cisco_s300",
         "model": MODELS[kind], "version": version, "status": "ok", "credentialSet": "set2",
         "clock": {"ntp": "default-only", "offsetSec": offset, "servers": [{"host": "pool.ntp.org", "default": True}]}}
    d.update(kw)
    return d


def ready_row(d, **kw):
    """What check_one(..., lines=True) gives for a switch that is fine so far."""
    row = {"ip": d["ip"], "hostname": d["hostname"], "institute": d["institute"],
           "type": ntpset.switch_type(d["model"], d["version"]), "result": "OK so far", "detail": "", "clock": d["clock"],
           "samples": {}, "plan": {"aging": ["passwords aging 0"], "set": ["clock source sntp", "no sntp server"],
                                   "save": ["write memory"]}}
    row.update(kw)
    return row


class FakeHeld:
    """Stands in for ntpapply.HeldSession."""

    def __init__(self, logins=(), finish=None, answers=None):
        self.logins, self.finish, self.answers = list(logins), finish, dict(answers or {})
        self.sent, self.closed, self.ok, self.events = [], 0, False, []

    def retry_login(self):
        self.ok = self.logins.pop(0) if self.logins else False
        return self.ok

    def send(self, line):
        self.sent.append(line)
        return self.answers.get(line, "done\nasw-2#")

    def finish_run(self):
        if not self.ok:
            raise ntpapply.HoldError("The new login has not worked yet: try the login again first")
        return self.finish

    def close(self):
        self.events.append("close")
        self.closed += 1


class Base(unittest.TestCase):
    TESTED = ("SG350 2.5", "CBS350 3.5", "C9200L 17.9", "SG300 1.4", "C1300 4.1", "C1000 15.2")

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.data = tmp.name
        self.cfg = make_cfg(tmp.name)
        self.store = Store(tmp.name)
        self.clock = ThreadClock()
        self.fakes, self.lines, self.inputs, self.secret_prompts = {}, [], deque(), []
        self.devices = []
        self.now_fn = self.clock.now
        self.offset = lambda server: 0.2
        self.store.write({t: {"by": "Tester", "at": "2026-12-17T06:00:00Z", "how": "pilot"} for t in self.TESTED},
                         "state", "ntp-tested.json")
        for target, kw in (("netmon.devices._connect", {"side_effect": self.connect}),
                           ("netmon.creds.switch_sets", {"return_value": [("set2", *LOGIN)]})):
            patcher = mock.patch(target, **kw)
            patcher.start()
            self.addCleanup(patcher.stop)

    def connect(self, platform, ip, user, password, cfg):
        if ip not in self.fakes:
            raise OSError("no such switch in this test")
        return self.fakes[ip].connect(platform, ip, user, password, cfg)

    def add(self, n, kind="SG350 2.5", offset=5, **attrs):
        fake = FakeSwitch(kind, vm=self.clock, hostname=f"asw-{n}")
        for key, value in attrs.items():
            setattr(fake, key, value)
        d = device(n, kind, offset)
        self.fakes[d["ip"]], self.devices = fake, self.devices + [d]
        return fake

    def ask(self, prompt):
        self.lines.append(f"[asked] {prompt}")
        if not self.inputs:
            raise EOFError
        answer = self.inputs.popleft()
        if isinstance(answer, BaseException) or isinstance(answer, type) and issubclass(answer, BaseException):
            raise answer
        return answer

    def ask_secret(self, prompt):
        self.secret_prompts.append(prompt)
        return self.ask(prompt)

    def env(self):
        return {"ask": self.ask, "ask_secret": self.ask_secret, "sleep": self.clock.sleep, "now": lambda: self.now_fn(),
                "offset": lambda server: self.offset(server)}

    def run_it(self, answers=None, by="Tester", **kw):
        if self.devices is not None:
            self.store.write({"devices": self.devices}, "latest.json")
        if answers is not None:
            self.inputs.extend(answers)
        kw = kw or {"every": True}
        return ntpset.run(self.cfg, apply=True, by=by, out=self.lines.append, env=self.env(), **kw)

    def text(self):
        return "\n".join(self.lines)

    def changed(self, fake):
        return "configure terminal" in fake.received

    def journal(self):
        return self.store.read("state", "ntp-journal.json", default={}) or {}

    def sheet(self):
        from openpyxl import load_workbook
        names = [n for n in os.listdir(self.store.path("ntp")) if n.startswith("apply-") and n.endswith(".xlsx")]
        self.assertEqual(len(names), 1)
        return list(load_workbook(self.store.path("ntp", names[0])).active.iter_rows(values_only=True))

    def audit(self):
        try:
            with open(self.store.path("audit.log"), encoding="utf-8") as fh:
                return fh.read().splitlines()
        except FileNotFoundError:
            return []


class MockedApply(Base):
    """apply_one replaced: tests about order, limits and stopping, not about one switch."""

    def setUp(self):
        super().setUp()
        self.results, self.started, self.calls, self.busy, self.most = {}, [], [], 0, 0
        self.delay, self.after = {}, {}  # after: ip -> how many switches must have started before it ends
        self.guard = threading.Lock()
        patcher = mock.patch.object(ntpapply, "apply_one", side_effect=self.fake_apply)
        patcher.start()
        self.addCleanup(patcher.stop)
        patcher = mock.patch.object(ntpset, "check_one", side_effect=self.fake_check)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.checks = {}

    def fake_check(self, d, login, cfg, samples=False, lines=False):
        assert lines, "an --apply run asks for the lines"
        return ready_row(d, **self.checks.get(d["ip"], {}))

    def fake_apply(self, d, login, cfg, stop, log, **kw):
        with self.guard:
            self.started.append(d["ip"])
            self.calls.append((d, login, stop, kw))
            self.busy += 1
            self.most = max(self.most, self.busy)
        try:
            give_up = time.monotonic() + 5
            while len(self.started) < self.after.get(d["ip"], 0) and time.monotonic() < give_up:
                time.sleep(0.01)
            time.sleep(self.delay.get(d["ip"], 0.05))
            result = self.results.get(d["ip"], Outcome("Done", servers_before=["pool.ntp.org"], aging_before=180))
            return result(stop) if callable(result) else result
        finally:
            with self.guard:
                self.busy -= 1

    def many(self, count, kind="SG350 2.5"):
        self.devices = [device(n, kind) for n in range(1, count + 1)]


# ----------------------------------------------------------------------------------------------- decision 3
class Refusals(MockedApply):
    def test_changes_are_off_by_default(self):
        self.cfg = make_cfg(self.data, enabled=False)
        self.assertFalse(config.validate({"collector": {"switch_username": "u"}, "subnets": [{"cidr": "10.0.0.0/24"}],
                                          "ntp": {"servers": SERVERS}})["ntp"]["enabled"])
        self.many(2)
        self.assertEqual(self.run_it(["2"]), 1)
        self.assertIn("[ntp] enabled is false", self.text())
        self.assertEqual((self.started, ntpset.check_one.call_count), ([], 0))
        self.assertFalse(self.store.running("ntp.lock"))

    def test_needs_by(self):
        self.many(1)
        for by in ("", "  ", "a\nb", "x" * 70, 'Amey"; rm'):
            with self.subTest(by=by):
                self.lines.clear()
                self.assertEqual(self.run_it(["1"], by=by), 1)
                self.assertIn("--by NAME", self.text())
        self.assertEqual(ntpset.check_one.call_count, 0)

    def test_a_discovery_run_is_active(self):
        self.many(1)
        self.store.acquire({}, "run.lock")
        self.assertEqual(self.run_it(["1"]), 2)
        self.assertIn("A discovery run is active", self.text())
        self.assertEqual(ntpset.check_one.call_count, 0)
        self.assertFalse(self.store.running("ntp.lock"))

    def test_another_ntp_set_holds_the_lock(self):
        self.many(1)
        self.store.acquire({"action": "ntp-set"}, "ntp.lock")
        self.assertEqual(self.run_it(["1"]), 2)
        self.assertIn("Another ntp-set is running", self.text())
        self.assertTrue(self.store.running("ntp.lock"), "the other run keeps its lock")

    def test_the_45_minutes_before_each_discovery_run(self):
        for hms, quiet in [((7, 14, 59), False), ((7, 15, 0), True), ((7, 59, 59), True), ((8, 0, 0), False),
                           ((15, 44, 59), False), ((15, 45, 0), True), ((16, 29, 0), True), ((16, 30, 0), False),
                           ((11, 30, 0), False), ((2, 0, 0), False)]:
            with self.subTest(hms=hms):
                self.assertEqual(bool(ntpset.quiet_window(at_ist(*hms))), quiet)
        self.assertIn("08:00", ntpset.quiet_window(at_ist(7, 20)))
        self.assertIn("16:30", ntpset.quiet_window(at_ist(16, 0)))

    def test_no_run_starts_inside_the_window(self):
        self.many(1)
        self.now_fn = lambda: at_ist(7, 30)
        self.assertEqual(self.run_it(["1"]), 2)
        self.assertIn("no switch starts in the 45 minutes before the 08:00 discovery run", self.text())
        self.assertEqual(ntpset.check_one.call_count, 0)

    def test_the_vm_clock_must_agree_with_both_servers(self):
        self.many(1)
        for offsets, words in [({SERVERS[0]: 0.1, SERVERS[1]: 5.5}, "5.5 s behind 10.9.0.26"),
                               ({SERVERS[0]: -6.0, SERVERS[1]: 0.0}, "6.0 s ahead of 10.9.0.25"),
                               ({SERVERS[0]: socket.timeout("timed out"), SERVERS[1]: 0.0}, "10.9.0.25 did not answer"),
                               ({SERVERS[0]: 0.0, SERVERS[1]: ValueError("not a valid NTP answer")}, "10.9.0.26 did not answer"),
                               ({SERVERS[0]: -3.0, SERVERS[1]: 3.0}, "6.0 s apart")]:
            with self.subTest(offsets=offsets):
                self.lines.clear()

                def offset(server, table=offsets):
                    if isinstance(table[server], Exception):
                        raise table[server]
                    return table[server]
                self.offset = offset
                self.assertEqual(self.run_it(["1"]), 1)
                self.assertIn(words, self.text())
                self.assertIn("Nothing was changed.", self.text())
                self.assertFalse(self.store.running("ntp.lock"))
        self.assertEqual((ntpset.check_one.call_count, self.started), (0, []))

    def test_ctrl_c_before_the_question_changes_nothing(self):
        self.many(2)

        def out(line):
            self.lines.append(line)
            if line.startswith("Ready for this run"):
                raise KeyboardInterrupt
        self.store.write({"devices": self.devices}, "latest.json")
        self.inputs.append("2")
        self.assertEqual(ntpset.run(self.cfg, apply=True, by="Tester", every=True, out=out, env=self.env()), 1)
        self.assertIn("Stopped with Ctrl+C. Nothing was changed.", self.lines)
        self.assertEqual(self.started, [])
        self.assertFalse(self.store.running("ntp.lock"))

    def test_vm_clock_within_5_seconds_goes_on(self):
        self.many(1)
        self.offset = lambda server: {SERVERS[0]: 4.9, SERVERS[1]: 1.0}[server]
        self.assertEqual(self.run_it(["1"]), 0)
        self.assertEqual(self.started, ["10.0.0.1"])


class Sntp(unittest.TestCase):
    """The VM's own SNTP query, against a server on 127.0.0.1."""

    def serve(self, reply):
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.bind(("127.0.0.1", 0))
        self.addCleanup(sock.close)

        def answer():
            try:
                data, peer = sock.recvfrom(512)
            except OSError:
                return
            out = reply(data)
            if out:
                sock.sendto(out, peer)
        threading.Thread(target=answer, daemon=True).start()
        return sock.getsockname()[1]

    @staticmethod
    def ntp_time(t):
        return struct.pack("!II", int(t + 2208988800), int((t % 1) * 2 ** 32))

    def server(self, ahead, mode=4, stratum=2, same_origin=True, leap=0):
        def reply(data):
            now = time.time() + ahead
            origin = data[40:48] if same_origin else b"\0" * 8
            return bytes([leap << 6 | 0x20 | mode, stratum, 6, 0xEC]) + b"\0" * 20 + origin + self.ntp_time(now) + self.ntp_time(now)
        return reply

    def test_offset(self):
        port = self.serve(self.server(2.0))
        self.assertAlmostEqual(ntpset.sntp_offset("127.0.0.1", port=port), 2.0, delta=0.3)
        port = self.serve(self.server(-7.5))
        self.assertAlmostEqual(ntpset.sntp_offset("127.0.0.1", port=port), -7.5, delta=0.3)

    def test_a_wrong_answer_is_not_used(self):
        for kw in ({"same_origin": False}, {"mode": 3}, {"stratum": 0}, {"leap": 3}):
            with self.subTest(kw=kw), self.assertRaises(ValueError):
                ntpset.sntp_offset("127.0.0.1", port=self.serve(self.server(0.0, **kw)))

    def test_no_answer(self):
        with self.assertRaises(OSError):
            ntpset.sntp_offset("127.0.0.1", port=self.serve(lambda data: None), timeout=0.3)


# ----------------------------------------------------------------------------------------------- decision 4
class Listing(Base):
    def test_the_list_the_lines_and_the_counts_then_a_wrong_number_stops(self):
        sg, cbs = self.add(1, "SG350 2.5"), self.add(2, "CBS350 3.5")
        nope = self.add(3, "SG350 2.5", logins=["level5"])
        untested = self.add(4, "SG350 2.4")
        cat = self.add(5, "C9200L 17.9")
        plans = {ip: ntpcmd.plan(f.platform, f.version, ntpread.time_lines(f.running()), SERVERS)
                 for ip, f in self.fakes.items()}
        self.assertEqual(self.run_it(["2"]), 1)
        text = self.text()
        self.assertIn("Stopped. Nothing was changed.", text)
        self.assertIn("[asked] Type 3 to start, or anything else to stop: ", self.lines)
        self.assertIn("3 switches are ready, 2 are skipped.", text)
        self.assertIn("Password aging will be turned off (where it is on) and NTP set on 3 switches.", text)
        self.assertIn("asw-3 (10.0.0.3) SG350 2.5: No admin rights", text)
        self.assertIn("Type not piloted yet", text)
        self.assertIn("asw-4 (10.0.0.4) SG350 2.4", text.split("Type not piloted yet")[1])
        for ip in ("10.0.0.1", "10.0.0.2", "10.0.0.5"):
            for line in plans[ip].set + plans[ip].save:
                self.assertIn(f"      {line}", self.lines)
        self.assertIn("      passwords aging 0", "\n".join(self.lines))
        self.assertEqual([f for f in self.fakes.values() if self.changed(f)], [])
        self.assertEqual(self.sheet()[1][-2], "Not started")

    def test_only_the_exact_number_starts(self):
        for answer in ("3", "", "two", "1", "2x", KeyboardInterrupt, EOFError):
            with self.subTest(answer=answer):
                self.fakes, self.devices, self.lines = {}, [], []
                self.add(1)
                self.add(2, "CBS350 3.5")
                self.assertEqual(self.run_it([answer]), 1)
                self.assertIn("Stopped. Nothing was changed.", self.text())
                self.assertEqual([f for f in self.fakes.values() if self.changed(f)], [])
                self.assertFalse(self.store.running("ntp.lock"))

    def test_unfinished_switches_are_listed_first_and_never_touched(self):
        self.add(1)
        third = self.add(3)
        self.store.write({"10.0.0.3": {"step": "new login", "since": "2026-12-17T05:00:00Z", "by": "Amey"},
                          "10.0.0.9": {"step": "save", "since": "2026-12-16T05:00:00Z", "by": "Adnan"}},
                         "state", "ntp-journal.json")
        with mock.patch.object(ntpapply, "apply_one", wraps=ntpapply.apply_one) as applied:
            self.assertEqual(self.run_it(["1"]), 0)
        text = self.text()
        first = text.index("Needs a person")
        self.assertLess(first, text.index("Ready for this run"))
        self.assertIn("asw-3 (10.0.0.3): unfinished at the step 'new login' since 2026-12-17T05:00:00Z, by Amey", text)
        self.assertIn("10.0.0.9: unfinished at the step 'save'", text)
        self.assertEqual(third.connects, 0, "not even read")
        self.assertEqual([c.args[0]["ip"] for c in applied.call_args_list], ["10.0.0.1"])
        rows = self.sheet()[1:]
        self.assertEqual([(r[2], r[-2]) for r in rows[:2]], [("10.0.0.3", "Needs a person"), ("10.0.0.9", "Needs a person")])
        self.assertEqual(self.journal()["10.0.0.3"]["by"], "Amey", "the entry stays")

    def test_the_read_only_check_lists_them_first_too(self):
        self.add(1)
        self.add(3)
        self.store.write({"10.0.0.3": {"step": "wait", "since": "2026-12-17T05:00:00Z", "by": "Amey"}}, "state", "ntp-journal.json")
        self.store.write({"devices": self.devices}, "latest.json")
        self.assertEqual(ntpset.run(self.cfg, every=True, out=self.lines.append), 0)
        self.assertIn("asw-3 (10.0.0.3): unfinished at the step 'wait'", self.text())
        self.assertEqual(self.fakes["10.0.0.3"].connects, 0)
        from openpyxl import load_workbook
        name = [n for n in os.listdir(self.store.path("ntp")) if n.startswith("check-")][0]
        rows = list(load_workbook(self.store.path("ntp", name)).active.iter_rows(values_only=True))
        self.assertEqual([(r[2], r[5]) for r in rows[1:]], [("10.0.0.3", "Needs a person"), ("10.0.0.1", "OK so far")])

    def test_they_are_listed_when_nothing_else_needs_ntp(self):
        self.add(3)
        self.store.write({"10.0.0.3": {"step": "save", "since": "2026-12-17T05:00:00Z", "by": "Amey"}}, "state", "ntp-journal.json")
        self.store.write({"devices": self.devices}, "latest.json")
        self.assertEqual(ntpset.run(self.cfg, every=True, out=self.lines.append), 1)
        self.assertEqual(self.lines[:2], ["Needs a person: unfinished from an earlier run; this tool leaves them alone (1):",
                                          "  asw-3 (10.0.0.3): unfinished at the step 'save' since 2026-12-17T05:00:00Z, by Amey"])
        self.assertIn("No switch needs NTP in this selection.", self.lines)

    def test_an_unreadable_journal_stops_the_run(self):
        self.add(1)
        with open(self.store.path("state", "ntp-journal.json"), "w") as fh:
            fh.write("{not json")
        self.assertEqual(self.run_it(["1"]), 1)
        self.assertIn("ntp-journal.json in the data folder) cannot be read", self.text())
        self.assertFalse(self.changed(self.fakes["10.0.0.1"]))

    def test_unusual_settings_or_firmware_are_not_ready(self):
        self.add(1)
        odd = self.add(2, extra=["clock summer-time IST recurring"])
        odd.startup = odd.saved_lines()
        self.add(3)
        self.devices[2]["version"] = "2.5.9.16 (beta)"
        self.assertEqual(self.run_it(["0"]), 1)
        self.assertIn("asw-2 (10.0.0.2) SG350 2.5: Skipped. Unusual NTP settings: by hand", self.text())
        self.assertIn("asw-3 (10.0.0.3) SG350 2.5: Skipped. Unusual firmware text", self.text())
        self.assertIn("[asked] Type 1 to start, or anything else to stop: ", self.lines)


class Limits(MockedApply):
    def test_at_most_30_in_the_dashboards_order(self):
        self.many(33)
        self.devices.reverse()  # the dashboard's order, not the IP order
        self.assertEqual(self.run_it(["30"]), 0)
        order = [d["ip"] for d in self.devices]
        self.assertEqual(sorted(self.started, key=order.index), order[:30])
        self.assertIn("[asked] Type 30 to start, or anything else to stop: ", self.lines)
        nxt = self.text().split("Next run")[1].split("Ready for this run")[0]
        for ip in order[30:]:
            self.assertIn(ip, nxt)
        self.assertEqual([r[-2] for r in self.sheet()[1:] if r[2] in order[30:]], ["Next run"] * 3)

    def test_five_at_a_time(self):
        self.many(12)
        self.after["10.0.0.1"] = 5
        self.assertEqual(self.run_it(["12"]), 0)
        self.assertEqual((len(self.started), self.most), (12, 5))
        self.assertEqual(len([l for l in self.lines if re.match(r"\d+/12 asw-\d+ \(10\.0\.0\.\d+\) SG350 2\.5: Done$", l)]), 12,
                         "one line per switch")

    def test_no_new_switch_after_the_first_failure(self):
        self.many(9)
        for n in range(1, 10):
            self.delay[f"10.0.0.{n}"] = 0.4
        self.delay["10.0.0.2"], self.after["10.0.0.2"] = 0.01, 5
        self.results["10.0.0.2"] = Outcome("Undone", "Not synchronised within 20 minutes: no answer yet")
        self.assertEqual(self.run_it(["9"]), 1)
        self.assertEqual(sorted(self.started), [f"10.0.0.{n}" for n in range(1, 6)])
        self.assertIn("No new switch starts after this result", self.text())
        rows = {r[2]: r[-2:] for r in self.sheet()[1:]}
        self.assertEqual([rows[f"10.0.0.{n}"][0] for n in range(1, 10)], ["Done", "Undone"] + ["Done"] * 3 + ["Not started"] * 4)
        self.assertIn("first result that was not Done", rows["10.0.0.9"][1])

    def test_ok_results_do_not_stop_the_run(self):
        self.many(4)
        self.results.update({"10.0.0.1": Outcome("Already done"), "10.0.0.2": Outcome("Skipped", "Uses time ranges: by hand")})
        self.assertEqual(self.run_it(["4"]), 0)
        self.assertEqual(len(self.started), 4)

    def test_ctrl_c_stops_new_switches_and_finishes_the_others(self):
        self.many(8)
        for n in range(1, 9):
            self.delay[f"10.0.0.{n}"] = 0.3
        self.delay["10.0.0.1"], self.after["10.0.0.1"] = 0.01, 5
        seen = []

        def out(line):
            self.lines.append(line)
            if re.match(r"1/8 asw-\d \(\S+\) SG350", line) and not seen:
                seen.append(line)
                raise KeyboardInterrupt
        self.store.write({"devices": self.devices}, "latest.json")
        self.inputs.append("8")
        self.assertEqual(ntpset.run(self.cfg, apply=True, by="Tester", every=True, out=out, env=self.env()), 1)
        self.assertEqual(sorted(self.started), [f"10.0.0.{n}" for n in range(1, 6)])
        self.assertTrue(self.calls[0][2].is_set(), "the shared stop event is set")
        self.assertIn("Ctrl+C: no new switch starts", self.text())
        self.assertEqual(len([l for l in self.lines if re.match(r"\d+/8 asw-\d \(\S+\) SG350", l)]), 5)
        self.assertFalse(self.store.running("ntp.lock"))

    def test_a_second_ctrl_c_still_waits(self):
        self.many(3)
        for n in range(1, 4):
            self.delay[f"10.0.0.{n}"] = 0.5
        self.delay["10.0.0.1"], self.after["10.0.0.1"] = 0.01, 3
        count = []

        def out(line):
            self.lines.append(line)
            if re.match(r"\d+/3 asw-\d \(\S+\) SG350", line) or line.startswith("Ctrl+C"):
                if len(count) < 2:
                    count.append(line)
                    raise KeyboardInterrupt
        self.store.write({"devices": self.devices}, "latest.json")
        self.inputs.append("3")
        ntpset.run(self.cfg, apply=True, by="Tester", every=True, out=out, env=self.env())
        self.assertEqual(len([l for l in self.lines if re.match(r"\d+/3 asw-\d \(\S+\) SG350", l)]), 3,
                         "every switch in progress finished")

    def test_the_window_starts_during_the_run(self):
        self.many(6)
        times = deque([at_ist(7, 13), at_ist(7, 13), at_ist(7, 14, 30), at_ist(7, 15)])
        self.now_fn = lambda: times.popleft() if len(times) > 1 else times[0]
        self.assertEqual(self.run_it(["6"]), 1)
        self.assertEqual(sorted(self.started), ["10.0.0.1", "10.0.0.2"])
        self.assertIn("No new switch starts: It is 07:15 IST", self.text())
        self.assertEqual([r[-2] for r in self.sheet()[1:]], ["Done", "Done"] + ["Not started"] * 4)
        self.assertTrue(self.calls[0][2].is_set(), "a switch still before its first change stops there too")

    def test_a_failure_stops_the_switches_that_have_not_changed_anything(self):
        self.many(3)
        self.after["10.0.0.1"], self.delay["10.0.0.1"] = 3, 0.01
        self.results["10.0.0.1"] = Outcome("Undone", "Line refused: clock source sntp")
        for ip in ("10.0.0.2", "10.0.0.3"):
            self.delay[ip] = 0.4
        self.results["10.0.0.2"] = lambda stop: Outcome("Skipped", ntpapply.STOPPED) if stop.is_set() else Outcome("Done")
        self.assertEqual(self.run_it(["3"]), 1)
        rows = {r[2]: r[-2:] for r in self.sheet()[1:]}
        self.assertEqual(rows["10.0.0.2"], ("Skipped", "Stopped before any change: an earlier switch failed"))
        self.assertEqual(rows["10.0.0.3"][0], "Done", "a switch already changed always finishes")
        self.assertTrue(self.calls[0][2].is_set())

    def test_no_switch_starts_after_a_failure_that_ends_between_two_looks(self):
        """The failing switch ends right after the loop has looked at the results and before it counts the free
        places: the next switch must still not start."""
        self.many(6)
        test, release, fired = self, threading.Event(), []
        for n in range(2, 7):
            self.delay[f"10.0.0.{n}"] = 1.0
        self.delay["10.0.0.1"] = 0.0
        self.results["10.0.0.1"] = lambda stop: (release.wait(5), Outcome("Undone", "x"))[1]

        class Trap:
            def __init__(self):
                self.lock = threading.Lock()

            def __enter__(self):
                self.lock.acquire()

            def __exit__(self, *exc):
                self.lock.release()
                if threading.current_thread() is threading.main_thread() and len(test.started) == 5 and not fired:
                    fired.append(1)
                    release.set()
                    time.sleep(0.4)  # the failing switch ends; its future is done before the loop counts
        real = ntpset._Run.__init__

        def init(run, *a, **kw):
            real(run, *a, **kw)
            run._results_lock = Trap()
        with mock.patch.object(ntpset._Run, "__init__", init):
            self.assertEqual(self.run_it(["6"]), 1)
        self.assertTrue(fired)
        self.assertEqual(sorted(self.started), [f"10.0.0.{n}" for n in range(1, 6)])
        self.assertEqual({r[2]: r[-2] for r in self.sheet()[1:]}["10.0.0.6"], "Not started")

    def test_a_ctrl_c_while_a_result_is_printed_keeps_its_records(self):
        self.many(2)
        hit = []

        def out(line):
            self.lines.append(line)
            if re.match(r"\d/2 asw-\d \(\S+\) SG350", line) and not hit:
                hit.append(line)
                raise KeyboardInterrupt
        self.store.write({"devices": self.devices}, "latest.json")
        self.inputs.append("2")
        ntpset.run(self.cfg, apply=True, by="Tester", every=True, out=out, env=self.env())
        self.assertEqual([r[-2] for r in self.sheet()[1:]], ["Done", "Done"])
        self.assertEqual(len([l for l in self.audit() if " ntp-switch " in l]), 2)

    def test_apply_one_gets_the_run_settings(self):
        self.many(1)
        self.run_it(["1"])
        d, login, stop, kw = self.calls[0]
        self.assertEqual((login, kw["by"], kw["now"](), kw["connect"]), (LOGIN, "Tester", START, devices._connect))
        self.assertFalse(stop.is_set())
        self.assertEqual(kw["shown"], ready_row(d)["plan"], "the lines shown and approved")

    def test_the_lines_shown_are_the_lines_apply_one_compares(self):
        self.devices = [device(1, "SG350 2.5"), device(2, "CBS350 3.5")]
        self.checks["10.0.0.2"] = {"plan": {"aging": ["passwords aging 0"], "set": ["clock source sntp", "sntp server 10.9.0.25 poll"],
                                            "save": ["write memory"]}}
        self.run_it(["2"])
        text = self.text()
        for d, _, _, kw in self.calls:
            self.assertEqual(kw["shown"], ready_row(d, **self.checks.get(d["ip"], {}))["plan"])
            for line in kw["shown"]["set"]:
                self.assertIn(f"      {line}", text)


# ----------------------------------------------------------------------------------------------- decision 5
class AlreadySet(MockedApply):
    def test_a_switch_the_snapshot_calls_default_only_but_the_live_read_has_our_server_is_not_ready(self):
        self.many(4)
        for ip, host, ntp in (("10.0.0.1", SERVERS[0], "synced"), ("10.0.0.2", SERVERS[0], "not-synced"),
                              ("10.0.0.3", SERVERS[1], "not-synced")):
            self.checks[ip] = {"clock": {"ntp": ntp, "servers": [{"host": host}]}}
        self.assertEqual(self.run_it(["2", ]), 0)
        text = self.text()
        self.assertIn("Already set, read just now, left alone (1):\n  asw-1 (10.0.0.1) SG350 2.5\n", text)
        self.assertIn("Our server set, not synced: by hand, left alone (1):\n  asw-2 (10.0.0.2) SG350 2.5\n", text)
        self.assertLess(text.index("Already set, read just now"), text.index("Our server set, not synced"))
        self.assertLess(text.index("Our server set, not synced"), text.index("Ready for this run (2):"))
        self.assertEqual(sorted(self.started), ["10.0.0.3", "10.0.0.4"], "only the switches without our main server")
        self.assertIn("2 switches are ready, 2 are skipped.", text)
        rows = {r[2]: r[-2] for r in self.sheet()[1:]}
        self.assertEqual((rows["10.0.0.1"], rows["10.0.0.2"]), ("Already done (read now)", "Our server set, not synced: by hand"))

    def test_not_synced_ones_do_not_use_up_the_30_places_either(self):
        self.many(32)
        for n in (1, 2, 3):
            self.checks[f"10.0.0.{n}"] = {"clock": {"ntp": "not-synced", "servers": [{"host": SERVERS[0]}]}}
        self.run_it(["29"])
        self.assertEqual(sorted(self.started), sorted(f"10.0.0.{n}" for n in range(4, 33)))

    def test_they_do_not_use_up_the_30_places(self):
        self.many(45)
        for n in range(1, 11):
            self.checks[f"10.0.0.{n}"] = {"clock": {"ntp": "synced", "servers": [{"host": SERVERS[0]}]}}
        self.run_it(["30"])
        self.assertEqual(len(self.started), 30)
        self.assertNotIn("10.0.0.5", self.started)
        self.assertIn("5 more wait for the next run.", self.text())


class Pilot(MockedApply):
    def test_a_normal_run_takes_only_tested_types(self):
        self.devices = [device(1, "SG350 2.5"), device(2, "SG350 2.4"), device(3, "SG300 1.3")]
        self.assertEqual(self.run_it(["1"]), 0)
        self.assertEqual(self.started, ["10.0.0.1"])
        rows = {r[2]: r[-2] for r in self.sheet()[1:]}
        self.assertEqual((rows["10.0.0.2"], rows["10.0.0.3"]), ("Type not piloted yet", "Type not piloted yet"))

    def test_an_unreadable_tested_file_means_none_is_tested(self):
        with open(self.store.path("state", "ntp-tested.json"), "w") as fh:
            fh.write("[1, 2")
        self.many(2)
        self.assertEqual(self.run_it(["0"]), 1)
        self.assertEqual(self.started, [])
        self.assertIn("No switch is ready", self.text())

    def test_pilot_one_per_untested_type_right_clocks_first_three_at_a_time(self):
        self.devices = [device(1, "SG350 2.4", offset=900), device(2, "SG350 2.4", offset=-3), device(3, "SG300 1.3", offset=40),
                        device(4, "SG350 2.5", offset=0), device(5, "CBS350 3.5", offset=1),
                        device(6, "C1300 4.1", offset=None), device(7, "C1000 15.2", offset=-20)]
        self.store.write({"SG350 2.5": {"by": "x", "at": "y", "how": "pilot"}}, "state", "ntp-tested.json")
        for n in range(1, 8):
            self.delay[f"10.0.0.{n}"] = 0.2
        self.after["10.0.0.5"] = 3
        self.assertEqual(self.run_it(["5"], every=False, pilot=True), 0)
        self.assertEqual(sorted(self.started[:3]), ["10.0.0.2", "10.0.0.5", "10.0.0.7"])
        self.assertEqual(sorted(self.started[3:]), ["10.0.0.3", "10.0.0.6"])
        self.assertEqual(self.most, 3)
        pilots = self.store.read("state", "ntp-pilot.json")
        self.assertEqual(sorted(pilots), ["C1000 15.2", "C1300 4.1", "CBS350 3.5", "SG300 1.3", "SG350 2.4"])
        self.assertEqual({k: (v["ip"], v["by"], v["savedAt"]) for k, v in pilots.items()}["SG350 2.4"],
                         ("10.0.0.2", "Tester", "2026-12-17T06:00:00Z"))
        self.assertEqual(self.store.read("state", "ntp-tested.json"), {"SG350 2.5": {"by": "x", "at": "y", "how": "pilot"}},
                         "a pilot does not mark a type tested by itself")

    def test_pilot_takes_at_most_14(self):
        self.store.write({}, "state", "ntp-tested.json")
        self.devices = []
        for n in range(1, 17):
            d = device(n, "CBS350 3.5", offset=n)
            d["version"] = f"3.{n}.0.1"
            self.devices.append(d)
        self.assertEqual(self.run_it(["14"], every=False, pilot=True), 0)
        self.assertEqual(sorted(self.started, key=lambda ip: int(ip.split(".")[-1])), [f"10.0.0.{n}" for n in range(1, 15)])
        self.assertIn("[asked] Type 14 to start, or anything else to stop: ", self.lines)

    def test_a_type_waiting_for_its_check_is_not_piloted_again(self):
        self.store.write({}, "state", "ntp-tested.json")
        self.store.write({"SG350 2.4": {"ip": "10.0.0.9", "savedAt": "2026-12-17T05:50:00Z"}}, "state", "ntp-pilot.json")
        self.devices = [device(1, "SG350 2.4"), device(2, "SG300 1.3")]
        self.assertEqual(self.run_it(["1"], every=False, pilot=True), 0)
        self.assertEqual(self.started, ["10.0.0.2"])
        self.assertIn("Waiting for ntp-set --check-pilot, not taken again: SG350 2.4", self.text())

    def test_only_done_switches_go_in_the_pilot_record(self):
        self.store.write({}, "state", "ntp-tested.json")
        self.devices = [device(1, "SG350 2.4"), device(2, "SG300 1.3")]
        self.results["10.0.0.2"] = Outcome("Skipped", "Uses time ranges: by hand")
        self.run_it(["2"], every=False, pilot=True)
        self.assertEqual(sorted(self.store.read("state", "ntp-pilot.json")), ["SG350 2.4"])


class CheckPilot(Base):
    def pilot(self, kind="SG350 2.5", minutes=16, n=1, **attrs):
        fake = self.add(n, kind, **attrs)
        fake.presync()
        saved = START - timedelta(minutes=minutes)
        record = self.store.read("state", "ntp-pilot.json", default={}) or {}
        record[kind] = {"ip": f"10.0.0.{n}", "hostname": f"asw-{n}", "platform": fake.platform, "credentialSet": "set2",
                        "savedAt": saved.strftime("%Y-%m-%dT%H:%M:%SZ"), "by": "Amey"}
        self.store.write(record, "state", "ntp-pilot.json")
        return fake

    def check(self):
        self.store.write({}, "state", "ntp-tested.json")
        return ntpset.check_pilot(self.cfg, out=self.lines.append, env=self.env())

    def test_too_early_says_how_long_to_wait(self):
        fake = self.pilot(minutes=6)
        self.assertEqual(self.check(), 1)
        self.assertIn("SG350 2.5 asw-1 (10.0.0.1): saved 6 minutes ago; check again in 9 minutes.", self.text())
        self.assertEqual(fake.connects, 0)
        self.assertEqual(self.store.read("state", "ntp-tested.json"), {})

    def test_a_good_pilot_marks_its_type_tested(self):
        for kind in ("SG350 2.5", "C9200L 17.9", "SG300 1.4"):
            with self.subTest(kind=kind):
                self.fakes, self.devices, self.lines = {}, [], []
                self.store.write({}, "state", "ntp-pilot.json")
                fake = self.pilot(kind, minutes=15)
                self.assertEqual(self.check(), 0)
                self.assertIn(f"{kind} asw-1 (10.0.0.1): passed", self.text())
                self.assertEqual(self.store.read("state", "ntp-tested.json"),
                                 {kind: {"by": "Amey", "at": "2026-12-17T06:00:00Z", "how": "pilot"}})
                self.assertEqual(self.store.read("state", "ntp-pilot.json"), {})
                self.assertTrue(set(fake.received) <= ntpset.SHOWS, "read-only")
        self.assertTrue(any("ntp-pilot-passed type=SG350_2.5" in line for line in self.audit()))

    def test_a_pilot_that_fails_stays_untested(self):
        def not_synced(f):
            f.never_sync, f.polls, f.last_synced = True, 0, False

        def not_saved(f):
            f.startup = [line for line in f.startup if "server" not in line]
        for name, change, words in [("not synced", not_synced, "Not synchronised"),
                                    ("not saved", not_saved, "does not have our NTP servers"),
                                    ("login", lambda f: f.logins.append("auth"), "The new login failed"),
                                    ("expired", lambda f: setattr(f, "expired", True), "asks for a new password"),
                                    ("user", lambda f: f.logins.append("user"), "# prompt")]:
            with self.subTest(name):
                self.fakes, self.devices, self.lines = {}, [], []
                self.store.write({}, "state", "ntp-pilot.json")
                change(self.pilot())
                self.assertEqual(self.check(), 1)
                self.assertIn(words, self.text())
                self.assertEqual(self.store.read("state", "ntp-tested.json"), {})
                self.assertIn("SG350 2.5", self.store.read("state", "ntp-pilot.json"))

    def test_needs_enabled_and_a_pilot(self):
        self.assertEqual(self.check(), 1)
        self.assertIn("No pilot switch waits for its check", self.text())
        self.cfg = make_cfg(self.data, enabled=False)
        self.pilot()
        self.assertEqual(self.check(), 1)
        self.assertIn("[ntp] enabled is false", self.text())
        self.assertEqual(self.fakes["10.0.0.1"].connects, 0)


class MarkTested(Base):
    """--mark-tested TYPE --ip IP --by NAME: a type piloted by hand. The pilot switch is read first (read-only, a new
    login); then the person types how many switches the type opens."""

    def setUp(self):
        super().setUp()
        self.store.write({}, "state", "ntp-tested.json")
        self.pilot = self.add(1, "CBS350 3.5")
        self.pilot.presync()
        self.add(2, "CBS350 3.5")
        self.add(3, "SG350 2.5")

    def mark(self, kind="CBS350 3.5", ip="10.0.0.1", by="Amey", answers=("2",)):
        self.store.write({"devices": self.devices}, "latest.json")
        self.inputs.extend(answers)
        return ntpset.mark_tested(self.cfg, kind, by, ip=ip, out=self.lines.append, env=self.env())

    def tested(self):
        return self.store.read("state", "ntp-tested.json")

    def test_a_good_pilot_switch_and_the_count_typed(self):
        self.assertEqual(self.mark(), 0)
        text = self.text()
        self.assertIn("asw-1 (10.0.0.1) CBS350 3.5: synchronised to our main NTP server 10.9.0.25, our NTP servers are in the "
                      "saved configuration, a new login reaches # at level 15.", text)
        self.assertIn("2 switches on the dashboard are CBS350 3.5: normal runs take them once it is recorded.", text)
        self.assertIn("[asked] Type 2 to record CBS350 3.5 as tested, or anything else to stop: ", self.lines)
        self.assertIn("CBS350 3.5 is recorded as tested by hand, by Amey. Normal runs now take CBS350 3.5.", text)
        self.assertEqual(self.tested(), {"CBS350 3.5": {"by": "Amey", "at": "2026-12-17T06:00:00Z", "how": "by hand", "ip": "10.0.0.1"}})
        self.assertTrue(any('ntp-mark-tested type=CBS350_3.5 by="Amey"' in line for line in self.audit()))
        self.assertTrue(set(self.pilot.received) <= ntpset.SHOWS, "read-only")
        self.assertEqual((self.pilot.connects, self.fakes["10.0.0.2"].connects, self.fakes["10.0.0.3"].connects), (1, 0, 0))
        self.assertFalse(self.store.running("ntp.lock"))
        # a type marked by hand is taken by a normal run (asw-1 is already set: the live read shows it)
        self.lines.clear()
        self.assertEqual(self.run_it(["1"]), 0)
        self.assertTrue(self.changed(self.fakes["10.0.0.2"]))
        self.assertFalse(self.changed(self.pilot))

    def test_anything_but_the_count_records_nothing(self):
        for answers in (["3"], ["1"], [""], ["two"], [], [KeyboardInterrupt]):
            with self.subTest(answers=answers):
                self.inputs.clear()
                self.lines.clear()
                self.assertEqual(self.mark(answers=answers), 1)
                self.assertIn("Nothing was recorded.", self.text())
                self.assertEqual(self.tested(), {})
                self.assertFalse(self.store.running("ntp.lock"))
        self.assertFalse(any("ntp-mark-tested" in line for line in self.audit()))

    def test_a_type_that_no_switch_has_is_refused_before_any_login(self):
        self.assertEqual(self.mark("CBS350 3.6"), 1)
        self.assertIn('No switch on the dashboard is a CBS350 3.6. Write the type as the reports show it, e.g. "CBS350 3.5". '
                      "Nothing was recorded.", self.text())
        self.assertEqual((self.pilot.connects, self.tested()), (0, {}))
        self.assertNotIn("[asked]", self.text())

    def test_the_switch_must_be_on_the_dashboard_and_of_that_type(self):
        self.assertEqual(self.mark("SG350 2.5"), 1)
        self.assertIn("asw-1 (10.0.0.1) is a CBS350 3.5, not SG350 2.5. Give the IP of the switch piloted by hand. "
                      "Nothing was recorded.", self.text())
        self.assertEqual(self.mark(ip="10.0.0.99"), 1)
        self.assertIn("No switch on the dashboard has the IP 10.0.0.99. Nothing was recorded.", self.text())
        self.assertEqual((self.pilot.connects, self.tested()), (0, {}))

    def test_a_pilot_switch_that_is_not_right_records_nothing(self):
        def not_synced(f):
            f.never_sync, f.polls, f.last_synced = True, 0, False

        def backup_only(f):
            f.model.servers.reverse()  # synchronised to the backup server

        def not_saved(f):
            f.startup = [line for line in f.startup if "server" not in line]
        for name, change, words in [("not synced", not_synced, "Not synchronised"),
                                    ("backup", backup_only, f"Not synchronised: Synchronised to another server ({SERVERS[1]})"),
                                    ("not saved", not_saved, "The saved configuration does not have our NTP servers"),
                                    ("login", lambda f: f.logins.append("auth"), "The new login failed"),
                                    ("user", lambda f: f.logins.append("user"), "The new login does not reach the # prompt"),
                                    ("level", lambda f: f.logins.append("level5"), "The new login has privilege level 5, not 15")]:
            with self.subTest(name):
                self.fakes, self.devices, self.lines = {}, [], []
                fake = self.add(1, "CBS350 3.5")
                fake.presync()
                self.add(2, "CBS350 3.5")
                change(fake)
                self.assertEqual(self.mark(), 1)
                self.assertIn(f"asw-1 (10.0.0.1) CBS350 3.5: not passed: {words}", self.text())
                self.assertIn("CBS350 3.5 is not recorded as tested. Nothing was recorded.", self.text())
                self.assertNotIn("[asked]", self.text())
                self.assertEqual(self.tested(), {})
                self.assertTrue(set(fake.received) <= ntpset.SHOWS, "read-only")

    def test_the_form_of_type_and_name(self):
        for bad in ("CBS 3.5", "CBS350 3", "CBS350 3.5x", "cbs350 3.5", "C9300 17.9", "", "SG350 2.5\nSG300 1.3"):
            with self.subTest(bad=bad):
                self.assertEqual(self.mark(bad), 1)
        self.assertEqual(self.mark(by=""), 1)
        self.assertIn("Say who piloted it", self.text())
        self.assertEqual((self.pilot.connects, self.tested()), (0, {}))

    def test_not_while_a_discovery_run_is_active(self):
        self.store.acquire({"trigger": "manual"})
        self.assertEqual(self.mark(), 2)
        self.assertIn("A discovery run is active. Try again when it finishes.", self.text())
        self.assertEqual(self.pilot.connects, 0)


class ClearJournal(Base):
    """--clear-journal IP --by NAME: takes one switch off the tool's list of unfinished switches. No switch is touched."""

    def setUp(self):
        super().setUp()
        self.fake = self.add(9)
        self.journal_before = {"10.0.0.9": {"step": "new login", "since": "2026-12-17T05:00:00Z", "by": "Amey"},
                               "10.0.0.8": {"step": "save", "since": "2026-12-17T05:10:00Z", "by": "Amey"},
                               "10.0.0.50": {"step": "wait", "since": "2026-12-17T05:20:00Z", "by": "Tester"}}
        self.store.write(self.journal_before, "state", "ntp-journal.json")
        self.store.write({"devices": self.devices}, "latest.json")

    def clear(self, ip="10.0.0.9", by="Amey", answers=("asw-9",)):
        self.inputs.extend(answers)
        return ntpset.clear_journal(self.cfg, ip, by, out=self.lines.append, env=self.env())

    def test_typing_the_switch_name_removes_only_that_entry(self):
        held = []
        write = Store.write

        def watch(store, data, *parts):
            if parts == ntpapply.JOURNAL:
                held.append(ntpapply._JOURNAL_LOCK.locked())
            return write(store, data, *parts)
        with mock.patch.object(Store, "write", watch):
            self.assertEqual(self.clear(), 0)
        text = self.text()
        self.assertIn("asw-9 (10.0.0.9): unfinished at the step 'new login' since 2026-12-17T05:00:00Z, by Amey", text)
        self.assertIn("[asked] Type the switch name to remove it from the tool's list: ", self.lines)
        self.assertIn("asw-9 (10.0.0.9) is removed from the tool's list. The next check reads it again like any other switch.", text)
        self.assertEqual(self.journal(), {k: v for k, v in self.journal_before.items() if k != "10.0.0.9"})
        self.assertEqual(held, [True], "written once, under the journal lock")
        self.assertTrue(any('ntp-journal-clear ip=10.0.0.9 by="Amey"' in line for line in self.audit()))
        self.assertEqual(self.fake.connects, 0, "the switch is never touched")
        self.assertFalse(self.store.running("ntp.lock"))

    def test_a_switch_the_dashboard_does_not_know_is_named_by_its_ip(self):
        self.assertEqual(self.clear("10.0.0.50", answers=["10.0.0.50"]), 0)
        self.assertNotIn("10.0.0.50", self.journal())

    def test_anything_but_the_name_removes_nothing(self):
        for answers in (["asw-8"], ["10.0.0.9"], ["ASW-9"], [""], [], [KeyboardInterrupt]):
            with self.subTest(answers=answers):
                self.inputs.clear()
                self.lines.clear()
                self.assertEqual(self.clear(answers=answers), 1)
                self.assertIn("Nothing was removed.", self.text())
                self.assertEqual(self.journal(), self.journal_before)
                self.assertFalse(self.store.running("ntp.lock"))
        self.assertFalse(any("ntp-journal-clear" in line for line in self.audit()))

    def test_an_ip_that_is_not_in_the_journal(self):
        self.assertEqual(self.clear("10.0.0.7"), 1)
        self.assertIn("10.0.0.7 is not in the tool's list of unfinished switches. The list has: 10.0.0.8, 10.0.0.9, 10.0.0.50. "
                      "Nothing was removed.", self.text())
        self.assertNotIn("[asked]", self.text())

    def test_refused_while_an_apply_run_holds_the_lock(self):
        self.store.acquire({"action": "ntp-set", "apply": True, "by": "Tester"}, "ntp.lock")
        self.assertEqual(self.clear(), 2)
        self.assertIn("An ntp-set --apply run is active. Try again when it finishes. Nothing was removed.", self.text())
        self.assertEqual(self.journal(), self.journal_before)
        self.assertTrue(self.store.running("ntp.lock"), "the run keeps its lock")
        self.store.release("ntp.lock")
        self.store.acquire({"action": "ntp-set", "check": "pilot"}, "ntp.lock")
        self.assertEqual(self.clear(), 2)
        self.assertIn("Another ntp-set is running. Try again when it finishes. Nothing was removed.", self.text())
        self.assertEqual(self.journal(), self.journal_before)

    def test_a_name_and_a_readable_journal_are_needed(self):
        self.assertEqual(self.clear(by=""), 1)
        self.assertIn("Say who runs it: --by NAME", self.text())
        with open(self.store.path("state", "ntp-journal.json"), "w") as fh:
            fh.write("{broken")
        self.assertEqual(self.clear(), 1)
        self.assertIn("cannot be read. A person must look at it first. Nothing was removed.", self.text())
        self.assertNotIn("[asked]", self.text())


# ----------------------------------------------------------------------------------------------- decision 7
class Hold(MockedApply):
    def person(self, held, ip="10.0.0.2"):
        self.results[ip] = Outcome("Needs a person", "The new login after the clock change failed 3 times (Login failed: "
                                   "authentication failed). The first session is kept open; nothing was saved and nothing undone.",
                                   servers_before=["pool.ntp.org"], aging_before=180, held=held)

    def test_the_hold_shows_the_switch_and_waits_for_close_with_the_exact_name(self):
        self.many(2)
        held = FakeHeld()
        self.person(held)
        outcome = self.results["10.0.0.2"]

        def apply_writes_its_journal(stop):
            self.store.write({"10.0.0.2": {"step": "new login", "since": "x", "by": "Tester"}}, "state", "ntp-journal.json")
            return outcome
        self.results["10.0.0.2"] = apply_writes_its_journal
        self.assertEqual(self.run_it(["2", "", "x", "close", "close asw-1", "close ASW-2", "close asw-2"]), 1)
        text = self.text()
        self.assertIn("Needs a person: asw-2 (10.0.0.2)", text)
        self.assertIn("The new login after the clock change failed 3 times", text)
        for choice in ("  r            try the login again", "  t            type one line on the open session",
                       "  close asw-2  give up the session"):
            self.assertIn(choice, text)
        self.assertEqual(held.closed, 1)
        self.assertEqual(self.lines.count("[asked] Choice for asw-2 (r, t or close asw-2): "), 6)
        self.assertIn("Closed. asw-2 stays in the journal as Needs a person", text)
        self.assertIn("10.0.0.2", self.journal())
        self.assertEqual({r[2]: r[-2] for r in self.sheet()[1:]}["10.0.0.2"], "Needs a person")

    def test_retry_the_login_then_the_run_saves(self):
        self.many(2)
        held = FakeHeld(logins=[False, True], finish=Outcome("Done", servers_before=["pool.ntp.org"], aging_before=180))
        self.person(held)
        self.assertEqual(self.run_it(["2", "r", "r"]), 0, "every switch ended well")
        text = self.text()
        self.assertIn("The login still fails. The session stays open.", text)
        self.assertIn("The login works again: checking and saving asw-2", text)
        self.assertIn("asw-2 (10.0.0.2) SG350 2.5: Done", text)
        self.assertEqual({r[2]: r[-2] for r in self.sheet()[1:]}["10.0.0.2"], "Done")
        self.assertTrue(any('ntp-switch ip=10.0.0.2 type=SG350_2.5 result="Done"' in l for l in self.audit()))

    def test_finish_refused_keeps_the_session(self):
        self.many(2)
        held = FakeHeld(logins=[True])
        held.finish = None

        def refuse():
            raise ntpapply.HoldError("The session is not at the prompt")
        held.finish_run = refuse
        self.person(held)
        self.run_it(["2", "r", "close asw-2"])
        self.assertIn("Not saved: The session is not at the prompt. The session stays open.", self.text())
        self.assertEqual(held.closed, 1)

    def test_a_finish_that_needs_a_person_again_holds_again(self):
        self.many(2)
        second = FakeHeld()
        held = FakeHeld(logins=[True], finish=Outcome("Needs a person", "The configuration may already be saved", held=second))
        self.person(held)
        self.run_it(["2", "r", "close asw-2"])
        self.assertEqual(second.closed, 1)
        self.assertEqual(self.text().count("Needs a person: asw-2 (10.0.0.2)"), 2)

    def test_type_one_line(self):
        self.many(2)
        held = FakeHeld(answers={"show users": "Line User\n con admin\nasw-2#",
                                 "username admin password 0": "Enter new password:"})
        self.person(held)
        self.run_it(["2", "t", "show users", "t", "username admin password 0", "t", "N3w-secret", "close asw-2"])
        self.assertEqual(held.sent, ["show users", "username admin password 0", "N3w-secret"])
        self.assertIn(" con admin", self.lines)
        self.assertEqual(len(self.secret_prompts), 1, "after a password question the line is read without echo")
        self.assertNotIn("N3w-secret", "\n".join(l for l in self.lines if not l.startswith("[asked]")))

    def test_it_never_closes_by_itself(self):
        self.many(2)
        held = FakeHeld()
        self.person(held)
        answers = ["2", "", "q", "exit", "close", "quit"]
        real_ask = self.ask

        def ask(prompt):
            held.events.append("ask")
            return real_ask(prompt)
        self.ask = ask
        self.run_it(answers)
        self.assertEqual(held.events[-1], "close")
        self.assertEqual(held.events.count("close"), 1)
        self.assertEqual(held.events[:-1].count("ask"), 7, "asked again and again; closed only when the input ended")
        self.assertIn("No more input: closing every held session and ending.", self.text())

    def test_ctrl_c_twice_in_the_hold_closes_every_held_session(self):
        self.many(3)
        first, second = FakeHeld(), FakeHeld()
        self.person(first, "10.0.0.2")
        self.person(second, "10.0.0.3")
        self.assertEqual(self.run_it(["3", KeyboardInterrupt, "x", KeyboardInterrupt, KeyboardInterrupt]), 1)
        self.assertEqual((first.closed >= 1, second.closed >= 1), (True, True))
        self.assertIn("Press Ctrl+C again to close every held session and end.", self.text())
        self.assertIn("Closing every held session and ending.", self.text())
        self.assertEqual(len(self.sheet()), 4)
        self.assertFalse(self.store.running("ntp.lock"))

    def test_one_ctrl_c_anywhere_keeps_the_held_sessions(self):
        for trigger in ("Needs a person: asw-2", "  t            type one line", "done", "Choice for", "No new switch starts"):
            with self.subTest(trigger=trigger):
                self.lines, self.inputs, self.started = [], deque(), []
                self.many(2)
                held = FakeHeld()
                self.person(held)
                hit = []

                def out(line):
                    self.lines.append(line)
                    if line.startswith(trigger) and not hit:
                        hit.append(line)
                        raise KeyboardInterrupt
                self.store.write({"devices": self.devices}, "latest.json")
                self.inputs.extend(["2", "t", "show clock", "close asw-2"])
                real_ask = self.ask

                def ask(prompt, trigger=trigger, hit=hit):
                    if prompt.startswith(trigger) and not hit:
                        hit.append(prompt)
                        raise KeyboardInterrupt
                    return real_ask(prompt)
                self.ask = ask
                code = ntpset.run(self.cfg, apply=True, by="Tester", every=True, out=out, env=self.env())
                self.ask = real_ask
                self.assertEqual(code, 1)
                self.assertTrue(hit)
                self.assertEqual(held.closed, 1)
                self.assertIn("Closed. asw-2 stays in the journal as Needs a person", self.text())
                self.assertFalse(self.store.running("ntp.lock"))

    def test_a_ctrl_c_after_the_last_hold_still_writes_the_report(self):
        for trigger in ("Closed. asw-2", "Report:"):
            with self.subTest(trigger=trigger):
                self.lines, self.inputs, self.started = [], deque(), []
                for name in os.listdir(self.store.path("ntp")) if os.path.isdir(self.store.path("ntp")) else []:
                    if name.endswith(".xlsx"):
                        os.remove(self.store.path("ntp", name))
                self.many(2)
                held = FakeHeld()
                self.person(held)
                hit = []

                def out(line):
                    self.lines.append(line)
                    if line.startswith(trigger) and not hit:
                        hit.append(line)
                        raise KeyboardInterrupt
                self.store.write({"devices": self.devices}, "latest.json")
                self.inputs.extend(["2", "close asw-2"])
                code = ntpset.run(self.cfg, apply=True, by="Tester", every=True, out=out, env=self.env())
                self.assertEqual(code, 1)
                self.assertTrue(hit)
                self.assertEqual(held.closed, 1)
                self.assertEqual({r[2]: r[-2] for r in self.sheet()[1:]}["10.0.0.2"], "Needs a person")
                self.assertFalse(self.store.running("ntp.lock"))

    def test_every_held_session_is_closed_after_an_error(self):
        self.many(2)
        held = FakeHeld()
        self.person(held)

        def out(line):
            self.lines.append(line)
            if line.startswith("Needs a person: asw-2"):
                raise RuntimeError("the screen broke")
        self.store.write({"devices": self.devices}, "latest.json")
        self.inputs.append("2")
        with self.assertRaises(RuntimeError):
            ntpset.run(self.cfg, apply=True, by="Tester", every=True, out=out, env=self.env())
        self.assertEqual(held.closed, 1)
        self.assertFalse(self.store.running("ntp.lock"))

    def test_the_hold_comes_after_the_switches_in_progress(self):
        self.many(3)
        held = FakeHeld()
        self.person(held)
        self.delay.update({"10.0.0.2": 0.01, "10.0.0.1": 0.4, "10.0.0.3": 0.4})
        self.after["10.0.0.2"] = 3
        self.run_it(["3", "close asw-2"])
        lines = self.lines
        hold_at = lines.index("Needs a person: asw-2 (10.0.0.2)")
        self.assertEqual(len([l for l in lines[:hold_at] if re.match(r"\d+/3 asw-\d \(\S+\) SG350", l)]), 3)


# ----------------------------------------------------------------------------------------------- decision 8
class Lock(MockedApply):
    def test_the_lock_is_held_and_kept_fresh_during_the_run(self):
        self.many(1)
        lock = self.store.path("state", "ntp.lock")
        seen = []

        def slow(stop):
            old = time.time() - 3600
            os.utime(lock, (old, old))
            time.sleep(0.4)
            seen.append(os.path.getmtime(lock) > old + 3000)
            return Outcome("Done")
        self.results["10.0.0.1"] = slow
        with mock.patch.object(ntpset, "LOCK_REFRESH_SECONDS", 0.05):
            self.assertEqual(self.run_it(["1"]), 0)
        self.assertEqual(seen, [True])
        self.assertFalse(os.path.exists(lock))

    def test_the_read_only_check_refuses_while_changes_run(self):
        self.many(1)
        self.store.acquire({"action": "ntp-set", "apply": True}, "ntp.lock")
        self.store.write({"devices": self.devices}, "latest.json")
        self.assertEqual(ntpset.run(self.cfg, every=True, out=self.lines.append), 2)
        self.assertIn("Another ntp-set is running", self.text())


class DiscoveryWaits(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cfg = config.validate({"collector": {"switch_username": "u", "data_dir": tmp.name}, "subnets": [{"cidr": "10.0.0.0/30"}]})
        self.store = Store(tmp.name)
        self.store.acquire({"action": "ntp-set", "apply": True}, "ntp.lock")
        self.slept = []

    def full_run(self, trigger, release_after=None):
        def sleep(seconds):
            self.slept.append(seconds)
            if release_after and len(self.slept) == release_after:
                self.store.release("ntp.lock")
        with mock.patch.object(run_mod, "_discover", side_effect=RuntimeError("started")) as discover, \
                self.assertLogs("netmon.run", level="INFO"):
            code = run_mod.full_run(self.cfg, trigger, "net@somaiya.edu", sleep=sleep)
        return code, discover.call_count

    def test_a_scheduled_run_waits_for_the_ntp_run(self):
        self.assertEqual(self.full_run("scheduled", release_after=3), (1, 1))
        self.assertEqual(self.slept, [60, 60, 60])

    def test_a_scheduled_run_starts_after_30_minutes_anyway(self):
        self.assertEqual(self.full_run("scheduled"), (1, 1))
        self.assertEqual(self.slept, [60] * 30)
        with open(self.store.path("audit.log"), encoding="utf-8") as fh:
            self.assertIn("run-ntp-wait-over", fh.read())

    def test_a_manual_run_refuses(self):
        self.assertEqual(self.full_run("manual"), (2, 0))
        self.assertEqual(self.slept, [])
        with open(self.store.path("audit.log"), encoding="utf-8") as fh:
            self.assertIn("run-refused trigger=manual", fh.read())
        self.assertFalse(self.store.running(), "run.lock was never taken")

    def test_no_ntp_run_no_wait(self):
        self.store.release("ntp.lock")
        self.assertEqual(self.full_run("scheduled"), (1, 1))
        self.assertEqual(self.slept, [])

    def test_a_read_only_ntp_set_does_not_hold_discovery_up(self):
        for info in ({"action": "ntp-set"}, {"action": "ntp-set", "check": "pilot"}):
            with self.subTest(info=info):
                self.store.release("ntp.lock")
                self.store.acquire(info, "ntp.lock")
                self.assertEqual(self.full_run("scheduled"), (1, 1))
                self.assertEqual(self.full_run("manual"), (1, 1))
                self.assertEqual(self.slept, [])
                self.store.release()

    def test_an_unreadable_lock_counts_as_a_change_run(self):
        with open(self.store.path("state", "ntp.lock"), "w") as fh:
            fh.write("{")
        self.assertEqual(self.full_run("manual"), (2, 0))


class ApiRefuses(unittest.TestCase):
    def test_run_now_and_refresh_answer_409_while_ntp_changes_run(self):
        from tests.test_server import CLIENT, ORIGIN, info
        from netmon.server import NetmonServer, Verifier
        import http.client
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        cfg = config.validate({"collector": {"switch_username": "u", "data_dir": tmp.name}, "subnets": [{"cidr": "10.0.0.0/24"}],
                               "server": {"host": "127.0.0.1", "port": 0, "google_client_id": CLIENT,
                                          "network_team": ["net@somaiya.edu"]}})
        cfg["_path"] = "unused"
        runs, refreshes = [], []
        httpd = NetmonServer(cfg, verifier=Verifier(CLIENT, ["somaiya.edu"], ["net@somaiya.edu"], fetch=lambda t: info()),
                             start_run=runs.append, start_refresh=lambda email, ip: refreshes.append(ip))
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        self.addCleanup(httpd.server_close)
        self.addCleanup(httpd.shutdown)
        store = Store(tmp.name)
        store.write({"records": []}, "state", "last-run.json")
        store.write({"schema": 1, "devices": [{"ip": "10.0.0.1"}]}, "latest.json")

        def post(path, body):
            conn = http.client.HTTPConnection("127.0.0.1", httpd.server_address[1], timeout=5)
            conn.request("POST", path, body=json.dumps(body), headers={"Authorization": "Bearer good", "Origin": ORIGIN,
                                                                      "Content-Type": "application/json"})
            resp = conn.getresponse()
            data = resp.read()
            conn.close()
            return resp.status, json.loads(data or b"{}")
        store.acquire({"action": "ntp-set", "apply": True}, "ntp.lock")
        self.assertEqual(post("/api/v1/run", {}), (409, {"error": "NTP changes are in progress. Try again later."}))
        self.assertEqual(post("/api/v1/refresh", {"ip": "10.0.0.1"}), (409, {"error": "NTP changes are in progress. Try again later."}))
        self.assertEqual((runs, refreshes), ([], []))
        self.assertFalse(store.running("refresh.lock"))
        store.release("ntp.lock")
        store.acquire({"action": "ntp-set"}, "ntp.lock")  # a read-only check does not block them
        self.assertEqual(post("/api/v1/refresh", {"ip": "10.0.0.1"})[0], 202)
        self.assertEqual(post("/api/v1/run", {})[0], 202)


# ----------------------------------------------------------------------------------------------- decisions 9 and 10
class Records(Base):
    def test_report_switch_files_and_audit(self):
        secret = "snmp-server community s3cretRO ro"
        fake = self.add(1, "SG350 2.5", extra=[secret])
        fake.startup = fake.saved_lines()
        cat = self.add(2, "C9200L 17.9")
        skip = self.add(3, "CBS350 3.5", time_ranges=True)
        self.assertEqual(self.run_it(["3"]), 0)
        sheet = self.sheet()
        self.assertEqual(sheet[0], tuple(ntpset.HEADS + ["Servers before", "Aging before", "Aging now", "Change result", "Remark"]))
        rows = {r[2]: r for r in sheet[1:]}
        self.assertEqual(rows["10.0.0.1"][:6], ("INST-A", "asw-1", "10.0.0.1", "SG350 2.5", "set2", "OK so far"))
        self.assertEqual(rows["10.0.0.1"][10:], ("pool.ntp.org, time-pnp.cisco.com, time-a.timefreq.bldrdoc.gov, "
                                                 "time-b.timefreq.bldrdoc.gov, time-c.timefreq.bldrdoc.gov", 180, 0, "Done", None))
        self.assertEqual(rows["10.0.0.2"][11:14], (None, None, "Done"))
        self.assertEqual(rows["10.0.0.3"][11:14], (0, 0, "Skipped"))
        self.assertEqual(rows["10.0.0.3"][14], "Uses time ranges: by hand")
        day = [n for n in os.listdir(self.store.path("ntp")) if re.fullmatch(r"\d{8}", n)]
        self.assertEqual(len(day), 1)
        files = sorted(os.listdir(self.store.path("ntp", day[0])))
        self.assertEqual(files, ["10.0.0.1.txt", "10.0.0.2.txt", "10.0.0.3.txt"])
        with open(self.store.path("ntp", day[0], "10.0.0.1.txt"), encoding="utf-8") as fh:
            text = fh.read()
        plan_lines = ntpcmd.plan("cisco_s300", "2.5.9.16", [], SERVERS).set
        for line in ["show running-config", "configure terminal", "passwords aging 0", "write memory"] + plan_lines:
            self.assertIn(f" sent: {line}\n", text)
        self.assertIn("snmp-server [hidden]", text)
        for gone in ("s3cretRO", "pw-fixture"):
            self.assertNotIn(gone, text)
        audit = self.audit()
        self.assertEqual(len([l for l in audit if " ntp-apply " in l]), 1)
        run_line = [l for l in audit if " ntp-apply " in l][0]
        for part in ('by="Tester"', "pilot=no", "selected=3", "ready=3", "started=3", "done=2", "skipped=1", "end=finished"):
            self.assertIn(part, run_line)
        self.assertEqual(sorted(re.search(r"ip=(\S+)", l).group(1) for l in audit if " ntp-switch " in l),
                         ["10.0.0.1", "10.0.0.2"], "one line per changed switch")

    def test_a_hidden_line_typed_in_hold_never_reaches_the_file(self):
        fake = self.add(1, "SG350 2.5", logins=["ok", "ok", "auth", "auth", "auth"])
        fake.texts["username admin password 0"] = "Enter new password:"
        self.run_it(["1", "t", "username admin password 0", "t", "N3w-secret", "close asw-1"])
        self.assertEqual(fake.answered, ["N3w-secret"])
        day = [n for n in os.listdir(self.store.path("ntp")) if re.fullmatch(r"\d{8}", n)][0]
        with open(self.store.path("ntp", day, "10.0.0.1.txt"), encoding="utf-8") as fh:
            text = fh.read()
        self.assertIn("sent: (hidden)", text)
        self.assertNotIn("N3w-secret", text + self.text())
        self.assertFalse(fake.sessions[1].alive, "closed by close NAME")
        self.assertEqual(self.journal()["10.0.0.1"]["step"], "new login")


class Fix1(Base):
    def test_lines_typed_in_hold_are_cleaned_as_a_configuration(self):
        import tempfile as tf
        answer = ("hostname asw-1\ninterface GigabitEthernet1/0/1\n description Link to dean office\n"
                  " ip address 10.1.1.1 255.255.255.0\nsnmp-server user mon grp v3 auth sha Abc12345 priv aes 128 Xyz98765\n"
                  "ip access-list extended MGMT\n permit tcp 10.9.0.0 0.0.0.255 any eq 22")
        for typed in ("show run", "sh run", "show running-config | i ip", "more flash:config.text", "(hidden)", "terminal length 0"):
            with self.subTest(typed=typed), tf.TemporaryDirectory() as folder:
                logs = ntpset._SwitchLogs(folder, SERVERS)
                logs("10.0.0.1", "sent", typed)
                logs("10.0.0.1", "answer", answer)
                with open(os.path.join(folder, "10.0.0.1.txt"), encoding="utf-8") as fh:
                    text = fh.read()
                for secret in ("Abc12345", "Xyz98765", "dean office", "10.1.1.1 255", "MGMT", "permit tcp"):
                    self.assertNotIn(secret, text)
                self.assertIn("hostname [hidden]", text)
        with tf.TemporaryDirectory() as folder:  # the module's own reads keep their answers
            logs = ntpset._SwitchLogs(folder, SERVERS)
            for sent, answer in (("show clock", "*11:30:00 IST  Dec 17 2026"), (f"ping {SERVERS[0]}", "4 packets transmitted, 4 packets received"),
                                 ("sntp server 10.9.0.25 poll", ""), ("write memory", "Overwrite file [startup-config].... (Y/N)[N] ?"),
                                 ("Y", "Copy succeeded"), ("show passwords configuration", "Passwords aging is enabled with aging time 180 days.")):
                logs("10.0.0.1", "sent", sent)
                logs("10.0.0.1", "answer", answer)
            with open(os.path.join(folder, "10.0.0.1.txt"), encoding="utf-8") as fh:
                text = fh.read()
            for kept in ("*11:30:00 IST  Dec 17 2026", "4 packets received", "(Y/N)[N] ?", "Copy succeeded", "180 days"):
                self.assertIn(kept, text)

    def test_ctrl_c_right_after_the_lock_is_taken_leaves_no_lock(self):
        self.add(1)
        with mock.patch.object(ntpset, "_LockKeeper", side_effect=KeyboardInterrupt):
            self.assertEqual(self.run_it(["1"]), 1)
        self.assertFalse(os.path.exists(self.store.path("state", "ntp.lock")))
        self.assertIn("Stopped with Ctrl+C. Nothing was changed.", self.text())

    def test_unfinished_switches_are_listed_before_a_wrong_institute(self):
        self.add(1)
        self.store.write({"10.0.0.3": {"step": "save", "since": "x", "by": "Amey"}}, "state", "ntp-journal.json")
        self.assertEqual(self.run_it(["1"], institutes=["NOPE"]), 1)
        self.assertIn("10.0.0.3: unfinished at the step 'save'", self.text())
        self.assertIn("No institute called NOPE", self.text())
        self.lines.clear()
        self.assertEqual(ntpset.run(self.cfg, institutes=["NOPE"], out=self.lines.append), 1)
        self.assertIn("10.0.0.3: unfinished at the step 'save'", self.text())

    def test_any_ip_of_a_switch_in_the_journal_keeps_it_out(self):
        fake = self.add(1)
        self.devices[0]["ips"] = ["10.0.0.50"]
        self.store.write({"10.0.0.50": {"step": "wait", "since": "x", "by": "Amey"}}, "state", "ntp-journal.json")
        self.assertEqual(self.run_it(["1"]), 1)
        self.assertEqual(fake.connects, 0)
        self.assertEqual(ntpset.run(self.cfg, every=True, out=self.lines.append), 1)
        self.assertEqual(fake.connects, 0)

    def test_mark_tested_waits_for_no_other_ntp_set(self):
        self.add(1, "SG300 1.3").presync()
        self.store.write({"devices": self.devices}, "latest.json")
        self.store.acquire({"action": "ntp-set", "check": "pilot"}, "ntp.lock")
        self.assertEqual(ntpset.mark_tested(self.cfg, "SG300 1.3", "Amey", ip="10.0.0.1", out=self.lines.append, env=self.env()), 2)
        self.assertIn("Another ntp-set is running", self.text())
        self.assertNotIn("SG300 1.3", self.store.read("state", "ntp-tested.json"))
        self.assertEqual(self.fakes["10.0.0.1"].connects, 0)
        self.assertTrue(self.store.running("ntp.lock"), "the other one keeps its lock")
        self.store.release("ntp.lock")
        self.inputs.append("1")
        self.assertEqual(ntpset.mark_tested(self.cfg, "SG300 1.3", "Amey", ip="10.0.0.1", out=self.lines.append, env=self.env()), 0)
        self.assertFalse(self.store.running("ntp.lock"))


class EndToEnd(Base):
    """`python -m netmon ntp-set --apply` through main(), 6 fake switches, one of them held and finished with r."""

    def test_six_switches(self):
        from netmon import __main__ as cli
        kinds = ["CBS350 3.5", "C9200L 17.9", "SG300 1.4", "C1300 4.1", "C1000 15.2", "SG350 2.5"]
        for n, kind in enumerate(kinds, 1):
            self.add(n, kind)
        held = self.fakes["10.0.0.6"]
        held.logins[:] = ["ok", "ok", "auth", "auth", "auth", "ok"]
        self.store.write({"devices": self.devices}, "latest.json")
        out = io.StringIO()
        answers = deque(["6", "r"])
        with mock.patch.object(config, "load", return_value=self.cfg), mock.patch("logging.basicConfig"), \
                mock.patch("logging.FileHandler"), mock.patch("builtins.input", side_effect=lambda prompt="": answers.popleft()), \
                mock.patch.object(ntpset, "_now", self.clock.now), mock.patch.object(ntpset, "_sleep", self.clock.sleep), \
                mock.patch.object(ntpset, "sntp_offset", return_value=0.3), mock.patch("sys.stdout", out):
            code = cli.main(["ntp-set", "--all", "--apply", "--by", "Tester"])
        text = out.getvalue()
        self.assertEqual(code, 0, "the held switch was finished with r")
        self.assertIn("6 switches are ready, 0 are skipped.", text)
        for n, kind in enumerate(kinds[:5], 1):
            self.assertRegex(text, rf"\d/6 asw-{n} \(10\.0\.0\.{n}\) {re.escape(kind)}: Done\n")
        self.assertIn("asw-6 (10.0.0.6) SG350 2.5: Needs a person. The new login after the clock change failed 3 times", text)
        self.assertIn("asw-6 (10.0.0.6) SG350 2.5: Done", text.split("The login works again")[1])
        for fake in self.fakes.values():
            self.assertTrue(fake.saves and fake.saves[-1] is not None, fake.kind)
            self.assertTrue(all(not s.alive for s in fake.sessions), f"{fake.kind}: every session closed")
        self.assertEqual(self.journal(), {})
        self.assertEqual([r[-2] for r in self.sheet()[1:]], ["Done"] * 6)
        self.assertFalse(self.store.running("ntp.lock"))
        self.assertNotIn("pw-fixture", text)


class CommandLine(unittest.TestCase):
    def test_options(self):
        from netmon import __main__ as cli
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        cfg = make_cfg(tmp.name)
        with mock.patch.object(config, "load", return_value=cfg), mock.patch("logging.basicConfig"), \
                mock.patch("logging.FileHandler"), mock.patch("netmon.ntpset.run", return_value=0) as run, \
                mock.patch("netmon.ntpset.check_pilot", return_value=0) as check, \
                mock.patch("netmon.ntpset.mark_tested", return_value=0) as mark, \
                mock.patch("netmon.ntpset.clear_journal", return_value=0) as clear:
            self.assertEqual(cli.main(["ntp-set", "--institute", "A B", "--apply", "--by", "Amey"]), 0)
            run.assert_called_once_with(cfg, every=False, institutes=["A B"], ips=[], pilot=False, samples=False,
                                        apply=True, by="Amey")
            self.assertEqual(cli.main(["ntp-set", "--pilot", "--apply", "--by", "Amey"]), 0)
            self.assertTrue(run.call_args.kwargs["pilot"])
            self.assertEqual(cli.main(["ntp-set", "--check-pilot"]), 0)
            check.assert_called_once_with(cfg)
            self.assertEqual(cli.main(["ntp-set", "--mark-tested", "CBS350 3.5", "--ip", "10.0.0.1", "--by", "Amey"]), 0)
            mark.assert_called_once_with(cfg, "CBS350 3.5", "Amey", ip="10.0.0.1")
            self.assertEqual(cli.main(["ntp-set", "--clear-journal", "10.0.0.9", "--by", "Amey"]), 0)
            clear.assert_called_once_with(cfg, "10.0.0.9", "Amey")
            errors = {}
            for argv in (["ntp-set", "--all", "--apply"], ["ntp-set", "--mark-tested", "CBS350 3.5", "--ip", "10.0.0.1"],
                         ["ntp-set", "--mark-tested", "CBS350 3.5", "--by", "A"],
                         ["ntp-set", "--mark-tested", "CBS350 3.5", "--ip", "10.0.0.1", "--ip", "10.0.0.2", "--by", "A"],
                         ["ntp-set", "--mark-tested", "CBS350 3.5", "--all", "--by", "A"],
                         ["ntp-set", "--mark-tested", "CBS350 3.5", "--ip", "10.0.0.1", "--check-pilot", "--by", "A"],
                         ["ntp-set", "--all", "--apply", "--by", "A", "--samples"], ["ntp-set", "--check-pilot", "--apply", "--by", "A"],
                         ["ntp-set", "--check-pilot", "--all"], ["ntp-set", "--mark-tested", "X", "--ip", "10.0.0.1", "--apply", "--by", "A"],
                         ["ntp-set", "--clear-journal", "10.0.0.9"], ["ntp-set", "--clear-journal", "10.0.0.9", "--apply", "--by", "A"],
                         ["ntp-set", "--clear-journal", "10.0.0.9", "--all", "--by", "A"], ["ntp-set", "--by", "A"], ["ntp-set"]):
                with self.subTest(argv=argv), mock.patch("sys.stderr", io.StringIO()) as err, self.assertRaises(SystemExit) as stop:
                    cli.main(argv)
                self.assertEqual(stop.exception.code, 2)
                errors[" ".join(argv[1:])] = err.getvalue()
            self.assertEqual((run.call_count, check.call_count, mark.call_count, clear.call_count), (2, 1, 1, 1))
        self.assertIn("--mark-tested needs one --ip IP: the switch piloted by hand", errors["--mark-tested CBS350 3.5 --by A"])
        self.assertIn("--apply, --mark-tested and --clear-journal need --by NAME: who runs it", errors["--clear-journal 10.0.0.9"])
        self.assertIn("one of --all, --pilot, --institute, --ip, --check-pilot, --mark-tested or --clear-journal", errors[""])

    def test_config(self):
        raw = {"collector": {"switch_username": "u"}, "subnets": [{"cidr": "10.0.0.0/24"}]}
        self.assertFalse(config.validate(raw)["ntp"]["enabled"])
        for bad in ({"servers": SERVERS, "enabled": "yes"}, {"servers": [], "enabled": True}):
            with self.subTest(bad=bad), self.assertRaises(config.ConfigError):
                config.validate({**raw, "ntp": bad})


if __name__ == "__main__":
    unittest.main()
