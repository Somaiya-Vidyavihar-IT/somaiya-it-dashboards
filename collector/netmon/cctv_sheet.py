"""CCTV dashboard, sheet mode: the CCTV Google Sheet is the master list; the collector checks every device itself.

- The sheet is read with a Google service account (read-only Sheets scope). Its JSON key lives only on the
  collector host (cctv.service_account_file); the sheet is shared with the account's email as Viewer.
- Which entities are this server's: the Campus column of the Email Config tab holds a code from the Campuses tab, and
  config.toml's [campus] serves lists the codes this server checks. Every other entity is left to another server:
  its tab is not read, pinged or emailed about (see campus.py and load_sheet).
- Which of those tabs are read: the Email Config tab's Monitor column decides (rows with Monitor = Yes, one tab per site name).
  1) Monitor column with Yes rows: those tabs (none of them this server's: nothing, and a Sheet problem says so).
  2) Column but no Yes row for any campus: keep the previous list, else cctv.sheet_tabs.
  3) No Monitor column: cctv.sheet_tabs; if the column was in use before (renamed or deleted), a Sheet problem says so
  and, while cctv.sheet_tabs is empty, the previous list is kept. 4) Email Config unreadable: keep the previous list,
  else cctv.sheet_tabs.
  Names are matched exactly; a name with no tab is skipped and reported as a sheet problem. In each tab the header row is the first row with
  an "IP" cell; the columns used are Location, "Device Type" or "Particulars", IP, and when present Model,
  Serial No., Warranty, Date of Expiry and Status. Rows typed NVR are NVRs; camera/CCTV rows are cameras;
  HDD rows are skipped; anything else, bad IPs and duplicates are reported as sheet problems.
  Exception: a camera listed in its own entity's tab and in a cctv.shared_tabs tab (the security team's) is kept
  under both: pinged once, counted once in the campus totals, shown and mailed for each tab ("sharedWith").
- Up/down: ICMP echo (or a TCP connect to cctv.tcp_ports) from the collector. Every device gets cctv.check_tries
  attempts (default 5, all sent) and is up when at least cctv.check_up_percent of them answer (default 80: 4 of 5).
  "Down since" is the collector's own history in state/cctv-reach.json: "observed" when a device that answered
  in an earlier round stops answering, "first-seen" when it was already down the first time it was checked.
"""
import base64
import ipaddress
import json
import logging
import re
import socket
import struct
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone

from .campus import CAMPUSES_TAB, assign, limit, parse_campuses

log = logging.getLogger("netmon.cctv.sheet")
SCOPE = "https://www.googleapis.com/auth/spreadsheets.readonly"
SHEETS_API = "https://sheets.googleapis.com/v4/spreadsheets/"
CACHE_FILE = ("state", "cctv-sheet-cache.json")
REACH_FILE = ("state", "cctv-reach.json")
NVR_RE = re.compile(r"\bnvr", re.I)
CAMERA_RE = re.compile(r"cam|cctv|ptz|dome|bullet", re.I)
SKIP_RE = re.compile(r"\bhdd\b|hard ?dis[ck]", re.I)


class SheetError(RuntimeError):
    pass


def _iso(dt):
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z") if dt else None


def _utc(text):
    try:
        return datetime.fromisoformat(str(text).replace("Z", "+00:00")) if text else None
    except ValueError:
        return None


# ---------------------------------------------------------------- Google service account (JWT bearer)

