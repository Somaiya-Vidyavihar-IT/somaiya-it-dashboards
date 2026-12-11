"""One switch = one serial set: the identity map (state/identity.json).

A switch is known by its member serials, not by an address. Every IP whose login returns a serial of a
known switch is that switch; one of its IPs is the main IP (shown and logged in to), the others get a login
only for the daily re-check. Entry per switch, keyed by the first real serial seen (never changed):
{"serials", "main", "hostname", "ips": {ip: {"firstSeen", "lastLogin", "lastTry", "lastAnswered"}}, "firstSeen",
 "lastRead", "replacedBy", "last": {hostname, model, version, platform, serial; ip once replaced}, "mainChangedFrom",
 "mainChangedAt"}.
A main IP that does not answer tcp/22 while another IP of the switch does stays main (the switch is "Up with a
warning", decision 5) until it has not answered for MAIN_SILENT_DAYS; then the main moves to a working IP. A main
that answers but whose login fails stays main until it has not logged in for MAIN_SILENT_DAYS. A main now out of
scope or excluded gets neither grace.
Pure logic plus load/save; no SSH or network I/O.
"""
import ipaddress
import re
from datetime import datetime, timezone

from . import config as config_mod
from .parse import base_name

FILE = "identity.json"
RECHECK_HOURS = 20
MAIN_SILENT_DAYS = 7  # a main IP not answering (lastAnswered) or not logging in (lastLogin) stays main this long
PLACEHOLDERS = frozenset({"UNKNOWN", "NA", "NONE", "NOTAVAILABLE"})
SERIAL_RE = re.compile(r"[A-Z0-9]{6,}")
# A switch key as forget --id and the API take it: an identity key (first serial seen) or "ip:<address>".
KEY_RE = re.compile(r"^[A-Za-z0-9:.\-]+$")
LAST_FIELDS = ("hostname", "model", "version", "platform", "serial", "mac")


def load(store):
    ident = store.read("state", FILE, default=None)
    if not isinstance(ident, dict) or not isinstance(ident.get("switches"), dict):
        return {"switches": {}}
    return ident


def save(store, ident):
    store.write(ident, "state", FILE)


def real_serials(values):
    """Serials that can identify a switch: upper-cased, de-duplicated, 6+ letters/digits, not a placeholder."""
    out = []
    for value in values or ():
        s = str(value or "").strip().upper()
        if SERIAL_RE.fullmatch(s) and s.strip("0") and s not in PLACEHOLDERS and s not in out:
            out.append(s)
    return out


def _owners(ident):
    return {ip: key for key, sw in ident.get("switches", {}).items() for ip in sw.get("ips") or {}}


def alias(ident):
    """Every IP of every switch -> that switch's main IP."""
    switches = ident.get("switches", {})
    return {ip: switches[key]["main"] for ip, key in _owners(ident).items()}


def owner(ident, ip):
    return _owners(ident).get(ip)


def _ip_key(ip):
    try:
        return 0, int(ipaddress.IPv4Address(ip)), ""
    except ValueError:
        return 1, 0, str(ip)


def other_ips(ident, key):
    """The switch's IPs except its main, oldest first."""
    sw = ident.get("switches", {}).get(key) or {}
    ips = sw.get("ips") or {}
    return sorted((ip for ip in ips if ip != sw.get("main")),
                  key=lambda ip: (not ips[ip].get("firstSeen"), ips[ip].get("firstSeen") or "", _ip_key(ip)))


def _time(value):
    try:
        t = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def needs_login(ident, ip, now):
    """False only for an other IP of a known switch tried (or logged in to) less than RECHECK_HOURS ago."""
    key = owner(ident, ip)
    if key is None:
        return True
    sw = ident["switches"][key]
    if sw.get("main") == ip:
        return True
    seen = sw["ips"][ip]
    times = [t for t in (_time(seen.get("lastLogin")), _time(seen.get("lastTry"))) if t]
    current = _time(now)
    if not times or current is None:
        return True
    return (current - max(times)).total_seconds() >= RECHECK_HOURS * 3600


