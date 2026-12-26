"""IT Asset Register: one asset's facts to its NTP status, the reason and what to do. Pure: no files, no requests.

The words are the dashboard's contract (AGENTS.md, IT Asset Register). The first rule that fits wins: inactive, not
applicable, under review, cannot verify, NTP pending, not synced, compliant. Only a check by netmon can end in Compliant.
"""
from collections import namedtuple
from datetime import datetime, timedelta, timezone

Verdict = namedtuple("Verdict", "status reason action")

CLOCK_LIMIT_SECONDS = 120
CHECK_LIMIT = timedelta(hours=48)
FUTURE_LIMIT = timedelta(minutes=5)  # a check from later than this cannot be trusted
READ_STATES = {"synced", "not-synced", "not-configured", "default-only"}
SILENT = {"down", "no answer"}
NO_REPORT = {"", "-", "unknown", "to confirm", "pending", "under review"}  # what the register holds before anyone reports

COMPLIANT = Verdict("Compliant", "", "")
INACTIVE = Verdict("Inactive", "", "")
SUPPORT_NOT_CONFIRMED = Verdict("Under review", "NTP support not confirmed", "Confirm whether it supports NTP")
EXCEPTION_MISSING = Verdict("Under review", "Exception reason missing", "Add the exception reason in the register")
NO_GOOD_CHECK = Verdict("Cannot verify", "No good check in 48 hours", "Check that it is on and that netmon can log in")
SERVER_NOT_SHOWN = Verdict("Cannot verify", "Time server not shown by the switch", "Check the NTP setting by hand")
CLOCK_ONLY = Verdict("Cannot verify", "Clock correct, NTP not confirmed", "Confirm the NTP setting on the recorder")
NO_CHECK = Verdict("Cannot verify", "No check yet", "Give read-only access")
OWNER_ONLY = Verdict("Cannot verify", "Reported by owner, not verified", "Give read-only access")
NOT_FOUND = Verdict("Cannot verify", "Not found by netmon", "Check the address in the register")
NO_SERVER = Verdict("NTP pending", "No time server set", "Set the approved time server")
FACTORY_ONLY = Verdict("NTP pending", "Only factory time servers set", "Set the approved time server")
NOT_APPROVED = Verdict("NTP pending", "Time server not approved",
                       "Move to an approved time server, or get this one approved")
NOT_SYNCING = Verdict("Not synced", "Not syncing to the approved server", "Check the path to the time server")


def _number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def parse_time(text):
    try:
        at = datetime.fromisoformat(str(text).replace("Z", "+00:00"))
    except ValueError:
        return None
    return at if at.tzinfo else at.replace(tzinfo=timezone.utc)


def is_recent(check, now):
    at = parse_time(check.get("readAt")) if check else None
    return at is not None and -FUTURE_LIMIT <= now - at <= CHECK_LIMIT


def good_check(kind, device):
    """What this read says about the device's clock and NTP, or None when it gave no usable answer."""
    if kind == "switch":
        clock = device.get("clock") or {}
        # Only a synced switch is judged on its clock. The other states count without one: they must replace an older check.
        if clock.get("readAt") and clock.get("ntp") in READ_STATES and (
                clock["ntp"] != "synced" or _number(clock.get("offsetSec"))):
            servers = [{k: s.get(k) for k in ("host", "status", "default")} for s in clock.get("servers") or []]
            return {"readAt": clock["readAt"], "ntp": clock["ntp"], "servers": servers,
                    "offsetSec": clock.get("offsetSec")}
    if kind == "nvr":
        check = device.get("recordingCheck") or {}
        if check.get("checkedAt") and _number(check.get("clockOffsetMin")):
            return {"readAt": check["checkedAt"], "offsetMin": check["clockOffsetMin"]}
    return None


def _wrong_by(seconds):
    return f"Clock wrong by {int(abs(seconds) / 60 + 0.5)} minutes"


def _used(servers):
    """The servers a synced switch may be following: the one in use, else those that answer, else all of them."""
    state = lambda s: str(s.get("status") or "").strip().lower()
    return ([s for s in servers if state(s) == "in use"] or [s for s in servers if state(s) not in SILENT] or servers)


def _switch(check, approved):
    ntp, servers = check["ntp"], check["servers"]
    ok = lambda s: str(s.get("host") or "").strip().lower() in approved
    if ntp == "not-configured":
        return NO_SERVER
    if ntp == "default-only":
        return FACTORY_ONLY
    if ntp == "not-synced":
        return NOT_SYNCING if any(map(ok, servers)) else NOT_APPROVED
    if not servers:
        return SERVER_NOT_SHOWN
    if not all(map(ok, _used(servers))):
        return NOT_APPROVED
    if abs(check["offsetSec"]) > CLOCK_LIMIT_SECONDS:
        return Verdict("Not synced", _wrong_by(check["offsetSec"]), "Check the clock and the time zone")
    return COMPLIANT


def _recorder(check):  # it tells its time, not its NTP setting
    seconds = check["offsetMin"] * 60
    if abs(seconds) > CLOCK_LIMIT_SECONDS:
        return Verdict("Cannot verify", _wrong_by(seconds), "Correct the clock and confirm the NTP setting")
    return CLOCK_ONLY


def classify(kind, ntp, inactive, exception, check, approved, now, owner_says=""):
    """kind: switch, nvr, camera, ap or other. ntp: Yes, No or Under Review. check: the last good check or None.
    approved: lower-case hosts. owner_says: what a person typed as the result; it is never taken as a check."""
    if inactive:
        return INACTIVE
    if ntp == "No":
        reason = str(exception or "").strip()
        return Verdict("Not applicable", reason, "") if reason else EXCEPTION_MISSING
    if ntp != "Yes":
        return SUPPORT_NOT_CONFIRMED
    if kind in ("switch", "nvr"):
        if not is_recent(check, now):
            return NO_GOOD_CHECK
        return _switch(check, approved) if kind == "switch" else _recorder(check)
    return NO_CHECK if str(owner_says or "").strip().lower() in NO_REPORT else OWNER_ONLY