def _b64(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def make_assertion(key, now=None, scope=SCOPE):
    """Signed JWT asking Google for a Sheets token (read-only unless `scope` says otherwise: only publish.py does) for
    the service account in `key` (parsed JSON)."""
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import padding
    now = int(now if now is not None else time.time())
    header = {"alg": "RS256", "typ": "JWT"}
    if key.get("private_key_id"):
        header["kid"] = key["private_key_id"]
    claims = {"iss": key["client_email"], "scope": scope, "aud": key.get("token_uri") or "https://oauth2.googleapis.com/token",
              "iat": now, "exp": now + 3600}
    signing = _b64(json.dumps(header, separators=(",", ":")).encode()) + "." + \
        _b64(json.dumps(claims, separators=(",", ":")).encode())
    pk = serialization.load_pem_private_key(key["private_key"].encode(), password=None)
    sig = pk.sign(signing.encode(), padding.PKCS1v15(), hashes.SHA256())
    return signing + "." + _b64(sig)


def _http(req, timeout=30):
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.load(resp)
    except urllib.error.HTTPError as exc:
        try:
            detail = json.load(exc).get("error", "")
            detail = detail.get("message", "") if isinstance(detail, dict) else detail
        except (ValueError, AttributeError):
            detail = ""
        raise SheetError(f"Google answered {exc.code}{': ' + str(detail)[:300] if detail else ''}")
    except (urllib.error.URLError, OSError) as exc:
        raise SheetError(f"Cannot reach Google ({exc.__class__.__name__}). The collector host needs HTTPS to "
                         "oauth2.googleapis.com and sheets.googleapis.com.")


def load_key(path):
    try:
        with open(path, encoding="utf-8") as fh:
            key = json.load(fh)
    except FileNotFoundError:
        raise SheetError(f"Service account key not found: {path}. Copy the JSON key there (see the setup guide).")
    except (OSError, ValueError) as exc:
        raise SheetError(f"Service account key {path} could not be read: {exc.__class__.__name__}")
    if key.get("type") != "service_account" or not key.get("client_email") or not key.get("private_key"):
        raise SheetError(f"{path} is not a Google service account JSON key")
    return key


def access_token(key, http=_http, scope=SCOPE):
    body = urllib.parse.urlencode({"grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
                                   "assertion": make_assertion(key, scope=scope)}).encode()
    req = urllib.request.Request(key.get("token_uri") or "https://oauth2.googleapis.com/token", data=body,
                                 headers={"Content-Type": "application/x-www-form-urlencoded"}, method="POST")
    token = http(req).get("access_token")
    if not token:
        raise SheetError("Google did not issue an access token for the service account")
    return token


def a1_range(tab):
    return "'" + tab.replace("'", "''") + "'!A1:Z3000"


def read_tabs(sheet_id, tabs, token, http=_http):
    """{tab: rows} for the listed tabs (formatted values, as shown in the sheet)."""
    query = [("ranges", a1_range(t)) for t in tabs] + [("majorDimension", "ROWS"),
                                                      ("valueRenderOption", "FORMATTED_VALUE")]
    url = SHEETS_API + urllib.parse.quote(sheet_id) + "/values:batchGet?" + urllib.parse.urlencode(query)
    req = urllib.request.Request(url, headers={"Authorization": "Bearer " + token})
    try:
        data = http(req)
    except SheetError as exc:
        if "Unable to parse range" in str(exc):
            raise SheetError(f"A monitored tab does not exist in the sheet ({exc}). Check the names "
                             f"{tabs} against the tab names exactly.")
        if " 403" in str(exc) or "answered 403" in str(exc):
            raise SheetError("Google refused the sheet (403). Share it with the service account's email as Viewer "
                             "and enable the Google Sheets API in its project.")
        raise
    out = {}
    for tab, vr in zip(tabs, data.get("valueRanges", [])):
        out[tab] = vr.get("values", [])
    return out


def list_tabs(sheet_id, token, http=_http):
    """Titles of every tab in the sheet."""
    url = SHEETS_API + urllib.parse.quote(sheet_id) + "?fields=sheets.properties.title"
    data = http(urllib.request.Request(url, headers={"Authorization": "Bearer " + token}))
    return [s.get("properties", {}).get("title", "") for s in data.get("sheets", [])]


def resolve_tabs(email_cfg, previous, config_tabs, existing, email_tab, column_seen=False):
    """(tabs, tabsFrom, problems): which tabs to monitor. email_cfg None = Email Config could not be read;
    existing None = the sheet's tab names are not known (nothing is filtered out); column_seen = this sheet's
    Email Config tab had a Monitor column at some earlier read (remembered in the sheet cache)."""
    problems = []

    def problem(issue, text):
        problems.append({"tab": email_tab or "Email Config", "row": None, "issue": issue, "text": text})

    def filt(names, monitor):
        out = []
        for t in names:
            if t in out:
                continue
            if email_tab and t == email_tab:
                problem("the Email Config tab cannot be monitored", t)
            elif existing is not None and t not in existing:
                problem(f"Monitor = Yes but there is no tab named {t}" if monitor else f"{t} is not a tab in the sheet", t)
            else:
                out.append(t)
        return out

    if email_cfg is not None and email_cfg["monitorColumn"]:
        ok = filt(email_cfg["monitor"], True)
        if ok:
            return ok, "email-config", problems
        if email_cfg.get("monitorInUse") and not email_cfg["monitor"]:  # the column was not cleared: these are all No
            problem("nothing is monitored: no entity on this server's campuses is marked Monitor = Yes", "")
            return [], "email-config", problems
        case = "no-yes"
    elif email_cfg is None:
        case = "unreadable"
    else:  # no Monitor column; "gone" = it existed before: header renamed or column deleted
        case = "gone" if (previous or column_seen) else "no-column"
    if case in ("no-yes", "unreadable") or (case == "gone" and not config_tabs):
        candidate, src = (previous, "previous") if previous else (config_tabs, "config")
    else:
        candidate, src = config_tabs, "config"
    tabs = filt(candidate, False)
    if tabs and case in ("no-yes", "gone"):
        problem(("no entity is marked Monitor = Yes; " if case == "no-yes"
                 else "the Email Config tab has no Monitor column any more; ")
                + ("still monitoring the previous list" if src == "previous"
                   else "using cctv.sheet_tabs from the VM config"), ", ".join(tabs))
    if not tabs:
        why = {"no-yes": "no entity is marked Monitor = Yes",
               "unreadable": "the Email Config tab could not be read"}.get(case, "the Email Config tab has no Monitor column")
        problem(f"nothing is monitored: {why} and cctv.sheet_tabs is empty", "")
    return tabs, (src if tabs else "none"), problems


# ---------------------------------------------------------------- parsing

def _col(header, *names):
    for i, h in enumerate(header):
        if h in names:
            return i
    return None


def _ip(text):
    t = str(text or "").strip()
    try:
        return str(ipaddress.IPv4Address(t)) if re.fullmatch(r"\d{1,3}(\.\d{1,3}){3}", t) else None
    except ValueError:
        return None


def _shared_ok(tab, tabs_before, shared):
    """A repeated IP is fine when it is in a new tab and at most one of its tabs is not a shared tab."""
    tabs = list(tabs_before) + [tab]
    return tab not in tabs_before and sum(1 for t in tabs if t not in shared) <= 1


def parse(tabs_rows, shared_tabs=()):
    """(devices, problems, counts) from {tab: rows}. shared_tabs: see cctv.shared_tabs.
    Every device gets "key" (its IP; IP@tab for a second listing in a shared tab) and "sharedWith" (the other tabs)."""
    devices, problems, seen = [], [], {}
    shared = set(shared_tabs or ())
    skipped = 0
    for tab, rows in tabs_rows.items():
        hi = next((i for i, r in enumerate(rows[:10]) if any(str(c).strip().lower() == "ip" for c in r)), None)
        if hi is None:
            problems.append({"tab": tab, "row": None, "issue": "no header row with an \"IP\" column", "text": ""})
            continue
        head = [str(c).strip().lower() for c in rows[hi]]
        c_ip, c_loc = _col(head, "ip"), _col(head, "location")
        c_type = _col(head, "device type", "particulars", "type")
        if c_type is None:
            problems.append({"tab": tab, "row": hi + 1, "issue": "no \"Device Type\" or \"Particulars\" column", "text": ""})
            continue
        opt = {k: _col(head, *names) for k, names in (("model", ("model",)), ("serial", ("serial no.", "serial no", "serial")),
                                                      ("warranty", ("warranty",)), ("expiry", ("date of expiry", "expiry")),
                                                      ("sheetStatus", ("status",)))}
        nvr = None
        for i, r in enumerate(rows[hi + 1:], start=hi + 2):
            cell = lambda c: str(r[c]).strip() if c is not None and c < len(r) and r[c] is not None else ""
            typ, raw_ip, loc = cell(c_type), cell(c_ip), cell(c_loc)
            if not (typ or raw_ip or loc):
                continue
            if SKIP_RE.search(typ):
                skipped += 1
                continue
            kind = "nvr" if NVR_RE.search(typ) else "camera" if CAMERA_RE.search(typ) else None
            if not kind:
                problems.append({"tab": tab, "row": i, "issue": "unknown device type" if typ else "device type is blank",
                                 "text": (typ or loc)[:120]})
                continue
            ip = _ip(raw_ip)
            if not ip:
                problems.append({"tab": tab, "row": i, "issue": "IP missing or not valid" if raw_ip else "IP is blank",
                                 "text": raw_ip[:60] if raw_ip else loc[:120]})
                continue
            if ip in seen and not _shared_ok(tab, [t for t, _ in seen[ip]], shared):
                first = seen[ip][0]
                problems.append({"tab": tab, "row": i, "issue": f"duplicate IP (also {first[0]} row {first[1]})", "text": ip})
                continue
            key = ip if ip not in seen else f"{ip}@{tab}"
            seen.setdefault(ip, []).append((tab, i))
            dev = {"kind": kind, "matchedBy": "sheet", "name": loc or ip, "ip": ip, "key": key, "institute": tab, "tab": tab, "row": i,
                   "location": "", "type": typ, "vendor": "", "nvr": None if kind == "nvr" else nvr}
            for k, c in opt.items():
                dev[k] = cell(c)
            dev["model"] = dev.get("model") or ""
            if kind == "nvr":
                nvr = f"{loc or ip} ({ip})"
            devices.append(dev)
    for d in devices:
        d["sharedWith"] = [t for t, _ in seen[d["ip"]] if t != d["tab"]]
    return devices, problems, skipped


def unique(devices):
    """One entry per IP (the first listing): a shared camera is one device in the campus totals."""
    out, ips = [], set()
    for d in devices:
        if d["ip"] not in ips:
            ips.add(d["ip"])
            out.append(d)
    return out


# ---------------------------------------------------------------- checks

def _ping_windows(ip, timeout_ms):
    import ctypes
    from ctypes import wintypes  # noqa: F401  (loads the Windows types on this platform only)
    iph = ctypes.WinDLL("iphlpapi")
    iph.IcmpCreateFile.restype = ctypes.c_void_p
    iph.IcmpSendEcho.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_char_p, ctypes.c_ushort, ctypes.c_void_p,
                                 ctypes.c_void_p, ctypes.c_ulong, ctypes.c_ulong]
    iph.IcmpSendEcho.restype = ctypes.c_ulong
    iph.IcmpCloseHandle.argtypes = [ctypes.c_void_p]
    handle = iph.IcmpCreateFile()
    if not handle or handle == ctypes.c_void_p(-1).value:
        return None
    try:
        data = b"netmon-cctv"
        buf = ctypes.create_string_buffer(256 + len(data))
        addr = struct.unpack("<I", socket.inet_aton(ip))[0]
        n = iph.IcmpSendEcho(handle, addr, data, len(data), None, buf, len(buf), timeout_ms)
        if not n:
            return None
        # ICMP_ECHO_REPLY: Address (4), Status (4), RoundTripTime (4)
        reply_addr, status, rtt = struct.unpack_from("<III", buf.raw, 0)
        return rtt if status == 0 and reply_addr == addr else None
    finally:
        iph.IcmpCloseHandle(handle)


