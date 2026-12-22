"""`netmon ntp-set`: which access switches need NTP, and can the saved login configure them? With --apply: set it.

Without --apply this module only reads. It logs in with the account that worked on the last run (never another one)
and sends the fixed commands below: show commands, and ping to the NTP servers in the configuration.

With --apply (the run, further down) it checks the switches again, lists them with the exact lines per type, asks for
the number of switches, and then hands each switch to ntpapply.apply_one, which changes it. The limits of the
design (2026-12-17-netmon-ntp-tool.md, sections 6 to 8) are kept here: [ntp] enabled, --by, no discovery run, not in
the 45 minutes before 08:00 and 16:30 IST, the VM's clock within 5 s of both servers, only types that passed the
pilot, at most 30 switches (14 in the pilot), 5 at a time (3 in the pilot), no new switch after the first result that
is not Done / Already done / Skipped, after Ctrl+C or in the window (and a switch still before its first change
stops there). Switches from the journal (ntpapply) are listed as "Needs a person" and never touched. A switch held by
apply_one ("Needs a person" with an open session) is offered to the person (r / t / close NAME) after the switches in
progress have finished; the run never closes such a session on its own, and one Ctrl+C never closes it either.

Also here: --check-pilot (the pilot switches 15 minutes after their save), --mark-tested (a type piloted by hand, after
a read-only check of its pilot switch) and --clear-journal (takes one switch off the journal; no switch is touched).
"""
import getpass
import logging
import math
import os
import re
import socket
import struct
import threading
import time
from collections import Counter, deque
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from . import clock, creds, devices, ntpcmd, ntpread
from .ntpclean import clean_config, clean_output, clean_sntp
from .ntpselect import FAMILIES, select, switch_type
from .reports import NTP_TEXT, safe_cell
from .store import Store, stamp
from .sx import PasswordExpired

log = logging.getLogger("netmon.ntpset")

# What the part that will change switches has to read. Collected with --samples, one switch per type.
SAMPLE_COMMANDS = {
    "cisco_s300": ["show privilege", "show clock detail", "show sntp status", "show sntp configuration",
                   "show passwords configuration", "show time-range", "show running-config", "show startup-config"],
    "cisco_ios": ["show privilege", "show clock detail", "show ntp status", "show ntp associations", "show time-range",
                  "show running-config", "show startup-config",
                  "show archive config differences nvram:startup-config system:running-config"],
}
CONFIGURATIONS = {"show running-config", "show startup-config",
                  "show archive config differences nvram:startup-config system:running-config"}
CLEANERS = {**{c: clean_config for c in CONFIGURATIONS}, "show sntp configuration": clean_sntp}
LEVEL_RE = re.compile(r"privilege level is (\d+)", re.I)
SHOWS = {c for cmds in SAMPLE_COMMANDS.values() for c in cmds} | {c for p in SAMPLE_COMMANDS for _, c in clock.COMMANDS[p]}
for _cmd in SHOWS:
    assert _cmd.startswith("show "), f"non read-only command in ntpset: {_cmd}"


def commands(platform, servers):
    return SAMPLE_COMMANDS[platform] + [f"ping {s}" for s in servers]


def allowed(command, servers):
    return command in SHOWS or command in [f"ping {s}" for s in servers]


class ReadOnly:
    """A switch session that refuses to send anything but the commands of this module."""
    def __init__(self, conn, servers):
        self._conn, self._servers = conn, servers

    def send_command(self, command, **kwargs):
        if not allowed(command, self._servers):
            raise ValueError(f"ntp-set does not send this command: {command!r}")
        return self._conn.send_command(command, **kwargs)


def check_one(device, login, cfg, samples=False, lines=False):
    """One switch, as a row of the report. Never raises. login: (user name, password) or None.

    lines (the check of an --apply run): also read the running configuration and put the plan's lines for this
    switch in row["plan"]; a switch whose firmware text or old time lines ntpcmd does not know is "Skipped"."""
    row = {"ip": device["ip"], "hostname": device.get("hostname") or "", "institute": device.get("institute") or "",
           "type": switch_type(device.get("model"), device.get("version")) or "", "result": "", "detail": "",
           "clock": None, "samples": {}}

    def done(result, detail=""):
        row.update(result=result, detail=detail)
        return row
    if not login:
        return done("No saved login", "The password of the login set this switch uses is not stored on this computer")
    try:
        conn = devices._connect(device["platform"], device["ip"], *login, cfg)
    except PasswordExpired:
        return done("Password expired", "The switch insists on a new password (nothing was changed)")
    except Exception as exc:
        return done("Login failed", devices._short_error(exc))
    try:
        row = _read(conn, device["platform"], cfg, samples, row, done)
        if lines and row["result"] == "OK so far":
            _plan_lines(conn, device, cfg, row, done)
        return row
    except Exception as exc:
        return done("Could not read", devices._short_error(exc))
    finally:
        try:
            conn.disconnect()
        except Exception:
            pass


def _read(conn, platform, cfg, samples, row, done):
    if getattr(conn, "password_expired", False) is True:
        return done("Password expired", "The switch asked for a new password and let us in without one")
    if not conn.find_prompt().strip().endswith("#"):
        return done("No admin rights", "The login works but does not reach the # prompt")
    servers, timeout = cfg["ntp"]["servers"], cfg["collector"]["command_timeout"]
    session = ReadOnly(conn, servers)
    level = LEVEL_RE.search(session.send_command("show privilege", read_timeout=timeout) or "")
    if level and level.group(1) != "15":  # a Catalyst shows # from level 2 on
        return done("No admin rights", f"The saved login has privilege level {level.group(1)}, not 15")
    rec = {"warnings": [], "commands": []}
    devices.read_clock_ntp(session, rec, platform, timeout)
    row["clock"] = rec["clock"]
    if rec["warnings"]:
        return done("Could not read", rec["warnings"][0])
    if rec["clock"]["ntp"] == "unknown":
        return done("Could not read", rec["clock"]["detail"])
    for command in commands(platform, servers) if samples else []:
        try:
            text = session.send_command(command, read_timeout=timeout)
        except Exception as exc:  # a switch that stopped answering is not asked again
            return done("OK so far", f"Samples stopped at {command}: {devices._short_error(exc)}")
        row["samples"][command] = CLEANERS.get(command, clean_output)(text)
    return done("OK so far", "" if level else "The switch does not show the privilege level")


def _plan_lines(conn, device, cfg, row, done):
    servers, timeout = cfg["ntp"]["servers"], cfg["collector"]["command_timeout"]
    platform, version = device["platform"], device.get("version") or ""
    try:
        ntpcmd.plan(platform, version, [], servers)
    except ValueError:
        return done("Skipped", "Unusual firmware text")
    running = ReadOnly(conn, servers).send_command("show running-config", read_timeout=timeout) or ""
    if not running.strip() or devices.REJECTED.search("\n".join(running.splitlines()[:3])):
        return done("Could not read", "Could not read the running configuration")
    try:
        plan = ntpcmd.plan(platform, version, ntpread.time_lines(running), servers)
    except ValueError:
        return done("Skipped", "Unusual NTP settings: by hand")
    row["plan"] = {"aging": list(plan.aging), "set": list(plan.set), "save": list(plan.save)}
    return row


WORKERS = 5
MAX_SAMPLES = 20
HEADS = ["Institute", "Switch", "IP", "Type", "Login set", "Result", "Detail", "NTP now", "Servers now", "Clock off by (s)"]


