"""Which switches `netmon ntp-set` covers. Invented devices only."""
import copy
import unittest

from netmon import config
from netmon.ntpselect import select, switch_type, why_not

NTP = {"servers": ["10.9.0.25", "10.9.0.26"], "wait_institutes": ["WAIT"]}


def dev(**kw):
    d = {"ip": "10.0.0.1", "hostname": "asw-1", "institute": "INST-A", "role": "access", "platform": "cisco_s300",
         "model": "CBS350-24P-4G", "version": "3.5.0.26", "status": "ok", "credentialSet": "set2",
         "clock": {"ntp": "default-only", "offsetSec": 5, "servers": [{"host": "pool.ntp.org", "default": True}]}}
    d.update(kw)
    return d


def clock(ntp, offset, *hosts):
    return {"ntp": ntp, "offsetSec": offset, "servers": [{"host": h, "default": False} for h in hosts]}


class Types(unittest.TestCase):
    def test_types(self):
        for model, version, want in [
                ("CBS350-24P-4G", "3.5.0.26", "CBS350 3.5"), ("C1300-48P-4X", "4.1.3.36", "C1300 4.1"),
                ("SG300-28", "1.4.11.5", "SG300 1.4"), ("28-Port", "1.2.7.76", "SG300 1.2"),
                ("52-Port", "1.3.0.62", "SG300 1.3"), ("SG350X-24", "2.5.5.47", "SG350X 2.5"),
                ("SG500X-24", "1.4.8.6", "SG500X 1.4"), ("C9200L-24T-4X", "17.9.4a", "C9200L 17.9"),
                ("C1000-24FP-4X-L", "15.2(7)E12", "C1000 15.2"), ("C9300L-24T-4X", "17.9.5", None),
                ("", "3.5.0.26", None), ("CBS350-24P-4G", "", None), (None, None, None)]:
            with self.subTest(model=model, version=version):
                self.assertEqual(switch_type(model, version), want)


class WhyNot(unittest.TestCase):
    def test_qualifies(self):
        for name, d in [("default servers", dev()), ("none", dev(clock=clock("not-configured", -9))),
                        ("another server", dev(clock=clock("synced", 886, "10.1.0.1"))),
                        ("backup only", dev(clock=clock("synced", 1, "10.9.0.26")))]:
            with self.subTest(name):
                self.assertEqual(why_not(d, NTP), "")

    def test_reasons(self):
        for d, want in [
                (dev(clock=clock("not-synced", 1, "10.9.0.26", "10.9.0.25")), "10.9.0.25 is already set"),
                (dev(role="distribution"), "Not an access switch (distribution)"),
                (dev(institute="Wait"), "Wait is on the wait list"),
                (dev(model="C9300L-24T-4X"), "Model or firmware not supported: C9300L-24T-4X 3.5.0.26"),
                (dev(status="failed"), "The dashboard could not log in at the last read"),
                (dev(clock=None), "The last read has no NTP data"),
                (dev(clock=clock("unknown", None)), "The NTP state could not be read")]:
            with self.subTest(want):
                self.assertEqual(why_not(d, NTP), want)

    def test_the_login_problem_is_named_before_the_role(self):
        self.assertEqual(why_not(dev(status="down", role="unknown"), NTP), "The dashboard could not log in at the last read")


class Select(unittest.TestCase):
    def setUp(self):
        self.a, self.b, self.c = dev(), dev(ip="10.0.0.2", institute="INST-B"), dev(ip="10.0.0.3", role="core")
        self.all = [self.a, self.b, self.c]

    def test_every(self):
        self.assertEqual(select(self.all, NTP, every=True), ([self.a, self.b], []))

    def test_institute_in_any_case(self):
        self.assertEqual(select(self.all, NTP, institutes=["inst-b"]), ([self.b], []))

    def test_named_ips_that_do_not_qualify_are_reported(self):
        chosen, left = select(self.all, NTP, ips=["10.0.0.1", "10.0.0.3", "10.0.0.99"])
        self.assertEqual(chosen, [self.a])
        self.assertEqual([(d["ip"], why) for d, why in left],
                         [("10.0.0.3", "Not an access switch (core)"), ("10.0.0.99", "Not a switch on the dashboard")])

    def test_by_other_ip_and_duplicates(self):
        a = dev(ips=["10.0.0.1", "10.0.5.1"])
        self.assertEqual(select([a], NTP, ips=["10.0.5.1", "10.0.0.1"]), ([a], []))

    def test_pilot_takes_the_rightest_clock_of_each_type(self):
        far, unknown = dev(ip="10.0.0.2"), dev(ip="10.0.0.4")
        far["clock"] = dict(far["clock"], offsetSec=-90000)
        unknown["clock"] = dict(unknown["clock"], offsetSec=None)
        sg = dev(ip="10.0.0.3", model="SG300-28", version="1.4.11.5")
        self.assertEqual(select([unknown, far, self.a, sg], NTP, pilot=True), ([self.a, sg], []))

    def test_unknown_institute_is_an_error_that_lists_the_names(self):
        with self.assertRaisesRegex(ValueError, "INST-A"):
            select(self.all, NTP, institutes=["NOPE"])

    def test_rows_of_an_older_collector_do_not_crash(self):
        old = {"ip": "10.0.0.8", "status": "ok", "role": "access"}
        before = copy.deepcopy(old)
        self.assertEqual(select([old], NTP, every=True), ([], []))
        self.assertEqual(old, before)


class Config(unittest.TestCase):
    BASE = {"collector": {"switch_username": "u"}, "subnets": [{"cidr": "10.0.0.0/24"}]}

    def test_defaults_to_not_set_up(self):
        self.assertEqual(config.validate(self.BASE)["ntp"], {"servers": [], "wait_institutes": [], "enabled": False})

    def test_values(self):
        got = config.validate({**self.BASE, "ntp": {"servers": ["10.9.0.25"], "wait_institutes": [" WAIT "]}})["ntp"]
        self.assertEqual(got, {"servers": ["10.9.0.25"], "wait_institutes": ["WAIT"], "enabled": False})

    def test_mistakes_are_explained(self):
        for ntp, text in [({"servers": ["time.example"]}, "ntp.servers"), ({"servers": "10.9.0.25"}, "ntp.servers"),
                          ({"servers": ["10.9.0.25", "10.9.0.25"]}, "ntp.servers"),
                          ({"wait_institutes": "WAIT"}, "ntp.wait_institutes")]:
            with self.subTest(text=text, ntp=ntp), self.assertRaisesRegex(config.ConfigError, text):
                config.validate({**self.BASE, "ntp": ntp})


if __name__ == "__main__":
    unittest.main()