def _ping_command(ip, timeout_ms):
    secs = max(1, round(timeout_ms / 1000))
    t0 = time.monotonic()
    r = subprocess.run(["ping", "-c", "1", "-W", str(secs), ip], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return round((time.monotonic() - t0) * 1000) if r.returncode == 0 else None


def ping(ip, timeout_ms):
    """Round-trip ms, or None when no echo reply came back."""
    return _ping_windows(ip, timeout_ms) if sys.platform == "win32" else _ping_command(ip, timeout_ms)


def tcp(ip, ports, timeout_ms):
    for port in ports:
        t0 = time.monotonic()
        try:
            with socket.create_connection((ip, port), timeout=timeout_ms / 1000):
                return round((time.monotonic() - t0) * 1000)
        except OSError:
            continue
    return None


def replies_needed(cc):
    """Replies out of cc.check_tries that make a device up: at least cc.check_up_percent of them (80 % of 5 = 4)."""
    tries, pct = cc["check_tries"], cc.get("check_up_percent", 80)
    return max(1, -(-tries * pct // 100))


def check_all(ips, cc, probe=None, progress=None):
    """{ip: {"up", "rttMs", "replies", "tries"}}. Every device gets all cc.check_tries attempts, one after another;
    it is up when at least cc.check_up_percent of them answer. rttMs = average of the replies, None when down.
    progress(done, total) runs in this thread."""
    if probe is None:
        probe = (lambda ip: ping(ip, cc["check_timeout_ms"])) if cc["check"] == "ping" \
            else (lambda ip: tcp(ip, cc["tcp_ports"], cc["check_timeout_ms"]))
    tries, need = cc["check_tries"], replies_needed(cc)

    def one(ip):
        rtts = [r for r in (probe(ip) for _ in range(tries)) if r is not None]
        up = len(rtts) >= need
        return ip, {"up": up, "rttMs": round(sum(rtts) / len(rtts)) if up else None, "replies": len(rtts),
                    "tries": tries}
    progress = progress or (lambda done, total: None)
    out = {}
    with ThreadPoolExecutor(max_workers=cc["check_workers"]) as pool:
        jobs = [pool.submit(one, ip) for ip in ips]
        progress(0, len(jobs))
        for n, job in enumerate(as_completed(jobs), 1):
            ip, rtt = job.result()
            out[ip] = rtt
            progress(n, len(jobs))
    return out


# ---------------------------------------------------------------- one round

def default_reader(cfg):
    cc = cfg["cctv"]

    def read(tabs):
        key = load_key(cc["service_account_file"])
        return read_tabs(cc["sheet_id"], tabs, access_token(key))
    return read


def default_lister(cfg):
    cc = cfg["cctv"]

    def lister():
        key = load_key(cc["service_account_file"])
        return list_tabs(cc["sheet_id"], access_token(key))
    return lister


def default_email_reader(cfg):
    """Rows of the Email Config tab. Read on its own, so a missing or broken email tab never stops monitoring."""
    cc = cfg["cctv"]

    def read():
        key = load_key(cc["service_account_file"])
        return read_tabs(cc["sheet_id"], [cc["email_config_tab"]], access_token(key)).get(cc["email_config_tab"], [])
    return read


def default_campus_reader(cfg):
    """Rows of the Campuses tab (Code | Name)."""
    cc = cfg["cctv"]

    def read():
        key = load_key(cc["service_account_file"])
        return read_tabs(cc["sheet_id"], [CAMPUSES_TAB], access_token(key)).get(CAMPUSES_TAB, [])
    return read


def _read_assignment(email_cfg, email_error, email_tab, campus_reader):
    """(names, assigned, problems) as the sheet says now. Raises SheetError with the reason when it cannot be known.
    problems: what the one server with report_unassigned lists, which is every mistake no other server would show."""
    if not email_tab:
        raise SheetError("cctv.email_config_tab is blank")
    if email_cfg is None:
        raise SheetError(f"the {email_tab} tab could not be read: {email_error}")
    if not email_cfg["campusColumn"]:
        raise SheetError(f"the {email_tab} tab has no Campus column")
    names, problems = parse_campuses(campus_reader())
    if not names:
        raise SheetError(f"the {CAMPUSES_TAB} tab has no codes")
    assigned, unassigned = assign(email_cfg, names)
    nobodys = [p for p in email_cfg["problems"] if p.get("entity") and p["entity"] not in assigned]
    return names, assigned, problems + unassigned + nobodys


def load_sheet(cfg, store, now, reader=None, email_reader=None, lister=None, force=False, campus_reader=None):
    """Sheet rows from cache, re-read every cctv.sheet_minutes, or at once with force (Check now) or when campus.serves
    changed. A failed read keeps the last good copy.

    Only entities on this server's campuses are read and returned, whatever the read did: another server checks and
    emails about the rest. While the campuses cannot be read, the last good assignment is used.

    Returns {rows, readAt, error, emailRows, emailError, tabs, tabsFrom, tabProblems, assigned (this server's entities:
    code), campusNames, campusProblems}. emailRows is the whole tab: use campus.limit on what is parsed from it."""
    from .cctv_mail import parse_email_config
    cc, serves = cfg["cctv"], cfg["campus"]["serves"]
    cache = store.read(*CACHE_FILE, default={}) or {}
    # Another sheet's copy, or one that does not say who checks what, is not an earlier copy.
    if cache.get("sheetId") != cc["sheet_id"] or "assigned" not in cache:
        cache = {}

    def mine(names):
        return [t for t in names if cache.get("assigned", {}).get(t) in serves]

    # A list from the Monitor column does not depend on cctv.sheet_tabs.
    fresh = cache.get("serves") == serves and (cache.get("tabsFrom") == "email-config"
                                               or cache.get("configTabs") == cc["sheet_tabs"])
    last = _utc(cache.get("readAt"))
    error = None
    if force or not fresh or last is None or (now - last).total_seconds() >= cc["sheet_minutes"] * 60:
        try:
            email_tab = cc.get("email_config_tab") or ""
            email_rows = cache.get("emailRows")  # the last good Email Config rows
            email_error, email_cfg = None, parse_email_config([])
            if email_tab:
                try:
                    email_rows = (email_reader or default_email_reader(cfg))()
                    email_cfg = parse_email_config(email_rows, email_tab)
                except Exception as exc:  # emails fall back to Off (see cctv_mail); monitoring goes on
                    email_error = str(exc)[:400]
                    email_cfg = None
                    log.warning("CCTV Email Config tab read failed: %s", email_error)
            campus_problem = []
            try:
                names, assigned, problems = _read_assignment(email_cfg, email_error, email_tab,
                                                             campus_reader or default_campus_reader(cfg))
                # Into the copy at once: it counts from now on, also when the device tabs cannot be read below.
                cache = {**cache, "campusNames": names, "assigned": assigned, "campusProblems": problems}
            except Exception as exc:
                log.warning("CCTV campuses could not be read: %s", str(exc)[:400])
                then = ("still using the last good campus list" if "assigned" in cache
                        else "nothing is checked until it can be read")
                campus_problem = [{"tab": email_tab or "Email Config", "row": None, "text": "",
                                   "issue": f"Campus could not be read ({str(exc)[:300]}); {then}"}]
            try:
                existing = (lister or default_lister(cfg))()
            except Exception as exc:  # tab names unknown: nothing is filtered, the read itself reports a bad name
                existing = None
                log.warning("CCTV sheet tab list failed: %s", str(exc)[:400])
            previous = mine(cache.get("tabs", [])) if cache.get("tabsFrom") in ("email-config", "previous") else None
            # Remember that the Monitor column existed, so a renamed or deleted column stays reported on every read
            # (an unreadable Email Config tab keeps what was known).
            seen = bool(email_tab) and (bool(cache.get("monitorColumnSeen"))
                                        or bool(email_cfg and email_cfg["monitorColumn"]))
            tabs, tabs_from, tab_problems = resolve_tabs(
                email_cfg and limit(email_cfg, cache.get("assigned", {}), serves), previous, mine(cc["sheet_tabs"]),
                existing, email_tab, column_seen=seen)
            if not tabs and email_error and existing is None:  # nothing at all was read: a failed read, not an empty list
                raise SheetError(email_error)
            rows = (reader or default_reader(cfg))(tabs) if tabs else {}
            cache = {**{k: cache[k] for k in ("campusNames", "assigned", "campusProblems") if k in cache},
                     "sheetId": cc["sheet_id"], "serves": serves, "configTabs": cc["sheet_tabs"], "tabs": tabs,
                     "tabsFrom": tabs_from, "tabProblems": campus_problem + tab_problems, "monitorColumnSeen": seen,
                     "readAt": _iso(now), "rows": rows, "emailRows": email_rows, "emailError": email_error}
            store.write(cache, *CACHE_FILE)
        except Exception as exc:  # keep monitoring with the last good copy
            error = str(exc)[:400]
            log.warning("CCTV sheet read failed: %s", error)
            if "rows" not in cache:  # any earlier copy of this sheet beats no monitoring at all
                raise SheetError(f"The CCTV sheet could not be read and there is no earlier copy: {error}")
            store.write(cache, *CACHE_FILE)  # an assignment read just now also counts in the next rounds
    names = cache.get("campusNames", {})
    campus_problems = [{"tab": CAMPUSES_TAB, "row": None, "text": code, "issue": f"this server is set to check {code}, "
                        "which is not in the Campuses tab, so nothing is checked for it"}
                       for code in serves if names and code not in names]
    if names and cache["tabsFrom"] in ("config", "none"):  # assign() only names entities marked Monitor = Yes
        campus_problems += [{"tab": cc.get("email_config_tab") or "Email Config", "row": None, "text": "",
                             "issue": f"{t} is in cctv.sheet_tabs but has no Campus from the {CAMPUSES_TAB} tab, so no server "
                                      "checks it"} for t in cc["sheet_tabs"] if t not in cache["assigned"]]
    if cfg["campus"]["report_unassigned"]:
        campus_problems += cache.get("campusProblems", [])
    return {"rows": {t: cache["rows"][t] for t in mine(cache["rows"])}, "readAt": cache["readAt"], "error": error,
            "emailRows": cache["emailRows"], "emailError": cache["emailError"], "tabs": mine(cache["tabs"]),
            "tabsFrom": cache["tabsFrom"], "tabProblems": cache["tabProblems"], "campusProblems": campus_problems,
            "assigned": {e: cache["assigned"][e] for e in mine(cache.get("assigned", {}))}, "campusNames": names}


def collect_sheet(cfg, store, now=None, reader=None, probe=None, email_reader=None, lister=None, force=False,
                  progress=None, campus_reader=None):
    """Snapshot for cctv.json in sheet mode (same shape as SolarWinds mode, plus sheet fields).
    force: read the sheet now, not the copy of up to cctv.sheet_minutes ago. progress(step, done, total)."""
    from .cctv import institutes, summarize
    from .cctv_mail import parse_email_config
    cc = cfg["cctv"]
    now = now or datetime.now(timezone.utc)
    progress = progress or (lambda step, done, total: None)
    progress("sheet", 0, 0)
    sheet = load_sheet(cfg, store, now, reader, email_reader, lister, force, campus_reader)
    read_at, read_error, tabs = sheet["readAt"], sheet["error"], sheet["tabs"]
    serves, entity_campus = cfg["campus"]["serves"], sheet["assigned"]
    devices, problems, skipped = parse(sheet["rows"], cc.get("shared_tabs") or ())
    email_cfg = limit(parse_email_config(sheet["emailRows"], cc.get("email_config_tab") or "Email Config",
                                         sheet["emailError"], [t for t in tabs if any(d["tab"] == t for d in devices)]),
                      entity_campus, serves)
    problems = [{**p, "campus": entity_campus.get(p.get("entity") or p["tab"])}   # None: about no entity checked here
                for p in sheet["campusProblems"] + sheet["tabProblems"] + problems + email_cfg["problems"]]
    ips = list(dict.fromkeys(d["ip"] for d in devices))   # a shared camera is pinged once
    results = check_all(ips, cc, probe, lambda done, total: progress("ping", done, total))
    progress("finishing", 0, 0)
    reach = store.read(*REACH_FILE, default={}) or {}
    seen, down = set(reach.get("seen", [])), dict(reach.get("down", {}))
    escalate_hours = cc["escalate_hours"]
    missing = {"up": False, "rttMs": None, "replies": 0, "tries": cc["check_tries"]}
    for ip in ips:                      # the down history is per IP, once per round
        if (results.get(ip) or missing)["up"]:
            down.pop(ip, None)
        elif ip not in down:
            down[ip] = {"since": _iso(now), "source": "observed" if ip in seen else "first-seen", "fails": 1}
        else:
            down[ip]["fails"] = down[ip].get("fails", 1) + 1
        seen.add(ip)
    for d in devices:
        d["campus"] = entity_campus[d["tab"]]
        res = results.get(d["ip"]) or missing
        rtt = res["rttMs"] if res["up"] else None
        d.update(rttMs=rtt, pingReplies=res["replies"], pingTries=res["tries"], status="up" if res["up"] else "down")
        got = f"{res['replies']}/{res['tries']} {cc['check']} replies"
        d["statusText"] = f"{got}, average {rtt} ms" if res["up"] else \
            f"{got} (needs {replies_needed(cc)})" if res["replies"] else f"no {cc['check']} reply ({got})"
        info = down.get(d["ip"]) if rtt is None else None
        if info:
            hours = max(0.0, (now - _utc(info["since"])).total_seconds() / 3600)
            d.update(downSince=info["since"], downSinceExact=info["source"] == "observed",
                     downSinceSource=info["source"], downHours=round(hours, 1), escalated=hours >= escalate_hours,
                     failedChecks=info.get("fails", 1))
        else:
            d.update(downSince=None, downSinceExact=None, downSinceSource=None, downHours=None, escalated=False,
                     failedChecks=0)
    current = {d["ip"] for d in devices}
    store.write({"seen": sorted(seen & current), "down": {k: v for k, v in down.items() if k in current}}, *REACH_FILE)
    devices.sort(key=lambda d: (d["kind"] != "nvr", d["institute"].lower(), d["row"]))
    return {"schema": 1, "source": "sheet", "generatedAt": _iso(now), "nodesRead": len(devices),
            "summary": dict(summarize(unique(devices), []), sheetProblems=len(problems),
                            sharedCameras=sum(1 for d in unique(devices) if d["sharedWith"])),
            "institutes": institutes(devices),
            # Only the campuses this server really covers: a code that was not read has no devices, which is not zero devices.
            "campuses": [{"code": c, "name": sheet["campusNames"][c]} for c in serves if c in sheet["campusNames"]],
            "entityCampus": entity_campus,
            "devices": devices, "sheetProblems": problems, "sheetRowsSkipped": skipped, "sheetReadAt": read_at,
            "sheetError": read_error, "emailConfig": email_cfg, "notInSolarWinds": [], "notInSolarWindsAt": None, "notInSolarWindsError": None,
            "rules": {"source": "sheet", "sheetTabs": tabs, "tabsFrom": sheet["tabsFrom"], "check": cc["check"], "tcpPorts": cc["tcp_ports"],
                      "checkTries": cc["check_tries"], "checkUpPercent": cc.get("check_up_percent", 80),
                      "checkRepliesNeeded": replies_needed(cc), "escalateHours": escalate_hours, "pollMinutes": cc["poll_minutes"],
                      "sheetMinutes": cc["sheet_minutes"], "sharedTabs": cc.get("shared_tabs") or [], "ipamRanges": []}}
