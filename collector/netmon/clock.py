"""Switch clock and NTP state, read from 'show' output. Text in, plain dicts out; no SSH here.

The rule that matters: "not-configured" is a work list for the network team, so it is only said when
every needed command was answered, its output was recognised and it lists no server. A refused command,
a timeout or an unfamiliar layout is "unknown" (the page says "Could not read"). "default-only" belongs
to the same work list: the switch has only the internet servers it was shipped with, and reaches none.
"""
import re
from datetime import datetime, timedelta, timezone

# Sent after everything else, so a problem here cannot cost the switch its usual data.
COMMANDS = {
    "cisco_ios": [("clock", "show clock detail"), ("status", "show ntp status"), ("servers", "show ntp associations")],
    "cisco_nxos": [("clock", "show clock"), ("servers", "show ntp peers"), ("status", "show ntp peer-status")],
    # "servers" is asked only when the status lists no server (see wants_config).
    "cisco_s300": [("clock", "show clock"), ("status", "show sntp status"), ("servers", "show sntp configuration")],
}
for _cmds in COMMANDS.values():
    for _, _cmd in _cmds:
        assert _cmd.startswith("show "), f"non read-only command in clock.COMMANDS: {_cmd}"

# The servers SG / CBS / C1300 switches come with. Seen live 2026-12-17: the same set on 207 switches, all down.
DEFAULT_SERVER_RE = re.compile(r"^(?:pool\.ntp\.org|time-pnp\.cisco\.com|time-[a-z]\.timefreq\.bldrdoc\.gov)$", re.I)
ZONE_FIT_SECONDS = 600  # a zone label is overruled only when another zone puts the clock this close to right
CAMPUS_OFFSET_MIN = 330  # IST: used when the switch prints no UTC offset and no known zone name
ZONES = {"IST": 330, "UTC": 0, "GMT": 0, "Z": 0}
MONTHS = {m: i for i, m in enumerate("jan feb mar apr may jun jul aug sep oct nov dec".split(), start=1)}
CLOCK_RE = re.compile(
    r"^\s*[*.]?\s*(\d{1,2}):(\d\d):(\d\d)(?:\.\d+)?(?:\s+(AM|PM)\b)?\s*(\S.{0,40}?)??\s*"
    r"(?:\b(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun)[a-z]*,?\s+)?\b(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*"
    r"\s+(\d{1,2}),?\s+(\d{4})\s*$", re.I | re.M)
OFFSET_RE = re.compile(r"UTC\s*(?:([+-])\s*(\d{1,2})(?::?(\d\d))?|0)?\s*\)", re.I)
SOURCE_RE = re.compile(r"time source(?: is|\s*:)[ \t]*([^(\r\n]{1,60})", re.I)

SX_SERVER_RE = re.compile(r"^\s*Server\s*:\s*(\S+)", re.I)
SX_STATUS_KNOWN = re.compile(r"clock is|(?:uni|any|broad)cast servers", re.I)
SX_CONFIG_KNOWN = re.compile(r"SNTP port|polling interval|unicast clients", re.I)
SYNCED_RE = re.compile(r"clock is synchroni[sz]ed", re.I)
UNSYNCED_RE = re.compile(r"clock is (?:un|not )\s*synchroni[sz]ed", re.I)
REFERENCE_RE = re.compile(r"reference is ([\w.:\-]+)", re.I)
NTP_OFF_RE = re.compile(r"NTP is not enabled", re.I)
# "*~10.0.0.53  10.0.9.1  3  12  64  377 ...": flag, "~" = configured, server, ref clock, st, when, poll, reach (octal).
IOS_ROW_RE = re.compile(r"^\s*([*#+\-xo.]?)~?\s*([0-9A-Za-z][\w.:\-]+)\s+\S+\s+\d+\s+(?:-|\d+[smhdwy]?)\s+\d+\s+([0-7]+)\s", re.M)
IOS_HEAD_RE = re.compile(r"address\s+ref clock", re.I)
NX_PEER_RE = re.compile(r"^\s*(\S+)\s+(?:Server|Peer)\s*\(configured\)", re.I | re.M)
NX_HEAD_RE = re.compile(r"Peer IP Address", re.I)
NX_NONE_RE = re.compile(r"Total peers\s*:\s*0\b", re.I)
NX_TOTAL_RE = re.compile(r"Total peers\s*:", re.I)
NX_ROW_RE = re.compile(r"^\s*([*+\-=])\s*([0-9A-Za-z][\w.:\-]+)\s+\S+\s+\d+\s+\d+\s+([0-7]+)\s", re.M)
KEYS_HEAD_RE = re.compile(r"authentication\s+keys", re.I)
KEYS_END_RE = re.compile(r"^\s*(?:Authentication is|No trusted|Trusted|Unicast|Broadcast|Anycast|Server\s*:|Source\s)", re.I)


