"""AP power-saving pilot, LOG-ONLY ([ap_saver] in config.toml, `netmon apsaver`, task every 10 minutes).

From ap_saver.start (19:30 IST) to ap_saver.end (06:00 IST) each run reads the client count of the pilot APs
(the APs whose IP is in ap_saver.ap_subnets) with one read-only command on their WLC(s), 'show ap active'.
An AP that reports 0 clients on ap_saver.zero_checks checks in a row is recorded as "would be turned off now":
its switch and port come from the latest snapshot. At the first run after ap_saver.end the night is closed:
every AP recorded as off is logged as "would be turned on", and the night's summary is kept in
ap-saver-history.json (who would have been off, from when, how many clients appeared meanwhile, energy).

Nothing is ever sent to a switch: this module has no switch login at all. An AP whose count cannot be read
(WLC unreachable, AP not active) is never counted as 0.
"""
import logging
from datetime import datetime, timedelta, timezone

from . import creds, parse
from .devices import _connect, _short_error
from .store import Store

log = logging.getLogger(__name__)

IST = timezone(timedelta(hours=5, minutes=30))
COMMAND = "show ap active"
assert COMMAND.startswith("show ")
HISTORY_NIGHTS = 60
FALLBACK_WATTS = 6.0  # an AP with no PoE reading and no reading for its model either (about an AP-505)


def _minutes(hhmm):
    h, m = hhmm.split(":")
    return int(h) * 60 + int(m)


def in_window(now, start, end):
    t, s, e = now.hour * 60 + now.minute, _minutes(start), _minutes(end)
    return (t >= s or t < e) if s > e else (s <= t < e)


def night_of(now, start, end):
    """The date of the evening this night began (after midnight it is still the previous evening's night)."""
    if _minutes(start) > _minutes(end) and now.hour * 60 + now.minute < _minutes(end):
        return (now - timedelta(days=1)).date().isoformat()
    return now.date().isoformat()


def night_end(night, start, end):
    """When the night that began on `night` (YYYY-MM-DD) ends, IST."""
    day = datetime.fromisoformat(night).replace(tzinfo=IST)
    if _minutes(start) > _minutes(end):
        day += timedelta(days=1)
    return day + timedelta(minutes=_minutes(end))


def pilot_aps(snapshot, nets):
    """The snapshot's APs whose IP is in the pilot subnets, with what the log needs (WLC, switch, port, watts)."""
    import ipaddress
    aps = (snapshot or {}).get("aps") or []
    by_model = {}
    for a in aps:
        if isinstance(a.get("poeW"), (int, float)) and a["poeW"] > 0:
            by_model.setdefault(a.get("model"), []).append(a["poeW"])
    out = []
    for a in aps:
        try:
            ip = ipaddress.IPv4Address(a.get("ip") or "")
        except ValueError:
            continue
        if not any(ip in n for n in nets) or not a.get("wlc"):
            continue  # a stale entry seen only by a switch has no WLC to ask
        w = a.get("poeW") if isinstance(a.get("poeW"), (int, float)) and a["poeW"] > 0 else None
        model_w = by_model.get(a.get("model"))
        out.append({"name": a["name"], "ip": a.get("ip"), "model": a.get("model"), "wlc": a["wlc"],
                    "switch": a.get("switch") or "", "switchIp": a.get("switchIp") or "", "port": a.get("port") or "",
                    "watts": round(w or (sum(model_w) / len(model_w) if model_w else FALLBACK_WATTS), 2),
                    "wattsMeasured": w is not None})
    return sorted(out, key=lambda x: x["name"])


def read_clients(host, username, password, cfg):
    """{AP name: clients} for every AP active on this WLC (one read-only command)."""
    conn = _connect("aruba_os", host, username, password, cfg)
    try:
        text = conn.send_command(COMMAND, read_timeout=max(cfg["collector"]["command_timeout"], 120))
    finally:
        try:
            conn.disconnect()
        except Exception:
            pass
    return parse.ap_clients(parse.fixed_table(text))


def step(state, aps, clients, now, need):
    """One evening check (pure logic). clients: {AP name: count}; an AP missing from it could not be read.
    Returns the log events of this check."""
    events = []
    at = now.isoformat(timespec="minutes")
    for ap in aps:
        e = state["aps"].setdefault(ap["name"], {"zeroChecks": 0, "off": False, "offAt": None,
                                                  "clientsWhileOff": 0, "checksWithClientsWhileOff": 0,
                                                  "unread": 0})
        e.update(switch=ap["switch"], switchIp=ap["switchIp"], port=ap["port"], watts=ap["watts"], lastCheck=at)
        c = clients.get(ap["name"])
        e["lastClients"] = c
        if c is None:
            e["unread"] += 1
            if not e["off"]:
                e["zeroChecks"] = 0  # not knowing is never counted as 0
            events.append(f"{ap['name']}: client count not read")
        elif e["off"]:
            if c > 0:
                e["clientsWhileOff"] = max(e["clientsWhileOff"], c)
                e["checksWithClientsWhileOff"] += 1
                events.append(f"{ap['name']}: {c} clients while it would be off")
        elif c == 0:
            e["zeroChecks"] += 1
            if e["zeroChecks"] >= need:
                e.update(off=True, offAt=at)
                where = f"{ap['switch'] or '?'} {ap['switchIp'] or '?'} port {ap['port'] or '?'}"
                events.append(f"WOULD TURN OFF {ap['name']} ({where}) after {need} checks with 0 clients")
        else:
            e["zeroChecks"] = 0
    return events


