"""netmon assets: the job that fills the IT Asset Register's dashboard Sheet. No request leaves this file: `http` is a fake
Google that keeps the cells. Every ID, name and address is made up."""
import copy
import io
import json
import os
import re
import tempfile
import time
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
from unittest import mock
from urllib.parse import parse_qs, urlsplit

from netmon import __main__ as cli, assets, cctv_sheet, config
from netmon.store import Store
from tests.test_assets_inventory import HEAD, NET, PENDING_HEAD, TV, ap, cctv_device, recorder, row, switch, switch_row

NOW = datetime(2026, 12, 22, 11, 0, tzinfo=timezone.utc)
REGISTER = "made-up-asset-register-sheet"
DASHBOARD = "made-up-asset-dashboard-sheet"
OTHER = "made-up-other-google-sheet"
PAGE_TABS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "asset-register-tabs.json")
INFO = ["Data as of", "Last attempt", "Last result", "Switches checked", "CCTV checked", "Register read"]
ASSETS = ["ID", "Name", "Category", "Type", "Campus", "Location", "Division", "Asset status", "NTP status", "Reason",
          "Action", "Access", "Last checked"]


def raw_config(data_dir, **section):
    return {"collector": {"switch_username": "example-user", "data_dir": data_dir},
            "subnets": [{"cidr": "192.0.2.0/28"}], "cctv": {"source": "sheet", "sheet_id": OTHER, "sheet_tabs": ["Example"],
                     "service_account_file": os.path.join(data_dir, "cctv-key.json")},
            "assets": section}


def settings(data_dir, **change):
    return {"register_id": REGISTER, "dashboard_id": DASHBOARD, "approved_time_servers": ["192.0.2.1"],
            "service_account_file": os.path.join(data_dir, "assets-key.json"), "ayurvihar_entities": [], **change}


class FakeGoogle:
    """Two spreadsheets. A tab is {id, rows, columns, cells: [[value]]}; a batchUpdate changes everything or nothing."""

    def __init__(self, register, pending):
        self.register = {"Master Inventory": register, "Pending": pending}
        self.tabs, self.requests, self.errors = {}, [], {}

    def add(self, title, cells=(), rows=1000, columns=26):
        self.tabs[title] = {"id": 100 + len(self.tabs), "rows": rows, "columns": columns, "cells": [list(r) for r in cells]}
        return {"addSheet": {"properties": {"title": title, "sheetId": self.tabs[title]["id"]}}}

    def values(self, title):
        return self.tabs[title]["cells"]

    def sent(self, method, part):
        return [r for r in self.requests if r[0] == method and part in r[1]]

    def __call__(self, req):
        url, method = urlsplit(req.full_url), req.get_method()
        body = json.loads(req.data) if req.data else None
        self.requests.append((method, req.full_url, body))
        assert req.get_header("Authorization") == "Bearer made-up-token"
        sheet, rest = re.fullmatch(r"/v4/spreadsheets/([^/:]+)(.*)", url.path).groups()
        for (where, how), error in self.errors.items():
            if where == sheet and how in (method, None):
                raise error
        if sheet == REGISTER:
            assert (method, rest) == ("GET", "/values:batchGet"), rest
            names = [re.match(r"'(.*)'!", r).group(1) for r in parse_qs(url.query)["ranges"]]
            return {"valueRanges": [{"values": self.register[n]} for n in names]}
        assert sheet == DASHBOARD
        if method == "GET":
            return {"sheets": [{"properties": {"sheetId": t["id"], "title": n}} for n, t in self.tabs.items()]}
        if method == "PUT":
            assert rest == "/values/Info!B2:C2" and url.query == "valueInputOption=RAW", req.full_url
            self.tabs["Info"]["cells"][1][1:3] = body["values"][0]
            return {}
        assert (method, rest) == ("POST", ":batchUpdate")
        before = copy.deepcopy(self.tabs)
        try:
            return {"replies": [self.change(r) for r in body["requests"]]}
        except AssertionError:
            self.tabs = before
            raise

    def change(self, request):
        (kind, r), = request.items()
        if kind == "addSheet":
            return self.add(r["properties"]["title"])
        if kind == "updateSheetProperties":
            tab = next(t for t in self.tabs.values() if t["id"] == r["properties"]["sheetId"])
            size = r["properties"]["gridProperties"]
            assert set(r["fields"].split(",")) == {f"gridProperties.{k}" for k in size}
            tab["rows"], tab["columns"] = size.get("rowCount", tab["rows"]), size.get("columnCount", tab["columns"])
            tab["cells"] = [c[:tab["columns"]] for c in tab["cells"][:tab["rows"]]]
            return {}
        assert kind == "updateCells" and r["fields"] == "userEnteredValue", kind
        tab = next(t for t in self.tabs.values() if t["id"] == r["range"]["sheetId"])
        cells = [[c["userEnteredValue"]["stringValue"] for c in line["values"]] for line in r["rows"]]
        assert len(cells) <= tab["rows"] and all(len(c) <= tab["columns"] for c in cells)
        tab["cells"] = cells
        return {}


