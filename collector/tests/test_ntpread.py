"""ntpread: facts from switch output. Layouts follow real switches; names and addresses are invented (10.x)."""
import unittest
from datetime import datetime, timedelta, timezone

from netmon import clock, ntpread

A, B = "10.9.0.25", "10.9.0.26"
SERVERS = [A, B]
NOW = datetime(2026, 12, 17, 12, 38, 10, tzinfo=timezone.utc)  # 18:08:10 IST
SX_CLOCK = "\n.18:08:10 IST  Dec 17 2026\nTime source is sntp\n\nTime zone (Static):\nAcronym is IST\nOffset is UTC+5:30\n"
IOS_CLOCK = "*18:08:10.640 ist Thu Dec 17 2026\nTime source is NTP\n"

TABLE_HEAD = ("\nClock is synchronized, stratum 2, reference is %s, unicast\nReference time is ed785f9.988e258e 18:30:41.0 IST Jan 6 2026\n"
              "\nUnicast servers:\n\n    Server       Status      Last Response     Offset   Delay   \n"
              "                                               [mSec]   [mSec]  \n--------------- --------- ------------------- --------- ------- \n")
TABLE_TAIL = ("\n\nAnycast server:\n\n    Server       Status        Last Response       Offset   Delay   \n"
              "                                                   [mSec]   [mSec]  \n--------------- --------- ----------------------- --------- ------- \n"
              "\n\nBroadcast:\n\n  IP address         Last Response      \n--------------- ----------------------- \n")


def table(ref, rows):
    """Older layout (SG300 1.2): the day and year of the last response wrap onto the next line."""
    out = TABLE_HEAD % ref
    for host, status, hhmmss, month, day_year in rows:
        out += f"  {host:<15} {status:^6}     {hhmmss} IST {month}  418735441    0    \n{'':26}{day_year}              553               \n"
    return out + TABLE_TAIL


def lines(ref, a, b, synced=True):
    """Layout of SG350, CBS350 and C1300: one block per server. a, b: (status, last response)."""
    out = f"\nClock is {'synchronized, stratum 3, reference is ' + ref + ', unicast' if synced else 'unsynchronized'}\n\nUnicast servers:\n"
    for host, (status, last) in ((A, a), (B, b)):
        out += (f"\nServer            : {host}\n  Source          : Static\n  Stratum         : 3\n  Status          : {status}\n"
                f"  Last Response   : {last}\n  Offset          : 1.2 mSec\n  Delay           : 1 mSec\n")
    return out + "\n\nAnycast server:\n\n\nBroadcast:\n\n"


GOOD = ("up", "18:06:00.0 IST Dec 17 2026")
DOWN = ("down", "00:00:00.0  Jan 1 1900")
IOS_HEAD = "     remote           local      st poll reach delay   offset    disp\n"


def ios_status(ref=A, synced=True):
    return (f"Clock is synchronized, stratum 3, reference is {ref}\n" if synced else "Clock is unsynchronized, stratum 16, no reference clock\n")


def ios_assoc(*rows):
    return " address         ref clock       st   when   poll reach  delay  offset   disp\n" + "".join(rows)


def row(flag, host, when="35", reach="377"):
    return f"{flag}~{host}  10.0.0.1  3  {when}  64  {reach}  1.1  0.2  0.4\n"


class Aging(unittest.TestCase):
    def test_off(self):
        self.assertEqual(ntpread.aging("\nPasswords aging is disabled.\nPasswords complexity is disabled.\n"), 0)

    def test_on_with_days(self):
        self.assertEqual(ntpread.aging("\n\nPasswords aging is enabled with aging time 180 days.\nPasswords complexity is enabled\n"), 180)

    def test_enabled_with_zero_days_is_not_off(self):
        self.assertIsNone(ntpread.aging("Passwords aging is enabled with aging time 0 days.\n"))

    def test_anything_else_is_none(self):
        for text in (None, "", "% Unrecognized command", "Passwords aging is sleeping.", "Passwords complexity is disabled."):
            self.assertIsNone(ntpread.aging(text), text)


