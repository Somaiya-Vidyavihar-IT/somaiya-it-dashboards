"""The exact configuration lines for `netmon ntp-set`, and their undo. Pure: lines in, lines out; no SSH here.

Whatever this module returns is typed into a production switch, so anything unexpected stops the plan (ValueError)
and the switch is left alone. Lines follow the NTP procedure (2026-12-17), sections 5, 6 and 7. The servers always come
from the argument (main first); no address is written in this file.

`allowed` is the one check that a line may be sent: only lines this module can produce, compared as whole strings.
"""
import re
from dataclasses import dataclass

PRINTABLE_RE = re.compile(r"[ -~]*")
IPV4_RE = re.compile(r"(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})")
LABEL_RE = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?")
SG_VERSION_RE = re.compile(r"v?(\d+)(?:\.\d+){1,4}")  # 1.4.8.6, 3.5.4.05
IOS_VERSION_RE = re.compile(r"\d[0-9A-Za-z.()]{2,31}")  # 15.2(7)E4, 17.9.4

HOST = r"(?P<host>[A-Za-z0-9.-]{1,253})"
SNTP_SERVER_RE = re.compile(rf"sntp server {HOST}(?: poll)?")
SNTP_GONE_RE = re.compile(rf"no sntp server {HOST}")  # 2.x-4.x shows this for each factory server that was removed
NTP_SERVER_RE = re.compile(rf"ntp server {HOST}(?: (?:prefer|burst|iburst|version [1-4]|minpoll \d{{1,2}}|maxpoll \d{{1,2}}))*")
ZONE_LABEL = r'(?:"[ A-Za-z0-9_-]{1,16}"|[A-Za-z0-9_-]{1,16})'
SG_ZONE_RE = re.compile(rf"clock timezone {ZONE_LABEL} [+-]?\d{{1,2}}(?: (?:minutes )?\d{{1,2}})?")
IOS_ZONE_RE = re.compile(rf"clock timezone {ZONE_LABEL} [+-]?\d{{1,2}}(?: \d{{1,2}})?")
CLOCK_SOURCE_RE = re.compile(r"clock source (?:sntp|browser)")  # old lines only; undo never sends one
IOS_KEPT_RE = re.compile(r"ntp clock-period \d{1,10}|ntp update-calendar")  # read, left alone: not removed, not restored
AGING_OLD_RE = re.compile(r"passwords aging \d{1,3}")  # an old aging line is read and ignored: aging is never undone

AGING_OFF = "passwords aging 0"
SAVE_SG = "write memory"  # the confirmation answer is the caller's job
SAVE_IOS = "copy running-config startup-config"
SG_ZONE = "clock timezone IST +5 minutes 30"
IOS_ZONE = "clock timezone IST 5 30"
SG_FIXED = ("clock source sntp", "no clock source sntp", "sntp unicast client enable", "sntp unicast client poll",
            "no sntp unicast client enable", "no sntp unicast client poll", "no sntp server", "sntp server default",
            "no clock dhcp timezone", "clock dhcp timezone", "no clock timezone", SG_ZONE)
FIXED = frozenset(SG_FIXED + (IOS_ZONE, AGING_OFF, SAVE_SG, SAVE_IOS))


@dataclass(frozen=True)
class Plan:
    aging: list
    set: list
    undo: list
    save: list


def _host_ok(host):
    if not isinstance(host, str) or not host or len(host) > 253 or not PRINTABLE_RE.fullmatch(host):
        return False
    if re.fullmatch(r"[0-9.]+", host):  # only digits and dots: it must be a real IPv4 address
        m = IPV4_RE.fullmatch(host)
        return bool(m) and all(int(g) <= 255 for g in m.groups())
    return all(LABEL_RE.fullmatch(label) for label in host.split("."))


def _check_servers(servers):
    if not isinstance(servers, (list, tuple)) or not servers or not all(_host_ok(s) for s in servers) or len(set(servers)) != len(servers):
        raise ValueError("servers: need one or more distinct addresses or host names")
    return list(servers)


def _family(platform, version):
    """'sg1' (SG300/SG500X 1.x, section 5), 'sg2' (2.x to 4.x, section 6) or 'ios' (Catalyst, section 7)."""
    if not isinstance(version, str):
        raise ValueError("firmware version not known")
    if platform == "cisco_ios":
        if not IOS_VERSION_RE.fullmatch(version):
            raise ValueError("firmware version not known")
        return "ios"
    if platform != "cisco_s300":
        raise ValueError("platform not known")
    m = SG_VERSION_RE.fullmatch(version)
    major = int(m.group(1)) if m else 0
    if major == 1:
        return "sg1"
    if 2 <= major <= 4:
        return "sg2"
    raise ValueError("firmware version not known")


