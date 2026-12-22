"""netmon publish: a view-only copy of the dashboard files in two private Google Sheets, for use off campus.

Each spreadsheet has one tab, `Copy`. A1 holds JSON: the time of the copy and, per file, its column, how many cells it
fills and a digest. Every file has its own column: gzip, then base64, cut into cells. site/shared/copy.js reads it.

- All 200 cells of a changed column (blank after the last part) and A1 go in one request, so a reader never sees half a
  copy or text left by a longer file. Files that did not change are not sent again; A1 always is.
- It logs in to no switch or NVR and never writes to the CCTV source sheet (config.validate_publish refuses its ID).
"""
import base64
import gzip
import hashlib
import json
import logging
import os
import time
import urllib.request
from datetime import datetime, timezone

from . import cctv_sheet
from .cctv_sheet import SheetError, _http
from .store import Store

log = logging.getLogger("netmon.publish")
WRITE_SCOPE = "https://www.googleapis.com/auth/spreadsheets"
CELL_CHARS = 45_000  # Google's limit is 50,000 characters in a cell
MAX_CELLS = 200
TAB = "Copy"
STATE_FILE = ("state", "publish.json")
LOCK = "publish.lock"
LOCK_STALE_SECONDS = 4 * 60  # systemd stops the job after 3 minutes: an older lock was left by a stopped publish
SHEETS = (  # label for the log, key in cfg["publish"], {file: column}
    ("network", "network_sheet_id", {"latest": "B", "reachability": "C", "uplinks": "D"}),
    ("CCTV", "cctv_sheet_id", {"cctv": "B"}),
)


def pack(raw):
    """The cells for one file. The same bytes always give the same cells."""
    text = base64.b64encode(gzip.compress(raw, mtime=0)).decode()
    cells = [text[i:i + CELL_CHARS] for i in range(0, len(text), CELL_CHARS)]
    if len(cells) > MAX_CELLS:
        raise SheetError(f"A file needs {len(cells)} cells; the copy holds at most {MAX_CELLS}")
    return cells


def _read(store, name):
    try:
        with open(store.path(f"{name}.json"), "rb") as fh:
            return fh.read()
    except FileNotFoundError:
        return None


def _changes(store, columns, sent, everything):
    """(files for A1, value ranges to send). sent: what the sheet's columns are known to hold, {file: entry}."""
    files, blocks = {}, []
    for name, column in columns.items():
        raw = _read(store, name)
        if raw is None:
            continue
        digest = hashlib.sha256(raw).hexdigest()[:16]
        last = sent.get(name) or {}
        if not everything and (last.get("digest"), last.get("column")) == (digest, column):
            files[name] = last
            continue
        cells = pack(raw)
        files[name] = {"column": column, "cells": len(cells), "digest": digest}
        blocks.append({"range": f"{TAB}!{column}1:{column}{MAX_CELLS}",
                       "values": [[cell] for cell in cells + [""] * (MAX_CELLS - len(cells))]})
    return files, blocks


def _write(sheet_id, meta, blocks, token, http):
    a1 = {"range": f"{TAB}!A1", "values": [[json.dumps(meta, separators=(",", ":"))]]}
    http(urllib.request.Request(
        f"{cctv_sheet.SHEETS_API}{sheet_id}/values:batchUpdate", method="POST",
        data=json.dumps({"valueInputOption": "RAW", "data": [a1, *blocks]}).encode(),
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"}))


def publish(cfg, http=_http, now=None, everything=False):
    """Copy the changed files to the sheets in [publish]. 0 done or off, 1 something failed (sent again next time),
    2 another publish is running."""
    wanted = [(label, cfg["publish"][key], columns) for label, key, columns in SHEETS if cfg["publish"][key]]
    if not wanted:
        log.info("Off-campus copy is off: no sheet ID under [publish]")
        return 0
    store = Store(cfg["collector"]["data_dir"])
    try:
        if time.time() - os.path.getmtime(store.path("state", LOCK)) > LOCK_STALE_SECONDS:
            store.release(LOCK)
    except FileNotFoundError:
        pass
    if not store.acquire({}, LOCK):
        log.warning("Another publish is running; nothing done")
        return 2
    try:
        return _publish(cfg, store, wanted, http, now or datetime.now(timezone.utc), everything)
    finally:
        store.release(LOCK)


def _publish(cfg, store, wanted, http, now, everything):
    try:
        token = cctv_sheet.access_token(cctv_sheet.load_key(cfg["cctv"]["service_account_file"]), http=http,
                                        scope=WRITE_SCOPE)
    except Exception as exc:
        log.error("Off-campus copy failed: %s", _reason(exc))
        return 1
    before = store.read(*STATE_FILE, default={}) or {}
    state = {sheet_id: before.get(sheet_id) or {} for _, sheet_id, _ in wanted}
    failed = False
    for label, sheet_id, columns in wanted:
        try:
            files, blocks = _changes(store, columns, state[sheet_id], everything)
            # Until Google accepts the write nobody knows what these columns hold (the answer can get lost), so they
            # are forgotten first and remembered again only afterwards.
            sending = {name for name, entry in files.items() if entry is not state[sheet_id].get(name)}
            if sending:
                state[sheet_id] = {n: e for n, e in state[sheet_id].items() if n not in sending}
                store.write(state, *STATE_FILE)
            _write(sheet_id, {"v": 1, "copiedAt": cctv_sheet._iso(now), "files": files}, blocks, token, http)
            if sending:
                state[sheet_id].update(files)
                store.write(state, *STATE_FILE)
            log.info("Off-campus copy, %s: %d of %d files sent, %d cells", label, len(sending), len(files),
                     sum(files[name]["cells"] for name in sending))
        except Exception as exc:  # one sheet must not stop the other
            log.error("Off-campus copy, %s failed (sent again next time): %s", label, _reason(exc))
            failed = True
    return 1 if failed else 0


def _reason(exc):
    """SheetError texts are written for the log. Anything else is named only: its text could hold content."""
    return str(exc) if isinstance(exc, SheetError) else exc.__class__.__name__
