"""IT Asset Register: the register's rows and netmon's saved results as one list of assets. Pure: no files, no requests.

- A switch, access point, recorder or camera typed in the register is matched to netmon's by kind, campus and address
  (campuses reuse addresses) and counted once. The register's words win, except its starting values; netmon's checks win.
- IDs: netmon's devices get a number once, kept in the state. Numbers are never given out again.
- The last good check of a device stands for 48 hours, so one missed read changes no status.
- Text leaves here without IP addresses, MAC addresses, serial numbers and time server names. The log gets counts only.
"""
import copy
import ipaddress
import logging
import re
from collections import Counter

from .assets_rules import NOT_FOUND, classify, good_check, is_recent

log = logging.getLogger("netmon.assets")

NETWORK, CCTV = "Network Infrastructure", "CCTV & Surveillance"
KINDS = {  # kind: (category and division, type, ID part)
    "switch": (NETWORK, "Switch", "SW"),
    "ap": (NETWORK, "Wi-Fi Access Point", "AP"),
    "nvr": (CCTV, "NVR", "NVR"),
    "camera": (CCTV, "IP Camera", "CAM"),
}
CAMPUSES = {"SVV": ("Vidyavihar", "VV"), "SAV": ("Ayurvihar", "AV")}  # code: (name, ID prefix)
REGISTER = {"id": "Asset ID", "name": "Asset Name", "category": "Main Category", "type": "Asset Type", "campus": "Campus",
            "location": "Location (building / room)", "division": "Responsible Division", "address": "IP Address / Hostname",
            "assetStatus": "Asset Status", "ntp": "NTP Applicability", "ownerSays": "NTP Synchronization Status",
            "exception": "Exception Reason"}
PENDING = {"category": "Category", "division": "Division", "contact": "Contact", "list": "Asset list", "access": "Access",
           "due": "Due date"}
RECORDER_TRIED = {"unreachable", "login-refused", "paused", "ping-down", "stopped"}  # anything else: no access or no check yet


class InventoryError(RuntimeError):
    def __init__(self, code):
        super().__init__(code)
        self.code = code


# ---------------------------------------------------------------- text

# Every pattern starts only where a run of its characters starts: a cell of 50,000 digits must not take minutes.
IPV4_RE = re.compile(r"(?<!\d)\d+(?:\s*\.\s*\d+){3,}(?:[/:]\d+)?|(?<![\d.])\d{1,3}(?:\.\d{1,3}){2}\.[xX*]")
OCTET = r"(?:25[0-5]|2[0-4]\d|1?\d?\d)"
IPV4_IN_NAME_RE = re.compile(  # sw-192-0-2-5; with spaces or commas only where it starts like a campus address
    rf"(?<!\d)(?:(?=\d\d){OCTET}([-_]){OCTET}\1{OCTET}\1{OCTET}|(?:10|172|192)([ ,]){OCTET}\2{OCTET}\2{OCTET})(?!\d)")
IPV6_RE = re.compile(  # with the label it may follow: "IP:2001:db8::5"
    r"(?<![\w:])([0-9A-Fa-f]*[^\W0-9A-Fa-f]\w*:)?([0-9A-Fa-f]*:[0-9A-Fa-f:]*:[0-9A-Fa-f:.]*(?:/\d+)?)")
ID_RE = re.compile(r"(?:vv|av|cl)-[a-z]+-?\d*")
HEX = "[0-9A-Fa-f]"
MAC_RE = re.compile(rf"(?<!{HEX})(?:{HEX}{{1,2}}(?::{HEX}{{1,2}}){{5}}|{HEX}{{2}}(?:-{HEX}{{2}}){{5}}"
                    rf"|(?=[\d ]{{0,17}}[A-Fa-f]){HEX}{{2}}(?: {HEX}{{2}}){{5}}"
                    rf"|{HEX}{{4}}(?:\.{HEX}{{4}}){{2}}|(?=[\d-]{{0,14}}[A-Fa-f]){HEX}{{4}}(?:-{HEX}{{4}}){{2}}"
                    rf"|(?=\d{{0,12}}[A-Fa-f]){HEX}{{12}})(?!{HEX})")