class Job(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = tmp.name
        self.store = Store(self.dir)
        self.cfg = config.validate(raw_config(self.dir, **settings(self.dir)))
        with open(self.cfg["assets"]["service_account_file"], "w", encoding="utf-8") as fh:
            json.dump({"type": "service_account", "client_email": "assets@example.test", "private_key": "made up"}, fh)
        self.latest = {"generatedAt": "2026-12-22T10:20:00Z", "devices": [switch(5), switch(6, status="failed", clock=None)], "aps": [ap()]}
        self.cctv = {"generatedAt": "2026-12-22T10:55:00Z", "devices": [cctv_device(), recorder()]}
        for d in self.cctv["devices"]:  # this version writes no campus
            del d["campus"]
        self.save()
        self.google = FakeGoogle([HEAD, row(), switch_row()],
                                 [PENDING_HEAD, ["AV Equipment", "AV team", "Contact one", "Not received", "Pending", "2026-12-23"]])
        patch = mock.patch.object(cctv_sheet, "access_token", return_value="made-up-token")
        self.token = patch.start()
        self.addCleanup(patch.stop)

    def save(self):
        self.store.write(self.latest, "latest.json")
        self.store.write(self.cctv, "cctv.json")

    def run_job(self, now=NOW):
        with self.assertLogs("netmon", "INFO") as logs:
            assets.log.info("start")
            code = assets.run(self.cfg, http=self.google, now=now)
        self.logged = "\n".join(logs.output)
        return code

    def test_fills_the_three_tabs(self):
        self.assertEqual(self.run_job(), 0)
        self.assertEqual(self.google.values("Info"), [
            INFO, ["2026-12-22 16:30", "2026-12-22 16:30", "ok", "2026-12-22 15:30", "2026-12-22 16:25", "2026-12-22 16:30"]])
        rows = self.google.values("Assets")
        self.assertEqual(rows[0], ASSETS)
        self.assertEqual({r[0] for r in rows[1:]}, {"VV-VM-001", "VV-SW-050", "VV-SW-001", "VV-AP-001", "VV-CAM-001", "VV-NVR-001"})
        self.assertEqual(next(r for r in rows if r[0] == "VV-SW-050"),
                         ["VV-SW-050", "Library switch", NET, "Switch", "Vidyavihar", "Library, floor 1", "Network", "Active",
                          "Compliant", "", "", "Accessible", "2026-12-22 15:30"])
        self.assertEqual(self.google.values("Pending"), [PENDING_HEAD, self.google.register["Pending"][1]])
        self.assertEqual(self.token.call_args.args[2] if len(self.token.call_args.args) > 2 else self.token.call_args.kwargs["scope"],
                         "https://www.googleapis.com/auth/spreadsheets")

    def test_replaces_all_tabs_in_one_request(self):
        for tab in ("Info", "Assets", "Pending"):
            self.google.add(tab, [["old"] * 20 for _ in range(500)], rows=500, columns=20)
        self.run_job()
        writes = self.google.sent("POST", DASHBOARD)
        self.assertEqual(len(writes), 1)
        filled = [r["updateCells"] for r in writes[0][2]["requests"] if "updateCells" in r]
        self.assertEqual(len(filled), 3)
        for cell in (c for f in filled for line in f["rows"] for c in line["values"]):
            self.assertEqual(list(cell["userEnteredValue"]), ["stringValue"])
            self.assertIsInstance(cell["userEnteredValue"]["stringValue"], str)
        for tab in self.google.tabs:
            self.assertNotIn("old", [c for r in self.google.values(tab) for c in r])
        self.assertEqual(len(self.google.values("Info")), 2)

    def test_formula_stays_text(self):
        self.google.register["Master Inventory"][1] = row(name="=1+1")
        self.run_job()
        self.assertIn('{"userEnteredValue": {"stringValue": "=1+1"}}', json.dumps(self.google.sent("POST", DASHBOARD)[-1][2]))

    def test_one_refreshed_switch_does_not_make_all_look_checked(self):
        self.latest["devices"] = [switch(5, age_h=30), switch(6, age_h=0, refreshedAt="2026-12-22T11:00:00Z")]
        self.save()
        self.assertEqual(self.run_job(), 0)
        self.assertEqual(self.google.values("Info")[1][3], "2026-12-21 10:30")

    def test_an_empty_pending_tab_is_fine(self):
        self.google.register["Pending"] = [PENDING_HEAD]
        self.assertEqual(self.run_job(), 0)
        self.assertEqual(self.google.values("Pending"), [PENDING_HEAD])

    def test_register_is_only_read(self):
        self.run_job()
        self.google.errors = {(DASHBOARD, "POST"): cctv_sheet.SheetError("Google answered 500")}
        self.run_job()
        calls = [r for r in self.google.requests if REGISTER in r[1]]
        self.assertEqual(len(calls), 2)
        self.assertEqual({(m, b) for m, _, b in calls}, {("GET", None)})

    def test_failure_keeps_figures(self):
        self.run_job()
        good = copy.deepcopy(self.google.tabs)
        later = NOW + timedelta(minutes=30)

        def register(rows):
            return lambda: self.google.register.update({"Master Inventory": rows})

        def refuse(text):
            return lambda: self.google.errors.update({(REGISTER, "GET"): cctv_sheet.SheetError(text)})

        def lose(name):
            return lambda: os.remove(self.store.path(name))

        def no_campus():
            self.cfg["assets"]["ayurvihar_entities"] = ["Renamed tab"]

        def broken():
            self.store.write({"devices": ["not a device"]}, "latest.json")

        for code, breaks in (
            ("register-empty", register([])), ("register-empty", register([HEAD])), ("register-columns", register([["x"], ["y"]])),
            ("register-too-long", register([HEAD, *[row()] * 2999])),
            ("no-switches", lose("latest.json")), ("no-cctv", lose("cctv.json")), ("cctv-campus-missing", no_campus),
            ("register-http-403", refuse("Google refused the sheet (403). Share it with the service account's email")),
            ("register-http-500", refuse("Google answered 500: made-up text")),
            ("register-tab-missing", refuse("A monitored tab does not exist in the sheet (Google answered 400: Unable to parse range: x)")),
            ("register-unreachable", refuse("Cannot reach Google (URLError).")),
            ("job-error", broken),
        ):
            with self.subTest(code=code):
                saved = copy.deepcopy((self.google.register, self.latest, self.cctv))
                self.google.tabs, self.google.requests = copy.deepcopy(good), []
                breaks()
                self.assertEqual(self.run_job(now=later), 1)
                self.assertEqual(self.google.sent("POST", ""), [])
                want = copy.deepcopy(good)
                want["Info"]["cells"][1][1:3] = ["2026-12-22 17:00", code]
                self.assertEqual(self.google.tabs, want)
                self.assertIn(code, self.logged)
                self.google.register, self.latest, self.cctv = saved
                self.google.errors = {}
                self.cfg["assets"]["ayurvihar_entities"] = []
                self.save()

    def test_a_failed_write_is_noted_too(self):
        self.run_job()
        self.google.errors = {(DASHBOARD, "POST"): cctv_sheet.SheetError("Google answered 503: made-up text")}
        self.assertEqual(self.run_job(now=NOW + timedelta(minutes=30)), 1)
        self.assertEqual(self.google.values("Info")[1][:3], ["2026-12-22 16:30", "2026-12-22 17:00", "dashboard-http-503"])

    def test_a_sheet_that_cannot_be_reached_at_all_ends_quietly(self):
        self.google.errors = {(DASHBOARD, None): cctv_sheet.SheetError("Google answered 403")}
        self.assertEqual(self.run_job(), 1)
        self.assertIn("dashboard-http-403", self.logged)

    def test_no_login_is_an_error_without_a_request(self):
        self.token.side_effect = cctv_sheet.SheetError("Google answered 400: made-up detail")
        self.assertEqual(self.run_job(), 1)
        self.assertEqual(self.google.requests, [])
        self.assertIn("google-login", self.logged)
        with open(self.cfg["assets"]["service_account_file"], "w", encoding="utf-8") as fh:
            fh.write("[]")
        self.assertEqual(self.run_job(), 1)
        self.assertIn("key-file", self.logged)
        os.remove(self.cfg["assets"]["service_account_file"])
        self.assertEqual(self.run_job(), 1)
        self.assertIn("key-file", self.logged)

    def test_state_saved_before_the_sheet_is_written(self):
        self.google.errors = {(DASHBOARD, "POST"): cctv_sheet.SheetError("Google answered 500")}
        self.assertEqual(self.run_job(), 1)
        state = self.store.read("state", "assets.json")
        self.assertEqual(state["ids"]["sw:ip:192.0.2.6"], "VV-SW-001")

    def test_ids_and_checks_survive_the_next_run(self):
        self.run_job()
        self.latest["devices"] = [switch(4), switch(6), switch(5, status="failed", clock=None)]
        self.save()
        self.assertEqual(self.run_job(now=NOW + timedelta(minutes=30)), 0)
        rows = {r[0]: r for r in self.google.values("Assets")}
        self.assertEqual(rows["VV-SW-001"][1], "example-sw-6")
        self.assertEqual(rows["VV-SW-002"][1], "example-sw-4")
        self.assertEqual(rows["VV-SW-050"][8:13], ["Compliant", "", "", "Not accessible", "2026-12-22 15:30"])

    def test_log_has_no_asset_text(self):
        self.run_job()
        self.google.errors = {(REGISTER, "GET"): cctv_sheet.SheetError("Google answered 400: Library switch 192.0.2.5")}
        self.run_job()
        self.store.write({"devices": ["Library switch"]}, "latest.json")
        self.google.errors = {}
        first = self.logged
        self.run_job()
        for text in ("Library", "example-", "192.0.2", "made-up", "VV-SW", "Contact"):
            self.assertNotIn(text, first + self.logged)

    def test_the_count_is_logged(self):
        self.run_job()
        self.assertIn("6 assets", self.logged)

    def test_only_one_at_a_time(self):
        """A run by hand beside the timer could give one number to two devices."""
        self.assertTrue(self.store.acquire({}, assets.LOCK))
        self.assertEqual(self.run_job(), 2)
        self.assertEqual(self.google.requests, [])
        stopped = time.time() - 11 * 60  # left by a run that systemd stopped
        os.utime(self.store.path("state", assets.LOCK), (stopped, stopped))
        self.assertEqual(self.run_job(), 0)
        self.assertEqual(self.run_job(), 0)  # and it gives its own lock back

    def test_off(self):
        self.cfg = config.validate(raw_config(self.dir))
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(assets.run(self.cfg, http=self.google), 0)
        self.assertEqual(out.getvalue(), "Assets: off\n")
        self.token.assert_not_called()

    def test_the_page_gets_the_tabs_it_was_tested_with(self):
        """tests/asset-register.cjs feeds this file through the page's own mapper. To renew it after a deliberate change of the
        Sheet's format: ASSETS_WRITE_TABS=1 python -m unittest tests.test_assets_job"""
        bad = [{"host": "192.0.2.9", "status": "in use", "default": False}]
        clock = switch()["clock"]
        self.latest["devices"] = [switch(5), switch(6, status="failed", clock=None), switch(7, clock=dict(clock, servers=bad)),
                                  switch(8, clock=dict(clock, offsetSec=600))]
        self.cctv["devices"] += [cctv_device(n=21, campus=None, tab="Entity B", status="down")]
        self.cfg["assets"]["ayurvihar_entities"] = ["Entity B"]
        self.save()
        self.google.register["Master Inventory"] += [
            row(id="VV-VM-002", ntp="No", exception="Example reason"), row(id="VV-VM-003", status="Inactive"),
            row(id="CL-AWS-001", campus="Cloud (AWS)", ntp="Yes"), row(id="VV-FW-001", category=NET, type="Firewall")]
        self.assertEqual(self.run_job(), 0)
        tabs = {name.lower(): self.google.values(name) for name in ("Info", "Assets", "Pending")}
        if os.environ.get("ASSETS_WRITE_TABS"):
            with open(PAGE_TABS, "w", encoding="utf-8") as fh:
                json.dump(tabs, fh, indent=1)
                fh.write("\n")
        with open(PAGE_TABS, encoding="utf-8") as fh:
            self.assertEqual(json.load(fh), tabs)
        self.assertEqual({r[8] for r in tabs["assets"][1:]}, {"Compliant", "Not synced", "NTP pending", "Cannot verify",
                                                               "Under review", "Not applicable", "Inactive"})
        self.assertEqual({r[2] for r in tabs["assets"][1:]}, {NET, TV, "Servers & Storage"})


    def test_campus_comes_from_the_settings(self):
        self.cctv["devices"].append(cctv_device(n=22, campus=None, tab="Entity B"))
        self.save()
        self.cfg["assets"]["ayurvihar_entities"] = ["Entity B"]
        self.assertEqual(self.run_job(), 0)
        cameras = {r[5]: r[4] for r in self.google.values("Assets")[1:] if r[3] == "IP Camera"}
        self.assertEqual(cameras, {"Entity A": "Vidyavihar", "Entity B": "Ayurvihar"})


class Config(unittest.TestCase):
    def check(self, **section):
        return config.validate(raw_config("unused", **section))["assets"]

    def test_config(self):
        self.assertFalse(self.check()["register_id"])
        self.assertFalse(self.check(register_id="", dashboard_id="", service_account_file="", approved_time_servers=[])["register_id"])
        good = settings("unused", approved_time_servers=[" 192.0.2.1 ", "Time.Example.org", ""])
        self.assertEqual(self.check(**good), {**good, "approved_time_servers": ["192.0.2.1", "time.example.org"]})
        cctv_key = os.path.join("unused", "cctv-key.json")
        for change in ({"dashboard_id": ""}, {"register_id": ""}, {"dashboard_id": REGISTER}, {"approved_time_servers": []},
                       {"approved_time_servers": [" "]}, {"approved_time_servers": "192.0.2.1"}, {"approved_time_servers": [1]},
                       {"service_account_file": ""}, {"service_account_file": cctv_key}, {"register_id": "too-short"},
                       {"ayurvihar_entities": "Entity B"}, {"ayurvihar_entities": [""]}, {"ayurvihar_entities": [1]},
                       {"dashboard_id": f"https://example.test/{DASHBOARD}"}, {"dashboard_id": OTHER}):
            with self.subTest(change=change), self.assertRaisesRegex(config.ConfigError, r"assets\."):
                self.check(**{**good, **change})


class CommandLine(unittest.TestCase):
    def main(self, cfg, *args):
        out = io.StringIO()
        with mock.patch.object(config, "load", return_value=cfg), mock.patch("logging.basicConfig"), \
                mock.patch("logging.FileHandler"), mock.patch("netmon.creds.status", return_value=[]), redirect_stdout(out):
            return cli.main(list(args)), out.getvalue()

    def test_verb_and_check_config(self):
        with tempfile.TemporaryDirectory() as d:
            on, off = config.validate(raw_config(d, **settings(d))), config.validate(raw_config(d))
            with mock.patch.object(assets, "run", return_value=1) as run:
                self.assertEqual(self.main(on, "assets")[0], 1)
                run.assert_called_once_with(on)
            text = self.main(on, "check-config")[1]
            self.assertIn("Asset register: on, 1 approved time server", text)
            self.assertRegex(text, r"MISSING .*assets-key\.json")
            self.assertNotIn(REGISTER, text)
            self.assertIn("Asset register: off", self.main(off, "check-config")[1])


if __name__ == "__main__":
    unittest.main()
