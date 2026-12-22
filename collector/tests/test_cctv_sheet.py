"""CCTV sheet mode: parsing the CCTV sheet, service-account sign-in, checks and the collector's own down history.

All rows, names and addresses are invented (documentation ranges); no Google service or device is contacted.
"""
import base64
import json
import tempfile
import unittest
import urllib.parse
from datetime import datetime, timedelta, timezone
from unittest import mock

from netmon import cctv, cctv_sheet, config
from netmon.store import Store

NOW = datetime(2026, 11, 13, 6, 0, tzinfo=timezone.utc)
SHEET_ID = "1AbCdEfGhIjKlMnOpQrStUvWxYz_0123456789"
TABS = ["Lab", "Hall", "Email Config", "Notes"]
EMAIL_ROWS = [[], [], ["Institute Name", "IT SPOC", "Emails", "Campus"], ["Lab", "spoc@somaiya.edu", "Off", "AAA"], ["Hall", "hall@somaiya.edu", "Off", "AAA"]]

SIMPLE = [["Location", "Device Type", "IP"],
          ["Lab block - Dahua Non Poe", "NVR", "192.0.2.10"],
          ["Lab block - Class Room <b>1</b>", "CCTV Camera", "192.0.2.11"],
          ["Lab block - Lobby", "CCTV Camera", " 192.0.2.12 "],
          ["", "", ""],
          ["Lab block - Entrance", "CCTV Camera", "192.0.2.13"]]
WIDE = [["", "", "", "", "", "", "", "", "", ""],
        ["Location", "Particulars", "Model", "Category", "Serial No.", "IP", "Warranty", "Date of Expiry", "Status ", "NVR & CCTV Count"],
        ["Hall - data centre", "NVR-1", "Dahua NVR4216", "Non POE", "SN-1", "198.51.100.1", "5", "24.09.2029", "In Use", "2"],
        ["Hall - Gate", "CCTV Camera", "", "", "", "198.51.100.2", "", "", "", ""],
        ["", "HDD", "4TB", "", "", "", "", "", "", ""],
        ["Hall - Store", "Dome", "", "", "", "198.51.100.3 3", "", "", "", ""],
        ["Hall - Roof", "CCTV Camera", "", "", "", "192.0.2.11", "", "", "", ""],
        ["Hall - Corridor", "", "", "", "", "198.51.100.4", "", "", "", ""],
        ["Hall - Kiosk", "Monitor", "", "", "", "198.51.100.5", "", "", "", ""]]



def campuses():
    return [["Code", "Name"], ["AAA", "North"], ["BBB", "South"]]


def make_cfg(data_dir, **extra):
    cc = {"source": "sheet", "sheet_id": SHEET_ID, "sheet_tabs": ["Lab", "Hall"], "viewers": ["guard@somaiya.edu"]}
    cc.update(extra)
    cfg = config.validate({"collector": {"switch_username": "u", "data_dir": data_dir},
                           "subnets": [{"cidr": "192.0.2.0/24", "institute": "Engineering"}],
                           "campus": {"serves": ["AAA"]}, "cctv": cc})
    cfg["_path"] = "unused"
    return cfg


class Parse(unittest.TestCase):
    def test_both_layouts_types_problems_and_nvr_link(self):
        devices, problems, skipped = cctv_sheet.parse({"Lab": SIMPLE, "Hall": WIDE})
        by_ip = {d["ip"]: d for d in devices}
        self.assertEqual(sorted(by_ip), ["192.0.2.10", "192.0.2.11", "192.0.2.12", "192.0.2.13", "198.51.100.1", "198.51.100.2"])
        self.assertEqual(by_ip["192.0.2.10"]["kind"], "nvr")
        self.assertEqual(by_ip["192.0.2.11"]["name"], "Lab block - Class Room <b>1</b>", "names pass through; the page escapes")
        self.assertEqual(by_ip["192.0.2.12"]["row"], 4, "sheet row numbers are 1-based")
        self.assertEqual(by_ip["192.0.2.13"]["nvr"], "Lab block - Dahua Non Poe (192.0.2.10)", "camera → NVR above it")
        self.assertEqual((by_ip["198.51.100.1"]["model"], by_ip["198.51.100.1"]["serial"], by_ip["198.51.100.1"]["expiry"]),
                         ("Dahua NVR4216", "SN-1", "24.09.2029"))
        self.assertEqual(by_ip["198.51.100.1"]["institute"], "Hall", "the tab is the site")
        self.assertEqual(skipped, 1, "HDD rows are skipped silently")
        issues = {(p["tab"], p["row"]): p["issue"] for p in problems}
        self.assertEqual(issues, {("Hall", 6): "IP missing or not valid", ("Hall", 7): "duplicate IP (also Lab row 3)",
                                  ("Hall", 8): "device type is blank", ("Hall", 9): "unknown device type"})

    def test_missing_header_or_type_column(self):
        _, problems, _ = cctv_sheet.parse({"Empty": [["just", "notes"]], "NoType": [["Location", "IP"], ["x", "192.0.2.1"]]})
        self.assertEqual([p["tab"] for p in problems], ["Empty", "NoType"])

    def test_range_names_are_quoted(self):
        self.assertEqual(cctv_sheet.a1_range("SVV- Security Campus"), "'SVV- Security Campus'!A1:Z3000")
        self.assertEqual(cctv_sheet.a1_range("Bob's"), "'Bob''s'!A1:Z3000")


class ServiceAccount(unittest.TestCase):
    def setUp(self):
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric import rsa
        self.pk = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        pem = self.pk.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                    serialization.NoEncryption()).decode()
        self.key = {"type": "service_account", "client_email": "reader@example.iam.gserviceaccount.com",
                    "private_key": pem, "private_key_id": "kid1", "token_uri": "https://oauth2.googleapis.com/token"}

    def test_assertion_is_signed_and_read_only(self):
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric import padding
        jwt = cctv_sheet.make_assertion(self.key, now=1_800_000_000)
        head, body, sig = jwt.split(".")
        dec = lambda s: base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))
        claims = json.loads(dec(body))
        self.assertEqual(json.loads(dec(head)), {"alg": "RS256", "typ": "JWT", "kid": "kid1"})
        self.assertEqual(claims["scope"], "https://www.googleapis.com/auth/spreadsheets.readonly")
        self.assertEqual((claims["iss"], claims["exp"] - claims["iat"]), (self.key["client_email"], 3600))
        self.pk.public_key().verify(dec(sig), f"{head}.{body}".encode(), padding.PKCS1v15(), hashes.SHA256())

    def test_token_then_batch_get(self):
        seen = []

        def http(req):
            seen.append(req)
            if req.full_url.endswith("/token"):
                form = urllib.parse.parse_qs(req.data.decode())
                self.assertEqual(form["grant_type"], ["urn:ietf:params:oauth:grant-type:jwt-bearer"])
                return {"access_token": "tok"}
            return {"valueRanges": [{"values": SIMPLE}, {}]}
        token = cctv_sheet.access_token(self.key, http=http)
        tabs = cctv_sheet.read_tabs(SHEET_ID, ["Lab", "Hall"], token, http=http)
        self.assertEqual(tabs, {"Lab": SIMPLE, "Hall": []})
        url = seen[1].full_url
        self.assertIn(urllib.parse.quote("'Lab'!A1:Z3000", safe=""), url)
        self.assertEqual(seen[1].get_header("Authorization"), "Bearer tok")

    def test_clear_errors(self):
        def refuse(req):
            raise cctv_sheet.SheetError("Google answered 403: The caller does not have permission")
        with self.assertRaisesRegex(cctv_sheet.SheetError, "Share it with the service account"):
            cctv_sheet.read_tabs(SHEET_ID, ["Lab"], "tok", http=refuse)
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaisesRegex(cctv_sheet.SheetError, "not found"):
                cctv_sheet.load_key(tmp + "/missing.json")
            path = tmp + "/oauth-client.json"
            with open(path, "w", encoding="utf-8") as fh:
                json.dump({"installed": {}}, fh)
            with self.assertRaisesRegex(cctv_sheet.SheetError, "not a Google service account"):
                cctv_sheet.load_key(path)


