"""Cameras on an NVR's own (PoE) ports: their addresses exist only inside that NVR, so several NVRs use the same ones
and the collector cannot ping them. Their status comes from the NVR. All names and addresses are invented; 10.1.1.x is
Dahua's factory range for these ports."""
import tempfile
import unittest
from datetime import timedelta

from netmon import cctv_mail, cctv_recording, cctv_sheet, config
from netmon.cctv_nvr import NvrError
from netmon.cctv_recording_service import merge_recording
from netmon.store import Store
from tests.test_cctv_recording import (NOW, NVR_A, NVR_B, Nvr, RoundBase, cam, fa, ist, nvr, ok_files)
from tests.test_cctv_sheet import EMAIL_ROWS, TABS, make_cfg

P1, P2 = "10.1.1.65", "10.1.1.66"
LAB = [["Location", "Device Type", "IP"], ["Lab NVR", "NVR", "192.0.2.10"], ["Lab door", "CCTV Camera", P1],
       ["Lab hall", "CCTV Camera", P2], ["Lab door again", "CCTV Camera", P1]]
HALL = [["Location", "Device Type", "IP"], ["Hall NVR", "NVR", "192.0.2.11"], ["Hall gate", "CCTV Camera", P1],
        ["Hall roof", "CCTV Camera", "198.51.100.2"]]


def port_cam(ip, tab, row, status="unknown"):
    return dict(cam(ip, tab, row), key="%s@%s" % (ip, tab), behindNvr=True, status=status)


