"""CCTV recording check service: the hourly background thread and the merge of its result into cctv.json."""
import logging
import threading
from datetime import datetime, timedelta, timezone

from . import creds
from .cctv_mail import IST
from .cctv_recording import RESULT_FILE, run_round
from .cctv_sheet import device_id

log = logging.getLogger("netmon.cctv.recording")

STATUS_FILE = "cctv-recording-status.json"
NO_PASSWORD = "NVR password not stored: run netmon set-password nvr"
STALE_ROUNDS = 3                      # a result older than this many rounds is not judged from


def _utc(text):
    try:
        dt = datetime.fromisoformat(str(text).replace("Z", "+00:00")) if text else None
    except ValueError:
        return None
    return dt if dt is None or dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _stale_issue(generated):
    since = "it started" if generated is None else generated.astimezone(IST).strftime("%d %b %H:%M IST")
    return "The recording check has not finished since %s" % since


def _is_stale(generated, cc, now):
    return generated is None or now - generated > timedelta(minutes=STALE_ROUNDS * cc["recording_minutes"])


def port_statuses(devices, store, cc, now, down_ips):
    """{device id: {"status": up/down/unknown, "text"}} of the cameras on an NVR's own ports, as their NVR told the last
    recording round. Unknown, never down, when the NVR could not say."""
    cams = [d for d in devices if d["behindNvr"]]
    if not cams:
        return {}
    rec = store.read(RESULT_FILE, default={}) or {}
    generated = _utc(rec.get("generatedAt"))
    out = {}
    for d in cams:
        c = (rec.get("cameras") or {}).get(device_id(d)) or {}
        if not cc.get("recording_check"):
            text = "the server cannot ping this address, and the recording check is off"
        elif _is_stale(generated, cc, now):
            text = "the server cannot ping this address, and the NVR check has no recent result"
        elif not c.get("port"):
            text = "not checked on its NVR yet"
        elif c.get("nvr") in down_ips:
            text = "its NVR %s is down" % c["nvr"]
        else:
            out[device_id(d)] = c["port"]
            continue
        out[device_id(d)] = {"status": "unknown", "text": text}
    return out


def merge_recording(snap, rec, cc, now, status=None):
    """Add the recording check to the dashboard snapshot, in place. status = RecordingPoller's last attempt."""
    if not cc.get("recording_check"):
        snap["recording"] = {"enabled": False}
        return
    generated = _utc(rec.get("generatedAt")) if isinstance(rec, dict) else None
    stale = _is_stale(generated, cc, now)
    rec = rec if isinstance(rec, dict) and not stale else {}
    cams, nvrs = rec.get("cameras") or {}, rec.get("nvrs") or {}
    counts = {"notRecording": 0, "gaps": 0, "nvrsShortRetention": 0, "nvrsProblem": 0}
    counted = set()                         # a shared camera (listed in two tabs) is counted once
    for d in snap["devices"]:
        if d.get("kind") == "camera":
            uid = device_id(d)
            c = cams.get(uid)
            d["recording"] = dict(c) if c else {"verdict": "not-checked"}
            if c and c.get("nvr"):
                d["nvr"] = "%s (%s)" % (c.get("nvrName") or c["nvr"], c["nvr"])
                d["nvrChannel"] = c.get("channel")
            if d.get("status") != "down" and uid not in counted:   # a ping-down camera is reported only as down
                counted.add(uid)
                counts["notRecording"] += d["recording"]["verdict"] == "not-recording"
                counts["gaps"] += d["recording"]["verdict"] == "gaps"
        elif d.get("kind") == "nvr":
            n = nvrs.get(d["ip"])
            days = (n or {}).get("retentionDays")
            offset = (n or {}).get("clockOffsetMin")
            check = {"status": n["status"] if n else "stale" if stale else "not-checked",
                     "error": n.get("error") if n else None, "checkedAt": (n or {}).get("checkedAt"),
                     "retentionDays": days, "retentionPlus": bool((n or {}).get("retentionPlus")),
                     "disksOk": (n or {}).get("disksOk"), "clockOffsetMin": offset}
            check["shortRetention"] = days is not None and days < cc["retention_min_days"] and not check["retentionPlus"]
            check["clockOff"] = offset is not None and abs(offset) > cc["clock_tolerance_minutes"]
            d["recordingCheck"] = check
            counts["nvrsShortRetention"] += check["shortRetention"]
            counts["nvrsProblem"] += check["status"] != "ok"
    problems = [dict(p) for p in rec.get("problems") or []]
    if stale:
        problems.insert(0, {"tab": "", "nvr": "", "issue": _stale_issue(generated)})
    if status and status.get("ok") is False and status.get("error"):
        problems.append({"tab": "", "nvr": "", "issue": status["error"]})
    nvr_status = {}                        # NVR check status -> count, for the Connection tab
    for n in nvrs.values():
        if isinstance(n, dict) and n.get("status"):
            nvr_status[n["status"]] = nvr_status.get(n["status"], 0) + 1
    snap["recording"] = {"enabled": True, "retentionMinDays": cc["retention_min_days"], "generatedAt": rec.get("generatedAt") if rec else None, "stale": stale,
                         "seconds": rec.get("seconds"), "nvrStatus": nvr_status,
                         "notOnNvr": rec.get("notOnNvr") or [], "notInSheet": rec.get("notInSheet") or [],
                         "recordedTwice": rec.get("recordedTwice") or [], "problems": problems}
    snap.setdefault("summary", {})["recording"] = counts


