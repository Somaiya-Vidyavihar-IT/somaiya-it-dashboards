"""ntpcmd: the exact lines for `netmon ntp-set` and their undo. Layouts follow the procedure; names and addresses are invented (10.x)."""
import re
import unittest

from netmon import ntpcmd

A, B = "10.9.0.25", "10.9.0.26"
SERVERS = [A, B]
OLD = "10.1.1.1"

SG1_SET = ["clock source sntp", "sntp unicast client enable", "sntp unicast client poll",
           f"sntp server {A} poll", f"sntp server {B} poll", "clock timezone IST +5 minutes 30"]
SG2_SET = ["clock source sntp", "no sntp server", f"sntp server {A} poll", f"sntp server {B} poll",
           "sntp unicast client enable", "sntp unicast client poll", "no clock dhcp timezone", "clock timezone IST +5 minutes 30"]

# (name, platform, version, old time lines, aging, set, undo, save)
CASES = [
    ("SG300 1.3, nothing set", "cisco_s300", "1.3.7.18", [],
     ["passwords aging 0"], SG1_SET,
     [f"no sntp server {A}", f"no sntp server {B}", "no sntp unicast client poll", "no sntp unicast client enable",
      "no clock source sntp", "no clock timezone"],
     ["write memory"]),
    ("SG300 1.4, old server", "cisco_s300", "1.4.8.6",
     ["clock source browser", "sntp unicast client enable", f"sntp server {OLD} poll", 'clock timezone " " +5 minutes 30', "passwords aging 0"],
     ["passwords aging 0"], [f"no sntp server {OLD}"] + SG1_SET,
     [f"no sntp server {A}", f"no sntp server {B}", f"sntp server {OLD} poll", "no sntp unicast client poll",
      "clock source browser", 'clock timezone " " +5 minutes 30'],
     ["write memory"]),
    ("SG350 2.5", "cisco_s300", "2.5.9.16", ["clock source browser", "clock timezone IST 5 minutes 30"],
     ["passwords aging 0"], SG2_SET,
     ["no sntp server", "sntp server default", "no sntp unicast client poll", "no sntp unicast client enable",
      "clock source browser", "clock timezone IST 5 minutes 30"],
     ["write memory"]),
    ("CBS350 3.5, own server", "cisco_s300", "3.5.4.05",
     ["passwords aging 0", f"sntp server {OLD}", "sntp unicast client enable", "sntp unicast client poll",
      "clock source sntp", "clock timezone IST 5 minutes 30"],
     ["passwords aging 0"], SG2_SET,
     ["no sntp server", f"sntp server {OLD}", "clock timezone IST 5 minutes 30"],
     ["write memory"]),
    ("C1300 4.1", "cisco_s300", "4.1.3.36", ["passwords aging 0", "clock dhcp timezone"],
     ["passwords aging 0"], SG2_SET,
     ["no sntp server", "sntp server default", "no sntp unicast client poll", "no sntp unicast client enable",
      "no clock source sntp", "no clock timezone", "clock dhcp timezone"],
     ["write memory"]),
    ("C1000", "cisco_ios", "15.2(7)E4", [f"ntp server {OLD}", "clock timezone ist 5 30"],
     [], [f"no ntp server {OLD}", f"ntp server {A}", f"ntp server {B}", "clock timezone IST 5 30"],
     [f"no ntp server {A}", f"no ntp server {B}", f"ntp server {OLD}", "clock timezone ist 5 30"],
     ["copy running-config startup-config"]),
    ("C9200L", "cisco_ios", "17.9.4", [],
     [], [f"ntp server {A}", f"ntp server {B}", "clock timezone IST 5 30"],
     [f"no ntp server {A}", f"no ntp server {B}", "no clock timezone"],
     ["copy running-config startup-config"]),
]


def apply(config, commands):
    """Test-only model of how these lines change the time part of a configuration."""
    cfg = list(config)
    for cmd in commands:
        neg = cmd.startswith("no ")
        body = cmd[3:] if neg else cmd
        words = body.split()
        if body == "passwords aging 0":
            cfg = [c for c in cfg if not c.startswith("passwords aging")] + [body]
        elif words[:2] in (["sntp", "server"], ["ntp", "server"]):
            kind = words[0]
            if len(words) == 2 or words[2] == "default":          # all servers; "default" puts factory ones back (not in the config text)
                assert neg or words[2:] == ["default"]
                cfg = [c for c in cfg if not c.startswith(f"{kind} server ")]
            else:
                cfg = [c for c in cfg if not c.startswith(f"{kind} server {words[2]}")]
                cfg = cfg if neg else cfg + [body]
        elif words[:3] == ["sntp", "unicast", "client"] and words[3:] in (["enable"], ["poll"]):
            cfg = [c for c in cfg if c != body] + ([] if neg else [body])
        elif words[:2] == ["clock", "source"]:
            cfg = [c for c in cfg if not c.startswith("clock source")] + ([] if neg else [body])
        elif words[:3] == ["clock", "dhcp", "timezone"]:
            cfg = [c for c in cfg if not c.startswith("clock dhcp timezone")] + ([] if neg else [body])
        elif words[:2] == ["clock", "timezone"]:
            assert not neg or len(words) == 2
            cfg = [c for c in cfg if not c.startswith("clock timezone")] + ([] if neg else [body])
        else:
            raise AssertionError(f"line not understood by the model: {cmd!r}")
    return cfg