class Config(unittest.TestCase):
    def test_ranges(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(make_cfg(tmp)["cctv"]["nvr_port_ranges"], ["10.1.1.0/24"])
            with self.assertRaisesRegex(config.ConfigError, "nvr_port_ranges"):
                make_cfg(tmp, nvr_port_ranges=["10.1.1"])
            with self.assertRaisesRegex(config.ConfigError, "nvr_port_ranges"):
                make_cfg(tmp, nvr_port_ranges="10.1.1.0/24")


class PortRound(RoundBase):
    """NVR_A belongs to Hall, NVR_B to Lab; both have a camera on 10.1.1.65."""

    def setUp(self):
        super().setUp()
        self.devices = [nvr(NVR_A, "Hall", 2), port_cam(P1, "Hall", 3), nvr(NVR_B, "Lab", 2), port_cam(P1, "Lab", 3)]
        self.nvrs = {NVR_A: Nvr([(1, P1)]), NVR_B: Nvr([(4, P1)])}

    def port(self, r, tab, ip=P1):
        return r["cameras"]["%s@%s" % (ip, tab)]

    def test_each_camera_is_judged_on_its_own_entitys_nvr(self):
        self.nvrs[NVR_B].files[4] = []
        r = self.run_round()
        hall, lab = self.port(r, "Hall"), self.port(r, "Lab")
        self.assertEqual((hall["nvr"], hall["channel"], hall["verdict"], hall["port"]["status"]), (NVR_A, 1, "ok", "up"))
        self.assertEqual((lab["nvr"], lab["channel"], lab["verdict"], lab["port"]["status"]),
                         (NVR_B, 4, "not-recording", "down"))
        self.assertEqual((r["recordedTwice"], r["notInSheet"], r["notOnNvr"]), ([], [], []))

    def test_camera_that_stopped_hours_ago_is_down(self):
        self.nvrs[NVR_A].files[1] = [fa(NOW - timedelta(hours=24), NOW - timedelta(hours=3))]
        port = self.port(self.run_round(), "Hall")["port"]
        self.assertEqual(port["status"], "down")
        self.assertIn(NVR_A, port["text"])

    def test_slow_nvr_clock_does_not_make_a_camera_down(self):
        self.cfg["cctv"]["recording_gap_minutes"] = 10
        self.nvrs[NVR_A].files[1] = [fa(NOW - timedelta(hours=24), NOW - timedelta(minutes=22))]
        make = self.factory

        def slow(now):
            def client(host):
                c = make(now)(host)
                c.clock = lambda: now - timedelta(minutes=22)
                return c
            return client
        self.factory = slow
        self.assertEqual(self.port(self.run_round(), "Hall")["port"]["status"], "up")

    def test_outside_recording_hours_is_unknown(self):
        self.hours = {"Hall": {"days": [0, 1, 2, 3, 4, 5], "start": "08:00", "end": "10:00"}}
        self.nvrs[NVR_A].files[1] = [fa(ist(7, 8, 0), ist(7, 10, 0))]
        self.assertEqual(self.port(self.run_round(), "Hall")["port"]["status"], "unknown")

    def test_nvr_that_cannot_be_checked_is_unknown(self):
        self.nvrs[NVR_A].files[1] = NvrError("search failed")
        port = self.port(self.run_round(), "Hall")["port"]
        self.assertEqual(port["status"], "unknown")
        self.assertIn("could not be checked", port["text"])

    def test_camera_not_on_its_nvr_is_unknown_and_listed(self):
        self.devices.insert(2, port_cam(P2, "Hall", 4))
        self.nvrs[NVR_B].channels.append((5, P2))          # another entity's NVR has that address: not this camera
        r = self.run_round()
        self.assertEqual(self.port(r, "Hall", P2)["port"]["status"], "unknown")
        self.assertEqual([(x["tab"], x["ip"]) for x in r["notOnNvr"]], [("Hall", P2)])
        self.assertEqual([(x["tab"], x["ip"]) for x in r["notInSheet"]], [("Lab", P2)])

    def test_same_address_on_two_nvrs_of_the_entity_is_unknown(self):
        self.devices[2]["tab"] = "Hall"
        self.assertEqual(self.port(self.run_round(), "Hall")["port"]["status"], "unknown")

    def test_two_channels_of_one_nvr_are_recorded_twice(self):
        self.nvrs[NVR_A].channels.append((7, P1))
        r = self.run_round()
        self.assertEqual([(x["tab"], x["places"]) for x in r["recordedTwice"]], [("Hall", [[NVR_A, 1], [NVR_A, 7]])])


class PortSheet(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.cfg = make_cfg(self.tmp.name, recording_check=True)
        self.store = Store(self.tmp.name)
        self.pinged, self.down = [], set()

    def result(self, status, at=NOW, tab="Lab"):
        key = "%s@%s" % (P1, tab)
        self.store.write({"generatedAt": cctv_recording._iso(at), "nvrs": {}, "cameras": {key: {
            "verdict": "ok", "nvr": "192.0.2.10", "nvrName": "Lab NVR", "channel": 1, "stale": False,
            "port": {"status": status, "text": "said by the NVR"}}}}, cctv_recording.RESULT_FILE)

    def collect(self, now=NOW):
        def probe(ip):
            self.pinged.append(ip)
            return None if ip in self.down else 3
        snap = cctv_sheet.collect_sheet(self.cfg, self.store, now=now, reader=lambda tabs: {"Lab": LAB, "Hall": HALL},
                                        probe=probe, email_reader=lambda: EMAIL_ROWS, lister=lambda: TABS)
        merge_recording(snap, self.store.read(cctv_recording.RESULT_FILE), self.cfg["cctv"], now)
        return snap

    def lab(self, snap):
        return next(d for d in snap["devices"] if d["key"] == P1 + "@Lab")

    def test_same_address_in_two_entities_is_two_cameras(self):
        snap = self.collect()
        self.assertEqual(sorted(d["key"] for d in snap["devices"] if d["ip"] == P1), [P1 + "@Hall", P1 + "@Lab"])
        self.assertEqual([p["row"] for p in snap["sheetProblems"] if "duplicate" in p["issue"]], [5],
                         "twice in one tab is still a sheet problem")
        self.assertEqual(snap["summary"]["cameras"]["total"], 4)
        self.assertEqual(snap["summary"]["sharedCameras"], 0)

    def test_never_pinged(self):
        self.collect()
        self.assertEqual(set(self.pinged), {"192.0.2.10", "192.0.2.11", "198.51.100.2"})

    def test_status_comes_from_the_nvr(self):
        self.result("up")
        snap = self.collect()
        d = self.lab(snap)
        self.assertEqual((d["status"], d["statusText"], d["downSince"], d["escalated"]), ("up", "said by the NVR", None, False))
        self.assertEqual((d["recording"]["verdict"], d["nvrChannel"]), ("ok", 1))
        other = next(x for x in snap["devices"] if x["key"] == P1 + "@Hall")
        self.assertEqual((other["status"], other["recording"]["verdict"]), ("unknown", "not-checked"))

    def test_down_history_survives_an_unknown_round(self):
        self.result("down")
        first = self.lab(self.collect())
        self.result("unknown", NOW + timedelta(hours=1))
        self.assertIsNone(self.lab(self.collect(NOW + timedelta(hours=1)))["downSince"])
        self.result("down", NOW + timedelta(hours=49))
        d = self.lab(self.collect(NOW + timedelta(hours=49)))
        self.assertEqual((d["downSince"], d["escalated"]), (first["downSince"], True))

    def test_old_recording_result_is_unknown(self):
        self.result("up")
        self.assertEqual(self.lab(self.collect(NOW + timedelta(hours=4)))["status"], "unknown")

    def test_nvr_down_now_is_unknown(self):
        self.result("up")
        self.down = {"192.0.2.10"}
        self.assertEqual(self.lab(self.collect())["status"], "unknown")

    def test_recording_check_off_is_unknown(self):
        self.result("up")
        self.cfg["cctv"]["recording_check"] = False
        self.assertEqual(self.lab(self.collect())["status"], "unknown")


class PortMail(unittest.TestCase):
    """Unknown is not news: no "went down", no "came back"."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.cfg = make_cfg(self.tmp.name, email_team=["team@somaiya.edu"])
        self.store = Store(self.tmp.name)

    def round(self, status, minutes):
        now = NOW + timedelta(minutes=minutes)
        d = dict(port_cam(P1, "Lab", 3, status), institute="Lab", escalated=False, failedChecks=0, serial="",
                 downSince=cctv_recording._iso(now) if status == "down" else None, downHours=0 if status == "down" else None)
        cctv_mail.process(self.cfg, self.store, {"devices": [d], "sheetProblems": []}, now=now, send=lambda *a, **k: None)
        return [c["type"] for c in self.store.read(*cctv_mail.STATE_FILE)["changes"].get("Lab", [])]

    def test_unknown_between_down_rounds(self):
        self.assertEqual(self.round("up", 0), [])
        self.assertEqual(self.round("unknown", 5), [])
        self.assertEqual(self.round("down", 10), ["down"])
        self.assertEqual(self.round("unknown", 15), ["down"])
        self.assertEqual(self.round("down", 20), ["down"])
        self.assertEqual(self.round("up", 25), ["down", "up"])

    def test_first_seen_unknown_then_down_is_an_existing_outage(self):
        self.round("unknown", 0)
        self.assertEqual(self.round("down", 5), [])


if __name__ == "__main__":
    unittest.main()