class RecordingPoller:
    """Runs the recording check every recording_minutes inside the API process (first round a minute after start),
    and at once when someone presses Check recordings now. publish() then puts the results in cctv.json."""

    def __init__(self, cfg, store, round=run_round, first_delay_s=60, interval_s=None, publish=None):
        self.cfg, self.store, self.round, self.publish = cfg, store, round, publish
        self.first_delay_s = first_delay_s
        self.interval_s = cfg["cctv"]["recording_minutes"] * 60 if interval_s is None else interval_s
        self.paused = {}                  # NVR ip -> sha256 of the password it refused; lives only in memory
        self.wake, self.lock = threading.Event(), threading.Lock()
        self.busy, self.by, self.started, self.step, self.error = False, "", None, None, None

    def request(self, by):
        """Ask for a round now. False when one is running or already asked for. A refused NVR stays paused."""
        with self.lock:
            if self.busy or self.wake.is_set():
                return False
            self.by = by
            self.wake.set()
        return True

    def running(self):
        with self.lock:
            return self.busy or self.wake.is_set()

    def state(self):
        """For the page: running until the results are in cctv.json, who asked ("" = timed), how far it is, and the last
        finished round's error."""
        with self.lock:
            return {"running": self.busy or self.wake.is_set(), "startedAt": self.started, "by": self.by,
                    "progress": dict(self.step) if self.step else None, "error": self.error}

    def _progress(self, done, total, step="nvrs"):
        with self.lock:
            self.step = {"step": step, "done": done, "total": total}

    def run_one(self):
        now = datetime.now(timezone.utc)
        with self.lock:
            self.busy, self.started = True, now.isoformat(timespec="seconds").replace("+00:00", "Z")
            self.wake.clear()
        try:
            self._round(now)
            if self.publish:
                self._progress(0, 0, "publishing")
                try:
                    self.publish()
                except Exception:  # noqa: BLE001 - the next ping round shows the results anyway
                    log.exception("cctv recording results could not be published")
        finally:
            with self.lock:
                self.busy, self.by, self.step = False, "", None

    def _round(self, now):
        ok, error = True, None
        try:
            self.round(self.cfg, self.store, now, paused=self.paused, progress=self._progress)
        except creds.CredentialError:
            ok, error = False, NO_PASSWORD
            log.warning("cctv recording: %s", NO_PASSWORD)
        except Exception as exc:  # noqa: BLE001 - a failed round must never end the thread
            ok, error = False, ("%s: %s" % (exc.__class__.__name__, exc))[:300]
            log.exception("cctv recording round failed")
        with self.lock:
            self.error = error
        try:
            self.store.write({"at": now.isoformat(timespec="seconds").replace("+00:00", "Z"), "ok": ok, "error": error},
                             STATUS_FILE)
        except Exception:  # noqa: BLE001
            log.exception("cctv recording status could not be written")

    def loop(self, stop=None):
        stop = stop or threading.Event()
        self.wake.wait(self.first_delay_s)
        while not stop.is_set():
            self.run_one()
            if not stop.is_set():
                self.wake.wait(self.interval_s)

    def start(self):
        threading.Thread(target=self.loop, name="cctv-recording", daemon=True).start()
