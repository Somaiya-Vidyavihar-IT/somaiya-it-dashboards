"""Load and validate the collector configuration (TOML, kept outside the repository)."""
import ipaddress
import os
import re
import tomllib

PLATFORMS = {"auto", "cisco_ios", "cisco_nxos", "cisco_s300"}
# IP phones that advertise LLDP "bridge" and so look like switches (seen live: Fanvil X1SG, X301G and
# X3SG, named after their model). Matching neighbours are phones: never crawled, never logged in to.
DEFAULT_PHONE_MODELS = ["X1SG", "X301G", "X3SG"]
DEFAULT_CONFIG = os.environ.get("NETMON_CONFIG", r"C:\netmon\config.toml")


class ConfigError(ValueError):
    pass


def load(path=None):
    path = path or DEFAULT_CONFIG
    try:
        with open(path, "rb") as fh:
            text = fh.read().decode("utf-8-sig")  # Notepad / PowerShell 5.1 may add a UTF-8 BOM
    except FileNotFoundError:
        raise ConfigError(f"Config file not found: {path}. Copy config.example.toml and edit it.")
    except UnicodeDecodeError:
        raise ConfigError(f"{path} is not UTF-8 text. Save it in Notepad with Encoding: UTF-8.")
    try:
        raw = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        hint = ""
        if "escape" in str(exc).lower():
            hint = " Windows paths must use single quotes, e.g. data_dir = 'C:\\netmon\\data'."
        raise ConfigError(f"{path} has a mistake: {exc}.{hint}")
    cfg = validate(raw)
    cfg["_path"] = os.path.abspath(path)
    return cfg