def run(cfg, *, every=False, institutes=(), ips=(), pilot=False, samples=False, apply=False, by="", out=print, env=None):
    """The command. 0 = finished, 1 = nothing done or stopped, 2 = something else is running.

    apply: the change run (see the module text); by: who runs it. env: for tests (see _env)."""
    if apply:
        return _apply(cfg, every, institutes, ips, pilot, by, out, _env(env))
    if not cfg["ntp"]["servers"]:
        out("The NTP tool is not set up: add the NTP servers under [ntp] servers in config.toml.")
        return 1
    store = Store(cfg["collector"]["data_dir"])
    devices_now = (store.read("latest.json", default={}) or {}).get("devices") or []
    if not any(d.get("clock") for d in devices_now):
        out("There is no NTP data yet. Run a full discovery with the updated collector first.")
        return 1
    if store.running():
        out("A discovery run is active. Try again when it finishes.")
        return 2
    journal = _journal(store)
    if journal is None:
        out(f"Warning: {JOURNAL_UNREADABLE} Unfinished switches cannot be listed.")
        journal = {}
    first = _show_unfinished(journal, devices_now, out)
    try:
        chosen, left = select(devices_now, cfg["ntp"], every=every, institutes=institutes, ips=ips, pilot=pilot)
    except ValueError as exc:
        out(str(exc))
        return 1
    chosen = [d for d in chosen if not _unfinished(d, journal)]
    if not chosen and not left:
        out("No switch needs NTP in this selection.")
        return 1
    if samples and len(chosen) > MAX_SAMPLES:
        out(f"--samples is for at most {MAX_SAMPLES} switches; this selection has {len(chosen)}. Use --pilot or --ip.")
        return 1
    if not store.acquire({"action": "ntp-set"}, "ntp.lock"):
        out("Another ntp-set is running. Try again when it finishes.")
        return 2
    try:
        logins = {name: (user, password) for name, user, password in creds.switch_sets(cfg)} if chosen else {}
        rows, stopped = _check_all(chosen, logins, cfg, samples, out)
        rows = first + rows
        for device, why in left:
            rows.append({**_row_head(device), "result": "Not in scope", "detail": why})
        _finish(store, rows, samples, stopped, out)
        return 1 if stopped else 0
    except creds.CredentialError as exc:
        out(str(exc))
        return 1
    finally:
        store.release("ntp.lock")


def _row_head(device):
    return {"ip": device["ip"], "hostname": device.get("hostname") or "", "institute": device.get("institute") or "",
            "type": switch_type(device.get("model"), device.get("version")) or "", "login": device.get("credentialSet") or "",
            "clock": device.get("clock"), "samples": {}}


def _check_all(chosen, logins, cfg, samples, out, lines=False):
    """(rows in the order of chosen, stopped by Ctrl+C). lines: check_one(..., lines=True), for an --apply run."""
    import netmiko.exceptions  # noqa: F401  (a first import inside several threads at once can deadlock)
    done, stopped, jobs = {}, False, {}

    def collect(finished):
        for job in sorted(finished, key=jobs.get):
            device = chosen[jobs[job]]
            try:
                row = job.result()
            except Exception as exc:
                row = {"result": "Could not read", "detail": devices._short_error(exc), "clock": None}
            done[jobs[job]] = row = {**_row_head(device), **row}
            out(f"{len(done)}/{len(chosen)} {row['hostname'] or row['ip']} ({row['ip']}): {row['result']}"
                + (f". {row['detail']}" if row["detail"] else ""))
    check = (lambda d, login, c, s: check_one(d, login, c, s, lines=True)) if lines else check_one
    pool = ThreadPoolExecutor(WORKERS)
    try:
        jobs.update({pool.submit(check, d, logins.get(d.get("credentialSet")), cfg, samples): n for n, d in enumerate(chosen)})
        waiting = set(jobs)
        while waiting:
            # With a timeout: on Windows, Ctrl+C is not noticed while a thread waits without one.
            finished, waiting = wait(waiting, timeout=0.5, return_when=FIRST_COMPLETED)
            collect(finished)
    except KeyboardInterrupt:
        stopped = True
        out("Stopping: waiting for the switches being read now.")
    finally:
        pool.shutdown(cancel_futures=True)
    if stopped:
        collect(job for job, n in jobs.items() if n not in done and not job.cancelled())
    return [done[n] for n in sorted(done)], stopped


def _finish(store, rows, samples, stopped, out):
    report = _new_report(store, "check")
    _write_report(rows, report)
    folder = os.path.dirname(report)
    counts = Counter(r["result"] for r in rows)
    checked = len(rows) - counts["Not in scope"] - counts[PERSON]
    store.audit(f"ntp-check switches={checked} ok={counts['OK so far']} samples={'yes' if samples else 'no'}")
    out("")
    if stopped:
        out("Stopped. The report has only the switches read so far.")
    for result, count in counts.most_common():
        out(f"  {result}: {count}")
    out(f"Report: {report}")
    if samples:
        target = os.path.join(folder, os.path.basename(report)[:-5].replace("check-", "samples-", 1))
        os.makedirs(target, exist_ok=True)
        for row in rows:
            if row["samples"]:
                name = f"{row['type'].replace(' ', '_')}-{row['ip']}.txt"
                with open(os.path.join(target, name), "w", encoding="utf-8") as fh:
                    fh.write("".join(f"===== {command} =====\n{text}\n\n" for command, text in row["samples"].items()))
        out(f"Samples: {target}")
    out("Nothing was changed. Not checked yet: password aging, unsaved changes, time ranges.")


def _new_report(store, kind):
    folder, when = store.path("ntp"), stamp()
    os.makedirs(folder, exist_ok=True)
    report, again = os.path.join(folder, f"{kind}-{when}.xlsx"), 2
    while os.path.exists(report):  # a second run in the same minute
        report, again = os.path.join(folder, f"{kind}-{when}-{again}.xlsx"), again + 1
    return report


def _write_report(rows, path):
    from openpyxl import Workbook
    from openpyxl.styles import Font
    book = Workbook()
    sheet = book.active
    sheet.title = "NTP check"
    sheet.append(HEADS)
    for row in rows:
        now = row["clock"] or {}
        sheet.append([safe_cell(v) for v in (
            row["institute"], row["hostname"], row["ip"], row["type"], row["login"], row["result"], row["detail"],
            NTP_TEXT.get(now.get("ntp"), ""), [s["host"] for s in now.get("servers") or []], now.get("offsetSec"))])
    for cell, width in zip(sheet[1], (30, 32, 16, 14, 10, 18, 50, 22, 40, 16)):
        cell.font = Font(bold=True)
        sheet.column_dimensions[cell.column_letter].width = width
    sheet.freeze_panes = "A2"
    sheet.auto_filter.ref = sheet.dimensions
    book.save(path)


# ======================== the change run (--apply), the pilot, its check (--check-pilot), --mark-tested ========================
PERSON = "Needs a person"
OK_RESULTS = ("Done", "Already done", "Skipped")  # any other result: no new switch starts
CHANGED_RESULTS = ("Done", "Undone", "Works, not saved", PERSON)  # audit.log gets a line for these
MAX_SWITCHES, APPLY_WORKERS = 30, 5
MAX_PILOT, PILOT_WORKERS = 14, 3
QUIET_MINUTES, DISCOVERY_RUNS = 45, ((8, 0), (16, 30))  # IST: no switch starts in the 45 minutes before these runs
VM_MAX_OFFSET_SEC, SNTP_TIMEOUT_SEC, NTP_EPOCH = 5.0, 3.0, 2208988800
LOCK_REFRESH_SECONDS = 60
PILOT_WAIT_MINUTES = 15
TESTED, PILOTS = ("state", "ntp-tested.json"), ("state", "ntp-pilot.json")
JOURNAL_UNREADABLE = "The NTP journal file (state\\ntp-journal.json in the data folder) cannot be read."
IST = timezone(timedelta(hours=5, minutes=30))
BY_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9 ._@-]{0,63}")
TYPE_RE = re.compile(r"(?:%s) \d{1,2}\.\d{1,2}" % "|".join(sorted(set(FAMILIES.values()))))  # what switch_type gives
SERVER_LINE_RE = re.compile(r"(?:sntp|ntp) server (\S+)")
AGING_LINE_RE = re.compile(r"passwords aging (\d+)")
APPLY_HEADS = HEADS + ["Servers before", "Aging before", "Aging now", "Change result", "Remark"]
# why no new switch starts: (for the report's remark, for "Stopped before any change: ...")
STOP_FAILURE = ("no new switch starts after the first result that was not Done, Already done or Skipped",
                "an earlier switch failed")
