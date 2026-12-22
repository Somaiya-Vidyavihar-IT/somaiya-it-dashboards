"""CCTV emails (sheet mode), sent as cctv.mail_from, HTML in the network team's alert layout plus a text part.

Everything about who gets what is in the sheet's "Email Config" tab:

    Institute Name | Emails | IT SPOC | CC | CC | Escalation   <- header row; labels may repeat, one address per cell
    VTI            | Test   | a@somaiya.edu | b@somaiya.edu | partner@gmail.com | head@somaiya.edu

Institute Name is the monitored tab's name. The Emails column (header "Emails", "Email switch", "Emails switch" or
"Email alerts") is each entity's own switch: Off = nothing is sent for it (its events are still consumed, so
switching it on later sends no old news; its waiting mails are dropped), Test = everything only to the team
(cctv.email_team), marked [TEST] with who would have got it, On = the real recipients. A blank cell or no Emails
column means Test; any other value means Test plus a sheet problem, so a mistake never mails outside the team.
An unreadable tab means Off. The old A1 "Emails | On" switch row is ignored and reported as a sheet problem.
IT SPOC and Vendor/Partner cells are To, CC and SVV IT SPOC cells are Cc (a "To " or "CC " header prefix decides),
Escalation cells are added only to the 48 h / 7 day escalations. The team is copied on urgent emails and escalations.
System emails go to cctv.system_to (blank = the team) with cctv.system_cc, without [TEST], unless every entity is Off.
A Monitor column (Yes/No) decides which tabs are monitored (see cctv_sheet.resolve_tabs), a Campus column (a code from
the Campuses tab) which server checks and emails about the entity (see campus.py).
An optional "Recording hours" column says when an entity's NVR records, in IST: "24x7" or empty = all day, else
"Mon-Sat 10:30-17:10" (days optional = every day; "22:00-06:00" may cross midnight); see parse_hours.

Emails (each at most once per outage, remembered in state/cctv-mail.json, so restarts never resend):
  NVR down       an NVR fails cctv.nvr_down_checks rounds in a row; "back up" when it answers again
  Mass outage    >= mass_down_min cameras, or >= mass_down_fraction of a site, go down in one round; "back up"
  Daily report   at digest_time IST, per site, only if something is down or changed since the last report
  Escalation     once when a device passes escalate_hours down, once more after escalate_again_days
  Recording      (recording check on) the daily report also lists, per site: cameras not recording (oldest first),
                 cameras with recording gaps, NVR problems (short retention, disk fault, clock off) and sheet/NVR
                 mismatches; a camera that is still not recording after recording_escalate_days gets one
                 "escalation-recording" email (again only after it recorded properly in between). A camera that is
                 down is only listed as down; old or disabled recording results add nothing.
  System         once a day to system_to / system_cc, subject [CCTV <this server's campus codes>]: sheet
                 unreadable, sheet/email-config problems, checks failing
Devices already down when a site is first seen (or when emails are first evaluated) never trigger urgent mails;
they appear in the next daily report. Messages that cannot be sent wait in an outbox and are retried for 24 h.
"""
import html
import logging
import math
import os
import re
import smtplib
import ssl
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from email.utils import formataddr, formatdate, make_msgid

from .config import EMAIL_RE

log = logging.getLogger("netmon.cctv.mail")
IST = timezone(timedelta(hours=5, minutes=30))
STATE_FILE = ("state", "cctv-mail.json")
MODES = ("off", "test", "on")
URGENT = ("nvr-down", "nvr-up", "mass-down", "mass-up")
OUTBOX_HOURS = 24


def _utc(text):
    try:
        return datetime.fromisoformat(str(text).replace("Z", "+00:00")) if text else None
    except ValueError:
        return None


def _iso(dt):
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def ist(text):
    dt = _utc(text)
    return dt.astimezone(IST).strftime("%d %b %Y, %H:%M IST") if dt else "unknown time"


def duration(hours):
    if hours is None:
        return "unknown"
    mins = int(round(hours * 60))
    d, rest = divmod(mins, 1440)
    h, m = divmod(rest, 60)
    return f"{d} d {h} h" if d else f"{h} h {m} min" if h else f"{m} min"


# ---------------------------------------------------------------- the Email Config tab

DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
_DAYSPEC = r"[a-z]+(?:\s*-\s*[a-z]+)?"
_HOURS_RE = re.compile(rf"(?:(?P<days>{_DAYSPEC}(?:\s*,\s*{_DAYSPEC})*)\s+)?(\d{{1,2}}):(\d{{2}})\s*-\s*(\d{{1,2}}):(\d{{2}})")


def _day(word):
    if len(word) < 3 or word[:3] not in DAYS:
        raise ValueError(f"unknown day {word!r}")
    return DAYS.index(word[:3])


def parse_hours(text):
    """"Mon-Sat 10:30-17:10" -> {"days": [0..6] (Mon=0), "start": "10:30", "end": "17:10"}; "24x7" -> None (all day).
    Days are optional (every day), ranges wrap (Sat-Mon), the end may be before the start (crosses midnight).
    Raises ValueError on anything else, and when start == end."""
    t = " ".join(str(text).strip().lower().split())
    if t == "24x7":
        return None
    m = _HOURS_RE.fullmatch(t)
    if not m:
        raise ValueError(f"cannot read recording hours {text!r}")
    days = set()
    for part in (m.group("days") or "mon-sun").split(","):
        ends = [_day(w.strip()) for w in part.split("-")]
        a, b = ends[0], ends[-1]
        days.update((a + k) % 7 for k in range((b - a) % 7 + 1))
    times = []
    for hh, mm in ((m.group(2), m.group(3)), (m.group(4), m.group(5))):
        if int(hh) > 23 or int(mm) > 59:
            raise ValueError(f"time out of range in {text!r}")
        times.append(f"{int(hh):02d}:{mm}")
    if times[0] == times[1]:
        raise ValueError("start and end are the same")
    return {"days": sorted(days), "start": times[0], "end": times[1]}


