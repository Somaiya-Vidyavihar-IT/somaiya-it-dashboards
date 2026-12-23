"""CCTV recording check: pure rules that turn NVR file lists into camera and NVR verdicts, and one recording
round (run_round) that logs into the NVRs read-only, applies the rules and joins NVR channels to the sheet.

Rules: no network access. Files are dicts {"start", "end" (UTC-aware datetimes), "stream", "flags"}.
Recording hours are the parse_hours shape (IST); a midnight-crossing range belongs to its start day.
"""
import hashlib
import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import nullcontext
from datetime import datetime, timedelta, timezone

from . import creds
from .cctv_mail import IST
from .cctv_hik import HikClient, NvrNotHikvision
from .cctv_sheet import behind_nvr, device_id
from .cctv_nvr import NvrClient, NvrError, NvrLoginRefused, NvrNotDahua, NvrTimeout, NvrUnreachable

log = logging.getLogger("netmon.cctv.recording")

TOUCH = timedelta(seconds=5)
TOUCH_WINDOWS = timedelta(minutes=5)
HEALTHY_DISK = ("success", "normal",       # Dahua
                "ok", "idle", "sleeping")  # Hikvision: idle = healthy disk not being written now (SIRAC hddb,
                                           # 14 Dec probe); sleeping = spun down

RESULT_FILE = "cctv-recording.json"
STATE_FILE = ("state", "cctv-recording.json")
NVR_BUDGET_S = 15 * 60                # per NVR, login to logout
TIMEOUTS_IN_A_ROW = 3                 # search timeouts in a row that end an NVR's round as partial
FILE_LIMIT = 5000                     # files per channel and window (hourly files: ~24 a day)
RANK = ("ok", "motion", "gaps", "not-recording", "no-hours", "not-checked")     # best first
JUDGED = ("ok", "motion", "gaps", "not-recording")
PROBLEM_STATUSES = ("unreachable", "login-refused", "paused", "partial", "stopped", "no-password")
STOP_TWO_REFUSALS = "two-login-refusals"
NO_CHANNELS = "NVR returned no channels (check %s rights)"
BRANDS = ("dahua", "hikvision")
NOT_THIS_BRAND = (NvrNotDahua, NvrNotHikvision)     # raised before any password is sent
SET_PASSWORD = {"dahua": "netmon set-password nvr", "hikvision": "netmon set-password hikvision"}
NO_HIK_PASSWORD = ("did not answer the Dahua login; if it is a Hikvision NVR, set hikvision_username under [cctv] "
                   "and run netmon set-password hikvision")


def _iso(dt):
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z") if dt else None


def _hm(text):
    h, m = str(text).split(":")
    return int(h), int(m)


def hour_windows(now, window_hours, hours):
    """UTC intervals of the last window_hours that lie inside the recording hours (whole window when hours is None)."""
    win_start = now - timedelta(hours=window_hours)
    if hours is None:
        return [(win_start, now)]
    sh, sm = _hm(hours["start"])
    eh, em = _hm(hours["end"])
    first = win_start.astimezone(IST).date() - timedelta(days=1)
    last = now.astimezone(IST).date()
    out = []
    day = first
    while day <= last:
        if day.weekday() in hours["days"]:
            s = datetime(day.year, day.month, day.day, sh, sm, tzinfo=IST)
            e = datetime(day.year, day.month, day.day, eh, em, tzinfo=IST)
            if e <= s:
                e += timedelta(days=1)
            s, e = max(s.astimezone(timezone.utc), win_start), min(e.astimezone(timezone.utc), now)
            if e > s:
                out.append((s, e))
        day += timedelta(days=1)
    merged = []
    for s, e in sorted(out):
        if merged and s - merged[-1][1] <= TOUCH_WINDOWS:   # 00:00-23:59 style hours: continuous
            merged[-1] = (merged[-1][0], max(merged[-1][1], e))
        else:
            merged.append((s, e))
    return merged


def _is_main(file):
    return str(file.get("stream") or "Main").strip().lower() == "main"


