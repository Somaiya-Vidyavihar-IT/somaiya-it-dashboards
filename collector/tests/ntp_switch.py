"""A fake switch for `netmon ntp-set --apply` (ntpapply). Invented names and 10.x addresses; layouts follow the real
samples of 17 Dec 2026 (one switch of each of the 14 types).

FakeSwitch is the switch's state, shared by all its sessions: running and startup configuration, password aging, the
clock and NTP. Its time lines use the model of tests/test_ntpcmd.py (1.x shows SNTP only when on; 2.x-4.x hides the
defaults and the factory servers). FakeSwitch.connect(...) stands in for devices._connect and gives a FakeConn: a
logged-in session with find_prompt, send_command (prompt matching, like netmiko) and send_command_timing.
serve(...) puts the same switch behind a real SSH server, for the tests that use netmiko itself.
"""
import re
import socket
import threading
from datetime import datetime, timedelta, timezone

import paramiko
from netmiko.exceptions import NetmikoAuthenticationException, NetmikoTimeoutException, ReadTimeout

from netmon.sx import PasswordExpired
from tests.test_ntpcmd import Switch as TimeModel, family_of
from tests.test_sx_live import FakeSwitch as SshServer, readline

A, B = "10.9.0.25", "10.9.0.26"
SERVERS = [A, B]
OLD = "10.1.1.1"
OTHER = "10.7.7.7"
START = datetime(2026, 12, 17, 6, 0, 0, tzinfo=timezone.utc)
ARCHIVE = "show archive config differences nvram:startup-config system:running-config"
FACTORY = ["pool.ntp.org", "time-pnp.cisco.com", "time-a.timefreq.bldrdoc.gov", "time-b.timefreq.bldrdoc.gov", "time-c.timefreq.bldrdoc.gov"]
SG_QUESTION = "Overwrite file [startup-config].... (Y/N)[N] ?"
IOS_QUESTION = "Destination filename [startup-config]? "
CERT = ["crypto pki certificate chain TP-self-signed-1", " certificate self-signed 01", "  3082022B 30820194 A0030201",
        "  \tquit"]

# name: (platform, version, old time lines without aging, aging days, the aging value the switch does not show,
#        time zone shown without "+")
TYPES = {
    "C1000 15.2": ("cisco_ios", "15.2(7)E4", [], None, None, False),
    "C9200L 17.18": ("cisco_ios", "17.18.1", ["clock timezone IST 5 30"], None, None, False),
    "C9200L 17.9": ("cisco_ios", "17.9.4", ["clock timezone ist 5 30"], None, None, False),
    "CBS350 3.0": ("cisco_s300", "3.0.0.37", ["clock source browser", "clock timezone J 5 minutes 30"], 0, 180, True),
    "CBS350 3.2": ("cisco_s300", "3.2.1.5", [], 0, 0, True),
    "CBS350 3.4": ("cisco_s300", "3.4.0.10", ["clock source browser", "clock timezone IST 5 minutes 30"], 0, 0, True),
    "CBS350 3.5": ("cisco_s300", "3.5.4.05", ["clock source browser", "clock timezone IST 5 minutes 30"], 0, 0, True),
    "C1300 4.1": ("cisco_s300", "4.1.3.36", ["clock timezone IST +5 minutes 30", "clock source browser"], 0, 0, False),
    "SG300 1.2": ("cisco_s300", "1.2.9.44", ["clock source sntp", "clock timezone IST +5 minutes 30", "sntp unicast client enable",
                                             "sntp unicast client poll", f"sntp server {OLD}"], 0, 180, False),
    "SG300 1.3": ("cisco_s300", "1.3.7.18", [], 180, 180, False),
    "SG300 1.4": ("cisco_s300", "1.4.8.6", ["clock source sntp", 'clock timezone " " +5 minutes 30', f"sntp server {OLD} poll",
                                            "sntp unicast client enable", "sntp unicast client poll"], 0, 180, False),
    "SG350 2.3": ("cisco_s300", "2.3.5.63", [], 180, 180, False),
    "SG350 2.4": ("cisco_s300", "2.4.5.71", [], 180, 180, False),
    "SG350 2.5": ("cisco_s300", "2.5.9.16", [], 180, 180, False),
}
ZONE_RE = re.compile(r'clock timezone ("[^"]*"|\S+) ([+-]?)(\d{1,2})(?: (?:minutes )?(\d{1,2}))?')


