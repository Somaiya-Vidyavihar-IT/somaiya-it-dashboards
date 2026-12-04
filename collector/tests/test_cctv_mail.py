"""CCTV emails: the Email Config tab, the switch, each rule, recipients, test mode, outbox and limits.

All names and addresses are invented; no mail server is contacted (a fake sender records the messages).
"""
import re
import tempfile
import unittest
from datetime import datetime, timedelta, timezone

from netmon import cctv, cctv_mail, config
from netmon.store import Store

T0 = datetime(2026, 11, 14, 4, 0, tzinfo=timezone.utc)  # 09:30 IST
SHEET_ID = "1AbCdEfGhIjKlMnOpQrStUvWxYz_0123456789"
EMAIL_ROWS = [["Emails", "On"], [],
              ["Institute Name", "IT SPOC", "CC", "CC", "Escalation"],
              ["Lab", "spoc@somaiya.edu", "cc1@somaiya.edu", "partner@example.com", "head@somaiya.edu"],
              ["Hall", "hall@somaiya.edu"]]


def make_cfg(data_dir, **extra):
    cc = {"source": "sheet", "sheet_id": SHEET_ID, "sheet_tabs": ["Lab", "Hall"], "email_team": ["net@somaiya.edu"]}
    cc.update(extra)
    return config.validate({"collector": {"switch_username": "u", "data_dir": data_dir},
                            "subnets": [{"cidr": "192.0.2.0/24"}], "cctv": cc})


def text(msg):
    return msg.get_body(("plain",)).get_content()


def html_part(msg):
    return msg.get_body(("html",)).get_content()


def dev(ip, kind="camera", tab="Lab", nvr="Lab NVR (192.0.2.1)", name=None):
    return {"ip": ip, "kind": kind, "tab": tab, "name": name or f"{tab} {kind} {ip}", "nvr": None if kind == "nvr" else nvr}


class World:
    """Devices whose state the test changes round by round; builds the snapshot process() sees."""

    def __init__(self, devices):
        self.devs = {d["ip"]: dict(d) for d in devices}
        self.down = {}   # ip -> (since, fails)

    def set_down(self, ip, now):
        since, fails = self.down.get(ip, (now, 0))
        self.down[ip] = (since, fails + 1)

    def set_up(self, ip):
        self.down.pop(ip, None)

    def snap(self, now, rows=EMAIL_ROWS):
        out = []
        for ip, d in self.devs.items():
            x = dict(d)
            if ip in self.down:
                since, fails = self.down[ip]
                x.update(status="down", downSince=since.isoformat().replace("+00:00", "Z"), downSinceExact=True,
                         downHours=round((now - since).total_seconds() / 3600, 1), failedChecks=fails)
            else:
                x.update(status="up", downSince=None, downSinceExact=None, downHours=None, failedChecks=0)
            out.append(x)
        email_cfg = cctv_mail.parse_email_config(rows, "Email Config", None, ["Lab", "Hall"])
        return {"devices": out, "emailConfig": email_cfg, "sheetProblems": list(email_cfg["problems"]),
                "sheetError": None, "sheetReadAt": None}


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cfg = make_cfg(self.tmp.name)
        self.store = Store(self.tmp.name)
        self.sent, self.fail = [], False
        self.world = World([dev("192.0.2.1", "nvr", name="Lab NVR")] + [dev(f"192.0.2.{i}") for i in range(10, 20)]
                           + [dev("198.51.100.1", "nvr", tab="Hall", name="Hall NVR"), dev("198.51.100.2", tab="Hall", nvr="Hall NVR (198.51.100.1)")])

    def tearDown(self):
        self.tmp.cleanup()

    def send(self, msgs):
        if self.fail:
            raise OSError("relay unreachable")
        self.sent.extend(msgs)

    def round(self, now, rows=EMAIL_ROWS):
        return cctv_mail.process(self.cfg, self.store, self.world.snap(now, rows), now=now, send=self.send)

    def kinds(self):
        return [m["X-Netmon-Kind"] for m in self.sent]