def judge_channel(files, now, cc, hours):
    windows = hour_windows(now, cc["recording_window_hours"], hours)
    main = [x for x in files if _is_main(x) and x.get("start") and x.get("end") and x["end"] > x["start"]]
    last_end = max((x["end"] for x in main), default=None)
    out = {"verdict": "no-hours", "coveragePct": 0.0, "longestGapMin": 0, "lastFileEnd": _iso(last_end), "files": len(main)}
    if not windows:
        return out
    gap = timedelta(minutes=cc["recording_gap_minutes"])
    total = sum((e - s).total_seconds() for s, e in windows)
    covered = 0.0
    longest = timedelta(0)
    touching = 0
    for ws, we in windows:
        clipped = sorted((max(x["start"], ws), min(x["end"], we)) for x in main
                         if min(x["end"], we) > max(x["start"], ws))
        touching += len(clipped)
        merged = []
        for s, e in clipped:
            if merged and s <= merged[-1][1] + TOUCH:
                merged[-1] = (merged[-1][0], max(merged[-1][1], e))
            else:
                merged.append((s, e))
        covered += sum((e - s).total_seconds() for s, e in merged)
        cursor = ws
        for s, e in merged:
            longest = max(longest, s - cursor)
            cursor = max(cursor, e)
        longest = max(longest, we - cursor)
    out["coveragePct"] = round(100.0 * covered / total, 1)
    out["longestGapMin"] = int(round(longest.total_seconds() / 60.0)) if longest > gap else 0
    if not touching:
        out["verdict"] = "not-recording"
    elif not any("Timing" in (x.get("flags") or []) for x in main
                 if any(min(x["end"], we) > max(x["start"], ws) for ws, we in windows)):
        out["verdict"] = "motion"
    elif longest > gap:
        out["verdict"] = "gaps"
    else:
        out["verdict"] = "ok"
    return out


def nvr_retention(channel_days):
    known = [d for d in channel_days if d is not None]
    return max(known) if known else None


def clock_offset_min(nvr_time, vm_time):
    return round((nvr_time - vm_time).total_seconds() / 60.0, 1)


def disk_ok(disks):
    if not disks:
        return None
    return all(str(d.get("state") or "").strip().lower() in HEALTHY_DISK for d in disks)


# ---------------------------------------------------------------- one recording round

def _sha(text):
    return hashlib.sha256(str(text).encode("utf-8")).hexdigest()


def _rank(verdict):
    return RANK.index(verdict) if verdict in RANK else len(RANK) - 1


def _stale_channel(listed, prev):
    """A channel not judged this round: its previous result (same camera IP), marked stale."""
    p = prev if prev and prev.get("ip") == listed.get("ip") else {}
    return {"channel": listed["channel"], "ip": listed.get("ip"), "name": listed.get("name") or p.get("name") or "",
            "verdict": p.get("verdict") or "not-checked", "coveragePct": p.get("coveragePct"),
            "longestGapMin": p.get("longestGapMin"), "lastFileEnd": p.get("lastFileEnd"),
            "retentionDays": p.get("retentionDays"), "checkedAt": p.get("checkedAt"),
            "triedAt": p.get("triedAt") or p.get("checkedAt"), "stale": True}


class _Gate:
    """Login gate of one NVR account (one per brand): refusals count per account, so a wrong Hikvision password
    never stops the Dahua NVRs, and the other way round."""

    def __init__(self, username, password):
        self.username = username
        self.pw_hash = _sha(password) if password else None     # in memory only, never written
        self.lock = threading.Lock()
        self.accepted, self.refusals, self.stopped = False, 0, False


def brand_hint(dev, prev):
    """The brand to try first: last round's, else the sheet model, else Dahua."""
    if prev.get("brand") in BRANDS:
        return prev["brand"]
    model = str(dev.get("model") or "").strip().lower()
    return "hikvision" if "hikvision" in model or model.startswith("ds-") else "dahua"


