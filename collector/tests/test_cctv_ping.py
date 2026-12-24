"""24 hours of ping replies per device: the source of the page's Unstable ping tab. Invented addresses only."""
import tempfile
import unittest
from datetime import datetime, timedelta, timezone

from netmon import cctv_ping
from netmon.store import Store

START = datetime(2026, 12, 24, 6, 0, tzinfo=timezone.utc)      # 11:30 IST
A, B = "192.0.2.11", "192.0.2.12"


def res(**replies):
    return {ip: {"replies": n, "tries": 5} for ip, n in replies.items()}


class PingHistory(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = Store(self.tmp.name)

    def rounds(self, *replies, ip=A, start=START, step=5):
        out = None
        for i, n in enumerate(replies):
            out = cctv_ping.update(self.store, start + timedelta(minutes=step * i), 5, res(**{ip: n}))
        return out

    def test_some_pings_lost_is_unstable(self):
        h = self.rounds(5, 3, 4)
        self.assertEqual(h["devices"][A], {"rounds": 3, "unstable": 2, "silent": 0, "sent": 15, "lost": 3,
                                           "worstHour": "2026-12-24T05:30:00Z", "lastUnstable": "2026-12-24T06:10:00Z"})

    def test_every_reply_or_none_is_not_listed(self):
        self.assertEqual(self.rounds(5, 0, 0, 5)["devices"], {})

    def test_a_silent_round_does_not_count_as_lost_pings(self):
        d = self.rounds(5, 0, 3)["devices"][A]
        self.assertEqual((d["rounds"], d["silent"], d["unstable"], d["sent"], d["lost"]), (3, 1, 1, 10, 2))

    def test_worst_hour_is_the_ist_clock_hour_with_most_lost_pings(self):
        # 11:30 IST loses 1, 12:30 IST loses 4, 13:30 IST loses 1; IST hours start at :30 UTC
        self.assertEqual(self.rounds(4, 1, 4, step=60)["devices"][A]["worstHour"], "2026-12-24T06:30:00Z")

    def test_equal_hours_show_the_latest(self):
        self.assertEqual(self.rounds(4, 4, step=60)["devices"][A]["worstHour"], "2026-12-24T06:30:00Z")

    def test_only_the_last_24_hours_are_kept(self):
        self.rounds(3)
        h = self.rounds(5, start=START + timedelta(hours=23, minutes=55))
        self.assertEqual((h["since"], h["rounds"], list(h["devices"])), ("2026-12-24T06:00:00Z", 2, [A]))
        h = self.rounds(5, start=START + timedelta(hours=24))
        self.assertEqual((h["since"], h["rounds"], h["devices"]), ("2026-12-25T05:55:00Z", 2, {}))

    def test_a_device_added_later_counts_its_own_rounds(self):
        self.rounds(5, 5)
        h = cctv_ping.update(self.store, START + timedelta(minutes=10), 5, res(**{A: 5, B: 4}))
        self.assertEqual((h["rounds"], h["devices"][B]["rounds"], h["devices"][B]["sent"]), (3, 1, 5))

    def test_a_device_no_longer_checked_is_dropped(self):
        self.rounds(3)
        self.assertEqual(self.rounds(5, ip=B, start=START + timedelta(minutes=5))["devices"], {})

    def test_a_changed_number_of_pings_uses_each_rounds_own_number(self):
        self.rounds(4)
        h = cctv_ping.update(self.store, START + timedelta(minutes=5), 10, {A: {"replies": 10, "tries": 10}})
        self.assertEqual((h["devices"][A]["unstable"], h["devices"][A]["sent"], h["devices"][A]["lost"]), (1, 15, 1))

    def test_a_damaged_history_file_starts_again(self):
        for bad in ([], {"rounds": 5}, {"rounds": [["2026-12-24T05:55:00Z", 5]], "replies": {A: "33"}},
                    {"rounds": [["yesterday", 5]], "replies": {A: "3"}},
                    {"rounds": [["2026-12-24T05:55:00Z", 5]], "replies": {A: "z"}}):
            self.store.write(bad, *cctv_ping.HISTORY_FILE)
            with self.assertLogs("netmon.cctv.ping", "WARNING"):
                h = self.rounds(4)
            self.assertEqual((h["rounds"], h["devices"][A]["unstable"]), (1, 1), bad)


if __name__ == "__main__":
    unittest.main()
