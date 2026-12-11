import json
import os
import tempfile
import unittest
from datetime import datetime

from netmon import apsaver, config

IST = apsaver.IST


def load(*parts):
    with open(os.path.join(*parts), encoding="utf-8") as fh:
        return json.load(fh)


def at(day, hhmm):
    h, m = map(int, hhmm.split(":"))
    return datetime(2026, 12, day, h, m, tzinfo=IST)


def make_cfg(data_dir, **saver):
    sv = {"enabled": True, "ap_subnets": ["192.0.2.0/24"]}
    sv.update(saver)
    return config.validate({"collector": {"switch_username": "u", "data_dir": data_dir},
                            "subnets": [{"cidr": "192.0.2.0/24"}], "ap_saver": sv})


SNAPSHOT = {"aps": [
    {"name": "AP-A", "ip": "192.0.2.10", "model": "505", "wlc": "198.51.100.3", "switch": "SW1",
     "switchIp": "192.0.2.2", "port": "Gi1/0/19", "poeW": 6.0},
    {"name": "AP-B", "ip": "192.0.2.11", "model": "505", "wlc": "198.51.100.3", "switch": "SW1",
     "switchIp": "192.0.2.2", "port": "Gi1/0/20", "poeW": None},
    {"name": "AP-OLD", "ip": "192.0.2.12", "model": "503H", "wlc": "", "switch": "", "switchIp": "", "port": ""},
    {"name": "OTHER", "ip": "203.0.113.5", "model": "515", "wlc": "198.51.100.3", "poeW": 12.0},
]}


class Config(unittest.TestCase):
    def test_off_by_default_and_only_log_mode(self):
        cfg = config.validate({"collector": {"switch_username": "u"}, "subnets": [{"cidr": "192.0.2.0/24"}]})
        self.assertFalse(cfg["ap_saver"]["enabled"])
        self.assertEqual((cfg["ap_saver"]["start"], cfg["ap_saver"]["end"], cfg["ap_saver"]["zero_checks"]),
                         ("19:30", "06:00", 3))
        bad = [{"mode": "live"}, {"start": "7:30pm"}, {"end": "24:00"}, {"start": "06:00", "end": "06:00"},
               {"zero_checks": 0}, {"zero_checks": True}, {"ap_subnets": ["nope"]}, {"enabled": "yes"},
               {"enabled": True, "ap_subnets": []}]
        for raw in bad:
            with self.assertRaises(config.ConfigError, msg=raw):
                config.validate_ap_saver(raw)


class Window(unittest.TestCase):
    def test_overnight_window_and_night_date(self):
        s, e = "19:30", "06:00"
        self.assertFalse(apsaver.in_window(at(4, "19:29"), s, e))
        self.assertTrue(apsaver.in_window(at(4, "19:30"), s, e))
        self.assertTrue(apsaver.in_window(at(5, "05:59"), s, e))
        self.assertFalse(apsaver.in_window(at(5, "06:00"), s, e))
        self.assertEqual(apsaver.night_of(at(4, "23:50"), s, e), "2026-12-04")
        self.assertEqual(apsaver.night_of(at(5, "02:10"), s, e), "2026-12-04")
        self.assertEqual(apsaver.night_end("2026-12-04", s, e), at(5, "06:00"))


class Logic(unittest.TestCase):
    def setUp(self):
        self.aps = apsaver.pilot_aps(SNAPSHOT, config.validate_ap_saver(
            {"enabled": True, "ap_subnets": ["192.0.2.0/24"]})["ap_nets"])

    def test_pilot_aps_skip_entries_without_a_wlc_and_other_subnets(self):
        self.assertEqual([a["name"] for a in self.aps], ["AP-A", "AP-B"])
        self.assertEqual(self.aps[1]["watts"], 6.0)  # no reading: the model's average
        self.assertFalse(self.aps[1]["wattsMeasured"])

    def test_off_after_three_zero_checks_and_unread_is_never_zero(self):
        st = {"night": "2026-12-04", "aps": {}}
        apsaver.step(st, self.aps, {"AP-A": 0, "AP-B": 2}, at(4, "19:30"), 3)
        apsaver.step(st, self.aps, {"AP-A": 0}, at(4, "19:40"), 3)          # AP-B not read
        self.assertEqual(st["aps"]["AP-B"]["zeroChecks"], 0)
        ev = apsaver.step(st, self.aps, {"AP-A": 0, "AP-B": 0}, at(4, "19:50"), 3)
        self.assertTrue(st["aps"]["AP-A"]["off"])
        self.assertEqual(st["aps"]["AP-A"]["offAt"], "2026-12-04T19:50+05:30")
        self.assertIn("WOULD TURN OFF AP-A (SW1 192.0.2.2 port Gi1/0/19) after 3 checks with 0 clients", ev)
        self.assertFalse(st["aps"]["AP-B"]["off"])
        apsaver.step(st, self.aps, {"AP-A": 4, "AP-B": 1}, at(4, "20:00"), 3)
        self.assertEqual(st["aps"]["AP-A"]["clientsWhileOff"], 4)
        self.assertEqual(st["aps"]["AP-B"]["zeroChecks"], 0)

    def test_close_night_counts_minutes_to_the_end_and_energy(self):
        st = {"night": "2026-12-04", "aps": {"AP-A": {"off": True, "offAt": "2026-12-04T19:50+05:30", "watts": 6.0,
                                                      "switch": "SW1", "switchIp": "192.0.2.2", "port": "Gi1/0/19"}}}
        summary, ev = apsaver.close_night(st, {"start": "19:30", "end": "06:00"})
        row = summary["rows"][0]
        self.assertEqual(row["minutesOff"], 610)
        self.assertEqual(row["wh"], 61.0)
        self.assertEqual(summary["apsOff"], 1)
        self.assertIn("WOULD TURN ON AP-A (SW1 192.0.2.2 port Gi1/0/19) at 06:00, off 10 h 10 min", ev)