ADDRESS_RE = re.compile(r"(?<![\d.])\d{1,3}(?:\.\d{1,3}){3}(?![\d.])")


def _norm(value):
    return " ".join(str(value if value is not None else "").split()).lower()


def _text(value):
    return str(value if value is not None else "").strip()


def _drop_ipv6(match):
    label, found = match.group(1) or "", match.group(2)
    if not re.search(HEX + "{3}", found):  # "a::b" is a valid address, but not one anybody has
        return match.group()
    for address in (found, found.rstrip("."), found.rstrip(".:")):  # it may end a sentence
        try:
            ipaddress.IPv6Interface(address)
            return label + " "
        except ValueError:
            pass
    return match.group()


class Cleaner:
    """Takes addresses and the given secrets (serial numbers, time server names) out of a text."""

    def __init__(self, secrets):
        # A short value, or one without a digit or a dot, is an ordinary word somebody typed in a serial column.
        # So is "floor 1", and an asset ID there must not take the IDs out of the list.
        # Addresses are left to the patterns: 192.0.2.1 is also the start of 192.0.2.15.
        known = {_norm(s) for s in secrets if not ADDRESS_RE.search(_text(s))}
        known = sorted((s for s in known if len(s) >= 6 and re.search(r"[\d.]", s) and not ID_RE.fullmatch(s)
                        and (" " not in s or len(re.findall(r"\d", s)) >= 4)), key=len, reverse=True)
        self._secrets = [(s, re.compile(re.escape(s), re.I)) for s in known]
        self._done = {}

    def __call__(self, value):
        text = _text(value)
        if text not in self._done:
            self._done[text] = self._clean(text)
        return self._done[text]

    def _clean(self, text):
        out = MAC_RE.sub(" ", text)
        lower = out.lower()
        for secret, pattern in self._secrets:
            if secret in lower:
                out = pattern.sub(" ", out)
        out = IPV6_RE.sub(_drop_ipv6, IPV4_IN_NAME_RE.sub(" ", IPV4_RE.sub(" ", out)))
        if out == text:
            return text
        out = " ".join(re.sub(r"\(\s*\)|\[\s*\]", " ", out).split())
        return out.strip(" -_/\\,;:|@")


def _natural(text):
    return [(0, int(p), "") if p.isdecimal() else (1, 0, p.lower()) for p in re.split(r"(\d+)", text) if p]


# ---------------------------------------------------------------- the register

def _rows(values, columns, code):
    """The rows as dicts, columns found by name. Blank rows are skipped."""
    names = [_norm(c) for c in (values[0] if values else [])]
    if any(_norm(c) not in names for c in columns.values()):
        raise InventoryError(code)
    at = {key: names.index(_norm(c)) for key, c in columns.items()}
    rows = [{key: _text(r[i]) if i < len(r) else "" for key, i in at.items()} for r in values[1:]]
    return [r for r in rows if any(r.values())]


def _serials_typed(values):
    """Whatever the register holds in a serial number column, if it has one."""
    columns = [i for i, c in enumerate(values[0]) if "serial" in _norm(c)]
    return [r[i] for r in values[1:] for i in columns if i < len(r)]


def _row_kind(row):
    kind, category = _norm(row["type"]), _norm(row["category"])
    if re.search(r"\b(nvr|dvr)\b|video recorder", kind):
        return "nvr"
    if re.search(r"\bcamera", kind) and ("ip camera" in kind or re.search(r"cctv|surveillance", kind + category)):
        return "camera"
    if re.search(r"access point|\bap\b", kind):
        return "ap"
    if re.search(r"\bswitch(es)?\b", kind) and category in ("", NETWORK.lower()) and not re.search(r"\b(kvm|san|fc|fib(re|er)|virtual)\b", kind):
        return "switch"
    return "other"


def _campus_name(text):
    """The campus a register cell means, or the cell itself."""
    word = _norm(text)
    for code, (name, prefix) in CAMPUSES.items():
        if name.lower() in word or word in (code.lower(), prefix.lower()):
            return name
    return _text(text)


# ---------------------------------------------------------------- netmon's devices

