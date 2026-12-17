"""Secrets must not survive in `ntp-set --samples` files. Every value here is invented."""
import unittest

from netmon.ntpclean import clean_config, clean_output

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
        for line in ("Enable password encrypted 0a1b2c", "community s3cretRO", "hash AbCdEf0123456789AbCdEf=="):
            with self.subTest(line):
                self.assertEqual(clean_output(line), "[hidden]")

    def test_rulers_and_a_refusal_stay(self):
        text = "---------------------------- ------\n% Unrecognized command\nClock is synchronized, stratum 3, reference is 10.9.0.25"
        self.assertEqual(clean_output(text), text)


if __name__ == "__main__":
    unittest.main()