MODE_HEADERS = ("emails", "email switch", "emails switch", "email alerts")
OLD_SWITCH = "the A1 Emails switch is no longer used; each entity's Emails column decides; delete this row"
BAD_MODE = "Emails must be Off, Test or On (treated as Test)"
DISAGREE = "two Emails switch columns disagree (treated as Test)"


def _role(header):
    h = " ".join(header.split()).lower()
    if h in MODE_HEADERS:  # the entity's Off / Test / On switch; "Email", "To", "IT SPOC" stay address columns
        return "mode"
    if h == "campus":  # the exact header only: "Campus SPOC" stays an address column
        return "campus"
    if "recording hours" in h:
        return "hours"
    # "Monitor", "Monitor?", "Monitoring": the Yes/No column; "Monitoring SPOC", "Monitor team email" stay address columns.
    if h.startswith("monitor") and not any(w in h for w in ("spoc", "team", "email", "cc", "escalat")):
        return "monitor"
    if "escalat" in h:
        return "escalation"
    # A "To" / "CC" prefix decides; otherwise (2026-12-09) the vendor/partner is To and the SVV IT SPOC is Cc.
    if h.startswith("cc") or h == "copy":
        return "cc"
    if h.startswith("to ") or h in ("to", "email", "recipient", "recipients"):
        return "to"
    if "vendor" in h or "partner" in h:
        return "to"
    if "spoc" in h:
        return "cc" if "svv" in h else "to"
    return None


def parse_email_config(rows, tab="Email Config", read_error=None, monitored=()):
    """{"modes": {site: "off"|"test"|"on"}, "defaultMode", "sites": {site: {"to", "cc", "escalation"}}, "monitorColumn",
    "monitor", "recordingHours": {site: parse_hours result}, "campusColumn", "campus": {site: code or ""}, "tab",
    "entityRows": {site: sheet row}, "problems": [...]} from the tab's rows. A problem about one entity has "entity".
    defaultMode is the mode of an entity with no row: Test, or Off when the tab could not be read."""
    out = {"modes": {}, "defaultMode": "test", "sites": {}, "problems": [], "readError": read_error,
           "monitorColumn": False, "monitor": [], "recordingHours": {}, "campusColumn": False, "campus": {}, "tab": tab,
           "entityRows": {}}

    def prob(row, issue, text="", entity=None):
        out["problems"].append({"tab": tab, "row": row, "issue": issue, "text": str(text)[:120],
                                **({"entity": entity} if entity else {})})

    if rows is None:
        out["defaultMode"] = "off"
        prob(None, "Email Config tab could not be read, so emails are Off" + (f": {read_error}" if read_error else ""))
        return out
    heads = None
    for i, r in enumerate(rows, start=1):
        cells = [str(c).strip() if c is not None else "" for c in r]
        if not any(cells):
            continue
        first = cells[0].lower()
        if heads is None and first == "emails":  # the old A1 switch row: ignored
            prob(i, OLD_SWITCH, cells[1] if len(cells) > 1 else "")
            continue
        if heads is None and first in ("institute name", "institute", "site", "tab"):
            heads = [c.lower() for c in cells]
            out["monitorColumn"] = any(_role(h) == "monitor" for h in heads)
            out["campusColumn"] = any(_role(h) == "campus" for h in heads)
            continue
        if heads is None:
            continue
        site = cells[0]
        if not site:
            continue
        if site in out["sites"]:
            prob(i, f"{site} is listed twice; only the first row is used", site, site)
            continue
        rec = {"to": [], "cc": [], "escalation": []}
        out["campus"][site], out["entityRows"][site] = "", i
        mode = "test"  # blank cell or no Emails column
        switches = []  # every non-blank Emails cell of the row (there may be more than one switch column)
        for j, cell in enumerate(cells[1:], start=1):
            if not cell:
                continue
            role = _role(heads[j]) if j < len(heads) else None
            if role == "mode":
                switches.append(cell.lower())
                if cell.lower() in MODES:
                    mode = cell.lower()
                else:
                    prob(i, BAD_MODE, cell, site)
                continue
            if role == "campus":
                out["campus"][site] = out["campus"][site] or cell.upper()
                continue
            if role == "monitor":
                if cell.lower() == "yes":
                    out["monitor"].append(site)
                elif cell.lower() != "no":
                    prob(i, "Monitor must be Yes or No (treated as No)", cell, site)
                continue
            if role == "hours":
                try:
                    hours = parse_hours(cell)
                except ValueError:
                    prob(i, "Recording hours not understood (treated as all day)", cell, site)
                    continue
                if hours:
                    out["recordingHours"][site] = hours
                continue
            if role is None:
                prob(i, "this column has no IT SPOC, CC or Escalation header", cell, site)
                continue
            if not EMAIL_RE.fullmatch(cell):
                prob(i, "not one valid email address (one address per cell)", cell, site)
                continue
            if cell.lower() not in rec[role]:
                rec[role].append(cell.lower())
        if len(set(switches)) > 1:
            prob(i, DISAGREE, " / ".join(switches), site)
            mode = "test"
        out["sites"][site] = rec
        out["modes"][site] = mode
    if heads is None:
        prob(None, 'no header row starting with "Institute Name"')
    for site in monitored:
        rec = out["sites"].get(site)
        if not rec or not rec["to"]:
            prob(None, f"{site} is monitored but has no IT SPOC address, so it gets no entity emails", site, site)
    return out