def _device(kind, key, campus, prefix, name, location, addresses, access, raw, older=()):
    return {"kind": kind, "key": key, "campus": campus, "prefix": f"{prefix}-{KINDS[kind][2]}", "name": name,
            "location": location, "addresses": {a for a in addresses if a}, "access": access, "raw": raw,
            "older": list(older)}  # keys this device may have had before


def _switches(latest):
    out = []
    for d in latest.get("devices") or []:
        ips = [ip for ip in [d.get("ip"), *(d.get("ips") or [])] if ip]
        if not ips:  # a replaced switch: Down without an address until someone removes it
            continue
        key = d.get("id") or f"ip:{ips[0]}"
        serials = [s for s in [*(d.get("serials") or []), d.get("serial")] if s]
        out.append(_device("switch", f"sw:{key}", *CAMPUSES["SVV"], d.get("hostname"), d.get("institute"), ips,
                           "Accessible" if d.get("status") == "ok" else "Not accessible", d,
                           [f"sw:{s}" for s in serials] + [f"sw:ip:{ip}" for ip in ips]))
    return out


def _access_points(latest, macs):
    """macs: {MAC: serial} of earlier runs."""
    out = []
    for a in latest.get("aps") or []:
        status = _norm(a.get("status"))
        access = ("Accessible" if status.startswith("up") else "Access pending" if status in ("", "not in wlc")
                  else "Not accessible")
        serial = a.get("serial") or macs.get(a.get("mac"))  # an access point that left the controller's list has none
        key = serial or a.get("mac") or a.get("name") or f"{a.get('switchIp')}#{a.get('port')}"
        out.append(_device("ap", f"ap:{key}", *CAMPUSES["SVV"], a.get("name"), a.get("institute"), [a.get("ip")], access, a,
                           [f"ap:{a['mac']}"] if a.get("mac") else []))
    return out


def _cctv(cctv):
    names = {c.get("code"): c.get("name") for c in cctv.get("campuses") or []}
    shared = set((cctv.get("rules") or {}).get("sharedTabs") or [])
    devices = [d for d in cctv.get("devices") or [] if d.get("kind") in ("nvr", "camera") and d.get("ip")]
    if any(not d.get("campus") for d in devices):  # written before netmon knew campuses
        raise InventoryError("no-cctv")
    own = {d["ip"] for d in devices if d.get("tab") not in shared and not d.get("behindNvr")}
    out = []
    for d in devices:
        behind = d.get("behindNvr")  # on a recorder's own port: every recorder uses the same addresses, so "key" tells them apart
        if not behind and d.get("tab") in shared and d["ip"] in own:  # also listed by its own entity: counted there
            continue
        code, kind = d["campus"], d["kind"]
        campus, prefix = CAMPUSES.get(code) or (names.get(code) or code, code)
        if kind == "nvr":
            status = (d.get("recordingCheck") or {}).get("status")
            access = ("Accessible" if status in ("ok", "partial") else "Not accessible" if status in RECORDER_TRIED
                      else "Access pending")
        else:
            access = {"up": "Accessible", "warning": "Accessible", "down": "Not accessible"}.get(d.get("status"), "Access pending")
        out.append(_device(kind, f"{'nvr' if kind == 'nvr' else 'cam'}:{code}:{d['key'] if behind else d['ip']}", campus, prefix, d.get("name"),
                           d.get("tab") or d.get("institute"), [] if behind else [d["ip"]], access, d))
    return out


def _secrets(register, latest, cctv, approved):
    yield from _serials_typed(register)
    yield from (h for h in approved if "." in h)
    for d in [*(latest.get("devices") or []), *(latest.get("aps") or []), *(cctv.get("devices") or [])]:
        yield d.get("serial")
        mac = re.sub(r"[^0-9a-f]", "", _norm(d.get("mac")))
        yield mac
        yield f"{mac[:4]}-{mac[4:8]}-{mac[8:]}"
        yield from d.get("serials") or []
        yield from (s.get("host") for s in (d.get("clock") or {}).get("servers") or [] if "." in _text(s.get("host")))


# ---------------------------------------------------------------- state

