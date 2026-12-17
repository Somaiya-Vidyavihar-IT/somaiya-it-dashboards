"""Secrets must not survive in `ntp-set --samples` files. Every value here is invented."""
import unittest

from netmon.ntpclean import clean_config, clean_output, clean_sntp

CONFIG = """config-file-header
asw-test-02
v3.5.0.26 / RTESLA3.5_930_871_120
hostname asw-test-02
username admin password encrypted AbCdEf0123456789AbCdEf== privilege 15
snmp-server community s3cretRO ro view Default
sntp server 10.9.0.25 poll
sntp authentication-key 1 md5 encrypted Zm9vYmFyYmF6cXV4
clock timezone IST +5 minutes 30
passwords aging 0
crypto key import rsa
MIIEowIBAAKCAQEAxyz0123456789abcdef
weird-new-command s3cretValue
 time-range OFFICE
"""
SECRETS = ("AbCdEf", "s3cret", "Zm9v", "MIIE", "admin", "asw-test-02")


class CleanConfig(unittest.TestCase):
    def test_only_known_lines_survive(self):
        lines = clean_config(CONFIG).splitlines()
        for kept in ("config-file-header", "sntp server 10.9.0.25 poll", "clock timezone IST +5 minutes 30",
                     "passwords aging 0", " time-range OFFICE"):
            self.assertIn(kept, lines)
        for secret in SECRETS:
            self.assertNotIn(secret, "\n".join(lines))

    def test_the_layout_stays_readable(self):
        lines = clean_config(CONFIG).splitlines()
        self.assertEqual(len(lines), len(CONFIG.splitlines()))
        self.assertIn("username [hidden]", lines)
        self.assertIn("sntp [hidden]", lines)
        self.assertEqual(lines[12], "[hidden]")  # an unknown command: not even its name

    def test_allowed_lines_with_a_secret_are_hidden(self):
        for line in ("ntp authentication-key 1 md5 094F471A1A0A 7", "ntp login admin password Short1", "ntp server 10.9.0.25 key 1",
                     "clock Zm9vYmFyYmF6cXV4MTIzNDU2", "! password s3cretValue", "! Last change by admin",
                     "passwords s3cretValue encrypted", "NTP AUTHENTICATION-KEY 1 MD5 s3cretValue",
                     "sntp server 10.9.0.25 poll\x1b[0m s3cretKey"):
            with self.subTest(line):
                self.assertTrue(clean_config(line).endswith("[hidden]"), clean_config(line))

    def test_comment_lines_show_only_what_compares_configurations_need(self):
        self.assertEqual(clean_config("!\n! Last configuration change at 10:00:00 IST Thu Dec 17 2026 by admin\nend"),
                         "!\n! Last configuration change at 10:00:00 IST Thu Dec 17 2026 [hidden]\nend")

    def test_diff_lines_of_the_archive_command(self):
        self.assertEqual(clean_config("!Contextual Config Diffs:\n+ntp server 10.9.0.26\n-username admin secret 9 $9$abc\n+snmp-server community s3cretRO"),
                         "[hidden]\n+ntp server 10.9.0.26\n-username [hidden]\n+snmp-server [hidden]")

    def test_banner_text_that_starts_like_a_command_is_hidden(self):
        for line in ("NTP room: admin / Foo@123", "version 2 pwd Foo@123", "clock is in room 12", "ntp server room Foo123 pwd",
                     "sntp server 10.9.0.25 poll Foo@123", "passwords are Foo@123", "time-range OFFICE Foo@123",
                     "periodic visits Foo@123", "Building configuration Foo@123", "clock timezone Foo@123 5 30"):
            with self.subTest(line):
                self.assertTrue(clean_config(line).endswith("[hidden]"), clean_config(line))

    def test_the_lines_the_next_part_needs_are_kept(self):
        for line in ("sntp server 10.9.0.25 poll", "sntp server time-a.example.test poll", "no sntp server", "sntp server default",
                     "sntp unicast client enable", "sntp unicast client poll", "sntp broadcast client enable both",
                     "sntp source-interface vlan 10", "sntp port 123", "ntp server 10.9.0.25 prefer", "ntp server vrf Mgmt-vrf 10.9.0.25",
                     "ntp source Vlan10", "ntp update-calendar", "clock source sntp", "no clock source", "clock dhcp timezone",
                     "no clock dhcp timezone", "clock timezone IST +5 minutes 30", 'clock timezone " " 5 minutes 30', "clock timezone IST 5 30",
                     "clock timezone J +5 30", "clock summer-time IST recurring eu", "clock calendar-valid", "passwords aging 0",
                     "passwords complexity enable", "no passwords complexity enable", "passwords complexity min-length 8",
                     "time-range OFFICE", " absolute start 10:00 1 jan 2026", " periodic weekdays 9:00 to 18:00",
                     " periodic list mon tue 9:00 to 18:00", "version 17.9", "version 15.2", "Building configuration...",
                     "Current configuration : 10234 bytes"):
            with self.subTest(line):
                self.assertEqual(clean_config(line), line)

    def test_a_refusal_stays_readable(self):
        for line in ("% Unrecognized command", "% Invalid input detected at '^' marker.", "% Incomplete command."):
            with self.subTest(line):
                self.assertEqual(clean_config(line), line)
        self.assertEqual(clean_config("% s3cretValue"), "[hidden]")

    def test_empty(self):
        self.assertEqual((clean_config(""), clean_config(None)), ("", ""))