class FakeTime:
    """The VM's clock for apply_one: sleep() moves it on, nobody waits."""

    def __init__(self, start=START):
        self.t, self.slept = start, []

    def now(self):
        return self.t

    def sleep(self, seconds):
        self.slept.append(seconds)
        self.t += timedelta(seconds=seconds)


class FakeSwitch:
    """Options are plain attributes; set them after construction (see __init__)."""

    def __init__(self, kind, vm=None, hostname="asw-1"):
        self.kind = kind
        self.platform, self.version, lines, aging, self.aging_hidden, self.plus_hidden = TYPES[kind]
        self.family = family_of(self.platform, self.version)
        self.model = TimeModel(self.family, lines)
        self.aging, self.hostname, self.vm = aging, hostname, vm or FakeTime()
        # behaviour
        self.clock_off = -400 * 86400  # switch minus VM, seconds: more than 180 days slow
        self.off_after = 0  # the clock's error after it jumped
        self.sync_after = 2  # status reads with our server set before it says "synchronized"
        self.never_sync = self.stale = self.wrong_server = False
        self.expire_on_jump = None  # None: the password expires at the jump only if aging is still on
        self.aging_sticks = True
        self.time_ranges = False
        self.ping = {A: True, B: True}  # True, False or the answer text
        self.level = 15
        self.config_name_max = None  # IOS shortens the hostname in configuration mode (to 20 characters)
        self.refuse = {}  # line -> answer, once
        self.fail_saves = set()  # numbers (1 = first save) that fail
        self.slow_save = False
        self.after_save = {}  # save number -> a question asked after that save's answer (only recorded in `answered`)
        self.drop_at = None  # index into received: the session dies instead of answering that command
        self.logins = []  # outcome per connect: ok, auth, timeout, expired, expired-flag, user, level5
        self.hooks = []  # fn(switch, command), called before a command is handled
        self.extra = []  # running-only lines (unsaved changes)
        self.questions = {}  # configuration line -> a question it asks; the answer is only recorded in `answered`
        self.texts = {}  # exec command -> a question it asks (e.g. for a password); the answer goes to `answered`
        # state
        self.on = self.ever_synced = self.last_synced = self.expired = False
        self.polls = 0
        self.received, self.sessions, self.saves, self.unknown, self.answered = [], [], [], [], []
        self.connects = 0
        self.changed_at = self.local()
        self.startup = self.saved_lines()

    # ----- the switch -----
    def connect(self, platform, ip, username, password, cfg):
        assert platform == self.platform, platform
        self.connects += 1
        outcome = self.logins.pop(0) if self.logins else "ok"
        if outcome == "ok" and self.expired:
            outcome = "expired"
        if outcome == "auth":
            raise NetmikoAuthenticationException("Switch rejected the credentials")
        if outcome == "timeout":
            raise NetmikoTimeoutException("TCP connection to device failed")
        if outcome == "expired":
            raise PasswordExpired("Password expired: the switch insists on a change (none made)")
        conn = FakeConn(self, len(self.sessions) + 1, expired=outcome == "expired-flag", char=">" if outcome == "user" else "#",
                        level=5 if outcome == "level5" else self.level)
        self.sessions.append(conn)
        return conn

    def ours(self):
        return [h for h in self.hosts() if h in SERVERS]

    def hosts(self):
        return [line.split()[2] for line in self.model.servers]

    def ntp_on(self):
        if not self.ours():
            return False
        return self.family == "ios" or (self.model.src_sntp and self.model.enable)

    def after_config(self):
        on = self.ntp_on()
        if on and not self.on:  # the clock jumps when a server answers
            self.clock_off = self.off_after
            if self.expire_on_jump or (self.expire_on_jump is None and (self.aging or 0) > 0):
                self.expired = True
        if not on:
            self.polls = 0
        self.on = on
        self.changed_at = self.local()

    def presync(self):
        """Already right: our servers, the time zone, synchronised."""
        lines = [f"{'ntp' if self.family == 'ios' else 'sntp'} server {s}{'' if self.family == 'ios' else ' poll'}" for s in SERVERS]
        lines += ["clock timezone IST 5 30"] if self.family == "ios" else ["clock timezone IST +5 minutes 30"]
        lines += ["clock source sntp", "sntp unicast client enable", "sntp unicast client poll"] if self.family == "sg1" else []
        self.model = TimeModel(self.family, lines)
        self.on, self.polls, self.clock_off, self.ever_synced = True, 99, 0, True
        self.startup = self.saved_lines()  # synced, then saved (with the Catalyst's ntp clock-period line)

    def poll(self):
        if not self.on:
            self.last_synced = False
            return False
        self.polls += 1
        self.last_synced = not self.never_sync and self.polls >= self.sync_after
        self.ever_synced = self.ever_synced or self.last_synced
        return self.last_synced

    def zone(self):
        m = ZONE_RE.fullmatch(self.model.zone or "")
        if not m:
            return "UTC", 0
        minutes = int(m.group(3)) * 60 + int(m.group(4) or 0)
        return m.group(1).strip('"').strip(), -minutes if m.group(2) == "-" else minutes

    def local(self):
        return (self.vm.now() + timedelta(seconds=self.clock_off, minutes=self.zone()[1])).replace(tzinfo=None)

    def time_lines(self):
        shown, _ = self.model.shown()
        if self.plus_hidden:
            shown = [re.sub(r"^(clock timezone \S+) \+", r"\1 ", line) for line in shown]
        if self.family == "ios" and self.ever_synced:
            shown = shown + ["ntp clock-period 36029"]
        if self.aging is not None and self.aging != self.aging_hidden:
            shown = [f"passwords aging {self.aging}"] + shown
        return shown

    def body(self):
        if self.family == "ios":
            return (["!", f"version {'.'.join(self.version.split('(')[0].split('.')[:2])}", "!", f"hostname {self.hostname}", "!", *self.time_lines(), "!",
                     *CERT, "!", "interface GigabitEthernet1/0/1", " switchport mode access", "!", *self.extra, "end"])
        return (["config-file-header", self.hostname, f"v{self.version} / RCBS3.5_950_377_134", "CLI v1.0",
                 "file SSD indicator excluded", "@", "!", f"hostname {self.hostname}", *self.time_lines(), "!",
                 "interface vlan 1", " ip address 10.0.0.1 255.255.255.0", "!", *self.extra])

    def saved_lines(self):
        changed = [f"! Last configuration change at {self.changed_at:%H:%M:%S} UTC {self.changed_at:%a %b %d %Y} by admin"] if self.family == "ios" else []
        return changed + self.body()

    def running(self):
        if self.family != "ios":
            return "\n".join(self.body())
        lines = self.saved_lines()
        return "\n".join(["Building configuration...", "", f"Current configuration : {len(chr(10).join(lines))} bytes", "!"] + lines)

    def archive(self):
        def plain(lines):
            return [l for l in lines if l.strip() and not l.strip().startswith("!")]
        run, start = plain(self.saved_lines()), plain(self.startup)
        out = ["Contextual Config Diffs:"] + ["+" + l for l in CERT]
        out += ["+" + l for l in run if l not in start] + ["-" + l for l in start if l not in run]
        return "\n" + "\n".join(out) + "\n"

    # ----- answers -----
    def clock_text(self):
        t, label = self.local(), self.zone()[0]
        if self.family == "ios":
            return f"*{t:%H:%M:%S}.640 {label} {t:%a %b} {t.day} {t.year}\nTime source is {'NTP' if self.on else 'hardware calendar'}\n"
        return f"*{t:%H:%M:%S} {label}  {t:%b} {t.day} {t.year}\nTime source is {'sntp' if self.on else 'RTC'}\n"

    def last_response(self):
        when = self.local() - (timedelta(days=200) if self.stale else timedelta(seconds=60))
        return when

    def sntp_status(self):
        synced = self.poll()
        ref = OTHER if self.wrong_server else (self.ours() or [""])[0]
        label = self.zone()[0]
        hosts = self.hosts() + (FACTORY if self.family == "sg2" and self.model.factory else [])
        head = f"\nClock is synchronized, stratum 3, reference is {ref}, unicast\n" if synced else "\nClock is unsynchronized\n"
        if self.kind == "SG300 1.2":  # older table layout: the day and year wrap onto the next line
            out = head + ("\nUnicast servers:\n\n    Server       Status      Last Response     Offset   Delay   \n"
                          "                                               [mSec]   [mSec]  \n--------------- --------- ------------------- --------- ------- \n")
            for h in hosts:
                up = synced and h == ref
                w = self.last_response() if up else datetime(1900, 1, 1)
                out += (f"  {h:<15} {'up' if up else 'down':^6}     {w:%H:%M:%S}.0 {label} {w:%b}  418735441    0    \n"
                        f"{'':26}{w.day} {w.year}              553               \n")
            return out + "\n\nAnycast server:\n\n    Server       Status        Last Response       Offset   Delay   \n\n\nBroadcast:\n\n"
        out = head + "\nUnicast servers:\n"
        for h in hosts:
            up = synced and h == ref
            w = self.last_response()
            last = f"{w:%H:%M:%S}.0 {label} {w:%b} {w.day} {w.year}" if up else "00:00:00.0  Jan 1 1900"
            out += (f"\nServer            : {h}\n  Source          : Static\n  Status          : {'up' if up else 'down'}\n"
                    f"  Last Response   : {last}\n  Stratum Level   : 3\n  Offset          : 1.2 mSec\n  Delay           : 1 mSec\n")
        return out + "\n\nAnycast server:\n\n\nBroadcast:\n\n"

    def sntp_configuration(self):
        on = "Enabled" if self.model.enable else "Disabled"
        out = (f"\nSNTP port : 123 .\nPolling interval: 1024 seconds.\nNo MD5 authentication keys.\n"
               f"Authentication is not required for synchronization.\nNo trusted keys.\n\nUnicast Clients: {on}\n"
               f"Unicast Clients Polling: {'Enabled' if self.model.poll else 'Disabled'}\n\n")
        out += "".join(f"Server: {h}\n  Polling: Enabled\n  Encryption Key: Disabled\n\n" for h in self.hosts())
        return out + "\nBroadcast Clients: disabled\nAnycast Clients: disabled\nNo Broadcast Interfaces.\n"

    def ntp_status(self):
        if not self.model.servers:
            return "%NTP is not enabled.\n"
        if self.poll():
            ref = OTHER if self.wrong_server else self.ours()[0]
            return f"Clock is synchronized, stratum 3, reference is {ref}\nnominal freq is 250.0000 Hz, actual freq is 249.9990 Hz\n"
        return "Clock is unsynchronized, stratum 16, no reference clock\nnominal freq is 250.0000 Hz, actual freq is 250.0000 Hz\n"

    def ntp_associations(self):
        if not self.model.servers:
            return ""
        out = "  address         ref clock       st   when   poll reach  delay  offset   disp\n"
        ref = OTHER if self.wrong_server else self.ours()[0] if self.ours() else ""
        rows = self.hosts() + ([OTHER] if self.wrong_server and self.last_synced else [])
        for h in rows:
            chosen = self.last_synced and h == ref
            when, reach = ("200d" if self.stale else "35", "377") if chosen else ("-", "0")
            out += f"{'*' if chosen else ' '}~{h:<15} 10.0.0.1  3  {when}  64  {reach}  1.1  0.2  0.4\n"
        return out + " * sys.peer, # selected, + candidate, - outlyer, x falseticker\n ~ configured\n"

    def ping_text(self, host):
        answer = self.ping.get(host, False)
        if isinstance(answer, str):
            return answer
        if self.family == "ios":
            return (f"Type escape sequence to abort.\nSending 5, 100-byte ICMP Echos to {host}, timeout is 2 seconds:\n"
                    + ("!!!!!\nSuccess rate is 100 percent (5/5), round-trip min/avg/max = 1/2/4 ms\n" if answer
                       else ".....\nSuccess rate is 0 percent (0/5)\n"))
        got = 4 if answer else 0
        return (f"\nPinging {host} with 18 bytes of data:\n\n----{host} PING Statistics----\n"
                f"4 packets transmitted, {got} packets received, {100 - got * 25}% packet loss\n")

    def passwords(self):
        state = "disabled." if self.aging == 0 else f"enabled with aging time {self.aging} days."
        return f"\nPasswords aging is {state}\nPasswords complexity is enabled with the following attributes:\nMinimal length: 8 characters\n"

    def time_range(self):
        if self.family != "ios":
            return "Time Range Name: lab-hours\n  Absolute start 08:00 1 Jan 2026\n" if self.time_ranges else "\nNo Time Ranges are defined.\n"
        return "time-range entry: lab-hours (inactive)\n   periodic weekdays 8:00 to 17:00\n" if self.time_ranges else "\n"

    def show(self, cmd):
        table = {"show running-config": self.running, "show startup-config": lambda: "\n".join(self.startup),
                 "show time-range": self.time_range}
        if self.family == "ios":
            table.update({"show clock detail": self.clock_text, "show ntp status": self.ntp_status,
                          "show ntp associations": self.ntp_associations, ARCHIVE: self.archive})
        else:
            table.update({"show clock": self.clock_text, "show sntp status": self.sntp_status,
                          "show sntp configuration": self.sntp_configuration, "show passwords configuration": self.passwords})
        if cmd.startswith("ping ") and len(cmd.split()) == 2:
            return self.ping_text(cmd.split()[1])
        return table[cmd]() if cmd in table else self.refused_text()

    def refused_text(self):
        return "% Unrecognized command" if self.family != "ios" else "                    ^\n% Invalid input detected at '^' marker.\n"

    def configure(self, line):
        """One line in configuration mode. The answer ("" = accepted)."""
        if line in self.questions:
            return self.questions[line]
        if line in self.refuse:
            return self.refuse.pop(line)
        words = line.split()
        if self.family != "ios" and words[:2] == ["passwords", "aging"] and len(words) == 3 and words[2].isdigit():
            if self.aging_sticks:
                self.aging = int(words[2])
            self.after_config()
            return ""
        try:
            self.model.run([line])
        except AssertionError:
            self.unknown.append(line)
            return self.refused_text()
        self.after_config()
        return ""

    def save(self):
        self.saves.append(None)
        if len(self.saves) in self.fail_saves:
            return "% Failed to copy the file."
        self.startup = self.saved_lines()
        self.saves[-1] = list(self.startup)
        if self.family == "ios":
            return "Building configuration...\n[OK]"
        return ("\n17-Dec-2026 18:00:01 %COPY-I-FILECPY: Files Copy - source URL running-config destination URL "
                "flash://system/configuration/startup-config\n17-Dec-2026 18:00:03 %COPY-N-TRAP: The copy operation was completed successfully\n"
                "Copy succeeded")