# ---------------------------------------------------------------- composing
#
# Every email is built from "sections" and rendered twice: an HTML part in the layout the network team's
# "Alert: Network Device Status Report" emails use (logos, "Dear ...", a device table with a red DOWN /
# green UP status, "Best Wishes," and the red bars), and a plain-text part for clients that show no HTML.
#   ("p", text)                               a paragraph (newlines kept)
#   ("table", title or None, rows, column)    rows = [(device or change event, "DOWN"/"UP", text for column)]
# Everything from the sheet is HTML-escaped. The two logos are the university's public emailer images; the
# device type is a coloured text badge rather than an icon image (the network team's icons are on a bucket that
# now answers 403, and a badge still shows when a mail client blocks images).

LOGO_LEFT = ("https://svv-public-data.somaiya.edu/emailer-images/university-logo.png", "Somaiya Vidyavihar University", 60)
LOGO_RIGHT = ("https://svv-public-data.somaiya.edu/emailer-images/footer-trust.png", "Somaiya Trust", 42)
BADGES = {"nvr": ("NVR", "#b7202e"), "camera": ("CCTV", "#58595b")}
RED, DARK_RED, GREEN, AMBER = "#ee1c24", "#b7202e", "#1a7f37", "#b45309"
_TD = "padding:10px;border:1px solid #ddd;text-align:left;vertical-align:top"


def _label(d):
    return BADGES.get(d.get("kind"), BADGES["camera"])[0]


def _row_text(d, status, when):
    nvr = f" · NVR: {d['nvr']}" if d.get("nvr") else ""
    return f"- {_label(d)} {d['ip']} · {d['name']}{nvr} · {status}" + (f" · {when}" if when else "")


def render_text(greeting, sections, banner=None):
    out = [banner] if banner else []
    out.append(greeting)
    for s in sections:
        if s[0] == "p":
            out.append(s[1])
        elif s[0] == "table":
            lines = "\n".join(_row_text(d, status, when) for d, status, when in s[2])
            out.append((f"{s[1]}:\n" if s[1] else "") + lines)
    out.append("Best Wishes,\nSomaiya CCTV Monitoring")
    return "\n\n".join(out)


def _p(text, style="font-size:14px;line-height:24px;margin:0 0 10px"):
    return f'<p style="{style}">' + html.escape(str(text)).replace("\n", "<br>") + "</p>"


def _table_html(title, rows, column):
    e = html.escape
    out = []
    if title:
        out.append(f'<p style="font-size:14px;line-height:22px;font-weight:bold;margin:20px 0 6px">{e(title)}</p>')
    out.append('<table cellpadding="0" cellspacing="0" style="width:100%;border-collapse:collapse;margin-top:'
               + ("0" if title else "20px") + ';font-size:14px"><thead><tr style="background-color:#f2f2f2">'
               + "".join(f'<th style="{_TD}">{e(h)}</th>' for h in ("Device Type", "IP Address", "Location", "Status", column))
               + "</tr></thead><tbody>")
    for d, status, when in rows:
        label, bg = BADGES.get(d.get("kind"), BADGES["camera"])
        nvr = (f'<br><span style="font-size:12px;color:#555">NVR: {e(str(d["nvr"]))}</span>' if d.get("nvr") else "")
        colour = RED if status in ("DOWN", "NOT RECORDING") else AMBER if status in ("GAPS", "CHECK") else GREEN
        out.append(f'<tr><td style="{_TD}"><span style="display:inline-block;padding:3px 8px;border-radius:3px;background:{bg};'
                   f'color:#fff;font-size:12px;font-weight:bold;letter-spacing:0.5px">{label}</span></td>'
                   f'<td style="{_TD}">{e(str(d["ip"]))}</td><td style="{_TD}">{e(str(d["name"]))}{nvr}</td>'
                   f'<td style="{_TD};color:{colour};font-weight:bold">{status}</td><td style="{_TD}">{e(when or "")}</td></tr>')
    out.append("</tbody></table>")
    return "".join(out)


def render_html(cc, greeting, sections, banner=None):
    e = html.escape
    body = []
    if banner:
        body.append('<div style="background:#fff4ce;border:1px solid #e0c060;padding:10px;margin:0 0 15px;font-size:13px;'
                    'line-height:20px">' + e(banner).replace("\n", "<br>") + "</div>")
    body.append(_p(greeting, "font-size:15px;line-height:24px;font-weight:bold;margin:0 0 10px"))
    for s in sections:
        body.append(_p(s[1]) if s[0] == "p" else _table_html(s[1], s[2], s[3]) if s[0] == "table" else "")
    dash = e(cc["dashboard_url"])
    note = ("Status comes from the CCTV monitoring collector, which pings every NVR and camera in the CCTV assets "
            "sheet every few minutes. Recipients are set in the sheet's Email Config tab. This is an automatic "
            f"message from {e(cc['mail_from'])}.")
    return (
        '<div><table cellpadding="0" cellspacing="0" style="max-width:700px;width:100%;border:1px solid #b7b7b7;'
        'font-family:sans-serif;margin:0 auto">'
        f'<thead><tr><td style="padding:10px;vertical-align:middle"><img src="{LOGO_LEFT[0]}" alt="{LOGO_LEFT[1]}" style="height:{LOGO_LEFT[2]}px;max-width:100%"></td>'
        f'<td style="padding:10px;text-align:right;vertical-align:middle"><img src="{LOGO_RIGHT[0]}" alt="{LOGO_RIGHT[1]}" style="height:{LOGO_RIGHT[2]}px;max-width:100%"></td></tr></thead>'
        '<tbody><tr><td colspan="2" style="padding:20px 10px 10px">' + "".join(body) + '</td></tr>'
        '<tr><td colspan="2" style="padding:10px 10px 10px"><p style="font-size:14px;margin:0 0 5px;color:#000"><b>Best Wishes,</b></p>'
        '<p style="font-size:14px;margin:0 0 10px;color:#000">Somaiya CCTV Monitoring</p>'
        f'<p style="font-size:12px;line-height:18px;color:#777;margin:0">Dashboard: <a href="{dash}" style="color:#777">{dash}</a><br>{note}</p></td></tr>'
        f'<tr><td colspan="2"><div style="height:30px;border-right:60px solid {DARK_RED}"></div></td></tr>'
        f'<tr><td colspan="2"><table cellpadding="0" cellspacing="0" style="width:100%"><tr>'
        f'<td width="20%" style="height:30px;background-color:{RED}"></td><td width="80%" style="height:30px;background-color:{DARK_RED}"></td>'
        '</tr></table></td></tr></tbody></table></div>')