def validate(raw):
    col = dict(raw.get("collector", {}))
    col.setdefault("data_dir", r"C:\netmon\data")
    col.setdefault("credential_service", "netmon")
    col.setdefault("switch_username", "")
    col.setdefault("wlc_username", "")
    col.setdefault("ssh_workers", 20)
    col.setdefault("scan_concurrency", 512)
    col.setdefault("connect_timeout", 1.5)
    col.setdefault("command_timeout", 60)
    col.setdefault("keep_days", 30)
    col.setdefault("error_delta_threshold", 100)
    col.setdefault("cpu_threshold", 80)
    col.setdefault("poe_threshold", 75)
    col.setdefault("uplink_threshold", 75)      # percent of link speed, outgoing rate only
    col.setdefault("clock_threshold_seconds", 120)  # switch clock further off than this is highlighted
    col.setdefault("uplink_fast_minutes", 10)   # core and distribution switches
    col.setdefault("uplink_slow_minutes", 30)   # every other switch
    col.setdefault("uplink_workers", 16)
    col.setdefault("scan_ports", [22, 443, 80])
    col.setdefault("cisco_ssh_banners", ["(?i)cisco"])
    col.setdefault("cisco_web_patterns", ["(?i)cisco"])
    col.setdefault("core_hostname_pattern", "")
    col.setdefault("seeds", [])
    col.setdefault("exclude", [])
    col.setdefault("aruba_ouis", [])
    col.setdefault("phone_models", list(DEFAULT_PHONE_MODELS))
    models = col["phone_models"]
    if not isinstance(models, list) or not all(isinstance(m, str) and m.strip() for m in models):
        raise ConfigError('collector.phone_models must be a list of model names, e.g. ["X1SG", "X301G"]')
    # Whole-word, case-insensitive match on the neighbour's name, platform or description.
    col["phone_re"] = re.compile(r"(?<![A-Za-z0-9])(?:" + "|".join(re.escape(m.strip()) for m in models) + r")(?![A-Za-z0-9])",
                                 re.I) if models else None
    sets = list(col.get("switch_credential_sets") or [])
    if not sets and col["switch_username"]:
        sets = [{"name": "default", "username": col["switch_username"]}]
    if not sets:
        raise ConfigError("Define collector.switch_credential_sets (or collector.switch_username)")
    names = set()
    for i, s in enumerate(sets):
        name, user = str(s.get("name", "")).strip(), str(s.get("username", "")).strip()
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,32}", name) or name in names:
            raise ConfigError(f"switch_credential_sets[{i}].name must be unique letters, digits, _ or -")
        if not user:
            raise ConfigError(f"switch_credential_sets[{i}].username is required")
        names.add(name)
    col["switch_credential_sets"] = [{"name": str(s["name"]).strip(), "username": str(s["username"]).strip()} for s in sets]
    for key in ("ssh_workers", "scan_concurrency", "keep_days"):
        if not isinstance(col[key], int) or col[key] < 1:
            raise ConfigError(f"collector.{key} must be a positive integer")
    for key in ("poe_threshold", "uplink_threshold"):
        if isinstance(col[key], bool) or not isinstance(col[key], int) or not 1 <= col[key] <= 100:
            raise ConfigError(f"collector.{key} must be a whole number from 1 to 100")
    for key in ("clock_threshold_seconds", "uplink_fast_minutes", "uplink_slow_minutes", "uplink_workers"):
        if isinstance(col[key], bool) or not isinstance(col[key], int) or col[key] < 1:
            raise ConfigError(f"collector.{key} must be a positive integer")
    ports = col["scan_ports"]
    if not isinstance(ports, list) or not ports or not all(isinstance(p, int) and not isinstance(p, bool) and 0 < p < 65536
                                                           for p in ports):
        raise ConfigError("collector.scan_ports must be a list of port numbers, e.g. [22, 443, 80]")
    for key, out in (("cisco_ssh_banners", "cisco_ssh_re"), ("cisco_web_patterns", "cisco_web_re")):
        pats = col[key]
        if not isinstance(pats, list) or not all(isinstance(p, str) for p in pats):
            raise ConfigError(f'collector.{key} must be a list of regular expressions, e.g. ["(?i)cisco"]')
        try:
            col[out] = [re.compile(p) for p in pats]
        except re.error as exc:
            raise ConfigError(f"collector.{key} has an invalid regex: {exc}")
    if col["core_hostname_pattern"]:
        try:
            re.compile(col["core_hostname_pattern"])
        except re.error as exc:
            raise ConfigError(f"collector.core_hostname_pattern is not a valid regex: {exc}")

    subnets = []
    for i, s in enumerate(raw.get("subnets", [])):
        try:
            net = ipaddress.ip_network(s["cidr"], strict=False)
        except (KeyError, ValueError) as exc:
            raise ConfigError(f"subnets[{i}].cidr is invalid: {exc}")
        if net.version != 4:
            raise ConfigError(f"subnets[{i}]: only IPv4 management subnets are supported")
        if net.prefixlen < 16:
            raise ConfigError(f"subnets[{i}]: {net} is larger than a /16; split it")
        platform = s.get("platform", "auto")
        if platform not in PLATFORMS:
            raise ConfigError(f"subnets[{i}].platform must be one of {sorted(PLATFORMS)}")
        subnets.append({
            "cidr": str(net), "net": net,
            "institute": str(s.get("institute", "")).strip() or "Unassigned",
            "platform": platform, "sweep": bool(s.get("sweep", True)),
        })
    if not subnets:
        raise ConfigError("At least one [[subnets]] entry is required")
    # Most specific subnet wins when ranges overlap.
    subnets.sort(key=lambda s: s["net"].prefixlen, reverse=True)
    try:
        col["exclude_nets"] = [ipaddress.ip_network(x, strict=False) for x in col["exclude"]]
    except ValueError as exc:
        raise ConfigError(f"collector.exclude has an invalid subnet: {exc}")
    ranges = col.setdefault("management_ranges", [])
    try:
        if not isinstance(ranges, list):
            raise ValueError("expected a list such as [\"10.20.0.0/16\"]")
        col["management_nets"] = [ipaddress.IPv4Network(x, strict=False) for x in ranges]
    except (TypeError, ValueError) as exc:
        raise ConfigError(f"collector.management_ranges has an invalid IPv4 subnet: {exc}")
    _check_ips(col["seeds"], "collector.seeds (the Nexus core management IPs)")

    wlc = dict(raw.get("wlc", {}))
    wlc.setdefault("hosts", [])
    _check_ips(wlc["hosts"], "wlc.hosts")

    srv = dict(raw.get("server", {}))
    srv.setdefault("host", "0.0.0.0")
    srv.setdefault("port", 8443)
    srv.setdefault("cert_file", "")
    srv.setdefault("key_file", "")
    srv["google_client_id"] = _client_ids(srv.get("google_client_id", ""))
    srv.setdefault("allowed_origins", ["https://somaiya-vidyavihar-it.github.io"])
    srv.setdefault("allowed_domains", ["somaiya.edu"])
    srv.setdefault("network_team", [])
    srv.setdefault("python", "")
    srv["network_team"] = sorted({e.strip().lower() for e in srv["network_team"] if e.strip()})
    srv["allowed_domains"] = [d.strip().lower() for d in srv["allowed_domains"] if d.strip()]
    # cctv.email_team is its own list: it never falls back to server.network_team (dashboard access only).
    cctv = validate_cctv(raw.get("cctv", {}))
    ap_saver = validate_ap_saver(raw.get("ap_saver", {}))
    return {"collector": col, "subnets": subnets, "wlc": wlc, "server": srv, "cctv": cctv, "ap_saver": ap_saver,
            "assets": validate_assets(raw.get("assets", {}), cctv),
            "ntp": validate_ntp(raw.get("ntp", {})),
            "terminal": validate_terminal(raw.get("terminal", {}), srv["network_team"])}