class TimeRanges(unittest.TestCase):
    SG, IOS = "cisco_s300", "cisco_ios"

    def test_none_defined(self):
        for text in ("\nNo Time Ranges are defined.\n", "  no time ranges are defined.  "):
            self.assertIs(ntpread.has_time_ranges(self.SG, text), False)

    def test_empty_catalyst_answer(self):
        self.assertIs(ntpread.has_time_ranges(self.IOS, "\n\n"), False)
        self.assertIs(ntpread.has_time_ranges(self.IOS, ""), False)

    def test_empty_sg_answer_is_not_no_ranges(self):
        for text in ("", "\n", "   "):
            self.assertIsNone(ntpread.has_time_ranges(self.SG, text), repr(text))

    def test_a_listed_range(self):
        self.assertIs(ntpread.has_time_ranges(self.IOS, "time-range entry: lab-hours (inactive)\n   periodic weekdays 8:00 to 17:00\n"), True)
        self.assertIs(ntpread.has_time_ranges(self.SG, "Time Range Name: lab-hours\n  Absolute start 08:00 1 Jan 2026\n"), True)

    def test_refused_or_not_read_is_none(self):
        for platform in (self.SG, self.IOS):
            for text in ("% Unrecognized command", "\n% Invalid input detected at '^' marker.\n", "% Incomplete command.", None):
                self.assertIsNone(ntpread.has_time_ranges(platform, text), text)

    def test_unknown_platform_is_none(self):
        self.assertIsNone(ntpread.has_time_ranges("cisco_nxos", "No Time Ranges are defined."))


class Ping(unittest.TestCase):
    def test_sg_layout(self):
        good = "----10.9.0.25 PING Statistics----\n4 packets transmitted, 4 packets received, 0% packet loss\nround-trip (ms) min/avg/max = 0/0/0\n"
        self.assertIs(ntpread.ping_ok(good), True)
        self.assertIs(ntpread.ping_ok(good.replace("4 packets received, 0%", "0 packets received, 100%")), False)

    def test_catalyst_layout(self):
        head = "Type escape sequence to abort.\nSending 5, 100-byte ICMP Echos to 10.9.0.25, timeout is 2 seconds:\n"
        self.assertIs(ntpread.ping_ok(head + "!!!!!\nSuccess rate is 100 percent (5/5), round-trip min/avg/max = 1/2/4 ms\n"), True)
        self.assertIs(ntpread.ping_ok(head + "!!!!.\nSuccess rate is 80 percent (4/5), round-trip min/avg/max = 1/2/4 ms\n"), True)
        self.assertIs(ntpread.ping_ok(head + ".....\nSuccess rate is 0 percent (0/5)\n"), False)

    def test_unrecognised_is_none(self):
        for text in (None, "", "% Unrecognized command", "Translating \"x\"...domain server (255.255.255.255)"):
            self.assertIsNone(ntpread.ping_ok(text), text)


