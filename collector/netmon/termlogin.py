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


class LoginClosed(Exception):
    """The connection ended during the login: the caller closed the socket, or the switch dropped it.
    Not a timeout and not an authentication failure."""


@dataclass
class Shell:
    channel: object  # paramiko Channel: read and write it directly
    expired: bool  # the switch forced a password change; it was declined and nothing changed
    _conn: object

    def resize(self, cols, rows):
        self.channel.resize_pty(width=int(cols), height=int(rows))

    def close(self):
        """Close the session without sending 'exit' or anything else. disconnect() also removes the
        netmiko log filter that holds the password."""
        try:
            self._conn.disconnect()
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

    from netmiko.exceptions import ReadException, ReadTimeout

    class TerminalSession(base):
        def __init__(self, *args, cols, rows, **kwargs):
            self.term_cols, self.term_rows = cols, rows
            super().__init__(*args, **kwargs)

        def establish_connection(self, width=511, height=1000):
            super().establish_connection(width=self.term_cols, height=self.term_rows)

        def session_preparation(self):
            pass

        def cleanup(self, command=""):
            pass  # netmiko would type "exit" here; closing the connection is enough

        def read_channel(self):
            data = super().read_channel()
            if not data:
                # netmiko only reads while data is waiting, so on a closed connection it would loop until
                # its read timeout. Say so at once instead.
                chan = self.remote_conn
                transport = chan.get_transport() if chan is not None else None
                if chan is None or chan.closed or transport is None or not transport.is_active():
                    raise LoginClosed(f"The connection to {self.host} ended during the login")
            return data

        def _open(self):
            try:
                super()._open()
            except BaseException as exc:
                # netmiko does not clean up a refused shell or terminal request: do it all here.
                try:
                    self.disconnect()
                finally:
                    try:
                        self.sock.close()
                    except Exception:
                        pass
                # the connection went away under us (a read timeout is a slow switch, not a closed login)
                if isinstance(exc, (EOFError, OSError)) or (
                        isinstance(exc, ReadException) and not isinstance(exc, ReadTimeout)):
                    raise LoginClosed(f"The connection to {self.host} ended during the login") from None
                raise

    TerminalSession.__name__ = TerminalSession.__qualname__ = f"Terminal_{platform}"
    return TerminalSession


def open_shell(ip, platform, username, password, cfg, cols, rows, sock):
    """Log in to the switch over `sock` and return a Shell. Raises what netmiko raises: an authentication
    failure, a timeout (ReadTimeout from the switch's CLI; NetmikoTimeoutException for TCP/SSH setup), or
    (SG/CBS) PasswordExpired when the switch will not go on.

    LoginClosed means the connection ended once the SSH session was open: `sock` closed by the caller, or
    the switch dropped it. Closing `sock` (or a drop) before the SSH banner or during SSH authentication
    raises NetmikoTimeoutException instead, so a caller that cancels must remember it did.
    On any failure the connection and `sock` are closed."""
    col = cfg["collector"]
    try:
        driver = _driver(platform)
    except BaseException:
        sock.close()
        raise
    conn = driver(
        device_type=platform, host=ip, port=col.get("ssh_port", 22), username=username, password=password,
        conn_timeout=15, auth_timeout=20, banner_timeout=20, timeout=col["command_timeout"],
        read_timeout_override=col["command_timeout"], fast_cli=False, sock=sock, keepalive=KEEPALIVE_SECONDS,
        cols=cols, rows=rows)
    return Shell(channel=conn.remote_conn, expired=getattr(conn, "password_expired", False) is True, _conn=conn)