CLIENT_ID = re.compile(r"[A-Za-z0-9._-]+\.apps\.googleusercontent\.com")


def _client_ids(value):
    """server.google_client_id as a list: one ID, or several while the hub moves from one OAuth client to another."""
    ids = ([value] if value else []) if isinstance(value, str) else value
    if not isinstance(ids, list) or not all(isinstance(i, str) and CLIENT_ID.fullmatch(i.strip()) for i in ids):
        raise ConfigError("server.google_client_id must be a Google OAuth client ID ending in "
                          ".apps.googleusercontent.com, or a list of them")
    return [i.strip() for i in ids]


HHMM = re.compile(r"([01]\d|2[0-3]):([0-5]\d)")


def validate_ap_saver(raw):
    """[ap_saver]: the AP power-saving pilot. Off unless enabled = true. Only mode = "log" exists: the collector
    records which AP ports it WOULD turn off at night and on in the morning, and never changes a switch."""
    sv = dict(raw or {})
    sv.setdefault("enabled", False)
    sv.setdefault("mode", "log")
    sv.setdefault("ap_subnets", [])
    sv.setdefault("start", "19:30")      # IST: first check of the evening
    sv.setdefault("end", "06:00")        # IST: everything back on
    sv.setdefault("zero_checks", 3)      # this many 0-client checks in a row (10 minutes apart) -> off
    if not isinstance(sv["enabled"], bool):
        raise ConfigError("ap_saver.enabled must be true or false")
    if sv["mode"] != "log":
        raise ConfigError('ap_saver.mode must be "log": only the log-only pilot exists; nothing is ever '
                          "changed on a switch")
    for key in ("start", "end"):
        if not isinstance(sv[key], str) or not HHMM.fullmatch(sv[key]):
            raise ConfigError(f'ap_saver.{key} must be a 24-hour time such as "19:30"')
    if sv["start"] == sv["end"]:
        raise ConfigError("ap_saver.start and ap_saver.end must differ")
    if not isinstance(sv["zero_checks"], int) or isinstance(sv["zero_checks"], bool) or not 1 <= sv["zero_checks"] <= 12:
        raise ConfigError("ap_saver.zero_checks must be a whole number from 1 to 12")
    try:
        if not isinstance(sv["ap_subnets"], list):
            raise ValueError('expected a list such as ["10.20.30.0/24"]')
        sv["ap_nets"] = [ipaddress.IPv4Network(x, strict=False) for x in sv["ap_subnets"]]
    except (ValueError, TypeError) as exc:
        raise ConfigError(f"ap_saver.ap_subnets has an invalid IPv4 subnet: {exc}")
    if sv["enabled"] and not sv["ap_nets"]:
        raise ConfigError("ap_saver.ap_subnets must list the pilot APs' subnet(s) when ap_saver is enabled")
    return sv


