"""Facts from switch output, for `netmon ntp-set`. Text in, a fact out; no SSH here.

Later steps decide from these facts whether a production switch may be touched. So when the output is not
recognised the answer is None ("skip this switch"), never a guess. None is never "fine".
"""
import re
from datetime import datetime, timedelta, timezone

from . import clock

SYNC_WINDOW = timedelta(minutes=40)  # a server must have answered this recently, by the switch's own clock
FUTURE_SLACK = timedelta(seconds=120)  # a last response this far ahead of the switch's clock is still "now"
MAX_OFFSET_SEC = 120
ERROR_RE = re.compile(r"^\s*%|invalid input|unrecognized command|incomplete command|ambiguous command|unknown command", re.I | re.M)
AGING_OFF_RE = re.compile(r"passwords aging is disabled", re.I)
AGING_ON_RE = re.compile(r"passwords aging is enabled with aging time (\d+) days?", re.I)
NO_RANGES_RE = re.compile(r"no time ranges? (?:are|is) defined", re.I)  # matched against the whole trimmed answer
PING_SG_RE = re.compile(r"(\d+) packets? transmitted, (\d+) packets? received", re.I)
PING_IOS_RE = re.compile(r"success rate is (\d+) percent", re.I)
HEX_RE = re.compile(r"^[0-9A-Fa-f ]+$")
CERT_CHAIN_RE = re.compile(r"^crypto pki certificate chain\b", re.I)
CERT_PART_RE = re.compile(r"^(?:certificate\b.*|quit)$", re.I)
DIFF_NOISE_RE = re.compile(r"^(?:contextual config diffs:?|no changes were found)$", re.I)
TIME_LINE_RE = re.compile(r"^(?:no\s+)?(?:sntp|ntp|clock|passwords aging)\b", re.I)
SECRET_WORDS = {"authentication-key", "trusted-key", "authenticate", "md5"}  # whole words only
MONTHS = clock.MONTHS
# "16:20:22.438 IST Dec 16 2026", "00:00:00.0  Jan 1 1900"; the year is optional here so that its absence can be told.
LAST_RE = re.compile(r"(\d{1,2}):(\d\d):(\d\d)(?:\.\d+)?\s*(?:[A-Za-z]{2,5}(?:\(UTC[^)]*\))?)?\s+"
                     r"(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\s+(\d{1,2}),?(?:\s+(\d{4})\b)?", re.I)
TABLE_LAST_RE = re.compile(r"(\d{1,2}):(\d\d):(\d\d)(?:\.\d+)?\s*(?:[A-Za-z]{2,5}\s+)?(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\b", re.I)
DAY_YEAR_RE = re.compile(r"^\s+(\d{1,2})\s+(\d{4})\b")
IOS_ASSOC_RE = re.compile(r"^\s*([*#+\-xo.]?)~?\s*([0-9A-Za-z][\w.:\-]+)\s+\S+\s+\d+\s+(-|\d+[smhdwy]?)\s+\d+\s+([0-7]+)\s", re.M)
WHEN_UNITS = {"": 1, "s": 1, "m": 60, "h": 3600, "d": 86400, "w": 604800, "y": 31536000}
SYNCED_NOW_RE = clock.SYNCED_RE


def _blank(text):
    return text is None or not text.strip()


def aging(text):
    """Password aging on an SG / CBS / C1300: 0 = off, days = on, None = not recognised."""
    if AGING_OFF_RE.search(text or ""):
        return 0
    m = AGING_ON_RE.search(text or "")
    return int(m.group(1)) if m and int(m.group(1)) > 0 else None  # "enabled ... 0 days" is not off


def has_time_ranges(platform, text):
    """True = at least one time range is defined; False = none; None = refused, not read or not recognised.

    SG / CBS / C1300 (cisco_s300): only "No Time Ranges are defined." is False, so an empty or cut-off answer is None.
    Catalyst (cisco_ios): an empty answer means none."""
    if platform not in ("cisco_s300", "cisco_ios") or text is None or ERROR_RE.search(text):
        return None
    if NO_RANGES_RE.fullmatch(text.strip().rstrip(".").strip()):
        return False
    if not text.strip():
        return False if platform == "cisco_ios" else None
    return True  # something is listed, or something unknown: either way the switch must not be touched