def replacement_rechecks(ident, rec):
    """A's other IPs to log in to once now, when rec (an IP of switch A) returned serials A does not have."""
    serials = real_serials(rec.get("serials")) if rec.get("ok") else []
    key = owner(ident, rec.get("ip"))
    if not serials or key is None or set(serials) & set(ident["switches"][key].get("serials") or []):
        return []
    return [ip for ip in other_ips(ident, key) if ip != rec["ip"]]


def row_fields(ident, ip):
    """Identity fields of a device row for ip: its switch (id = key, ips main first, otherIps, serials,
    mainIpChanged when the main IP changed), or for an IP no switch owns id "ip:<ip>" and ips [ip]."""
    key = owner(ident, ip)
    sw = ident["switches"][key] if key is not None else None
    if not sw or not sw.get("main"):
        return {"id": "ip:" + ip, "ips": [ip], "otherIps": [], "serials": []}
    others = other_ips(ident, key)
    out = {"id": key, "ips": [sw["main"]] + others, "otherIps": others, "serials": list(sw.get("serials") or [])}
    if sw.get("mainChangedFrom"):
        out["mainIpChanged"] = {"from": sw["mainChangedFrom"], "at": sw.get("mainChangedAt")}
    return out


def fold(records, ident, reach=None):
    """One record per switch, for build. Returns (records, alias {any IP of a switch: its main IP}).

    A switch's records become one copy with ip = the main IP, readIp = the IP of the chosen record (the uplink
    poller logs in there) and the row_fields, chosen in this order: the main's ok record, the newest ok record
    (refreshedAt; tie: main first, then other_ips order), the main's failed record, any. An ok record read on
    another IP gets ipWarning: "Login on main IP M failed; read on X" when the main has a (failed) record, else
    "Read on X; main IP M did not answer". Records of an IP no switch owns pass through (copied) with id
    "ip:<ip>" and no readIp. reach is accepted for the build call shape; the choice does not use it.
    """
    ident = ident or {}
    switches = ident.get("switches") or {}
    owners = {ip: key for ip, key in _owners(ident).items() if switches[key].get("main")}
    alias = {ip: switches[key]["main"] for ip, key in owners.items()}
    groups, order = {}, []
    for r in records:
        key = owners.get(r.get("ip"))
        if key is None:
            order.append((None, r))
        else:
            if key not in groups:
                order.append((key, None))
            groups.setdefault(key, []).append(r)
    out = []
    for key, r in order:
        if key is None:
            c = dict(r)
            if r.get("ip"):
                c.update(row_fields({}, r["ip"]), serials=list(r.get("serials") or []))
            out.append(c)
            continue
        main = switches[key]["main"]
        rank = {ip: i for i, ip in enumerate([main] + other_ips(ident, key))}
        recs = groups[key]
        ok = [x for x in recs if x.get("ok")]
        chosen = (next((x for x in ok if x["ip"] == main), None)
                  or (max(ok, key=lambda x: (x.get("refreshedAt") or "", -rank[x["ip"]])) if ok else None)
                  or next((x for x in recs if x["ip"] == main), None) or recs[0])
        c = dict(chosen, **row_fields(ident, main))
        c["ip"], c["readIp"] = main, chosen["ip"]
        if chosen["ip"] != main and chosen.get("ok"):
            # The main has a record only when it answered tcp/22 and was logged in to (and that failed).
            c["ipWarning"] = (f"Login on main IP {main} failed; read on {chosen['ip']}"
                              if any(x["ip"] == main for x in recs)
                              else f"Read on {chosen['ip']}; main IP {main} did not answer")
        out.append(c)
    return out, alias


def forget(ident, key):
    """Remove one switch with all its IPs (dashboard Remove). True if it was in the map."""
    return ident.get("switches", {}).pop(key, None) is not None