class FakeConn:
    """One logged-in session. send_command matches the prompt like netmiko: a question is never a prompt, so it times
    out there; with no expect_string it first presses Enter (netmiko's find_prompt), which answers a waiting question."""

    def __init__(self, switch, number, expired=False, char="#", level=15):
        self.switch, self.number, self.password_expired, self.char, self.level = switch, number, expired, char, level
        self.mode, self.alive, self.pending, self.closed, self.rest = "exec", True, None, False, ""

    def prompt(self):
        name, cut = self.switch.hostname, self.switch.config_name_max
        if self.mode == "config":
            return (name[:cut] if cut else name) + "(config)" + self.char
        return name + self.char

    def find_prompt(self, *args, **kwargs):
        self._alive()
        if self.pending:  # find_prompt presses Enter
            self._answer("")
        return self.prompt()

    def _alive(self):
        if not self.alive:
            raise OSError("Socket is closed")

    def disconnect(self):
        """Like netmiko: cleanup() first presses Enter (check_config_mode), which answers a waiting question."""
        if self.alive and self.pending:
            self._send("")
        self.paramiko_cleanup()

    def paramiko_cleanup(self):
        """Closes the transport; nothing is typed."""
        self.alive, self.closed = False, True

    def send_command(self, cmd, expect_string=None, read_timeout=None, cmd_verify=True, **kwargs):
        if expect_string is None:
            self.find_prompt()
            expect_string = re.escape(self.prompt())
        out = self._send(cmd)
        if self.pending or not re.search(expect_string, self.prompt()):
            raise ReadTimeout(f"Pattern not detected: {expect_string!r} in output.")
        return out

    def send_command_timing(self, cmd, strip_prompt=True, **kwargs):
        out = self._send(cmd)
        if not strip_prompt and not self.pending and not self.rest:
            out = (out + "\n" if out else "") + self.prompt()
        return out

    def read_until_pattern(self, pattern, read_timeout=None, **kwargs):
        self._alive()
        if self.pending:  # a question is not the prompt
            raise ReadTimeout("Pattern not detected")
        out, self.rest = self.rest + "\n" + self.prompt(), ""
        if not re.search(pattern, out):
            raise ReadTimeout("Pattern not detected")
        return out

    def over_ssh(self, line):
        """For serve(): the text the switch prints after a line, ending in the prompt unless a question waits."""
        if not line.strip() and not self.pending:
            return self.prompt()
        out = self._send(line)
        return out if self.pending else (out.rstrip("\n") + "\n" if out.strip() else "") + self.prompt()

    def _send(self, cmd):
        self._alive()
        sw = self.switch
        sw.received.append(cmd)
        if sw.drop_at is not None and len(sw.received) - 1 == sw.drop_at:
            self.alive = False
            raise OSError("Socket is closed")
        for hook in sw.hooks:
            hook(sw, cmd)
        if self.pending:
            return self._answer(cmd)
        line = cmd.strip()
        if self.mode == "config":
            if line == "end":
                self.mode = "exec"
                return ""
            if line == "exit":
                self.mode = "exec"
                return ""
            answer = sw.configure(line)
            if line in sw.questions:
                self.pending = "ask"
            return answer
        if line == "configure terminal":
            self.mode = "config"
            return "Enter configuration commands, one per line.  End with CNTL/Z." if sw.family == "ios" else ""
        if line.startswith("terminal ") or not line:
            return ""
        if line == "write memory" and sw.family != "ios":
            self.pending = "save"
            return SG_QUESTION
        if line == "copy running-config startup-config" and sw.family == "ios":
            self.pending = "save"
            return IOS_QUESTION
        if line == "show privilege":
            return f"\nCurrent privilege level is {self.level}\n"
        if line in sw.texts:  # a question: the next line is its answer
            self.pending = "ask"
            return sw.texts[line]
        return sw.show(line)

    def _answer(self, cmd):
        pending, self.pending = self.pending, None
        sw = self.switch
        if pending == "ask":
            sw.answered.append(cmd)
            return ""
        yes = cmd.strip() == "Y" if sw.family != "ios" else cmd.strip() == ""
        if not yes:
            return "Copy operation aborted." if sw.family != "ios" else "%Error opening flash:" + cmd.strip()
        out = sw.save()
        if len(sw.saves) in sw.after_save:
            self.pending = "ask"
            return out + sw.after_save[len(sw.saves)]
        if sw.slow_save and sw.family != "ios":
            out, self.rest = out.split("\n17-Dec-2026 18:00:03")[0], "Copy succeeded"
        return out