STOP_CTRL_C = ("stopped with Ctrl+C", "stopped with Ctrl+C")
OWN_LINES = {"configure terminal", "end", "Y", "(Enter)"}  # sent by apply_one; "(hidden)" is a person's typing
ALREADY_SET = "Already done (read now)"  # the live reading shows our main server, synced: not counted, not asked for
SET_NOT_SYNCED = "Our server set, not synced: by hand"  # our main server is there but the switch is not synced: left alone
HOLD_HINT = ("Ctrl+C: the held sessions stay open. To give one up, type close and its name at its prompt; Ctrl+C twice "
             "in a row at the prompt closes them all.")


def _now():
    return datetime.now(timezone.utc)


_sleep = time.sleep


def _env(env=None):
    """What a run takes from the world: the person's answers, the switches, the clock, the NTP servers. Tests replace
    parts of it; the names are looked up now, so a patched module function counts too."""
    parts = {"ask": input, "ask_secret": getpass.getpass, "connect": devices._connect, "sleep": _sleep, "now": _now,
             "offset": sntp_offset}
    parts.update(env or {})
    return SimpleNamespace(**parts)


def _iso(when):
    return when.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _name(row):
    return f"{row['hostname']} ({row['ip']})" if row.get("hostname") else row["ip"]


def _plural(n, one, many):
    return f"{n} {one if n == 1 else many}"


def _ip_key(ip):
    parts = str(ip).split(".")
    return (0, [int(p) for p in parts]) if len(parts) == 4 and all(p.isdigit() for p in parts) else (1, str(ip))


def _unfinished(device, journal):
    """True when any IP of the switch is in the journal."""
    return bool({device.get("ip"), *(device.get("ips") or [])} & set(journal))


def _clock_error(device):
    off = (device.get("clock") or {}).get("offsetSec")
    return math.inf if off is None else abs(off)


def _read_dict(store, parts):
    data = store.read(*parts, default={})
    return data if isinstance(data, dict) else {}


def _journal(store):
    """ntpapply's journal, {ip: {"step", "since", "by"}}; None when the file is there and cannot be read."""
    from . import ntpapply
    with ntpapply._JOURNAL_LOCK:
        data = store.read(*ntpapply.JOURNAL)
        there = os.path.exists(store.path(*ntpapply.JOURNAL))
    if data is None and there or data is not None and not isinstance(data, dict):
        return None
    return data or {}


def _show_unfinished(journal, devices_now, out):
    """Lists the switches of the journal (first, in every check and run) and returns their report rows. Not read here,
    never changed: a person finishes them (runbook)."""
    if not journal:
        return []
    known = {}
    for d in devices_now:
        for ip in [d.get("ip"), *(d.get("ips") or [])]:
            known.setdefault(ip, d)
    out(f"{PERSON}: unfinished from an earlier run; this tool leaves them alone ({len(journal)}):")
    rows = []
    for ip in sorted(journal, key=_ip_key):
        entry = journal[ip] if isinstance(journal[ip], dict) else {}
        row = _row_head({**known.get(ip, {}), "ip": ip})
        remark = f"unfinished at the step '{entry.get('step', '?')}' since {entry.get('since', '?')}, by {entry.get('by') or '?'}"
        out(f"  {_name(row)}: {remark}")
        remark = remark[0].upper() + remark[1:]
        rows.append({**row, "result": PERSON, "detail": remark, "status": PERSON, "remark": remark})
    out("")
    return rows


def quiet_window(now):
    """"" or why no switch may start at `now` (aware): the 45 minutes before a discovery run (08:00 and 16:30 IST)."""
    local = now.astimezone(IST)
    for hour, minute in DISCOVERY_RUNS:
        run_at = local.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if run_at - timedelta(minutes=QUIET_MINUTES) <= local < run_at:
            return (f"It is {local:%H:%M} IST: no switch starts in the {QUIET_MINUTES} minutes before the {hour:02d}:{minute:02d} "
                    f"discovery run. Start again when that run has finished.")
    return ""


def sntp_offset(server, port=123, timeout=SNTP_TIMEOUT_SEC):
    """The server's clock minus the VM's, in seconds: one SNTP query (RFC 4330) over UDP. OSError when there is no
    answer, ValueError when the answer is not a server's answer to this query or the server is not synchronised
    (leap indicator 3, stratum 0 or above 15)."""
    def ntp_time(t):
        return struct.pack("!II", int(t) + NTP_EPOCH, int((t % 1) * 2 ** 32))

    def seconds(raw):
        whole, frac = struct.unpack("!II", raw)
        return whole - NTP_EPOCH + frac / 2 ** 32
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.settimeout(timeout)
        t1 = time.time()
        sent = ntp_time(t1)
        sock.sendto(b"\x23" + b"\0" * 39 + sent, (server, port))  # version 4, mode 3 (client); our time as "transmit"
        data, _ = sock.recvfrom(512)
        t4 = time.time()
    if (len(data) < 48 or data[0] & 7 != 4 or data[0] >> 6 == 3 or not 1 <= data[1] <= 15 or data[24:32] != sent
            or data[40:48] == b"\0" * 8):
        raise ValueError("not a valid NTP answer")
    return ((seconds(data[32:40]) - t1) + (seconds(data[40:48]) - t4)) / 2


def vm_clock_problem(servers, offset):
    """"" when the VM's clock is within 5 s of every server and the servers agree within 5 s; else why not."""
    seen = {}
    for server in servers:
        try:
            seen[server] = float(offset(server))
        except Exception as exc:
            return (f"The NTP server {server} did not answer the VM's time query (UDP 123, {SNTP_TIMEOUT_SEC:g} s): "
                    f"{devices._short_error(exc)}. Nothing was changed.")
        if abs(seen[server]) > VM_MAX_OFFSET_SEC:
            return (f"The VM's clock is {abs(seen[server]):.1f} s {'behind' if seen[server] > 0 else 'ahead of'} {server} "
                    f"(at most {VM_MAX_OFFSET_SEC:g} s). Fix the VM's clock first. Nothing was changed.")
    if seen and max(seen.values()) - min(seen.values()) > VM_MAX_OFFSET_SEC:
        return (f"The NTP servers are {max(seen.values()) - min(seen.values()):.1f} s apart (at most {VM_MAX_OFFSET_SEC:g} s). "
                "Nothing was changed.")
    return ""


class _LockKeeper:
    """Keeps ntp.lock fresh while the run works (a lock older than 2 hours counts as left over), until stop()."""

    def __init__(self, store, name="ntp.lock"):
        self._stop = threading.Event()
        threading.Thread(target=self._run, args=(store, name), name="ntp-lock", daemon=True).start()

    def _run(self, store, name):
        while not self._stop.wait(LOCK_REFRESH_SECONDS):
            store.touch(name)

    def stop(self):
        self._stop.set()