class _Round:
    """Shared state of one round. Worker threads touch only the login gates and `paused`, under self.lock."""

    def __init__(self, cfg, store, now, client_factory, paused, monotonic, hik_factory=None):
        self.cc = cc = cfg["cctv"]
        self.now, self.mono, self.t0 = now, monotonic, monotonic()
        self.today = now.astimezone(IST).date().isoformat()
        self.weekday = now.astimezone(IST).weekday()
        snap = store.read("cctv.json", default={}) or {}
        self.devices = [d for d in snap.get("devices") or [] if d.get("ip")]
        self.hours = (snap.get("emailConfig") or {}).get("recordingHours") or {}
        self.prev = store.read(RESULT_FILE, default={}) or {}
        self.state = store.read(*STATE_FILE, default={}) or {}
        self.cam_tab = {}                   # a shared camera's own (first) tab decides its recording hours
        for d in self.devices:
            if d.get("kind") == "camera" and not d.get("behindNvr"):
                self.cam_tab.setdefault(d["ip"], d.get("tab"))
        self.tab_nvrs = {}                  # tab -> IPs of the NVRs listed in it
        for d in self.devices:
            if d.get("kind") == "nvr":
                self.tab_nvrs.setdefault(d.get("tab"), set()).add(d["ip"])
        username, password = creds.get(cfg, "nvr")
        try:
            hik_user, hik_password = creds.get(cfg, "hikvision")
        except creds.CredentialError:       # no Hikvision account set up: Hikvision NVRs show "no-password"
            hik_user, hik_password = cc.get("hikvision_username") or "", None
        self.gates = {"dahua": _Gate(username, password), "hikvision": _Gate(hik_user, hik_password)}
        self.factories = {
            "dahua": client_factory or (lambda host: NvrClient(host, cc["nvr_port"], self.user_of(host), password,
                                                               cc["nvr_timeout_s"], cc["nvr_search_timeout_s"],
                                                               old_login=host in cc["nvr_old_login"])),
            "hikvision": hik_factory or (
                (lambda host: HikClient(host, cc["nvr_port"], hik_user, hik_password, cc["nvr_timeout_s"],
                                        cc["nvr_search_timeout_s"], times=cc["hikvision_times"]))
                if hik_password else None)}
        self.paused = paused
        due_time = now.astimezone(IST).strftime("%H:%M") >= cc["retention_time"]
        self.retention_day = due_time and self.state.get("retentionLast") != self.today
        self.retention_done = {ip: d for ip, d in (self.state.get("retentionDone") or {}).items() if d == self.today}
        # NVR ip -> {"<channel>": {"day", "days", "plus"}}: channel retention found today, so a big NVR goes on
        # where the previous round stopped
        self.retention_channels = {
            ip: {k: v for k, v in chs.items() if isinstance(v, dict) and v.get("day") == self.today}
            for ip, chs in (self.state.get("retentionChannels") or {}).items() if isinstance(chs, dict)}
        self.lock = threading.Lock()
        self.retention_missing = set()      # NVRs whose retention was due but is not finished after this round
        self.listed = {}                    # NVR ip -> camera IPs of its usable channels, when listed this round

    def user_of(self, ip, brand="dahua"):
        """The account used on this NVR. The password is the same for every Dahua NVR, so they share one login gate."""
        if brand == "hikvision":
            return self.gates["hikvision"].username
        return self.cc["nvr_users"].get(ip, self.gates["dahua"].username)

    def retention_due(self, ip):
        """Retention runs once per IST day per NVR, from the first round after retention_time until it is finished
        (all channels searched, or one channel holds 30+ d)."""
        return self.retention_day and self.retention_done.get(ip) != self.today

    def stamp(self):
        return _iso(self.now + timedelta(seconds=self.mono() - self.t0))

    @property
    def stopped(self):
        return any(g.stopped for g in self.gates.values())

    def paused_here(self, ip):
        """Paused with a password that is still the stored one (of either account)."""
        return self.paused.get(ip) in {g.pw_hash for g in self.gates.values() if g.pw_hash}

    # ------------------------------------------------------------ login gate
    def login(self, ip, first="dahua"):
        """(client, None, brand) after an accepted login, else (None, (status, error), brand or None).

        Tries the likely brand first; a device that is not that brand says so before any password is sent, and
        the other brand is tried."""
        seen = []
        for brand in (first,) + tuple(b for b in BRANDS if b != first):
            client, fail, other = self._login_as(brand, ip)
            if other is None:
                return client, fail, brand
            seen.append(other)
        if self.factories["hikvision"] is None:
            return None, ("no-password", NO_HIK_PASSWORD), None
        return None, ("unreachable", "no Dahua or Hikvision login answered (%s)" % "; ".join(seen)), None

    def _login_as(self, brand, ip):
        """(client, fail, None), or (None, None, reason) when the device is not this brand.

        Until some NVR accepts a login with an account in this round, logins with it happen one at a time, so a
        wrong stored password reaches at most two NVRs before that account stops, whatever the number of workers."""
        gate, factory = self.gates[brand], self.factories[brand]
        if factory is None:                 # no Hikvision account: try the other brand, then say what is missing
            return None, None, "no Hikvision password stored"
        with nullcontext() if gate.accepted else gate.lock:
            if gate.stopped:
                return None, ("stopped", "not checked: the round stopped after two NVRs refused the login"), None
            try:
                client = factory(ip)
                client.login()
            except NOT_THIS_BRAND as e:
                return None, None, str(e)
            except NvrLoginRefused as e:
                with self.lock:
                    self.paused[ip] = gate.pw_hash
                    if e.password_sent:
                        gate.refusals += 1
                        if gate.refusals >= 2 and not gate.accepted:
                            gate.stopped = True
                return None, ("login-refused", str(e)), None
            except Exception as e:      # noqa: BLE001 - NvrUnreachable, odd answer, anything else: not a refusal
                return None, ("unreachable", str(e) or type(e).__name__), None
            with self.lock:
                gate.accepted = True
                self.paused.pop(ip, None)
            return client, None, None

    # ------------------------------------------------------------ one NVR
    def check_nvr(self, dev):
        ip = dev["ip"]
        prev = (self.prev.get("nvrs") or {}).get(ip) or {}
        out = {"ip": ip, "tab": dev.get("tab"), "name": dev.get("name") or ip, "brand": prev.get("brand"),
               "status": None, "error": None,
               "checkedAt": None, "model": prev.get("model"), "firmware": prev.get("firmware"), "clockOffsetMin": None,
               "disks": [], "disksOk": None, "retentionDays": prev.get("retentionDays"),
               "retentionPlus": bool(prev.get("retentionPlus")), "retentionAt": prev.get("retentionAt"), "channels": []}
        if self.retention_due(ip):          # until this NVR finishes retention today, the day is not done
            with self.lock:                 # (a round where it was down or refused must not end the day)
                self.retention_missing.add(ip)
        if dev.get("status") == "down":
            out.update(status="ping-down", error="NVR did not answer ping this round; no login")
            return out
        with self.lock:
            if self.paused_here(ip):
                out.update(status="paused", error="login refused earlier; paused until the NVR password changes "
                                                    "or netmon-api restarts")
                return out
            self.paused.pop(ip, None)       # paused with another password: the password changed, try again
        client, fail, brand = self.login(ip, brand_hint(dev, prev))
        if brand:
            out["brand"] = brand
        if fail:
            out.update(status=fail[0], error=fail[1])
            return out
        try:
            self._read_nvr(client, out, prev)
        except Exception as e:      # noqa: BLE001 - a bug or odd answer must not end the round or skip logout
            log.exception("recording check of %s failed", ip)
            out.update(status="partial", error="check failed: %s" % (str(e) or type(e).__name__))
            if self.retention_due(ip):
                with self.lock:
                    self.retention_missing.add(ip)
            done = {c["channel"] for c in out["channels"]}
            out["channels"] += [_stale_channel(c, c) for c in prev.get("channels") or [] if c.get("channel") not in done]
        finally:
            client.logout()
        return out

    def _read_nvr(self, client, out, prev):
        started = self.mono()
        out["checkedAt"] = self.stamp()
        due = self.retention_due(out["ip"])
        prev_ch = {c.get("channel"): c for c in prev.get("channels") or []}
        try:
            info = client.device()
            out["model"], out["firmware"] = info.get("model"), info.get("firmware")
            try:
                out["clockOffsetMin"] = clock_offset_min(client.clock(),
                                                         self.now + timedelta(seconds=self.mono() - self.t0))
            except NvrError as e:
                if type(e) is not NvrError:     # timeout / unreachable: the session is in trouble
                    raise
                log.info("%s: %s", out["ip"], e)
            out["disks"] = client.disks()
            out["disksOk"] = disk_ok(out["disks"])
            listed = client.channels()
        except NvrError as e:
            out.update(status="partial", error=str(e),
                       channels=[_stale_channel(c, c) for c in prev.get("channels") or []])
            return
        listed = [c for c in listed if c.get("enabled") and c.get("ip")]
        if not listed:                      # never "ok" with zero usable channels
            out.update(status="partial", error=NO_CHANNELS % self.user_of(out["ip"], out["brand"]))
            with self.lock:                 # nothing to search there: it does not hold the retention day open
                self.retention_missing.discard(out["ip"])
            return
        with self.lock:
            self.listed[out["ip"]] = [c["ip"] for c in listed]
        run = {"timeouts": 0, "missed": 0, "stop": None}

        def may_search(done):
            if run["stop"] is None and self.mono() - started > NVR_BUDGET_S:
                run["stop"] = "the 15-minute time budget ran out after %d of %d channels" % (done, len(listed))
            return run["stop"] is None

        before = {c["channel"]: _stale_channel(c, prev_ch.get(c["channel"])) for c in listed}    # previous results
        # 1. the recording searches of every channel, the longest untried first: a slow NVR whose channels do not all
        # fit in the time budget goes on where it stopped. A failed search counts as tried, so it cannot hold up the rest.
        for i, c in enumerate(sorted(listed, key=lambda c: before[c["channel"]]["triedAt"] or "")):
            old = before[c["channel"]]
            if not may_search(i):
                out["channels"].append(old)
                continue
            res = self._search(run, c, lambda: self._judge(client, c, out["tab"]))
            if res is None:
                out["channels"].append(dict(old, triedAt=self.stamp()))
                continue
            at = self.stamp()
            out["channels"].append({"channel": c["channel"], "ip": c["ip"], "name": c.get("name") or "",
                                    "verdict": res["verdict"], "coveragePct": res["coveragePct"],
                                    "longestGapMin": res["longestGapMin"], "lastFileEnd": res["lastFileEnd"],
                                    "live": self._live(res["lastFileEnd"], c, out),
                                    "retentionDays": old["retentionDays"], "checkedAt": at, "triedAt": at, "stale": False})
        place = {c["channel"]: i for i, c in enumerate(listed)}
        out["channels"].sort(key=lambda c: place[c["channel"]])        # listed in the NVR's own order
        if due:                                 # 2. retention, with what is left of the budget
            if run["stop"] is None:
                self._retention_pass(client, out, listed, started)
            if self.retention_done.get(out["ip"]) != self.today:
                with self.lock:
                    self.retention_missing.add(out["ip"])   # retention not finished: this NVR goes on next round
        if run["stop"] or run["missed"]:
            out.update(status="partial", error=run["stop"] or (
                "%d recording search(es) failed or timed out; last error: %s" % (run["missed"], run["lastError"])
                if run.get("lastError") else "%d recording search(es) timed out" % run["missed"]))
            return
        out["status"] = "ok"

    def _retention_pass(self, client, out, listed, started):
        """Retention searches for the channels not yet searched today, until the time budget runs out, the session
        is in trouble, or one channel holds 30+ d (NVR retention = longest channel, so it is then known). A search
        left over is done in the next round; it never makes the NVR partial."""
        ip = out["ip"]
        with self.lock:
            found = self.retention_channels.setdefault(ip, {})     # only this NVR's thread touches its dict
        keys = [str(c["channel"]) for c in listed]
        run = {"timeouts": 0, "missed": 0, "stop": None}
        for c, key in zip(listed, keys):
            if any(found[k].get("plus") for k in keys if k in found):
                break
            if key in found:
                continue
            if self.mono() - started > NVR_BUDGET_S:
                log.info("%s: retention search continues next round (time budget used)", ip)
                break
            got = self._search(run, c, lambda: self._retention(client, c))
            if run["stop"]:
                log.info("%s: retention search stopped (%s); continues next round", ip, run["stop"])
                break
            if got is not None:
                found[key] = {"day": self.today, "days": got[0], "plus": bool(got[1])}
        mine = [found[k] for k in keys if k in found]
        for e in out["channels"]:
            if str(e["channel"]) in found:
                e["retentionDays"] = found[str(e["channel"])].get("days")
        if len(mine) == len(keys) or any(v.get("plus") for v in mine):
            days = nvr_retention([v.get("days") for v in mine])
            out.update(retentionDays=days, retentionAt=out["checkedAt"],
                       retentionPlus=any(v.get("plus") for v in mine if v.get("days") is not None and v.get("days") == days))
            with self.lock:
                self.retention_done[ip] = self.today
                self.retention_missing.discard(ip)

    def _search(self, run, c, fn):
        """Run one NVR search; None when it failed (and the NVR's round may now be stopped)."""
        try:
            got = fn()
        except NvrTimeout:
            kind = "timeout"
        except NvrUnreachable as e:             # the session itself is gone: no point trying more channels
            run["stop"] = "channel %s: %s" % (c["channel"], e)
            return None
        except NvrError as e:                   # one channel's search failed; the session is still fine
            kind = "channel %s: %s" % (c["channel"], e)
            run["lastError"] = kind
        else:
            run["timeouts"], run["kinds"] = 0, set()
            return got
        run["timeouts"] += 1                    # failures (timeouts or errors) in a row
        run["missed"] += 1
        run["kinds"] = run.get("kinds", set()) | {"timeout" if kind == "timeout" else "error"}
        if run["timeouts"] >= TIMEOUTS_IN_A_ROW:
            what = "timed out" if run["kinds"] == {"timeout"} else "failed or timed out"
            run["stop"] = "%d recording searches in a row %s (last: channel %s)" % (run["timeouts"], what, c["channel"])
        return None

    def _hours(self, c, nvr_tab):
        return self.hours.get(self.cam_tab.get(c["ip"], nvr_tab))

    def _live(self, last_end, c, out):
        """Is this channel recording now? None when it need not be (outside the recording hours). "Now" is the NVR's
        own clock, which may be slow; a camera recording now has a file that ends about now."""
        windows = hour_windows(self.now, self.cc["recording_window_hours"], self._hours(c, out["tab"]))
        if not windows or windows[-1][1] < self.now:
            return None
        if not last_end:
            return False
        nvr_now = min(self.now, self.now + timedelta(minutes=out["clockOffsetMin"] or 0))
        age = nvr_now - datetime.fromisoformat(last_end.replace("Z", "+00:00"))
        return age <= timedelta(minutes=self.cc["recording_gap_minutes"])

    def _judge(self, client, c, nvr_tab):
        hours = self._hours(c, nvr_tab)
        windows = hour_windows(self.now, self.cc["recording_window_hours"], hours)
        files = client.find_files(c["channel"], windows[0][0], self.now, FILE_LIMIT) if windows else []
        if len(files) >= FILE_LIMIT:
            log.warning("channel %s: %d files or more in the window; newer files may be missing", c["channel"],
                        FILE_LIMIT)
        return judge_channel(files, self.now, self.cc, hours)

    def _retention(self, client, c):
        days = self.cc["retention_search_days"]
        files = client.find_files(c["channel"], self.now - timedelta(days=days), self.now, 1)
        if not files:
            return None, False
        age = (self.now - files[0]["start"]).total_seconds() / 86400.0
        return round(min(age, days), 1), age >= days - 1 / 24.0    # oldest file at the search start: "30+ d"

    # ------------------------------------------------------------ join and state
    def places_of(self, d, places):
        """[(nvr, channel)] of a sheet camera; for one on an NVR's own port only its entity's NVRs count."""
        here = places.get(d["ip"]) or []
        if not d.get("behindNvr"):
            return here
        return [p for p in here if p[0]["ip"] in self.tab_nvrs.get(d.get("tab"), ())]

    def port_status(self, d, here, checked):
        """{"status", "text"} of a camera on an NVR's own port. Down only when its NVR lists it and is not recording it."""
        nvrs = sorted({n["ip"] for n, _ in here})
        fresh = [(n, ch) for n, ch in here if not ch.get("stale")]
        status = "unknown"
        if len(nvrs) > 1:
            text = "address used on more than one NVR of this entity (%s)" % ", ".join(nvrs)
        elif here and not fresh:
            text = "could not be checked on NVR %s this round" % nvrs[0]
        elif not here:
            missed = sorted(ip for ip in self.tab_nvrs.get(d.get("tab"), ()) if checked[ip]["status"] != "ok")
            text = "NVR %s could not be checked" % ", ".join(missed) if missed else "not found on any NVR of this entity"
        else:
            live = [ch.get("live") for _, ch in fresh]
            where = "NVR %s channel %s" % (nvrs[0], fresh[0][1]["channel"])
            if any(live):
                status, text = "up", "recording now on %s" % where
            elif None in live:
                text = "outside its recording hours on %s" % where
            else:
                status, text = "down", "on %s, but not recording now" % where
        return {"status": status, "text": text}

    def cameras(self, places, checked):
        cams = {}
        prev_cams = self.prev.get("cameras") or {}
        old = self.state.get("cameras") or {}
        states = {}
        now_iso = _iso(self.now)
        for d in self.devices:
            if d.get("kind") != "camera":
                continue
            ip = device_id(d)
            if ip in cams:                  # a shared camera's second listing: judged once, by its own (first) tab
                continue
            st = dict(old.get(ip) or {})
            here = self.places_of(d, places)
            fresh = [p for p in here if not p[1].get("stale")]
            stale = bool(here) and not fresh
            if here:
                n, ch = min(fresh or here, key=lambda p: _rank(p[1]["verdict"]))
                cam = {"verdict": ch["verdict"], "nvr": n["ip"], "nvrName": n["name"], "channel": ch["channel"],
                       "places": [[x["ip"], y["channel"]] for x, y in here], "coveragePct": ch.get("coveragePct"),
                       "longestGapMin": ch.get("longestGapMin")}
            else:
                cam = {"verdict": "not-checked", "nvr": None, "nvrName": None, "channel": None, "places": [],
                       "coveragePct": None, "longestGapMin": None}
            v = cam["verdict"]
            if v == "no-hours" and st.get("verdict") in JUDGED:     # nothing to judge now: keep the last verdict
                pc = prev_cams.get(ip) or {}
                cam.update(verdict=st["verdict"], coveragePct=pc.get("coveragePct"),
                           longestGapMin=pc.get("longestGapMin"))
            elif v in JUDGED and not stale:
                hours = self.hours.get(d.get("tab"))
                counts = hours is None or self.weekday in hours["days"]    # a day with recording hours
                st = _fault_state(st, v, now_iso, self.today, counts)
            if d.get("status") == "down":   # ping-down: reported only as down; the fault count restarts once it is up
                st.update(since=None, faultDays=0, lastFaultDay=None)
            cam.update(since=st.get("since"), faultDays=int(st.get("faultDays") or 0), stale=stale)
            if d.get("behindNvr"):
                cam["port"] = self.port_status(d, here, checked)
            cams[ip] = cam
            if st:
                states[ip] = st
        return cams, states


