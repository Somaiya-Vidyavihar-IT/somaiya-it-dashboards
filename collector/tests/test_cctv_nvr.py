import json
import socket
import time
import unittest
from datetime import datetime, timezone

from netmon import cctv_nvr
from netmon.cctv_nvr import NvrClient
from tests.dahua_mock import DahuaMock

PASSWORD = "nvr-test-pw"
START = datetime(2026, 1, 6, 6, 30, tzinfo=timezone.utc)    # 06 Jan 12:00 IST
END = datetime(2026, 1, 7, 6, 30, tzinfo=timezone.utc)      # 07 Jan 12:00 IST


def ff(start, end, stream="Main", flags=("Timing",)):
    return {"start": start, "end": end, "stream": stream, "flags": list(flags)}


CH0_FILES = [
    ff("2026-01-06 08:00:00", "2026-01-06 09:00:00"),                    # before the window: not returned
    ff("2026-01-07 09:00:00", "2026-01-07 10:00:00"),
    ff("2026-01-07 10:00:00", "2026-01-07 11:00:00", flags=("Event", "Motion")),
    ff("2026-01-07 09:00:00", "2026-01-07 11:00:00", stream="Extra1"),
]


def channels():
    return {
        0: {"ip": "192.0.2.21", "name": "Gate cam", "title": "Main Gate", "files": list(CH0_FILES)},
        1: {"ip": None, "name": "", "enabled": False},
        2: {"ip": "192.0.2.23", "name": "Lab cam", "title": "Lab 1",
            "files": [ff("2026-01-07 11:00:00", "2026-01-07 12:00:00")]},
        3: {"ip": "192.0.2.24", "name": "Store cam", "enabled": False},
        4: {"ip": "192.0.2.25", "name": "Long cam",
            "files": [ff("2026-01-07 %02d:%02d:00" % (h, m), "2026-01-07 %02d:%02d:59" % (h, m))
                      for h in range(0, 5) for m in range(0, 60, 1)][:250]},
    }


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


class Base(unittest.TestCase):
    mock_kwargs = {}

    def setUp(self):
        self.mock = DahuaMock(channels(), PASSWORD, **self.mock_kwargs)
        self.port = self.mock.start()
        self.addCleanup(self.mock.stop)

    def client(self, password=PASSWORD, timeout=2, search_timeout=2):
        return NvrClient("127.0.0.1", self.port, "svvmonitor", password, timeout, search_timeout, delay=0)


