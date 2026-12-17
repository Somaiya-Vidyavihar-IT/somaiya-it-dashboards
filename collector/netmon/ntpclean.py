"""Remove secrets from switch output before `netmon ntp-set --samples` writes it to a file. Text in, text out.

Configurations and 'show sntp configuration' (which lists MD5 keys) go through an allow list: a line is kept only
when the whole line is a known one. Anything else is hidden, so a secret on a line nobody thought of stays out too,
and so does banner text that starts like a command. Lines are never removed: the samples must still show how the
running and the startup configuration differ.
"""
import re

from .clock import drop_keys

HIDDEN = "[hidden]"


def _whole_line(*forms):
    return re.compile(r"\s*(?:" + "|".join(forms) + r")\s*", re.I)


HOST = r"(?:\d{1,3}(?:\.\d{1,3}){3}|[a-z][\w-]*(?:\.[\w-]+)+)"
PORT = r"(?:vlan|loopback|oob|mgmt|port-channel|[a-z]*ethernet|gi|te|fa)\s?[\d/]*"
TIME = r"\d{1,2}:\d\d"
REFUSED = r"% ?(?:Unrecognized|Invalid|Incomplete|Ambiguous) [\w '^.]*"
CONFIG_LINE = _whole_line(
    "", "exit", "end", "!", "config-file-header", REFUSED,
    r"Building configuration\.*", r"Current configuration : \d+ bytes", r"version \d+(?:\.\d+)+\w?",
    rf"(?:no )?sntp server(?: default| {HOST}(?: poll)?)?", r"(?:no )?sntp port(?: \d+)?",
    r"(?:no )?sntp (?:unicast|broadcast|anycast) client(?: enable| poll| both| ipv4| ipv6)*",
    rf"(?:no )?sntp source-interface(?:-ipv6)? {PORT}",
    rf"(?:no )?ntp (?:server|peer)(?: vrf [\w-]+)? {HOST}(?: prefer| iburst| burst| version \d)*",
    rf"(?:no )?ntp source(?:-interface)? {PORT}", r"(?:no )?ntp update-calendar", r"(?:no )?ntp master(?: \d+)?",
    r"(?:no )?clock source(?: sntp| browser)?", r"(?:no )?clock dhcp timezone", r"clock calendar-valid",
    r'(?:no )?clock timezone(?: (?:[a-z]{1,5}|" ?") [+-]?\d{1,2}(?:(?: minutes)? \d{1,2})?)?',
    r"(?:no )?clock summer-time(?: [a-z]{1,5} recurring(?: eu| usa)?)?",
    r"(?:no )?passwords aging(?: \d+)?", r"(?:no )?passwords complexity(?: enable| [a-z]+-[a-z-]+(?: \d+)?)?",
    r"(?:no )?time-range [\w-]+", rf"absolute (?:start|end) {TIME} \d{{1,2}} [a-z]{{3,9}} \d{{4}}",
    rf"periodic (?:list )?(?:(?:mon|tue|wed|thu|fri|sat|sun)[a-z]*|daily|weekdays|weekend|all| )+ {TIME} to (?:[a-z]+ )?{TIME}")
SNTP_LINE = _whole_line(
    "", "-+(?: -+)*", REFUSED, r"SNTP port ?: ?\d+\.?", r"Polling interval ?: ?\d+ seconds\.?",
    r"No MD5 authentication keys\.?", r"Authentication is (?:not )?required for synchronization\.?", r"No trusted keys\.?",
    r"(?:Unicast|Broadcast|Anycast) Clients(?: Polling)? ?: ?(?:enabled|disabled)", r"No Broadcast Interfaces\.?",
    rf"Server ?: ?{HOST}", r"Polling ?: ?(?:enabled|disabled)", r"Encryption Key ?: ?disabled",
    rf"Source IPv[46] interface ?:(?: ?{PORT})?", r"Source ?: ?(?:Static|DHCP\w*|Default)", r"Status ?: ?(?:Up|Down|Unknown)")
CHANGED = re.compile(r"!\s*(?:Last configuration change|NVRAM config last updated) at [\w:. ]+?(?= by |$)", re.I)
# Other commands do not list secrets; these lines are hidden in case a firmware does.
SECRET = re.compile(r"encrypted|secret|community|md5|\bpassword\b|\bkeys?\b(?!\s*:\s*disabled\s*$)|[A-Za-z0-9+/=]{20,}", re.I)
PASSWORD_RULE = re.compile(r"\s*New password must be different than the [a-z ]+(?::\s*(?:Enabled|Disabled))?\s*", re.I)
# First words that say nothing about this network; any other word could itself be a name or a piece of a key.
WORDS = {"interface", "vlan", "ip", "hostname", "username", "snmp-server", "aaa", "line", "switchport", "spanning-tree",
         "logging", "crypto", "enable", "radius-server", "tacacs-server", "sntp", "ntp", "clock", "passwords", "file",
         "version", "time-range", "absolute", "periodic"}


def _clean_line(line):
    sign = line[:1] if line[:1] in ("+", "-") else ""  # 'show archive config differences' marks its lines
    body = line[len(sign):]
    changed = CHANGED.match(body.strip())
    if changed:
        rest = body.strip()[changed.end():]
        return changed.group() + (" " + HIDDEN if rest else "")
    if CONFIG_LINE.fullmatch(body):
        return line
    word = body.split()[0] if body.split() else ""
    indent = body[:len(body) - len(body.lstrip())]
    return f"{sign}{indent}{word} {HIDDEN}" if word.lower() in WORDS else HIDDEN


def clean_config(text):
    """For show running-config, show startup-config and the archive differences."""
    return "\n".join(_clean_line(line) for line in (text or "").splitlines())


def clean_sntp(text):
    """For show sntp configuration."""
    return "\n".join(line if SNTP_LINE.fullmatch(line) else HIDDEN for line in (text or "").splitlines())


def clean_output(text):
    """For every other command: the lines stay, without MD5 keys and lines that can carry a secret."""
    return "\n".join(HIDDEN if SECRET.search(line) and not PASSWORD_RULE.fullmatch(line) else line
                     for line in drop_keys(text).splitlines())