class Collect(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cfg = make_cfg(self.tmp.name)
        self.store = Store(self.tmp.name)
        self.reads = 0
        self.down = {"192.0.2.12", "198.51.100.2"}

    def tearDown(self):
        self.tmp.cleanup()

    def reader(self, tabs):
        self.reads += 1
        return {t: {"Lab": SIMPLE, "Hall": WIDE}[t] for t in tabs}

    def probe(self, ip):
        return None if ip in self.down else 3

    def collect(self, now):
        return cctv_sheet.collect_sheet(self.cfg, self.store, now=now, reader=self.reader, probe=self.probe,
                                        email_reader=lambda: EMAIL_ROWS, campus_reader=campuses,
                                        lister=lambda: TABS)

    def test_status_history_escalation(self):
        snap = self.collect(NOW)
        d = {x["ip"]: x for x in snap["devices"]}
        self.assertEqual((snap["source"], snap["nodesRead"], snap["summary"]["sheetProblems"]), ("sheet", 6, 4))
        self.assertEqual((d["192.0.2.11"]["status"], d["192.0.2.11"]["rttMs"]), ("up", 3))
        self.assertEqual((d["192.0.2.12"]["status"], d["192.0.2.12"]["downSinceSource"]), ("down", "first-seen"),
                         "already down at the first check: only 'at least since'")
        self.assertEqual(snap["summary"]["cameras"]["down"], 2)
        self.assertEqual([i["name"] for i in snap["institutes"]], ["Hall", "Lab"])
        # An up camera stops answering: exact (observed) start; 49 h later it is escalated.
        self.down.add("192.0.2.13")
        later = NOW + timedelta(minutes=5)
        d = {x["ip"]: x for x in self.collect(later)["devices"]}
        self.assertEqual((d["192.0.2.13"]["downSinceSource"], d["192.0.2.13"]["downSince"]), ("observed", "2026-11-13T06:05:00Z"))
        self.assertEqual(d["192.0.2.12"]["downSince"], "2026-11-13T06:00:00Z", "kept, not reset")
        d = {x["ip"]: x for x in self.collect(later + timedelta(hours=49))["devices"]}
        self.assertTrue(d["192.0.2.13"]["escalated"])
        self.assertEqual(self.reads, 2, "the sheet is re-read only every sheet_minutes (15)")
        # Recovery clears the history.
        self.down.discard("192.0.2.13")
        self.collect(later + timedelta(hours=50))
        self.assertNotIn("192.0.2.13", self.store.read(*cctv_sheet.REACH_FILE)["down"])

    def test_sheet_failure_keeps_last_copy_or_fails_clearly(self):
        def broken(tabs):
            raise cctv_sheet.SheetError("Cannot reach Google")
        with self.assertRaisesRegex(cctv_sheet.SheetError, "no earlier copy"):
            cctv_sheet.collect_sheet(self.cfg, self.store, now=NOW, reader=broken, probe=self.probe,
                                     email_reader=lambda: EMAIL_ROWS, campus_reader=campuses, lister=lambda: TABS)
        self.collect(NOW)
        snap = cctv_sheet.collect_sheet(self.cfg, self.store, now=NOW + timedelta(hours=1), reader=broken, probe=self.probe,
                                        email_reader=lambda: EMAIL_ROWS, campus_reader=campuses, lister=lambda: TABS)
        self.assertEqual((snap["nodesRead"], snap["sheetReadAt"]), (6, "2026-11-13T06:00:00Z"))
        self.assertIn("Cannot reach Google", snap["sheetError"])

    def test_changed_tab_list_forces_a_reread(self):
        self.collect(NOW)
        self.cfg["cctv"]["sheet_tabs"] = ["Lab"]
        self.reader = lambda tabs: {"Lab": SIMPLE}
        snap = cctv_sheet.collect_sheet(self.cfg, self.store, now=NOW + timedelta(minutes=1), reader=self.reader,
                                        probe=self.probe, email_reader=lambda: EMAIL_ROWS, campus_reader=campuses, lister=lambda: TABS)
        self.assertEqual(snap["nodesRead"], 4)

    def test_monitor_column_switches_tabs_without_a_restart(self):
        rows = [[], ["Institute Name", "Monitor", "IT SPOC", "Emails", "Campus"], ["Lab", "Yes", "a@somaiya.edu", "Off", "AAA"], ["Hall", "No", "h@somaiya.edu", "Off", "AAA"]]
        snap = cctv_sheet.collect_sheet(self.cfg, self.store, now=NOW, reader=self.reader, probe=self.probe,
                                        email_reader=lambda: rows, campus_reader=campuses, lister=lambda: ["Lab", "Hall"])
        self.assertEqual((snap["rules"]["sheetTabs"], snap["rules"]["tabsFrom"], snap["nodesRead"]), (["Lab"], "email-config", 4))
        rows[3][1] = "Yes"
        snap = cctv_sheet.collect_sheet(self.cfg, self.store, now=NOW + timedelta(minutes=16), reader=self.reader,
                                        probe=self.probe, email_reader=lambda: rows, campus_reader=campuses, lister=lambda: ["Lab", "Hall"])
        self.assertEqual(snap["rules"]["sheetTabs"], ["Lab", "Hall"], "picked up at the next sheet read")

    def test_missing_tab_does_not_stop_the_others_and_lister_failure_is_harmless(self):
        rows = [["Institute Name", "Monitor", "Campus"], ["Lab", "Yes", "AAA"], ["Typo", "Yes", "AAA"]]
        snap = cctv_sheet.collect_sheet(self.cfg, self.store, now=NOW, reader=self.reader, probe=self.probe,
                                        email_reader=lambda: rows, campus_reader=campuses, lister=lambda: ["Lab", "Hall"])
        self.assertEqual(snap["rules"]["sheetTabs"], ["Lab"])
        self.assertIn("Monitor = Yes but there is no tab named Typo", [p["issue"] for p in snap["sheetProblems"]])

        def boom():
            raise cctv_sheet.SheetError("Cannot reach Google")
        rows[2][1] = "No"
        snap = cctv_sheet.collect_sheet(self.cfg, self.store, now=NOW + timedelta(minutes=16), reader=self.reader,
                                        probe=self.probe, email_reader=lambda: rows, campus_reader=campuses, lister=boom)
        self.assertEqual((snap["rules"]["sheetTabs"], snap["sheetError"]), (["Lab"], None))

    def test_monitor_column_without_a_usable_yes_falls_back_to_config_tabs(self):
        rows = [["Institute Name", "Monitor", "Campus"], ["Typo", "Yes", "AAA"], ["Lab", "No", "AAA"], ["Hall", "No", "AAA"]]
        snap = cctv_sheet.collect_sheet(self.cfg, self.store, now=NOW, reader=self.reader, probe=self.probe,
                                        email_reader=lambda: rows, campus_reader=campuses, lister=lambda: ["Lab", "Hall"])
        self.assertEqual((snap["rules"]["tabsFrom"], snap["rules"]["sheetTabs"]), ("config", ["Lab", "Hall"]))
        self.assertIn("no entity is marked Monitor = Yes; using cctv.sheet_tabs from the VM config",
                      [p["issue"] for p in snap["sheetProblems"]])

    def test_monitor_column_renamed_after_use_is_reported(self):
        self.cfg["cctv"]["sheet_tabs"] = ["Hall"]
        rows = [[], ["Institute Name", "Monitor", "IT SPOC", "Emails", "Campus"], ["Lab", "Yes", "a@somaiya.edu", "Off", "AAA"], ["Hall", "Yes", "h@somaiya.edu", "Off", "AAA"]]
        snap = cctv_sheet.collect_sheet(self.cfg, self.store, now=NOW, reader=self.reader, probe=self.probe,
                                        email_reader=lambda: rows, campus_reader=campuses, lister=lambda: TABS)
        self.assertEqual((snap["rules"]["sheetTabs"], snap["rules"]["tabsFrom"]), (["Lab", "Hall"], "email-config"))
        rows[1][1] = "Live?"
        snap = cctv_sheet.collect_sheet(self.cfg, self.store, now=NOW + timedelta(minutes=16), reader=self.reader,
                                        probe=self.probe, email_reader=lambda: rows, campus_reader=campuses, lister=lambda: TABS)
        self.assertEqual((snap["rules"]["sheetTabs"], snap["rules"]["tabsFrom"]), (["Hall"], "config"))
        gone = ("the Email Config tab has no Monitor column any more; using cctv.sheet_tabs from the VM config", "Hall")
        self.assertIn(gone, [(p["issue"], p["text"]) for p in snap["sheetProblems"] if p["tab"] == "Email Config"])
        # The warning stays on later reads, not only the first one after the column went away.
        for minutes in (32, 48):
            snap = cctv_sheet.collect_sheet(self.cfg, self.store, now=NOW + timedelta(minutes=minutes), reader=self.reader,
                                            probe=self.probe, email_reader=lambda: rows, campus_reader=campuses, lister=lambda: TABS)
            self.assertEqual(snap["rules"]["tabsFrom"], "config")
            self.assertIn(gone, [(p["issue"], p["text"]) for p in snap["sheetProblems"]], f"read at +{minutes} min")

        # An unreadable Email Config tab does not forget that the column existed.
        def broken():
            raise cctv_sheet.SheetError("Cannot reach Google")
        cctv_sheet.collect_sheet(self.cfg, self.store, now=NOW + timedelta(minutes=64), reader=self.reader,
                                 probe=self.probe, email_reader=broken, campus_reader=campuses, lister=lambda: TABS)
        snap = cctv_sheet.collect_sheet(self.cfg, self.store, now=NOW + timedelta(minutes=80), reader=self.reader,
                                        probe=self.probe, email_reader=lambda: rows, campus_reader=campuses, lister=lambda: TABS)
        self.assertIn(gone, [(p["issue"], p["text"]) for p in snap["sheetProblems"]])
        # The column comes back: the warning goes away.
        rows[1][1] = "Monitor"
        snap = cctv_sheet.collect_sheet(self.cfg, self.store, now=NOW + timedelta(minutes=96), reader=self.reader,
                                        probe=self.probe, email_reader=lambda: rows, campus_reader=campuses, lister=lambda: TABS)
        self.assertEqual(snap["rules"]["tabsFrom"], "email-config")
        self.assertNotIn(gone, [(p["issue"], p["text"]) for p in snap["sheetProblems"]])

    def test_a_sheet_that_never_had_the_column_gets_no_warning(self):
        self.cfg["cctv"]["sheet_tabs"] = ["Hall"]
        for minutes in (0, 16):
            snap = cctv_sheet.collect_sheet(self.cfg, self.store, now=NOW + timedelta(minutes=minutes), reader=self.reader,
                                            probe=self.probe, email_reader=lambda: EMAIL_ROWS, campus_reader=campuses, lister=lambda: TABS)
            self.assertEqual(snap["rules"]["tabsFrom"], "config")
            self.assertFalse([p for p in snap["sheetProblems"] if "Monitor column" in p["issue"]])

    def test_another_sheets_email_config_is_never_used(self):
        on = [["Institute Name", "IT SPOC", "Emails", "Campus"], ["Lab", "a@somaiya.edu", "On", "AAA"], ["Hall", "h@somaiya.edu", "On", "AAA"]]
        cctv_sheet.collect_sheet(self.cfg, self.store, now=NOW, reader=self.reader, probe=self.probe,
                                 email_reader=lambda: on, campus_reader=campuses, lister=lambda: TABS)

        def broken():
            raise cctv_sheet.SheetError("Cannot reach Google")
        self.cfg["cctv"]["sheet_id"] = SHEET_ID[::-1]   # a different sheet; its Email Config read fails
        snap = cctv_sheet.collect_sheet(self.cfg, self.store, now=NOW + timedelta(minutes=1), reader=self.reader,
                                        probe=self.probe, email_reader=broken, campus_reader=campuses, lister=lambda: TABS)
        self.assertEqual((snap["emailConfig"]["modes"], snap["emailConfig"]["defaultMode"]), ({}, "off"))
        self.assertTrue(any(p["issue"].startswith("Email Config tab could not be read") for p in snap["sheetProblems"]))

    def test_per_entity_emails_column_and_old_switch_row(self):
        rows = [["Emails", "On"], ["Institute Name", "IT SPOC", "Emails", "Campus"], ["Lab", "a@somaiya.edu", "On", "AAA"], ["Hall", "h@somaiya.edu", "", "AAA"]]
        snap = cctv_sheet.collect_sheet(self.cfg, self.store, now=NOW, reader=self.reader, probe=self.probe,
                                        email_reader=lambda: rows, campus_reader=campuses, lister=lambda: TABS)
        self.assertEqual(snap["emailConfig"]["modes"], {"Lab": "on", "Hall": "test"})
        old = [p for p in snap["sheetProblems"] if p["tab"] == "Email Config"]
        self.assertEqual([(p["row"], p["issue"]) for p in old],
                         [(1, "the A1 Emails switch is no longer used; each entity's Emails column decides; delete this row")])

    def test_a_cache_from_before_campuses_is_not_an_earlier_copy(self):
        """It does not say which entities are this server's, so nothing in it may be checked."""
        def down(*a):
            raise cctv_sheet.SheetError("Cannot reach Google")
        self.store.write({"sheetId": SHEET_ID, "configTabs": ["Lab", "Hall"], "tabs": ["Lab", "Hall"], "tabsFrom": "config",
                          "tabProblems": [], "readAt": "2026-11-13T05:59:00Z", "rows": {"Lab": SIMPLE, "Hall": WIDE},
                          "emailRows": EMAIL_ROWS, "emailError": None}, *cctv_sheet.CACHE_FILE)
        with self.assertRaisesRegex(cctv_sheet.SheetError, "no earlier copy"):
            cctv_sheet.collect_sheet(self.cfg, self.store, now=NOW, reader=down, probe=self.probe,
                                     email_reader=down, campus_reader=down, lister=down)

    def test_google_down_uses_the_copy_of_this_sheet_only(self):
        def down(*a):
            raise cctv_sheet.SheetError("Cannot reach Google")
        self.collect(NOW)
        # An edited cctv.sheet_tabs forces a re-read; while Google is down the cached rows are still used.
        self.cfg["cctv"]["sheet_tabs"] = ["Lab"]
        later = NOW + timedelta(minutes=1)
        snap = cctv_sheet.collect_sheet(self.cfg, self.store, now=later, reader=down, probe=self.probe,
                                        email_reader=down, campus_reader=down, lister=down)
        self.assertEqual((snap["nodesRead"], snap["rules"]["tabsFrom"]), (6, "config"))
        self.assertIn("Cannot reach Google", snap["sheetError"])
        # Another sheet's cache is not an earlier copy of this one.
        self.cfg["cctv"]["sheet_id"] = SHEET_ID[::-1]
        with self.assertRaisesRegex(cctv_sheet.SheetError, "no earlier copy"):
            cctv_sheet.collect_sheet(self.cfg, self.store, now=later, reader=down, probe=self.probe,
                                     email_reader=down, campus_reader=down, lister=down)

    def test_unreadable_email_config_keeps_the_previous_list(self):
        rows = [[], ["Institute Name", "Monitor", "IT SPOC", "Emails", "Campus"], ["Lab", "Yes", "a@somaiya.edu", "Off", "AAA"], ["Hall", "No", "h@somaiya.edu", "Off", "AAA"]]
        sheet = cctv_sheet.load_sheet(self.cfg, self.store, NOW, reader=self.reader, email_reader=lambda: rows, campus_reader=campuses, lister=lambda: TABS)
        self.assertEqual((sheet["tabs"], sheet["tabsFrom"]), (["Lab"], "email-config"))

        def boom():
            raise cctv_sheet.SheetError("Cannot reach Google")
        sheet = cctv_sheet.load_sheet(self.cfg, self.store, NOW + timedelta(minutes=16), reader=self.reader,
                                      email_reader=boom, campus_reader=campuses, lister=lambda: TABS)
        self.assertEqual((sheet["tabs"], sheet["tabsFrom"], sheet["error"], sorted(sheet["rows"])),
                         (["Lab"], "previous", None, ["Lab"]))
        self.assertIn("Cannot reach Google", sheet["emailError"])

    def test_failed_tab_read_keeps_the_cached_list(self):
        rows = [[], ["Institute Name", "Monitor", "IT SPOC", "Emails", "Campus"], ["Lab", "Yes", "a@somaiya.edu", "Off", "AAA"], ["Hall", "No", "h@somaiya.edu", "Off", "AAA"]]
        cctv_sheet.load_sheet(self.cfg, self.store, NOW, reader=self.reader, email_reader=lambda: rows, campus_reader=campuses, lister=lambda: TABS)
        rows[3][1] = "Yes"

        def broken(tabs):
            raise cctv_sheet.SheetError("Cannot reach Google")
        sheet = cctv_sheet.load_sheet(self.cfg, self.store, NOW + timedelta(minutes=16), reader=broken,
                                      email_reader=lambda: rows, campus_reader=campuses, lister=lambda: TABS)
        self.assertEqual((sheet["tabs"], sheet["tabsFrom"], sorted(sheet["rows"]), sheet["readAt"]),
                         (["Lab"], "email-config", ["Lab"], "2026-11-13T06:00:00Z"))
        self.assertIn("Cannot reach Google", sheet["error"])

    def test_list_tabs(self):
        seen = []
        titles = cctv_sheet.list_tabs(SHEET_ID, "tok", http=lambda req: seen.append(req) or
                                      {"sheets": [{"properties": {"title": "VTI"}}, {"properties": {"title": "Email Config"}}]})
        self.assertEqual(titles, ["VTI", "Email Config"])
        self.assertIn("fields=sheets.properties.title", seen[0].full_url)

    def test_five_pings_up_at_80_percent(self):
        """Amey, 2026-12-18: 5 pings in a row, all sent; at least 80 % answered (4 of 5) = up, fewer = down."""
        self.assertEqual((self.cfg["cctv"]["check_tries"], self.cfg["cctv"]["check_up_percent"]), (5, 80))
        self.assertEqual(cctv_sheet.replies_needed(self.cfg["cctv"]), 4)
        answers = {"192.0.2.1": [2, 4, 3, 5, 6], "192.0.2.2": [2, None, 4, 3, 3], "192.0.2.3": [None, 2, None, 4, 6],
                   "192.0.2.4": [None] * 5}
        calls = []

        def probe(ip):
            calls.append(ip)
            return answers[ip][calls.count(ip) - 1]
        res = cctv_sheet.check_all(sorted(answers), self.cfg["cctv"], probe=probe)
        self.assertEqual(res, {"192.0.2.1": {"up": True, "rttMs": 4, "replies": 5, "tries": 5},
                               "192.0.2.2": {"up": True, "rttMs": 3, "replies": 4, "tries": 5},
                               "192.0.2.3": {"up": False, "rttMs": None, "replies": 3, "tries": 5},
                               "192.0.2.4": {"up": False, "rttMs": None, "replies": 0, "tries": 5}})
        self.assertEqual(len(calls), 20, "all 5 pings go to every device, also after the first reply")

    def test_replies_needed_rounds_up(self):
        need = lambda tries, pct: cctv_sheet.replies_needed({"check_tries": tries, "check_up_percent": pct})
        self.assertEqual((need(5, 80), need(5, 81), need(2, 50), need(3, 80), need(5, 1), need(5, 100)),
                         (4, 5, 1, 3, 1, 5))

    def test_partial_replies_in_the_snapshot(self):
        """3 of 5 replies is down; the device carries the replies for the page."""
        def probe(ip):
            self.n = getattr(self, "n", {})
            self.n[ip] = self.n.get(ip, 0) + 1
            return None if ip == "192.0.2.12" and self.n[ip] in (2, 4) else 3
        snap = cctv_sheet.collect_sheet(self.cfg, self.store, now=NOW, reader=self.reader, probe=probe,
                                        email_reader=lambda: EMAIL_ROWS, campus_reader=campuses, lister=lambda: TABS)
        d = {x["ip"]: x for x in snap["devices"]}
        self.assertEqual({k: d["192.0.2.12"][k] for k in ("status", "rttMs", "pingReplies", "pingTries", "statusText")},
                         {"status": "down", "rttMs": None, "pingReplies": 3, "pingTries": 5,
                          "statusText": "3/5 ping replies (needs 4)"})
        self.assertEqual((d["192.0.2.11"]["status"], d["192.0.2.11"]["statusText"]), ("up", "5/5 ping replies, average 3 ms"))
        self.assertEqual((snap["rules"]["checkTries"], snap["rules"]["checkUpPercent"], snap["rules"]["checkRepliesNeeded"]),
                         (5, 80, 4))

    def test_config_checks_the_percent(self):
        self.assertEqual(make_cfg(self.tmp.name, check_up_percent=60, check_tries=10)["cctv"]["check_up_percent"], 60)
        for bad in ({"check_up_percent": 0}, {"check_up_percent": 101}, {"check_up_percent": "80"},
                    {"check_tries": 0}, {"check_tries": 11}):
            with self.assertRaises(config.ConfigError, msg=bad):
                make_cfg(self.tmp.name, **bad)

    def test_tries_and_poll_dispatch(self):
        calls = []
        cc = dict(self.cfg["cctv"], check_tries=3)
        res = cctv_sheet.check_all(["192.0.2.1"], cc, probe=lambda ip: calls.append(ip))
        self.assertEqual((res, len(calls)), ({"192.0.2.1": {"up": False, "rttMs": None, "replies": 0, "tries": 3}}, 3))
        orig = cctv_sheet.collect_sheet
        cctv_sheet.collect_sheet = lambda cfg, store, now=None, **kw: orig(cfg, store, now=now, reader=self.reader, probe=self.probe,
                                                           email_reader=lambda: EMAIL_ROWS, campus_reader=campuses, lister=lambda: TABS)
        try:
            st = cctv.poll_once(self.cfg, self.store, by="guard@somaiya.edu")
        finally:
            cctv_sheet.collect_sheet = orig
        self.assertEqual((st["ok"], st["cameras"], st["nvrs"]), (True, 4, 2))
        self.assertEqual(self.store.read("cctv.json")["source"], "sheet")

    def test_check_now_rereads_the_sheet_at_once(self):
        """Check now (a person asked) reads the sheet again; the timed rounds keep the 15-minute copy."""
        patches = [mock.patch.object(cctv_sheet, "default_reader", lambda cfg: self.reader),
                   mock.patch.object(cctv_sheet, "default_email_reader", lambda cfg: lambda: EMAIL_ROWS),
                   mock.patch.object(cctv_sheet, "default_campus_reader", lambda cfg: campuses),
                   mock.patch.object(cctv_sheet, "default_lister", lambda cfg: lambda: TABS),
                   mock.patch.object(cctv_sheet, "ping", lambda ip, timeout_ms: self.probe(ip))]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

        def poll(minutes, by=""):
            st = cctv.poll_once(self.cfg, self.store, by=by, clock=lambda: NOW + timedelta(minutes=minutes))
            self.assertTrue(st["ok"], st["error"])
            return self.reads, self.store.read("cctv.json")["sheetReadAt"]
        self.assertEqual(poll(0), (1, "2026-11-13T06:00:00Z"))
        self.assertEqual(poll(5), (1, "2026-11-13T06:00:00Z"), "a timed round keeps the copy")
        self.assertEqual(poll(6, by="guard@somaiya.edu"), (2, "2026-11-13T06:06:00Z"))

    def test_check_all_reports_every_device(self):
        seen = []
        ips = ["192.0.2.%d" % i for i in range(1, 8)]
        res = cctv_sheet.check_all(ips, self.cfg["cctv"], probe=lambda ip: 3, progress=lambda d, t: seen.append((d, t)))
        self.assertEqual(sorted(res), ips)
        self.assertEqual(seen, [(i, 7) for i in range(8)], "0 of 7 first, then one step per device")

    def test_status_file_shows_progress_while_a_round_runs(self):
        seen = []

        def collect(cfg, store, now=None, force=False, progress=None):
            for step in (("sheet", 0, 0), ("ping", 0, 900), ("ping", 1, 900), ("ping", 900, 900), ("finishing", 0, 0)):
                progress(*step)
                seen.append(self.store.read("cctv-status.json")["progress"])
            return {"generatedAt": "x", "devices": [], "summary": {"cameras": {"total": 0}, "nvrs": {"total": 0}}}
        with mock.patch.object(cctv_sheet, "collect_sheet", collect), mock.patch.object(cctv, "_emails", lambda *a: {}):
            st = cctv.poll_once(self.cfg, self.store, clock=lambda: NOW)
        self.assertTrue(st["ok"], st["error"])
        step = lambda s, d=0, t=0: {"step": s, "done": d, "total": t}
        self.assertEqual(seen, [step("sheet"), step("ping", 0, 900), step("ping", 0, 900), step("ping", 900, 900),
                                step("finishing")], "a new step and the last device are written at once, the rest once a second")
        self.assertNotIn("progress", self.store.read("cctv-status.json"), "gone when the round is over")


class ResolveTabs(unittest.TestCase):
    def ec(self, monitor, column=True):
        return {"monitorColumn": column, "monitor": monitor}

    def test_monitor_column_decides_and_missing_tabs_are_skipped(self):
        tabs, src, probs = cctv_sheet.resolve_tabs(self.ec(["Lab", "vti", "Email Config"]), ["Hall"], ["Hall"],
                                                   ["Lab", "VTI", "Email Config"], "Email Config")
        self.assertEqual((tabs, src), (["Lab"], "email-config"))
        self.assertEqual(sorted(p["issue"] for p in probs),
                         ["Monitor = Yes but there is no tab named vti", "the Email Config tab cannot be monitored"])

    def test_no_yes_keeps_previous_then_config(self):
        tabs, src, probs = cctv_sheet.resolve_tabs(self.ec([]), ["Lab"], ["Hall"], None, "Email Config")
        self.assertEqual((tabs, src), (["Lab"], "previous"))
        self.assertTrue(probs[0]["issue"].startswith("no entity is marked Monitor = Yes"))
        self.assertEqual((probs[0]["issue"], probs[0]["text"]),
                         ("no entity is marked Monitor = Yes; still monitoring the previous list", "Lab"))
        probs = cctv_sheet.resolve_tabs(self.ec([]), None, ["Hall", "Lab"], None, "Email Config")[2]
        self.assertEqual((probs[0]["issue"], probs[0]["text"]),
                         ("no entity is marked Monitor = Yes; using cctv.sheet_tabs from the VM config", "Hall, Lab"))
        self.assertEqual(cctv_sheet.resolve_tabs(self.ec([]), None, ["Hall"], None, "Email Config")[:2], (["Hall"], "config"))
        self.assertEqual(cctv_sheet.resolve_tabs(self.ec([]), None, [], None, "Email Config")[:2], ([], "none"))

    def test_an_empty_list_is_always_reported(self):
        yes = "nothing is monitored: no entity is marked Monitor = Yes and cctv.sheet_tabs is empty"
        col = "nothing is monitored: the Email Config tab has no Monitor column and cctv.sheet_tabs is empty"
        unread = "nothing is monitored: the Email Config tab could not be read and cctv.sheet_tabs is empty"
        for email_cfg, previous, want in ((self.ec([]), None, yes), (self.ec([], column=False), None, col), (None, None, unread),
                                          (self.ec(["Gone"]), None, yes), (self.ec(["Email Config"]), None, yes),
                                          (self.ec([], column=False), ["Gone"], col), (None, ["Gone"], unread)):
            tabs, src, probs = cctv_sheet.resolve_tabs(email_cfg, previous, [], ["Lab"], "Email Config")
            self.assertEqual((tabs, src), ([], "none"))
            issues = [p["issue"] for p in probs]
            self.assertEqual(issues.count(want), 1, email_cfg)
            self.assertEqual(sum(i.startswith("nothing is monitored") for i in issues), 1, "exactly one per call")
            self.assertEqual([i for i in issues if i.startswith("no site") or "any more" in i], [], "no misleading text")

    def test_monitor_column_removed_after_use_is_reported(self):
        gone = "the Email Config tab has no Monitor column any more; "
        tabs, src, probs = cctv_sheet.resolve_tabs(self.ec([], column=False), ["Lab"], ["Hall"], None, "Email Config")
        self.assertEqual((tabs, src), (["Hall"], "config"))
        self.assertEqual([(p["issue"], p["text"]) for p in probs], [(gone + "using cctv.sheet_tabs from the VM config", "Hall")])
        tabs, src, probs = cctv_sheet.resolve_tabs(self.ec([], column=False), ["Lab"], [], None, "Email Config")
        self.assertEqual((tabs, src), (["Lab"], "previous"), "sheet_tabs empty: keep monitoring the previous list")
        self.assertEqual([(p["issue"], p["text"]) for p in probs], [(gone + "still monitoring the previous list", "Lab")])
        self.assertEqual(cctv_sheet.resolve_tabs(self.ec([], column=False), None, ["Hall"], None, "Email Config")[2], [],
                         "no column and never used: nothing to report")

    def test_all_yes_rows_missing_counts_as_no_yes(self):
        tabs, src, _ = cctv_sheet.resolve_tabs(self.ec(["Gone"]), ["Lab"], [], ["Lab"], "Email Config")
        self.assertEqual((tabs, src), (["Lab"], "previous"))

    def test_no_column_uses_config_and_unreadable_uses_previous(self):
        self.assertEqual(cctv_sheet.resolve_tabs(self.ec([], column=False), ["Lab"], ["Hall"], None, "Email Config")[:2],
                         (["Hall"], "config"))
        self.assertEqual(cctv_sheet.resolve_tabs(None, ["Lab"], ["Hall"], None, "Email Config")[:2], (["Lab"], "previous"))


class ConfigRules(unittest.TestCase):
    def test_campus_is_required_in_sheet_mode_and_normalised(self):
        base = {"collector": {"switch_username": "u"}, "subnets": [{"cidr": "192.0.2.0/24"}]}
        sheet = {"source": "sheet", "sheet_id": SHEET_ID, "sheet_tabs": ["Lab"]}
        with self.assertRaisesRegex(config.ConfigError, r"campus\.serves"):
            config.validate({**base, "cctv": sheet})
        self.assertEqual(config.validate(base)["campus"], {"serves": [], "report_unassigned": False})
        ok = config.validate({**base, "cctv": sheet, "campus": {"serves": [" aaa ", "BBB", "AAA"], "report_unassigned": True}})
        self.assertEqual(ok["campus"], {"serves": ["AAA", "BBB"], "report_unassigned": True})
        for bad in ({"serves": "AAA"}, {"serves": []}, {"serves": ["A A"]}, {"serves": [7]},
                    {"serves": ["AAA"], "report_unassigned": "yes"}):
            with self.assertRaises(config.ConfigError, msg=bad):
                config.validate({**base, "cctv": sheet, "campus": bad})

    def test_sheet_mode_validation(self):
        cc = config.validate_cctv({"source": "sheet", "sheet_id": SHEET_ID, "sheet_tabs": [" VTI ", "HPC"]})
        self.assertEqual((cc["enabled"], cc["sheet_tabs"], cc["check"], cc["tcp_ports"]), (True, ["VTI", "HPC"], "ping", [80, 554]))
        self.assertFalse(config.validate_cctv({"source": "sheet"})["enabled"], "off until sheet_id is set")
        bad = [{"source": "excel"}, {"source": "sheet", "sheet_id": "short"}, {"source": "sheet", "sheet_id": SHEET_ID, "email_config_tab": ""},
               {"source": "sheet", "sheet_id": SHEET_ID, "sheet_tabs": ["VTI"], "check": "snmp"},
               {"source": "sheet", "sheet_id": SHEET_ID, "sheet_tabs": ["VTI"], "tcp_ports": [0]},
               {"source": "sheet", "sheet_id": SHEET_ID, "sheet_tabs": ["VTI"], "check_workers": 0}]
        for raw in bad:
            with self.assertRaises(config.ConfigError, msg=raw):
                config.validate_cctv(raw)

    def test_recording_defaults(self):
        cc = config.validate_cctv({"source": "sheet", "sheet_id": "x" * 44, "sheet_tabs": ["Lab"]})
        self.assertEqual((cc["recording_check"], cc["nvr_username"], cc["recording_gap_minutes"], cc["retention_min_days"],
                          cc["retention_time"], cc["report_rows_max"]), (False, "svvmonitor", 120, 15, "07:00", 0))
        self.assertEqual((cc["nvr_port"], cc["recording_minutes"], cc["recording_window_hours"], cc["retention_search_days"],
                          cc["recording_escalate_days"], cc["clock_tolerance_minutes"], cc["recording_workers"],
                          cc["nvr_timeout_s"], cc["nvr_search_timeout_s"]), (80, 60, 24, 30, 7, 2, 4, 20, 60))

    def test_recording_bad_values(self):
        for key, bad in (("recording_minutes", 0), ("retention_time", "7am"), ("recording_workers", 99),
                         ("recording_check", "yes"), ("recording_check", 1), ("report_rows_max", -1),
                         ("nvr_port", 0), ("retention_search_days", 15), ("retention_min_days", 400)):
            with self.assertRaises(config.ConfigError, msg=key):
                config.validate_cctv({"source": "sheet", "sheet_id": "x" * 44, "sheet_tabs": ["Lab"], key: bad})
        ok = config.validate_cctv({"source": "sheet", "sheet_id": "x" * 44, "sheet_tabs": ["Lab"], "recording_check": True,
                                   "retention_min_days": 20, "retention_search_days": 21})
        self.assertTrue(ok["recording_check"])


if __name__ == "__main__":
    unittest.main()


class PollMergesRecording(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.cfg = make_cfg(self.tmp.name, recording_check=True)
        self.store = Store(self.tmp.name)
        orig = cctv_sheet.collect_sheet
        cctv_sheet.collect_sheet = lambda cfg, store, now=None, **kw: orig(
            cfg, store, now=now, reader=lambda tabs: {t: {"Lab": SIMPLE, "Hall": WIDE}[t] for t in tabs},
            probe=lambda ip: 3, email_reader=lambda: EMAIL_ROWS, campus_reader=campuses, lister=lambda: TABS)
        self.addCleanup(setattr, cctv_sheet, "collect_sheet", orig)

    def test_poll_once_merges(self):
        iso = NOW.isoformat().replace("+00:00", "Z")
        self.store.write({"schema": 1, "generatedAt": iso, "nvrs": {}, "problems": [], "cameras": {
            "192.0.2.11": {"verdict": "ok", "nvr": "192.0.2.10", "nvrName": "Lab NVR", "channel": 3}}},
            "cctv-recording.json")
        st = cctv.poll_once(self.cfg, self.store, clock=lambda: NOW)
        self.assertTrue(st["ok"])
        snap = self.store.read("cctv.json")
        cams = {d["ip"]: d for d in snap["devices"] if d["kind"] == "camera"}
        self.assertEqual(cams["192.0.2.11"]["recording"]["verdict"], "ok")
        self.assertEqual((cams["192.0.2.11"]["nvr"], cams["192.0.2.11"]["nvrChannel"]), ("Lab NVR (192.0.2.10)", 3))
        self.assertEqual(cams["192.0.2.12"]["recording"], {"verdict": "not-checked"})
        self.assertFalse(snap["recording"]["stale"])

    def test_poll_once_without_result_is_stale_not_failed(self):
        st = cctv.poll_once(self.cfg, self.store, clock=lambda: NOW)
        self.assertTrue(st["ok"])
        self.assertTrue(self.store.read("cctv.json")["recording"]["stale"])

    def test_poll_once_off_leaves_recording_disabled(self):
        self.cfg["cctv"]["recording_check"] = False
        cctv.poll_once(self.cfg, self.store, clock=lambda: NOW)
        self.assertEqual(self.store.read("cctv.json")["recording"], {"enabled": False})

    def test_merge_error_never_fails_the_poll(self):
        from unittest import mock
        with mock.patch("netmon.cctv_recording_service.merge_recording", side_effect=KeyError("x")),                 mock.patch.object(cctv, "log"):
            st = cctv.poll_once(self.cfg, self.store, clock=lambda: NOW)
        self.assertTrue(st["ok"])
        rec = self.store.read("cctv.json")["recording"]
        self.assertEqual((rec["enabled"], rec["stale"]), (True, True))
        self.assertIn("KeyError", rec["problems"][0]["issue"])


SECURITY = [["Location", "Device Type", "IP"],
            ["Security - Lab gate", "CCTV Camera", "192.0.2.11"],
            ["Security - Hall gate", "CCTV Camera", "198.51.100.2"],
            ["Security - Hall gate again", "CCTV Camera", "198.51.100.2"]]


class SharedTabs(unittest.TestCase):
    """A camera listed in its own tab and in a shared (security) tab is kept under both (Amey, 2026-12-18)."""

    def test_both_listings_are_kept_and_other_repeats_stay_problems(self):
        devices, problems, _ = cctv_sheet.parse({"Lab": SIMPLE, "Hall": WIDE, "Security": SECURITY}, ["Security"])
        both = [(d["tab"], d["key"], d["sharedWith"]) for d in devices if d["ip"] == "192.0.2.11"]
        self.assertEqual(both, [("Lab", "192.0.2.11", ["Security"]), ("Security", "192.0.2.11@Security", ["Lab"])])
        gate = [(d["tab"], d["key"]) for d in devices if d["ip"] == "198.51.100.2"]
        self.assertEqual(gate, [("Hall", "198.51.100.2"), ("Security", "198.51.100.2@Security")])
        self.assertEqual([d["sharedWith"] for d in devices if d["ip"] == "192.0.2.12"], [[]])
        issues = {(p["tab"], p["row"]): p["issue"] for p in problems if "duplicate" in p["issue"]}
        self.assertEqual(issues, {("Hall", 7): "duplicate IP (also Lab row 3)",
                                  ("Security", 4): "duplicate IP (also Hall row 4)"},
                         "two entity tabs, or twice in the shared tab, are still sheet problems")

    def test_without_shared_tabs_every_repeat_is_a_problem(self):
        devices, problems, _ = cctv_sheet.parse({"Lab": SIMPLE, "Security": SECURITY})
        self.assertEqual([d["tab"] for d in devices if d["ip"] == "192.0.2.11"], ["Lab"])
        self.assertEqual(sorted((p["tab"], p["row"]) for p in problems if "duplicate" in p["issue"]),
                         [("Security", 2), ("Security", 4)])

    def test_shared_tab_first_in_order(self):
        devices, _, _ = cctv_sheet.parse({"Security": SECURITY[:2], "Lab": SIMPLE}, ["Security"])
        self.assertEqual([(d["tab"], d["key"]) for d in devices if d["ip"] == "192.0.2.11"],
                         [("Security", "192.0.2.11"), ("Lab", "192.0.2.11@Lab")])

    def test_config_checks_the_list(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(make_cfg(tmp, shared_tabs=[" Security "])["cctv"]["shared_tabs"], ["Security"])
            self.assertEqual(make_cfg(tmp)["cctv"]["shared_tabs"], [])
            with self.assertRaisesRegex(config.ConfigError, "shared_tabs"):
                make_cfg(tmp, shared_tabs="Security")


class SharedCollect(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cfg = make_cfg(self.tmp.name, sheet_tabs=["Lab", "Hall", "Security"], shared_tabs=["Security"])
        self.store = Store(self.tmp.name)
        self.reads = 0
        self.down = {"192.0.2.12", "198.51.100.2"}
        self.pinged = []

    def tearDown(self):
        self.tmp.cleanup()

    def reader(self, tabs):
        self.reads += 1
        return {t: {"Lab": SIMPLE, "Hall": WIDE, "Security": SECURITY}[t] for t in tabs}

    def probe(self, ip):
        self.pinged.append(ip)
        return None if ip in self.down else 3

    def collect(self, now):
        return cctv_sheet.collect_sheet(self.cfg, self.store, now=now, reader=self.reader, probe=self.probe,
                                        email_reader=lambda: EMAIL_ROWS + [["Security", "sec@somaiya.edu", "Off", "AAA"]],
                                        campus_reader=campuses, lister=lambda: TABS + ["Security"])

    def test_pinged_once_counted_once_shown_twice(self):
        snap = self.collect(NOW)
        self.assertEqual(self.pinged.count("198.51.100.2"), self.cfg["cctv"]["check_tries"], "one device, one set of pings")
        gate = [d for d in snap["devices"] if d["ip"] == "198.51.100.2"]
        self.assertEqual(sorted(d["tab"] for d in gate), ["Hall", "Security"])
        self.assertEqual({d["status"] for d in gate}, {"down"})
        self.assertEqual((snap["summary"]["cameras"]["total"], snap["summary"]["cameras"]["down"]), (4, 2),
                         "campus totals count the shared camera once")
        self.assertEqual(snap["summary"]["sharedCameras"], 2)
        self.assertEqual({i["name"]: i["cameras"] for i in snap["institutes"]}, {"Lab": 3, "Hall": 1, "Security": 2})
        self.assertEqual(snap["rules"]["sharedTabs"], ["Security"])
        self.collect(NOW + timedelta(minutes=5))
        self.assertEqual(self.store.read(*cctv_sheet.REACH_FILE)["down"]["198.51.100.2"]["fails"], 2,
                         "the down history counts each round once, not once per listing")


def rows(lab="AAA", hall="BBB"):
    return [["Institute Name", "Campus", "Monitor", "IT SPOC", "Emails"], ["Lab", lab, "Yes", "lab@somaiya.edu", "On"],
            ["Hall", hall, "Yes", "hall@somaiya.edu", "On"]]


ROWS_NO_CAMPUS = [["Institute Name", "Monitor", "IT SPOC", "Emails"], ["Lab", "Yes", "lab@somaiya.edu", "On"],
                  ["Hall", "Yes", "hall@somaiya.edu", "On"]]


def tabs(snap):
    return snap["rules"]["sheetTabs"]


def issues(snap):
    return [p["issue"] for p in snap["sheetProblems"]]


class Campuses(unittest.TestCase):
    """Lab is on campus AAA, Hall on BBB, both Monitor = Yes. One store = one server."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.cfg = make_cfg(self.tmp.name)
        self.store = Store(self.tmp.name)
        self.pinged, self.asked = set(), []

    def probe(self, ip):
        self.pinged.add(ip)
        return 3

    def device_tabs(self, names):
        self.asked += names
        return {t: {"Lab": SIMPLE, "Hall": WIDE}[t] for t in names}

    def collect(self, minutes, serves, rows=rows(), campuses=campuses(), google_down=False, tabs_down=False, email_down=False,
                force=False):
        """One round. rows / campuses: what the two tabs hold, or the error reading them raises."""
        down = cctv_sheet.SheetError("Cannot reach Google")

        def give(value, broken=False):
            def read(*args):
                if google_down or broken:
                    raise down
                if isinstance(value, Exception):
                    raise value
                return value(*args) if callable(value) else value
            return read
        self.cfg["campus"]["serves"] = serves
        self.pinged.clear()
        self.asked.clear()
        return cctv_sheet.collect_sheet(
            self.cfg, self.store, now=NOW + timedelta(minutes=minutes), probe=self.probe, force=force,
            reader=give(self.device_tabs, tabs_down),
            email_reader=give(rows, email_down), campus_reader=give(campuses), lister=give(TABS))

    def test_each_server_checks_its_own(self):
        snap = self.collect(0, ["AAA"])
        self.assertEqual((tabs(snap), {d["campus"] for d in snap["devices"]}), (["Lab"], {"AAA"}))
        self.assertEqual((snap["campuses"], snap["entityCampus"]), ([{"code": "AAA", "name": "North"}], {"Lab": "AAA"}))
        self.assertEqual(list(snap["emailConfig"]["sites"]), ["Lab"])
        self.assertEqual(self.asked, ["Lab"], "another campus's tab is not even read")
        self.assertNotIn("hall@somaiya.edu", json.dumps(snap), "another campus's people are not in this server's data")

    def test_two_servers_share_no_device_and_miss_none(self):
        both = self.collect(0, ["AAA", "BBB"])
        everything = set(self.pinged)
        self.assertEqual(both["campuses"], [{"code": "AAA", "name": "North"}, {"code": "BBB", "name": "South"}])
        parts = []
        for serves in (["AAA"], ["BBB"]):
            self.collect(0, serves, force=True)
            parts.append(set(self.pinged))
        self.assertEqual(parts[0] | parts[1], everything)
        self.assertEqual(parts[0] & parts[1], {"192.0.2.11"}, "listed on both campuses: a private IP may repeat")

    def test_changing_serves_takes_effect_in_the_next_round(self):
        self.collect(0, ["AAA", "BBB"])
        self.assertEqual(tabs(self.collect(1, ["AAA"])), ["Lab"])

    def test_a_campus_taken_over_is_read_in_the_next_round(self):
        self.collect(0, ["AAA"])
        self.assertEqual(tabs(self.collect(1, ["AAA", "BBB"])), ["Lab", "Hall"])

    def test_changing_serves_while_google_is_down(self):
        self.collect(0, ["AAA", "BBB"])
        snap = self.collect(1, ["AAA"], google_down=True)
        self.assertEqual((tabs(snap), {d["tab"] for d in snap["devices"]}), (["Lab"], {"Lab"}))
        self.assertEqual(list(snap["emailConfig"]["sites"]), ["Lab"])

    def test_last_entity_moved_away_is_dropped(self):
        self.collect(0, ["BBB"])
        snap = self.collect(16, ["BBB"], rows=rows(lab="AAA", hall="AAA"))
        self.assertEqual((tabs(snap), snap["devices"], self.asked), ([], [], []))

    def test_last_entity_set_to_no_stops(self):
        """The rule "no Yes at all keeps the previous list" is about the whole column, not about this server's rows."""
        self.collect(0, ["BBB"])
        off = rows()
        off[2][2] = "No"
        for minutes in (16, 17):
            snap = self.collect(minutes, ["BBB"], rows=off)
            self.assertEqual((tabs(snap), snap["devices"]), ([], []))
            self.assertEqual(sum("no entity on this server's campuses is marked Monitor = Yes" in i for i in issues(snap)), 1)

    def test_a_cleared_monitor_column_keeps_the_previous_list(self):
        self.collect(0, ["BBB"])
        cleared = rows()
        cleared[1][2] = cleared[2][2] = ""
        snap = self.collect(16, ["BBB"], rows=cleared)
        self.assertEqual(tabs(snap), ["Hall"])
        self.assertTrue(any("still monitoring the previous list" in i for i in issues(snap)))

    def test_entity_of_the_config_list_without_a_campus_is_reported(self):
        """No Monitor column: cctv.sheet_tabs decides, and nobody else would say that Hall is left out."""
        self.cfg["cctv"]["sheet_tabs"] = ["Lab", "Hall"]
        for code in ("", "ZZZ"):
            plain = [["Institute Name", "Campus", "IT SPOC"], ["Lab", "AAA", "lab@somaiya.edu"], ["Hall", code, "hall@somaiya.edu"]]
            for minutes, force in ((0, True), (1, False)):
                snap = self.collect(minutes, ["AAA"], rows=plain, force=force)
                self.assertEqual(tabs(snap), ["Lab"])
                self.assertEqual([i for i in issues(snap) if i.startswith("Hall ")],
                                 ["Hall is in cctv.sheet_tabs but has no Campus from the Campuses tab, so no server checks it"])

    def test_config_tab_list_cannot_bring_back_another_campus(self):
        self.cfg["cctv"]["sheet_tabs"] = ["Lab", "Hall"]
        self.assertEqual(tabs(self.collect(0, ["BBB"], rows=rows(lab="AAA", hall="AAA"))), [])
        self.assertEqual(self.asked, [])

    def test_entity_moved_away_stops_even_when_the_device_tabs_cannot_be_read(self):
        """The other server may already be checking it."""
        self.collect(0, ["AAA"], rows=rows(hall="AAA"))
        snap = self.collect(16, ["AAA"], tabs_down=True)
        self.assertEqual((tabs(snap), {d["tab"] for d in snap["devices"]}), (["Lab"], {"Lab"}))
        self.assertIn("Cannot reach Google", snap["sheetError"])
        self.assertEqual(tabs(self.collect(21, ["AAA"], google_down=True)), ["Lab"], "remembered, not only for one round")

    def test_missing_column_or_tab_keeps_the_last_good_list(self):
        self.collect(0, ["AAA"])
        for minutes, kw in ((16, {"rows": ROWS_NO_CAMPUS}), (32, {"campuses": cctv_sheet.SheetError("no tab")}),
                            (48, {"campuses": []}), (64, {"email_down": True})):
            snap = self.collect(minutes, ["AAA"], **kw)
            self.assertEqual(tabs(snap), ["Lab"], kw)
            self.assertEqual({d["tab"] for d in snap["devices"]}, {"Lab"})
            self.assertEqual(sum("last good campus list" in i for i in issues(snap)), 1, kw)
        self.assertFalse(any("last good campus list" in i for i in issues(self.collect(80, ["AAA"]))), "gone once read again")

    def test_never_read_checks_nothing(self):
        for minutes in (0, 5):
            snap = self.collect(minutes, ["AAA"], rows=ROWS_NO_CAMPUS)
            self.assertEqual((snap["devices"], snap["campuses"]), ([], []), "it covers no campus: not zero cameras")
            self.assertTrue(any("nothing is checked" in i for i in issues(snap)), minutes)
        self.assertEqual(tabs(self.collect(10, ["AAA"])), ["Lab"], "tried again every round, not after 15 minutes")

    def test_new_server_with_google_down_fails_the_round(self):
        """A failed round is reported by email after an hour; an empty one would look like a good read."""
        with self.assertRaisesRegex(cctv_sheet.SheetError, "no earlier copy"):
            self.collect(0, ["AAA"], google_down=True)

    def test_only_the_reporting_server_lists_unassigned_entities(self):
        for report, expected in ((True, 1), (False, 0)):
            self.cfg["campus"]["report_unassigned"] = report
            snap = self.collect(0, ["AAA"], rows=rows(lab="AAA", hall=""), force=True)
            self.assertEqual(sum("has no Campus" in i for i in issues(snap)), expected)

    def test_unassigned_entities_stay_reported_while_campuses_cannot_be_read(self):
        self.cfg["campus"]["report_unassigned"] = True
        self.collect(0, ["AAA"], rows=rows(hall=""))
        for minutes, kw in ((16, {"campuses": []}), (32, {"google_down": True})):
            self.assertEqual(sum("has no Campus" in i for i in issues(self.collect(minutes, ["AAA"], **kw))), 1, kw)

    def test_reporting_server_also_lists_row_mistakes_of_entities_on_no_campus(self):
        """A mistyped Yes on a row with no campus: without this no server would say anything."""
        typed = rows(hall="")
        typed[2][2] = "Yess"
        for report, expected in ((True, 1), (False, 0)):
            self.cfg["campus"]["report_unassigned"] = report
            snap = self.collect(0, ["AAA"], rows=typed, force=True)
            self.assertEqual(sum("Monitor must be Yes or No" in i for i in issues(snap)), expected)

    def test_mistakes_in_the_campuses_tab_are_listed_by_the_reporting_server(self):
        for report, expected in ((True, 1), (False, 0)):
            self.cfg["campus"]["report_unassigned"] = report
            snap = self.collect(0, ["AAA"], campuses=campuses() + [["AAA", "Again"]], force=True)
            self.assertEqual(sum(p["tab"] == "Campuses" for p in snap["sheetProblems"]), expected)

    def test_a_served_code_that_is_not_in_the_campuses_tab_is_reported(self):
        """A mistyped code in config.toml would leave a whole campus unchecked."""
        snap = self.collect(0, ["AAA", "BBX"])
        self.assertEqual(sum("BBX" in i for i in issues(snap)), 1)
        self.assertEqual(snap["campuses"], [{"code": "AAA", "name": "North"}], "BBX is not covered: not zero cameras")

    def test_every_sheet_problem_names_its_campus(self):
        self.cfg["campus"]["report_unassigned"] = True
        typed = rows() + [["Gym", "", "Yes", "gym@somaiya.edu", "On"]]
        typed[2][3] = "not-an-address"
        snap = self.collect(0, ["AAA", "BBB"], rows=typed)
        got = {(p["tab"], p["row"]): p["campus"] for p in snap["sheetProblems"]}
        self.assertEqual((got["Hall", 6], got["Email Config", 3], got["Email Config", 4]), ("BBB", "BBB", None))
        self.assertEqual(snap["summary"]["sheetProblems"], len(snap["sheetProblems"]))
