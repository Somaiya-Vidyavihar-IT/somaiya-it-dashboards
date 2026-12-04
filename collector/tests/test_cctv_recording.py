import unittest
from datetime import datetime, timedelta, timezone

from netmon import cctv_recording
from netmon.cctv_mail import IST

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