class Login(Base):
    def test_login_and_channels(self):
        with self.client() as c:
            got = c.channels()
        self.assertEqual([(x["channel"], x["ip"], x["enabled"]) for x in got[:3]],
                         [(1, "192.0.2.21", True), (2, None, False), (3, "192.0.2.23", True)])
        self.assertIn("global.logout", self.mock.calls)
        self.assertIn("LogicDeviceManager.getCameraAll", self.mock.calls)

    def test_channel_names_and_disabled_with_address(self):
        with self.client() as c:
            got = {x["channel"]: x for x in c.channels()}
        self.assertEqual(got[1]["name"], "Main Gate")                     # ChannelTitle wins for the name
        self.assertEqual(got[4], {"channel": 4, "ip": "192.0.2.24", "name": "Channel4", "enabled": False})
        self.assertEqual(sorted(got[1]), ["channel", "enabled", "ip", "name"])

    def test_no_password_in_results(self):
        with self.client() as c:
            got = c.channels()
            self.assertNotIn("secret-cam-pw", json.dumps(got))
            self.assertNotIn("secret-cam-pw", json.dumps(vars(c), default=str))

    def test_wrong_password_one_attempt(self):
        with self.assertRaises(cctv_nvr.NvrLoginRefused) as cm:
            self.client(password="wrong").login()
        self.assertEqual(self.mock.logins, 1)
        self.assertTrue(cm.exception.password_sent)
        self.assertNotIn("wrong", str(cm.exception))

    def test_context_manager_wrong_password_no_retry_no_logout(self):
        with self.assertRaises(cctv_nvr.NvrLoginRefused):
            with self.client(password="wrong"):
                self.fail("body must not run")
        self.assertEqual(self.mock.logins, 1)
        self.assertNotIn("global.logout", self.mock.calls)

    def test_login_is_single_use(self):
        c = self.client(password="wrong")
        with self.assertRaises(cctv_nvr.NvrLoginRefused):
            c.login()
        with self.assertRaises(cctv_nvr.NvrError):
            c.login()
        self.assertEqual(self.mock.logins, 1)

    def test_login_wire_format(self):
        with self.client() as c:
            c.clock()
        p = self.mock.login_params[0]
        self.assertEqual((p["clientType"], p["loginType"], p["authorityType"]), ("Web3.0", "Direct", "Default"))
        self.assertNotIn(PASSWORD, json.dumps(self.mock.login_params))
        self.assertEqual(self.mock.calls[:3], ["global.login", "global.login", "global.keepAlive"])

    def test_unreachable(self):
        with self.assertRaises(cctv_nvr.NvrUnreachable):
            NvrClient("127.0.0.1", free_port(), "u", "p", 1, 1).login()

    def test_logout_never_raises(self):
        c = self.client(timeout=0.5)
        c.login()
        self.mock.stop()
        c.logout()                                   # NVR gone: no exception
        self.client().logout()                       # never logged in: no exception, nothing sent

    def test_logout_after_exception(self):
        with self.assertRaises(RuntimeError):
            with self.client():
                raise RuntimeError("boom")
        self.assertEqual(self.mock.calls[-1], "global.logout")


class BasicOnly(Base):
    mock_kwargs = {"basic_only": True}

    def test_basic_refused(self):
        with self.assertRaises(cctv_nvr.NvrLoginRefused) as cm:
            self.client().login()
        self.assertEqual(str(cm.exception), "NVR offers only Basic login")
        self.assertFalse(cm.exception.password_sent)
        self.assertEqual(self.mock.logins, 0)