class RunTask(unittest.TestCase):
    def test_a_night_end_to_end_without_any_switch_login(self):
        with tempfile.TemporaryDirectory() as d:
            cfg = make_cfg(d)
            with open(os.path.join(d, "latest.json"), "w", encoding="utf-8") as fh:
                json.dump(SNAPSHOT, fh)
            asked = []

            def reader(host):
                asked.append(host)
                return {"AP-A": 0, "AP-B": 3}

            self.assertEqual(apsaver.run(cfg, now=at(4, "19:00"), reader=reader), 0)
            self.assertEqual(asked, [])  # outside the window: nothing read
            for t in ("19:30", "19:40", "19:50", "20:00"):
                self.assertEqual(apsaver.run(cfg, now=at(4, t), reader=reader), 0)
            self.assertEqual(set(asked), {"198.51.100.3"})  # only the pilot APs' WLC
            st = load(d, "state", "ap-saver.json")
            self.assertTrue(st["aps"]["AP-A"]["off"])
            self.assertFalse(st["aps"]["AP-B"]["off"])
            self.assertEqual(apsaver.run(cfg, now=at(5, "06:00"), reader=reader), 0)
            hist = load(d, "ap-saver-history.json")
            self.assertEqual(hist[0]["night"], "2026-12-04")
            self.assertEqual(hist[0]["apsOff"], 1)
            self.assertEqual(load(d, "state", "ap-saver.json"), {})
            text = apsaver.report(cfg)
            self.assertIn("2026-12-04: 1 of 2 APs would be off", text)
            self.assertIn("AP-B", text)
            with open(os.path.join(d, "audit.log"), encoding="utf-8") as fh:
                audit = fh.read()
            self.assertIn("apsaver log-only WOULD TURN OFF AP-A", audit)
            self.assertIn("apsaver log-only WOULD TURN ON AP-A", audit)

    def test_a_failed_wlc_read_counts_nothing_and_returns_1(self):
        with tempfile.TemporaryDirectory() as d:
            cfg = make_cfg(d)
            with open(os.path.join(d, "latest.json"), "w", encoding="utf-8") as fh:
                json.dump(SNAPSHOT, fh)

            def reader(host):
                raise TimeoutError("no answer")

            for t in ("19:30", "19:40", "19:50"):
                self.assertEqual(apsaver.run(cfg, now=at(4, t), reader=reader), 1)
            st = load(d, "state", "ap-saver.json")
            self.assertFalse(st["aps"]["AP-A"]["off"])
            self.assertEqual(st["failedWlcs"], ["198.51.100.3"])

    def test_disabled_does_nothing(self):
        with tempfile.TemporaryDirectory() as d:
            cfg = make_cfg(d, enabled=False, ap_subnets=[])
            self.assertEqual(apsaver.run(cfg, now=at(4, "20:00"), reader=lambda h: self.fail("read")), 0)

    def test_module_never_talks_to_a_switch(self):
        with open(apsaver.__file__, encoding="utf-8") as fh:
            src = fh.read()
        self.assertEqual(apsaver.COMMAND, "show ap active")
        for word in ("send_config", "config_mode", "cisco_s300", "cisco_ios", "switch_sets"):
            self.assertNotIn(word, src)


if __name__ == "__main__":
    unittest.main()
