import unittest
from datetime import datetime, timezone

from netmon.cctv_hik import HikClient, NvrNotHikvision
from netmon.cctv_nvr import NvrClient, NvrError, NvrLoginRefused, NvrNotDahua
from tests.hik_mock import USER, HikMock

PASSWORD = "hik-test-pw"
START = datetime(2026, 1, 6, 6, 30, tzinfo=timezone.utc)    # 06 Jan 12:00 IST
END = datetime(2026, 1, 7, 6, 30, tzinfo=timezone.utc)      # 07 Jan 12:00 IST


def channels():
    return {
        1: {"ip": "192.0.2.61", "name": "Gate cam",
            "files": [("2026-01-06 08:00:00", "2026-01-06 09:00:00", "timing"),      # before the window
                      ("2026-01-07 09:00:00", "2026-01-07 10:00:00", "timing"),
                      ("2026-01-07 10:00:00", "2026-01-07 11:00:00", "motion")]},
        2: {"ip": None, "name": "Empty"},
        3: {"ip": "192.0.2.63", "name": "Busy cam",
            "files": [("2026-01-07 %02d:%02d:00" % (h, m), "2026-01-07 %02d:%02d:59" % (h, m), "timing")
                      for h in range(0, 3) for m in range(0, 60)][:130]},
    }


class Base(unittest.TestCase):
    mock_kwargs = {}

    def setUp(self):
        self.mock = HikMock(channels(), PASSWORD, **self.mock_kwargs)
        self.port = self.mock.start()
        self.addCleanup(self.mock.stop)

    def client(self, password=PASSWORD, times="local"):
        return HikClient("127.0.0.1", self.port, USER, password, 2, 2, delay=0, times=times)

    def authed(self):
        return [r for r in self.mock.requests if r[2]]


class Login(Base):
    def test_reads_after_login(self):
        with self.client() as c:
            self.assertEqual(c.device(), {"model": "DS-TEST16NI", "serial": "DS-TEST0001",
                                          "firmware": "V4.30.085 (build 210513)"})
            self.assertEqual(c.clock(), datetime(2026, 1, 7, 6, 30, 5, tzinfo=timezone.utc))
            self.assertEqual(c.disks(), [{"name": "hdd1", "state": "ok"}, {"name": "hdd2", "state": "ok"}])
            self.assertEqual(c.channels(), [
                {"channel": 1, "ip": "192.0.2.61", "name": "Gate cam", "enabled": True},
                {"channel": 2, "ip": None, "name": "Empty", "enabled": False},
                {"channel": 3, "ip": "192.0.2.63", "name": "Busy cam", "enabled": True}])
        self.assertEqual(self.mock.failed_logins, 0)
        self.assertTrue(all(PASSWORD not in (r[2] or "") for r in self.mock.requests))

    def test_wrong_password_is_sent_once(self):
        c = self.client("wrong")
        with self.assertRaises(NvrLoginRefused) as cm:
            c.login()
        self.assertTrue(cm.exception.password_sent)
        self.assertIn("attempts left 4", str(cm.exception))
        self.assertEqual(self.mock.failed_logins, 1)
        self.assertEqual(len(self.authed()), 1)
        with self.assertRaises(NvrError):
            c.login()                           # never a second attempt with the same client
        self.assertEqual(len(self.authed()), 1)
        with self.assertRaises(NvrError):
            c.device()

    def test_unknown_request_is_not_sent(self):
        with self.client() as c:
            before = len(self.mock.requests)
            with self.assertRaises(NvrError):
                c._request("PUT", "/ISAPI/System/reboot")
            self.assertEqual(len(self.mock.requests), before)

    def test_dahua_client_sees_another_brand(self):
        c = NvrClient("127.0.0.1", self.port, "svvmonitor", "x", 2, 2, delay=0)
        with self.assertRaises(NvrNotDahua):
            c.login()
        self.assertEqual(self.mock.failed_logins, 0)


class BasicOnly(Base):
    mock_kwargs = {"basic_only": True}

    def test_basic_only_sends_no_password(self):
        with self.assertRaises(NvrLoginRefused) as cm:
            self.client().login()
        self.assertFalse(cm.exception.password_sent)
        self.assertEqual(self.authed(), [])


class Locked(Base):
    mock_kwargs = {"locked": True}

    def test_locked_account_is_reported(self):
        with self.assertRaises(NvrLoginRefused) as cm:
            self.client().login()
        self.assertIn("account locked for 1800 s", str(cm.exception))


class NotHikvision(unittest.TestCase):
    def test_dahua_has_no_isapi_login(self):
        from tests.dahua_mock import DahuaMock
        mock = DahuaMock({}, "pw")
        port = mock.start()
        self.addCleanup(mock.stop)
        with self.assertRaises(NvrNotHikvision):
            HikClient("127.0.0.1", port, USER, "pw", 2, 2, delay=0).login()
        self.assertEqual(mock.logins, 0)


class Stale(Base):
    mock_kwargs = {"stale_every": 2}

    def test_stale_nonce_is_repeated_not_refused(self):
        with self.client() as c:
            for _ in range(4):
                c.device()
        self.assertEqual(self.mock.failed_logins, 0)


class NoRights(Base):
    mock_kwargs = {"refuse_paths": ["/ISAPI/ContentMgmt/InputProxy/channels"]}

    def test_refused_page_raises_with_reason(self):
        with self.client() as c:
            with self.assertRaises(NvrError) as cm:
                c.channels()
        self.assertIn("HTTP 403 (Invalid Operation, notSupport)", str(cm.exception))


class Search(Base):
    def test_window_flags_and_local_times(self):
        with self.client() as c:
            files = c.find_files(1, START, END, 5000)
        self.assertEqual(self.mock.searches[0][:3], (101, "2026-01-06T12:00:00Z", "2026-01-07T12:00:00Z"))
        self.assertEqual([(f["start"].isoformat(), f["flags"]) for f in files], [
            ("2026-01-07T03:30:00+00:00", ["Timing"]), ("2026-01-07T04:30:00+00:00", ["motion"])])
        self.assertTrue(all(f["stream"] == "Main" for f in files))

    def test_pages_until_done(self):
        with self.client() as c:
            files = c.find_files(3, START, END, 5000)
        self.assertEqual(len(files), 130)
        self.assertEqual([s[4] for s in self.mock.searches], [0, 50, 100])

    def test_limit_one_gives_the_oldest(self):
        with self.client() as c:
            files = c.find_files(3, START, END, 1)
        self.assertEqual(files[0]["start"], datetime(2026, 1, 6, 18, 30, tzinfo=timezone.utc))
        self.assertEqual(self.mock.searches, [(301, "2026-01-06T12:00:00Z", "2026-01-07T12:00:00Z", 1, 0)])

    def test_no_matches_is_empty(self):
        with self.client() as c:
            self.assertEqual(c.find_files(2, START, END, 5000), [])


class UtcTimes(Base):
    mock_kwargs = {"utc_times": True}

    def test_utc_mode(self):
        with self.client(times="utc") as c:
            files = c.find_files(1, START, END, 5000)
        self.assertEqual(self.mock.searches[0][1], "2026-01-06T06:30:00Z")
        self.assertEqual(files[0]["start"], datetime(2026, 1, 7, 3, 30, tzinfo=timezone.utc))


if __name__ == "__main__":
    unittest.main()