def _footer_text(cc):
    return (f"\n\nDashboard: {cc['dashboard_url']}\n"
            "Status comes from the CCTV monitoring collector, which pings every NVR and camera listed in the "
            "CCTV assets sheet every few minutes. Recipients are set in the sheet's Email Config tab.\n"
            "This is an automatic message from " + cc["mail_from"] + ".")


def _since(d, prefix="since "):
    approx = "" if d.get("downSinceExact") else "at least "
    return f"{prefix}{ist(d.get('downSince'))} ({approx}{duration(d.get('downHours'))})"


def _clean_subject(text):
    return " ".join(str(text).split())[:200]


def mode_of(email_cfg, site):
    """The entity's Emails switch: its own cell, else Test (Off when the Email Config tab could not be read)."""
    return (email_cfg.get("modes") or {}).get(site) or email_cfg.get("defaultMode") or "off"


def entities_active(email_cfg, monitored):
    """True when some entity is Test or On, so system emails go out. Counts the monitored entities, or every
    Email Config row while nothing is monitored. With no entity at all the team still gets system emails, unless
    the Email Config tab could not be read (Off)."""
    sites = list(monitored) or list(email_cfg.get("modes") or {})
    if not sites:
        return (email_cfg.get("defaultMode") or "off") != "off"
    return any(mode_of(email_cfg, s) != "off" for s in sites)


def _keep_waiting(email_cfg, item, system_on):
    """Whether a message still in the outbox may go out now. System messages follow system_on. An entity message
    goes only while its entity's switch still allows what it was written for: an On message (real recipients)
    only while the entity is On, a Test message (team only) while it is Test or On. A row that no longer exists
    counts as Off. Messages queued by the collector before per-entity switches carry no mode: [TEST] subjects are
    Test, the rest On."""
    if item.get("kind") == "system" or not item.get("site"):
        return system_on
    made = item.get("mode") or ("test" if str(item.get("subject", "")).startswith("[TEST] ") else "on")
    now = (email_cfg.get("modes") or {}).get(item["site"], "off")
    return now == "on" if made == "on" else now != "off"


class Mailer:
    """Turns this round's events into messages for the outbox."""

    def __init__(self, cfg, email_cfg, now, state, system_on=False):
        """system_on: whether system emails go out (some entity is Test or On); see entities_active."""
        self.cc, self.email, self.now, self.state = cfg["cctv"], email_cfg, now, state
        self.system_on = system_on
        self.team = list(cfg["cctv"]["email_team"])
        self.messages = []

    def mode(self, site):
        return mode_of(self.email, site)

    def _recipients(self, site, kind):
        rec = self.email["sites"].get(site) or {"to": [], "cc": [], "escalation": []}
        to = list(rec["to"])
        cc = list(rec["cc"])
        if kind.startswith("escalation"):
            cc += rec["escalation"]
        if kind in URGENT or kind.startswith("escalation"):
            cc += self.team
        if kind == "system":
            to, cc = list(self.cc.get("system_to") or self.team), list(self.cc.get("system_cc") or [])
        cc = [a for i, a in enumerate(cc) if a not in to and a not in cc[:i]]
        return to, cc

    def add(self, site, kind, subject, sections):
        to, cc = self._recipients(site, kind)
        if not to:
            return False  # no IT SPOC (reported as an Email Config problem), or no team for a system email
        # System emails always go to the team as they are; entity emails follow the entity's own switch.
        mode = ("on" if self.system_on else "off") if kind == "system" else self.mode(site)
        if mode == "off":
            return False
        if kind in URGENT and not self._rate_ok(site):
            self.state.setdefault("held", {})
            self.state["held"][site] = self.state["held"].get(site, 0) + 1
            return False
        banner = None
        if mode == "test":
            if not self.team:
                return False
            banner = (f"TEST MODE: this email went only to the IT Network Team.\nIn On mode it would go to:\n"
                      f"To: {', '.join(to)}\nCc: {', '.join(cc) or '-'}")
            to, cc, subject = list(self.team), [], "[TEST] " + subject
        greeting = "Dear IT Network Team," if kind == "system" else f"Dear {site} IT Team,"
        self.messages.append({"id": make_msgid(domain=self.cc["mail_from"].split("@")[-1]), "kind": kind, "site": site,
                              "mode": mode, "subject": _clean_subject(subject),
                              "body": render_text(greeting, sections, banner) + _footer_text(self.cc),
                              "html": render_html(self.cc, greeting, sections, banner),
                              "to": to, "cc": cc, "created": _iso(self.now)})
        if kind in URGENT:
            self.state.setdefault("urgentLog", []).append({"site": site, "at": _iso(self.now)})
        return True

    def _rate_ok(self, site):
        since = self.now - timedelta(hours=1)
        recent = [e for e in self.state.get("urgentLog", []) if e["site"] == site and _utc(e["at"]) > since]
        return len(recent) < self.cc["urgent_per_site_hour"]


