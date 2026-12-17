"""Remove secrets from switch output before `netmon ntp-set --samples` writes it to a file. Text in, text out.

Configurations go through an allow list: a line is kept only when it is a known time, aging or time-range line.
Anything else is hidden, so a secret on a line nobody thought of stays out too. Lines are never removed: the
samples must still show how running and startup configuration differ.
"""
import re

from .clock import drop_keys

HIDDEN = "[hidden]"
KEEP = re.compile(r"(?:no\s+)?(?:sntp|ntp|clock|passwords|time-range|absolute|periodic)\b|version\b|Building configuration|"
                  r"Current configuration|config-file-header\s*$|!\s*$|"
                  r"% ?(?:Unrecognized|Invalid|Incomplete|Ambiguous) [\w '^.]*$", re.I)
CHANGED = re.compile(r"!\s*(?:Last configuration change|NVRAM config last updated) at [\w:. ]+?(?= by |$)", re.I)
SECRET = re.compile(r"key|md5|\bpassword\b|encrypted|secret|community|[A-Za-z0-9+/=]{20,}|[^\x20-\x7e\t]", re.I)
SECRET_OUTPUT = re.compile(r"encrypted|secret|community|[A-Za-z0-9+/=]{20,}", re.I)
# First words that say nothing about this network; any other word could itself be a name or a piece of a key.
WORDS = {"interface", "vlan", "ip", "hostname", "username", "snmp-server", "aaa", "line", "exit", "end", "switchport",
         "spanning-tree", "logging", "crypto", "enable", "radius-server", "tacacs-server", "sntp", "ntp", "clock",
         "passwords", "file"}


def _clean_line(line):
    sign = line[:1] if line[:1] in "+-" else ""  # 'show archive config differences' marks its lines
    body = line[len(sign):]
    text = body.strip()
    changed = CHANGED.match(text)
    if changed:
        return changed.group() + ("" if changed.end() == len(text) else " " + HIDDEN)
    if not text or KEEP.match(text) and not SECRET.search(text) or text.lower() in ("exit", "end"):
        return line
    word = text.split()[0]
    indent = body[:len(body) - len(body.lstrip())]
    return f"{sign}{indent}{word} {HIDDEN}" if word.lower() in WORDS else HIDDEN


def clean_config(text):
    """For show running-config, show startup-config and the archive differences."""
    return "\n".join(_clean_line(line) for line in (text or "").splitlines())


def clean_output(text):
    """For every other command: the lines stay, without MD5 keys and lines that can carry a secret."""
    return "\n".join(HIDDEN if SECRET_OUTPUT.search(line) else line for line in drop_keys(text).splitlines())
