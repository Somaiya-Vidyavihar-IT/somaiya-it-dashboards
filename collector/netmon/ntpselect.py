"""Which switches `netmon ntp-set` covers, from the last full run's latest.json. No SSH, no files.

Access switches only: the network team does the core and distribution switches by hand. A switch counts until
the main NTP server ([ntp] servers, the first one) is set on it, also when it is synced to another server.
"""
import re

# 1.x firmware of an SG300 names only its port count ("28-Port").
FAMILIES = {"SG300": "SG300", "28": "SG300", "52": "SG300", "SG350": "SG350", "SG350X": "SG350X", "SG500X": "SG500X",
            "CBS350": "CBS350", "C1300": "C1300", "C1000": "C1000", "C9200L": "C9200L"}


def switch_type(model, version):
    """Model family and firmware, e.g. "CBS350 3.5": what one pilot switch stands for. None = not supported."""
    family = FAMILIES.get((model or "").split("-")[0].strip().upper())
    release = re.match(r"\d+\.\d+", version or "")
    return f"{family} {release.group()}" if family and release else None


def why_not(device, ntp):
    """"" when the switch is in scope, else the reason in plain words."""
    if device.get("status") != "ok":
        return "The dashboard could not log in at the last read"
    if device.get("role") != "access":
        return f"Not an access switch ({device.get('role') or 'unknown'})"
    institute = device.get("institute") or ""
    if institute.lower() in {w.lower() for w in ntp["wait_institutes"]}:
        return f"{institute} is on the wait list"
    if not switch_type(device.get("model"), device.get("version")):
        return f"Model or firmware not supported: {device.get('model') or '?'} {device.get('version') or '?'}"
    clock = device.get("clock")
    if not clock:
        return "The last read has no NTP data"
    if clock["ntp"] == "unknown":
        return "The NTP state could not be read"
    main = ntp["servers"][0]
    return f"{main} is already set" if main in [s["host"] for s in clock["servers"]] else ""


def _ips(device):
    return [device.get("ip"), *(device.get("ips") or [])]


def select(devices, ntp, *, every=False, institutes=(), ips=(), pilot=False):
    """(switches in scope, [(switch, reason)] for those named with ips that are not). Keeps the order of devices.

    pilot: one switch per type, the one whose clock is least wrong."""
    if ips:
        left, wanted = [], []
        for ip in ips:
            device = next((d for d in devices if ip in _ips(d)), None)
            why = why_not(device, ntp) if device else "Not a switch on the dashboard"
            if why:
                left.append((device or {"ip": ip}, why))
            else:
                wanted.append(id(device))
        return [d for d in devices if id(d) in wanted], left
    chosen = [d for d in devices if not why_not(d, ntp)]
    if institutes:
        known = {(d.get("institute") or "").lower() for d in devices}
        missing = [i for i in institutes if i.lower() not in known]
        if missing:
            names = sorted({d["institute"] for d in devices if d.get("institute")})
            raise ValueError(f"No institute called {', '.join(missing)}. Names on the dashboard: {'; '.join(names)}")
        asked = {i.lower() for i in institutes}
        chosen = [d for d in chosen if (d.get("institute") or "").lower() in asked]
    if pilot:
        best = {}
        for d in chosen:
            off = d["clock"].get("offsetSec")
            off = float("inf") if off is None else abs(off)
            kind = switch_type(d["model"], d["version"])
            if kind not in best or off < best[kind][0]:
                best[kind] = (off, d)
        picked = {id(d) for _, d in best.values()}
        chosen = [d for d in chosen if id(d) in picked]
    return chosen, []
