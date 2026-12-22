"""ntpcmd: the exact lines for `netmon ntp-set` and their undo. Layouts follow the procedure and the real samples; names and addresses are invented (10.x)."""
import unittest

from netmon import ntpcmd

A, B = "10.9.0.25", "10.9.0.26"
SERVERS = [A, B]
OLD = "10.1.1.1"
ZONE_IST = "clock timezone IST +5 minutes 30"
FACTORY = ["pool.ntp.org", "time-pnp.cisco.com", "time-a.timefreq.bldrdoc.gov", "time-b.timefreq.bldrdoc.gov", "time-c.timefreq.bldrdoc.gov"]
GONE = [f"no sntp server {h}" for h in FACTORY]  # what 2.x-4.x shows once its factory servers are removed (real CBS350, 18 Dec 2026)

SG1_SET = ["clock source sntp", "sntp unicast client enable", "sntp unicast client poll",
           f"sntp server {A} poll", f"sntp server {B} poll", ZONE_IST]
SG2_SET = ["clock source sntp", "no sntp server", f"sntp server {A} poll", f"sntp server {B} poll",
           "sntp unicast client enable", "sntp unicast client poll", "no clock dhcp timezone", ZONE_IST]
IOS_SET = [f"ntp server {A}", f"ntp server {B}", "clock timezone IST 5 30"]

# (name, platform, version, old time lines, aging, set, undo, save)
CASES = [
    ("SG300 1.3, nothing set", "cisco_s300", "1.3.7.18", [],
     ["passwords aging 0"], SG1_SET,
     [f"no sntp server {A}", f"no sntp server {B}", "no sntp unicast client poll", "no sntp unicast client enable",
      "no clock source sntp", "no clock timezone"],
     ["write memory"]),
    ("SG300 1.4, old server, clock source browser", "cisco_s300", "1.4.8.6",
     ["clock source browser", "sntp unicast client enable", f"sntp server {OLD} poll", 'clock timezone " " +5 minutes 30', "passwords aging 0"],
     ["passwords aging 0"], [f"no sntp server {OLD}"] + SG1_SET,
     [f"no sntp server {A}", f"no sntp server {B}", f"sntp server {OLD} poll", "no sntp unicast client poll",
      "no clock source sntp", 'clock timezone " " +5 minutes 30'],
     ["write memory"]),
    ("SG300 1.4, SNTP already on", "cisco_s300", "1.4.8.6",
     ["clock source sntp", f"sntp server {OLD} poll", "sntp unicast client enable", "sntp unicast client poll", 'clock timezone " " +5 minutes 30', "passwords aging 0"],
     ["passwords aging 0"], [f"no sntp server {OLD}"] + SG1_SET,
     [f"no sntp server {A}", f"no sntp server {B}", f"sntp server {OLD} poll", 'clock timezone " " +5 minutes 30'],
     ["write memory"]),
    ("SG350 2.5", "cisco_s300", "2.5.9.16", ["clock source browser", "clock timezone IST 5 minutes 30"],
     ["passwords aging 0"], SG2_SET,
     ["no sntp server", "sntp server default", "clock timezone IST 5 minutes 30"],
     ["write memory"]),
    ("CBS350 3.5, own server", "cisco_s300", "3.5.4.05",
     ["passwords aging 0", f"sntp server {OLD}", "clock source browser", "clock timezone IST 5 minutes 30"],
     ["passwords aging 0"], SG2_SET,
     ["no sntp server", "sntp server default", f"sntp server {OLD}", "clock timezone IST 5 minutes 30"],
     ["write memory"]),
    ("C1300 4.1", "cisco_s300", "4.1.3.36", ["passwords aging 0", "clock dhcp timezone"],
     ["passwords aging 0"], SG2_SET,
     ["no sntp server", "sntp server default", "no clock timezone", "clock dhcp timezone"],
     ["write memory"]),
    ("C1000", "cisco_ios", "15.2(7)E4", [f"ntp server {OLD}", "clock timezone ist 5 30", "ntp clock-period 36029", "ntp update-calendar"],
     [], [f"no ntp server {OLD}"] + IOS_SET,
     [f"no ntp server {A}", f"no ntp server {B}", f"ntp server {OLD}", "clock timezone ist 5 30"],
     ["copy running-config startup-config"]),
    ("C9200L", "cisco_ios", "17.9.4", [],
     [], IOS_SET,
     [f"no ntp server {A}", f"no ntp server {B}", "no clock timezone"],
     ["copy running-config startup-config"]),
]