class EmailConfigTab(unittest.TestCase):
    def test_layout_switch_and_problems(self):
        rows = [["Emails", " test "], [], ["Institute Name", "IT SPOC", "CC", "CC", "Escalation", ""],
                ["Lab", "A@Somaiya.edu", "b@somaiya.edu", "two@x.com, three@x.com", "head@somaiya.edu", "orphan@x.com"],
                ["Lab", "dup@somaiya.edu"], ["Hall", "", "cc@somaiya.edu"]]
        out = cctv_mail.parse_email_config(rows, "Email Config", None, ["Lab", "Hall", "Gym"])
        self.assertEqual(out["mode"], "test")
        self.assertEqual(out["sites"]["Lab"], {"to": ["a@somaiya.edu"], "cc": ["b@somaiya.edu"], "escalation": ["head@somaiya.edu"]})
        issues = [p["issue"] for p in out["problems"]]
        self.assertIn("not one valid email address (one address per cell)", issues)
        self.assertIn("this column has no IT SPOC, CC or Escalation header", issues)
        self.assertTrue(any("listed twice" in i for i in issues))
        self.assertTrue(any(i.startswith("Hall is monitored but has no IT SPOC") for i in issues))
        self.assertTrue(any(i.startswith("Gym is monitored") for i in issues))

    def test_vendor_and_svv_spoc_columns(self):
        rows = [["Emails", "On"], ["Institute Name", "IT SPOC", "Vendor", "SVV IT SPOC", "Escalation 1", "escalation 2"],
                ["VTI", "a@somaiya.edu", "v@example.com", "b@somaiya.edu", "e1@somaiya.edu", "e2@somaiya.edu"]]
        out = cctv_mail.parse_email_config(rows, monitored=["VTI"])
        self.assertEqual(out["sites"]["VTI"], {"to": ["a@somaiya.edu", "b@somaiya.edu"], "cc": ["v@example.com"],
                                               "escalation": ["e1@somaiya.edu", "e2@somaiya.edu"]})
        self.assertEqual(out["problems"], [])

    def test_switch_defaults_to_off(self):
        for rows in (None, [["Institute Name", "IT SPOC"]], [["Emails", "Yes"], ["Institute Name", "IT SPOC"]],
                     [["Emails", ""], ["Institute Name", "IT SPOC"]]):
            self.assertEqual(cctv_mail.parse_email_config(rows)["mode"], "off", rows)

    def test_monitor_column(self):
        rows = [["Emails", "Off"], ["Institute Name", "Monitor", "IT SPOC"],
                ["Lab", " YES ", "a@somaiya.edu"], ["Hall", "no", "h@somaiya.edu"], ["Gym", "", "g@somaiya.edu"],
                ["Pool", "maybe", "p@somaiya.edu"], ["Lab", "No", "dup@somaiya.edu"]]
        out = cctv_mail.parse_email_config(rows)
        self.assertEqual((out["monitorColumn"], out["monitor"]), (True, ["Lab"]))
        self.assertEqual(out["sites"]["Lab"]["to"], ["a@somaiya.edu"], "the Monitor cell is not an address")
        issues = [(p["row"], p["issue"], p["text"]) for p in out["problems"]]
        self.assertIn((6, "Monitor must be Yes or No (treated as No)", "maybe"), issues)
        self.assertFalse(any("no IT SPOC, CC or Escalation header" in i for _, i, _ in issues))
        self.assertTrue(any("listed twice" in i for _, i, _ in issues), "second Lab row (No) is ignored")

    def test_no_monitor_column(self):
        out = cctv_mail.parse_email_config([["Emails", "On"], ["Institute Name", "IT SPOC"], ["Lab", "a@somaiya.edu"]])
        self.assertEqual((out["monitorColumn"], out["monitor"]), (False, []))
        self.assertEqual((cctv_mail.parse_email_config(None)["monitorColumn"], cctv_mail.parse_email_config(None)["monitor"]), (False, []))

    def test_monitor_header_is_narrow(self):
        rows = [["Emails", "Off"], ["Institute Name", "Monitoring SPOC", "IT SPOC"], ["Lab", "mon@somaiya.edu", "a@somaiya.edu"]]
        out = cctv_mail.parse_email_config(rows)
        self.assertFalse(out["monitorColumn"], "an address column whose header starts with Monitor is not the Monitor column")
        self.assertEqual(out["sites"]["Lab"]["to"], ["mon@somaiya.edu", "a@somaiya.edu"])
        self.assertEqual(out["problems"], [])
        for head in ("Monitor?", " MONITOR ", "Monitoring"):
            out = cctv_mail.parse_email_config([["Institute Name", head, "IT SPOC"], ["Lab", "Yes", "a@somaiya.edu"]])
            self.assertEqual((out["monitorColumn"], out["monitor"], out["sites"]["Lab"]["to"]), (True, ["Lab"], ["a@somaiya.edu"]), head)
        for head in ("Monitor team email", "Monitor CC", "Monitor escalation"):
            self.assertFalse(cctv_mail.parse_email_config([["Institute Name", head]])["monitorColumn"], head)

    def test_recording_hours_column(self):
        rows = [["Emails", "Test"], ["Institute Name", "IT SPOC", "Recording hours"],
                ["Lab", "a@somaiya.edu", "Mon-Sat 10:30-17:10"], ["Hall", "h@somaiya.edu", "24x7"],
                ["Gym", "g@somaiya.edu", ""], ["Pool", "p@somaiya.edu", "office time"], ["Yard", "y@somaiya.edu", "22:00-06:00"]]
        out = cctv_mail.parse_email_config(rows)
        self.assertEqual(out["recordingHours"]["Lab"], {"days": [0, 1, 2, 3, 4, 5], "start": "10:30", "end": "17:10"})
        self.assertEqual(out["recordingHours"]["Yard"], {"days": [0, 1, 2, 3, 4, 5, 6], "start": "22:00", "end": "06:00"})
        self.assertNotIn("Hall", out["recordingHours"]); self.assertNotIn("Gym", out["recordingHours"])
        self.assertNotIn("Pool", out["recordingHours"])
        self.assertIn((6, "Recording hours not understood (treated as all day)", "office time"),
                      [(p["row"], p["issue"], p["text"]) for p in out["problems"]])
        self.assertEqual(out["sites"]["Lab"]["to"], ["a@somaiya.edu"], "the hours cell is not an address")

    def test_parse_hours_days(self):
        self.assertEqual(cctv_mail.parse_hours("Mon-Fri,Sat 09:00-13:00")["days"], [0, 1, 2, 3, 4, 5])
        self.assertEqual(cctv_mail.parse_hours("sun 08:00-12:00")["days"], [6])
        self.assertIsNone(cctv_mail.parse_hours(" 24X7 "))

    def test_parse_hours_wrap_and_invalid(self):
        self.assertEqual(cctv_mail.parse_hours("Sat-Mon 09:00-13:00")["days"], [0, 5, 6])
        for bad in ("10:00-10:00", "25:00-26:00", "Foo 09:00-10:00", "09:00", "Mon-Fri", "10:00-24:00"):
            with self.assertRaises(ValueError, msg=bad):
                cctv_mail.parse_hours(bad)

    def test_recording_hours_of_an_ignored_row_and_no_column(self):
        rows = [["Institute Name", "IT SPOC", "Recording hours"], ["Lab", "a@somaiya.edu", "09:00-13:00"],
                ["Lab", "b@somaiya.edu", "10:00-14:00"]]
        self.assertEqual(cctv_mail.parse_email_config(rows)["recordingHours"], {"Lab": {"days": [0, 1, 2, 3, 4, 5, 6], "start": "09:00", "end": "13:00"}})
        self.assertEqual(cctv_mail.parse_email_config(None)["recordingHours"], {})