class CleanOutput(unittest.TestCase):
    def test_keys_go_and_the_rest_stays(self):
        out = clean_output("Passwords aging is enabled with aging time 180 days.\nMD5 authentication keys.\n"
                           " 1  Zm9vYmFyYmF6cXV4\nServer : 10.9.0.25\n")
        self.assertIn("aging time 180 days", out)
        self.assertIn("Server : 10.9.0.25", out)
        self.assertNotIn("Zm9v", out)

    def test_lines_with_secrets_are_hidden(self):
        for line in ("Enable password encrypted 0a1b2c", "community s3cretRO", "hash AbCdEf0123456789AbCdEf==",
                     "tacacs-server key Short1", "password 7 0822455D0A16", "MD5 authentication key 1 : Short123",
                     "Encryption Key : Short1"):
            with self.subTest(line):
                self.assertEqual(clean_output(line), "[hidden]")

    def test_rulers_and_a_refusal_stay(self):
        text = "---------------------------- ------\n% Unrecognized command\nClock is synchronized, stratum 3, reference is 10.9.0.25"
        self.assertEqual(clean_output(text), text)

    def test_password_rules_stay(self):
        text = ("Passwords aging is enabled with aging time 180 days.\nPasswords complexity is enabled with the following attributes:\n"
                "Minimal length: 8 characters\nNew password must be different than the user name: Enabled\nEncryption Key : disabled")
        self.assertEqual(clean_output(text), text)


class CleanSntp(unittest.TestCase):
    """show sntp configuration lists the MD5 keys; its real layout on our firmware is not known yet."""
    def test_known_lines_stay(self):
        text = ("SNTP port : 123\nPolling interval : 1024 seconds\nNo MD5 authentication keys.\nAuthentication is not required for synchronization.\n"
                "No trusted keys.\n\nUnicast Clients: enabled\nUnicast Clients Polling: enabled\nServer : 10.9.0.25\n  Polling: enabled\n"
                "  Encryption Key: disabled\nBroadcast Clients: disabled\nAnycast Clients: disabled\nNo Broadcast Interfaces.\n"
                "Source IPv4 interface:\nSource IPv6 interface: vlan 10\n% Unrecognized command")
        self.assertEqual(clean_sntp(text), text)

    def test_keys_in_any_layout_are_hidden(self):
        for text in ("MD5 keys:\n 1  John123", "Key ID   Key\n------\n1    John123", "MD5 authentication key 1 : John123",
                     "MD5 Authentication keys.\n-----\n2    John123\n3    KalleKulla", "  Encryption Key: John123",
                     "Server : 10.9.0.25 John123", "John123"):
            with self.subTest(text):
                self.assertNotRegex(clean_sntp(text), "John123|KalleKulla")


if __name__ == "__main__":
    unittest.main()
