"""Switch clock and NTP parsers. Layouts follow Cisco's CLI guides; every value is invented."""
import unittest
from datetime import datetime, timezone
from unittest import mock

from netmon import clock, config, devices

AT = datetime(2026, 12, 16, 11, 1, 8, tzinfo=timezone.utc)  # 16:31:08 IST

SX_CLOCK = (" 16:31:10 IST(UTC+5:30)  Dec 16 2026\n\nOperational Time Source: SNTP (last synchronized 0 days, 0 hours,\n"
            " 10 minutes and 4 seconds ago)\nTime from SNTP is enabled\nTime from Browser is disabled\n")
SX_STATUS = ("Clock is synchronized, stratum 4, reference is 10.0.0.53, unicast\n"
             "Reference time is afe2525e.70597b34 (16:20:22.438 IST Dec 16 2026)\nUnicast servers:\n"
             "Server: 10.0.0.53\n   Source: Static\n   Status: Up\n   Last response: 16:20:22.438 IST Dec 16 2026\n"
             "   Stratum Level: 3\n   Offset: 7.33mSec\n   Delay: 117.79mSec\n"
             "Server: time-a.example.test\n   Source: Static\n   Status: Unknown\n   Last response:\n   Offset: mSec\n"
             "Anycast servers:\nBroadcast servers:\n")
SX_STATUS_NONE = "Clock is not synchronized\nUnicast servers:\nAnycast servers:\nBroadcast servers:\n"
SX_CONFIG = ("SNTP port : 123\nPolling interval: 1024 seconds\nMD5 Authentication Keys\n-----------------------------------\n"
             "2          FakeKeyAlpha\n3          FakeKeyBeta\n-----------------------------------\n"
             "Authentication is not required for synchronization.\nNo trusted keys\nUnicast Clients: disabled\n%s"
             "Broadcast Clients: disabled\n")
REFUSED = "% Unrecognized command"
IOS_ASSOC_HEAD = "  address         ref clock       st   when   poll reach  delay  offset   disp\n"
IOS_LEGEND = " * sys.peer, # selected, + candidate, - outlyer, x falseticker, ~ configured\n"
IOS_SYNC = "Clock is synchronized, stratum 4, reference is 10.0.0.53\nnominal freq is 250.0000 Hz\n"
IOS_UNSYNC = "Clock is unsynchronized, stratum 16, no reference clock\n"
NX_PEERS = ("--------------------------------------------------\n  Peer IP Address               Serv/Peer\n"
            "--------------------------------------------------\n%s")
NX_STATUS = ("Total peers : %d\n* - selected for sync, + -  peer mode(active),\n- - peer mode(passive), = - polled in client mode\n"
             "    remote               local              st  poll  reach   delay   vrf\n"
             "-----------------------------------------------------------------------\n%s")