def drop_keys(text):
    """Remove the MD5 key block of 'show sntp configuration'. Without a known line after it, everything after it goes."""
    out, inside = [], False
    for line in (text or "").splitlines(keepends=True):
        if inside and KEYS_END_RE.match(line):
            inside = False
        if inside:
            continue
        if KEYS_HEAD_RE.search(line):
            inside = True
            line = "(MD5 keys removed)\n"
        out.append(line)
    return "".join(out)


def read_clock(text, at):
    """The switch's date and time against the collector's (at: aware datetime when the switch was asked)."""
    out = {"time": "", "zone": "", "utcOffsetMin": None, "zoneAssumed": False, "offsetSec": None, "source": ""}
    source = SOURCE_RE.search(text or "")
    if source:
        out["source"] = source.group(1).strip()
    m = CLOCK_RE.search(text or "")
    if not m:
        return out
    hour, minute, second, half, zone, month, day, year = m.groups()
    hour = int(hour)
    if half:
        hour = hour % 12 + (12 if half.upper() == "PM" else 0)
    try:
        local = datetime(int(year), MONTHS[month[:3].lower()], int(day), hour, int(minute), int(second))
    except ValueError:
        return out
    zone = (zone or "").strip()
    name, printed = zone.split("(")[0].strip()[:20], OFFSET_RE.search(zone)
    if printed:
        sign, hours, minutes = printed.groups()
        offset = (int(hours or 0) * 60 + int(minutes or 0)) * (-1 if sign == "-" else 1)
    else:
        offset = ZONES.get(name.upper())
    assumed = offset is None
    offset = CAMPUS_OFFSET_MIN if assumed else offset

    def difference(minutes):
        return round((local.replace(tzinfo=timezone.utc) - timedelta(minutes=minutes) - at).total_seconds())
    # A label without a UTC offset can be wrong ("GMT" beside IST time, "J" beside UTC time). When the clock is
    # right in the other of the two zones used here, that is the zone it runs on.
    if not printed and abs(difference(offset)) > ZONE_FIT_SECONDS:
        for other in (CAMPUS_OFFSET_MIN, 0):
            if abs(difference(other)) <= ZONE_FIT_SECONDS:
                offset, assumed = other, False
                break
    out.update(time=local.isoformat(), zone=name, utcOffsetMin=None if assumed else offset, zoneAssumed=assumed,
               offsetSec=difference(offset))
    return out


def _result(ntp, servers=(), detail=""):
    return {"ntp": ntp, "servers": [{"host": h[:80], "status": s[:40]} for h, s in servers], "detail": detail}


# Older layout (SG300 1.2): "  10.9.0.25      up     18:30:41.0 IST Jan  ...", only inside the "Unicast servers" part.
SX_TABLE_ROW_RE = re.compile(r"^\s{1,6}([0-9A-Za-z][\w.:\-]*[\w.\-])\s+(up|down|unknown)\b", re.I)
SX_TABLE_START_RE = re.compile(r"^\s*Unicast servers\s*:", re.I)
SX_TABLE_END_RE = re.compile(r"^\s*(?:Anycast|Broadcast)\b", re.I)


def _sx_servers(text):
    servers, in_table = [], False
    for line in (text or "").splitlines():
        if SX_TABLE_START_RE.match(line):
            in_table = True
        elif SX_TABLE_END_RE.match(line):
            in_table = False
        m = SX_SERVER_RE.match(line)
        table_row = SX_TABLE_ROW_RE.match(line) if in_table and not m else None
        if m:
            servers.append([m.group(1), ""])
        elif table_row:
            servers.append([table_row.group(1), table_row.group(2)])
        elif servers and not servers[-1][1]:
            st = re.match(r"\s*Status\s*:\s*(\S.*)", line, re.I)
            if st:
                servers[-1][1] = st.group(1).strip()
    return servers


