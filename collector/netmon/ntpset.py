"""`netmon ntp-set`: which access switches need NTP, and can the saved login configure them?

This module only reads. It logs in with the account that worked on the last run (never another one) and sends
the fixed commands below: show commands, and ping to the NTP servers in the configuration.
"""
import logging
import os
import re
from collections import Counter
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait

from . import clock, creds, devices
from .ntpclean import clean_config, clean_output, clean_sntp
from .ntpselect import select, switch_type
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


def check_one(device, login, cfg, samples=False):
    """One switch, as a row of the report. Never raises. login: (user name, password) or None."""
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
        return _read(conn, device["platform"], cfg, samples, row, done)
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


WORKERS = 5
MAX_SAMPLES = 20
HEADS = ["Institute", "Switch", "IP", "Type", "Login set", "Result", "Detail", "NTP now", "Servers now", "Clock off by (s)"]


def run(cfg, *, every=False, institutes=(), ips=(), pilot=False, samples=False, out=print):
    """The command. 0 = finished, 1 = nothing done or stopped, 2 = something else is running."""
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
    try:
        chosen, left = select(devices_now, cfg["ntp"], every=every, institutes=institutes, ips=ips, pilot=pilot)
    except ValueError as exc:
        out(str(exc))
        return 1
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


def _check_all(chosen, logins, cfg, samples, out):
    """(rows in the order of chosen, stopped by Ctrl+C)"""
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
    pool = ThreadPoolExecutor(WORKERS)
    try:
        jobs.update({pool.submit(check_one, d, logins.get(d.get("credentialSet")), cfg, samples): n for n, d in enumerate(chosen)})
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
    folder, when = store.path("ntp"), stamp()
    os.makedirs(folder, exist_ok=True)
    report, again = os.path.join(folder, f"check-{when}.xlsx"), 2
    while os.path.exists(report):  # a second run in the same minute
        report, again = os.path.join(folder, f"check-{when}-{again}.xlsx"), again + 1
    _write_report(rows, report)
    counts = Counter(r["result"] for r in rows)
    checked = len(rows) - counts["Not in scope"]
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