def _fault_state(st, verdict, now_iso, today, counts=True):
    """since = first round that saw the current fault verdict; faultDays +1 once per IST date while not recording,
    only on dates with recording hours (counts)."""
    st = dict(st)
    if verdict == "not-recording":
        if st.get("verdict") != verdict or not st.get("since"):
            st["since"] = now_iso
        if counts and st.get("lastFaultDay") != today:
            st["faultDays"] = int(st.get("faultDays") or 0) + 1
            st["lastFaultDay"] = today
    else:
        st["faultDays"], st["lastFaultDay"] = 0, None
        if verdict != "gaps":
            st["since"] = None
        elif st.get("verdict") != verdict or not st.get("since"):
            st["since"] = now_iso
    st["verdict"] = verdict
    return st


def _issue(n, username):
    name = n["name"]
    brand = n.get("brand") if n.get("brand") in BRANDS else "dahua"
    todo = ("check %s on this NVR, then run %s (or restart netmon-api if the password did not change)"
            % (username, SET_PASSWORD[brand]))
    return {"unreachable": "%s: could not be checked for recordings (%s)" % (name, n["error"]),
            "no-password": "%s: not checked - %s" % (name, n["error"]),
            "login-refused": "%s: login refused (%s) \u2014 %s" % (name, n["error"], todo),
            "paused": "%s: recording check paused after a refused login \u2014 %s" % (name, todo),
            "partial": "%s: recording check incomplete (%s); unchecked channels keep their last result"
                       % (name, n["error"]),
            "stopped": "%s: not checked - the round stopped after two NVRs refused the login "
                       "(the stored NVR password is probably wrong)" % name}[n["status"]]