class Rules(Base):
    def test_first_run_is_quiet_then_nvr_down_after_two_checks_and_back_up(self):
        self.world.set_down("192.0.2.15", T0)  # already down before emails start: no urgent mail
        self.world.set_down("192.0.2.15", T0)
        self.round(T0)
        self.assertEqual(self.sent, [])
        t = T0 + timedelta(minutes=5)
        self.world.set_down("192.0.2.1", t)
        self.round(t)
        self.assertEqual(self.sent, [], "one failed check is not enough for an NVR")
        t += timedelta(minutes=5)
        self.world.set_down("192.0.2.1", t)
        self.round(t)
        self.assertEqual(self.kinds(), ["nvr-down"])
        m = self.sent[0]
        self.assertEqual(m["To"], "spoc@somaiya.edu")
        self.assertEqual(m["Cc"], "cc1@somaiya.edu, partner@example.com, net@somaiya.edu", "partner gets full mails")
        self.assertNotIn("head@somaiya.edu", m["Cc"], "escalation contacts only get escalations")
        self.assertIn("192.0.2.1", text(m))
        self.assertIn("10 listed under it", text(m))
        self.world.set_down("192.0.2.1", t + timedelta(minutes=5))
        self.round(t + timedelta(minutes=5))
        self.assertEqual(len(self.sent), 1, "never twice for the same outage")
        self.world.set_up("192.0.2.1")
        self.round(t + timedelta(minutes=80))
        self.assertEqual(self.kinds(), ["nvr-down", "nvr-up"])
        self.assertIn("back up after 1 h 25 min", self.sent[1]["Subject"])

    def test_mass_outage_one_mail_and_recovery(self):
        self.round(T0)
        t = T0 + timedelta(minutes=5)
        for i in range(10, 15):
            self.world.set_down(f"192.0.2.{i}", t)
        self.round(t)
        self.assertEqual(self.kinds(), ["mass-down"])
        self.assertIn("5 cameras down at once", self.sent[0]["Subject"])
        for i in range(10, 15):
            self.world.set_up(f"192.0.2.{i}")
        self.round(t + timedelta(minutes=40))
        self.assertEqual(self.kinds(), ["mass-down", "mass-up"])

    def test_site_switched_off_during_a_mass_outage_gets_no_back_up_mail(self):
        for i in range(3, 6):
            self.world.devs[f"198.51.100.{i}"] = dev(f"198.51.100.{i}", tab="Hall", nvr="Hall NVR (198.51.100.1)")
        self.round(T0)
        t = T0 + timedelta(minutes=5)
        for i in range(2, 6):
            self.world.set_down(f"198.51.100.{i}", t)
        self.round(t)
        self.assertEqual(self.kinds(), ["mass-down"])
        self.assertIn("Hall", self.store.read(*cctv_mail.STATE_FILE)["mass"])
        # Hall set to Monitor = No while its cameras are still down: its devices leave the snapshot.
        self.world.devs = {ip: d for ip, d in self.world.devs.items() if d["tab"] != "Hall"}
        self.round(t + timedelta(minutes=15))
        self.assertEqual(self.kinds(), ["mass-down"], "no false 'cameras back up' mail for a site no longer monitored")
        self.assertNotIn("Hall", self.store.read(*cctv_mail.STATE_FILE)["mass"])

    def test_single_camera_only_in_the_daily_report(self):
        self.round(T0)  # first run at 09:30 IST: the first report is tomorrow
        t = T0 + timedelta(hours=1)
        self.world.set_down("192.0.2.12", t)
        self.round(t)
        self.assertEqual(self.sent, [])
        morning = T0 + timedelta(hours=23, minutes=35)  # next day 09:05 IST
        self.round(morning)
        self.assertEqual(self.kinds(), ["daily"], "only Lab has something to report")
        body = text(self.sent[0])
        self.assertIn("1 down now, 1 went down", body)
        self.assertEqual(self.sent[0]["To"], "spoc@somaiya.edu")
        self.assertNotIn("net@somaiya.edu", self.sent[0]["Cc"] or "", "the team is not copied on daily reports")
        self.round(morning + timedelta(minutes=5))
        self.assertEqual(len(self.sent), 1, "one report a day")

    def test_escalation_48h_then_7_days(self):
        self.round(T0)
        t = T0 + timedelta(minutes=5)
        self.world.set_down("192.0.2.13", t)
        self.round(t)
        self.round(t + timedelta(hours=49))
        esc = [m for m in self.sent if m["X-Netmon-Kind"] == "escalation-48h"]
        self.assertEqual(len(esc), 1)
        self.assertIn("head@somaiya.edu", esc[0]["Cc"])
        self.assertIn("more than 2 days", esc[0]["Subject"])
        self.round(t + timedelta(hours=50))
        self.round(t + timedelta(days=7, hours=1))
        self.assertEqual([m["X-Netmon-Kind"] for m in self.sent if m["X-Netmon-Kind"].startswith("escalation")],
                         ["escalation-48h", "escalation-7d"])