# ---------------------------------------------------------------- the rules

def _key(d):
    """Mail state key: the IP, or IP@tab for a camera's second listing in a shared tab (both tabs get its mails)."""
    return d.get("key") or d["ip"]


def process(cfg, store, snap, now=None, send=None):
    """Run the email rules for this round, queue and send messages. Returns the status for the page."""
    cc = cfg["cctv"]
    now = now or datetime.now(timezone.utc)
    email_cfg = snap.get("emailConfig") or parse_email_config(None, cc["email_config_tab"])
    st = store.read(*STATE_FILE, default=None) or {}
    st.setdefault("devices", {})
    st.setdefault("mass", {})
    st.setdefault("changes", {})
    st.setdefault("outbox", [])
    st.pop("mode", None)  # the old global switch
    devs = snap["devices"]
    by_site = defaultdict(list)
    for d in devs:
        by_site[d["tab"]].append(d)
    monitored = sorted(by_site)  # the entities monitored this round
    active = entities_active(email_cfg, monitored)
    st["anyActive"] = active  # for on_failure, which runs without a snapshot
    m = Mailer(cfg, email_cfg, now, st, system_on=active)

    nvr_down, nvr_up, new_down = [], [], defaultdict(list)
    esc = {"escalation-48h": defaultdict(list), "escalation-7d": defaultdict(list)}
    esc_hours = cc["escalate_hours"]
    again_hours = cc["escalate_again_days"] * 24
    for d in devs:
        down = d["status"] == "down"
        prev = st["devices"].get(_key(d))
        if prev is None:
            # First sight (first run, or a newly added tab): an existing outage is not news.
            hours = d.get("downHours") or 0
            prev = {"down": down, "since": d.get("downSince"), "nvrMailed": down,
                    "esc": (["48h"] if down and hours >= esc_hours else []) + (["7d"] if down and hours >= again_hours else [])}
        elif down and not prev["down"]:
            prev = {"down": True, "since": d.get("downSince"), "nvrMailed": False, "esc": []}
            new_down[d["tab"]].append(d)
            _change(st, d["tab"], {"type": "down", "name": d["name"], "ip": d["ip"], "kind": d["kind"],
                                   "nvr": d.get("nvr"), "at": d.get("downSince") or _iso(now)})
        elif not down and prev["down"]:
            since = _utc(prev.get("since"))
            hours = (now - since).total_seconds() / 3600 if since else None
            _change(st, d["tab"], {"type": "up", "name": d["name"], "ip": d["ip"], "kind": d["kind"],
                                   "nvr": d.get("nvr"), "at": _iso(now), "hours": hours})
            if d["kind"] == "nvr" and prev.get("alerted"):
                nvr_up.append((d, hours))
            prev = {"down": False, "since": None, "nvrMailed": False, "esc": []}
        if down:
            if d["kind"] == "nvr" and not prev["nvrMailed"] and d.get("failedChecks", 1) >= cc["nvr_down_checks"]:
                nvr_down.append(d)
                prev["nvrMailed"] = True  # consumed; "alerted" (a back-up mail is due later) only once mailed
            hours = d.get("downHours") or 0
            if hours >= esc_hours and "48h" not in prev["esc"]:
                esc["escalation-48h"][d["tab"]].append(d)
                prev["esc"].append("48h")
            if hours >= again_hours and "7d" not in prev["esc"]:
                esc["escalation-7d"][d["tab"]].append(d)
                prev["esc"].append("7d")
        st["devices"][_key(d)] = prev
    current = {_key(d) for d in devs}
    st["devices"] = {k: v for k, v in st["devices"].items() if k in current}

    for d in nvr_down:
        cams = [c for c in by_site[d["tab"]] if c.get("nvr") and c["nvr"].endswith(f"({d['ip']})")]
        if m.add(d["tab"], "nvr-down", f"[CCTV] {d['tab']}: NVR down - {d['name']} ({d['ip']})", [
                ("p", f"The following NVR at {d['tab']} is currently down ({d.get('failedChecks')} checks in a row). "
                      f"Cameras recording to it are probably not being recorded ({len(cams)} listed under it in the sheet). "
                      "Please check its power, network cable and switch port."),
                ("table", None, [(d, "DOWN", _since(d, ""))], "Down Since")]):
            st["devices"][_key(d)]["alerted"] = True  # the team (Test) or the entity (On) was told: "back up" follows
    for d, hours in nvr_up:
        m.add(d["tab"], "nvr-up", f"[CCTV] {d['tab']}: NVR back up after {duration(hours)} - {d['name']}", [
            ("p", f"The following NVR at {d['tab']} answers again, after {duration(hours)} down. No action is needed."),
            ("table", None, [(d, "UP", f"{ist(_iso(now))} (down {duration(hours)})")], "Back Up At")])

    for site, ds in new_down.items():
        cams = [d for d in ds if d["kind"] == "camera"]
        total = sum(1 for d in by_site[site] if d["kind"] == "camera")
        need = min(cc["mass_down_min"], max(2, math.ceil(cc["mass_down_fraction"] * total)))
        if cams and len(cams) >= need and site not in st["mass"]:
            if m.add(site, "mass-down", f"[CCTV] {site}: {len(cams)} cameras down at once", [
                    ("p", f"{len(cams)} of {total} cameras at {site} stopped answering at {ist(_iso(now))}. When many go down "
                          "together it is usually a network switch, power or uplink fault rather than the cameras. "
                          "Please take necessary action to resolve the issue."),
                    ("table", None, [(d, "DOWN", _since(d, "")) for d in cams], "Down Since")]):
                # Remembered only once mailed, so an outage never announced (entity Off) gets no "back up" mail.
                st["mass"][site] = {"since": _iso(now), "ips": [d["ip"] for d in cams]}
    by_ip = {d["ip"]: d for d in devs}
    for site in [s for s in st["mass"] if s not in by_site]:  # site no longer monitored: no "back up" mail
        del st["mass"][site]
    for site, mass in list(st["mass"].items()):
        still = [ip for ip in mass["ips"] if by_ip.get(ip, {}).get("status") == "down"]
        if len(still) <= len(mass["ips"]) * 0.2:
            since = _utc(mass["since"])
            hours = (now - since).total_seconds() / 3600 if since else None
            m.add(site, "mass-up", f"[CCTV] {site}: cameras back up after {duration(hours)}", [
                ("p", f"Most of the {len(mass['ips'])} cameras that went down together at {site} answer again "
                      f"(after {duration(hours)})." + (" The ones below are still down." if still else " No action is needed."))]
                + ([("table", "Still down", [(by_ip[ip], "DOWN", _since(by_ip[ip], "")) for ip in still], "Down Since")]
                   if still else []))
            del st["mass"][site]

    for kind, sites in esc.items():
        if kind == "escalation-48h":
            days = f"{esc_hours // 24} days" if esc_hours % 24 == 0 else f"{esc_hours} hours"
        else:
            days = f"{cc['escalate_again_days']} days"
        for site, ds in sites.items():
            ds = sorted(ds, key=lambda d: -(d.get("downHours") or 0))
            m.add(site, kind, f"[CCTV] {site} escalation: {len(ds)} device{'s' if len(ds) > 1 else ''} down more than {days}", [
                ("p", f"The following CCTV devices at {site} have been down for more than {days} and still do not answer. "
                      "Please arrange the repair or tell IT what is blocking it."),
                ("table", None, [(d, "DOWN", _since(d, "")) for d in ds], "Down Since")])

    _recording_escalation(cc, st, m, devs, snap)
    _daily(cfg, st, m, by_site, now, email_cfg, snap)
    st["messagesQueued"] = len(m.messages)
    st["outbox"] = [x for x in st["outbox"] if _utc(x["created"]) > now - timedelta(hours=OUTBOX_HOURS)] + m.messages
    # What is still waiting goes out only if the entity's switch still allows it (see _keep_waiting): Off drops
    # everything of that entity, On -> Test drops its real-recipient mails; system emails wait unless every entity is Off.
    st["outbox"] = [x for x in st["outbox"] if _keep_waiting(email_cfg, x, active)]
    status = _flush(cfg, st, now, send)
    store.write(st, *STATE_FILE)
    modes = {s: mode_of(email_cfg, s) for s in sorted(set(email_cfg["sites"]) | set(monitored))}
    counts = {"live": 0, "test": 0, "off": 0}
    for s in monitored:
        counts["live" if modes[s] == "on" else modes[s]] += 1
    status.update(modes=modes, counts=counts, monitored=monitored, anyActive=active,
                  sites={s: {k: len(v) for k, v in r.items()} for s, r in email_cfg["sites"].items()},
                  recipients=email_cfg["sites"], problems=len(email_cfg["problems"]), mailFrom=cc["mail_from"],
                  digestTime=cc["digest_time"])
    return status