# The time lines of the real samples (layout only, invented addresses): (name, platform, version, lines).
SAMPLES = [
    ("C1000 15.2", "cisco_ios", "15.2(7)E4", []),
    ("C9200L 17.18", "cisco_ios", "17.18.1", ["clock timezone IST 5 30"]),
    ("C9200L 17.9", "cisco_ios", "17.9.4", ["clock timezone ist 5 30"]),
    ("CBS350 3.0", "cisco_s300", "3.0.0.37", ["clock source browser", "clock timezone J 5 minutes 30", "passwords aging 0"]),
    ("CBS350 3.2", "cisco_s300", "3.2.1.5", []),
    ("CBS350 3.4", "cisco_s300", "3.4.0.10", ["clock source browser", "clock timezone IST 5 minutes 30", "passwords aging 0"]),
    ("CBS350 3.5", "cisco_s300", "3.5.4.05", ["clock source browser", "clock timezone IST 5 minutes 30", "passwords aging 0"]),
    ("C1300 4.1", "cisco_s300", "4.1.3.36", ["clock timezone IST +5 minutes 30", "clock source browser", "passwords aging 0"]),
    ("SG300 1.2", "cisco_s300", "1.2.9.44",
     ["clock source sntp", "clock timezone IST +5 minutes 30", "passwords aging 0", f"sntp server {OLD}", "sntp unicast client enable", "sntp unicast client poll"]),
    ("SG300 1.3", "cisco_s300", "1.3.7.18", []),
    ("SG300 1.4", "cisco_s300", "1.4.8.6",
     ["clock source sntp", 'clock timezone " " +5 minutes 30', "passwords aging 0", f"sntp server {OLD} poll", "sntp unicast client enable", "sntp unicast client poll"]),
    ("SG350 2.3", "cisco_s300", "2.3.5.63", []),
    ("SG350 2.4", "cisco_s300", "2.4.5.71", []),
    ("SG350 2.5", "cisco_s300", "2.5.9.16", []),
]


