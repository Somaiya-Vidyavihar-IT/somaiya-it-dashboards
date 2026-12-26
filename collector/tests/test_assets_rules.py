"""IT Asset Register: one asset's facts to NTP status, reason and action. Every host and time is made up."""
import unittest
from datetime import datetime, timedelta, timezone

from netmon.assets_rules import classify, good_check

NOW = datetime(2026, 12, 22, 11, 0, tzinfo=timezone.utc)
APPROVED = {"192.0.2.1", "time.example.org"}


def ago(hours):
    return (NOW - timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M:%SZ")


def sw(ntp="synced", servers=(("192.0.2.1", "in use", False),), off=5, age_h=1):
    return {"readAt": ago(age_h), "ntp": ntp, "offsetSec": off,
            "servers": [{"host": h, "status": s, "default": d} for h, s, d in servers]}


def nvr(off=0.4, age_h=1):
    return {"readAt": ago(age_h), "offsetMin": off}


def judge(check, kind="switch", ntp="Yes", **kw):
    return classify(kind, ntp, False, "", check, APPROVED, NOW, **kw)


def status(check, **kw):
    return judge(check, **kw).status


class Rules(unittest.TestCase):
    def test_every_reason_and_action(self):
        other = [("192.0.2.9", "in use", False)]
        silent = [("192.0.2.1", "down", False)]
        for verdict, want in (
            (judge(sw("not-configured", [])), ("NTP pending", "No time server set", "Set the approved time server")),
            (judge(sw("default-only", [("pool.ntp.org", "down", True)])),
             ("NTP pending", "Only factory time servers set", "Set the approved time server")),
            (judge(sw(servers=other)), ("NTP pending", "Time server not approved",
                                        "Move to an approved time server, or get this one approved")),
            (judge(sw("not-synced", other)), ("NTP pending", "Time server not approved",
                                              "Move to an approved time server, or get this one approved")),
            (judge(sw("not-synced", silent)), ("Not synced", "Not syncing to the approved server",
                                               "Check the path to the time server")),
            (judge(sw(off=-420)), ("Not synced", "Clock wrong by 7 minutes", "Check the clock and the time zone")),
            (judge(None), ("Cannot verify", "No good check in 48 hours",
                           "Check that it is on and that netmon can log in")),
            (judge(None, kind="nvr"), ("Cannot verify", "No good check in 48 hours",
                                       "Check that it is on and that netmon can log in")),
            (judge(sw(servers=[])), ("Cannot verify", "Time server not shown by the switch",
                                     "Check the NTP setting by hand")),
            (judge(nvr(), kind="nvr"), ("Cannot verify", "Clock correct, NTP not confirmed",
                                        "Confirm the NTP setting on the recorder")),
            (judge(nvr(-12.2), kind="nvr"), ("Cannot verify", "Clock wrong by 12 minutes",
                                             "Correct the clock and confirm the NTP setting")),
            (judge(None, kind="camera"), ("Cannot verify", "No check yet", "Give read-only access")),
            (judge(None, kind="other"), ("Cannot verify", "No check yet", "Give read-only access")),
            (judge(None, kind="ap", ntp="Under Review"), ("Under review", "NTP support not confirmed",
                                                          "Confirm whether it supports NTP")),
            (classify("other", "No", False, "", None, APPROVED, NOW),
             ("Under review", "Exception reason missing", "Add the exception reason in the register")),
            (classify("other", "No", False, " No NTP client ", None, APPROVED, NOW),
             ("Not applicable", "No NTP client", "")),
            (judge(sw()), ("Compliant", "", "")),
            (classify("other", "Yes", True, "", None, APPROVED, NOW), ("Inactive", "", "")),
        ):
            with self.subTest(want=want):
                self.assertEqual(tuple(verdict), want)

    def test_limits(self):
        self.assertEqual(status(sw(off=120)), "Compliant")
        self.assertEqual(status(sw(off=-121)), "Not synced")
        self.assertEqual(status(sw(age_h=48)), "Compliant")
        self.assertEqual(status(sw(age_h=48.1)), "Cannot verify")
        self.assertEqual(judge(nvr(2.0), kind="nvr").reason, "Clock correct, NTP not confirmed")
        self.assertEqual(judge(nvr(-2.1), kind="nvr").reason, "Clock wrong by 2 minutes")

    def test_a_check_without_a_usable_time_proves_nothing(self):
        for at in ("", None, "yesterday", ago(-24)):  # the last one is a day in the future
            with self.subTest(at=at):
                self.assertEqual(status(dict(sw(), readAt=at)), "Cannot verify")

    def test_factory_defaults_that_are_down_do_not_count(self):
        servers = [("192.0.2.1", "up", False), ("pool.ntp.org", "down", True)]
        self.assertEqual(status(sw(servers=servers)), "Compliant")

    def test_unclear_which_server_needs_all_approved(self):
        self.assertEqual(status(sw(servers=[("192.0.2.1", "up", False), ("192.0.2.9", "up", False)])), "NTP pending")

    def test_the_server_in_use_decides(self):
        self.assertEqual(status(sw(servers=[("192.0.2.1", "answers", False), ("192.0.2.9", "in use", False)])), "NTP pending")
        self.assertEqual(status(sw(servers=[("192.0.2.1", "in use", False), ("192.0.2.9", "answers", False)])), "Compliant")

    def test_when_none_answers_all_listed_must_be_approved(self):
        self.assertEqual(status(sw(servers=[("192.0.2.1", "Down", False), ("192.0.2.9", "no answer", False)])), "NTP pending")
        self.assertEqual(status(sw(servers=[("192.0.2.1", "no answer", False)])), "Compliant")

    def test_server_names_match_in_any_letter_case(self):
        self.assertEqual(status(sw(servers=[("Time.Example.org", "in use", False)])), "Compliant")

    def test_not_synced_with_one_approved_server_among_others(self):
        self.assertEqual(status(sw("not-synced", [("192.0.2.9", "up", False), ("192.0.2.1", "down", False)])), "Not synced")

    def test_an_unapproved_server_comes_before_a_wrong_clock(self):
        self.assertEqual(status(sw(servers=[("192.0.2.9", "in use", False)], off=900)), "NTP pending")

    def test_order(self):  # inactive, then not applicable, then under review, then the check
        self.assertEqual(classify("switch", "No", True, "x", sw(), APPROVED, NOW).status, "Inactive")
        self.assertEqual(classify("switch", "No", False, "No NTP client", sw(), APPROVED, NOW).status, "Not applicable")
        self.assertEqual(classify("switch", "No", False, " ", sw(), APPROVED, NOW).status, "Under review")
        self.assertEqual(classify("camera", "Under Review", False, "", None, APPROVED, NOW).status, "Under review")

    def test_a_person_cannot_make_it_compliant(self):
        v = classify("other", "Yes", False, "", None, APPROVED, NOW, owner_says="Synchronized")
        self.assertEqual((v.status, v.reason), ("Cannot verify", "Reported by owner, not verified"))
        self.assertEqual(v.action, "Give read-only access")

    def test_the_registers_starting_words_are_not_a_report(self):
        for word in ("", " ", "Unknown", "To confirm", "Pending", "Under Review"):
            self.assertEqual(judge(None, kind="other", owner_says=word).reason, "No check yet", word)


class GoodCheck(unittest.TestCase):
    def switch(self, **clock):
        return {"clock": {"readAt": ago(1), "ntp": "synced", "offsetSec": 3, "detail": "x",
                          "servers": [{"host": "192.0.2.1", "status": "in use", "default": False}], **clock}}

    def test_switch(self):
        self.assertEqual(good_check("switch", self.switch()), sw(off=3))
        for ntp in ("not-synced", "not-configured", "default-only"):
            self.assertEqual(good_check("switch", self.switch(ntp=ntp))["ntp"], ntp)

    def test_switch_without_a_usable_answer(self):
        for device in ({}, {"clock": None}, self.switch(ntp="unknown"), self.switch(offsetSec=None),
                       self.switch(offsetSec=True), self.switch(readAt="")):
            self.assertIsNone(good_check("switch", device), device)

    def test_no_server_set_needs_no_clock_reading(self):
        """Otherwise an older Compliant check would outlive the newer answer that no server is set."""
        for ntp in ("not-synced", "not-configured", "default-only"):
            check = good_check("switch", self.switch(ntp=ntp, offsetSec=None))
            self.assertIn(status(check), ("NTP pending", "Not synced"), ntp)

    def test_recorder(self):
        device = {"recordingCheck": {"status": "partial", "checkedAt": ago(1), "clockOffsetMin": -0.4}}
        self.assertEqual(good_check("nvr", device), {"readAt": ago(1), "offsetMin": -0.4})
        for bad in ({}, {"recordingCheck": None}, {"recordingCheck": {"status": "unreachable", "checkedAt": None, "clockOffsetMin": None}},
                    {"recordingCheck": {"checkedAt": None, "clockOffsetMin": 0}}):
            self.assertIsNone(good_check("nvr", bad), bad)

    def test_cameras_and_access_points_have_no_check(self):
        self.assertIsNone(good_check("camera", self.switch()))
        self.assertIsNone(good_check("ap", self.switch()))


if __name__ == "__main__":
    unittest.main()
