import tempfile
import threading
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

from netmon import cctv_recording_service as svc, creds
from netmon.cctv_recording import RESULT_FILE, OldDevices
from netmon.store import Store

NOW = datetime(2026, 1, 7, 6, 30, tzinfo=timezone.utc)
CC = {"recording_check": True, "recording_minutes": 60, "retention_min_days": 15, "clock_tolerance_minutes": 2}
NVR_IP, CAM_OK, CAM_LOOSE = "192.0.2.11", "192.0.2.21", "192.0.2.22"


def iso(dt):
    return dt.isoformat(timespec="seconds").replace("+00:00", "Z")


def snap():
    return {"devices": [
        {"kind": "nvr", "ip": NVR_IP, "name": "Store NVR", "tab": "Lab", "nvr": None},
        {"kind": "camera", "ip": CAM_OK, "name": "Door", "tab": "Lab", "nvr": "Sheet NVR (192.0.2.99)", "status": "up"},
        {"kind": "camera", "ip": CAM_LOOSE, "name": "Gate", "tab": "Lab", "nvr": "Sheet NVR (192.0.2.99)", "status": "up"}],
        "summary": {"cameras": {"total": 2}}}


def nvr_entry(**kw):
    e = {"ip": NVR_IP, "tab": "Lab", "name": "Store NVR", "status": "ok", "error": None, "checkedAt": iso(NOW),
         "retentionDays": 20.0, "retentionPlus": False, "disksOk": True, "clockOffsetMin": 0.5, "channels": []}
    return dict(e, **kw)


def rec(at=NOW, nvr=None, **kw):
    out = {"schema": 1, "generatedAt": iso(at), "nvrs": {NVR_IP: nvr or nvr_entry()},
           "cameras": {CAM_OK: {"verdict": "ok", "nvr": NVR_IP, "nvrName": "Store NVR", "channel": 4, "places": [[NVR_IP, 4]],
                                "coveragePct": 99.0, "longestGapMin": 5, "since": None, "faultDays": 0, "stale": False}},
           "notOnNvr": [], "notInSheet": [], "recordedTwice": [], "problems": []}
    out.update(kw)
    return out


def dev(s, ip):
    return next(d for d in s["devices"] if d["ip"] == ip)