def _groups(reads):
    """This call's reads, grouped when their serials intersect (union-find), in first-record order."""
    parent = list(range(len(reads)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    by_serial = {}
    for i, (_, serials) in enumerate(reads):
        for s in serials:
            if s in by_serial:
                a, b = find(i), find(by_serial[s])
                parent[max(a, b)] = min(a, b)
            else:
                by_serial[s] = i
    groups = {}
    for i, (r, serials) in enumerate(reads):
        g = groups.setdefault(find(i), {"records": [], "serials": [], "hostname": ""})
        g["hostname"] = g["hostname"] or base_name(r.get("hostname"))  # the first non-empty name in the group
        g["records"].append(r)
        g["serials"] += [s for s in serials if s not in g["serials"]]
    return list(groups.values())


def _match(g, switches, owners, fresh, log):
    """The existing switch this group is, or None (a new switch). fresh: switches read this call -> new serials.

    A switch not read this call matches on its old serial list only through one of its own IPs or the same
    hostname. More than one match: most shared serials, tie: the one holding the group's first serial."""
    mine, ips = set(g["serials"]), {r["ip"] for r in g["records"]}
    cands, skipped = [], []
    for key, sw in switches.items():
        shared = len(mine & set(fresh.get(key, sw.get("serials") or [])))
        if not shared:
            continue
        if key in fresh or any(owners.get(ip) == key for ip in ips) or (sw.get("hostname") and sw["hostname"] == g["hostname"]):
            cands.append((shared, key))
        else:
            skipped.append(key)
    where = ", ".join(sorted(ips, key=_ip_key))
    if not cands:
        for key in skipped:
            log.append(f"{where} shares serials with {key}'s old member list but its hostname {g['hostname'] or '(none)'} "
                       f"is not {switches[key].get('hostname') or '(none)'}; kept as its own switch")
        return None
    first = g["serials"][0]
    cands.sort(key=lambda c: (-c[0], first not in fresh.get(c[1], switches[c[1]].get("serials") or []), c[1]))
    if len(cands) > 1:
        log.append(f"{where}: serials match {len(cands)} switches ({', '.join(k for _, k in cands)}); "
                   f"ambiguous, joined {cands[0][1]} (most shared serials)")
    return cands[0][1]


def _new_key(switches, serial):
    key, n = serial, 2
    while key in switches:
        key, n = f"{serial}-{n}", n + 1
    return key


def _recent(seen, field, now):
    """True when seen[field] (missing: its firstSeen) is less than MAIN_SILENT_DAYS before now."""
    since, current = _time(seen.get(field) or seen.get("firstSeen")), _time(now)
    return bool(since and current and (current - since).total_seconds() < MAIN_SILENT_DAYS * 86400)


def _choose_main(key, sw, cfg, now, logged_in, answered, first_seen, log):
    """Candidates: IPs that logged in this call, else that answer tcp/22, else all. Inside the management ranges
    wins; the current main is kept while it qualifies; else the earliest firstSeen, tie: the lowest IP.

    The current main is also kept while it did not log in this call but either did not answer tcp/22 and answered
    (lastAnswered) less than MAIN_SILENT_DAYS ago (main down, another IP answering: Up with a warning, decision 5;
    Ruling 6), or answered tcp/22 and last logged in (lastLogin) less than MAIN_SILENT_DAYS ago (one failed login
    never moves it, Ruling 9); missing times count from its firstSeen. After that the rule above moves it.
    A main now out of scope or excluded is never kept that way and is not a candidate (Ruling 11); with no
    other IP to move to it is left as it is."""
    ips = sw["ips"]
    old = sw.get("main")
    usable = [ip for ip in ips if ip != old or config_mod.in_scope(cfg, ip)]
    cands = [ip for ip in usable if ip in logged_in] or [ip for ip in usable if ip in answered] or usable
    pool = [ip for ip in cands if config_mod.in_management(cfg, ip)] or cands
    if old in pool or (ips and not pool):
        return
    if old in usable and old not in logged_in:
        if _recent(ips[old], "lastLogin" if old in answered else "lastAnswered", now):
            return

    def seen(ip):
        fs = first_seen.get(ip) or ips[ip].get("firstSeen")
        return not fs, fs or "", _ip_key(ip)

    sw["main"] = min(pool, key=seen) if pool else None
    if old and sw["main"]:
        sw["mainChangedFrom"], sw["mainChangedAt"] = old, now
        log.append(f"{key}: main IP changed from {old} to {sw['main']}")


def update(ident, records, cfg, now, answered, first_seen):
    """Apply one run's (or one refresh's) login records to the map in place; return plain-English log lines.

    Only ok records with real serials create, join, move or merge; any other record of an IP in the map only
    sets its lastTry. answered: IPs that answered tcp/22 this call (their lastAnswered is set); first_seen:
    known-switches firstSeen per IP.
    """
    switches = ident.setdefault("switches", {})
    first_seen = first_seen or {}
    log, reads = [], []
    owners = _owners(ident)
    for r in records:
        serials = real_serials(r.get("serials")) if r.get("ok") and r.get("ip") else []
        if serials:
            reads.append((r, serials))
        elif r.get("ip") in owners:
            switches[owners[r["ip"]]]["ips"][r["ip"]]["lastTry"] = now
    logged_in = {r["ip"] for r in records if r.get("ok") and r.get("ip")}

    # 1. match: groups holding one of a switch's own IPs first, so later groups see who was read this call
    groups = _groups(reads)

    def direct(g):
        return any(set(g["serials"]) & set(switches[owners[r["ip"]]].get("serials") or [])
                   for r in g["records"] if r["ip"] in owners)

    groups = [g for g in groups if direct(g)] + [g for g in groups if not direct(g)]
    fresh = {}
    for g in groups:
        g["target"] = _match(g, switches, owners, fresh, log)
        if g["target"]:
            fresh[g["target"]] = g["serials"]

    # 2. apply: join, add new IPs, move IPs. An IP whose old switch was read on another IP this call also
    # moves, but that is not a replacement: the old switch keeps its other IPs and a warning is logged.
    touched, moved_to = set(), {}
    for g in groups:
        target, take = g["target"], g["records"]
        if target is None:
            target = _new_key(switches, g["serials"][0])
            switches[target] = {"serials": [], "main": None, "hostname": "", "ips": {}, "firstSeen": now,
                                "lastRead": None, "replacedBy": None}
        sw = switches[target]
        for r in take:
            ip, cur = r["ip"], owners.get(r["ip"])
            if ip not in sw["ips"]:
                if cur is not None:
                    old = switches[cur]
                    sw["ips"][ip] = old["ips"].pop(ip)
                    touched.add(cur)
                    if cur in fresh:
                        log.append(f"{ip} answers for more than one switch ({cur} and {target}); "
                                   f"it moves to {target}, {cur} keeps its other IPs")
                    else:
                        moved_to[cur] = (target, old.get("main") or ip)
                        log.append(f"{ip} moved from {cur} to {target} (hardware replaced?)")
                else:
                    sw["ips"][ip] = {"firstSeen": first_seen.get(ip) or now}
                owners[ip] = target
            sw["ips"][ip]["lastLogin"] = now
        sw.update(serials=list(g["serials"]), hostname=g["hostname"] or sw.get("hostname") or "", lastRead=now,
                  replacedBy=None,
                  last={k: take[0].get(k) or "" for k in LAST_FIELDS})
        touched.add(target)

    # 3. a switch left without IPs: merged (it shares serials with where its IPs went) or replaced; a
    # replaced one keeps the main IP it had in last["ip"] ("its IP X now answers as <serial>")
    for key, (dest, last_ip) in moved_to.items():
        old = switches.get(key)
        if old is None or old["ips"]:
            continue
        if set(old.get("serials") or []) & set(switches[dest]["serials"]):
            del switches[key]
            touched.discard(key)
            log.append(f"{key} merged into {dest}")
        else:
            old["replacedBy"] = dest
            old["last"] = dict(old.get("last") or {}, ip=last_ip)
            log.append(f"{key} has no IPs left; replaced by {dest} (shown Down until removed)")

    # 4. every IP that answered tcp/22 this call (read or not), then the main IP of every switch read or changed
    for sw in switches.values():
        for ip, seen in (sw.get("ips") or {}).items():
            if ip in answered:
                seen["lastAnswered"] = now
    for key in sorted(touched):
        _choose_main(key, switches[key], cfg, now, logged_in, answered, first_seen, log)
    return log