def _recording_active(snap):
    """snap["recording"] when recording results may be judged (on and fresh), else None."""
    rec = snap.get("recording")
    return rec if isinstance(rec, dict) and rec.get("enabled") and not rec.get("stale") else None


def _judged(d):
    """The camera's recording dict when it is a fresh verdict of a camera that answers ping, else None."""
    r = d.get("recording")
    if d.get("kind") != "camera" or d["status"] == "down" or not isinstance(r, dict) or r.get("stale"):
        return None
    return r


def _fault_since(r):
    days = r.get("faultDays")
    return f"since {ist(r.get('since'))}" + (f" ({days} d)" if days is not None else "")


def _recording_escalation(cc, st, m, devs, snap):
    """Once per fault: cameras still not recording after recording_escalate_days (kind escalation-recording)."""
    if not _recording_active(snap):
        return
    state = st.setdefault("recording", {})
    current = {_key(d) for d in devs}
    for ip in [k for k in state if k not in current]:
        del state[ip]
    limit = cc["recording_escalate_days"]
    new = defaultdict(list)
    for d in devs:
        r = _judged(d)
        if r is None:
            continue
        verdict = r.get("verdict")
        if verdict in ("ok", "gaps", "motion"):
            state.pop(_key(d), None)
        elif verdict == "not-recording" and (r.get("faultDays") or 0) >= limit and not state.get(_key(d), {}).get("esc"):
            new[d["tab"]].append(d)
            state[_key(d)] = {"esc": True}
    for site, ds in sorted(new.items()):
        ds.sort(key=lambda d: -(d["recording"].get("faultDays") or 0))
        m.add(site, "escalation-recording", f"[CCTV] {site} escalation: {len(ds)} camera(s) not recording for {limit}+ days", [
            ("p", f"The following cameras at {site} answer on the network but their NVR has recorded almost nothing "
                  f"for {limit} days or more. Please check the camera, its NVR channel and the NVR disks, or tell IT what is blocking it."),
            ("table", None, [(d, "NOT RECORDING", _fault_since(d["recording"])) for d in ds], "Not Recording Since")])