class SwitchAndDelivery(Base):
    def test_test_mode_goes_only_to_the_team(self):
        rows = [["Emails", "Test"]] + EMAIL_ROWS[1:]
        self.round(T0, rows)
        t = T0 + timedelta(minutes=5)
        self.world.set_down("192.0.2.1", t)
        self.world.set_down("192.0.2.1", t)
        self.round(t, rows)
        m = self.sent[0]
        self.assertEqual((m["To"], m["Cc"]), ("net@somaiya.edu", None))
        self.assertTrue(m["Subject"].startswith("[TEST] [CCTV] Lab: NVR down"))
        self.assertIn("To: spoc@somaiya.edu", text(m))

    def test_off_sends_nothing_and_does_not_flood_when_switched_on(self):
        off = [["Emails", "Off"]] + EMAIL_ROWS[1:]
        self.round(T0, off)
        t = T0 + timedelta(minutes=5)
        self.world.set_down("192.0.2.1", t)
        self.world.set_down("192.0.2.1", t)
        status = self.round(t, off)
        self.assertEqual((self.sent, status["mode"]), ([], "off"))
        self.round(t + timedelta(minutes=5))  # switched On: that NVR outage was already handled while Off
        self.assertEqual(self.sent, [])

    def test_outbox_retries_after_a_failed_send(self):
        self.round(T0)
        self.fail = True
        t = T0 + timedelta(minutes=5)
        self.world.set_down("192.0.2.1", t)
        self.world.set_down("192.0.2.1", t)
        status = self.round(t)
        self.assertEqual((status["waiting"], "relay unreachable" in status["lastError"]), (1, True))
        self.fail = False
        status = self.round(t + timedelta(minutes=5))
        self.assertEqual((self.kinds(), status["waiting"], status["lastError"]), (["nvr-down"], 0, None))

    def test_hourly_limit_holds_extra_urgent_mails(self):
        self.cfg["cctv"]["urgent_per_site_hour"] = 1
        self.world.devs["192.0.2.2"] = dev("192.0.2.2", "nvr", name="Lab NVR 2")
        self.round(T0)
        t = T0 + timedelta(minutes=5)
        for ip in ("192.0.2.1", "192.0.2.2"):
            self.world.set_down(ip, t)
            self.world.set_down(ip, t)
        self.round(t)
        self.assertEqual(self.kinds(), ["nvr-down"])
        self.round(T0 + timedelta(hours=23, minutes=35))
        self.assertIn("held back", text(self.sent[-1]))

    def test_subject_cannot_carry_extra_headers(self):
        self.world.devs["192.0.2.1"]["name"] = "Lab NVR\r\nBcc: attacker@example.com"
        self.round(T0)
        t = T0 + timedelta(minutes=5)
        self.world.set_down("192.0.2.1", t)
        self.world.set_down("192.0.2.1", t)
        self.round(t)
        self.assertNotIn("\n", self.sent[0]["Subject"])
        self.assertIsNone(self.sent[0]["Bcc"])

    def test_failure_mail_after_an_hour_once_a_day(self):
        self.round(T0, [["Emails", "Test"]] + EMAIL_ROWS[1:])
        for minutes in (5, 30, 70, 90):
            cctv_mail.on_failure(self.cfg, self.store, "SheetError: Cannot reach Google", now=T0 + timedelta(minutes=minutes),
                                 send=self.send)
        self.assertEqual(self.kinds(), ["system"])
        self.assertIn("stopped checking", self.sent[0]["Subject"])
        self.assertEqual(self.sent[0]["To"], "net@somaiya.edu")


