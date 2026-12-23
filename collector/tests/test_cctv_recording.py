import hashlib
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

from netmon import cctv_mail, cctv_recording, cctv_recording_service, config, creds
from netmon.cctv_mail import IST
from netmon.cctv_hik import NvrNotHikvision
from netmon.cctv_nvr import NvrError, NvrLoginRefused, NvrNotDahua, NvrTimeout, NvrUnreachable
from netmon.store import Store

NOW = datetime(2026, 1, 7, 6, 30, tzinfo=timezone.utc)          # Wed 12:00 IST
SUNDAY = datetime(2026, 1, 11, 17, 30, tzinfo=timezone.utc)     # Sun 23:00 IST
CC = {"recording_window_hours": 24, "recording_gap_minutes": 120}
MON_SAT = {"days": [0, 1, 2, 3, 4, 5], "start": "10:30", "end": "17:10"}


def f(start_h_ago, end_h_ago, flags=("Timing",), stream="Main", now=NOW):
    return {"start": now - timedelta(hours=start_h_ago), "end": now - timedelta(hours=end_h_ago),
            "stream": stream, "flags": list(flags)}


def ist(day, hh, mm):
    return datetime(2026, 1, day, hh, mm, tzinfo=IST).astimezone(timezone.utc)


def fa(start, end):
    return {"start": start, "end": end, "stream": "Main", "flags": ["Timing"]}


SCHOOL_FILES = [fa(ist(6, 10, 30), ist(6, 17, 10)), fa(ist(7, 10, 30), NOW)]
NIGHT_FILES = [fa(ist(6, 22, 0), ist(7, 6, 0))]


def judge(files, now=NOW, hours=None):
    return cctv_recording.judge_channel(files, now, CC, hours)


class Rules(unittest.TestCase):
    def test_ok_with_file_in_progress(self):
        r = judge([f(24, 23), f(23, 0.02)])
        self.assertEqual(r["verdict"], "ok")
        self.assertEqual(r["files"], 2)
        self.assertEqual(r["lastFileEnd"], "2026-01-07T06:28:48Z")

    def test_gap_over_two_hours(self):
        r = judge([f(24, 10), f(7, 0)])
        self.assertEqual((r["verdict"], r["longestGapMin"]), ("gaps", 180))

    def test_trailing_gap_counts(self):
        self.assertEqual(judge([f(24, 2.5)])["verdict"], "gaps")

    def test_two_hours_exactly_is_ok(self):
        self.assertEqual(judge([f(24, 10), f(8, 0)])["verdict"], "ok")

    def test_nothing(self):
        r = judge([])
        self.assertEqual((r["verdict"], r["lastFileEnd"], r["files"]), ("not-recording", None, 0))

    def test_extra_stream_ignored(self):
        self.assertEqual(judge([f(24, 0, stream="Extra")])["verdict"], "not-recording")

    def test_missing_stream_counts_as_main(self):
        x = f(24, 0)
        del x["stream"]
        self.assertEqual(judge([x])["verdict"], "ok")

    def test_motion_only(self):
        self.assertEqual(judge([f(5, 4.9, flags=["Event"])])["verdict"], "motion")

    def test_coverage(self):
        self.assertEqual(judge([f(24, 12)])["coveragePct"], 50.0)

    def test_hours_ignore_gaps_outside(self):
        self.assertEqual(judge(SCHOOL_FILES, hours=MON_SAT)["verdict"], "ok")

    def test_hours_gap_inside_still_counts(self):
        r = judge([fa(ist(6, 10, 30), ist(6, 12, 0)), fa(ist(7, 10, 30), NOW)], hours=MON_SAT)
        self.assertEqual(r["verdict"], "gaps")

    def test_hours_sunday_is_no_hours(self):
        self.assertEqual(judge([], now=SUNDAY, hours=MON_SAT)["verdict"], "no-hours")

    def test_hours_across_midnight(self):
        hours = {"days": list(range(7)), "start": "22:00", "end": "06:00"}
        self.assertEqual(judge(NIGHT_FILES, hours=hours)["verdict"], "ok")

    def test_midnight_range_belongs_to_start_day(self):
        hours = {"days": [4], "start": "22:00", "end": "06:00"}      # Fri 22:00 -> Sat 06:00
        now = ist(10, 3, 0)                                           # Sat 03:00 IST
        w = cctv_recording.hour_windows(now, 24, hours)
        self.assertEqual(w, [(ist(9, 22, 0), now)])
        self.assertEqual(cctv_recording.hour_windows(ist(11, 12, 0), 24, hours), [])   # Sun 12:00

    def test_hour_windows_whole_window_without_hours(self):
        self.assertEqual(cctv_recording.hour_windows(NOW, 24, None), [(NOW - timedelta(hours=24), NOW)])

    def test_adjacent_windows_do_not_hide_a_gap(self):
        hours = {"days": list(range(7)), "start": "00:00", "end": "23:59"}
        w = cctv_recording.hour_windows(NOW, 24, hours)
        self.assertEqual(w, [(NOW - timedelta(hours=24), NOW)])
        files = [fa(ist(6, 12, 0), ist(6, 22, 30)), fa(ist(7, 1, 30), NOW)]
        r = judge(files, hours=hours)
        self.assertEqual(r["verdict"], "gaps")
        self.assertGreaterEqual(r["longestGapMin"], 180)

    def test_retention_is_longest_channel(self):
        self.assertEqual(cctv_recording.nvr_retention([5.2, None, 12.0, 3.1]), 12.0)
        self.assertIsNone(cctv_recording.nvr_retention([None]))

    def test_clock_offset(self):
        self.assertEqual(cctv_recording.clock_offset_min(NOW + timedelta(minutes=5, seconds=6), NOW), 5.1)
        self.assertEqual(cctv_recording.clock_offset_min(NOW - timedelta(minutes=3), NOW), -3.0)

    def test_disk_ok(self):
        self.assertFalse(cctv_recording.disk_ok([{"state": "Success"}, {"state": "Error"}]))
        self.assertTrue(cctv_recording.disk_ok([{"state": "success"}, {"state": "Normal"}]))
        self.assertIsNone(cctv_recording.disk_ok([]))


# ---------------------------------------------------------------- one recording round (fake NVRs, no network)

PW = "pw-one"
NVR_A, NVR_A2, NVR_B, NVR_C, NVR_D = "192.0.2.10", "192.0.2.12", "192.0.2.11", "192.0.2.13", "192.0.2.14"