def _cut(rows, limit, title, column):
    """Table (plus an 'and N more' line) for rows, cut at report_rows_max when that is > 0."""
    more = []
    if limit > 0 and len(rows) > limit:
        more = [("p", f"and {len(rows) - limit} more \u2014 see the dashboard")]
        rows = rows[:limit]
    return [("table", title, rows, column)] + more


def _nvr_problem(cc, d):
    c = d.get("recordingCheck")
    if not isinstance(c, dict) or c.get("status") not in ("ok", "partial"):
        return None
    out = []
    days, need = c.get("retentionDays"), cc["retention_min_days"]
    if isinstance(days, (int, float)) and (c.get("shortRetention") or days < need):     # unknown: no "keeps" text
        out.append(f"keeps {math.floor(days)} d, needs {need} d")
    if c.get("disksOk") is False:
        out.append("disk fault")
    off = c.get("clockOffsetMin")
    if c.get("clockOff") is not False and isinstance(off, (int, float)) and (c.get("clockOff") or abs(off) > cc["clock_tolerance_minutes"]):
        out.append(f"clock {abs(off):.1f} min {'fast' if off > 0 else 'slow'}")
    return "; ".join(out) or None


def _gaps_text(r):
    pct = r.get("coveragePct")
    gap = f"longest gap {duration((r.get('longestGapMin') or 0) / 60)}"
    return gap if pct is None else f"{pct}% recorded, {gap}"


def _recording_parts(cc, site, devs, snap):
    """The new report tables for one site, in order, one line per camera (Down now > Not on any NVR >
    Not recording > Recording gaps). Empty when recording results are off or stale."""
    rec = _recording_active(snap)
    if not rec:
        return []
    limit = cc["report_rows_max"]
    down_ips = {d["ip"] for d in devs if d["status"] == "down"}  # "Down now" wins: one line per camera
    not_on = [x for x in rec.get("notOnNvr") or [] if x.get("tab") == site and x.get("ip") not in down_ips]
    skip = {x.get("ip") for x in not_on}
    bad = [d for d in devs if d["ip"] not in skip and _judged(d)]
    notrec = sorted((d for d in bad if d["recording"].get("verdict") == "not-recording"),
                    key=lambda d: d["recording"].get("since") or "")
    gaps = [d for d in bad if d["recording"].get("verdict") == "gaps"]
    parts = []
    if notrec:
        parts += _cut([(d, "NOT RECORDING", _fault_since(d["recording"])) for d in notrec], limit,
                      "Not recording (oldest first)", "Not Recording Since")
    if gaps:
        parts += _cut([(d, "GAPS", _gaps_text(d["recording"])) for d in gaps], limit,
                      "Recording gaps", "Recording")
    probs = [(d, "CHECK", t) for d in devs if d.get("kind") == "nvr" and (t := _nvr_problem(cc, d))]
    if probs:
        parts += _cut(probs, limit, "NVR problems", "Problem")
    mism = [({"kind": "camera", "ip": x.get("ip") or "", "name": x.get("name") or "-"}, "CHECK", "in the sheet, on no NVR")
            for x in not_on]
    mism += [({"kind": "camera", "ip": x.get("ip") or "", "name": x.get("name") or "-"}, "CHECK",
              f"on NVR {x.get('nvrName') or x.get('nvr')} channel {x.get('channel')}, not in the sheet")
             for x in rec.get("notInSheet") or [] if x.get("tab") == site]
    if mism:
        parts += _cut(mism, limit, "Sheet and NVR don't match", "Problem")
    return parts


def _change(st, site, event):
    st["changes"].setdefault(site, []).append(event)
    st["changes"][site] = st["changes"][site][-300:]


def _system_subject(cfg, text):
    """System emails name the server by its campuses; every server has the same team and sender."""
    return f"[CCTV {'/'.join(cfg['campus']['serves'])}] {text}"


def _daily(cfg, st, m, by_site, now, email_cfg, snap):
    cc = cfg["cctv"]
    local = now.astimezone(IST)
    hh, mm = (int(x) for x in cc["digest_time"].split(":"))
    today = local.strftime("%Y-%m-%d")
    due = (local.hour, local.minute) >= (hh, mm)
    if st.get("digestLast") is None:
        st["digestLast"] = today if due else (local - timedelta(days=1)).strftime("%Y-%m-%d")  # first report: next due time
        return
    if not due or st["digestLast"] == today:
        return
    for site, devs in sorted(by_site.items()):
        down = sorted((d for d in devs if d["status"] == "down"), key=lambda d: d.get("downSince") or "")
        changes = st["changes"].get(site, [])
        held = (st.get("held") or {}).get(site, 0)
        extra = _recording_parts(cc, site, devs, snap)
        if not down and not changes and not held and not extra:
            continue
        went = [c for c in changes if c["type"] == "down"]
        back = [c for c in changes if c["type"] == "up"]
        parts = [("p", f"{site}: {len(down)} down now, {len(went)} went down and {len(back)} came back since the last report."
                       + (" The following CCTV devices are currently down. Please take necessary action to resolve the issues."
                          if down else " Nothing is down now."))]
        if down:
            parts.append(("table", "Down now (oldest first)", [(d, "DOWN", _since(d, "")) for d in down], "Down Since"))
        if went:
            parts.append(("table", "Went down since the last report", [(c, "DOWN", ist(c["at"])) for c in went], "Went Down At"))
        if back:
            parts.append(("table", "Came back since the last report",
                          [(c, "UP", f"{ist(c['at'])} (down {duration(c.get('hours'))})") for c in back], "Back Up At"))
        parts += extra
        if held:
            parts.append(("p", f"{held} urgent email(s) were held back because of the hourly limit; the details are above."))
        m.add(site, "daily", f"[CCTV] {site} daily report - {len(down)} down", parts)
    st["changes"], st["held"] = {}, {}
    st["digestLast"] = today
    # System email to the team: once a day, with the reports.
    issues = []
    if snap.get("sheetError"):
        issues.append(f"The CCTV sheet could not be re-read: {snap['sheetError']} (the copy from {ist(snap.get('sheetReadAt'))} is in use).")
    probs = snap.get("sheetProblems") or []
    if probs:
        issues.append(f"{len(probs)} sheet problem(s) (rows not monitored or email settings ignored):\n"
                      + "\n".join(f"- {p['tab']} row {p['row'] or '-'}: {p['issue']}" + (f" ({p['text']})" if p.get("text") else "")
                                  for p in probs[:50]))
    rec = snap.get("recording")
    rprobs = rec.get("problems") if isinstance(rec, dict) else None
    if rprobs:
        issues.append("Recording check:\n" + "\n".join(
            f"- {p.get('nvr') or '-'} ({p.get('tab') or '-'}): {p.get('issue')}" for p in rprobs[:50]))
    if issues:
        m.add("", "system", _system_subject(cfg, "Monitoring problems to fix"), [("p", x) for x in issues])