class _SwitchLogs:
    """apply_one's log(ip, kind, text): every line to data\\ntp\\<date>\\<ip>.txt, cleaned by ntpclean. The answer to a
    line the tool sends itself (its reads, the plan's lines, the save and its answer) by the cleaner of that command
    (configurations: clean_config, 'show sntp configuration': clean_sntp, the rest: clean_output); the answer to any
    other line, typed by a person in hold (`show run`, `more flash:...`), by clean_config, the allow list. Sent lines
    and notes by clean_output, so a secret a person types in one line stays out. Also notes the password aging value
    the switch accepted last."""

    def __init__(self, folder, servers):
        from . import ntpapply
        self.folder, self._refused, self.servers = folder, ntpapply.REFUSED_RE, list(servers)
        self._lock, self._last, self._aging = threading.Lock(), {}, {}
        os.makedirs(folder, exist_ok=True)

    def own(self, sent):
        """A line this tool sends itself."""
        if sent in SHOWS or sent in OWN_LINES or sent in [f"ping {s}" for s in self.servers]:
            return True
        return bool(ntpcmd.AGING_OLD_RE.fullmatch(sent)) or ntpcmd.allowed(sent, self.servers, SERVER_LINE_RE.findall(sent))

    def __call__(self, ip, kind, text):
        text = text if isinstance(text, str) else ""
        with self._lock:
            if kind == "sent":
                self._last[ip] = text
                body = clean_output(text)
            elif kind == "answer":
                sent = self._last.get(ip, "")
                body = CLEANERS.get(sent, clean_output)(text) if self.own(sent) else clean_config(text)
                aging = AGING_LINE_RE.fullmatch(sent)
                if aging and not self._refused.search(text):
                    self._aging[ip] = int(aging.group(1))
            else:
                body = clean_output(text)
            when = datetime.now(IST).strftime("%H:%M:%S")
            entry = f"{when} {kind}:\n{body.rstrip()}\n" if "\n" in body.strip() else f"{when} {kind}: {body.strip()}\n"
            with open(os.path.join(self.folder, re.sub(r"[^0-9A-Za-z.-]", "_", ip) + ".txt"), "a", encoding="utf-8") as fh:
                fh.write(entry)

    def aging_now(self, ip, before):
        with self._lock:
            return self._aging.get(ip, before)


def _wait_for(fn, out, *args):
    """fn(*args) in a thread: Ctrl+C must not cut a switch's step in half (a save, a login)."""
    box = {}

    def work():
        try:
            box["value"] = fn(*args)
        except BaseException as exc:  # handed to the caller
            box["error"] = exc
    worker, told = threading.Thread(target=work, daemon=True), False
    worker.start()
    while worker.is_alive():
        try:
            if told:
                told = False
                out("Wait: the switch is answering; this step cannot be stopped half-way.")
            worker.join(0.5)
        except KeyboardInterrupt:
            told = True
    if "error" in box:
        raise box["error"]
    return box.get("value")


def _screen(answer):
    """A held session's answer for the screen, without lines that can carry a secret; a password question at the end
    is shown as it is, so the person knows what is asked."""
    from . import ntpapply
    raw, shown = (answer or "").splitlines(), clean_output(answer or "").splitlines()
    if raw and len(raw) == len(shown) and len(raw[-1]) <= 80 and ntpapply.PASSWORD_QUESTION_RE.search(raw[-1]):
        shown[-1] = raw[-1]
    return shown


def _apply(cfg, every, institutes, ips, pilot, by, out, env):
    ntp = cfg["ntp"]
    if not ntp.get("enabled"):
        out("NTP changes are off: [ntp] enabled is false in config.toml. Nothing was changed.")
        return 1
    if not isinstance(by, str) or not BY_RE.fullmatch(by) or by != by.strip():
        out("Say who runs it: --by NAME (letters, digits, spaces and . _ @ -, at most 64). Nothing was changed.")
        return 1
    store = Store(cfg["collector"]["data_dir"])
    devices_now = (store.read("latest.json", default={}) or {}).get("devices") or []
    if not any(d.get("clock") for d in devices_now):
        out("There is no NTP data yet. Run a full discovery with the updated collector first.")
        return 1
    if store.running():
        out("A discovery run is active. Try again when it finishes. Nothing was changed.")
        return 2
    why = quiet_window(env.now())
    if why:
        out(f"{why} Nothing was changed.")
        return 2
    if not store.acquire({"action": "ntp-set", "apply": True, "by": by}, "ntp.lock"):
        out("Another ntp-set is running. Try again when it finishes.")
        return 2
    keeper = job = None
    try:
        keeper = _LockKeeper(store)
        job = _Run(cfg, store, devices_now, by, pilot, out, env)
        return job.go(every, institutes, ips)
    except creds.CredentialError as exc:
        out(str(exc))
        return 1
    except KeyboardInterrupt:  # before the change; the change loop and the hold handle Ctrl+C themselves
        changed = job is not None and job.end in ("changing", "finished", "stopped")
        out("Stopped with Ctrl+C. " + ("Every held session is closed; see audit.log and the journal." if changed
                                       else "Nothing was changed."))
        return 1
    finally:
        try:
            if job is not None:
                job.close_held()
        finally:
            if keeper is not None:
                keeper.stop()
            store.release("ntp.lock")