class Merge(unittest.TestCase):
    def test_merge_marks_cameras_and_nvrs(self):
        s = snap()
        svc.merge_recording(s, rec(), CC, NOW)
        cam = dev(s, CAM_OK)
        self.assertEqual((cam["recording"]["verdict"], cam["nvr"], cam["nvrChannel"]), ("ok", "Store NVR (192.0.2.11)", 4))
        rc = dev(s, NVR_IP)["recordingCheck"]
        self.assertEqual((rc["status"], rc["retentionDays"], rc["shortRetention"], rc["clockOff"]), ("ok", 20.0, False, False))
        self.assertEqual(s["recording"]["enabled"], True)
        self.assertFalse(s["recording"]["stale"])
        self.assertEqual(s["summary"]["recording"], {"notRecording": 0, "gaps": 0, "nvrsShortRetention": 0, "nvrsProblem": 0})

    def test_merge_carries_round_seconds_and_nvr_status_counts(self):
        s = snap()
        nvrs = {NVR_IP: nvr_entry(), "192.0.2.12": nvr_entry(ip="192.0.2.12"),
                "192.0.2.13": nvr_entry(ip="192.0.2.13", status="partial"),
                "192.0.2.14": nvr_entry(ip="192.0.2.14", status="unreachable")}
        svc.merge_recording(s, rec(seconds=412.3, nvrs=nvrs), CC, NOW)
        self.assertEqual(s["recording"]["seconds"], 412.3)
        self.assertEqual(s["recording"]["nvrStatus"], {"ok": 2, "partial": 1, "unreachable": 1})
        s = snap()
        svc.merge_recording(s, rec(at=NOW - timedelta(hours=4), seconds=9.0), CC, NOW)     # stale: nothing from it
        self.assertEqual((s["recording"]["seconds"], s["recording"]["nvrStatus"]), (None, {}))

    def test_merge_keeps_sheet_nvr_when_not_found(self):
        s = snap()
        svc.merge_recording(s, rec(), CC, NOW)
        loose = dev(s, CAM_LOOSE)
        self.assertEqual(loose["recording"], {"verdict": "not-checked"})
        self.assertEqual(loose["nvr"], "Sheet NVR (192.0.2.99)")
        self.assertNotIn("nvrChannel", loose)

    def test_merge_stale_file(self):
        s = snap()
        svc.merge_recording(s, rec(at=NOW - timedelta(hours=4)), CC, NOW)
        self.assertTrue(s["recording"]["stale"])
        self.assertTrue(all(d["recording"]["verdict"] == "not-checked" for d in s["devices"] if d["kind"] == "camera"))
        self.assertIn("has not finished", s["recording"]["problems"][0]["issue"])
        self.assertEqual(dev(s, CAM_OK)["nvr"], "Sheet NVR (192.0.2.99)")
        self.assertEqual(dev(s, NVR_IP)["recordingCheck"]["status"], "stale")
        self.assertEqual(s["summary"]["recording"]["nvrsProblem"], 1)

    def test_merge_just_inside_threshold_is_fresh(self):
        s = snap()
        svc.merge_recording(s, rec(at=NOW - timedelta(hours=3)), CC, NOW)
        self.assertFalse(s["recording"]["stale"])

    def test_merge_missing_file(self):
        s = snap()
        svc.merge_recording(s, None, CC, NOW)
        self.assertTrue(s["recording"]["stale"])
        self.assertIn("has not finished since it started", s["recording"]["problems"][0]["issue"])
        self.assertTrue(all(d["recording"]["verdict"] == "not-checked" for d in s["devices"] if d["kind"] == "camera"))

    def test_merge_off(self):
        s = snap()
        before = snap()
        svc.merge_recording(s, rec(), dict(CC, recording_check=False), NOW)
        before["recording"] = {"enabled": False}
        self.assertEqual(s, before)

    def test_short_retention_flag(self):
        s = snap()
        svc.merge_recording(s, rec(nvr=nvr_entry(retentionDays=12)), CC, NOW)
        self.assertTrue(dev(s, NVR_IP)["recordingCheck"]["shortRetention"])
        self.assertEqual(s["summary"]["recording"]["nvrsShortRetention"], 1)
        s = snap()
        svc.merge_recording(s, rec(nvr=nvr_entry(retentionDays=30, retentionPlus=True)), CC, NOW)
        self.assertFalse(dev(s, NVR_IP)["recordingCheck"]["shortRetention"])
        s = snap()
        svc.merge_recording(s, rec(nvr=nvr_entry(retentionDays=14, retentionPlus=True)), CC, NOW)
        self.assertFalse(dev(s, NVR_IP)["recordingCheck"]["shortRetention"], "30+ style answer is never short")
        s = snap()
        svc.merge_recording(s, rec(nvr=nvr_entry(retentionDays=None)), CC, NOW)
        self.assertFalse(dev(s, NVR_IP)["recordingCheck"]["shortRetention"])

    def test_clock_off_and_problem_counts(self):
        s = snap()
        r = rec(nvr=nvr_entry(clockOffsetMin=-3.1, status="partial", error="x"))
        r["cameras"][CAM_OK]["verdict"] = "not-recording"
        r["cameras"][CAM_LOOSE] = dict(r["cameras"][CAM_OK], verdict="gaps", channel=5)
        svc.merge_recording(s, r, CC, NOW)
        self.assertTrue(dev(s, NVR_IP)["recordingCheck"]["clockOff"])
        self.assertEqual(s["summary"]["recording"], {"notRecording": 1, "gaps": 1, "nvrsShortRetention": 0, "nvrsProblem": 1})

    def test_ping_down_camera_is_not_counted(self):
        s = snap()
        dev(s, CAM_OK)["status"] = "down"
        r = rec()
        r["cameras"][CAM_OK]["verdict"] = "not-recording"
        r["cameras"][CAM_LOOSE] = dict(r["cameras"][CAM_OK], verdict="gaps", channel=5)
        svc.merge_recording(s, r, CC, NOW)
        self.assertEqual(dev(s, CAM_OK)["recording"]["verdict"], "not-recording", "the verdict itself is kept")
        self.assertEqual(s["summary"]["recording"]["notRecording"], 0)
        self.assertEqual(s["summary"]["recording"]["gaps"], 1)

    def test_retention_minimum_in_snapshot(self):
        for cc, at in ((dict(CC, retention_min_days=20), NOW), (dict(CC, retention_min_days=20), NOW - timedelta(hours=4))):
            s = snap()
            svc.merge_recording(s, rec(at=at), cc, NOW)
            self.assertEqual(s["recording"]["retentionMinDays"], 20)

    def test_status_error_becomes_problem(self):
        s = snap()
        status = {"at": iso(NOW), "ok": False, "error": "NVR password not stored: run netmon set-password nvr"}
        svc.merge_recording(s, rec(), CC, NOW, status=status)
        self.assertIn({"tab": "", "nvr": "", "issue": status["error"]}, s["recording"]["problems"])
        s = snap()
        svc.merge_recording(s, rec(), CC, NOW, status={"at": iso(NOW), "ok": True, "error": None})
        self.assertEqual(s["recording"]["problems"], [])