def wants_config(status):
    """SG/CBS/C1300: the configuration is read only when the status does not already name the servers."""
    return not _sx_servers(status)


def sntp_sx(status, conf):
    """SG / CBS / C1300. None = the command was refused, failed or not sent."""
    servers = _sx_servers(status)
    from_config = not servers
    if from_config:
        servers = _sx_servers(conf)
    if SYNCED_RE.search(status or ""):
        if not servers:
            ref = REFERENCE_RE.search(status)
            servers = [[ref.group(1), "in use"]] if ref else []
        return _result("synced", servers)
    if servers:
        if SX_STATUS_KNOWN.search(status or ""):
            return _result("not-synced", servers, "Server configured, but the switch does not list it in its SNTP status" if from_config else "")
        return _result("unknown", servers, "Server configured; the sync state could not be read")
    if SX_STATUS_KNOWN.search(status or "") and SX_CONFIG_KNOWN.search(conf or ""):
        return _result("not-configured")
    return _result("unknown")


def _reach(flag, reach):
    return "in use" if flag == "*" else "no answer" if int(reach, 8) == 0 else "answers"


def ntp_ios(status, assoc):
    """Catalyst. None = the command was refused or failed."""
    rows = IOS_ROW_RE.findall(assoc or "")
    servers = [(host, _reach(flag, reach)) for flag, host, reach in rows if not host.startswith("127.127.")]
    own_clock = len(rows) > len(servers)
    ref = REFERENCE_RE.search(status or "")
    own_clock = own_clock or bool(ref and ref.group(1).startswith("127.127."))
    synced = bool(SYNCED_RE.search(status or ""))
    if servers:
        if any(s == "in use" for _, s in servers) and not UNSYNCED_RE.search(status or ""):
            return _result("synced", servers)
        return _result("synced" if synced and not own_clock else "not-synced", servers)
    if NTP_OFF_RE.search(status or "") or NTP_OFF_RE.search(assoc or ""):
        return _result("not-configured", detail="NTP is not enabled")
    if synced and not own_clock:
        return _result("synced", [(ref.group(1), "in use")] if ref else [])
    listed = assoc is not None and (not assoc.strip() or bool(rows) or bool(IOS_HEAD_RE.search(assoc)))
    if listed and (synced or UNSYNCED_RE.search(status or "")):
        return _result("not-configured", detail="Uses only its own clock (ntp master)" if own_clock else "")
    return _result("unknown")


def ntp_nxos(peers, status):
    """Nexus. 'show ntp status' says nothing about sync there; the '*' row of peer-status does."""
    state = {host: _reach(flag, reach) for flag, host, reach in NX_ROW_RE.findall(status or "")}
    hosts = list(dict.fromkeys(NX_PEER_RE.findall(peers or "") + list(state)))
    servers = [(h, state.get(h, "")) for h in hosts]
    if "in use" in state.values():
        return _result("synced", servers)
    if servers:
        if NX_TOTAL_RE.search(status or ""):
            return _result("not-synced", servers)
        return _result("unknown", servers, "Server configured; the sync state could not be read")
    if NX_HEAD_RE.search(peers or "") and (NX_NONE_RE.search(status or "") or not (status or "").strip() and status is not None):
        return _result("not-configured")
    return _result("unknown")


NTP_READERS = {"cisco_s300": lambda a: sntp_sx(a.get("status"), a.get("servers")),
               "cisco_ios": lambda a: ntp_ios(a.get("status"), a.get("servers")),
               "cisco_nxos": lambda a: ntp_nxos(a.get("servers"), a.get("status"))}


def build_record(platform, answers, at, problem=""):
    """rec["clock"]. answers: key -> text, or None when refused/failed; problem: why, in plain words."""
    rec = {"readAt": at.strftime("%Y-%m-%dT%H:%M:%SZ"), **read_clock(answers.get("clock"), at), **NTP_READERS[platform](answers)}
    for s in rec["servers"]:
        s["default"] = bool(DEFAULT_SERVER_RE.match(s["host"]))
    if rec["ntp"] == "not-synced" and all(s["default"] for s in rec["servers"]):
        rec["ntp"] = "default-only"
    if rec["ntp"] == "unknown" and not rec["detail"]:
        rec["detail"] = problem or "The switch's answer was not recognised"
    return rec