class _Run:
    """One --apply run, after the refusals that need no lock."""

    def __init__(self, cfg, store, devices_now, by, pilot, out, env):
        self.cfg, self.store, self.devices, self.by, self.pilot, self.out, self.env = cfg, store, devices_now, by, pilot, out, env
        self.ntp = cfg["ntp"]
        self.limit, self.workers = (MAX_PILOT, PILOT_WORKERS) if pilot else (MAX_SWITCHES, APPLY_WORKERS)
        self.started_at = datetime.now(timezone.utc)
        self.rows, self.ready, self.by_ip, self.logins = [], [], {}, {}
        self.results, self._results_lock = {}, threading.Lock()  # index into self.ready -> Outcome, from the worker threads
        self._record_lock = threading.Lock()
        self.open = []  # held sessions not closed yet
        self.stop, self.stop_why = threading.Event(), None  # shared with apply_one; why: one of STOP_*
        self.answers = {}  # index -> the last answer typed in hold
        self.logs, self.selected, self.end, self.ended_all = None, 0, "refused", False
        self.report = None

    # ----- the whole run -----
    def go(self, every, institutes, ips):
        try:
            return self._go(every, institutes, ips)
        finally:
            self.audit_run()

    def _go(self, every, institutes, ips):
        out = self.out
        problem = vm_clock_problem(self.ntp["servers"], self.env.offset)
        if problem:
            self.end = "vm-clock"
            out(problem)
            return 1
        out(f"The VM's clock agrees with both NTP servers (within {VM_MAX_OFFSET_SEC:g} s).")
        journal = _journal(self.store)
        if journal is None:
            self.end = "journal"
            out(f"{JOURNAL_UNREADABLE} A person must look at it first. Nothing was changed.")
            return 1
        first = _show_unfinished(journal, self.devices, out)
        tested = _read_dict(self.store, TESTED)
        if self.pilot:  # a type whose pilot waits for its check is not piloted again
            pilots = _read_dict(self.store, PILOTS)
            waiting = sorted(set(pilots) - set(tested))
            if waiting:
                out(f"Waiting for ntp-set --check-pilot, not taken again: {', '.join(waiting)}")
            tested = {**pilots, **tested}
        try:
            chosen, left = self.select(journal, tested, every, institutes, ips)
        except ValueError as exc:
            out(str(exc))
            return 1
        self.selected, self.by_ip = len(chosen), {d["ip"]: d for d in chosen}
        if not chosen:
            self.end = "none-selected"
            out("Every type has passed the pilot or waits for a person." if self.pilot else "No switch needs NTP in this selection.")
            return 1
        self.logins = {name: (user, password) for name, user, password in creds.switch_sets(self.cfg)}
        out(f"Checking the {_plural(len(chosen), 'switch', 'switches')} again (read-only):")
        rows, stopped = _check_all(chosen, self.logins, self.cfg, False, out, lines=True)
        if stopped:
            self.end = "stopped-in-check"
            out("Stopped during the check. Nothing was changed.")
            return 1
        self.sort(rows, tested)
        self.rows = first + rows + [{**_row_head(d), "result": "Not in scope", "detail": why} for d, why in left]
        self.show_list()
        if not self.ready:
            self.end = "none-ready"
            out("No switch is ready. Nothing was changed.")
            self.write_report()
            return 1
        if not self.confirm():
            self.end = "not-confirmed"
            out("Stopped. Nothing was changed.")
            self.write_report()
            return 1
        self.end = "changing"
        try:
            self.change()
            self.calm(self.hold)
            started_all = len(self.results) == len(self.ready)
            self.end = "finished" if started_all else "stopped"
        finally:  # the change has started: the report is written whatever ends the run (a Ctrl+C included)
            if self.end == "changing":
                self.end = "stopped"
            self.write_report_always()
        return 0 if started_all and all(o.result in OK_RESULTS for o in self.results.values()) else 1

    def select(self, journal, tested, every, institutes, ips):
        if self.pilot:  # one switch per type that has not passed, the right clocks first
            fresh = [d for d in self.devices if not _unfinished(d, journal)]
            chosen, _ = select(fresh, self.ntp, pilot=True)
            chosen = [d for d in chosen if switch_type(d.get("model"), d.get("version")) not in tested]
            return sorted(chosen, key=_clock_error), []
        chosen, left = select(self.devices, self.ntp, every=every, institutes=institutes, ips=ips)
        return [d for d in chosen if not _unfinished(d, journal)], left

    def sort(self, rows, tested):
        ready = []
        for row in rows:
            row.update(status="Not started", remark="")
            if row["result"] != "OK so far" or not row.get("plan"):
                row["status"] = "Not ready"
            elif any(x.get("host") == self.ntp["servers"][0] for x in (row.get("clock") or {}).get("servers") or []):
                # the live reading, not the snapshot: our main server is on the switch; a person looks at one not synced
                row["status"] = ALREADY_SET if (row.get("clock") or {}).get("ntp") == "synced" else SET_NOT_SYNCED
            elif not self.pilot and row["type"] not in tested:
                row["status"] = "Type not piloted yet"
            else:
                ready.append(row)
        self.ready = ready[:self.limit]
        for row in ready[self.limit:]:
            row["status"] = "Next run"

    def show_list(self):
        out, rows = self.out, [r for r in self.rows if r.get("status") not in (None, PERSON)]
        out("")
        for status, title in (("Not ready", "Not ready, left alone"), (ALREADY_SET, "Already set, read just now, left alone"),
                              (SET_NOT_SYNCED, f"{SET_NOT_SYNCED}, left alone"), ("Type not piloted yet", "Type not piloted yet, left alone"),
                              ("Next run", f"Next run: more than {self.limit} are ready, these wait")):
            these = [r for r in rows if r["status"] == status]
            if these:
                out(f"{title} ({len(these)}):")
                for r in these:
                    why = f": {r['result']}" + (f". {r['detail']}" if r["detail"] else "") if status == "Not ready" else ""
                    out(f"  {_name(r)} {r['type']}{why}")
        out(f"Ready for this run{' (pilot: one switch per type)' if self.pilot else ''} ({len(self.ready)}):")
        for r in self.ready:
            out(f"  {_name(r)} {r['type']}")
        groups = {}
        for r in self.ready:
            plan = r["plan"]
            groups.setdefault((r["type"], tuple(plan["aging"]), tuple(plan["set"]), tuple(plan["save"])), []).append(r)
        if groups:
            out("")
            out("The lines per type, in configuration mode; each one is checked before it is sent:")
        for (kind, aging, set_, save), these in groups.items():
            out(f"  {kind}: {', '.join(r['hostname'] or r['ip'] for r in these)}")
            if aging:
                out("    first, only where password aging is on, then saved:")
                for line in aging:
                    out(f"      {line}")
            out("    then:" if aging else "    first:")
            for line in set_:
                out(f"      {line}")
            out("    at the end, after the switch is synchronised and a new login works:")
            for line in save:
                out(f"      {line}")
        skipped = len([r for r in rows if r["status"] in ("Not ready", "Type not piloted yet", ALREADY_SET, SET_NOT_SYNCED)])
        waiting = len([r for r in rows if r["status"] == "Next run"])
        out("")
        out(f"{_plural(len(self.ready), 'switch is', 'switches are')} ready, {skipped} {'is' if skipped == 1 else 'are'} skipped.")
        if waiting:
            out(f"{waiting} more {'waits' if waiting == 1 else 'wait'} for the next run.")
        if self.ready:
            out(f"Password aging will be turned off (where it is on) and NTP set on {_plural(len(self.ready), 'switch', 'switches')}.")

    def confirm(self):
        n = len(self.ready)
        try:
            answer = self.env.ask(f"Type {n} to start, or anything else to stop: ")
        except (EOFError, KeyboardInterrupt):
            return False
        return isinstance(answer, str) and answer.strip() == str(n)

    # ----- changing -----
    def halt(self, why):
        """No new switch from now on, and apply_one stops a switch that has not changed anything yet."""
        with self._results_lock:
            if not self.stop.is_set():
                self.stop_why = why
                self.stop.set()

    def change(self):
        """Every ready switch through apply_one, `workers` at a time. Records (report row, audit line, pilot record)
        are written by the worker threads, which Ctrl+C never reaches; this loop only starts switches and prints."""
        from . import ntpapply
        out, total, stop = self.out, len(self.ready), self.stop
        self.logs = _SwitchLogs(self.store.path("ntp", stamp(self.started_at)[:8]), self.ntp["servers"])
        queue, futures, shown = deque(range(total)), [], set()
        interrupts, told, failure_told = 0, 0, False

        def job(n):
            row = self.ready[n]
            device = self.by_ip[row["ip"]]
            try:
                outcome = ntpapply.apply_one(device, self.logins.get(device.get("credentialSet")), self.cfg, stop, self.logs,
                                             connect=self.env.connect, sleep=self.env.sleep, now=self.env.now, by=self.by,
                                             shown=row["plan"])  # the lines shown and approved: a new plan must match
            except Exception as exc:  # apply_one never raises; if it ever does, a person must look
                outcome = ntpapply.Outcome(PERSON, f"The run stopped on an error: {devices._short_error(exc)}")
            if outcome.held is not None:
                self.open.append(outcome.held)
            with self._results_lock:
                if outcome.result not in OK_RESULTS and not stop.is_set():
                    self.stop_why = STOP_FAILURE
                    stop.set()  # before the result is seen: no switch can start after it
                if outcome.result == "Skipped" and outcome.detail == ntpapply.STOPPED and self.stop_why:
                    outcome = replace(outcome, detail=f"{ntpapply.STOPPED}: {self.stop_why[1]}")
            self.record(row, outcome)
            with self._results_lock:
                self.results[n] = outcome

        def new_results():
            with self._results_lock:
                return sorted(set(self.results) - shown)

        def start_one():
            """Submits the next switch unless a stop reason exists, checked under the lock the workers set it under."""
            with self._results_lock:
                if stop.is_set():
                    return False
                futures.append(pool.submit(job, queue.popleft()))
                return True
        out("")
        out(f"Changing {_plural(total, 'switch', 'switches')}, {self.workers} at a time. Ctrl+C: no new switch starts; "
            "the switches in progress finish.")
        pool = ThreadPoolExecutor(self.workers)
        try:
            while True:
                try:
                    if interrupts > told:
                        told = interrupts
                        busy = sum(not f.done() for f in futures)
                        out(f"Ctrl+C: no new switch starts. Waiting for the {_plural(busy, 'switch', 'switches')} in progress: "
                            "one that has changed nothing yet stops, one that was changed is always finished (up to about "
                            "25 minutes)." if told == 1 else
                            "Still waiting for the switches in progress: they cannot be stopped half-way.")
                    for n in new_results():
                        shown.add(n)
                        self.ended(n, f"{len(shown)}/{total} ")
                        if self.results[n].result not in OK_RESULTS and not failure_told:
                            failure_told = True
                            out("No new switch starts after this result. The switches in progress finish; one that has "
                                "changed nothing yet stops.")
                    if not stop.is_set():
                        why = quiet_window(self.env.now())
                        if why:
                            self.halt((why, "the 45 minutes before a discovery run began"))
                            out(f"No new switch starts: {why}")
                    busy = sum(not f.done() for f in futures)
                    if queue and busy < self.workers and start_one():
                        continue
                    if not busy and not new_results():
                        break
                    pending = [f for f in futures if not f.done()]
                    if pending:  # with a timeout: on Windows, Ctrl+C is not noticed while a thread waits without one
                        wait(pending, timeout=0.5, return_when=FIRST_COMPLETED)
                except KeyboardInterrupt:
                    self.halt(STOP_CTRL_C)
                    interrupts += 1
        except BaseException:  # an error in this loop: no switch that is still reading may begin to change
            self.halt(("stopped by an error in the run", "stopped by an error in the run"))
            raise
        finally:
            while any(not f.done() for f in futures):
                try:
                    wait(futures, timeout=0.5)
                except KeyboardInterrupt:
                    self.halt(STOP_CTRL_C)
            pool.shutdown()
            for n, row in enumerate(self.ready):
                if n not in self.results:
                    row["remark"] = f"Not started: {self.stop_why[0]}" if self.stop_why else "Not started"
        try:  # results that came in while the loop was being left; they are recorded already
            for n in new_results():
                shown.add(n)
                self.ended(n, "")
        except KeyboardInterrupt:
            pass

    def ended(self, n, prefix):
        """Prints a switch's result (it is already recorded)."""
        row, outcome = self.ready[n], self.results[n]
        self.out(f"{prefix}{_name(row)} {row['type']}: {outcome.result}" + (f". {outcome.detail}" if outcome.detail else ""))

    def record(self, row, outcome):
        """The report row, the audit line and the pilot record of one result. Called in a thread, never by the loop."""
        with self._record_lock:
            row.update(status=outcome.result, remark=outcome.detail, servers_before=list(outcome.servers_before or []),
                       aging_before=outcome.aging_before, aging_now=self.logs.aging_now(row["ip"], outcome.aging_before))
            if self.pilot and outcome.result == "Done":
                device, pilots = self.by_ip[row["ip"]], _read_dict(self.store, PILOTS)
                pilots[row["type"]] = {"ip": device["ip"], "hostname": device.get("hostname") or "",
                                       "platform": device["platform"], "credentialSet": device.get("credentialSet") or "",
                                       "savedAt": _iso(self.env.now()), "by": self.by}
                self.store.write(pilots, *PILOTS)
            if outcome.result in CHANGED_RESULTS or outcome.result == "Skipped" and "put back" in outcome.detail:
                self.store.audit(f'ntp-switch ip={row["ip"]} type={row["type"].replace(" ", "_")} result="{outcome.result}" '
                                 f'by="{self.by}"')

    # ----- hold -----
    def calm(self, fn):
        """fn(), again after a Ctrl+C while a held session is open (fn must be safe to repeat): one Ctrl+C anywhere
        only prints the hint. Without a held session a Ctrl+C goes on as usual."""
        hint = False
        while True:
            try:
                if hint:
                    hint = False
                    self.out(HOLD_HINT)
                return fn()
            except KeyboardInterrupt:
                if not self.open:
                    raise
                hint = True

    def hold(self):
        """One held switch at a time, after the switches in progress have finished. Only `close NAME` gives a session up
        (or the end of the input, or Ctrl+C twice in a row at the prompt: then every held session is closed and the run
        ends). Whatever changes a result (r, close) is done in a thread, so a Ctrl+C cannot leave it half-way."""
        for n in sorted(self.results):
            while self.results[n].held is not None and not self.ended_all:
                self.hold_one(n)

    def hold_one(self, n):
        from . import ntpapply
        out, row, outcome = self.out, self.ready[n], self.results[n]
        held, name = outcome.held, row["hostname"] or row["ip"]
        out("")
        out(f"{PERSON}: {_name(row)}")
        out(f"  Result: {outcome.result}. {outcome.detail}")
        out("  The first session to this switch is still open. This tool never closes it on its own: it may be the only way in.")
        out("  r            try the login again; if it works, the switch is checked and saved")
        out("  t            type one line on the open session")
        out(f"  close {name}  give up the session (the switch stays in the journal as {PERSON})")
        ctrl_c = 0
        while True:
            try:
                choice = self.env.ask(f"Choice for {name} (r, t or close {name}): ")
            except KeyboardInterrupt:
                ctrl_c += 1
                if ctrl_c < 2:
                    out(f"Ctrl+C: the session stays open. To give it up, type close {name}. "
                        "Press Ctrl+C again to close every held session and end.")
                    continue
                out("Closing every held session and ending.")
                return self.end_hold()
            except EOFError:
                out("No more input: closing every held session and ending.")
                return self.end_hold()
            ctrl_c, choice = 0, (choice or "").strip()
            if choice == "r":
                if not _wait_for(held.retry_login, out):
                    out("The login still fails. The session stays open.")
                    continue
                out(f"The login works again: checking and saving {name} ...")
                try:
                    _wait_for(self.finish, out, n, held)
                except ntpapply.HoldError as exc:
                    out(f"Not saved: {exc}. The session stays open.")
                    continue
                return self.ended(n, "")
            if choice == "t":
                last = self.answers.get(n, "")
                tail = last.rstrip().splitlines()[-1] if last.strip() else ""
                ask = self.env.ask_secret if ntpapply.PASSWORD_QUESTION_RE.search(tail) else self.env.ask
                try:
                    line = ask(f"Line to send to {name}: ")
                except KeyboardInterrupt:
                    out("Nothing was sent.")
                    continue
                except EOFError:
                    out("No more input: closing every held session and ending.")
                    return self.end_hold()
                for text in _screen(_wait_for(self.send, out, n, held, line or "")):
                    out(text)
                continue
            if choice == f"close {name}":
                _wait_for(self.give_up, out, n, held)
                return out(f"Closed. {name} stays in the journal as {PERSON}: finish it by hand (see the runbook).")
            out(f"To give up the session, type close and the exact switch name: close {name}" if choice.startswith("close")
                else f"Type r, t or close {name}.")

    def finish(self, n, held):
        """r after the login works again (in a thread): the save and its check; the new result is recorded."""
        new = held.finish_run()
        self.close(held)  # the run took the session over; this ends the old keep-alive
        if new.held is not None:
            self.open.append(new.held)
        self.record(self.ready[n], new)
        self.results[n] = new

    def send(self, n, held, line):
        self.answers[n] = held.send(line) or ""
        return self.answers[n]

    def give_up(self, n, held):
        self.close(held)
        self.results[n] = replace(self.results[n], held=None)

    def end_hold(self):
        self.ended_all = True
        _wait_for(self.close_held, self.out)

    def close(self, held):
        try:
            held.close()
        except Exception as exc:
            log.warning("Closing a held session: %s", devices._short_error(exc))
        if held in self.open:
            self.open.remove(held)

    def close_held(self):
        for held in list(self.open):
            self.close(held)

    # ----- records -----
    def write_report_always(self):
        """The report, once, even if Ctrl+C comes while it is being written."""
        for _ in range(3):
            try:
                return self.write_report()
            except KeyboardInterrupt:
                pass
        return self.write_report()

    def write_report(self):
        if self.report is None:  # a repeat after a Ctrl+C keeps the file it has
            report = _new_report(self.store, "apply")
            _write_apply_report(self.rows, report)
            self.report = report
        report = self.report
        counts = Counter(r.get("status") or r["result"] for r in self.rows)
        self.out("")
        for result, count in counts.most_common():
            self.out(f"  {result}: {count}")
        self.out(f"Report: {report}")
        if self.logs:
            self.out(f"Commands and answers per switch: {self.logs.folder}")

    def audit_run(self):
        counts = Counter(o.result for o in self.results.values())
        names = {"Done": "done", "Already done": "already", "Skipped": "skipped", "Undone": "undone",
                 "Works, not saved": "not-saved", PERSON: "person"}
        self.store.audit(f'ntp-apply by="{self.by}" pilot={"yes" if self.pilot else "no"} start={_iso(self.started_at)} '
                         f"selected={self.selected} ready={len(self.ready)} started={len(self.results)} "
                         + " ".join(f"{v}={counts[k]}" for k, v in names.items()) + f" end={self.end}")