def on_failure(cfg, store, error, now=None, send=None):
    """Checks failed this round: tell the team once a day after an hour of failures (if some entity is Test/On
    at the last successful round)."""
    now = now or datetime.now(timezone.utc)
    st = store.read(*STATE_FILE, default=None) or {}
    st.setdefault("outbox", [])
    first = _utc(st.get("failingSince"))
    # A state file from before per-entity emails has the old global "mode" instead of anyActive.
    active = st["anyActive"] if "anyActive" in st else st.get("mode") in ("test", "on")
    if first is None:
        st["failingSince"] = _iso(now)
    elif now - first >= timedelta(hours=1) and st.get("failureMailDay") != now.astimezone(IST).strftime("%Y-%m-%d") \
            and active:
        m = Mailer(cfg, {"modes": {}, "sites": {}}, now, st, system_on=True)
        m.add("", "system", _system_subject(cfg, "Monitoring has stopped checking"), [
            ("p", f"The CCTV collector has failed every round since {ist(_iso(first))}:"), ("p", str(error)),
            ("p", "The dashboard shows old data until this is fixed. See "
                  + os.path.join(cfg["collector"]["data_dir"], "logs", "netmon-serve.log") + " on the collector host.")])
        st["outbox"] += m.messages
        st["failureMailDay"] = now.astimezone(IST).strftime("%Y-%m-%d")
    # Without a sheet copy it is not known whether an entity is still this server's (another one may be sending its
    # mail), nor what its Emails switch says: entity mail waits for the next good round, which sends or drops it.
    waiting = [x for x in st["outbox"] if x.get("site")]
    st["outbox"] = [x for x in st["outbox"] if not x.get("site")]
    _flush(cfg, st, now, send)
    st["outbox"] = waiting + st["outbox"]
    store.write(st, *STATE_FILE)


def clear_failure(store):
    st = store.read(*STATE_FILE, default=None)
    if st and st.get("failingSince"):
        st.pop("failingSince", None)
        store.write(st, *STATE_FILE)


# ---------------------------------------------------------------- sending

def build_message(cc, item):
    msg = EmailMessage()
    msg["From"] = formataddr((cc["mail_from_name"], cc["mail_from"]))
    msg["To"] = ", ".join(item["to"])
    if item["cc"]:
        msg["Cc"] = ", ".join(item["cc"])
    msg["Subject"] = _clean_subject(item["subject"])
    msg["Date"] = formatdate(localtime=False)
    msg["Message-ID"] = item["id"]
    msg["Auto-Submitted"] = "auto-generated"
    msg["X-Netmon-Kind"] = item["kind"]
    msg.set_content(item["body"])
    if item.get("html"):  # messages queued before the HTML layout have text only
        msg.add_alternative(item["html"], subtype="html")
    return msg


def smtp_sender(cfg):
    """send(list of EmailMessage) over one SMTP session. Password for cctv.smtp_username from Credential Manager."""
    cc = cfg["cctv"]

    def send(msgs):
        password = None
        if cc["smtp_username"]:
            from . import creds
            password = creds.get(cfg, "smtp")[1]
        with smtplib.SMTP(cc["smtp_host"], cc["smtp_port"], timeout=30) as s:
            s.ehlo()
            if cc["smtp_starttls"]:
                s.starttls(context=ssl.create_default_context())
                s.ehlo()
            if password:
                s.login(cc["smtp_username"], password)
            for msg in msgs:
                s.send_message(msg)
    return send


def _flush(cfg, st, now, send=None):
    cc = cfg["cctv"]
    pending = st.get("outbox", [])
    if pending:
        try:
            (send or smtp_sender(cfg))([build_message(cc, x) for x in pending])
            st["lastSentAt"] = _iso(now)
            st["sentLog"] = (st.get("sentLog", []) + [{"at": _iso(now), "kind": x["kind"], "site": x["site"]} for x in pending])[-500:]
            st["outbox"], st["lastError"] = [], None
        except Exception as exc:  # keep them for the next round
            st["lastError"] = f"{exc.__class__.__name__}: {exc}"[:300]
            log.warning("CCTV email send failed (%d waiting): %s", len(pending), st["lastError"])
    today = now.astimezone(IST).strftime("%Y-%m-%d")
    sent_today = sum(1 for e in st.get("sentLog", []) if _utc(e["at"]).astimezone(IST).strftime("%Y-%m-%d") == today)
    return {"lastSentAt": st.get("lastSentAt"), "sentToday": sent_today, "waiting": len(st.get("outbox", [])),
            "lastError": st.get("lastError")}