def _state(state):
    """ids {device key: ID}, next {prefix: number}, checks {device key: last good check}, macs {access point MAC: serial},
    typed [IDs ever seen in the register], entities [CCTV entities that had devices]."""
    state = state if isinstance(state, dict) else {}
    return {k: copy.deepcopy(state[k]) if isinstance(state.get(k), kind) else kind() for k, kind in (
        ("ids", dict), ("next", dict), ("checks", dict), ("macs", dict), ("typed", list), ("entities", list))}


def _keep_ids(devices, state):
    """A device first known by its address, MAC or another stack member keeps its ID and check under its new key."""
    ids, checks, live = state["ids"], state["checks"], {d["key"] for d in devices}
    for d in devices:
        for kept in (ids, checks):  # apart: a device that the register gives an ID has only a check
            old = next((k for k in d["older"] if k in kept and k not in live), None)
            if old and d["key"] not in kept:
                kept[d["key"]] = kept.pop(old)
        name = checks.get(d["key"], {}).get("name")
        if old and name and d["name"] and name != d["name"]:  # another switch at the address: the check is not its own
            del checks[d["key"]]


def _give_ids(devices, state):
    """A number that was given before, or was ever typed in the register, is skipped."""
    known = [*state["typed"], *map(str, state["ids"].values())]
    taken = {(m.group(1), int(m.group(2))) for m in (re.fullmatch(r"(.+)-(\d{1,9})", i.upper()) for i in known) if m}
    for d in sorted(devices, key=lambda d: _natural(d["key"])):
        if d["key"] in state["ids"]:
            continue
        number = state["next"].get(d["prefix"], 1)
        while (d["prefix"].upper(), number) in taken:
            number += 1
        state["ids"][d["key"]] = f"{d['prefix']}-{number:03}"
        state["next"][d["prefix"]] = number + 1


# ---------------------------------------------------------------- one list

def _ntp(value, kind):
    word = _norm(value)
    return "Yes" if word == "yes" else "No" if word == "no" else "Yes" if kind in ("switch", "nvr") else "Under Review"


def _inactive(row):
    return _norm(row.get("assetStatus")) == "inactive"


def _match(devices, rows):
    """{device key: register row}. Each row belongs to one device; its other rows for that device are left out."""
    by_address, matched, used, repeated = {}, {}, set(), set()
    for n, r in enumerate(rows):
        r["kind"], r["campusName"] = _row_kind(r), _campus_name(r["campus"])
        for ip in ADDRESS_RE.findall(r["address"]):
            by_address.setdefault((r["campusName"], ip), []).append(n)
    other_kind = set()
    for d in devices:
        found = {n for ip in d["addresses"] for n in by_address.get((d["campus"], ip), [])}
        for n in sorted(found, key=lambda n: (_inactive(rows[n]), n)):  # an old Inactive row must not hide the live device
            if d["key"] in matched and _inactive(rows[n]):
                continue
            if rows[n]["kind"] != d["kind"]:
                other_kind.add(n)
            elif n not in used:
                used.add(n)
                if d["key"] in matched:
                    repeated.add(n)
                else:
                    matched[d["key"]] = rows[n]
    if repeated:
        log.warning("%d register rows repeat an asset that is already in the register; left out", len(repeated))
    if other_kind:
        log.warning("%d register rows have the address of another kind of device that netmon found; both are kept",
                    len(other_kind))
    return matched, [r for n, r in enumerate(rows) if n not in used]


def _asset(clean, verdict, **cells):
    out = {k: clean(cells[k]) for k in ("id", "name", "category", "type", "campus", "location", "division", "assetStatus")}
    out["name"] = out["name"] or out["id"] or out["type"] or "Unnamed asset"
    return {**out, "ntpStatus": verdict.status, "reason": verdict.reason, "action": verdict.action,
            "access": cells["access"], "lastChecked": cells["lastChecked"]}