class Reads(Base):
    def test_device_clock_disks(self):
        with self.client() as c:
            self.assertEqual(c.device(), {"model": "DHI-NVR-TEST", "serial": "TESTSERIAL0001",
                                          "firmware": "4.001.0000000.1 (2021-01-02)"})
            self.assertEqual(c.clock(), datetime(2026, 1, 7, 6, 30, 5, tzinfo=timezone.utc))
            self.assertEqual(c.disks(), [{"name": "/dev/sda", "state": "Success"},
                                         {"name": "/dev/sdb", "state": "Error"}])
        self.assertNotIn("storage.factory.instance", self.mock.calls)

    def test_find_files_zero_based_channel(self):
        with self.client() as c:
            self.assertEqual(len(c.find_files(1, START, END, 500)), 3)

    def test_file_dicts_utc(self):
        with self.client() as c:
            got = c.find_files(1, START, END, 500)
        self.assertEqual(got[0], {"start": datetime(2026, 1, 7, 3, 30, tzinfo=timezone.utc),
                                  "end": datetime(2026, 1, 7, 4, 30, tzinfo=timezone.utc),
                                  "stream": "Main", "flags": ["Timing"]})
        self.assertEqual(sorted({x["stream"] for x in got}), ["Extra1", "Main"])
        self.assertIn(["Event", "Motion"], [x["flags"] for x in got])

    def test_paging_and_limit(self):
        with self.client() as c:
            self.assertEqual(len(c.find_files(5, START, END, 500)), 250)
            self.assertEqual(self.mock.calls.count("mediaFileFind.findNextFile"), 3)
            self.assertEqual(len(c.find_files(5, START, END, 120)), 120)

    def test_finder_always_closed(self):
        with self.client() as c:
            c.find_files(1, START, END, 500)
            c.find_files(2, START, END, 500)
            self.assertEqual(self.mock.finders_open, set())      # destroyed by the client, not by logout
        calls = [m for m in self.mock.calls if m.startswith("mediaFileFind")]
        self.assertEqual(calls[-2:], ["mediaFileFind.close", "mediaFileFind.destroy"])
        self.assertEqual(calls.count("mediaFileFind.factory.create"), 2)
        self.assertEqual(calls.count("mediaFileFind.destroy"), 2)
        self.assertEqual(self.mock.finders_open, set())

    def test_find_files_wants_aware_times(self):
        with self.client() as c, self.assertRaises(ValueError):
            c.find_files(1, START.replace(tzinfo=None), END, 10)

    def test_keepalive_during_long_work(self):
        with self.client() as c:
            c.KEEPALIVE_S = 0
            before = self.mock.calls.count("global.keepAlive")
            c.find_files(1, START, END, 500)
            self.assertGreater(self.mock.calls.count("global.keepAlive"), before)

    def test_no_keepalive_before_logout_or_finder_cleanup(self):
        """A failing keepAlive must not stand between the client and logout / close / destroy."""
        c = self.client()
        c.login()
        c.KEEPALIVE_S = -1                    # a keepAlive is due before every call that may send one
        c.find_files(1, START, END, 500)
        calls = list(self.mock.calls)
        close = len(calls) - 1 - calls[::-1].index("mediaFileFind.close")
        self.assertEqual(calls[close - 1:close + 2],
                         ["mediaFileFind.findNextFile", "mediaFileFind.close", "mediaFileFind.destroy"])
        n = len(self.mock.calls)
        c.logout()
        self.assertEqual(self.mock.calls[n:], ["global.logout"])

    def test_only_read_methods(self):
        with self.client() as c:
            c.device(); c.clock(); c.disks(); c.channels(); c.find_files(1, START, END, 10)
        self.assertTrue(set(self.mock.calls) <= cctv_nvr.ALLOWED_METHODS)

    def test_other_methods_never_sent(self):
        with self.client() as c:
            n = len(self.mock.calls)
            for method in ("configManager.setConfig", "magicBox.reboot", "userManager.modifyPassword"):
                with self.assertRaises(cctv_nvr.NvrError):
                    c._call(method, {})
            self.assertEqual(len(self.mock.calls), n)

    def test_allowed_methods_exact(self):
        self.assertEqual(cctv_nvr.ALLOWED_METHODS, frozenset({
            "global.login", "global.logout", "global.keepAlive", "global.getCurrentTime",
            "magicBox.getDeviceType", "magicBox.getSerialNo", "magicBox.getSoftwareVersion",
            "storage.getDeviceAllInfo", "storage.factory.instance", "configManager.getConfig",
            "LogicDeviceManager.getCameraAll", "mediaFileFind.factory.create", "mediaFileFind.findFile",
            "mediaFileFind.findNextFile", "mediaFileFind.close", "mediaFileFind.destroy"}))


class CameraAllAllowed(Base):
    mock_kwargs = {"refuse": ()}

    def test_get_camera_all_wins_for_ip(self):
        self.mock.channels[2]["camera_ip"] = "192.0.2.123"
        with self.client() as c:
            got = {x["channel"]: x for x in c.channels()}
        self.assertEqual(got[3]["ip"], "192.0.2.123")
        self.assertEqual((got[2]["ip"], got[2]["enabled"]), (None, False))
        self.assertNotIn("secret-cam-pw", json.dumps(list(got.values())))


class StorageInstance(Base):
    mock_kwargs = {"storage_needs_instance": True}

    def test_storage_factory_instance_fallback(self):
        with self.client() as c:
            self.assertEqual([d["name"] for d in c.disks()], ["/dev/sda", "/dev/sdb"])
        self.assertIn("storage.factory.instance", self.mock.calls)