class Unsaved(unittest.TestCase):
    CONFIG = "\nconfig-file-header\nsw-lab-01\nv2.5.9.15 / R800\nCLI v1.0\n!\nvlan database\nvlan 10\nexit\n!\nhostname sw-lab-01\n"

    def test_same_text_is_saved(self):
        self.assertIs(ntpread.unsaved("cisco_s300", self.CONFIG, self.CONFIG, None), False)

    def test_trailing_spaces_do_not_count(self):
        padded = self.CONFIG.replace("vlan 10\n", "vlan 10   \n").replace("\n", " \r\n")
        self.assertIs(ntpread.unsaved("cisco_s300", self.CONFIG, padded, None), False)

    def test_a_changed_or_extra_line_is_unsaved(self):
        self.assertIs(ntpread.unsaved("cisco_s300", self.CONFIG + "ip ssh server\n", self.CONFIG, None), True)
        self.assertIs(ntpread.unsaved("cisco_s300", self.CONFIG, self.CONFIG.replace("vlan 10", "vlan 11"), None), True)

    def test_lines_with_only_a_bang_do_not_count(self):
        self.assertIs(ntpread.unsaved("cisco_s300", self.CONFIG, self.CONFIG.replace("!\n", ""), None), False)

    def test_sg_text_not_read_is_none(self):
        for running, startup in ((None, self.CONFIG), (self.CONFIG, None), ("", self.CONFIG), (self.CONFIG, "% Unrecognized command")):
            self.assertIsNone(ntpread.unsaved("cisco_s300", running, startup, None))

    CERT = ("!Contextual Config Diffs:\n+crypto pki certificate chain TP-self-signed-1\n+ certificate self-signed 01\n"
            "+  30820330 30820218 A0030201 02020101 300D0609 2A864886 F70D0101 05050030\n+  2D312B30 29060355 04031322 494F532D\n"
            "-  FF3E0A21 5B\n+  quit\n!\n")

    def test_catalyst_certificate_blocks_and_bang_lines_do_not_count(self):
        self.assertIs(ntpread.unsaved("cisco_ios", "x", "y", self.CERT), False)
        self.assertIs(ntpread.unsaved("cisco_ios", "x", "y", self.CERT + self.CERT.replace("TP-self-signed-1", "TP-self-signed-2")), False)

    def test_catalyst_one_other_line_is_unsaved(self):
        self.assertIs(ntpread.unsaved("cisco_ios", "x", "y", self.CERT + "+ntp server 10.9.0.25\n"), True)
        self.assertIs(ntpread.unsaved("cisco_ios", "x", "y", self.CERT.replace("+  quit\n", "+  quit\n+interface Gi1/0/1\n")), True)
        self.assertIs(ntpread.unsaved("cisco_ios", "x", "y", "+ntp server 10.9.0.25\n"), True)

    def test_catalyst_a_line_after_a_block_is_not_swallowed_by_it(self):
        self.assertIs(ntpread.unsaved("cisco_ios", "x", "y", "+crypto pki certificate chain T\n+  3082 0330\n+  quit\n+hostname x\n"), True)

    def test_catalyst_the_chain_ends_at_its_quit(self):
        chain = "+crypto pki certificate chain T\n+ certificate self-signed 01\n+  3082 0330\n+  quit\n"
        self.assertIs(ntpread.unsaved("cisco_ios", "x", "y", chain), False)
        self.assertIs(ntpread.unsaved("cisco_ios", "x", "y", chain + "+ace\n"), True)
        self.assertIs(ntpread.unsaved("cisco_ios", "x", "y", chain + "+quit\n"), True)
        self.assertIs(ntpread.unsaved("cisco_ios", "x", "y", chain + "+  3082 0330\n"), True)

    def test_catalyst_a_chain_with_two_certificates(self):
        two = ("+crypto pki certificate chain T\n+ certificate ca 01\n+  3082 0330\n+  quit\n"
               "+ certificate 02\n+  AB12 CD\n+  quit\n")
        self.assertIs(ntpread.unsaved("cisco_ios", "x", "y", two), False)

    def test_catalyst_hex_looking_line_outside_a_chain_is_a_change(self):
        self.assertIs(ntpread.unsaved("cisco_ios", "x", "y", "+ace\n"), True)
        self.assertIs(ntpread.unsaved("cisco_ios", "x", "y", "+hostname x\n+ 3082 0330\n"), True)

    def test_catalyst_refused_or_not_read_is_none(self):
        for text in (None, "", "% Invalid input detected at '^' marker.", "% Archive feature is not enabled\n"):
            self.assertIsNone(ntpread.unsaved("cisco_ios", "x", "y", text), text)

    def test_unknown_platform_is_none(self):
        self.assertIsNone(ntpread.unsaved("cisco_nxos", self.CONFIG, self.CONFIG, self.CERT))