def close_night(state, sv):
    """The morning: every AP recorded as off would be turned on at the night's end. Returns (summary, events)."""
    end = night_end(state["night"], sv["start"], sv["end"])
    rows, events = [], []
    for name, e in sorted(state["aps"].items()):
        minutes = 0
        if e.get("off") and e.get("offAt"):
            minutes = max(0, int((end - datetime.fromisoformat(e["offAt"])).total_seconds() // 60))
            events.append(f"WOULD TURN ON {name} ({e.get('switch') or '?'} {e.get('switchIp') or '?'} "
                          f"port {e.get('port') or '?'}) at {end.strftime('%H:%M')}, off {minutes // 60} h {minutes % 60} min")
        rows.append({"name": name, "switch": e.get("switch"), "switchIp": e.get("switchIp"), "port": e.get("port"),
                     "offAt": e.get("offAt") if e.get("off") else None, "minutesOff": minutes,
                     "clientsWhileOff": e.get("clientsWhileOff", 0),
                     "checksWithClientsWhileOff": e.get("checksWithClientsWhileOff", 0),
                     "unreadChecks": e.get("unread", 0), "watts": e.get("watts"),
                     "wh": round((e.get("watts") or 0) * minutes / 60, 1)})
    summary = {"night": state["night"], "end": end.isoformat(timespec="minutes"), "mode": "log",
               "apsOff": sum(1 for r in rows if r["offAt"]), "aps": len(rows),
               "wh": round(sum(r["wh"] for r in rows), 1), "rows": rows}
    return summary, events


def run(cfg, now=None, reader=None):
    """The `netmon apsaver` task. now / reader are for tests (reader(host) -> {AP name: clients})."""
    sv = cfg["ap_saver"]
    if not sv["enabled"]:
        log.info("ap_saver is not enabled in config.toml; nothing to do")
        return 0
    store = Store(cfg["collector"]["data_dir"])
    if not store.acquire({"action": "apsaver"}, "apsaver.lock"):
        log.warning("Another AP saver check is in progress; exiting")
        return 2
    try:
        now = now or datetime.now(IST)
        state = store.read("state", "ap-saver.json", default=None) or {}
        history = store.read("ap-saver-history.json", default=None) or []
        night = night_of(now, sv["start"], sv["end"]) if in_window(now, sv["start"], sv["end"]) else None
        if state.get("night") and state["night"] != night:
            summary, events = close_night(state, sv)
            for line in events:
                log.info(line)
                store.audit(f"apsaver log-only {line}")
            history = ([h for h in history if h.get("night") != summary["night"]] + [summary])[-HISTORY_NIGHTS:]
            store.write(history, "ap-saver-history.json")
            log.info("Night %s closed: %d of %d APs would have been off, about %.0f Wh saved",
                     summary["night"], summary["apsOff"], summary["aps"], summary["wh"])
            state = {}
        if not night:
            store.write(state, "state", "ap-saver.json")
            return 0
        if state.get("night") != night:
            state = {"night": night, "mode": "log", "aps": {}}
        aps = pilot_aps(store.read("latest.json", default={}), sv["ap_nets"])
        if not aps:
            log.warning("No pilot APs: no AP in the latest snapshot has an IP in ap_saver.ap_subnets")
        clients, failed = {}, []
        if reader is None:
            user, password = creds.get(cfg)
            reader = lambda host: read_clients(host, user, password, cfg)  # noqa: E731
        for host in sorted({a["wlc"] for a in aps}):
            try:
                clients.update(reader(host))
            except Exception as exc:
                failed.append(host)
                log.warning("WLC %s: %s", host, _short_error(exc))
        state["lastCheck"] = now.isoformat(timespec="minutes")
        state["failedWlcs"] = failed
        for line in step(state, aps, clients, now, sv["zero_checks"]):
            log.info(line)
            if line.startswith("WOULD"):
                store.audit(f"apsaver log-only {line}")
        store.write(state, "state", "ap-saver.json")
        return 1 if failed else 0
    except Exception:
        log.exception("AP saver check failed")
        return 1
    finally:
        store.release("apsaver.lock")


def report(cfg, nights=14):
    """Plain-text summary of the last nights, for pasting into a chat."""
    store = Store(cfg["collector"]["data_dir"])
    history = (store.read("ap-saver-history.json", default=None) or [])[-nights:]
    state = store.read("state", "ap-saver.json", default=None) or {}
    lines = [f"AP saver (log-only): last {len(history)} night(s); window {cfg['ap_saver']['start']}-"
             f"{cfg['ap_saver']['end']} IST, off after {cfg['ap_saver']['zero_checks']} checks with 0 clients"]
    total = 0.0
    for h in history:
        total += h["wh"]
        busy = [r for r in h["rows"] if r["checksWithClientsWhileOff"]]
        lines.append(f"{h['night']}: {h['apsOff']} of {h['aps']} APs would be off, about {h['wh']:.0f} Wh"
                     + (f"; clients appeared on {', '.join(r['name'] for r in busy)}" if busy else ""))
        for r in h["rows"]:
            if r["offAt"]:
                lines.append(f"    {r['name']:30} off {r['offAt'][11:16]}  {r['minutesOff'] // 60:2d} h {r['minutesOff'] % 60:02d} min"
                             f"  max clients while off {r['clientsWhileOff']}")
            else:
                lines.append(f"    {r['name']:30} stays on (unread checks {r['unreadChecks']})")
    if history:
        lines.append(f"Total about {total / 1000:.2f} kWh over {len(history)} night(s)")
    if state.get("night"):
        off = [n for n, e in state.get("aps", {}).items() if e.get("off")]
        lines.append(f"Tonight ({state['night']}, last check {state.get('lastCheck', '-')[11:16]}): "
                     f"{len(off)} would be off" + (f": {', '.join(sorted(off))}" if off else ""))
    return "\n".join(lines)