class SearchErrors(Base):
    mock_kwargs = {"error_channels": (0,), "page_error_channels": (4,)}

    def test_find_file_error_is_an_error_not_no_files(self):
        with self.client() as c:
            with self.assertRaises(cctv_nvr.NvrError):
                c.find_files(1, START, END, 500)
            self.assertEqual(self.mock.finders_open, set())
        self.assertNotIn("mediaFileFind.findNextFile", self.mock.calls)

    def test_find_next_file_error_mid_paging(self):
        with self.client() as c:
            with self.assertRaises(cctv_nvr.NvrError):
                c.find_files(5, START, END, 500)
            self.assertEqual(self.mock.finders_open, set())
        self.assertEqual(self.mock.calls.count("mediaFileFind.findNextFile"), 2)

    def test_no_files_is_empty(self):
        with self.client() as c:
            self.assertEqual(c.find_files(4, START, END, 500), [])


class EmptyErrorIsNoFiles(Base):
    """Seen live (2026-12-04, DH-NVR firmware 2021): a channel with no recordings answers findFile with
    result false and an error whose message is empty; those were exactly the cameras the probe found empty."""
    mock_kwargs = {"empty_error_channels": (1,)}

    def test_empty_error_message_means_no_files(self):
        with self.client() as c:
            self.assertEqual(c.find_files(2, START, END, 500), [])
            self.assertEqual(self.mock.finders_open, set())
        self.assertNotIn("mediaFileFind.findNextFile", self.mock.calls)


class SpacePaddedTimes(Base):
    """Older NVRs pad the file times with spaces (seen live 2026-12-22): "2026-12-21 17: 0: 1", "2026-12- 9 18: 0: 0"."""
    mock_kwargs = {"space_times": True}

    def test_times_seen_on_real_nvrs(self):
        for text, utc in (("2026-12-21 17: 0: 1", datetime(2026, 12, 21, 11, 30, 1, tzinfo=timezone.utc)),
                          ("2026-12- 9 18: 0: 0", datetime(2026, 12, 9, 12, 30, tzinfo=timezone.utc)),
                          ("2026- 1- 7  6: 5: 9", datetime(2026, 1, 7, 0, 35, 9, tzinfo=timezone.utc))):
            self.assertEqual(cctv_nvr._parse_ist(text), utc)

    def test_every_file_is_read(self):
        with self.client() as c:
            got = c.find_files(1, START, END, 500)
            self.assertEqual(len(got), 3)
            self.assertEqual(got[0]["start"], datetime(2026, 1, 7, 3, 30, tzinfo=timezone.utc))
            self.assertEqual(len(c.find_files(5, START, END, 500)), 250)


class UnreadableTimes(Base):
    def test_a_page_with_no_readable_time_is_an_error_not_an_empty_list(self):
        self.mock.channels[2]["files"] = [{"start": "2026-01-07 11h", "end": "2026-01-07 12h"}]
        with self.client() as c, self.assertRaisesRegex(cctv_nvr.NvrError, "times"):
            c.find_files(3, START, END, 500)


class OldLogin(Base):
    """NVRs from about 2016: login type OldDigest, used only for the NVRs listed in cctv.nvr_old_login."""
    mock_kwargs = {"old_digest": "aUrINVwJ"}      # what the NVR's own web page computes for test-nvr-pw

    def old(self, password="test-nvr-pw", allow=True):
        return NvrClient("127.0.0.1", self.port, "svvmonitor", password, 2, 2, delay=0, old_login=allow)

    def test_code_matches_the_nvr_web_page(self):
        for password, code in (("admin", "6QNMIQGe"), ("test-nvr-pw", "aUrINVwJ"), ('Pass "q" \\ 1', "LF9Sriid"), ("x", "xFsuBepL")):
            self.assertEqual(cctv_nvr.old_digest(password), code)

    def test_listed_nvr_logs_in_and_lists_channels(self):
        with self.old() as c:
            got = c.channels()
        self.assertEqual(got[0]["ip"], "192.0.2.21")
        p = self.mock.login_params[0]
        self.assertEqual((p["authorityType"], p["password"]), ("OldDigest", "aUrINVwJ"))
        self.assertNotIn("test-nvr-pw", json.dumps(self.mock.login_params))
        self.assertEqual(self.mock.logins, 1)

    def test_unlisted_nvr_gets_no_password(self):
        with self.assertRaises(cctv_nvr.NvrLoginRefused) as cm:
            self.old(allow=False).login()
        self.assertEqual(self.mock.logins, 0, "the fixed code is never sent to an NVR that was not listed")
        self.assertFalse(cm.exception.password_sent)
        self.assertIn("nvr_old_login", str(cm.exception), "says what to do")

    def test_wrong_password_one_attempt(self):
        with self.assertRaises(cctv_nvr.NvrLoginRefused) as cm:
            self.old(password="wrong").login()
        self.assertEqual(self.mock.logins, 1)
        self.assertTrue(cm.exception.password_sent)