class SynchronisedSx(unittest.TestCase):
    def check(self, status, expect, why="", clock_text=SX_CLOCK, now=NOW, servers=SERVERS):
        rec = clock.build_record("cisco_s300", {"clock": clock_text, "status": status, "servers": None}, now)
        ok, reason = ntpread.synced("cisco_s300", status, None, servers, rec, now)
        self.assertEqual(ok, expect, reason)
        if why:
            self.assertIn(why, reason)
        return reason

    def test_good_in_both_layouts(self):
        self.check(lines(B, GOOD, GOOD), True)
        self.check(table(B, [(A, "up", "18:06:00.0", "Dec", "17 2026"), (B, "up", "18:06:01.0", "Dec", "17 2026")]), True)

    def test_not_synchronised(self):
        self.check(lines(B, GOOD, GOOD, synced=False), False, "Not synchronised")
        self.check("", False, "Not synchronised")

    def test_another_server(self):
        self.check(lines("10.1.0.1", GOOD, GOOD), False, "Synchronised to another server (10.1.0.1)")

    def test_no_reference_shown(self):
        self.check(lines(B, GOOD, GOOD).replace(", reference is " + B, ""), False, "reference")

    def test_the_server_is_not_up(self):
        self.check(lines(A, ("down", "18:06:00.0 IST Dec 17 2026"), GOOD), False, f"{A} is down")

    def test_reference_not_listed(self):
        self.check(lines(A, GOOD, GOOD).replace(f"Server            : {A}", "Server            : 10.9.0.99"), False, "not listed")

    def test_last_response_too_old(self):
        why = self.check(lines(A, ("up", "17:20:00.0 IST Dec 17 2026"), GOOD), False, f"No answer from our server since")
        self.assertIn("17 Dec 2026 17:20", why)
        self.check(lines(A, ("up", "17:28:11.0 IST Dec 17 2026"), GOOD), True)  # 39 min 59 s
        self.check(lines(A, ("up", "17:28:10.0 IST Dec 17 2026"), GOOD), False, "No answer")  # exactly 40 min

    def test_stale_table_last_response(self):
        self.check(table(B, [(A, "up", "18:30:41.0", "Jan", "6 2026"), (B, "up", "18:30:41.0", "Jan", "6 2026")]), False, "6 Jan 2026")

    def test_last_response_unreadable_or_without_a_year(self):
        self.check(lines(A, ("up", ""), GOOD), False, "unreadable")
        self.check(lines(A, ("up", "18:06:00.0 IST Dec 17"), GOOD), False, "no year")
        self.check(lines(A, ("up", "never"), GOOD), False, "unreadable")

    def test_last_response_in_the_future(self):
        self.check(lines(A, ("up", "19:30:00.0 IST Dec 17 2026"), GOOD), False, "No answer")

    def test_clock_off(self):
        why = self.check(lines(A, GOOD, GOOD), False, "Clock 300 s off", clock_text=SX_CLOCK.replace("18:08:10", "18:13:10"))
        self.assertEqual(why, "Clock 300 s off")
        self.check(lines(A, GOOD, GOOD), True, clock_text=SX_CLOCK.replace("18:08:10", "18:10:10"))  # 120 s
        self.check(lines(A, GOOD, GOOD), False, "Clock 121 s off", clock_text=SX_CLOCK.replace("18:08:10", "18:10:11"))

    def test_clock_not_read(self):
        self.check(lines(A, GOOD, GOOD), False, "Clock of the switch", clock_text="")

    def test_the_other_of_our_servers_down_does_not_matter(self):
        self.check(lines(A, GOOD, DOWN), True)


class SynchronisedCatalyst(unittest.TestCase):
    def check(self, status, assoc, expect, why="", clock_text=IOS_CLOCK):
        rec = clock.build_record("cisco_ios", {"clock": clock_text, "status": status, "servers": assoc}, NOW)
        ok, reason = ntpread.synced("cisco_ios", status, assoc, SERVERS, rec, NOW)
        self.assertEqual(ok, expect, reason)
        if why:
            self.assertIn(why, reason)

    def test_good(self):
        self.check(ios_status(), ios_assoc(row("*", A), row("+", B)), True)

    def test_star_on_the_second_server(self):
        self.check(ios_status(B), ios_assoc(row("+", A), row("*", B, when="12")), True)

    def test_no_star(self):
        self.check(ios_status(), ios_assoc(row("+", A), row("+", B)), False, "Not synchronised")
        self.check(ios_status(synced=False), ios_assoc(row(" ", A), row(" ", B)), False, "Not synchronised")

    def test_star_on_another_server(self):
        self.check(ios_status("10.1.0.1"), ios_assoc(row("*", "10.1.0.1"), row("+", A)), False, "Synchronised to another server (10.1.0.1)")

    def test_reach_zero(self):
        self.check(ios_status(), ios_assoc(row("*", A, reach="0")), False, "No answer from our server")

    def test_last_response_too_old(self):
        self.check(ios_status(), ios_assoc(row("*", A, when="2399")), True)
        self.check(ios_status(), ios_assoc(row("*", A, when="2400")), False, "No answer from our server")
        self.check(ios_status(), ios_assoc(row("*", A, when="41m")), False, "No answer from our server")
        self.check(ios_status(), ios_assoc(row("*", A, when="39m")), True)
        self.check(ios_status(), ios_assoc(row("*", A, when="2h")), False, "No answer from our server")
        self.check(ios_status(), ios_assoc(row("*", A, when="-")), False, "No answer from our server")

    def test_status_says_unsynchronised(self):
        self.check(ios_status(synced=False), ios_assoc(row("*", A)), False, "Not synchronised")

    def test_clock_off(self):
        self.check(ios_status(), ios_assoc(row("*", A)), False, "Clock 360 s off", clock_text=IOS_CLOCK.replace("18:08:10", "18:14:10"))

    def test_nothing_listed(self):
        self.check(ios_status(), "", False, "Not synchronised")

    def test_a_star_row_alone_is_not_enough(self):
        good = ios_assoc(row("*", A))
        self.check(None, good, False, "status was not read")
        self.check("", good, False, "status was not read")
        self.check("%NTP is not enabled.\n", good, False, "Not synchronised")
        self.check("Clock is", good, False, "Not synchronised")
        self.check(None, None, False, "status was not read")


