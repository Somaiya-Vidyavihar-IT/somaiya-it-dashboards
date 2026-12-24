"""Ping replies of the last 24 hours per device, for the CCTV page's Unstable ping tab.

A device that answers some but not all pings of a round points at the network path to it (Amey, 2026-12-24); one that
answers none is simply down. So a round is unstable when at least 1 but not all pings were answered, and a silent round
is counted apart: it is neither unstable nor part of the lost pings.

state/cctv-ping-history.json: {"rounds": [[time, pings per device], ...], "replies": {ip: one character per round}},
the character being the number of replies ("a" = 10) or "-" when the device was not checked in that round.
"""
import logging
from datetime import datetime, timedelta, timezone

log = logging.getLogger("netmon.cctv.ping")
HISTORY_FILE = ("state", "cctv-ping-history.json")
HOURS = 24
IST = timezone(timedelta(hours=5, minutes=30))
ABSENT = "-"


def _iso(dt):
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _time(text):
    return datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


def _load(store):
    """([(time, tries)], {ip: replies}); empty when there is no history yet or the file cannot be used."""
    data = store.read(*HISTORY_FILE)
    if data is None:
        return [], {}
    try:
        rounds = [(_time(at), int(tries)) for at, tries in data["rounds"]]
        replies = dict(data["replies"])
        for marks in replies.values():
            int("0" + marks.replace(ABSENT, "0"), 16)      # ValueError for anything that is not a reply count
        if any(len(marks) != len(rounds) for marks in replies.values()):
            raise ValueError("rounds and replies do not match")
        return rounds, replies
    except (KeyError, TypeError, ValueError, AttributeError) as exc:
        log.warning("CCTV ping history cannot be used, starting again: %s", exc)
        return [], {}


def _summary(rounds, marks):
    """The numbers of one device, or None when no round was unstable."""
    checked = [(at, tries, int(c, 16)) for (at, tries), c in zip(rounds, marks) if c != ABSENT]
    answered = [r for r in checked if r[2]]
    unstable = [r for r in answered if r[2] < r[1]]
    if not unstable:
        return None
    hours = {}
    for at, tries, got in unstable:
        hour = at.astimezone(IST).replace(minute=0, second=0, microsecond=0)
        hours[hour] = hours.get(hour, 0) + tries - got
    return {"rounds": len(checked), "unstable": len(unstable), "silent": len(checked) - len(answered),
            "sent": sum(r[1] for r in answered), "lost": sum(r[1] - r[2] for r in unstable),
            "worstHour": _iso(max(hours, key=lambda h: (hours[h], h))), "lastUnstable": _iso(unstable[-1][0])}


def update(store, now, tries, results):
    """Add this round ({ip: {"replies"}}) to the history and return it for cctv.json: only devices with an unstable
    round are listed. Devices that are no longer checked are dropped."""
    rounds, replies = _load(store)
    keep = [i for i, (at, _) in enumerate(rounds) if now - timedelta(hours=HOURS) < at <= now]
    rounds = [rounds[i] for i in keep] + [(now, tries)]
    marks = {}
    for ip, res in results.items():
        old = replies.get(ip)
        marks[ip] = ("".join(old[i] for i in keep) if old else ABSENT * len(keep)) + format(res["replies"], "x")
    store.write({"rounds": [[_iso(at), n] for at, n in rounds], "replies": marks}, *HISTORY_FILE)
    devices = {ip: s for ip, s in ((ip, _summary(rounds, m)) for ip, m in marks.items()) if s}
    return {"hours": HOURS, "since": _iso(rounds[0][0]), "rounds": len(rounds), "devices": devices, "error": None}