def ping_ok(text):
    """True = the server answered at least once; False = no answer; None = not recognised."""
    sg, ios = PING_SG_RE.search(text or ""), PING_IOS_RE.search(text or "")
    if sg:
        return int(sg.group(2)) > 0
    if ios:
        return int(ios.group(1)) > 0
    return None


def _config_lines(text):
    out = [line.rstrip() for line in text.splitlines() if line.strip() != "!"]
    while out and not out[0].strip():
        out.pop(0)
    while out and not out[-1].strip():
        out.pop()
    return out


def _diff_has_changes(text):
    """Catalyst: does the comparison list anything besides certificate blocks and '!' lines?

    A chain is "crypto pki certificate chain", then certificates: a "certificate ..." line, hex lines, "quit".
    Hex lines are accepted only between a chain's header or certificate line and its quit; the chain ends at
    the first line that is none of those."""
    in_chain = hex_ok = False
    for raw in text.splitlines():
        line = raw.strip().lstrip("+-").strip()
        if not line or line.startswith("!") or DIFF_NOISE_RE.match(line):
            continue
        if CERT_CHAIN_RE.match(line):
            in_chain = hex_ok = True
        elif in_chain and line.lower().startswith("certificate") and CERT_PART_RE.match(line):
            hex_ok = True
        elif in_chain and hex_ok and line.lower() == "quit":
            hex_ok = False
        elif in_chain and hex_ok and HEX_RE.match(line):
            continue
        else:
            return True
    return False


def unsaved(platform, running, startup, archive):
    """True = the running configuration differs from the saved one; False = it does not; None = cannot tell."""
    if platform == "cisco_s300":
        if _blank(running) or _blank(startup) or ERROR_RE.search(running) or ERROR_RE.search(startup):
            return None
        return _config_lines(running) != _config_lines(startup)
    if platform == "cisco_ios":
        if _blank(archive) or ERROR_RE.search(archive):
            return None
        return _diff_has_changes(archive)
    return None


def time_lines(running):
    """The sntp, ntp, clock and passwords aging lines of a configuration, in order. Key lines are left out."""
    out = []
    for raw in (running or "").splitlines():
        line = raw.strip()
        if TIME_LINE_RE.match(line) and not SECRET_WORDS.intersection(line.lower().split()):
            out.append(line)
    return out


def _when(local_time):
    return local_time.strftime("%d %b %Y %H:%M").lstrip("0")


def _parse_last(text, continuation=""):
    """(datetime or None, problem). The switch prints its own time zone label; the comparison is on its clock."""
    m = TABLE_LAST_RE.search(text) if continuation else None
    day_year = DAY_YEAR_RE.match(continuation) if m else None
    if m and day_year:
        hour, minute, second, month = m.groups()
        day, year = day_year.groups()
    else:
        m = LAST_RE.search(text)
        if not m:
            return None, "unreadable"
        hour, minute, second, month, day, year = m.groups()
        if not year:
            return None, "no year"
    try:
        return datetime(int(year), MONTHS[month[:3].lower()], int(day), int(hour), int(minute), int(second)), ""
    except ValueError:
        return None, "unreadable"


def _sx_entries(status):
    """host -> (status, last response text, continuation line), from either SG / CBS / C1300 layout."""
    entries, rows = {}, (status or "").splitlines()
    in_table = False
    for i, line in enumerate(rows):
        if clock.SX_TABLE_START_RE.match(line):
            in_table = True
        elif clock.SX_TABLE_END_RE.match(line):
            in_table = False
        block = clock.SX_SERVER_RE.match(line)
        if block:
            host, state, last = block.group(1), "", ""
            for follow in rows[i + 1:]:
                if clock.SX_SERVER_RE.match(follow) or re.match(r"^\s*(?:Anycast|Broadcast)\b", follow, re.I):
                    break
                st = re.match(r"\s*Status\s*:\s*(\S.*)", follow, re.I)
                la = re.match(r"\s*Last Response\s*:(.*)", follow, re.I)
                state = st.group(1).strip() if st else state
                last = la.group(1).strip() if la else last
            entries.setdefault(host, (state, last, ""))
            continue
        row = clock.SX_TABLE_ROW_RE.match(line) if in_table else None
        if row:
            entries.setdefault(row.group(1), (row.group(2), line[row.end():], rows[i + 1] if i + 1 < len(rows) else ""))
    return entries