class Layout(Base):
    def test_html_follows_the_network_team_alert_layout(self):
        self.round(T0)
        t = T0 + timedelta(minutes=5)
        self.world.set_down("192.0.2.1", t)
        self.world.set_down("192.0.2.1", t)
        self.round(t)
        m = self.sent[0]
        self.assertEqual(m.get_content_type(), "multipart/alternative")
        h = html_part(m)
        for piece in ("Dear Lab IT Team,", "<th", "Device Type", "IP Address", "Location", "Status", "Down Since",
                      "192.0.2.1", ">NVR</span>", "color:#ee1c24;font-weight:bold\">DOWN", "Best Wishes,",
                      "university-logo.png"):
            self.assertIn(piece, h)
        self.assertIn("Dear Lab IT Team,", text(m))
        self.world.set_up("192.0.2.1")
        self.round(t + timedelta(minutes=30))
        self.assertIn("color:#1a7f37;font-weight:bold\">UP", html_part(self.sent[1]))

    def test_sheet_text_is_escaped_and_test_banner_shown(self):
        self.world.devs["192.0.2.12"]["name"] = "Gate <script>alert(1)</script> & lobby"
        rows = [["Emails", "Test"]] + EMAIL_ROWS[1:]
        self.round(T0, rows)
        self.world.set_down("192.0.2.12", T0 + timedelta(hours=1))
        self.round(T0 + timedelta(hours=1), rows)
        self.round(T0 + timedelta(hours=23, minutes=35), rows)
        h = html_part(self.sent[-1])
        self.assertNotIn("<script>", h)
        self.assertIn("Gate &lt;script&gt;alert(1)&lt;/script&gt; &amp; lobby", h)
        self.assertIn("TEST MODE", h)
        self.assertIn("To: spoc@somaiya.edu", h)
        self.assertIn("NVR: Lab NVR (192.0.2.1)", h)

    def test_old_outbox_items_without_html_still_send(self):
        msg = cctv_mail.build_message(self.cfg["cctv"], {"id": "<x@somaiya.edu>", "kind": "daily", "to": ["a@somaiya.edu"],
                                                         "cc": [], "subject": "s", "body": "plain only"})
        self.assertEqual((msg.get_content_type(), msg.get_content().strip()), ("text/plain", "plain only"))