def validate_ntp(raw):
    """[ntp]: the campus NTP servers (main first), the institutes `netmon ntp-set` leaves alone for now, and `enabled`:
    whether `ntp-set --apply` may change switches at all (off unless set to true)."""
    ntp = {"servers": raw.get("servers", []), "wait_institutes": raw.get("wait_institutes", [])}
    for key, value in ntp.items():
        if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
            raise ConfigError(f'ntp.{key} must be a list of texts, e.g. ["..."]')
        ntp[key] = [v.strip() for v in value if v.strip()]
    try:
        if len({ipaddress.IPv4Address(s) for s in ntp["servers"]}) != len(ntp["servers"]):
            raise ValueError("the same server is listed twice")
    except ValueError as exc:
        raise ConfigError(f"ntp.servers must list IPv4 addresses, the main server first: {exc}")
    ntp["enabled"] = raw.get("enabled", False)
    if not isinstance(ntp["enabled"], bool):
        raise ConfigError("ntp.enabled must be true or false")
    if ntp["enabled"] and not ntp["servers"]:
        raise ConfigError("ntp.enabled = true needs ntp.servers")
    return ntp


def validate_terminal(raw, team):
    """[terminal]: the people who may open the live switch terminal. Each must already be on the network team."""
    users = (raw or {}).get("users", [])
    if not isinstance(users, list) or not all(isinstance(u, str) for u in users):
        raise ConfigError('terminal.users must be a list of email addresses, e.g. ["<NAME>@somaiya.edu"]')
    users = sorted({u.strip().lower() for u in users if u.strip()})
    outside = [u for u in users if u not in team]
    if outside:
        raise ConfigError(f"terminal.users must also be in server.network_team: {', '.join(outside)}")
    return {"users": users}


IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+'-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
DEFAULT_NVR_NAME_PATTERN = r"(?<![A-Za-z])NVR(?![A-Za-z])"  # SAV-PHY-NVR-1, D.ed_NVR, KJSAC-NVR


DEFAULT_SA_FILE = r"C:\netmon\secrets\cctv-sheet.json"


SHEET_ID = re.compile(r"[A-Za-z0-9_-]{20,100}")


def validate_assets(raw, cctv):
    """[assets]: the IT Asset Register job; off without the two sheet IDs. It overwrites the dashboard Sheet, so that may be
    no other sheet netmon knows. Its Google account is not the CCTV one: that one can open other sheets."""
    out = {k: str(raw.get(k, "")).strip() for k in ("register_id", "dashboard_id", "service_account_file")}
    servers = raw.get("approved_time_servers", [])
    if not isinstance(servers, list) or not all(isinstance(s, str) for s in servers):
        raise ConfigError('assets.approved_time_servers must be a list of names or addresses, e.g. ["<TIME_SERVER>"]')
    out["approved_time_servers"] = [s.strip().lower() for s in servers if s.strip()]
    tabs = raw.get("ayurvihar_entities", [])
    if not isinstance(tabs, list) or not all(isinstance(t, str) and t.strip() for t in tabs):
        raise ConfigError("assets.ayurvihar_entities must be a list of CCTV tab names")
    out["ayurvihar_entities"] = [t.strip() for t in tabs]
    if not out["register_id"] and not out["dashboard_id"]:
        return out
    for key in ("register_id", "dashboard_id"):
        if not SHEET_ID.fullmatch(out[key]):
            raise ConfigError(f"assets.{key} must be the long ID from the sheet's address (between /d/ and /edit)")
    if out["dashboard_id"] in (out["register_id"], cctv["sheet_id"]):
        raise ConfigError("assets.dashboard_id must be a sheet of its own: every update replaces its cells")
    if not out["service_account_file"] or out["service_account_file"] == cctv["service_account_file"]:
        raise ConfigError("assets.service_account_file must be the JSON key of the asset register's own service account")
    if not out["approved_time_servers"]:
        raise ConfigError("assets.approved_time_servers is empty: no switch could ever be compliant")
    return out