class Poller(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = Store(self.tmp.name)
        self.cfg = {"cctv": dict(CC)}
        p = mock.patch.object(svc, "log")
        self.log = p.start()
        self.addCleanup(p.stop)

    def run_loop(self, rounds, n):
        stop = threading.Event()
        calls = []

        def rnd(cfg, store, now, paused=None, progress=None):
            calls.append(paused)
            if len(calls) >= n:
                stop.set()
            return rounds(len(calls))
        poller = svc.RecordingPoller(self.cfg, self.store, round=rnd, first_delay_s=0, interval_s=0)
        poller.loop(stop)
        return calls

    def test_poller_survives_round_error(self):
        def rounds(i):
            if i == 1:
                raise RuntimeError("boom")
        calls = self.run_loop(rounds, 2)
        self.assertEqual(len(calls), 2)
        self.log.exception.assert_called()
        st = self.store.read("cctv-recording-status.json")
        self.assertEqual((st["ok"], st["error"]), (True, None), "last round succeeded")

    def test_status_after_error_and_keeps_paused_dict(self):
        def rounds(i):
            raise RuntimeError("boom")
        calls = self.run_loop(rounds, 2)
        self.assertIs(calls[0], calls[1])
        poller = svc.RecordingPoller(self.cfg, self.store, round=lambda *a, **k: rounds(1))
        poller.run_one()
        self.assertEqual(poller.state()["error"], "RuntimeError: boom", "the page can say that the check failed")
        st = self.store.read("cctv-recording-status.json")
        self.assertEqual((st["ok"], st["error"]), (False, "RuntimeError: boom"))

    def test_credential_error_writes_status_not_result(self):
        def rounds(i):
            raise creds.CredentialError("nothing stored")
        self.run_loop(rounds, 1)
        st = self.store.read("cctv-recording-status.json")
        self.assertEqual((st["ok"], st["error"]), (False, "NVR password not stored: run netmon set-password nvr"))
        self.assertIsNone(self.store.read(RESULT_FILE))
        self.log.exception.assert_not_called()

    def test_old_devices_are_tried_again_soon_not_after_an_hour(self):
        published, stop, seen = [], threading.Event(), []

        def rnd(cfg, store, now, paused=None, progress=None):
            seen.append(1)
            if len(seen) == 1:
                raise OldDevices("waits")
            stop.set()
        poller = svc.RecordingPoller(self.cfg, self.store, round=rnd, first_delay_s=0.01, interval_s=3600,
                                     publish=lambda: published.append(1))
        t = threading.Thread(target=poller.loop, args=(stop,), daemon=True)
        t.start()
        t.join(5)
        self.assertEqual((len(seen), len(published)), (2, 2), "publish runs the camera check it waits for")
        self.log.exception.assert_not_called()

    def test_error_truncated(self):
        self.run_loop(lambda i: (_ for _ in ()).throw(ValueError("x" * 500)), 1)
        self.assertEqual(len(self.store.read("cctv-recording-status.json")["error"]), 300)

    def test_request_starts_a_round_now_and_publishes_it(self):
        entered, gate, published = threading.Event(), threading.Event(), threading.Event()

        def rnd(cfg, store, now, paused=None, progress=None):
            progress(3, 12)
            entered.set()
            gate.wait(5)
        stop = threading.Event()
        poller = svc.RecordingPoller(self.cfg, self.store, round=rnd, first_delay_s=60, interval_s=3600,
                                     publish=published.set)
        self.assertEqual(poller.state(), {"running": False, "startedAt": None, "by": "", "progress": None, "error": None})
        self.assertTrue(poller.request("guard@somaiya.edu"))
        self.assertFalse(poller.request("other@somaiya.edu"), "asked for already, not started yet")
        t = threading.Thread(target=poller.loop, args=(stop,), daemon=True)
        t.start()
        self.assertTrue(entered.wait(5), "does not wait for the first delay or the hour")
        st = poller.state()
        self.assertEqual((st["running"], st["by"]), (True, "guard@somaiya.edu"))
        self.assertTrue(st["startedAt"].endswith("Z"))
        self.assertEqual(st["progress"], {"step": "nvrs", "done": 3, "total": 12})
        self.assertFalse(poller.request("other@somaiya.edu"), "one round at a time")
        self.assertFalse(published.is_set())
        stop.set()
        gate.set()
        self.assertTrue(published.wait(5), "the page gets the results without waiting for the next ping round")
        t.join(5)
        self.assertFalse(t.is_alive())
        self.assertFalse(poller.running())
        self.assertEqual((poller.state()["running"], poller.state()["progress"]), (False, None))

    def test_every_round_is_published_and_a_publish_error_is_survived(self):
        calls = []

        def publish():
            calls.append(poller.state())
            raise RuntimeError("boom")
        poller = svc.RecordingPoller(self.cfg, self.store, round=lambda *a, **k: None, publish=publish)
        poller.run_one()
        self.assertEqual([(c["running"], c["progress"]["step"], c["by"]) for c in calls], [(True, "publishing", "")],
                         "still shown as running until the page has the results")
        poller.request("guard@somaiya.edu")
        poller.run_one()
        self.assertEqual([c["by"] for c in calls], ["", "guard@somaiya.edu"])
        self.log.exception.assert_called()
        self.assertFalse(poller.running())

    def test_defaults_and_start(self):
        poller = svc.RecordingPoller(self.cfg, self.store)
        self.assertEqual((poller.first_delay_s, poller.interval_s), (60, 3600))
        with mock.patch.object(svc.threading, "Thread") as th:
            poller.start()
        th.assert_called_once()
        self.assertEqual((th.call_args.kwargs["name"], th.call_args.kwargs["daemon"]), ("cctv-recording", True))
        th.return_value.start.assert_called_once()