def serve(switch, host_key, mode="inband"):
    """Real SSH (paramiko) in front of `switch`; every connection is a new session. Returns the listening socket."""
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    sock.listen(5)

    def one(client):
        t = paramiko.Transport(client)
        t.add_server_key(host_key)
        server = SshServer(mode)
        try:
            t.start_server(server=server)
            chan = t.accept(20)
            if chan is None or not server.event.wait(10):
                return
            if mode == "inband":
                chan.send("\r\n\r\nUser Name:")
                readline(chan)
                chan.send("\r\nPassword:")
                readline(chan, echo=False)
            conn = switch.connect(switch.platform, "127.0.0.1", "fixture-user", "right", None)
            chan.send("\r\n" + conn.prompt())
            while True:
                line = readline(chan)
                if line is None or (line.strip() == "exit" and conn.mode == "exec" and not conn.pending):
                    return  # netmiko's disconnect() logs out with "exit"
                chan.send("\r\n" + conn.over_ssh(line).replace("\n", "\r\n"))
        except (EOFError, OSError, paramiko.SSHException):
            pass
        finally:
            t.close()

    def accept():
        while True:
            try:
                client, _ = sock.accept()
            except OSError:
                return
            threading.Thread(target=one, args=(client,), daemon=True).start()
    threading.Thread(target=accept, daemon=True).start()
    return sock