class ClockLine(unittest.TestCase):
    def read(self, text):
        return clock.read_clock(text, AT)

    def test_sx_uses_the_printed_utc_offset(self):
        c = self.read(SX_CLOCK)
        self.assertEqual((c["time"], c["zone"], c["utcOffsetMin"], c["zoneAssumed"], c["offsetSec"], c["source"]),
                         ("2026-12-16T16:31:10", "IST", 330, False, 2, "SNTP"))

    def test_older_sx_layout(self):
        c = self.read("11:01:08 UTC(UTC+0) Dec 16 2026\nTime source is sntp\nTime from Browser is enabled\n")
        self.assertEqual((c["utcOffsetMin"], c["offsetSec"], c["source"]), (0, 0, "sntp"))

    def test_ios_and_nxos_layouts(self):
        c = self.read("*16:25:08.123 IST Wed Dec 16 2026\nTime source is NTP\n")
        self.assertEqual((c["offsetSec"], c["zone"], c["source"]), (-360, "IST", "NTP"))
        self.assertEqual(self.read(".11:01:08.001 UTC Wed Dec 16 2026\n")["offsetSec"], 0)
        self.assertEqual(self.read("04:31:08.001 PM IST Wed Dec 16 2026\n")["offsetSec"], 0, "12-hour format")

    def test_year_2000_default(self):
        c = self.read(" 04:12:00  Jan  1 2000\nOperational Time Source: None\n")
        self.assertEqual((c["time"], c["zone"], c["zoneAssumed"]), ("2000-01-01T04:12:00", "", True))
        self.assertLess(c["offsetSec"], -800_000_000)

    def test_unknown_zone_is_read_as_ist_and_marked(self):
        c = self.read("16:31:08.000 CAMPUS Wed Dec 16 2026\n")
        self.assertEqual((c["zone"], c["zoneAssumed"], c["offsetSec"]), ("CAMPUS", True, 0))

    def test_misleading_zone_labels(self):
        """Seen live 2026-12-17: right clocks shown as 5.5 hours off. 'GMT' printed beside IST time (Catalyst
        2960XR), and 'J' beside UTC time (SG350). No UTC offset is printed, so the time itself decides."""
        c = self.read("16:31:07.100 GMT Wed Dec 16 2026\nTime source is NTP\n")
        self.assertEqual((c["zone"], c["utcOffsetMin"], c["offsetSec"], c["zoneAssumed"]), ("GMT", 330, -1, False))
        c = self.read(" 11:01:58 J  Dec 16 2026\nOperational Time Source: SNTP\n")
        self.assertEqual((c["zone"], c["utcOffsetMin"], c["offsetSec"], c["zoneAssumed"]), ("J", 0, 50, False))
        # Nothing fits: the clock is wrong, and stays wrong.
        self.assertEqual(self.read("13:00:00 GMT Wed Dec 16 2026\n")["offsetSec"], 7132)
        # A printed UTC offset is the switch's own statement: never second-guessed.
        self.assertEqual(self.read("16:31:08 UTC(UTC+0) Dec 16 2026\n")["offsetSec"], 19800)

    def test_unreadable(self):
        for text in (None, "", REFUSED, "06-Nov-2026 05:36:19 %LINK-I-Up:  gi2", "25:61:00 UTC Dec 16 2026", "10:00:00 UTC Feb 31 2026"):
            c = self.read(text)
            self.assertEqual((c["time"], c["offsetSec"]), ("", None), text)