class PollIntegration(Base):
    def test_poll_once_runs_the_rules_and_reports_status(self):
        world = self.world
        orig = cctv.__dict__.get("_emails")
        import netmon.cctv_sheet as cs
        real = cs.collect_sheet
        cs.collect_sheet = lambda cfg, store, now=None: dict(world.snap(now), schema=1, source="sheet", generatedAt="x",
                                                             nodesRead=13, summary={"cameras": {"total": 11}, "nvrs": {"total": 2}})
        try:
            st = cctv.poll_once(self.cfg, self.store, mailer=self.send, clock=lambda: T0)
        finally:
            cs.collect_sheet = real
        self.assertTrue(st["ok"])
        email = self.store.read("cctv.json")["email"]
        self.assertEqual((email["mode"], email["sites"]["Lab"]), ("on", {"to": 1, "cc": 2, "escalation": 1}))
        self.assertIsNotNone(orig)


if __name__ == "__main__":
    unittest.main()


class RecordingMail(Base):
    """Recording sections in the daily report, the 7-day recording escalation and the system email lines."""

    def setUp(self):
        super().setUp()
        self.rec = {"enabled": True, "generatedAt": "2026-11-14T04:00:00Z", "stale": False,
                    "notOnNvr": [], "notInSheet": [], "recordedTwice": [], "problems": []}

    def cam(self, ip, verdict, days=0, since="2026-11-10T04:00:00Z", **extra):
        r = {"verdict": verdict, "nvr": "192.0.2.1", "nvrName": "Lab NVR", "channel": 1, "places": 1, "coveragePct": 40,
             "longestGapMin": 300, "since": since, "faultDays": days, "stale": False}
        r.update(extra)
        self.world.devs[ip]["recording"] = r

    def round(self, now, rows=EMAIL_ROWS):
        snap = self.world.snap(now, rows)
        if self.rec is not None:
            snap["recording"] = self.rec
        return cctv_mail.process(self.cfg, self.store, snap, now=now, send=self.send)

    def daily(self):
        self.round(T0)
        self.round(T0 + timedelta(hours=23, minutes=35))
        return [m for m in self.sent if m["X-Netmon-Kind"] == "daily" and "Lab" in m["Subject"]]

    @staticmethod
    def titles(msg):
        return re.findall(r"^([^\n-][^\n]*?):\n- ", text(msg), re.M)

    def test_daily_has_recording_sections(self):
        self.cam("192.0.2.10", "not-recording", 4)
        self.cam("192.0.2.11", "gaps", 0)
        self.world.devs["192.0.2.1"]["recordingCheck"] = {"status": "ok", "retentionDays": 12.4, "retentionPlus": False,
                                                          "disksOk": False, "clockOffsetMin": -5.1}
        self.rec["notOnNvr"] = [{"tab": "Lab", "ip": "192.0.2.12", "name": "Lab cam 12", "row": 9}]
        self.rec["notInSheet"] = [{"tab": "Lab", "nvr": "192.0.2.1", "nvrName": "Lab NVR", "channel": 7,
                                   "name": "Spare", "ip": "192.0.2.77"}]
        msgs = self.daily()
        self.assertEqual(len(msgs), 1)
        self.assertEqual(self.titles(msgs[0]), ["Not recording (oldest first)", "Recording gaps", "NVR problems",
                                                "Sheet and NVR don't match"])
        body = text(msgs[0])
        self.assertIn("keeps 12 d, needs 15 d", body)
        self.assertIn("disk fault", body)
        self.assertIn("clock 5.1 min slow", body)
        self.assertIn("in the sheet, on no NVR", body)
        self.assertIn("on NVR Lab NVR channel 7, not in the sheet", body)
        self.assertIn("NOT RECORDING", body)
        self.assertIn("#b45309", html_part(msgs[0]))

    def test_retention_days_floored_and_unknown_values_left_out(self):
        self.cam("192.0.2.11", "gaps", 0, coveragePct=None)
        self.world.devs["192.0.2.1"]["recordingCheck"] = {"status": "ok", "retentionDays": 14.6, "retentionPlus": False,
                                                          "shortRetention": True, "disksOk": True, "clockOffsetMin": 0}
        self.world.devs["198.51.100.1"]["recordingCheck"] = {"status": "ok", "retentionDays": None,
                                                             "shortRetention": True, "disksOk": False}
        body = "\n".join(text(m) for m in self.daily() + [m for m in self.sent if "Hall" in m["Subject"]])
        self.assertIn("keeps 14 d, needs 15 d", body)
        self.assertNotIn("keeps 15 d", body)
        self.assertNotIn("keeps 0 d", body)
        self.assertIn("disk fault", body)
        self.assertNotIn("None", body)
        self.assertIn("longest gap 5 h", body)

    def test_one_camera_one_line(self):
        self.cam("192.0.2.10", "not-recording", 4)
        self.rec["notOnNvr"] = [{"tab": "Lab", "ip": "192.0.2.10", "name": "x", "row": 9}]
        self.world.set_down("192.0.2.10", T0)
        msgs = self.daily()
        self.assertEqual(self.titles(msgs[0]), ["Down now (oldest first)"])
        self.assertEqual(text(msgs[0]).count("CCTV 192.0.2.10 "), 1)

    def test_not_on_nvr_beats_not_recording(self):
        self.cam("192.0.2.12", "not-recording", 4)
        self.rec["notOnNvr"] = [{"tab": "Lab", "ip": "192.0.2.12", "name": "x", "row": 9}]
        msgs = self.daily()
        self.assertEqual(self.titles(msgs[0]), ["Sheet and NVR don't match"])
        self.assertEqual(text(msgs[0]).count("192.0.2.12"), 1)

    def test_report_sent_for_recording_issue_only(self):
        self.cam("192.0.2.10", "not-recording", 2)
        msgs = self.daily()
        self.assertEqual(len(msgs), 1)
        self.assertEqual(self.titles(msgs[0]), ["Not recording (oldest first)"])

    def test_no_recording_issue_no_report(self):
        self.cam("192.0.2.10", "ok")
        self.cam("192.0.2.11", "motion")
        self.assertEqual(self.daily(), [])

    def test_unreachable_nvr_not_in_entity_report(self):
        self.world.devs["192.0.2.1"]["recordingCheck"] = {"status": "unreachable", "retentionDays": 3, "disksOk": False}
        self.assertEqual(self.daily(), [])

    def test_rows_max(self):
        self.cfg = make_cfg(self.tmp.name, report_rows_max=2)
        for i in range(10, 15):
            self.cam(f"192.0.2.{i}", "not-recording", 3)
        body = text(self.daily()[0])
        self.assertEqual(body.count("NOT RECORDING"), 2)
        self.assertIn("and 3 more — see the dashboard", body)

    def test_recording_escalation_once(self):
        self.cam("192.0.2.10", "not-recording", 7)
        self.round(T0)
        esc = [m for m in self.sent if m["X-Netmon-Kind"] == "escalation-recording"]
        self.assertEqual(len(esc), 1)
        self.assertEqual(esc[0]["Subject"], "[CCTV] Lab escalation: 1 camera(s) not recording for 7+ days")
        self.assertIn("head@somaiya.edu", esc[0]["Cc"])
        self.assertIn("net@somaiya.edu", esc[0]["Cc"])
        self.assertIn("192.0.2.10", text(esc[0]))
        self.round(T0 + timedelta(minutes=5))
        self.assertEqual(self.kinds().count("escalation-recording"), 1)

    def test_below_threshold_no_escalation(self):
        self.cam("192.0.2.10", "not-recording", 6)
        self.round(T0)
        self.assertEqual(self.sent, [])

    def test_escalation_resets_after_fix(self):
        self.cam("192.0.2.10", "not-recording", 7)
        self.round(T0)
        self.cam("192.0.2.10", "ok")
        self.round(T0 + timedelta(minutes=5))
        self.assertNotIn("192.0.2.10", self.store.read(*cctv_mail.STATE_FILE)["recording"])
        self.cam("192.0.2.10", "not-recording", 7)
        self.round(T0 + timedelta(minutes=10))
        self.assertEqual(self.kinds().count("escalation-recording"), 2)

    def test_ping_down_never_recording_escalated(self):
        self.cam("192.0.2.10", "not-recording", 9)
        self.world.set_down("192.0.2.10", T0)
        self.round(T0)
        self.assertNotIn("escalation-recording", self.kinds())

    def test_stale_camera_not_escalated(self):
        self.cam("192.0.2.10", "not-recording", 9, stale=True)
        self.round(T0)
        self.assertNotIn("escalation-recording", self.kinds())

    def test_stale_snapshot_changes_nothing(self):
        self.cam("192.0.2.10", "not-recording", 9)
        self.round(T0)
        n = len(self.sent)
        self.rec["stale"] = True
        self.cam("192.0.2.11", "not-recording", 9)
        self.round(T0 + timedelta(minutes=5))
        self.assertEqual(len(self.sent), n)
        self.assertTrue(self.store.read(*cctv_mail.STATE_FILE)["recording"]["192.0.2.10"]["esc"])

    def test_system_mail_lists_nvr_problems(self):
        self.rec["problems"] = [{"tab": "Lab", "nvr": "Lab NVR (192.0.2.1)", "issue": "NVR refused the login"},
                                {"tab": "", "nvr": "", "issue": "recording results are old"}]
        self.daily()
        sysm = [m for m in self.sent if m["X-Netmon-Kind"] == "system"]
        self.assertEqual(len(sysm), 1)
        self.assertEqual(sysm[0]["Subject"], "[CCTV] Monitoring problems to fix")
        body = text(sysm[0])
        self.assertIn("Recording check:", body)
        self.assertIn("Lab NVR (192.0.2.1) (Lab): NVR refused the login", body)
        self.assertIn("- (-): recording results are old", body)

    def test_recording_off_changes_nothing(self):
        self.cam("192.0.2.10", "not-recording", 9)
        self.world.devs["192.0.2.1"]["recordingCheck"] = {"status": "ok", "retentionDays": 3, "disksOk": False}
        self.rec = {"enabled": False}
        self.assertEqual(self.daily(), [])
        self.assertEqual(self.kinds(), [])
        self.assertNotIn("recording", self.store.read(*cctv_mail.STATE_FILE))
        self.rec = None   # snapshot without the key at all
        self.round(T0 + timedelta(days=3))
        self.assertEqual(self.kinds(), [])
