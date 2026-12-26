"""netmon assets: fills the private Google Sheet behind the hub's IT Asset Register page.

It reads the asset register (a Google Sheet people keep; only ever read), netmon's latest.json and cctv.json, works out
every status (assets_inventory.py, assets_rules.py) and replaces the three tabs of the dashboard Sheet in one request.

- It logs in to no device. Its Google account is its own: Viewer on the register, Editor on the dashboard Sheet.
- When a part is missing or cannot be read, the figures stay and only Last attempt and Last result change.
- The log gets counts and error codes only: Google's error texts can hold content.
"""
import json
import logging
import os
import re
import time
import urllib.request
from datetime import datetime, timedelta, timezone

from . import cctv_sheet
from .assets_inventory import InventoryError, build
from .assets_rules import parse_time
from .cctv_sheet import SheetError
from .store import Store

log = logging.getLogger("netmon.assets")
WRITE_SCOPE = "https://www.googleapis.com/auth/spreadsheets"
IST = timezone(timedelta(hours=5, minutes=30))
REGISTER_TABS = ("Master Inventory", "Pending")
ROW_LIMIT = 3000  # read_tabs reads no further, so a tab this long may be cut off
STATE_FILE = ("state", "assets.json")
LOCK = "assets.lock"
LOCK_STALE_SECONDS = 10.5 * 60  # systemd stops the job after 10 minutes: an older lock was left by a stopped run
INFO = ("Data as of", "Last attempt", "Last result", "Switches checked", "CCTV checked", "Register read")
ASSETS = {"id": "ID", "name": "Name", "category": "Category", "type": "Type", "campus": "Campus", "location": "Location",
          "division": "Division", "assetStatus": "Asset status", "ntpStatus": "NTP status", "reason": "Reason",
          "action": "Action", "access": "Access", "lastChecked": "Last checked"}
PENDING = {"category": "Category", "division": "Division", "contact": "Contact", "list": "Asset list", "access": "Access",
           "due": "Due date"}


class JobError(RuntimeError):
    """str() is the code for the log and Last result."""


def _code(exc, where):
    """A short code for a failed request to Google."""
    text = str(exc)
    if "Unable to parse range" in text:
        return f"{where}-tab-missing"
    status = re.search(r"(?:answered |\()([45]\d\d)\b", text)
    return f"{where}-http-{status.group(1)}" if status else f"{where}-unreachable"


def _ist(at):
    at = parse_time(at) if isinstance(at, str) else at
    return at.astimezone(IST).strftime("%Y-%m-%d %H:%M") if at else ""


class Dashboard:
    """The dashboard Sheet: everything at once, or only the note that an attempt failed."""

    def __init__(self, sheet_id, token, http):
        self._url, self._token, self._http = cctv_sheet.SHEETS_API + sheet_id, token, http

    def _call(self, method, path, body=None):
        headers = {"Authorization": f"Bearer {self._token}"}
        if body is not None:
            headers["Content-Type"], body = "application/json", json.dumps(body).encode()
        try:
            return self._http(urllib.request.Request(self._url + path, data=body, headers=headers, method=method))
        except SheetError as exc:
            raise JobError(_code(exc, "dashboard")) from None

    def _tab_ids(self, names):
        found = self._call("GET", "?fields=sheets.properties(sheetId,title)").get("sheets", [])
        ids = {s["properties"]["title"]: s["properties"]["sheetId"] for s in found}
        missing = [{"addSheet": {"properties": {"title": n}}} for n in names if n not in ids]
        if missing:
            made = self._call("POST", ":batchUpdate", {"requests": missing})["replies"]
            ids.update((r["addSheet"]["properties"]["title"], r["addSheet"]["properties"]["sheetId"]) for r in made)
        return ids

    def replace(self, tables):
        """All tabs in one request: Google applies all of it or nothing. Every cell is written as text, so none can run as a
        formula. The grid is cut to the new size, so nothing of a longer list stays."""
        ids, requests = self._tab_ids(tables), []
        for tab, rows in tables.items():
            size = {"rowCount": max(len(rows), 2), "columnCount": len(rows[0])}
            requests.append({"updateSheetProperties": {"properties": {"sheetId": ids[tab], "gridProperties": size},
                                                       "fields": "gridProperties.rowCount,gridProperties.columnCount"}})
            cells = [{"values": [{"userEnteredValue": {"stringValue": str(c)}} for c in r]} for r in rows]
            requests.append({"updateCells": {"range": {"sheetId": ids[tab]}, "fields": "userEnteredValue", "rows": cells}})
        self._call("POST", ":batchUpdate", {"requests": requests})

    def failed(self, when, code):
        self._call("PUT", "/values/Info!B2:C2?valueInputOption=RAW", {"values": [[when, code]]})