class OldClockRecord(unittest.TestCase):
    def test_a_record_read_long_ago_fails_on_both_platforms(self):
        for platform, status, assoc, ctext in (("cisco_s300", lines(A, GOOD, GOOD), None, SX_CLOCK),
                                               ("cisco_ios", ios_status(), ios_assoc(row("*", A)), IOS_CLOCK)):
            answers = {"clock": ctext, "status": status, "servers": assoc}
            for delta, ok in ((0, True), (120, True), (-120, True), (121, False), (-121, False), (3600, False)):
                rec = clock.build_record(platform, answers, NOW)
                got = ntpread.synced(platform, status, assoc, SERVERS, rec, NOW + timedelta(seconds=delta))
                self.assertEqual(got[0], ok, (platform, delta, got))
                if not ok:
                    self.assertEqual(got[1], "The clock reading is too old")

    def test_a_record_without_a_read_time_fails(self):
        rec = clock.build_record("cisco_s300", {"clock": SX_CLOCK, "status": lines(A, GOOD, GOOD)}, NOW)
        for bad in (None, "", "yesterday"):
            ok, why = ntpread.synced("cisco_s300", lines(A, GOOD, GOOD), None, SERVERS, {**rec, "readAt": bad}, NOW)
            self.assertFalse(ok)
            self.assertIn("clock reading", why)


class TimeLines(unittest.TestCase):
    def test_keeps_the_time_settings_in_order(self):
        running = ("hostname sw-lab-01\n clock timezone IST +5 minutes 30\n!\nclock timezone IST 5 30\nsntp unicast client enable\n"
                   "sntp server 10.9.0.25 poll\nno sntp server time-a.example.test\nntp server 10.9.0.26 prefer\n"
                   "ntp authentication-key 1 md5 <PLACEHOLDER>\nntp trusted-key 1\nsntp authentication-key 2 md5 <PLACEHOLDER>\n"
                   "ntp server 10.9.0.27 key 1\nntp server key.example.test\nntp server md5sum.example.test\nntp authenticate\nclocks nothing\nclock summer-time recurring\n"
                   "passwords aging 180\nno passwords aging\nip name-server 10.9.0.2\n")
        self.assertEqual(ntpread.time_lines(running), [
            "clock timezone IST +5 minutes 30", "clock timezone IST 5 30", "sntp unicast client enable", "sntp server 10.9.0.25 poll",
            "no sntp server time-a.example.test", "ntp server 10.9.0.26 prefer", "ntp server 10.9.0.27 key 1",
            "ntp server key.example.test", "ntp server md5sum.example.test", "clock summer-time recurring",
            "passwords aging 180", "no passwords aging"])

    def test_nothing(self):
        self.assertEqual(ntpread.time_lines(None), [])
        self.assertEqual(ntpread.time_lines("hostname x\n"), [])


if __name__ == "__main__":
    unittest.main()