class OldLoginListedModernNvr(Base):
    def test_a_listed_nvr_with_the_normal_login_uses_the_normal_login(self):
        with NvrClient("127.0.0.1", self.port, "svvmonitor", PASSWORD, 2, 2, delay=0, old_login=True) as c:
            c.clock()
        self.assertEqual(self.mock.login_params[0]["authorityType"], "Default")


class BadHttpBeforeLogin(Base):
    mock_kwargs = {"garbage_methods": {"global.login": b"garbage\r\n\r\n"}}

    def test_bad_status_line_is_unreachable(self):
        with self.assertRaises(cctv_nvr.NvrUnreachable):
            self.client().login()
        self.assertEqual(self.mock.logins, 0)


class BadHttpAfterLogin(Base):
    mock_kwargs = {"garbage_methods": {
        "global.getCurrentTime": b"HTTP/1.1 200 OK\r\nContent-Length: 100\r\n\r\n{\"res",
        "magicBox.getSerialNo": b"HTTP/1.1 200 OK\r\nX: " + b"x" * 70000 + b"\r\n\r\n"}}

    def test_truncated_or_oversized_answer_is_nvr_error(self):
        with self.client() as c:
            for read in (c.clock, c.device):
                with self.assertRaises(cctv_nvr.NvrError) as cm:
                    read()
                self.assertIs(type(cm.exception), cctv_nvr.NvrError)
        self.assertEqual(self.mock.calls[-1], "global.logout")


class SlowCreate(Base):
    mock_kwargs = {"slow_methods": ("mediaFileFind.factory.create",)}

    def test_timeout_on_create_is_search_timeout(self):
        t0 = time.monotonic()
        with self.client(timeout=0.5, search_timeout=2) as c, self.assertRaises(cctv_nvr.NvrTimeout):
            c.find_files(1, START, END, 500)
        self.assertLess(time.monotonic() - t0, 2.5)
        self.assertNotIn("mediaFileFind.findFile", self.mock.calls)
        self.assertEqual(self.mock.calls[-1], "global.logout")
        self.assertEqual(self.mock.finders_open, set())          # freed with the session at logout

    def test_timeout_outside_find_files_stays_unreachable(self):
        with self.client(timeout=0.5) as c:
            with self.assertRaises(cctv_nvr.NvrTimeout):
                c.find_files(1, START, END, 500)
            self.mock.slow_methods = {"global.getCurrentTime"}
            with self.assertRaises(cctv_nvr.NvrUnreachable):
                c.clock()


class Slow(Base):
    mock_kwargs = {"slow_channels": (2,)}

    def test_search_timeout(self):
        t0 = time.monotonic()
        with self.client(search_timeout=0.5) as c, self.assertRaises(cctv_nvr.NvrTimeout):
            c.find_files(3, START, END, 500)
        self.assertLess(time.monotonic() - t0, 2.5)
        self.assertIn("mediaFileFind.destroy", self.mock.calls)
        self.assertEqual(self.mock.calls[-1], "global.logout")

    def test_other_channels_not_slow(self):
        with self.client(search_timeout=0.5) as c:
            self.assertEqual(len(c.find_files(1, START, END, 500)), 3)


if __name__ == "__main__":
    unittest.main()
