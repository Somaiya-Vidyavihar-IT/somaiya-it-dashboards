"""`netmon ntp-set`: which access switches need NTP, and can the saved login configure them?

This module only reads. It logs in with the account that worked on the last run (never another one) and sends
the fixed commands below: show commands, and ping to the NTP servers in the configuration.
"""
import logging

from . import clock, devices
from .ntpclean import clean_config, clean_output
from .ntpselect import switch_type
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
        row["samples"][command] = (clean_config if command in CONFIGURATIONS else clean_output)(text)
    return done("OK so far")