class Switch:
    """Test-only model of the time part of a switch. 1.x: SNTP is off unless a line says so. 2.x-4.x: clock source sntp and
    unicast client enable/poll are on and not shown, and the factory servers are hidden entries that only `sntp server default` brings back.
    A factory server that was removed is shown as `no sntp server <name>`."""

    def __init__(self, family, lines):
        self.family = family
        on = family == "sg2"
        self.servers, self.zone, self.dhcp, self.other = [], None, False, []
        self.src_sntp, self.browser, self.enable, self.poll = on, False, on, on
        self.factory = list(FACTORY) if on else []  # the ones still there
        for line in lines:
            if line.startswith("passwords aging"):
                continue
            if on and line in GONE:
                self.factory.remove(line.split()[3])
            elif " server " in line:
                self.servers.append(line)
            elif line == "clock source sntp":
                self.src_sntp = True
            elif line == "clock source browser":
                self.browser = True
            elif line == "sntp unicast client enable":
                self.enable = True
            elif line == "sntp unicast client poll":
                self.poll = True
            elif line == "clock dhcp timezone":
                self.dhcp = True
            elif line.startswith("clock timezone"):
                self.zone = line
            else:
                self.other.append(line)

    def host_lines(self, host):
        return [s for s in self.servers if s.split()[2] == host]  # whole word: 10.1.1.1 is not 10.1.1.10

    def run(self, commands):
        for cmd in commands:
            neg = cmd.startswith("no ")
            body = cmd[3:] if neg else cmd
            w = body.split()
            if body == "passwords aging 0":
                pass
            elif w[:2] in (["sntp", "server"], ["ntp", "server"]):
                if len(w) == 2:
                    assert neg
                    self.servers, self.factory = [], []
                elif w[2] == "default" and not neg and len(w) == 3:
                    assert self.family == "sg2"
                    self.factory = list(FACTORY)
                else:
                    if neg and w[2] in self.factory:
                        self.factory.remove(w[2])
                    self.servers = [s for s in self.servers if s not in self.host_lines(w[2])]
                    self.servers += [] if neg else [body]
            elif body in ("sntp unicast client enable", "sntp unicast client poll"):
                setattr(self, body.split()[-1] if body.endswith("poll") else "enable", not neg)
            elif body == "clock source sntp":
                self.src_sntp = not neg
            elif body == "clock dhcp timezone":
                self.dhcp = not neg
            elif w[:2] == ["clock", "timezone"]:
                assert not neg or len(w) == 2
                self.zone = None if neg else body
            else:
                raise AssertionError(f"line not understood by the model: {cmd!r}")
        return self

    def shown(self):
        """The time lines of the running configuration, and the hidden factory servers that are there."""
        out = list(self.servers) + list(self.other) + ([self.zone] if self.zone else []) + (["clock dhcp timezone"] if self.dhcp else [])
        out += ["clock source browser"] if self.browser else []
        out += [f"no sntp server {h}" for h in FACTORY if h not in self.factory] if self.family == "sg2" else []
        for flag, line in ((self.src_sntp, "clock source sntp"), (self.enable, "sntp unicast client enable"), (self.poll, "sntp unicast client poll")):
            if self.family == "sg2" and not flag:
                out.append("no " + line)  # a hidden default switched off shows up
            if self.family == "sg1" and flag:
                out.append(line)
        return sorted(out), self.factory


def family_of(platform, version):
    return "ios" if platform == "cisco_ios" else "sg1" if version.startswith("1.") else "sg2"