class Ntp(unittest.TestCase):
    def check(self, got, state, hosts):
        self.assertEqual((got["ntp"], [s["host"] for s in got["servers"]]), (state, hosts), got)

    def test_sx(self):
        got = clock.sntp_sx(SX_STATUS, None)
        self.check(got, "synced", ["10.0.0.53", "time-a.example.test"])
        self.assertEqual([s["status"] for s in got["servers"]], ["Up", "Unknown"])
        self.check(clock.sntp_sx(SX_STATUS.replace("Clock is synchronized", "Clock is unsynchronized"), None),
                   "not-synced", ["10.0.0.53", "time-a.example.test"])
        self.check(clock.sntp_sx(SX_STATUS_NONE, SX_CONFIG % ""), "not-configured", [])
        self.check(clock.sntp_sx(SX_STATUS_NONE, SX_CONFIG % "Server: 10.0.0.9\n   Polling: disabled\n"), "not-synced", ["10.0.0.9"])

    def test_sx_table_layout_lists_both_servers(self):
        status = ("\nClock is synchronized, stratum 2, reference is 10.9.0.26, unicast\nReference time is ed785f9.988e258e 18:30:41.0 IST Jan 6 2026\n"
                  "\nUnicast servers:\n\n    Server       Status      Last Response     Offset   Delay   \n"
                  "                                               [mSec]   [mSec]  \n--------------- --------- ------------------- --------- ------- \n"
                  "  10.9.0.25      up     18:30:41.0 IST Jan  418735441    0    \n                          6 2026              553               \n"
                  "  10.9.0.26      down   18:30:41.0 IST Jan  418735441    0    \n                          6 2026              548               \n"
                  "\n\nAnycast server:\n\n    Server       Status        Last Response       Offset   Delay   \n"
                  "--------------- --------- ----------------------- --------- ------- \n  10.9.0.77      up     18:30:41.0 IST Jan  1 2026\n"
                  "\n\nBroadcast:\n\n  IP address         Last Response      \n--------------- ----------------------- \n")
        got = clock.sntp_sx(status, None)
        self.check(got, "synced", ["10.9.0.25", "10.9.0.26"])
        self.assertEqual([s["status"] for s in got["servers"]], ["up", "down"])
        self.assertEqual(clock.wants_config(status), False)

    def test_sx_refused_or_unclear_is_never_not_configured(self):
        for status, conf in ((None, None), (SX_STATUS_NONE, None), (None, SX_CONFIG % ""), ("something new", "something new"),
                             ("", ""), (SX_STATUS_NONE, "something new")):
            self.check(clock.sntp_sx(status, conf), "unknown", [])
        # The server is known but the sync state is not: say so, and still show the server.
        self.check(clock.sntp_sx(None, SX_CONFIG % "Server: 10.0.0.9\n"), "unknown", ["10.0.0.9"])

    def test_ios(self):
        rows = "*~10.0.0.53       10.0.9.1         3     12     64   377  1.000   0.5    2.1\n" \
               " ~10.0.0.54       .INIT.          16      -     64     0  0.000   0.0 15937.\n"
        got = clock.ntp_ios(IOS_SYNC, IOS_ASSOC_HEAD + rows + IOS_LEGEND)
        self.check(got, "synced", ["10.0.0.53", "10.0.0.54"])
        self.assertEqual([s["status"] for s in got["servers"]], ["in use", "no answer"])
        self.check(clock.ntp_ios(IOS_UNSYNC, IOS_ASSOC_HEAD + rows.splitlines()[1] + "\n" + IOS_LEGEND), "not-synced", ["10.0.0.54"])
        self.check(clock.ntp_ios(IOS_UNSYNC, ""), "not-configured", [])
        self.check(clock.ntp_ios("%NTP is not enabled.", "%NTP is not enabled."), "not-configured", [])
        self.check(clock.ntp_ios(IOS_SYNC, None), "synced", ["10.0.0.53"])

    def test_ios_own_clock_is_not_a_server(self):
        own = "*~127.127.1.1      .LOCL.           7      9     16   377  0.000   0.0    0.2\n"
        got = clock.ntp_ios("Clock is synchronized, stratum 8, reference is 127.127.1.1\n", IOS_ASSOC_HEAD + own)
        self.check(got, "not-configured", [])
        self.assertIn("own clock", got["detail"])

    def test_ios_refused_or_unclear(self):
        for status, assoc in ((None, None), (IOS_UNSYNC, None), (None, ""), (IOS_UNSYNC, "something new"), ("something new", "")):
            self.check(clock.ntp_ios(status, assoc), "unknown", [])

    def test_nxos(self):
        peers = NX_PEERS % "  10.0.0.53                     Server (configured)\n  10.0.0.54                     Server (configured)\n"
        status = NX_STATUS % (2, "*10.0.0.53            10.0.0.1             3   64     377   0.00099 management\n"
                                 "=10.0.0.54            10.0.0.1            16   64       0   0.00000 management\n")
        got = clock.ntp_nxos(peers, status)
        self.check(got, "synced", ["10.0.0.53", "10.0.0.54"])
        self.assertEqual([s["status"] for s in got["servers"]], ["in use", "no answer"])
        self.check(clock.ntp_nxos(peers, status.replace("*10.", "=10.")), "not-synced", ["10.0.0.53", "10.0.0.54"])
        self.check(clock.ntp_nxos(NX_PEERS % "", NX_STATUS % (0, "")), "not-configured", [])
        self.check(clock.ntp_nxos(peers, None), "unknown", ["10.0.0.53", "10.0.0.54"])
        for p, s in ((None, None), ("", ""), ("something new", "something new"), (None, NX_STATUS % (2, ""))):
            self.check(clock.ntp_nxos(p, s), "unknown", [])


class FactoryDefaults(unittest.TestCase):
    DEFAULTS = ["pool.ntp.org", "time-pnp.cisco.com", "time-a.timefreq.bldrdoc.gov", "time-b.timefreq.bldrdoc.gov"]

    def record(self, first, hosts):
        status = first + "\nUnicast servers:\n" + "".join(f"Server: {h}\n   Status: Down\n" for h in hosts)
        return clock.build_record("cisco_s300", {"clock": SX_CLOCK, "status": status}, AT)

    def test_only_default_servers_is_its_own_state(self):
        rec = self.record("Clock is unsynchronized", self.DEFAULTS)
        self.assertEqual(rec["ntp"], "default-only")
        self.assertTrue(all(s["default"] for s in rec["servers"]))

    def test_our_server_beside_the_defaults_is_configured(self):
        rec = self.record("Clock is unsynchronized", self.DEFAULTS + ["10.0.0.53"])
        self.assertEqual(rec["ntp"], "not-synced")
        self.assertEqual([s["host"] for s in rec["servers"] if not s["default"]], ["10.0.0.53"])

    def test_synced_with_a_default_server_stays_synced(self):
        self.assertEqual(self.record("Clock is synchronized", self.DEFAULTS)["ntp"], "synced")