def build(register, pending, latest, cctv, state, approved, now):
    """(assets, pending rows, new state). register and pending: tab rows, header first. latest and cctv: netmon's
    latest.json and cctv.json. Raises InventoryError rather than return a list with a part missing."""
    if not any(_text(c) for r in (register or [])[1:] for c in r):
        raise InventoryError("register-empty")
    rows = _rows(register, REGISTER, "register-columns")
    waiting = _rows(pending or [], PENDING, "pending-columns")
    latest, cctv = (x if isinstance(x, dict) else {} for x in (latest, cctv))
    if not isinstance(state, dict) or not isinstance(state.get("ids"), dict):
        log.warning("There are no saved IDs (first run, or the state file was lost): netmon's devices are numbered from the start")
    state = _state(state)

    switches, aps, recorders = _switches(latest), _access_points(latest, state["macs"]), _cctv(cctv)
    if not switches:
        raise InventoryError("no-switches")
    if not recorders:
        raise InventoryError("no-cctv")
    # An entity that is still monitored and had devices before: its tab was renamed or lost its header row.
    entities = {d["tab"] for d in cctv["devices"] if d.get("tab")}
    monitored = {*((cctv.get("rules") or {}).get("sheetTabs") or []), *((cctv.get("emailConfig") or {}).get("monitor") or [])}
    if (monitored & set(state["entities"])) - entities:
        raise InventoryError("cctv-entity-missing")
    if any(f.get("type") == "wlc-failed" for f in latest.get("findings") or []):  # its access points are not in the list
        raise InventoryError("wlc-failed")
    if not aps and any(k.startswith("ap:") for k in state["ids"]):
        raise InventoryError("no-access-points")
    devices = list({d["key"]: d for d in reversed([*switches, *aps, *recorders])}.values())[::-1]  # one per key, the first

    clean = Cleaner(_secrets(register, latest, cctv, approved))
    _keep_ids(devices, state)
    matched, others = _match(devices, rows)
    state["typed"] = sorted({*state["typed"], *(r["id"] for r in rows if r["id"])})
    state["entities"] = sorted(entities)
    state["macs"].update((a["mac"], a["serial"]) for a in latest.get("aps") or [] if a.get("mac") and a.get("serial"))
    _give_ids([d for d in devices if not clean((matched.get(d["key"]) or {}).get("id"))], state)

    checks = state["checks"]
    for d in devices:
        check = good_check(d["kind"], d["raw"])
        if check:
            checks[d["key"]] = {**check, "name": d["name"]}
    state["checks"] = checks = {k: c for k, c in checks.items() if is_recent(c, now)}

    def judge(kind, row, check):
        return classify(kind, _ntp(row.get("ntp"), kind), _inactive(row),
                        clean(row.get("exception")), check, approved, now, row.get("ownerSays"))

    assets = []
    for d in devices:
        row, check, (group, type_, _) = matched.get(d["key"]) or {}, checks.get(d["key"]), KINDS[d["kind"]]
        assets.append(_asset(
            clean, judge(d["kind"], row, check), id=clean(row.get("id")) or state["ids"].get(d["key"]),
            name=clean(row.get("name")) or d["name"], category=group, type=type_, campus=d["campus"],
            location=clean(row.get("location")) or d["location"], division=clean(row.get("division")) or group,
            assetStatus="Inactive" if _inactive(row) else "Active",
            access=d["access"], lastChecked=check["readAt"] if check else ""))
    for r in others:
        verdict = judge(r["kind"], r, None)
        if verdict.status == "Cannot verify" and r["kind"] in ("switch", "nvr", "camera"):
            verdict = NOT_FOUND
        cells = {**{k: r[k] for k in REGISTER}, "campus": r["campusName"]}
        if r["kind"] in KINDS:  # the page counts these by their exact words
            cells["category"], cells["type"], _ = KINDS[r["kind"]]
        if _norm(r["assetStatus"]) in ("active", "inactive"):
            cells["assetStatus"] = _norm(r["assetStatus"]).capitalize()
        assets.append(_asset(clean, verdict, **cells, access="Access pending", lastChecked=""))
    assets.sort(key=lambda a: (a["category"].lower(), a["type"].lower(), _natural(a["id"]), a["name"]))
    same = sum(n > 1 for i, n in Counter(a["id"].upper() for a in assets).items() if i)
    if same:
        log.warning("%d asset IDs are used by more than one asset; correct the register", same)
    return assets, [{k: clean(v) for k, v in r.items()} for r in waiting], state