def round_trip(platform, version, old, servers=SERVERS):
    p = ntpcmd.plan(platform, version, old, servers)
    fam = family_of(platform, version)
    before = Switch(fam, old)
    mid = Switch(fam, old).run(p.aging + p.set)
    after = Switch(fam, old).run(p.aging + p.set + p.undo)
    return p, before, mid, after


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
                p, before, mid, after = round_trip(platform, version, old)
                self.assertNotEqual(mid.shown(), before.shown())
                self.assertEqual(after.shown(), before.shown())
                self.assertEqual(after.servers, before.servers)

    def test_round_trip_on_the_real_sample_layouts(self):
        for name, platform, version, old in SAMPLES:
            with self.subTest(name):
                p, before, mid, after = round_trip(platform, version, old)
                self.assertEqual(after.shown(), before.shown())

    def test_2x_to_4x_undo_never_switches_the_hidden_defaults_off(self):
        for name, platform, version, old in SAMPLES + [(c[0], c[1], c[2], c[3]) for c in CASES]:
            p = ntpcmd.plan(platform, version, old, SERVERS)
            if platform == "cisco_s300" and not version.startswith("1."):
                with self.subTest(name):
                    self.assertEqual(p.undo[:2], ["no sntp server", "sntp server default"])
                    self.assertFalse([x for x in p.undo if "unicast" in x or "clock source" in x])

    def test_2x_to_4x_factory_servers_already_removed_stay_removed_after_an_undo(self):
        for gone in (GONE, GONE[:2]):
            with self.subTest(len(gone)):
                p, before, mid, after = round_trip("cisco_s300", "3.5.4.05", gone + [f"sntp server {OLD} poll"])
                self.assertEqual(p.set, SG2_SET)
                self.assertEqual(p.undo[:2], ["no sntp server", "sntp server default"])
                self.assertEqual(after.shown(), before.shown())

    def test_undo_never_puts_clock_source_browser_back(self):
        for name, platform, version, old, *_ in CASES:
            self.assertNotIn("clock source browser", ntpcmd.plan(platform, version, old, SERVERS).undo, name)

    def test_1x_no_clock_source_only_when_it_was_not_sntp(self):
        self.assertNotIn("no clock source sntp", ntpcmd.plan("cisco_s300", "1.4.8.6", ["clock source sntp"], SERVERS).undo)
        self.assertIn("no clock source sntp", ntpcmd.plan("cisco_s300", "1.4.8.6", ["clock source browser"], SERVERS).undo)
        self.assertIn("no clock source sntp", ntpcmd.plan("cisco_s300", "1.4.8.6", [], SERVERS).undo)

    def test_round_trip_when_our_server_was_already_there(self):
        for platform, version, old in [("cisco_s300", "1.4.8.6", [f"sntp server {A} poll", "sntp server 10.1.1.1 poll"]),
                                       ("cisco_s300", "3.5.4.05", [f"sntp server {A}", "clock source browser"]),
                                       ("cisco_ios", "17.9.4", [f"ntp server {B} prefer", f"ntp server {OLD}"])]:
            with self.subTest(old):
                p, before, mid, after = round_trip(platform, version, old)
                self.assertEqual(after.shown(), before.shown())

    def test_model_matches_whole_servers(self):
        sw = Switch("ios", ["ntp server 10.1.1.10", "ntp server 10.1.1.1"]).run(["no ntp server 10.1.1.1"])
        self.assertEqual(sw.servers, ["ntp server 10.1.1.10"])

    def test_servers_come_from_the_argument(self):
        p = ntpcmd.plan("cisco_ios", "17.9.4", [], ["10.7.7.7", "ntp.example.org"])
        self.assertEqual(p.set[:2], ["ntp server 10.7.7.7", "ntp server ntp.example.org"])

    def test_two_old_servers(self):
        p = ntpcmd.plan("cisco_ios", "17.9.4", [f"ntp server {OLD}", "ntp server 10.1.1.2"], SERVERS)
        self.assertEqual(p.set[:2], [f"no ntp server {OLD}", "no ntp server 10.1.1.2"])
        self.assertEqual(p.undo[2:4], [f"ntp server {OLD}", "ntp server 10.1.1.2"])

    def test_catalyst_clock_period_and_update_calendar_stay_as_they_are(self):
        p = ntpcmd.plan("cisco_ios", "17.9.4", ["ntp clock-period 36029", "ntp update-calendar"], SERVERS)
        self.assertEqual((p.set, p.undo), (IOS_SET, [f"no ntp server {A}", f"no ntp server {B}", "no clock timezone"]))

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

    def test_repeated_old_line_of_any_kind(self):
        for platform, version, line in [("cisco_ios", "17.9.4", f"ntp server {OLD}"), ("cisco_ios", "17.9.4", "clock timezone IST 5 30"),
                                        ("cisco_ios", "17.9.4", "ntp update-calendar"), ("cisco_s300", "1.4.8.6", f"sntp server {OLD} poll"),
                                        ("cisco_s300", "1.4.8.6", "sntp unicast client enable"), ("cisco_s300", "2.5.9.16", "clock source browser"),
                                        ("cisco_s300", "2.5.9.16", "passwords aging 0"), ("cisco_s300", "2.5.9.16", "clock dhcp timezone")]:
            with self.subTest(line):
                with self.assertRaises(ValueError):
                    ntpcmd.plan(platform, version, [line, line], SERVERS)
        with self.assertRaises(ValueError):  # the same host in two forms
            ntpcmd.plan("cisco_s300", "1.4.8.6", [f"sntp server {OLD}", f"sntp server {OLD} poll"], SERVERS)

    def test_version_must_match_whole(self):
        for platform, version in [("cisco_s300", "1.4junk"), ("cisco_s300", "2.5 x"), ("cisco_s300", " 2.5.9.16"), ("cisco_s300", "2.5.9.16\n"),
                                  ("cisco_s300", "2"), ("cisco_ios", "junk"), ("cisco_ios", "17.9.4 x"), ("cisco_ios", "17.9.4\n"), ("cisco_ios", "ab"),
                                  ("cisco_ios", "17;reload")]:
            with self.subTest(version):
                with self.assertRaises(ValueError):
                    ntpcmd.plan(platform, version, [], SERVERS)
        for platform, version in [("cisco_s300", "1.4.8.6"), ("cisco_s300", "3.5.4.05"), ("cisco_ios", "15.2(7)E4"), ("cisco_ios", "16.12.4"), ("cisco_ios", "17.9.4")]:
            ntpcmd.plan(platform, version, [], SERVERS)

    def test_old_lines_this_module_does_not_know(self):
        for platform, version, line in [("cisco_ios", "17.9.4", "ntp master 4"), ("cisco_ios", "17.9.4", "ntp server 10.1.1.1 key 1"), ("cisco_ios", "17.9.4", "ntp update-calendar now"),
                                        ("cisco_s300", "2.5.9.16", "clock source local"), ("cisco_s300", "2.5.9.16", "ntp clock-period 5"),
                                        ("cisco_ios", "17.9.4", "sntp server 10.1.1.1"), ("cisco_ios", "17.9.4", "no ntp"),
                                        ("cisco_ios", "17.9.4", "clock summer-time X recurring"),
                                        ("cisco_s300", "1.4.8.6", "sntp server 10.1.1.1 poll key 1"), ("cisco_s300", "1.4.8.6", "clock dhcp timezone"),
                                        ("cisco_s300", "2.5.9.16", "sntp broadcast client enable"), ("cisco_s300", "2.5.9.16", "no sntp unicast client enable"),
                                        ("cisco_s300", "2.5.9.16", "ntp server 10.1.1.1"), ("cisco_s300", "2.5.9.16", "passwords aging"),
                                        ("cisco_s300", "2.5.9.16", "clock timezone IST 5 30 reload"),
                                        ("cisco_s300", "1.4.8.6", "no sntp server pool.ntp.org"), ("cisco_ios", "17.9.4", "no ntp server pool.ntp.org"),
                                        ("cisco_s300", "2.5.9.16", "no sntp server a..b"), ("cisco_s300", "2.5.9.16", "no sntp server pool.ntp.org x")]:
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
            hosts = [x.split()[2] for x in old if x.startswith(("sntp server ", "ntp server "))]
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

    def test_clock_source_only_sntp(self):
        self.assertTrue(ntpcmd.allowed("clock source sntp", SERVERS, []))
        for line in ["clock source browser", "clock source local", "clock source sntp x", "clock source"]:
            self.assertFalse(ntpcmd.allowed(line, SERVERS, []), line)

    def test_arguments_must_be_lists_of_text(self):
        self.assertFalse(ntpcmd.allowed(f"ntp server {A}", A, []))       # a string is not iterated character by character
        self.assertFalse(ntpcmd.allowed("no ntp server 1", SERVERS, "1"))
        self.assertFalse(ntpcmd.allowed(f"ntp server {A}", SERVERS, None))
        self.assertFalse(ntpcmd.allowed(f"ntp server {A}", [A, 5], []))
        self.assertFalse(ntpcmd.allowed(f"ntp server {A}", SERVERS, [b"x"]))
        self.assertTrue(ntpcmd.allowed(f"ntp server {A}", (A, B), ()))

    def test_not_text(self):
        for line in [None, 5, b"reload", ["reload"]]:
            self.assertFalse(ntpcmd.allowed(line, SERVERS, []))


if __name__ == "__main__":
    unittest.main()