def run_round(cfg, store, now, client_factory=None, paused=None, monotonic=time.monotonic, hik_factory=None,
              progress=None):
    """One recording round over the NVRs in cctv.json; writes RESULT_FILE and STATE_FILE and returns the result.

    client_factory(host) -> NvrClient and hik_factory(host) -> HikClient (default: from config and the stored
    passwords; no Hikvision password = Hikvision NVRs are not checked). paused maps NVR ip -> sha256 of the
    password it refused; it is updated in place and never written to disk. progress(done, total) counts NVRs."""
    r = _Round(cfg, store, now, client_factory, {} if paused is None else paused, monotonic, hik_factory)
    nvr_devs = [d for d in r.devices if d.get("kind") == "nvr"]
    first = {}                                  # an NVR listed in two tabs is checked once, as listed first
    for d in nvr_devs:
        first.setdefault(d["ip"], d)
    progress = progress or (lambda done, total: None)
    with ThreadPoolExecutor(max_workers=r.cc["recording_workers"]) as pool:
        jobs = {ip: pool.submit(r.check_nvr, d) for ip, d in first.items()}
        progress(0, len(jobs))
        for done, _ in enumerate(as_completed(jobs.values()), 1):
            progress(done, len(jobs))
        checked = {ip: j.result() for ip, j in jobs.items()}
    # one entry per listing, in sheet order: each tab reports its NVR
    nvrs = [dict(checked[d["ip"]], tab=d.get("tab"), name=d.get("name") or d["ip"]) for d in nvr_devs]

    places = {}
    for n in checked.values():
        for ch in n["channels"]:
            places.setdefault(ch["ip"], []).append((n, ch))
    cameras, cam_states = r.cameras(places, checked)

    by_tab = {}
    for n in nvrs:
        by_tab.setdefault(n["tab"], []).append(n["status"])
    entity_ok = {tab for tab, statuses in by_tab.items() if all(s == "ok" for s in statuses)}
    sheet_ips = {d["ip"] for d in r.devices if not d.get("behindNvr")}
    port_ips = {(d.get("tab"), d["ip"]) for d in r.devices if d.get("behindNvr")}
    nvr_ips = {n["ip"] for n in nvrs}
    known = {ip: cams for ip, cams in (r.state.get("nvrChannels") or {}).items() if ip in nvr_ips}
    known.update(r.listed)                  # last known camera IPs per NVR, however long it has been unchecked
    last_seen = {cam for n in nvrs if n["status"] != "ok" for cam in known.get(n["ip"], [])}
    not_on_nvr = [{"tab": d.get("tab"), "ip": d["ip"], "name": d.get("name"), "row": d.get("row")}
                  for d in r.devices if d.get("kind") == "camera" and d.get("tab") in entity_ok
                  and not r.places_of(d, places) and (d.get("behindNvr") or d["ip"] not in last_seen)]
    not_in_sheet = [{"tab": n["tab"], "nvr": n["ip"], "nvrName": n["name"], "channel": ch["channel"],
                     "name": ch["name"], "ip": ch["ip"]}
                    for n in nvrs if n["tab"] in entity_ok for ch in n["channels"]
                    if ch["ip"] not in sheet_ips and (n["tab"], ch["ip"]) not in port_ips]
    names = {}
    for d in r.devices:
        if d.get("kind") == "camera" and not d.get("behindNvr"):
            names.setdefault(d["ip"], d)
    # A camera listed in its own tab and a shared (security) tab may record on one NVR of each (Amey, 2026-12-18).
    expected = {ip: 1 + len(d.get("sharedWith") or []) for ip, d in names.items()}
    one_camera = []                         # an address on an NVR's own ports is another camera on every NVR
    for ip, here in places.items():
        if behind_nvr(ip, r.cc):
            by_nvr = {}
            for n, ch in here:
                by_nvr.setdefault(n["ip"], []).append((n, ch))
            one_camera += [(ip, x) for x in by_nvr.values()]
        else:
            one_camera.append((ip, here))
    twice = [{"tab": (names.get(ip) or here[0][0]).get("tab"),
              "ip": ip, "name": (names[ip].get("name") if ip in names else here[0][1].get("name")),
              "places": [[n["ip"], ch["channel"]] for n, ch in here]}
             for ip, here in one_camera if len(here) > 1
             and not (len(here) <= expected.get(ip, 1) and len({n["ip"] for n, _ in here}) == len(here))]
    problems = [{"tab": n["tab"], "nvr": n["ip"], "issue": _issue(n, r.user_of(n["ip"], n.get("brand")))}
                for n in nvrs if n["status"] in PROBLEM_STATUSES]

    seconds = round(r.mono() - r.t0, 1)
    result = {"schema": 1, "generatedAt": _iso(now), "seconds": seconds,
              "stopped": STOP_TWO_REFUSALS if r.stopped else None, "nvrs": checked,
              "cameras": cameras, "notOnNvr": not_on_nvr, "notInSheet": not_in_sheet, "recordedTwice": twice,
              "problems": problems}
    state = dict(r.state, cameras=cam_states, nvrChannels=known,
                 retentionDone={ip: d for ip, d in r.retention_done.items() if ip in nvr_ips},
                 retentionChannels={ip: chs for ip, chs in r.retention_channels.items() if ip in nvr_ips and chs})
    if r.retention_day and not r.retention_missing:      # every NVR that listed channels has finished retention today
        state["retentionLast"] = r.today
    store.write(result, RESULT_FILE)
    store.write(state, *STATE_FILE)
    count = lambda s: sum(1 for n in checked.values() if n["status"] == s)
    store.audit("cctv-recording nvrs=%d ok=%d refused=%d seconds=%s"
                % (len(checked), count("ok"), count("login-refused"), seconds))
    for p in problems:
        log.warning("cctv recording: %s", p["issue"])
    return result