def run(cfg, http=cctv_sheet._http, now=None):
    """0 done or off, 1 failed (the figures stay; tried again at the next run), 2 another run is going."""
    if not cfg["assets"]["register_id"]:
        print("Assets: off")
        return 0
    store = Store(cfg["collector"]["data_dir"])
    try:
        if time.time() - os.path.getmtime(store.path("state", LOCK)) > LOCK_STALE_SECONDS:
            store.release(LOCK)
    except FileNotFoundError:
        pass
    if not store.acquire({}, LOCK):
        log.warning("Another asset register update is running; nothing done")
        return 2
    try:
        return _run(cfg, store, http, now or datetime.now(timezone.utc))
    finally:
        store.release(LOCK)


def _run(cfg, store, http, now):
    try:
        key = cctv_sheet.load_key(cfg["assets"]["service_account_file"])
    except Exception:  # missing, unreadable or not a key
        log.error("Asset register update failed: key-file")
        return 1
    try:
        token = cctv_sheet.access_token(key, http=http, scope=WRITE_SCOPE)
    except Exception:  # a key that cannot sign, or Google's refusal
        log.error("Asset register update failed: google-login")
        return 1
    sheet = Dashboard(cfg["assets"]["dashboard_id"], token, http)
    try:
        tables = _tables(cfg, store, token, http, now)
        sheet.replace(tables)
    except Exception as exc:
        code = str(exc) if isinstance(exc, (InventoryError, JobError)) else "job-error"
        log.error("Asset register update failed, the figures stay as they were: %s%s", code,
                  f" ({exc.__class__.__name__})" if code == "job-error" else "")
        try:
            sheet.failed(_ist(now), code)
        except Exception as again:
            log.error("The failed attempt could not be noted in the dashboard Sheet: %s",
                      str(again) if isinstance(again, JobError) else again.__class__.__name__)
        return 1
    log.info("Asset register updated: %d assets, %d pending rows", len(tables["Assets"]) - 1, len(tables["Pending"]) - 1)
    return 0


def _with_campus(cctv, ayurvihar):
    """cctv.json of this version does not say which campus a device is on: the tabs named in the settings are Ayurvihar.
    A named tab without devices is an error, or a renamed tab would silently count as Vidyavihar."""
    if not isinstance(cctv, dict):
        return cctv
    devices = cctv.get("devices") or []
    if set(ayurvihar) - {d.get("tab") for d in devices}:
        raise JobError("cctv-campus-missing")
    return {**cctv, "devices": [{**d, "campus": "SAV" if d.get("tab") in ayurvihar else "SVV"} for d in devices]}


def _tables(cfg, store, token, http, now):
    try:
        tabs = cctv_sheet.read_tabs(cfg["assets"]["register_id"], REGISTER_TABS, token, http=http)
    except SheetError as exc:
        raise JobError(_code(exc, "register")) from None
    register, pending = (tabs.get(t) or [] for t in REGISTER_TABS)
    if max(len(register), len(pending)) >= ROW_LIMIT:
        raise JobError("register-too-long")
    latest, cctv = store.read("latest.json"), store.read("cctv.json")
    cctv = _with_campus(cctv, cfg["assets"]["ayurvihar_entities"])
    assets, waiting, state = build(register, pending, latest, cctv, store.read(*STATE_FILE),
                                   set(cfg["assets"]["approved_time_servers"]), now)
    store.write(state, *STATE_FILE)  # before the Sheet: an ID that is published is always saved
    # The newest clock read of a full run. A switch that was refreshed on its own says nothing about the others, and
    # generatedAt says nothing about clocks.
    checked = max((d["clock"]["readAt"] for d in latest["devices"]
                   if (d.get("clock") or {}).get("readAt") and not d.get("refreshedAt")), default="")
    info = [_ist(now), _ist(now), "ok", _ist(checked), _ist(cctv.get("generatedAt") or ""), _ist(now)]
    return {"Info": [list(INFO), info],
            "Assets": [list(ASSETS.values()),
                       *([_ist(a[k]) if k == "lastChecked" else a[k] for k in ASSETS] for a in assets)],
            "Pending": [list(PENDING.values()), *([r[k] for k in PENDING] for r in waiting)]}