def timeonly(cfg):
    return sorted(c for c in cfg if not c.startswith("passwords aging"))


class ExactListsTest(unittest.TestCase):
    def test_each_type(self):
        for name, platform, version, old, aging, set_, undo, save in CASES:
            with self.subTest(name):
                p = ntpcmd.plan(platform, version, old, SERVERS)
                self.assertEqual(p.aging, aging)
                self.assertEqual(p.set, set_)
                self.assertEqual(p.undo, undo)
                self.assertEqual(p.save, save)

    def test_undo_never_has_aging(self):
        for name, platform, version, old, *_ in CASES:
            p = ntpcmd.plan(platform, version, old, SERVERS)
            self.assertFalse([x for x in p.undo + p.set if "passwords" in x], name)

    def test_round_trip(self):
        for name, platform, version, old, *_ in CASES:
            with self.subTest(name):
                p = ntpcmd.plan(platform, version, old, SERVERS)
                after_set = apply(old, p.aging + p.set)
                self.assertNotEqual(timeonly(after_set), timeonly(old))
                after_undo = apply(after_set, p.undo)
                self.assertEqual(timeonly(after_undo), timeonly(old))
                self.assertEqual([c for c in after_undo if " server " in c], [c for c in old if " server " in c])

    def test_round_trip_when_our_server_was_already_there(self):
        for platform, version, old in [("cisco_s300", "1.4.8.6", [f"sntp server {A} poll", "sntp server 10.1.1.1 poll"]),
                                       ("cisco_s300", "3.5.4.05", [f"sntp server {A}", "clock source browser"]),
                                       ("cisco_ios", "17.9.4", [f"ntp server {B} prefer", f"ntp server {OLD}"])]:
            with self.subTest(old):
                p = ntpcmd.plan(platform, version, old, SERVERS)
                self.assertEqual(timeonly(apply(apply(old, p.aging + p.set), p.undo)), timeonly(old))

    def test_servers_come_from_the_argument(self):
        p = ntpcmd.plan("cisco_ios", "17.9.4", [], ["10.7.7.7", "ntp.example.org"])
        self.assertEqual(p.set[:2], ["ntp server 10.7.7.7", "ntp server ntp.example.org"])

    def test_two_old_servers_and_repeated_one(self):
        p = ntpcmd.plan("cisco_ios", "17.9.4", [f"ntp server {OLD}", "ntp server 10.1.1.2"], SERVERS)
        self.assertEqual(p.set[:2], [f"no ntp server {OLD}", "no ntp server 10.1.1.2"])
        self.assertEqual(p.undo[2:4], [f"ntp server {OLD}", "ntp server 10.1.1.2"])

    def test_inputs_not_changed(self):
        old, servers = ["clock source browser"], [A, B]
        ntpcmd.plan("cisco_s300", "2.5.9.16", old, servers)
        self.assertEqual((old, servers), (["clock source browser"], [A, B]))


