"""CCTV recording check: pure rules that turn NVR file lists into camera and NVR verdicts.

No network access here. Files are dicts {"start", "end" (UTC-aware datetimes), "stream", "flags"}.
Recording hours are the parse_hours shape (IST); a midnight-crossing range belongs to its start day.
"""
from datetime import datetime, timedelta, timezone

from .cctv_mail import IST

TOUCH = timedelta(seconds=5)
TOUCH_WINDOWS = timedelta(minutes=5)
HEALTHY_DISK = ("success", "normal")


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