class _Old:
    """The old time lines of one switch, each read by a strict pattern; one the patterns do not cover stops the plan."""

    def __init__(self, family, lines):
        self.servers, self.zone, self.source, self.dhcp_zone = [], None, None, False
        self.gone = []  # factory servers already removed (2.x-4.x)
        self.enable = self.poll = False
        self.seen = set()
        if not isinstance(lines, (list, tuple)):
            raise ValueError("old time lines: need a list")
        for line in lines:
            if not isinstance(line, str) or not PRINTABLE_RE.fullmatch(line) or line != line.strip() or not line:
                raise ValueError("old time line is not plain printable text")
            if line in self.seen:
                raise ValueError("old time line given twice")
            self.seen.add(line)
            self._read(family, line)

    def _once(self, current, line):
        if current is not None:
            raise ValueError("old time line given twice")
        return line

    def _read(self, family, line):
        m = (NTP_SERVER_RE if family == "ios" else SNTP_SERVER_RE).fullmatch(line)
        if m:
            if not _host_ok(m.group("host")):
                raise ValueError("old server is not an address or host name")
            if m.group("host") in self.hosts():
                raise ValueError("old server given twice")
            self.servers.append((m.group("host"), line))
            return
        if family == "ios":
            if IOS_ZONE_RE.fullmatch(line):
                self.zone = self._once(self.zone, line)
                return
            if IOS_KEPT_RE.fullmatch(line):
                return
        else:
            m = SNTP_GONE_RE.fullmatch(line) if family == "sg2" else None
            if m and _host_ok(m.group("host")):
                self.gone.append(m.group("host"))
                return
            if SG_ZONE_RE.fullmatch(line):
                self.zone = self._once(self.zone, line)
                return
            if CLOCK_SOURCE_RE.fullmatch(line):
                self.source = self._once(self.source, line)
                return
            if line == "sntp unicast client enable":
                self.enable = True
                return
            if line == "sntp unicast client poll":
                self.poll = True
                return
            if line == "clock dhcp timezone" and family == "sg2":
                self.dhcp_zone = True
                return
            if AGING_OLD_RE.fullmatch(line):
                return
        raise ValueError("old time line not known to this module")

    def hosts(self):
        return [h for h, _ in self.servers]

    def server_lines(self):
        return [line for _, line in self.servers]


def _restore(old_line, ours, none_line):
    """What undo sends for a line our set changes: the old line, or `none_line` if there was none, or nothing if unchanged."""
    if old_line is None:
        return [none_line]
    return [] if old_line == ours else [old_line]


def plan(platform, version, lines, servers):
    """The lines to send for one switch and the lines that put its old time lines back.

    aging: turns password aging off (SG / CBS / C1300; empty on Catalyst). set / undo: configuration lines, without
    `configure terminal` and `end`. save: the save command. ValueError when anything is not what this module knows."""
    family = _family(platform, version)
    servers = _check_servers(servers)
    old = _Old(family, lines)
    no_old = [f"no {'ntp' if family == 'ios' else 'sntp'} server {h}" for h in old.hosts()]
    if family == "ios":
        return Plan([], no_old + [f"ntp server {s}" for s in servers] + [IOS_ZONE],
                    [f"no ntp server {s}" for s in servers] + old.server_lines() + _restore(old.zone, IOS_ZONE, "no clock timezone"),
                    [SAVE_IOS])
    sntp_servers = [f"sntp server {s} poll" for s in servers]
    zone_undo = _restore(old.zone, SG_ZONE, "no clock timezone")
    if family == "sg1":
        # 1.x: SNTP is off by default and shown when on, so what was not there before is switched off again.
        # ASSUMPTION: `no clock source sntp` when the old configuration had no `clock source sntp`; the pilot confirms the syntax.
        # An old `clock source browser` is not put back (a different setting; it only takes the time from the web page).
        tail_undo = ((["no sntp unicast client poll"] if not old.poll else []) + (["no sntp unicast client enable"] if not old.enable else [])
                     + ([] if old.source == "clock source sntp" else ["no clock source sntp"]) + zone_undo)
        set_ = no_old + ["clock source sntp", "sntp unicast client enable", "sntp unicast client poll"] + sntp_servers + [SG_ZONE]
        undo = [f"no sntp server {s}" for s in servers] + old.server_lines() + tail_undo
    else:
        set_ = (["clock source sntp", "no sntp server"] + sntp_servers
                + ["sntp unicast client enable", "sntp unicast client poll", "no clock dhcp timezone", SG_ZONE])
        # 2.x-4.x: clock source sntp and unicast client enable/poll are ON by default and not shown, so undo never sends their `no` form.
        # The factory servers are hidden entries: `sntp server default` always puts them back, then the ones that were already
        # removed go again, then the old explicit servers.
        undo = ["no sntp server", "sntp server default"] + [f"no sntp server {h}" for h in old.gone] + old.server_lines() + zone_undo + (["clock dhcp timezone"] if old.dhcp_zone else [])
    return Plan([AGING_OFF], set_, undo, [SAVE_SG])


def allowed(line, servers, old_hosts):
    """True only for a line this module can produce for these servers and old hosts, as a whole string.

    Lines that put an old time zone back are checked by shape (it is old text from the switch).
    `configure terminal` and `end` are not produced here, so they are not allowed here."""
    if not isinstance(line, str) or not line or not PRINTABLE_RE.fullmatch(line):
        return False
    if line in FIXED:
        return True
    if SG_ZONE_RE.fullmatch(line) or IOS_ZONE_RE.fullmatch(line):
        return True
    for hosts in (servers, old_hosts):
        if not isinstance(hosts, (list, tuple)) or not all(isinstance(h, str) for h in hosts):
            return False
    ours = [s for s in servers if _host_ok(s)]
    theirs = [h for h in old_hosts if _host_ok(h)]
    if any(line in (f"no sntp server {h}", f"no ntp server {h}") for h in ours + theirs):
        return True
    if line in {f"sntp server {h} poll" for h in ours + theirs} or line in {f"sntp server {h}" for h in theirs} or line in {f"ntp server {h}" for h in ours}:
        return True
    m = NTP_SERVER_RE.fullmatch(line)
    return bool(m) and m.group("host") in theirs