class StopTest(unittest.TestCase):
    def test_old_server_must_be_address_or_host_name(self):
        for bad in ["10.1.1.1;reload", "1.2.3.999", "bad_host", "-x.example.com", "a b", "x" * 254, "", "fe80::1", "10.1.1.1/", "ntp..example"]:
            with self.subTest(bad):
                with self.assertRaises(ValueError):
                    ntpcmd.plan("cisco_ios", "17.9.4", [f"ntp server {bad}"], SERVERS)
                with self.assertRaises(ValueError):
                    ntpcmd.plan("cisco_s300", "2.5.9.16", [f"sntp server {bad}"], SERVERS)

    def test_old_server_host_names_pass(self):
        for good in ["ntp.example.com", "time-1.example.com", "a", "255.255.255.255", "x" * 63 + "." + "y" * 63]:
            self.assertEqual(ntpcmd.plan("cisco_ios", "17.9.4", [f"ntp server {good}"], SERVERS).set[0], f"no ntp server {good}")

    def test_bad_servers_argument(self):
        for bad in [[], ["10.9.0.25;x"], [A, A], ["a b"], "10.9.0.25"]:
            with self.subTest(bad):
                with self.assertRaises(ValueError):
                    ntpcmd.plan("cisco_ios", "17.9.4", [], bad)

    def test_odd_characters(self):
        for old in [["clock timezone IST 5 30\n"], ["ntp server 10.1.1.1\r"], ["clock source br\u00f6wser"], ["ntp server 10.1.1.1\x00"],
                    [" clock timezone IST 5 30"], ["clock timezone IST 5 30 "], ["clock timezone IST 5 30\treload"]]:
            with self.subTest(old):
                with self.assertRaises(ValueError):
                    ntpcmd.plan("cisco_ios", "17.9.4", old, SERVERS)
                with self.assertRaises(ValueError):
                    ntpcmd.plan("cisco_s300", "2.5.9.16", old, SERVERS)

    def test_unknown_version_or_platform(self):
        for version in ["5.0.1", "0.9", "", None, "abc", "6.1.2.3"]:
            with self.subTest(version):
                with self.assertRaises(ValueError):
                    ntpcmd.plan("cisco_s300", version, [], SERVERS)
        with self.assertRaises(ValueError):
            ntpcmd.plan("cisco_ios", "", [], SERVERS)
        with self.assertRaises(ValueError):
            ntpcmd.plan("juniper", "1.4.8.6", [], SERVERS)

    def test_old_lines_this_module_does_not_know(self):
        for platform, version, line in [("cisco_ios", "17.9.4", "ntp master 4"), ("cisco_ios", "17.9.4", "ntp server 10.1.1.1 key 1"),
                                        ("cisco_ios", "17.9.4", "sntp server 10.1.1.1"), ("cisco_ios", "17.9.4", "no ntp"),
                                        ("cisco_ios", "17.9.4", "clock summer-time X recurring"),
                                        ("cisco_s300", "1.4.8.6", "sntp server 10.1.1.1 poll key 1"), ("cisco_s300", "1.4.8.6", "clock dhcp timezone"),
                                        ("cisco_s300", "2.5.9.16", "sntp broadcast client enable"), ("cisco_s300", "2.5.9.16", "no sntp unicast client enable"),
                                        ("cisco_s300", "2.5.9.16", "ntp server 10.1.1.1"), ("cisco_s300", "2.5.9.16", "passwords aging"),
                                        ("cisco_s300", "2.5.9.16", "clock timezone IST 5 30 reload")]:
            with self.subTest(line):
                with self.assertRaises(ValueError):
                    ntpcmd.plan(platform, version, [line], SERVERS)

    def test_a_line_twice_that_a_switch_cannot_hold(self):
        with self.assertRaises(ValueError):
            ntpcmd.plan("cisco_ios", "17.9.4", ["clock timezone IST 5 30", "clock timezone IST 5 0"], SERVERS)
        with self.assertRaises(ValueError):
            ntpcmd.plan("cisco_s300", "2.5.9.16", ["clock source browser", "clock source sntp"], SERVERS)


class AllowedTest(unittest.TestCase):
    def test_everything_the_plan_produces_is_allowed(self):
        for name, platform, version, old, *_ in CASES:
            p = ntpcmd.plan(platform, version, old, SERVERS)
            hosts = [x.split()[2] for x in old if re.match(r"s?ntp server ", x)]
            for line in p.aging + p.set + p.undo + p.save:
                self.assertTrue(ntpcmd.allowed(line, SERVERS, hosts), f"{name}: {line}")

    def test_refused(self):
        for line in ["reload", "no ntp", "no sntp", "ntp", "", " ", "write", "erase startup-config", "configure terminal", "end",
                     "passwords aging 180", "passwords aging 0 ", "passwords aging 00", "no passwords aging 0",
                     f"ntp server {A} ", f" ntp server {A}", f"ntp server {A}\nreload", f"ntp server {A}\r\nreload", f"ntp server {A}; reload",
                     f"ntp server {A} reload", f"ntp server {A}\n", "no ntp server 10.9.0.99", "ntp server 10.9.0.99", "sntp server 10.9.0.99 poll",
                     f"sntp server {A}", f"sntp server {A} poll extra", f"NTP SERVER {A}", "write memory\n", "write memory\nreload",
                     "clock timezone IST +5 minutes 30 reload", "clock timezone", "no clock timezone IST", "clock source sntp ", "clock set 10:00:00 1 jan 2020",
                     "no sntp server 10.9.0.99", "no sntp server\n", "sntp server default\n", "copy running-config startup-config\n",
                     "copy running-config tftp:", "clock timezone IST 5 30\u200b", "ntp server\u00a0" + A]:
            with self.subTest(repr(line)):
                self.assertFalse(ntpcmd.allowed(line, SERVERS, []))

    def test_old_hosts_only_when_given(self):
        for line in [f"no ntp server {OLD}", f"ntp server {OLD}", f"ntp server {OLD} prefer", f"no sntp server {OLD}", f"sntp server {OLD}", f"sntp server {OLD} poll"]:
            self.assertFalse(ntpcmd.allowed(line, SERVERS, []), line)
            self.assertTrue(ntpcmd.allowed(line, SERVERS, [OLD]), line)
            self.assertFalse(ntpcmd.allowed(line, SERVERS, ["10.1.1.2"]), line)

    def test_a_bad_old_host_allows_nothing(self):
        self.assertFalse(ntpcmd.allowed("no ntp server x;reload", SERVERS, ["x;reload"]))
        self.assertFalse(ntpcmd.allowed("ntp server a\nreload", SERVERS, ["a\nreload"]))

    def test_not_text(self):
        for line in [None, 5, b"reload", ["reload"]]:
            self.assertFalse(ntpcmd.allowed(line, SERVERS, []))


if __name__ == "__main__":
    unittest.main()