class Keys(unittest.TestCase):
    def test_md5_keys_are_dropped(self):
        for text in (SX_CONFIG % "Server: 10.0.0.9\n", (SX_CONFIG % "Server: 10.0.0.9\n").replace("\n", "\r\n"),
                     "MD5 Authentication Keys\n2  FakeKeyAlpha\n3  FakeKeyBeta\n"):
            out = clock.drop_keys(text)
            self.assertNotIn("FakeKey", out)
            self.assertIn("keys removed", out)
        self.assertIn("Server: 10.0.0.9", clock.drop_keys(SX_CONFIG % "Server: 10.0.0.9\n"))
        self.assertEqual(clock.drop_keys("no such block\n"), "no such block\n")


class Collect(unittest.TestCase):
    def run_switch(self, platform, texts):
        cfg = config.validate({"collector": {"switch_username": "u"}, "subnets": [{"cidr": "10.0.0.0/24"}]})
        conn, raw = mock.Mock(base_prompt="sw-test"), {}

        def answer(cmd, **kw):
            value = texts.get(cmd, "")
            if isinstance(value, Exception):
                raise value
            return value
        conn.send_command.side_effect = answer
        with mock.patch.object(devices, "_connect", return_value=conn):
            rec = devices.collect("10.0.0.9", platform, "u", "p", cfg, raw_sink=raw)
        return rec, [c[0][0] for c in conn.send_command.call_args_list], raw

    def test_sx_asks_for_the_configuration_only_when_no_server_is_listed(self):
        rec, sent, _ = self.run_switch("cisco_s300", {"show clock": SX_CLOCK, "show sntp status": SX_STATUS})
        self.assertEqual(sent[-2:], ["show clock", "show sntp status"], "sent last")
        self.assertEqual(rec["clock"]["ntp"], "synced")
        self.assertTrue(rec["clock"]["readAt"].endswith("Z"))
        rec, sent, raw = self.run_switch("cisco_s300", {"show clock": SX_CLOCK, "show sntp status": SX_STATUS_NONE,
                                                        "show sntp configuration": SX_CONFIG % ""})
        self.assertEqual((sent[-1], rec["clock"]["ntp"]), ("show sntp configuration", "not-configured"))
        self.assertNotIn("FakeKey", str(rec) + str(raw), "MD5 keys are never kept")

    def test_refused_commands(self):
        rec, _, _ = self.run_switch("cisco_s300", {"show clock": SX_CLOCK, "show sntp status": REFUSED, "show sntp configuration": REFUSED})
        self.assertEqual((rec["clock"]["ntp"], rec["clock"]["time"]), ("unknown", "2026-12-16T16:31:10"))
        self.assertIn("refused", rec["clock"]["detail"])
        self.assertEqual({c["command"]: c["result"] for c in rec["commands"]}["show sntp status"], "rejected")

    def test_a_timeout_stops_the_clock_commands_and_keeps_the_switch(self):
        rec, sent, _ = self.run_switch("cisco_ios", {"show clock detail": TimeoutError("read timed out")})
        self.assertEqual(sent[-1], "show clock detail", "a hung switch is not asked three times")
        self.assertTrue(rec["ok"])
        self.assertEqual((rec["clock"]["ntp"], rec["clock"]["detail"]), ("unknown", "SSH timed out"))

    def test_every_platform_has_read_only_clock_commands(self):
        self.assertEqual(set(clock.COMMANDS), set(devices.COMMANDS))
        self.assertTrue(all(c.startswith("show ") for cmds in clock.COMMANDS.values() for _, c in cmds))
        for platform, cmds in clock.COMMANDS.items():
            rec, sent, _ = self.run_switch(platform, {})
            self.assertEqual(sent[-len(cmds):], [c for _, c in cmds], platform)
            self.assertEqual(rec["clock"]["ntp"], "unknown", "empty answers prove nothing")


if __name__ == "__main__":
    unittest.main()