def _write_apply_report(rows, path):
    from openpyxl import Workbook
    from openpyxl.styles import Font
    book = Workbook()
    sheet = book.active
    sheet.title = "NTP changes"
    sheet.append(APPLY_HEADS)
    for row in rows:
        now = row.get("clock") or {}
        sheet.append([safe_cell(v) for v in (
            row.get("institute"), row.get("hostname"), row.get("ip"), row.get("type"), row.get("login"), row.get("result"),
            row.get("detail"), NTP_TEXT.get(now.get("ntp"), ""), [s["host"] for s in now.get("servers") or []],
            now.get("offsetSec"), list(row.get("servers_before") or []), row.get("aging_before"), row.get("aging_now"),
            row.get("status"), row.get("remark"))])
    for cell, width in zip(sheet[1], (30, 32, 16, 14, 10, 18, 50, 22, 40, 16, 40, 12, 12, 18, 60)):
        cell.font = Font(bold=True)
        sheet.column_dimensions[cell.column_letter].width = width
    sheet.freeze_panes = "A2"
    sheet.auto_filter.ref = sheet.dimensions
    book.save(path)


# ----- the pilot's check, and types piloted by hand -----
def check_pilot(cfg, *, out=print, env=None):
    """15 minutes or more after a pilot switch was saved: read it again (read-only, a new login) and record its type as
    tested when it is synchronised to our server, its saved configuration has our servers, and the new login works."""
    env, ntp = _env(env), cfg["ntp"]
    if not ntp.get("enabled"):
        out("NTP changes are off: [ntp] enabled is false in config.toml.")
        return 1
    store = Store(cfg["collector"]["data_dir"])
    pilots = _read_dict(store, PILOTS)
    if not pilots:
        out("No pilot switch waits for its check. Run ntp-set --pilot --apply --by NAME first.")
        return 1
    if store.running():
        out("A discovery run is active. Try again when it finishes.")
        return 2
    if not store.acquire({"action": "ntp-set", "check": "pilot"}, "ntp.lock"):
        out("Another ntp-set is running. Try again when it finishes.")
        return 2
    try:
        logins = {name: (user, password) for name, user, password in creds.switch_sets(cfg)}
        tested, now, checked, passed = _read_dict(store, TESTED), env.now(), 0, 0
        for kind in sorted(pilots):
            rec = pilots[kind] if isinstance(pilots[kind], dict) else {}
            label = f"{kind} {_name({'ip': rec.get('ip') or '?', 'hostname': rec.get('hostname')})}"
            try:
                saved = datetime.strptime(rec.get("savedAt") or "", "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
            except ValueError:
                out(f"{label}: the pilot record has no save time. Run the pilot for this type again.")
                continue
            age = (now - saved).total_seconds() / 60
            if age < PILOT_WAIT_MINUTES:
                out(f"{label}: saved {max(int(age), 0)} minutes ago; check again in {math.ceil(PILOT_WAIT_MINUTES - age)} minutes.")
                continue
            checked += 1
            ok, why = _pilot_check_one(rec, logins.get(rec.get("credentialSet")), cfg, env)
            what = f'type={kind.replace(" ", "_")} ip={rec.get("ip")} by="{rec.get("by") or ""}"'
            if not ok:
                store.audit(f"ntp-pilot-failed {what}")
                out(f"{label}: not passed: {why}. {kind} stays untested; the switch stays on the pilot list.")
                continue
            passed += 1
            tested[kind] = {"by": rec.get("by") or "", "at": _iso(now), "how": "pilot"}
            pilots.pop(kind)
            store.write(tested, *TESTED)
            store.write(pilots, *PILOTS)
            store.audit(f"ntp-pilot-passed {what}")
            out(f"{label}: passed. Normal runs now take {kind}.")
        if not checked:
            out(f"Nothing was checked yet: the check needs {PILOT_WAIT_MINUTES} minutes after the save.")
        return 0 if checked and passed == checked else 1
    except creds.CredentialError as exc:
        out(str(exc))
        return 1
    finally:
        store.release("ntp.lock")


def _pilot_check_one(rec, login, cfg, env, sync_to=None):
    """(True, "") or (False, why). Read-only, a new login with the saved account. sync_to: the servers it must be
    synchronised to (default: either of ours)."""
    servers, timeout, platform = cfg["ntp"]["servers"], cfg["collector"]["command_timeout"], rec.get("platform")
    if platform not in SAMPLE_COMMANDS or not rec.get("ip"):
        return False, "The pilot record does not say which switch this is"
    if not login:
        return False, "No saved login for this switch"
    try:
        conn = env.connect(platform, rec["ip"], *login, cfg)
    except PasswordExpired:
        return False, "The new login asks for a new password"
    except Exception as exc:
        return False, f"The new login failed: {devices._short_error(exc)}"
    try:
        if getattr(conn, "password_expired", False) is True:
            return False, "The new login asks for a new password"
        if not (conn.find_prompt() or "").strip().endswith("#"):
            return False, "The new login does not reach the # prompt"
        session = ReadOnly(conn, servers)
        level = LEVEL_RE.search(session.send_command("show privilege", read_timeout=timeout) or "")
        if level and level.group(1) != "15":
            return False, f"The new login has privilege level {level.group(1)}, not 15"
        record, status, assoc = _read_clock(session, platform, timeout, env.now)
        ok, why = ntpread.synced(platform, status, assoc, sync_to or servers, record, env.now())
        if not ok:
            return False, f"Not synchronised: {why}"
        startup = session.send_command("show startup-config", read_timeout=timeout) or ""
        saved = {m.group(1) for m in (SERVER_LINE_RE.match(line) for line in ntpread.time_lines(startup)) if m}
        if not set(servers) <= saved:
            return False, "The saved configuration does not have our NTP servers"
        return True, ""
    except Exception as exc:
        return False, f"Could not read: {devices._short_error(exc)}"
    finally:
        try:
            conn.disconnect()
        except Exception:
            pass


def _read_clock(session, platform, timeout, now):
    """clock.COMMANDS read as ntpapply reads them: (record, status text, associations or servers text)."""
    answers, at = {}, None
    for key, cmd in clock.COMMANDS[platform]:
        if platform == "cisco_s300" and key == "servers" and not clock.wants_config(answers.get("status")):
            continue
        before = now()
        text = clock.drop_keys(session.send_command(cmd, read_timeout=timeout) or "")
        if key == "clock":
            at = before + (now() - before) / 2
        answers[key] = None if devices.REJECTED.search("\n".join(text.splitlines()[:3])) else text
    return clock.build_record(platform, answers, at or now()), answers.get("status"), answers.get("servers")


def mark_tested(cfg, kind, by, *, ip="", out=print, env=None):
    """Record a type piloted by hand (Amey's rule, 18 Dec: the team pilots by hand). Changes no switch.

    ip: the switch piloted by hand. The type must be on the dashboard (latest.json) and be that switch's type; the switch
    is read first, read-only with a new login (as --check-pilot): synchronised to our main server, our servers in the
    saved configuration, # at level 15. Then the person types how many switches on the dashboard have the type."""
    env = _env(env)
    if not isinstance(kind, str) or not TYPE_RE.fullmatch(kind):
        out(f"Not a switch type: {kind!r}. Write it as the reports show it, the model family and the firmware, "
            'e.g. "CBS350 3.5".')
        return 1
    if not isinstance(by, str) or not BY_RE.fullmatch(by) or by != by.strip():
        out("Say who piloted it: --by NAME (letters, digits, spaces and . _ @ -, at most 64).")
        return 1
    store = Store(cfg["collector"]["data_dir"])
    devices_now = (store.read("latest.json", default={}) or {}).get("devices") or []
    count = sum(switch_type(d.get("model"), d.get("version")) == kind for d in devices_now)
    if not count:
        out(f'No switch on the dashboard is a {kind}. Write the type as the reports show it, e.g. "CBS350 3.5". '
            "Nothing was recorded.")
        return 1
    device = next((d for d in devices_now if ip and ip in [d.get("ip"), *(d.get("ips") or [])]), None)
    if device is None:
        out(f"No switch on the dashboard has the IP {ip}. Nothing was recorded.")
        return 1
    name, its = _name(_row_head(device)), switch_type(device.get("model"), device.get("version"))
    if its != kind:
        out(f"{name} is a {its or 'switch of a model or firmware the tool does not support'}, not {kind}. Give the IP of the "
            "switch piloted by hand. Nothing was recorded.")
        return 1
    if store.running():
        out("A discovery run is active. Try again when it finishes.")
        return 2
    if not store.acquire({"action": "ntp-set", "mark-tested": kind}, "ntp.lock"):  # one writer of ntp-tested.json
        out("Another ntp-set is running. Try again when it finishes.")
        return 2
    try:
        logins = {set_name: (user, password) for set_name, user, password in creds.switch_sets(cfg)}
        main = cfg["ntp"]["servers"][0]
        out(f"Reading {name} (read-only, a new login) ...")
        rec = {"ip": device["ip"], "platform": device.get("platform")}
        ok, why = _pilot_check_one(rec, logins.get(device.get("credentialSet")), cfg, env, sync_to=[main])
        if not ok:
            out(f"{name} {kind}: not passed: {why}. {kind} is not recorded as tested. Nothing was recorded.")
            return 1
        out(f"{name} {kind}: synchronised to our main NTP server {main}, our NTP servers are in the saved configuration, "
            "a new login reaches # at level 15.")
        out(f"{_plural(count, 'switch', 'switches')} on the dashboard {'is' if count == 1 else 'are'} {kind}: normal runs "
            f"take {'it' if count == 1 else 'them'} once it is recorded.")
        try:
            answer = env.ask(f"Type {count} to record {kind} as tested, or anything else to stop: ")
        except (EOFError, KeyboardInterrupt):
            answer = None
        if not isinstance(answer, str) or answer.strip() != str(count):
            out("Nothing was recorded.")
            return 1
        tested = _read_dict(store, TESTED)
        before = tested.get(kind)
        tested[kind] = {"by": by, "at": _iso(env.now()), "how": "by hand", "ip": device["ip"]}
        store.write(tested, *TESTED)
        store.audit(f'ntp-mark-tested type={kind.replace(" ", "_")} by="{by}"')
    except creds.CredentialError as exc:
        out(str(exc))
        return 1
    finally:
        store.release("ntp.lock")
    out(f"{kind} is recorded as tested by hand, by {by}." + (" This replaces the earlier record." if before else "")
        + f" Normal runs now take {kind}.")
    return 0


def clear_journal(cfg, ip, by, *, out=print, env=None):
    """Takes one switch off the journal (the tool's list of unfinished switches), after a person finished it by hand.
    Never touches the switch. The person types the switch's name to confirm. Not while another ntp-set runs."""
    from . import ntpapply
    env = _env(env)
    if not isinstance(by, str) or not BY_RE.fullmatch(by) or by != by.strip():
        out("Say who runs it: --by NAME (letters, digits, spaces and . _ @ -, at most 64). Nothing was removed.")
        return 1
    store = Store(cfg["collector"]["data_dir"])
    if not store.acquire({"action": "ntp-set", "clear-journal": ip}, "ntp.lock"):
        out(("An ntp-set --apply run is active" if store.ntp_changing() else "Another ntp-set is running")
            + ". Try again when it finishes. Nothing was removed.")
        return 2
    try:
        journal = _journal(store)
        if journal is None:
            out(f"{JOURNAL_UNREADABLE} A person must look at it first. Nothing was removed.")
            return 1
        if ip not in journal:
            listed = f"The list has: {', '.join(sorted(journal, key=_ip_key))}." if journal else "The list is empty."
            out(f"{ip} is not in the tool's list of unfinished switches. {listed} Nothing was removed.")
            return 1
        devices_now = (store.read("latest.json", default={}) or {}).get("devices") or []
        device = next((d for d in devices_now if ip in [d.get("ip"), *(d.get("ips") or [])]), {})
        switch = device.get("hostname") or ip
        entry = journal[ip] if isinstance(journal[ip], dict) else {}
        label = _name({"ip": ip, "hostname": device.get("hostname")})
        out(f"{label}: unfinished at the step '{entry.get('step', '?')}' since {entry.get('since', '?')}, "
            f"by {entry.get('by') or '?'}")
        out("Removing it only takes it off the tool's list; the switch is not touched. Remove it only after the switch was "
            "finished by hand.")
        try:
            answer = env.ask("Type the switch name to remove it from the tool's list: ")
        except (EOFError, KeyboardInterrupt):
            answer = None
        if not isinstance(answer, str) or answer.strip() != switch:
            out("Nothing was removed.")
            return 1
        with ntpapply._JOURNAL_LOCK:
            data = store.read(*ntpapply.JOURNAL)
            if not isinstance(data, dict) or ip not in data:
                out("The journal changed meanwhile. Nothing was removed.")
                return 1
            data.pop(ip)
            store.write(data, *ntpapply.JOURNAL)
        store.audit(f'ntp-journal-clear ip={ip} by="{by}"')
        out(f"{label} is removed from the tool's list. The next check reads it again like any other switch.")
        return 0
    finally:
        store.release("ntp.lock")
