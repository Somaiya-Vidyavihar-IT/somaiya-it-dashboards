"""A logged-in shell on a Cisco switch for the dashboard terminal.

Logs in the same way the collector does (SG/CBS in-band "User Name:" login, expired password
declined, Catalyst and Nexus through netmiko) but sends nothing else: no "terminal width", no
"terminal length", nothing the user did not type. The terminal size is given in the SSH terminal
request instead, and the caller reads and writes `Shell.channel` itself. netmiko still writes one
newline after login, so the user starts at a fresh prompt.

The caller opens the TCP socket and passes it in: closing it from another thread stops a login
that is waiting for the switch. Nothing typed or printed is logged here.
"""
from dataclasses import dataclass
from functools import lru_cache

KEEPALIVE_SECONDS = 30


@dataclass
class Shell:
    channel: object  # paramiko Channel: read and write it directly
    expired: bool  # the switch forced a password change; it was declined and nothing changed
    _conn: object

    def resize(self, cols, rows):
        self.channel.resize_pty(width=int(cols), height=int(rows))

    def close(self):
        """Close the session without sending 'exit' or anything else."""
        try:
            self._conn.paramiko_cleanup()
        except Exception:
            pass


@lru_cache(maxsize=None)
def _driver(platform):
    """The netmiko driver for a platform, with no session setup and the real terminal size.
    Built on first use: netmiko and paramiko are heavy and must not slow the API start."""
    if platform == "cisco_s300":
        from .sx import SxSSH as base
    elif platform == "cisco_ios":
        from netmiko.cisco.cisco_ios import CiscoIosSSH as base
    elif platform == "cisco_nxos":
        from netmiko.cisco.cisco_nxos import CiscoNxosSSH as base
    else:
        raise ValueError(f"No terminal for platform {platform!r}")

    class TerminalSession(base):
        def __init__(self, *args, cols, rows, **kwargs):
            self.term_cols, self.term_rows = cols, rows
            super().__init__(*args, **kwargs)

        def establish_connection(self, width=511, height=1000):
            super().establish_connection(width=self.term_cols, height=self.term_rows)

        def session_preparation(self):
            pass

    TerminalSession.__name__ = TerminalSession.__qualname__ = f"Terminal_{platform}"
    return TerminalSession


def open_shell(ip, platform, username, password, cfg, cols, rows, sock):
    """Log in to the switch over `sock` and return a Shell. Raises what netmiko raises: an
    authentication failure, a timeout, or (SG/CBS) PasswordExpired when the switch will not go on."""
    col = cfg["collector"]
    conn = _driver(platform)(
        device_type=platform, host=ip, port=col.get("ssh_port", 22), username=username, password=password,
        conn_timeout=15, auth_timeout=20, banner_timeout=20, timeout=col["command_timeout"],
        read_timeout_override=col["command_timeout"], fast_cli=False, sock=sock, keepalive=KEEPALIVE_SECONDS,
        cols=cols, rows=rows)
    return Shell(channel=conn.remote_conn, expired=getattr(conn, "password_expired", False) is True, _conn=conn)