def _offset_problem(record):
    seconds = (record or {}).get("offsetSec")
    if seconds is None:
        return "Clock of the switch could not be read"
    return f"Clock {abs(seconds)} s off" if abs(seconds) > MAX_OFFSET_SEC else ""


def _switch_time(record):
    try:
        return datetime.fromisoformat((record or {}).get("time") or "")
    except ValueError:
        return None


def _record_problem(record, now):
    """The clock record must be of this reading: the 40-minute rule runs against the switch's clock as read then."""
    try:
        read = datetime.strptime((record or {}).get("readAt") or "", "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        return "The clock reading has no read time"
    return "The clock reading is too old" if abs((now - read).total_seconds()) > MAX_OFFSET_SEC else ""


def _synced_sx(status, servers, record):
    if not SYNCED_NOW_RE.search(status or ""):
        return False, "Not synchronised"
    ref = clock.REFERENCE_RE.search(status)
    if not ref:
        return False, "Synchronised, but the switch names no reference server"
    host = ref.group(1)
    if host not in servers:
        return False, f"Synchronised to another server ({host})"
    entry = _sx_entries(status).get(host)
    if not entry:
        return False, f"Server {host} is not listed in the SNTP status"
    state, last, continuation = entry
    if state.strip().lower() != "up":
        return False, f"Server {host} is {state.strip().lower() or 'in an unknown state'}"
    when, problem = _parse_last(last, continuation)
    if problem:
        return False, f"Last response from {host} is {'unreadable' if problem == 'unreadable' else 'shown with no year'}"
    now = _switch_time(record)
    if now is None:
        return False, "Clock of the switch could not be read"
    age = now - when
    if age >= SYNC_WINDOW or age < -FUTURE_SLACK:
        return False, f"No answer from our server since {_when(when)}"
    problem = _offset_problem(record)
    return (False, problem) if problem else (True, "")


def _when_seconds(text):
    m = re.fullmatch(r"(\d+)([smhdwy]?)", text)
    return int(m.group(1)) * WHEN_UNITS[m.group(2)] if m else None


def _synced_ios(status, assoc, servers, record):
    if _blank(status):
        return False, "The NTP status was not read"
    if not clock.SYNCED_RE.search(status):
        return False, "Not synchronised"
    rows = IOS_ASSOC_RE.findall(assoc or "")
    chosen = [r for r in rows if r[0] == "*"]
    if not chosen:
        return False, "Not synchronised"
    flag, host, when, reach = chosen[0]
    if host not in servers:
        return False, f"Synchronised to another server ({host})"
    seconds = _when_seconds(when)
    if int(reach, 8) == 0:
        return False, "No answer from our server"
    if seconds is None:
        return False, "No answer from our server yet"
    if seconds >= SYNC_WINDOW.total_seconds():
        return False, f"No answer from our server for {when}"
    problem = _offset_problem(record)
    return (False, problem) if problem else (True, "")


def synced(platform, status, assoc, servers, clock_record, now):
    """(True, "") when the switch is synchronised to one of our servers, else (False, reason for the report).

    SG / CBS / C1300: "Clock is synchronized", the reference is ours, that server is up, it answered less than 40
    minutes before the switch's own clock, and the switch is within 120 s of the VM. Catalyst: `*` in front of our
    server, reach not 0, the same time rules. clock_record: clock.build_record of the same reading (offsetSec is the
    switch minus the VM). now: aware datetime of the VM; the record's readAt must be within 120 s of it, else
    (False, "The clock reading is too old"). The 40-minute rule compares on the switch's own clock."""
    problem = _record_problem(clock_record, now)
    if problem:
        return False, problem
    if platform == "cisco_s300":
        return _synced_sx(status, servers, clock_record)
    if platform == "cisco_ios":
        return _synced_ios(status, assoc, servers, clock_record)
    return False, "Platform not supported"