def sha(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def ok_files(now):
    return [fa(now - timedelta(hours=24), now)]


def gap_files(now):
    return [fa(now - timedelta(hours=24), now - timedelta(hours=10)), fa(now - timedelta(hours=7), now)]


class Nvr:
    """Script for one fake NVR. files: channel -> list | callable(now) | exception instance (default ok_files);
    oldest: channel -> the retention search answer (list | exception instance, default [])."""

    def __init__(self, channels=(), files=None, login=None, oldest=None, on_find=None):
        self.channels = list(channels)
        self.files = files or {}
        self.login = login
        self.oldest = oldest or {}
        self.on_find = on_find


class FakeClient:
    def __init__(self, host, spec, calls, now):
        self.host, self.spec, self.calls, self.now = host, spec, calls, now

    def login(self):
        self.calls.append(("login", self.host))
        if self.spec.login:
            raise self.spec.login

    def logout(self):
        self.calls.append(("logout", self.host))

    def device(self):
        return {"model": "NVR-X", "serial": "S1", "firmware": "4.0"}

    def clock(self):
        return self.now + timedelta(minutes=1)

    def disks(self):
        return [{"name": "d1", "state": "Success"}]

    def channels(self):
        return [{"channel": n, "ip": ip, "name": "Ch %d" % n, "enabled": True} for n, ip in self.spec.channels]

    def find_files(self, channel, start, end, limit):
        self.calls.append(("find", self.host, channel, limit))
        if self.spec.on_find:
            self.spec.on_find(channel, limit)
        if limit == 1:
            got = self.spec.oldest.get(channel, [])
            if isinstance(got, Exception):
                raise got
            return got
        got = self.spec.files.get(channel, ok_files)
        if isinstance(got, Exception):
            raise got
        return got(self.now) if callable(got) else list(got)


def cam(ip, tab, row, name=None):
    return {"kind": "camera", "ip": ip, "name": name or "Cam %s" % ip, "tab": tab, "row": row, "status": "up",
            "nvr": None}


def nvr(ip, tab, row, status="up"):
    return {"kind": "nvr", "ip": ip, "name": "NVR %s" % ip, "tab": tab, "row": row, "status": status, "nvr": None}


def refuse():
    return NvrLoginRefused("NVR refused the login (bad password)")


class RoundBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = Store(self.tmp.name)
        self.cfg = config.validate({"collector": {"switch_username": "u", "data_dir": self.tmp.name},
                                    "subnets": [{"cidr": "192.0.2.0/24", "institute": "Engineering"}],
                                    "cctv": {"source": "sheet", "sheet_id": "1AbCdEfGhIjKlMnOpQrStUvWxYz_0123456789", "sheet_tabs": ["Hall", "Lab"],
                                             "recording_workers": 1}})
        self.password = PW
        patcher = mock.patch.object(creds, "get", side_effect=lambda cfg, kind: ("svvmonitor", self.password))
        patcher.start()
        self.addCleanup(patcher.stop)
        log_patcher = mock.patch.object(cctv_recording, "log")      # keep test output quiet; lets tests read logs
        self.log = log_patcher.start()
        self.addCleanup(log_patcher.stop)
        self.calls = []
        self.paused = {}
        self.t = [0.0]
        self.nvrs = {NVR_A: Nvr([(1, "192.0.2.21"), (2, "192.0.2.29")])}
        self.devices = [nvr(NVR_A, "Hall", 2), cam("192.0.2.21", "Hall", 3), cam("192.0.2.22", "Hall", 4)]
        self.hours = {}

    def factory(self, now):
        def make(host):
            self.calls.append(("factory", host))
            return FakeClient(host, self.nvrs[host], self.calls, now)
        return make

    def run_round(self, now=NOW, **kw):
        self.store.write({"devices": self.devices, "emailConfig": {"recordingHours": self.hours}}, "cctv.json")
        return cctv_recording.run_round(self.cfg, self.store, now, client_factory=self.factory(now),
                                        paused=self.paused, monotonic=lambda: self.t[0], **kw)

    def logins(self, host=None):
        return [c for c in self.calls if c[0] == "login" and (host is None or c[1] == host)]


class OldLoginList(RoundBase):
    def test_only_listed_nvrs_may_use_the_old_login(self):
        self.cfg["cctv"]["nvr_old_login"] = [NVR_A]
        with mock.patch.object(cctv_recording, "NvrClient") as made:
            r = cctv_recording._Round(self.cfg, self.store, NOW, None, {}, lambda: 0)
            for host in (NVR_A, "192.0.2.99"):
                r.factories["dahua"](host)
        self.assertEqual([(c.args[0], c.kwargs["old_login"]) for c in made.call_args_list],
                         [(NVR_A, True), ("192.0.2.99", False)])


class OtherUserName(RoundBase):
    """Older NVRs take only 6 letters in a user name: cctv.nvr_users names the account per NVR, same password."""

    def test_listed_nvr_logs_in_with_its_own_user_name(self):
        self.cfg["cctv"]["nvr_users"] = {NVR_A: "svvmon"}
        with mock.patch.object(cctv_recording, "NvrClient") as made:
            r = cctv_recording._Round(self.cfg, self.store, NOW, None, {}, lambda: 0)
            for host in (NVR_A, "192.0.2.99"):
                r.factories["dahua"](host)
        self.assertEqual([(c.args[0], c.args[2], c.args[3]) for c in made.call_args_list],
                         [(NVR_A, "svvmon", PW), ("192.0.2.99", "svvmonitor", PW)])

    def test_messages_name_the_user_of_that_nvr(self):
        self.cfg["cctv"]["nvr_users"] = {NVR_A: "svvmon"}
        self.devices = [nvr(NVR_A, "Hall", 2), nvr(NVR_B, "Lab", 2)]
        self.nvrs = {NVR_A: Nvr([]), NVR_B: Nvr([])}
        r = self.run_round()
        self.assertEqual([r["nvrs"][ip]["error"] for ip in (NVR_A, NVR_B)],
                         ["NVR returned no channels (check svvmon rights)",
                          "NVR returned no channels (check svvmonitor rights)"])
        self.nvrs[NVR_A] = Nvr(login=refuse())
        r = self.run_round()
        self.assertIn("check svvmon on this NVR", r["problems"][0]["issue"])


class Round(RoundBase):
    def test_round_reports_each_nvr(self):
        seen = []
        r = self.run_round(progress=lambda done, total: seen.append((done, total)))
        n = len(r["nvrs"])
        self.assertGreater(n, 0)
        self.assertEqual(seen, [(i, n) for i in range(n + 1)])

    def test_round_writes_verdicts_and_join(self):
        r = self.run_round()
        self.assertEqual(r["cameras"]["192.0.2.21"]["verdict"], "ok")
        self.assertEqual([x["ip"] for x in r["notInSheet"]], ["192.0.2.29"])
        self.assertEqual([x["ip"] for x in r["notOnNvr"]], ["192.0.2.22"])
        self.assertEqual(r["notOnNvr"][0], {"tab": "Hall", "ip": "192.0.2.22", "name": "Cam 192.0.2.22", "row": 4})
        self.assertEqual(r["notInSheet"][0], {"tab": "Hall", "nvr": NVR_A, "nvrName": "NVR 192.0.2.10", "channel": 2,
                                              "name": "Ch 2", "ip": "192.0.2.29"})
        n = r["nvrs"][NVR_A]
        self.assertEqual((n["status"], n["error"], n["model"], n["firmware"], n["clockOffsetMin"], n["disksOk"]),
                         ("ok", None, "NVR-X", "4.0", 1.0, True))
        self.assertEqual(n["disks"], [{"name": "d1", "state": "Success"}])
        c = r["cameras"]["192.0.2.21"]
        self.assertEqual((c["nvr"], c["nvrName"], c["channel"], c["places"], c["stale"], c["coveragePct"]),
                         (NVR_A, "NVR 192.0.2.10", 1, [[NVR_A, 1]], False, 100.0))
        self.assertEqual(r["cameras"]["192.0.2.22"]["verdict"], "not-checked")
        self.assertEqual((r["schema"], r["stopped"], r["problems"], r["recordedTwice"]), (1, None, [], []))
        self.assertEqual(r["generatedAt"], cctv_recording._iso(NOW))
        self.assertEqual(self.store.read(cctv_recording.RESULT_FILE), r)
        self.assertEqual(self.calls[-1], ("logout", NVR_A))

    def test_audit_line_and_no_password_on_disk(self):
        self.run_round()
        with open(self.store.path("audit.log"), encoding="utf-8") as fh:
            lines = fh.read().splitlines()
        self.assertEqual(len(lines), 1)
        self.assertRegex(lines[0], r" cctv-recording nvrs=1 ok=1 refused=0 seconds=[0-9.]+$")
        for parts in ((cctv_recording.RESULT_FILE,), cctv_recording.STATE_FILE):
            with open(self.store.path(*parts), encoding="utf-8") as fh:
                text = fh.read()
            self.assertNotIn(PW, text)
            self.assertNotIn(sha(PW), text)
        self.assertNotIn(PW, str(self.log.mock_calls))

    def test_ping_down_nvr_skipped(self):
        self.devices[0]["status"] = "down"
        r = self.run_round()
        self.assertEqual(r["nvrs"][NVR_A]["status"], "ping-down")
        self.assertEqual(self.calls, [])
        self.assertEqual(r["cameras"]["192.0.2.21"]["verdict"], "not-checked")
        self.assertEqual((r["notOnNvr"], r["problems"]), ([], []))

    def test_since_and_fault_days(self):
        self.nvrs[NVR_A].files[1] = []
        first = ist(7, 12, 0)
        self.run_round(first)
        self.run_round(ist(7, 13, 0))                   # same IST date: no extra day
        self.run_round(ist(8, 12, 0))
        r = self.run_round(ist(9, 2, 0))
        c = r["cameras"]["192.0.2.21"]
        self.assertEqual((c["verdict"], c["faultDays"], c["since"]), ("not-recording", 3, cctv_recording._iso(first)))
        self.nvrs[NVR_A].files[1] = ok_files
        c = self.run_round(ist(9, 3, 0))["cameras"]["192.0.2.21"]
        self.assertEqual((c["verdict"], c["faultDays"], c["since"]), ("ok", 0, None))

    def test_ping_down_camera_keeps_no_fault_days(self):
        """A camera that is ping-down has no recording fault count; it starts at 1 on its first up day."""
        self.nvrs[NVR_A].files[1] = []
        self.devices[1]["status"] = "down"
        for day in range(7, 15):
            r = self.run_round(ist(day, 12, 0))
        c = r["cameras"]["192.0.2.21"]
        self.assertEqual((c["verdict"], c["faultDays"], c["since"]), ("not-recording", 0, None))   # still reported
        st = self.store.read(*cctv_recording.STATE_FILE)["cameras"]["192.0.2.21"]
        self.assertEqual((st["faultDays"], st["since"]), (0, None))

        # repaired: the next ping poll merges this (fresh) result with the camera up - no recording escalation
        snap = {"devices": [dict(d, status="up") if d["ip"] == "192.0.2.21" else dict(d) for d in self.devices]}
        cc = dict(self.cfg["cctv"], recording_check=True)
        cctv_recording_service.merge_recording(snap, r, cc, ist(14, 12, 20))
        added = []
        m = mock.Mock(add=lambda *a: added.append(a))
        cctv_mail._recording_escalation(cc, {}, m, snap["devices"], snap)
        self.assertEqual(added, [])

        self.devices[1]["status"] = "up"
        up = ist(15, 12, 0)
        c = self.run_round(up)["cameras"]["192.0.2.21"]
        self.assertEqual((c["verdict"], c["faultDays"], c["since"]), ("not-recording", 1, cctv_recording._iso(up)))
        c = self.run_round(ist(16, 12, 0))["cameras"]["192.0.2.21"]
        self.assertEqual((c["faultDays"], c["since"]), (2, cctv_recording._iso(up)))

    def test_fault_days_count_only_recording_days(self):
        """Mon-Sat entity: a Sunday round still judges Saturday's hours but adds no fault day."""
        self.hours = {"Hall": MON_SAT}
        self.nvrs[NVR_A].files[1] = []
        self.run_round(ist(10, 12, 0))                                          # Sat: day 1
        c = self.run_round(ist(11, 12, 0))["cameras"]["192.0.2.21"]             # Sun: Sat 12:00-17:10 in the window
        self.assertEqual((c["verdict"], c["faultDays"]), ("not-recording", 1))
        c = self.run_round(ist(12, 12, 0))["cameras"]["192.0.2.21"]             # Mon: day 2
        self.assertEqual((c["verdict"], c["faultDays"]), ("not-recording", 2))

    def test_gaps_since_kept_and_resets_fault_days(self):
        self.nvrs[NVR_A].files[1] = []
        self.run_round(ist(7, 12, 0))
        self.nvrs[NVR_A].files[1] = gap_files
        c1 = self.run_round(ist(8, 12, 0))["cameras"]["192.0.2.21"]
        c2 = self.run_round(ist(8, 13, 0))["cameras"]["192.0.2.21"]
        self.assertEqual((c1["verdict"], c1["faultDays"], c1["since"]), ("gaps", 0, cctv_recording._iso(ist(8, 12, 0))))
        self.assertEqual(c2["since"], cctv_recording._iso(ist(8, 12, 0)))

    def test_no_hours_keeps_previous(self):
        self.hours = {"Hall": MON_SAT}
        self.store.write({"cameras": {"192.0.2.21": {"verdict": "not-recording", "since": "2026-01-05T06:00:00Z",
                                                     "faultDays": 2, "lastFaultDay": "2026-01-10"}}},
                         *cctv_recording.STATE_FILE)
        r = self.run_round(SUNDAY)
        c = r["cameras"]["192.0.2.21"]
        self.assertEqual((c["verdict"], c["faultDays"], c["since"]), ("not-recording", 2, "2026-01-05T06:00:00Z"))
        self.assertEqual([x for x in self.calls if x[0] == "find" and x[3] > 1], [])   # no window search on a Sunday
        st = self.store.read(*cctv_recording.STATE_FILE)["cameras"]["192.0.2.21"]
        self.assertEqual((st["verdict"], st["faultDays"], st["lastFaultDay"]), ("not-recording", 2, "2026-01-10"))

    def test_retention_once_a_day(self):
        retention = lambda: [c for c in self.calls if c[0] == "find" and c[3] == 1]
        r = self.run_round(ist(7, 6, 30))
        self.assertEqual(retention(), [])
        self.assertIsNone(r["nvrs"][NVR_A]["retentionAt"])
        t1 = ist(7, 7, 10)
        self.nvrs[NVR_A].oldest = {1: [fa(t1 - timedelta(days=12, hours=12), t1 - timedelta(days=12))]}
        r = self.run_round(t1)
        self.assertEqual(len(retention()), 2)                                 # both channels
        n = r["nvrs"][NVR_A]
        self.assertEqual((n["retentionDays"], n["retentionPlus"], n["retentionAt"]), (12.5, False, cctv_recording._iso(t1)))
        self.assertEqual([c["retentionDays"] for c in n["channels"]], [12.5, None])
        self.assertEqual(self.store.read(*cctv_recording.STATE_FILE)["retentionLast"], "2026-01-07")
        r = self.run_round(ist(7, 8, 10))
        self.assertEqual(len(retention()), 2)                                 # not again today
        n = r["nvrs"][NVR_A]
        self.assertEqual((n["retentionDays"], n["retentionAt"], n["channels"][0]["retentionDays"]),
                         (12.5, cctv_recording._iso(t1), 12.5))
        self.run_round(ist(8, 7, 5))
        self.assertEqual(len(retention()), 4)                                 # next day

    def test_retention_retried_after_timeout_not_after_no_channels(self):
        self.nvrs[NVR_A].oldest = {2: NvrTimeout("timed out")}
        self.nvrs[NVR_B] = Nvr([])
        self.devices.append(nvr(NVR_B, "Lab", 2))
        r = self.run_round(ist(7, 7, 10))
        self.assertEqual(r["nvrs"][NVR_A]["status"], "ok")             # only retention missed: not partial
        self.assertNotIn("retentionLast", self.store.read(*cctv_recording.STATE_FILE))
        del self.nvrs[NVR_A].oldest[2]
        self.run_round(ist(7, 8, 10))           # NVR B still lists no channels: nothing to search there
        self.assertEqual(self.store.read(*cctv_recording.STATE_FILE)["retentionLast"], "2026-01-07")

    def test_retention_runs_after_a_missed_recording_search(self):
        self.nvrs[NVR_A].files[2] = NvrTimeout("timed out")
        r = self.run_round(ist(7, 7, 10))
        self.assertEqual(r["nvrs"][NVR_A]["status"], "partial")
        self.assertEqual([c[2] for c in self.calls if c[0] == "find"], [1, 2, 1, 2])   # recordings first, then retention
        self.assertEqual(self.store.read(*cctv_recording.STATE_FILE)["retentionDone"], {NVR_A: "2026-01-07"})

    def test_retention_retried_only_for_unfinished_nvr(self):
        self.nvrs[NVR_A].oldest = {2: NvrTimeout("timed out")}          # A: retention of channel 2 not finished
        self.nvrs[NVR_B] = Nvr([(1, "192.0.2.31")])
        self.devices.append(nvr(NVR_B, "Lab", 2))
        self.run_round(ist(7, 7, 10))
        st = self.store.read(*cctv_recording.STATE_FILE)
        self.assertEqual((st.get("retentionLast"), st["retentionDone"]), (None, {NVR_B: "2026-01-07"}))
        self.assertEqual(st["retentionChannels"], {NVR_A: {"1": {"day": "2026-01-07", "days": None, "plus": False}},
                                                   NVR_B: {"1": {"day": "2026-01-07", "days": None, "plus": False}}})
        self.calls.clear()
        del self.nvrs[NVR_A].oldest[2]
        r = self.run_round(ist(7, 8, 10))
        ret = [(c[1], c[2]) for c in self.calls if c[0] == "find" and c[3] == 1]
        self.assertEqual(ret, [(NVR_A, 2)])             # A: only the unfinished channel; B: done today
        self.assertIsNotNone(r["nvrs"][NVR_B]["retentionAt"])          # B keeps its 07:10 retention
        st = self.store.read(*cctv_recording.STATE_FILE)
        self.assertEqual((st["retentionLast"], st["retentionDone"]),
                         ("2026-01-07", {NVR_A: "2026-01-07", NVR_B: "2026-01-07"}))

    def test_retention_plus(self):
        now = ist(7, 9, 0)
        self.nvrs[NVR_A].oldest = {1: [fa(now - timedelta(days=30, minutes=10), now - timedelta(days=29))],
                                   2: [fa(now - timedelta(days=3), now)]}
        n = self.run_round(now)["nvrs"][NVR_A]
        self.assertEqual((n["retentionDays"], n["retentionPlus"]), (30, True))
        self.assertEqual([c["retentionDays"] for c in n["channels"]], [30, None])     # 30+ d known: search stops
        self.assertEqual([c[2] for c in self.calls if c[0] == "find" and c[3] == 1], [1])
        self.assertEqual(self.store.read(*cctv_recording.STATE_FILE)["retentionDone"], {NVR_A: "2026-01-07"})

    def test_retention_continues_next_round_within_budget(self):
        """Recording searches first; retention uses what is left of the 15 minutes and goes on next round."""
        self.nvrs[NVR_A] = Nvr([(n, "192.0.2.2%d" % n) for n in range(1, 5)])
        self.devices = [nvr(NVR_A, "Hall", 2)] + [cam("192.0.2.2%d" % n, "Hall", 2 + n) for n in range(1, 5)]
        t1 = ist(7, 7, 10)
        old = lambda d: [fa(t1 - timedelta(days=d), t1 - timedelta(days=d - 1))]
        self.nvrs[NVR_A].oldest = {1: old(10), 2: old(12), 3: old(5), 4: old(14)}

        def tick(channel, limit):
            self.t[0] += 400 if limit == 1 else 1
        self.nvrs[NVR_A].on_find = tick
        r = self.run_round(t1)
        n = r["nvrs"][NVR_A]
        self.assertEqual((n["status"], n["error"]), ("ok", None))      # every recording search done: not partial
        self.assertEqual([c[2] for c in self.calls if c[0] == "find" and c[3] > 1], [1, 2, 3, 4])
        self.assertEqual([c[2] for c in self.calls if c[0] == "find" and c[3] == 1], [1, 2, 3])
        self.assertEqual([c["stale"] for c in n["channels"]], [False] * 4)
        self.assertEqual([c["retentionDays"] for c in n["channels"]], [10, 12, 5, None])
        self.assertEqual((n["retentionDays"], n["retentionAt"]), (None, None))     # NVR retention not known yet
        st = self.store.read(*cctv_recording.STATE_FILE)
        self.assertEqual((st.get("retentionLast"), st["retentionDone"]), (None, {}))
        self.assertEqual(sorted(st["retentionChannels"][NVR_A]), ["1", "2", "3"])

        self.calls.clear()
        t2 = ist(7, 8, 10)
        n = self.run_round(t2)["nvrs"][NVR_A]
        self.assertEqual([c[2] for c in self.calls if c[0] == "find" and c[3] == 1], [4])
        self.assertEqual((n["status"], n["retentionDays"], n["retentionPlus"]), ("ok", 14.0, False))
        self.assertEqual([c["retentionDays"] for c in n["channels"]], [10, 12, 5, 14.0])
        st = self.store.read(*cctv_recording.STATE_FILE)
        self.assertEqual((st["retentionLast"], st["retentionDone"]), ("2026-01-07", {NVR_A: "2026-01-07"}))

        self.calls.clear()
        self.run_round(ist(8, 7, 10))                   # next day: starts again from channel 1
        self.assertEqual([c[2] for c in self.calls if c[0] == "find" and c[3] == 1], [1, 2, 3])
        st = self.store.read(*cctv_recording.STATE_FILE)
        self.assertEqual({v["day"] for v in st["retentionChannels"][NVR_A].values()}, {"2026-01-08"})

    def five_channels(self):
        self.nvrs[NVR_A] = Nvr([(n, "192.0.2.2%d" % n) for n in range(1, 6)])
        self.devices = [nvr(NVR_A, "Hall", 2)] + [cam("192.0.2.2%d" % n, "Hall", 2 + n) for n in range(1, 6)]

    def test_partial_after_three_timeouts(self):
        self.five_channels()
        self.run_round(ist(7, 12, 0))
        for ch in (2, 3, 4):
            self.nvrs[NVR_A].files[ch] = NvrTimeout("mediaFileFind.findFile: timed out")
        self.nvrs[NVR_A].files[5] = []
        self.calls.clear()
        r = self.run_round(ist(7, 13, 0))
        n = r["nvrs"][NVR_A]
        self.assertEqual(n["status"], "partial")
        self.assertIn("3 recording searches in a row timed out", n["error"])
        self.assertEqual([c[2] for c in self.calls if c[0] == "find"], [1, 2, 3, 4])
        self.assertEqual([(c["channel"], c["verdict"], c["stale"]) for c in n["channels"]],
                         [(1, "ok", False), (2, "ok", True), (3, "ok", True), (4, "ok", True), (5, "ok", True)])
        self.assertEqual(n["channels"][4]["checkedAt"], cctv_recording._iso(ist(7, 12, 0)))
        c = r["cameras"]["192.0.2.25"]
        self.assertEqual((c["verdict"], c["stale"]), ("ok", True))
        self.assertEqual(self.calls[-1], ("logout", NVR_A))

    def test_single_timeout_continues_but_is_partial(self):
        self.five_channels()
        self.nvrs[NVR_A].files[2] = NvrTimeout("timed out")
        n = self.run_round()["nvrs"][NVR_A]
        self.assertEqual(n["status"], "partial")
        self.assertEqual([(c["verdict"], c["stale"]) for c in n["channels"]],
                         [("ok", False), ("not-checked", True), ("ok", False), ("ok", False), ("ok", False)])

    def test_channel_error_continues_with_the_next_channel(self):
        """Seen live (2026-12-04): one channel's search error stopped the whole NVR, leaving later cameras unchecked."""
        self.five_channels()
        self.nvrs[NVR_A].files[2] = NvrError("mediaFileFind.findFile: Unknown error")
        n = self.run_round()["nvrs"][NVR_A]
        self.assertEqual(n["status"], "partial")
        self.assertIn("channel 2: mediaFileFind.findFile: Unknown error", n["error"])
        self.assertEqual([(c["verdict"], c["stale"]) for c in n["channels"]],
                         [("ok", False), ("not-checked", True), ("ok", False), ("ok", False), ("ok", False)])
        self.assertEqual([c[2] for c in self.calls if c[0] == "find" and c[3] > 1], [1, 2, 3, 4, 5])

    def test_three_failed_searches_in_a_row_stop_the_nvr(self):
        self.five_channels()
        self.nvrs[NVR_A].files.update({2: NvrError("e"), 3: NvrTimeout("t"), 4: NvrError("e")})
        n = self.run_round()["nvrs"][NVR_A]
        self.assertEqual(n["status"], "partial")
        self.assertIn("3 recording searches in a row failed or timed out", n["error"])
        self.assertEqual([c[2] for c in self.calls if c[0] == "find" and c[3] > 1], [1, 2, 3, 4])
        self.assertEqual(self.calls[-1], ("logout", NVR_A))

    def test_refused_round_does_not_end_the_retention_day(self):
        """Seen live (2026-12-04): a first round whose logins were all refused marked retention done for the day."""
        self.nvrs[NVR_A].login = refuse()
        self.run_round(ist(7, 7, 10))
        self.assertNotIn("retentionLast", self.store.read(*cctv_recording.STATE_FILE))
        self.nvrs[NVR_A].login = None
        self.password = PW + "-new"                     # the corrected password un-pauses the NVR
        self.calls.clear()
        n = self.run_round(ist(7, 7, 30))["nvrs"][NVR_A]
        self.assertEqual(n["status"], "ok")
        self.assertEqual([c[2] for c in self.calls if c[0] == "find" and c[3] == 1], [1, 2])
        self.assertEqual(self.store.read(*cctv_recording.STATE_FILE)["retentionLast"], "2026-01-07")

    def test_time_budget(self):
        self.five_channels()

        def tick(channel, limit):
            if channel == 3:
                self.t[0] += 16 * 60
        self.nvrs[NVR_A].on_find = tick
        n = self.run_round()["nvrs"][NVR_A]
        self.assertEqual(n["status"], "partial")
        self.assertIn("15-minute", n["error"])
        self.assertEqual([c["stale"] for c in n["channels"]], [False, False, False, True, True])
        self.assertEqual([c[2] for c in self.calls if c[0] == "find" and c[3] > 1], [1, 2, 3])
        self.assertEqual(self.calls[-1], ("logout", NVR_A))

    def searched(self):
        got = [c[2] for c in self.calls if c[0] == "find" and c[3] > 1]
        self.calls.clear()
        return got

    def slow_nvr(self):
        """Five channels of 400 s each: three fit in the 15 minutes."""
        self.five_channels()

        def tick(channel, limit):
            self.t[0] += 400
        self.nvrs[NVR_A].on_find = tick

    def test_slow_nvr_goes_on_with_the_channels_that_waited_longest(self):
        """Seen live (2026-12-23): 17 s per channel on 108 channels; every round started at channel 1 again, so the
        last channels were not checked for 14 hours."""
        self.slow_nvr()
        self.run_round(ist(7, 1, 0))
        self.assertEqual(self.searched(), [1, 2, 3])
        n = self.run_round(ist(7, 2, 0))["nvrs"][NVR_A]
        self.assertEqual(self.searched(), [4, 5, 1])
        self.assertEqual([(c["channel"], c["stale"]) for c in n["channels"]],     # still listed in the NVR's order
                         [(1, False), (2, True), (3, True), (4, False), (5, False)])
        self.assertIn("after 3 of 5 channels", n["error"])
        self.run_round(ist(7, 3, 0))
        self.assertEqual(self.searched(), [2, 3, 4])

    def test_first_round_after_the_update_uses_the_last_check_times(self):
        self.slow_nvr()
        self.run_round(ist(7, 1, 0))
        self.searched()
        old = self.store.read(cctv_recording.RESULT_FILE)
        for c in old["nvrs"][NVR_A]["channels"]:
            c.pop("triedAt", None)                      # as written by the older code
        self.store.write(old, cctv_recording.RESULT_FILE)
        self.run_round(ist(7, 2, 0))
        self.assertEqual(self.searched(), [4, 5, 1])

    def test_new_camera_on_a_channel_goes_first(self):
        self.five_channels()
        self.run_round(ist(7, 1, 0))
        self.searched()
        self.nvrs[NVR_A].channels[3] = (4, "192.0.2.99")
        self.run_round(ist(7, 2, 0))
        self.assertEqual(self.searched(), [4, 1, 2, 3, 5])

    def test_failing_channels_do_not_keep_the_others_waiting(self):
        """A failed search counts as tried: three broken channels must not go first and end every round."""
        self.five_channels()
        self.nvrs[NVR_A].on_find = lambda channel, limit: self.t.__setitem__(0, self.t[0] + 1)
        self.nvrs[NVR_A].files.update({n: NvrTimeout("t") for n in (1, 2, 3)})
        n = self.run_round(ist(7, 1, 0))["nvrs"][NVR_A]
        self.assertEqual(self.searched(), [1, 2, 3])
        self.assertEqual([c["verdict"] for c in n["channels"]], ["not-checked"] * 5)
        n = self.run_round(ist(7, 2, 0))["nvrs"][NVR_A]
        self.assertEqual(self.searched(), [4, 5, 1, 2, 3])
        self.assertEqual([c["verdict"] for c in n["channels"]], ["not-checked"] * 3 + ["ok"] * 2)

    def test_error_after_login_keeps_previous_channels_stale(self):
        self.run_round(ist(7, 12, 0))
        self.calls.clear()
        with mock.patch.object(FakeClient, "disks", side_effect=NvrUnreachable("storage.getDeviceAllInfo: reset")):
            r = self.run_round(ist(7, 13, 0))
        n = r["nvrs"][NVR_A]
        self.assertEqual((n["status"], n["error"]), ("partial", "storage.getDeviceAllInfo: reset"))
        self.assertEqual([(c["channel"], c["verdict"], c["stale"]) for c in n["channels"]], [(1, "ok", True), (2, "ok", True)])
        self.assertEqual((r["cameras"]["192.0.2.21"]["verdict"], r["cameras"]["192.0.2.21"]["stale"]), ("ok", True))
        self.assertEqual((r["notOnNvr"], r["notInSheet"]), ([], []))
        self.assertEqual(self.calls[-1], ("logout", NVR_A))

    def test_no_channels_is_partial(self):
        self.nvrs[NVR_A] = Nvr([])
        r = self.run_round()
        n = r["nvrs"][NVR_A]
        self.assertEqual((n["status"], n["error"]), ("partial", "NVR returned no channels (check svvmonitor rights)"))
        self.assertEqual((r["cameras"]["192.0.2.21"]["verdict"], r["notOnNvr"]), ("not-checked", []))

    def test_problems_for_team(self):
        self.cfg["cctv"]["recording_workers"] = 4
        self.nvrs = {NVR_A: Nvr([(1, "192.0.2.21")]),
                     NVR_B: Nvr(login=NvrUnreachable("global.login: timed out")),
                     NVR_C: Nvr(login=refuse()),
                     NVR_D: Nvr([(1, "192.0.2.41"), (2, "192.0.2.42"), (3, "192.0.2.43")],
                                files={1: NvrTimeout("t"), 2: NvrTimeout("t"), 3: NvrTimeout("t")})}
        self.devices = [nvr(NVR_A, "Hall", 2), nvr(NVR_B, "Hall", 3), nvr(NVR_C, "Lab", 2), nvr(NVR_D, "Lab", 3),
                        cam("192.0.2.21", "Hall", 4)]
        r = self.run_round()
        self.assertEqual({n["ip"]: n["status"] for n in r["nvrs"].values()},
                         {NVR_A: "ok", NVR_B: "unreachable", NVR_C: "login-refused", NVR_D: "partial"})
        self.assertEqual([(p["tab"], p["nvr"]) for p in r["problems"]],
                         [("Hall", NVR_B), ("Lab", NVR_C), ("Lab", NVR_D)])
        self.assertTrue(all(p["issue"] for p in r["problems"]))
        self.assertIn("svvmonitor", r["problems"][1]["issue"])
        self.assertNotIn(NVR_B, self.paused)                                  # unreachable is not paused


class LoginSafety(RoundBase):
    def setUp(self):
        super().setUp()
        self.nvrs = {NVR_A: Nvr([(1, "192.0.2.21")], login=refuse()), NVR_B: Nvr([(1, "192.0.2.31")], login=refuse()),
                     NVR_C: Nvr([(1, "192.0.2.41")]), NVR_D: Nvr([(1, "192.0.2.51")])}
        self.devices = [nvr(NVR_A, "Hall", 2), nvr(NVR_B, "Lab", 2), nvr(NVR_C, "Lab", 3)]

    def test_login_refused_pauses_nvr(self):
        self.devices = [nvr(NVR_A, "Hall", 2)]
        r = self.run_round()
        self.assertEqual(r["nvrs"][NVR_A]["status"], "login-refused")
        self.assertEqual(self.paused, {NVR_A: sha(PW)})
        self.assertEqual(r["problems"][0]["nvr"], NVR_A)
        todo = ("check svvmonitor on this NVR, then run netmon set-password nvr "
                "(or restart netmon-api if the password did not change)")
        self.assertEqual(r["problems"][0]["issue"], "NVR 192.0.2.10: login refused (NVR refused the login (bad password)) "
                                                    "\u2014 " + todo)
        self.calls.clear()
        r = self.run_round()
        self.assertEqual(r["nvrs"][NVR_A]["status"], "paused")
        self.assertEqual(self.calls, [])
        self.assertEqual(r["problems"][0]["nvr"], NVR_A)
        self.assertEqual(r["problems"][0]["issue"], "NVR 192.0.2.10: recording check paused after a refused login "
                                                    "\u2014 " + todo)
        self.assertEqual(r["nvrs"][NVR_A]["error"],
                         "login refused earlier; paused until the NVR password changes or netmon-api restarts")
        self.assertIsNone(r["stopped"])

    def test_new_password_unpauses(self):
        self.devices = [nvr(NVR_A, "Hall", 2)]
        self.run_round()
        self.password = "pw-two"
        self.nvrs[NVR_A].login = None
        r = self.run_round()
        self.assertEqual(len(self.logins(NVR_A)), 2)
        self.assertEqual(r["nvrs"][NVR_A]["status"], "ok")
        self.assertEqual(self.paused, {})

    def test_two_refusals_stop_round(self):
        r = self.run_round()
        self.assertEqual(r["stopped"], "two-login-refusals")
        self.assertEqual([r["nvrs"][ip]["status"] for ip in (NVR_A, NVR_B, NVR_C)],
                         ["login-refused", "login-refused", "stopped"])
        self.assertNotIn(("factory", NVR_C), self.calls)
        self.assertEqual([p["nvr"] for p in r["problems"]], [NVR_A, NVR_B, NVR_C])
        self.assertNotIn(NVR_C, self.paused)

    def test_two_refusals_in_parallel_touch_at_most_two(self):
        self.cfg["cctv"]["recording_workers"] = 4
        for ip in (NVR_C, NVR_D):
            self.nvrs[ip].login = refuse()
        self.devices = [nvr(ip, "Hall", i) for i, ip in enumerate((NVR_A, NVR_B, NVR_C, NVR_D), start=2)]
        r = self.run_round()
        self.assertEqual(len(self.logins()), 2)
        self.assertEqual(sorted(n["status"] for n in r["nvrs"].values()),
                         ["login-refused", "login-refused", "stopped", "stopped"])
        self.assertEqual(r["stopped"], "two-login-refusals")

    def test_refusal_after_success_does_not_stop(self):
        self.nvrs[NVR_A].login = None
        self.nvrs[NVR_C].login = refuse()
        r = self.run_round()
        self.assertEqual(len(self.logins(NVR_C)), 1)
        self.assertEqual([r["nvrs"][ip]["status"] for ip in (NVR_A, NVR_B, NVR_C)],
                         ["ok", "login-refused", "login-refused"])
        self.assertIsNone(r["stopped"])

    def test_paused_and_basic_only_do_not_count(self):
        self.paused[NVR_A] = sha(PW)
        self.nvrs[NVR_B].login = NvrLoginRefused("NVR offers only Basic login", password_sent=False)
        self.nvrs[NVR_C].login = refuse()
        self.devices.append(nvr(NVR_D, "Lab", 4))
        r = self.run_round()
        self.assertEqual([r["nvrs"][ip]["status"] for ip in (NVR_A, NVR_B, NVR_C, NVR_D)],
                         ["paused", "login-refused", "login-refused", "ok"])
        self.assertEqual(r["nvrs"][NVR_B]["error"], "NVR offers only Basic login")
        self.assertIsNone(r["stopped"])
        self.assertEqual(self.paused, {NVR_A: sha(PW), NVR_B: sha(PW), NVR_C: sha(PW)})

    def test_unreachable_login_is_not_a_refusal(self):
        self.nvrs[NVR_A].login = NvrUnreachable("global.login: connection refused")
        self.nvrs[NVR_B].login = NvrUnreachable("global.login: timed out")
        r = self.run_round()
        self.assertEqual([r["nvrs"][ip]["status"] for ip in (NVR_A, NVR_B, NVR_C)], ["unreachable", "unreachable", "ok"])
        self.assertEqual(self.paused, {})


class Join(RoundBase):
    def test_camera_on_other_entitys_nvr_is_found(self):
        self.nvrs = {NVR_A: Nvr([(1, "192.0.2.21"), (2, "192.0.2.32")]), NVR_B: Nvr([(1, "192.0.2.31")])}
        self.devices = [nvr(NVR_A, "Hall", 2), cam("192.0.2.21", "Hall", 3),
                        nvr(NVR_B, "Lab", 2), cam("192.0.2.31", "Lab", 3), cam("192.0.2.32", "Lab", 4)]
        r = self.run_round()
        self.assertEqual((r["notOnNvr"], r["notInSheet"]), ([], []))
        c = r["cameras"]["192.0.2.32"]
        self.assertEqual((c["verdict"], c["nvr"], c["channel"]), ("ok", NVR_A, 2))

    def test_recorded_twice_best_verdict(self):
        self.nvrs = {NVR_A: Nvr([(1, "192.0.2.21")], files={1: gap_files}), NVR_B: Nvr([(4, "192.0.2.21")])}
        self.devices = [nvr(NVR_A, "Hall", 2), cam("192.0.2.21", "Hall", 3), nvr(NVR_B, "Hall", 4)]
        r = self.run_round()
        c = r["cameras"]["192.0.2.21"]
        self.assertEqual((c["verdict"], c["nvr"], c["channel"], c["places"]),
                         ("ok", NVR_B, 4, [[NVR_A, 1], [NVR_B, 4]]))
        self.assertEqual(r["recordedTwice"], [{"tab": "Hall", "ip": "192.0.2.21", "name": "Cam 192.0.2.21",
                                               "places": [[NVR_A, 1], [NVR_B, 4]]}])

    def test_shared_camera_on_one_nvr_per_tab_is_not_recorded_twice(self):
        # Listed in Hall and in the shared Security tab, recorded on Hall's NVR and on Security's (Amey, 2026-12-18).
        self.nvrs = {NVR_A: Nvr([(1, "192.0.2.21")]), NVR_B: Nvr([(4, "192.0.2.21")])}
        self.devices = [nvr(NVR_A, "Hall", 2), dict(cam("192.0.2.21", "Hall", 3), sharedWith=["Security"]),
                        nvr(NVR_B, "Security", 2), dict(cam("192.0.2.21", "Security", 3), sharedWith=["Hall"])]
        r = self.run_round()
        self.assertEqual((r["recordedTwice"], r["notOnNvr"], r["notInSheet"]), ([], [], []))
        self.assertEqual(r["cameras"]["192.0.2.21"]["places"], [[NVR_A, 1], [NVR_B, 4]])

    def test_shared_camera_twice_on_one_nvr_is_still_recorded_twice(self):
        self.nvrs = {NVR_A: Nvr([(1, "192.0.2.21"), (2, "192.0.2.21")])}
        self.devices = [nvr(NVR_A, "Hall", 2), dict(cam("192.0.2.21", "Hall", 3), sharedWith=["Security"]),
                        dict(cam("192.0.2.21", "Security", 3), sharedWith=["Hall"])]
        r = self.run_round()
        self.assertEqual([x["ip"] for x in r["recordedTwice"]], ["192.0.2.21"])

    def two_tabs(self):
        """One NVR listed in Hall and in Lab (live: 172.19.0.36, SIMSR Inst and SVV- Security Campus)."""
        self.nvrs = {NVR_A: Nvr([(1, "192.0.2.21")])}
        self.devices = [nvr(NVR_A, "Hall", 2), cam("192.0.2.21", "Hall", 3), dict(nvr(NVR_A, "Lab", 2), name="Lab NVR")]

    def test_nvr_in_two_tabs_is_checked_once(self):
        self.two_tabs()
        seen = []
        r = self.run_round(progress=lambda done, total: seen.append((done, total)))
        self.assertEqual((len(self.logins()), seen), (1, [(0, 1), (1, 1)]))
        self.assertEqual((r["recordedTwice"], r["cameras"]["192.0.2.21"]["places"]), ([], [[NVR_A, 1]]))

    def test_nvr_in_two_tabs_keeps_its_retention(self):
        self.two_tabs()
        t1 = ist(7, 7, 10)
        self.nvrs[NVR_A].oldest = {1: [fa(t1 - timedelta(days=13), t1 - timedelta(days=12))]}
        self.assertEqual(self.run_round(t1)["nvrs"][NVR_A]["retentionDays"], 13.0)
        self.assertEqual(self.run_round(ist(7, 8, 10))["nvrs"][NVR_A]["retentionDays"], 13.0)

    def test_nvr_in_two_tabs_reports_its_problem_in_both(self):
        self.two_tabs()
        self.nvrs[NVR_A].login = NvrUnreachable("global.login: timed out")
        r = self.run_round()
        self.assertEqual([(p["tab"], p["issue"].split(":")[0]) for p in r["problems"]],
                         [("Hall", "NVR %s" % NVR_A), ("Lab", "Lab NVR")])
        self.assertEqual(len(self.logins()), 1)

    def test_nvr_in_two_tabs_finds_missing_cameras_of_both(self):
        self.two_tabs()
        self.devices += [cam("192.0.2.22", "Hall", 4), cam("192.0.2.31", "Lab", 3)]
        self.assertEqual([(x["tab"], x["ip"]) for x in self.run_round()["notOnNvr"]],
                         [("Hall", "192.0.2.22"), ("Lab", "192.0.2.31")])

    def test_mismatch_only_when_all_entity_nvrs_ok(self):
        self.nvrs[NVR_A2] = Nvr(login=NvrUnreachable("global.login: timed out"))
        self.devices.append(nvr(NVR_A2, "Hall", 5))
        r = self.run_round()
        self.assertEqual((r["notOnNvr"], r["notInSheet"]), ([], []))
        self.assertEqual(r["cameras"]["192.0.2.22"]["verdict"], "not-checked")
        self.assertEqual(r["cameras"]["192.0.2.21"]["verdict"], "ok")

    def test_camera_last_seen_on_unchecked_nvr_is_not_missing(self):
        self.nvrs = {NVR_A: Nvr([(1, "192.0.2.21")]), NVR_B: Nvr([(1, "192.0.2.22")])}
        self.devices = [nvr(NVR_A, "Hall", 2), cam("192.0.2.21", "Hall", 3), cam("192.0.2.22", "Hall", 4),
                        nvr(NVR_B, "Lab", 2)]
        self.run_round(ist(7, 12, 0))
        self.nvrs[NVR_B].login = NvrUnreachable("down")
        r = self.run_round(ist(7, 13, 0))
        self.assertEqual(r["notOnNvr"], [])
        r = self.run_round(ist(7, 14, 0))                 # unchecked two rounds in a row: still not "not on NVR"
        self.assertEqual(r["notOnNvr"], [])
        self.assertEqual(self.store.read(*cctv_recording.STATE_FILE)["nvrChannels"],
                         {NVR_A: ["192.0.2.21"], NVR_B: ["192.0.2.22"]})
        self.nvrs[NVR_B] = Nvr([(1, "192.0.2.23")])       # back, the camera has moved off it
        self.run_round(ist(7, 15, 0))
        self.nvrs[NVR_B].login = NvrUnreachable("down")
        r = self.run_round(ist(7, 16, 0))
        self.assertEqual([x["ip"] for x in r["notOnNvr"]], ["192.0.2.22"])

    def test_only_disabled_or_addressless_channels_is_partial(self):
        self.nvrs[NVR_A].channels = []

        def channels(client):
            return [{"channel": 1, "ip": "192.0.2.21", "name": "off", "enabled": False},
                    {"channel": 2, "ip": None, "name": "empty", "enabled": False}]
        with mock.patch.object(FakeClient, "channels", channels):
            r = self.run_round()
        n = r["nvrs"][NVR_A]
        self.assertEqual((n["status"], n["error"], n["channels"]),
                         ("partial", "NVR returned no channels (check svvmonitor rights)", []))
        self.assertEqual((r["notOnNvr"], r["notInSheet"]), ([], []))

    def test_disabled_or_addressless_channels_ignored(self):
        self.nvrs[NVR_A].channels = [(1, "192.0.2.21")]
        listed = FakeClient.channels

        def channels(client):
            return listed(client) + [{"channel": 2, "ip": "192.0.2.22", "name": "off", "enabled": False},
                                     {"channel": 3, "ip": None, "name": "empty", "enabled": False}]
        with mock.patch.object(FakeClient, "channels", channels):
            r = self.run_round()
        self.assertEqual([x["ip"] for x in r["notOnNvr"]], ["192.0.2.22"])
        self.assertEqual(r["notInSheet"], [])
        self.assertEqual([c["channel"] for c in r["nvrs"][NVR_A]["channels"]], [1])


class Brands(RoundBase):
    """Hikvision NVRs: found when the Dahua login challenge is not answered, checked with their own account."""

    def setUp(self):
        super().setUp()
        self.hik = {NVR_B: Nvr([(1, "192.0.2.31")])}
        self.nvrs = {NVR_A: Nvr([(1, "192.0.2.21")]),
                     NVR_B: Nvr(login=NvrNotDahua("no JSON (HTTP 404); no password sent"))}
        self.devices = [nvr(NVR_A, "Hall", 2), nvr(NVR_B, "Lab", 2), cam("192.0.2.21", "Hall", 3),
                        cam("192.0.2.31", "Lab", 3)]

    def hik_factory(self, now):
        def make(host):
            self.calls.append(("hik", host))
            return FakeClient(host, self.hik[host], self.calls, now)
        return make

    def run_round(self, now=NOW, hik=True):
        self.store.write({"devices": self.devices, "emailConfig": {"recordingHours": self.hours}}, "cctv.json")
        return cctv_recording.run_round(self.cfg, self.store, now, client_factory=self.factory(now),
                                        paused=self.paused, monotonic=lambda: self.t[0],
                                        hik_factory=self.hik_factory(now) if hik else None)

    def test_hikvision_nvr_is_checked_and_remembered(self):
        r = self.run_round()
        self.assertEqual((r["nvrs"][NVR_B]["status"], r["nvrs"][NVR_B]["brand"]), ("ok", "hikvision"))
        self.assertEqual(r["nvrs"][NVR_A]["brand"], "dahua")
        self.assertEqual(r["cameras"]["192.0.2.31"]["verdict"], "ok")
        self.calls.clear()
        self.run_round()                                # next round: Hikvision first, no Dahua challenge
        self.assertIn(("hik", NVR_B), self.calls)
        self.assertNotIn(("factory", NVR_B), self.calls)

    def test_sheet_model_hint_tries_hikvision_first(self):
        self.devices[1]["model"] = "Hikvision DS-7P16NI-Q2/16P"
        self.run_round()
        self.assertNotIn(("factory", NVR_B), self.calls)

    def test_no_hikvision_password(self):
        def get(cfg, kind):
            if kind == "hikvision":
                raise creds.CredentialError("No hikvision credentials")
            return "svvmonitor", self.password
        with mock.patch.object(creds, "get", side_effect=get):
            r = self.run_round(hik=False)
        self.assertEqual(r["nvrs"][NVR_A]["status"], "ok")
        self.assertEqual(r["nvrs"][NVR_B]["status"], "no-password")
        self.assertEqual([p["issue"] for p in r["problems"]],
                         ["NVR 192.0.2.11: not checked - " + cctv_recording.NO_HIK_PASSWORD])
        self.assertEqual(self.paused, {})

    def test_hikvision_refusals_do_not_stop_dahua(self):
        self.nvrs[NVR_C] = Nvr(login=NvrNotDahua("no JSON; no password sent"))
        self.hik = {NVR_B: Nvr(login=refuse()), NVR_C: Nvr(login=refuse())}
        self.devices = [nvr(NVR_B, "Lab", 2), nvr(NVR_C, "Lab", 3), nvr(NVR_A, "Hall", 2)]
        r = self.run_round()
        self.assertEqual([r["nvrs"][ip]["status"] for ip in (NVR_B, NVR_C, NVR_A)], ["login-refused", "login-refused", "ok"])
        self.assertIn("run netmon set-password hikvision", r["problems"][0]["issue"])
        self.assertEqual(self.paused, {NVR_B: sha(PW), NVR_C: sha(PW)})

    def test_neither_brand_answers(self):
        self.hik[NVR_B] = Nvr(login=NvrNotHikvision("no Hikvision login challenge (HTTP 404); no password sent"))
        r = self.run_round()
        self.assertEqual(r["nvrs"][NVR_B]["status"], "unreachable")
        self.assertIn("no Dahua or Hikvision login answered", r["nvrs"][NVR_B]["error"])

    def test_hikvision_disk_states(self):
        self.assertTrue(cctv_recording.disk_ok([{"state": "ok"}, {"state": "idle"}, {"state": "sleeping"}]))
        self.assertFalse(cctv_recording.disk_ok([{"state": "ok"}, {"state": "error"}]))