def validate_cctv(raw):
    """[cctv]: cameras and NVRs, listed by SolarWinds (source = "solarwinds") or by the CCTV Google Sheet and
    checked by the collector itself (source = "sheet"). Disabled (enabled = False) until that source is set."""
    cc = dict(raw or {})
    cc.setdefault("source", "solarwinds")
    cc.setdefault("sheet_id", "")
    cc.setdefault("sheet_tabs", [])
    cc.setdefault("service_account_file", DEFAULT_SA_FILE)
    cc.setdefault("sheet_minutes", 15)        # re-read the sheet at most this often
    cc.setdefault("check", "ping")            # sheet mode: "ping" (ICMP echo) or "tcp" (connect to tcp_ports)
    cc.setdefault("tcp_ports", [80, 554])     # web UI and RTSP on Dahua/Hikvision cameras and NVRs
    cc.setdefault("check_timeout_ms", 1000)
    cc.setdefault("check_tries", 5)           # pings (or TCP tries) sent to every device in each round, all of them
    cc.setdefault("check_up_percent", 80)     # up when at least this % of them answer, else down (Amey, 2026-12-18)
    cc.setdefault("check_workers", 64)
    # Emails (sheet mode). Each entity's Off / Test / On switch (its Emails column) and the recipients are in the
    # sheet's email_config_tab.
    cc.setdefault("email_config_tab", "Email Config")
    # Tabs that list cameras also listed in their own entity's tab (Amey, 2026-12-18: the security team's tab of
    # common entrances, lobbies and roads). Such a camera is monitored under both tabs and both get its emails;
    # any other repeated IP stays a sheet problem.
    cc.setdefault("shared_tabs", [])
    # Addresses that exist only inside an NVR, on its own camera (PoE) ports; Dahua's factory range. Many NVRs use the
    # same ones and this server cannot ping them: these cameras get their status from their entity's NVR.
    cc.setdefault("nvr_port_ranges", ["10.1.1.0/24"])
    cc.setdefault("mail_from", "itsurveillance@somaiya.edu")
    cc.setdefault("mail_from_name", "Somaiya CCTV Monitoring")
    cc.setdefault("smtp_host", "smtp.gmail.com")
    cc.setdefault("smtp_port", 587)
    cc.setdefault("smtp_starttls", True)
    cc.setdefault("smtp_username", "")        # blank = relay without login (e.g. Google SMTP relay by IP)
    cc.setdefault("email_team", [])           # Test recipients, urgent/escalation copy; blank = none
    cc.setdefault("system_to", [])            # system mails To; blank = email_team
    cc.setdefault("system_cc", [])            # system mails Cc; blank = none
    cc.setdefault("dashboard_url", "https://somaiya-vidyavihar-it.github.io/somaiya-it-dashboards/#cctv-monitoring")
    cc.setdefault("nvr_down_checks", 2)       # NVR down email after this many failed rounds in a row
    cc.setdefault("mass_down_min", 5)         # "many cameras down" email: at least this many cameras ...
    cc.setdefault("mass_down_fraction", 0.5)  # ... or this share of a site's cameras, going down in one round
    cc.setdefault("digest_time", "09:00")     # daily site report, IST
    cc.setdefault("escalate_again_days", 7)
    cc.setdefault("urgent_per_site_hour", 4)
    # Recording check (sheet mode): log in to each NVR read-only and judge whether cameras recorded.
    cc.setdefault("recording_check", False)       # off until the NVR password is stored (netmon set-password nvr)
    cc.setdefault("nvr_username", "svvmonitor")   # read-only NVR account; its password is in Credential Manager
    cc.setdefault("nvr_users", {})                # NVR IP -> its user name, where it is not nvr_username (same password)
    cc.setdefault("nvr_port", 80)
    cc.setdefault("nvr_old_login", [])            # NVR IPs that may use Dahua's older, weaker OldDigest login
    cc.setdefault("hikvision_username", "")       # read-only account on the Hikvision NVRs (netmon set-password hikvision)
    cc.setdefault("hikvision_times", "local")     # Hikvision search times: "local" (IST written with Z) or "utc"
    cc.setdefault("recording_minutes", 60)        # run the recording check at most this often
    cc.setdefault("recording_window_hours", 24)   # look this far back for recordings
    cc.setdefault("recording_gap_minutes", 120)   # a gap in recording longer than this is a fault
    cc.setdefault("retention_min_days", 15)       # NVR should keep at least this many days of video
    cc.setdefault("retention_time", "07:00")      # daily retention check, IST
    cc.setdefault("retention_search_days", 30)    # how far back to look for the oldest recording
    cc.setdefault("recording_escalate_days", 7)   # escalate a recording fault after this many days
    cc.setdefault("clock_tolerance_minutes", 2)   # NVR clock may differ from this server by this much
    cc.setdefault("recording_workers", 4)         # NVRs checked at the same time
    cc.setdefault("nvr_timeout_s", 20)            # connect/login/read timeout per NVR request
    cc.setdefault("nvr_search_timeout_s", 60)     # timeout for one recording search
    cc.setdefault("report_rows_max", 0)           # rows per recording table in emails; 0 = all
    cc.setdefault("solarwinds_host", "")
    cc.setdefault("solarwinds_port", 17774)
    cc.setdefault("solarwinds_username", "")
    cc.setdefault("solarwinds_cert_sha256", "")   # blank = trust the certificate seen first, then insist on it
    cc.setdefault("viewers", [])
    cc.setdefault("poll_minutes", 5)
    cc.setdefault("escalate_hours", 48)
    cc.setdefault("type_property", "Device_Type")
    cc.setdefault("institute_property", "InstituteName")
    cc.setdefault("camera_types", ["CCTV", "Dahua CCTV", "Camera"])
    cc.setdefault("nvr_types", ["NVR", "Dahua NVR"])
    cc.setdefault("nvr_name_pattern", DEFAULT_NVR_NAME_PATTERN)
    cc.setdefault("camera_ranges", [])
    cc.setdefault("ipam_ranges", [])
    cc["solarwinds_host"] = str(cc["solarwinds_host"]).strip()
    cc["source"] = str(cc["source"]).strip().lower()
    if cc["source"] not in ("solarwinds", "sheet"):
        raise ConfigError('cctv.source must be "solarwinds" or "sheet"')
    cc["sheet_id"] = str(cc["sheet_id"]).strip()
    if cc["source"] == "sheet":
        cc["enabled"] = bool(cc["sheet_id"])
        if cc["enabled"] and not re.fullmatch(r"[A-Za-z0-9_-]{20,100}", cc["sheet_id"]):
            raise ConfigError("cctv.sheet_id must be the long ID from the sheet's address (between /d/ and /edit)")
        tabs = cc["sheet_tabs"]
        if not isinstance(tabs, list) or not all(isinstance(t, str) and t.strip() for t in tabs):
            raise ConfigError('cctv.sheet_tabs must be a list of tab names, e.g. ["VTI", "HPC"]')
        cc["sheet_tabs"] = [t.strip() for t in tabs]
        cc["email_config_tab"] = str(cc["email_config_tab"]).strip()
        shared = cc["shared_tabs"]
        if not isinstance(shared, list) or not all(isinstance(t, str) and t.strip() for t in shared):
            raise ConfigError('cctv.shared_tabs must be a list of tab names, e.g. ["Security"]')
        cc["shared_tabs"] = [t.strip() for t in shared]
        try:
            if not isinstance(cc["nvr_port_ranges"], list):
                raise ValueError("not a list")
            cc["nvr_port_nets"] = [ipaddress.IPv4Network(str(n).strip()) for n in cc["nvr_port_ranges"]]
        except ValueError:
            raise ConfigError('cctv.nvr_port_ranges must be a list of networks, e.g. ["10.1.1.0/24"]') from None
        if cc["enabled"] and not cc["sheet_tabs"] and not cc["email_config_tab"]:
            raise ConfigError("cctv.sheet_tabs is empty and there is no email_config_tab: list the tabs to monitor, "
                              "or add a Monitor column to the Email Config tab")
        if cc["check"] not in ("ping", "tcp"):
            raise ConfigError('cctv.check must be "ping" or "tcp"')
        ports = cc["tcp_ports"]
        if not isinstance(ports, list) or not ports or not all(isinstance(p, int) and 0 < p < 65536 for p in ports):
            raise ConfigError("cctv.tcp_ports must be a list of port numbers, e.g. [80, 554]")
        for key, low, high in (("sheet_minutes", 1, 1440), ("check_timeout_ms", 100, 10000), ("check_tries", 1, 10),
                               ("check_up_percent", 1, 100),
                               ("check_workers", 1, 256), ("smtp_port", 1, 65535), ("nvr_down_checks", 1, 50),
                               ("mass_down_min", 2, 10000), ("escalate_again_days", 1, 365),
                               ("urgent_per_site_hour", 1, 100)):
            if not isinstance(cc[key], int) or not low <= cc[key] <= high:
                raise ConfigError(f"cctv.{key} must be a whole number from {low} to {high}")
        for key, low, high in (("nvr_port", 1, 65535), ("recording_minutes", 15, 1440), ("recording_window_hours", 1, 168),
                               ("recording_gap_minutes", 10, 1440), ("retention_min_days", 1, 365),
                               ("retention_search_days", 2, 365), ("recording_escalate_days", 1, 60),
                               ("clock_tolerance_minutes", 1, 60), ("recording_workers", 1, 16),
                               ("nvr_timeout_s", 5, 120), ("nvr_search_timeout_s", 10, 600), ("report_rows_max", 0, 1000)):
            if isinstance(cc[key], bool) or not isinstance(cc[key], int) or not low <= cc[key] <= high:
                raise ConfigError(f"cctv.{key} must be a whole number from {low} to {high}")
        if cc["retention_search_days"] <= cc["retention_min_days"]:
            raise ConfigError("cctv.retention_search_days must be more than cctv.retention_min_days")
        if not isinstance(cc["recording_check"], bool):
            raise ConfigError("cctv.recording_check must be a bool: true or false")
        cc["nvr_username"] = str(cc["nvr_username"]).strip()
        users = cc["nvr_users"]
        try:
            cc["nvr_users"] = {str(ipaddress.IPv4Address(ip.strip())): name.strip() for ip, name in users.items()} \
                if isinstance(users, dict) and all(isinstance(n, str) and n.strip() for n in users.values()) else None
        except ValueError:
            cc["nvr_users"] = None
        if cc["nvr_users"] is None:
            raise ConfigError('cctv.nvr_users must give a user name per NVR IP address, e.g. { "192.0.2.10" = "svvmon" }')
        old = cc["nvr_old_login"]
        try:
            cc["nvr_old_login"] = [str(ipaddress.IPv4Address(str(ip).strip())) for ip in old] \
                if isinstance(old, list) and all(isinstance(ip, str) for ip in old) else None
        except ValueError:
            cc["nvr_old_login"] = None
        if cc["nvr_old_login"] is None:
            raise ConfigError('cctv.nvr_old_login must be a list of NVR IP addresses, e.g. ["192.0.2.10"]')
        cc["hikvision_username"] = str(cc["hikvision_username"]).strip()
        if cc["hikvision_times"] not in ("local", "utc"):
            raise ConfigError('cctv.hikvision_times must be "local" or "utc"')
        if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", str(cc["retention_time"])):
            raise ConfigError('cctv.retention_time must be HH:MM (24 h, IST), e.g. "07:00"')
        if not isinstance(cc["mass_down_fraction"], (int, float)) or not 0 < cc["mass_down_fraction"] <= 1:
            raise ConfigError("cctv.mass_down_fraction must be a number above 0 and up to 1, e.g. 0.5")
        if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", str(cc["digest_time"])):
            raise ConfigError('cctv.digest_time must be HH:MM (24 h, IST), e.g. "09:00"')
        if cc["email_config_tab"] in cc["sheet_tabs"]:
            raise ConfigError("cctv.email_config_tab must not also be listed in cctv.sheet_tabs")
        for key in ("mail_from", "smtp_username"):
            cc[key] = str(cc[key]).strip()
        if cc["email_config_tab"] and not EMAIL_RE.fullmatch(cc["mail_from"]):
            raise ConfigError("cctv.mail_from must be one email address, e.g. itsurveillance@somaiya.edu")
        for key in ("email_team", "system_to", "system_cc"):
            if not isinstance(cc[key], list) or not all(isinstance(e, str) and EMAIL_RE.fullmatch(e.strip())
                                                        for e in cc[key]):
                raise ConfigError(f'cctv.{key} must be a list of email addresses, e.g. ["a@somaiya.edu"]')
            cc[key] = sorted({e.strip().lower() for e in cc[key]})
    else:
        cc["enabled"] = bool(cc["solarwinds_host"])
    if cc["source"] == "solarwinds" and cc["enabled"] and "<" in cc["solarwinds_host"]:
        raise ConfigError("cctv.solarwinds_host still has a <...> placeholder")
    for key, low, high in (("solarwinds_port", 1, 65535), ("poll_minutes", 1, 1440), ("escalate_hours", 1, 24 * 90)):
        if not isinstance(cc[key], int) or not low <= cc[key] <= high:
            raise ConfigError(f"cctv.{key} must be a whole number from {low} to {high}")
    for key in ("type_property", "institute_property"):
        cc[key] = str(cc[key]).strip()
        if cc[key] and not IDENTIFIER.fullmatch(cc[key]):
            raise ConfigError(f"cctv.{key} must be a SolarWinds custom property name (letters, digits, _)")
    for key in ("camera_types", "nvr_types", "viewers"):
        if not isinstance(cc[key], list) or not all(isinstance(v, str) for v in cc[key]):
            raise ConfigError(f'cctv.{key} must be a list of text values, e.g. ["a", "b"]')
    cc["camera_types"] = sorted({v.strip().lower() for v in cc["camera_types"] if v.strip()})
    cc["nvr_types"] = sorted({v.strip().lower() for v in cc["nvr_types"] if v.strip()})
    cc["viewers"] = sorted({v.strip().lower() for v in cc["viewers"] if v.strip()})
    try:
        cc["nvr_name_re"] = re.compile(cc["nvr_name_pattern"], re.I) if cc["nvr_name_pattern"] else None
    except re.error as exc:
        raise ConfigError(f"cctv.nvr_name_pattern is not a valid regex: {exc}")
    for key in ("camera_ranges", "ipam_ranges"):
        try:
            nets = [ipaddress.ip_network(x, strict=False) for x in cc[key]]
        except (TypeError, ValueError) as exc:
            raise ConfigError(f"cctv.{key} has an invalid subnet: {exc}")
        if any(n.version != 4 for n in nets):
            raise ConfigError(f"cctv.{key}: only IPv4 subnets are supported")
        cc[key + "_nets"] = nets
    pin = str(cc["solarwinds_cert_sha256"]).replace(":", "").strip().lower()
    if pin and not re.fullmatch(r"[0-9a-f]{64}", pin):
        raise ConfigError("cctv.solarwinds_cert_sha256 must be the 64 hex characters of the SHA-256 fingerprint")
    cc["solarwinds_cert_sha256"] = pin
    return cc


def _check_ips(values, where):
    for value in values:
        try:
            ipaddress.ip_address(value)
        except ValueError:
            raise ConfigError(f"{where}: {value!r} is not an IP address. Replace the <...> placeholder.")


def subnet_for(cfg, ip):
    """Return the most specific configured subnet containing ip, or None."""
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return None
    for s in cfg["subnets"]:
        if addr in s["net"]:
            return s
    return None


def in_management(cfg, ip):
    """True when ip is inside one of collector.management_ranges (False for none or a non-IPv4 value)."""
    try:
        addr = ipaddress.IPv4Address(ip)
    except ValueError:
        return False
    return any(addr in n for n in cfg["collector"].get("management_nets", ()))


def in_scope(cfg, ip):
    s = subnet_for(cfg, ip)
    if not s:
        return False
    addr = ipaddress.ip_address(ip)
    return not any(addr in n for n in cfg["collector"]["exclude_nets"])
