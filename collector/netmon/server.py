"""Campus-only HTTPS API for the hub's Network Monitoring page.

Access: the page sends the hub's Google access token. We confirm it with Google tokeninfo (issued to
the hub's client ID, verified email, allowed domain) and require the email on the dashboard's own
allowlist: the IT Network Team list for /api/v1/*, the CCTV viewer list ([cctv] viewers) for
/api/v1/cctv/*. /api/v1/terminal/* also needs the terminal list ([terminal] users) and an allowed Origin.
Tokens are never logged or stored; only a hash is cached for at most five minutes.
"""
import gzip
import hashlib
import ipaddress
import json
import logging
import os
import re
import ssl
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import config as config_mod, creds, known, release
from .identity import KEY_RE
from .store import NTP_BUSY, Store
from .terminal import Manager, Refused

log = logging.getLogger("netmon.server")
TOKENINFO = "https://oauth2.googleapis.com/tokeninfo"
# 2: POST /api/v1/refresh (single-switch refresh); 3: /api/v1/cctv/* (CCTV dashboard);
# 4: POST /api/v1/forget (Remove a Down or SSH-failed switch). GET /api/v1/uplinks came in the same release (no bump:
# the page treats a 404 from it as "no data yet"). 6: campuses and release in /me and /cctv/me.
API_VERSION = 6

WLC_BUSY = "The hourly WLC read is updating the dashboard data. Try again in a few seconds."


def _wlc_holds(store):
    """True while the hourly WLC read holds refresh.lock for its rebuild (run.wlc_run)."""
    return (store.read("state", "refresh.lock", default={}) or {}).get("action") == "wlc"


NETWORK_REFUSAL = "This account is not on the IT Network Team list for the network dashboard."
CCTV_REFUSAL = "This account is not on the CCTV dashboard list. Ask the IT Network Team to add it."

TERMINAL = "/api/v1/terminal/"
TERMINAL_ROUTE = re.compile(TERMINAL + "([0-9a-f]{32})/(output|input|alive|resize|close)")
TERMINAL_REFUSAL = "This account may not use the switch terminal."
# Answered terminal requests that are not written to the request log: one per key, or every 20 seconds.
UNLOGGED = re.compile(TERMINAL + "[0-9a-f]{32}/(?:input|alive)")
BEAT_SECONDS = 10  # a line in the terminal's output when nothing else is sent; also finds a browser that is gone
# The id of a terminal in the request log: what follows /terminal/, or looks like an id anywhere else.
LOGGED_ID = re.compile(r"(/terminal/+[^/?#\s]{6})[^/?#\s]*|([0-9a-f]{6})[0-9a-f]{26}", re.I)


def google_tokeninfo(token):
    """Return Google's token info dict, or None when Google says the token is invalid."""
    body = urllib.parse.urlencode({"access_token": token}).encode()
    req = urllib.request.Request(TOKENINFO, data=body, method="POST",
                                 headers={"Content-Type": "application/x-www-form-urlencoded"})
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return json.load(resp)
    except urllib.error.HTTPError as exc:
        if exc.code in (400, 401):
            return None
        raise


class Verifier:
    CACHE_SECONDS = 300

    def __init__(self, client_id, domains, team, fetch=google_tokeninfo, clock=time.time):
        self.client_id, self.domains, self.team = client_id, set(domains), set(team)
        self.fetch, self.clock = fetch, clock
        self.cache, self.lock = {}, threading.Lock()

    def expires_at(self, token):
        """When this sign-in ends (epoch seconds), as Google reported it to check(); 0.0 when unknown."""
        with self.lock:
            hit = self.cache.get(hashlib.sha256(token.encode()).hexdigest())
        return hit[2] if hit else 0.0

    def check(self, token, team=None, refusal=NETWORK_REFUSAL):
        """Return (http status, email, message). team: the allowlist to apply (default: the network team)."""
        if not token or len(token) > 4096:
            return 401, None, "Connect with Google to view the network dashboard."
        key = hashlib.sha256(token.encode()).hexdigest()
        now = self.clock()
        with self.lock:
            hit = self.cache.get(key)
        if hit and hit[1] > now:
            email = hit[0]
        else:
            try:
                info = self.fetch(token)
            except Exception as exc:
                log.warning("Google token check unavailable: %s", exc.__class__.__name__)
                return 503, None, "Google sign-in could not be checked from the campus server. Try again shortly."
            if not info:
                return 401, None, "Google authorization is invalid or expired. Connect with Google again."
            if self.client_id not in (info.get("aud"), info.get("azp")):
                return 401, None, "This Google authorization was not issued to the Somaiya dashboard hub."
            email = str(info.get("email", "")).lower()
            if not email or str(info.get("email_verified", "")).lower() != "true":
                return 401, None, "Google did not provide a verified email for this account."
            try:
                ttl = int(info.get("expires_in", 0))
            except ValueError:
                ttl = 0
            if ttl <= 0:
                return 401, None, "Google authorization expired. Connect with Google again."
            with self.lock:
                if len(self.cache) > 1000:
                    self.cache = {k: v for k, v in self.cache.items() if v[1] > now}
                self.cache[key] = (email, now + min(self.CACHE_SECONDS, ttl), now + ttl)
        if email.rsplit("@", 1)[-1] not in self.domains:
            return 403, email, "This account's domain is not allowed."
        if email not in (self.team if team is None else set(team)):
            return 403, email, refusal
        return 200, email, ""


class FileCache:
    """Serve large JSON files without re-reading them on every poll."""

    def __init__(self):
        self.items, self.lock = {}, threading.Lock()

    def get(self, path):
        try:
            mtime = os.path.getmtime(path)
        except FileNotFoundError:
            return None
        with self.lock:
            hit = self.items.get(path)
            if hit and hit[0] == mtime:
                return hit[1], hit[2]
        with open(path, "rb") as fh:
            raw = fh.read()
        packed = gzip.compress(raw, 6)
        with self.lock:
            self.items[path] = (mtime, raw, packed)
        return raw, packed


def _posted(body):
    """The JSON object in a request body. ValueError for anything else."""
    try:
        posted = json.loads(body)
    except RecursionError:  # "[[[[..."
        raise ValueError("nested too deep") from None
    if not isinstance(posted, dict):
        raise ValueError("not an object")
    return posted


def _window(posted):
    """(cols, rows) of a terminal window, moved to the nearest limit. ValueError when not whole numbers."""
    cols, rows = posted.get("cols"), posted.get("rows")
    if type(cols) is not int or type(rows) is not int:  # not isinstance: true is an int too
        raise ValueError("size")
    return min(max(cols, 20), 300), min(max(rows, 5), 120)


class Handler(BaseHTTPRequestHandler):
    server_version = "netmon"
    sys_version = ""
    protocol_version = "HTTP/1.1"
    timeout = 30  # idle keep-alive connections release their thread
    disable_nagle_algorithm = True  # answers go out in small pieces; waiting between them would slow down typing

    # ---- plumbing ----
    def _origin_allowed(self):
        origin = self.headers.get("Origin")
        return origin if origin and origin in self.server.cfg["server"]["allowed_origins"] else None

    def _start(self, code, ctype):
        """The status line and the headers that every answer has."""
        self.send_response(code)
        origin = self._origin_allowed()
        if origin:
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Access-Control-Expose-Headers", "Content-Disposition")
        self.send_header("Vary", "Origin, Accept-Encoding")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Type", ctype)

    def _send(self, code, payload=b"", ctype="application/json", headers=None, packed=None):
        body = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
        if packed is not None and "gzip" in self.headers.get("Accept-Encoding", ""):
            body = packed
            headers = dict(headers or {}, **{"Content-Encoding": "gzip"})
        self._start(code, ctype)
        self.send_header("Content-Length", str(len(body)))
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _error(self, code, message, **more):
        self._send(code, {"error": message, **more})

    def log_request(self, code="-", size="-"):
        path = (getattr(self, "path", None) or "").partition("?")[0].rstrip("/")  # none: not understood
        if self.command == "POST" and str(code).startswith("2") and UNLOGGED.fullmatch(path):
            return
        super().log_request(code, size)

    def log_message(self, fmt, *args):  # request line only; never headers (they carry the token)
        log.info("%s %s", self.client_address[0], LOGGED_ID.sub(r"\1\2", fmt % args))

    def _token(self):
        header = self.headers.get("Authorization", "")
        return header[7:].strip() if header.startswith("Bearer ") else ""

    def _auth(self, team=None, refusal=NETWORK_REFUSAL):
        status, email, message = self.server.verifier.check(self._token(), team, refusal)
        if status != 200:
            if email:
                log.info("denied %s (%s)", email, status)
            self._error(status, message)
            return None
        return email

    def _file(self, name, ctype, download=None):
        cached = self.server.files.get(self.server.store.path(name))
        if cached is None:
            return self._error(404, "No data yet. The first collector run has not finished.")
        raw, packed = cached
        headers = {"Content-Disposition": f'attachment; filename="{download}"'} if download else None
        self._send(200, raw, ctype, headers, packed=None if download else packed)

    def _path(self):
        """The path of the request without a final "/", or None after a 400 when it is not a valid address."""
        try:
            return urllib.parse.urlsplit(self.path).path.rstrip("/")
        except ValueError:  # e.g. "http://[/..."
            self._error(400, "That is not a valid address.")
            return None

    def _two_lengths(self):
        """More than one Content-Length header (same values or not): True after a 400, with the connection closed.
        Otherwise a part of the body could be read as the next request, and its text would reach the request log."""
        if len(self.headers.get_all("Content-Length") or ()) < 2:
            return False
        self.close_connection = True
        self._error(400, "Send one Content-Length header.")
        return True

    def _close_if_body(self):
        """GET and OPTIONS never read a body. One left on the connection would be read as the next request,
        and its text would reach the request log: close the connection after the answer instead."""
        length = (self.headers.get("Content-Length") or "0").strip()
        if self.headers.get("Transfer-Encoding") is not None or length != "0":
            self.close_connection = True

    # ---- routes ----
    def do_OPTIONS(self):
        if self._two_lengths():
            return
        self._close_if_body()
        if not self._origin_allowed():
            return self._error(403, "Origin not allowed")
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", self.headers["Origin"])
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Authorization, Content-Type")
        if self.headers.get("Access-Control-Request-Private-Network") == "true":
            self.send_header("Access-Control-Allow-Private-Network", "true")
        self.send_header("Access-Control-Max-Age", "600")
        self.send_header("Vary", "Origin")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self):
        if self._two_lengths():
            return
        self._close_if_body()
        path = self._path()
        if path is None:
            return
        if path == "/api/v1/health":
            return self._send(200, {"ok": True})
        if not path.startswith("/api/v1/"):
            return self._error(404, "Not found")
        if path.startswith("/api/v1/cctv/"):
            return self._cctv_get(path)
        if (path + "/").startswith(TERMINAL):
            return self._terminal(path)
        email = self._auth()
        if not email:
            return
        store = self.server.store
        if path == "/api/v1/me":
            return self._send(200, {"email": email, "canRun": True, **self.server.about,
                                    "canTerminal": email in self.server.cfg["terminal"]["users"]})
        if path == "/api/v1/status":
            reach = store.read("reachability.json", default={}) or {}
            # The hourly WLC read holds refresh.lock for its few-second rebuild: not a switch refresh.
            refreshing = store.running("refresh.lock") and not _wlc_holds(store)
            return self._send(200, {"run": store.read("run-status.json", default={}) or {},
                                    "running": store.running(), "reachabilityAt": reach.get("checkedAt"),
                                    "refresh": store.read("refresh-status.json", default={}) or {},
                                    "refreshing": refreshing,
                                    "wlc": store.read("wlc-status.json", default={}) or {}})
        if path == "/api/v1/snapshot":
            return self._file("latest.json", "application/json")
        if path == "/api/v1/reachability":
            return self._file("reachability.json", "application/json")
        if path == "/api/v1/progress":  # per-switch progress of the current or last full run
            return self._file("run-progress.json", "application/json")
        if path == "/api/v1/uplinks":  # uplink load (10-minute task); {} until its first round
            cached = self.server.files.get(store.path("uplinks.json"))
            if cached is None:
                return self._send(200, {})
            return self._send(200, cached[0], "application/json", packed=cached[1])
        if path == "/api/v1/download/inventory.xlsx":
            return self._file("inventory-latest.xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                              "somaiya-network-inventory.xlsx")
        if path == "/api/v1/download/topology.dot":
            return self._file("topology-latest.dot", "text/vnd.graphviz", "somaiya-network-topology.dot")
        return self._error(404, "Not found")

    def do_POST(self):
        # Read the body first, whatever the route. An answer sent with the body still unread leaves it
        # on the keep-alive connection, where it corrupts the browser's next request ("Failed to fetch";
        # seen live when the page posted to /api/v1/refresh on an API that did not have it yet).
        # A body in pieces (Transfer-Encoding) is not read: refused, and the connection is closed.
        if self.headers.get("Transfer-Encoding") is not None:
            self.close_connection = True
            return self._error(400, "Send the request body with a Content-Length.")
        if self._two_lengths():
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        if not 0 <= length <= 1024:
            self.close_connection = True
            return self._error(400, "Request body too large.")
        body = self.rfile.read(length) if length else b""
        path = self._path()
        if path is None:
            return
        if path == "/api/v1/cctv/refresh":
            return self._cctv_refresh()
        if path == "/api/v1/cctv/recording-check":
            return self._cctv_recording_check()
        if path == "/api/v1/refresh":
            return self._refresh(body)
        if path == "/api/v1/forget":
            return self._forget(body)
        if (path + "/").startswith(TERMINAL):
            return self._terminal(path, body)
        if path != "/api/v1/run":
            return self._error(404, "Not found")
        email = self._auth()
        if not email:
            return
        if self.server.store.running():
            return self._error(409, "A collector run is already in progress.")
        if self.server.store.ntp_changing():
            return self._error(409, NTP_BUSY)
        self.server.start_run(email)
        self.server.store.audit(f"run-request by={email} from={self.client_address[0]}")
        self._send(202, {"started": True})

    def _refresh(self, body):
        """Re-read one switch from the last full run (dashboard: Refresh switch / Reconnect)."""
        email = self._auth()
        if not email:
            return
        try:
            ip = str(ipaddress.IPv4Address(str(json.loads(body).get("ip", ""))))
        except (ValueError, AttributeError, TypeError):
            return self._error(400, "That is not a valid switch IP address.")
        store = self.server.store
        if store.running():
            return self._error(409, "A full discovery run is in progress; it reads every switch, including this one.")
        if store.ntp_changing():
            return self._error(409, NTP_BUSY)
        if not os.path.exists(store.path("state", "last-run.json")):
            return self._error(409, "Switch refresh needs one full discovery run with the updated collector first. "
                                    "Use Run discovery now.")
        if ip not in self.server.known_switches():  # any IP of any switch row
            return self._error(404, "This address is not a switch from the last full discovery run.")
        if not store.acquire({"ip": ip, "by": email}, "refresh.lock"):
            if _wlc_holds(store):
                return self._error(409, WLC_BUSY)
            busy = (store.read("refresh-status.json", default={}) or {}).get("ip") or "another switch"
            return self._error(409, f"{busy} is being refreshed. Try again when it finishes (usually under a minute).")
        store.write({"state": "running", "ip": ip, "by": email, "startedAt": None, "finishedAt": None, "ok": None,
                     "error": None}, "refresh-status.json")
        try:
            self.server.start_refresh(email, ip)
        except Exception:
            store.release("refresh.lock")
            store.write({"state": "failed", "ip": ip, "by": email, "ok": False,
                         "error": "The collector could not be started on the server."}, "refresh-status.json")
            log.exception("Could not start the refresh of %s", ip)
            return self._error(500, "The collector could not be started on the server.")
        store.audit(f"refresh-request ip={ip} by={email} from={self.client_address[0]}")
        self._send(202, {"started": True, "ip": ip})

    def _forget(self, body):
        """Remove a Down or SSH-failed switch from the dashboard (Remove). Same lock as a refresh: one at a time.

        Body {"ip": any IP of the switch} or {"id": the switch's key} (a replaced switch has no IP). The
        refusal is decided per switch, with the same rule as run.forget_switch (known.switch_forget_refusal).
        """
        email = self._auth()
        if not email:
            return
        try:
            posted = json.loads(body)
            ip, key = posted.get("ip"), posted.get("id")
            if (ip is None) == (key is None):
                raise ValueError("exactly one of ip and id")
            if ip is not None:
                ip = str(ipaddress.IPv4Address(str(ip))) if isinstance(ip, str) else None
                if ip is None:
                    raise ValueError("ip")
            elif not isinstance(key, str) or not KEY_RE.fullmatch(key):
                raise ValueError("id")
        except (ValueError, AttributeError, TypeError):
            return self._error(400, "That is not a valid switch IP address or id.")
        store = self.server.store
        if store.running():
            return self._error(409, "A full discovery run is in progress. Remove the switch when it finishes.")
        server = self.server
        row = server.switch_row(ip=ip, key=key)
        if key is not None and row is None:
            tail = key[3:] if key.startswith("ip:") else ""
            try:  # a switch without a serial that is not listed (a known one now out of scope): by its IP
                ip, key = str(ipaddress.IPv4Address(tail)), None
            except ValueError:
                return self._error(404, "This id is not a switch from the last full discovery run.")
        # R7/R8: a row the snapshot lists as Down that no IP of the switch has answered since;
        # R10: or a row whose SSH login fails; or a known switch now out of scope. Never a core seed.
        status = row["status"] if row else None
        ips = row["ips"] if row else [ip]
        cfg = server.cfg
        reach = (store.read("reachability.json", default={}) or {}).get("results") or {}
        refusal = known.switch_forget_refusal(ips, status, reach, known.load(store), cfg["collector"]["seeds"],
                                              lambda i: config_mod.in_scope(cfg, i))
        if refusal:
            return self._error(404, refusal)
        who = ip or key  # the audit line and the 202 carry the id where the IP goes
        if not store.acquire({"ip": who, "by": email, "action": "forget"}, "refresh.lock"):
            if _wlc_holds(store):
                return self._error(409, WLC_BUSY)
            busy = (store.read("refresh-status.json", default={}) or {}).get("ip") or "another switch"
            return self._error(409, f"{busy} is being refreshed or removed. Try again when it finishes.")
        store.write({"action": "forget", "state": "running", "ip": who, "by": email, "startedAt": None,
                     "finishedAt": None, "ok": None, "error": None}, "refresh-status.json")
        try:
            server.start_forget(email, ip, key) if key else server.start_forget(email, ip)
        except Exception:
            store.release("refresh.lock")
            store.write({"action": "forget", "state": "failed", "ip": who, "by": email, "ok": False,
                         "error": "The collector could not be started on the server."}, "refresh-status.json")
            log.exception("Could not start removing %s", who)
            return self._error(500, "The collector could not be started on the server.")
        store.audit(f"forget-request ip={who} by={email} status={status or 'not-listed'} from={self.client_address[0]}")
        self._send(202, {"started": True, "ip": who})

    # ---- switch terminal: admin sessions on the switches (terminal.py), for the [terminal] list only ----
    def _terminal(self, path, body=None):
        """Every terminal request. body: None for a GET. The permission checks come before anything else."""
        if not self._origin_allowed():  # unlike the other requests, also when there is none
            return self._error(403, "Origin not allowed")
        email = self._auth()
        if not email:
            return
        if email not in self.server.cfg["terminal"]["users"]:
            log.info("denied %s (403, terminal)", email)
            return self._error(403, TERMINAL_REFUSAL)
        try:
            if path == TERMINAL + "open" and body is not None:
                return self._terminal_open(email, body)
            route = TERMINAL_ROUTE.fullmatch(path)
            if not route or (route[2] == "output") != (body is None):
                return self._error(404, "Not found")
            session = self.server.terminals.get(route[1], email)
            if body is None:
                return self._terminal_output(session)
            self._terminal_do(session, route[2], body)
        except Refused as exc:
            self._error(exc.status, str(exc), **({"retry": True} if exc.retry else {}))

    def _terminal_open(self, email, body):
        """Log in to one switch. Body {"ip": any IP of the switch, "cols", "rows"}; the addresses, the platform
        and the login come from the switch's row in the dashboard data, never from the request."""
        try:
            posted = _posted(body)
            cols, rows = _window(posted)
            ip = posted.get("ip")
            ip = str(ipaddress.IPv4Address(ip if isinstance(ip, str) else ""))
        except ValueError:
            return self._error(400, "That is not a valid switch IP address and window size.")
        server, cfg = self.server, self.server.cfg
        row = server.switch_row(ip=ip)
        if row is None:
            return self._error(404, "This address is not a switch from the last full discovery run.")
        if row["status"] != "ok" or not row["credentialSet"]:
            return self._error(409, "The dashboard cannot log in to this switch. Use Reconnect first.")
        ips = [i for i in dict.fromkeys([row["ip"], *row["ips"]]) if config_mod.in_scope(cfg, i)]  # main IP first
        if not ips:
            return self._error(409, f"Every IP of {ip}'s switch is now out of scope or excluded.")
        try:
            logins = {name: (user, password) for name, user, password in creds.switch_sets(cfg)}
        except creds.CredentialReadError as exc:
            log.warning("terminal: %s", exc)
            return self._error(409, "The saved passwords could not be read on the campus server.")
        except creds.CredentialError as exc:
            log.warning("terminal: %s", exc)
            logins = {}
        login = logins.get(row["credentialSet"])
        if login is None:
            return self._error(409, "The password for this switch's login is not stored on the campus server.")
        try:
            sid = server.terminals.open(email, self.client_address[0], row, ips, row["credentialSet"], login,
                                        row["platform"], cols, rows, server.verifier.expires_at(self._token()))
        except OSError as exc:  # the audit log cannot be written
            log.error("terminal: not opened: %s", exc)
            return self._error(500, "The terminal could not be started on the server.")
        self._send(202, {"id": sid})

    def _terminal_do(self, session, action, body):
        """input {"seq", "data"}, resize {"cols", "rows"}, alive and close (their body does not matter)."""
        if action == "input":
            try:
                posted = _posted(body)
                seq, data = posted.get("seq"), posted.get("data")
                if type(seq) is not int or seq < 1 or not isinstance(data, str):
                    raise ValueError("seq or data")
            except ValueError:
                return self._error(400, "That is not valid typing.")
            session.type(seq, data)
        elif action == "resize":
            try:
                size = _window(_posted(body))
            except ValueError:
                return self._error(400, "That is not a valid window size.")
            session.resize(*size)
        elif action == "alive":
            session.alive(self.server.verifier.expires_at(self._token()))
        else:
            session.end("user")
        self._send(200, {"ok": True})

    def _terminal_output(self, session):
        """One long answer: a JSON line for every event, until the session ends. When a line cannot be written
        (the write fails, or takes longer than `timeout`), the browser is gone and the session ends."""
        session.attach()
        last = None
        try:
            self._start(200, "application/x-ndjson")
            self.send_header("Transfer-Encoding", "chunked")
            self.send_header("Connection", "close")
            self.end_headers()
            while last != "end":
                for event in session.events(BEAT_SECONDS) or [{"t": "beat"}]:
                    line = json.dumps(event).encode() + b"\n"
                    self.wfile.write(b"%x\r\n%s\r\n" % (len(line), line))
                    last = event["t"]
            self.wfile.write(b"0\r\n\r\n")
        except OSError:
            pass
        finally:
            session.end("browser-gone")  # does nothing when the session has ended already

    # ---- CCTV dashboard: own allowlist, data read from SolarWinds by the in-process poller ----
    def _cctv_auth(self):
        if self.server.cctv is None:
            self._error(404, "CCTV monitoring is not set up on the campus server ([cctv] in config.toml).")
            return None
        return self._auth(self.server.cfg["cctv"]["viewers"], CCTV_REFUSAL)

    def _cctv_get(self, path):
        email = self._cctv_auth()
        if not email:
            return
        store = self.server.store
        if path == "/api/v1/cctv/me":
            return self._send(200, {"email": email, "canRefresh": True,
                                    "canCheckRecordings": self.server.recording is not None, **self.server.about})
        if path == "/api/v1/cctv/status":
            return self._send(200, {"poll": store.read("cctv-status.json", default={}) or {},
                                    "polling": self.server.cctv.running(),
                                    "recordingCheck": self.server.recording.state() if self.server.recording else None,
                                    "pollMinutes": self.server.cfg["cctv"]["poll_minutes"]})
        if path == "/api/v1/cctv/snapshot":
            return self._file("cctv.json", "application/json")
        return self._error(404, "Not found")

    def _cctv_refresh(self):
        email = self._cctv_auth()
        if not email:
            return
        if not self.server.cctv.request(email):
            return self._error(409, "SolarWinds is being read right now. The page updates when it finishes.")
        self.server.store.audit(f"cctv-refresh-request by={email} from={self.client_address[0]}")
        self._send(202, {"started": True})

    def _cctv_recording_check(self):
        email = self._cctv_auth()
        if not email:
            return
        if self.server.recording is None:
            return self._error(404, "The recording check is off on the campus server.")
        if not self.server.recording.request(email):
            return self._error(409, "A recording check is already running. The page updates when it finishes.")
        self.server.store.audit(f"cctv-recording-request by={email} from={self.client_address[0]}")
        self._send(202, {"started": True})


class NetmonServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, cfg, verifier=None, start_run=None, ssl_ctx=None, start_refresh=None, cctv=None,
                 start_forget=None):
        srv = cfg["server"]
        self.cfg = cfg
        self.store = Store(cfg["collector"]["data_dir"])
        self.terminals = Manager(cfg, self.store)  # first: server_close() needs it, also when the address is in use
        super().__init__((srv["host"], srv["port"]), Handler)
        self.ssl_ctx = ssl_ctx
        self.files = FileCache()
        self.verifier = verifier or Verifier(srv["google_client_id"], srv["allowed_domains"], srv["network_team"])
        self.start_run = start_run or self._spawn_run
        self.start_refresh = start_refresh or self._spawn_refresh
        self.start_forget = start_forget or self._spawn_forget
        self._known = (None, {})
        if cctv is None and cfg.get("cctv", {}).get("enabled"):
            from .cctv import Poller
            cctv = Poller(cfg, self.store)
        self.cctv = cctv  # None: CCTV routes answer 404 "not set up"
        # Read once, at start: after an update the files are new, but this process still runs the old release.
        self.about = {"apiVersion": API_VERSION, "campuses": cfg["campus"]["serves"], "release": release.read()}
        self.recording = None  # RecordingPoller, set by serve() when the recording check is on

    def _index(self):
        """({ip: row}, {id: row}) of the switches in latest.json, re-read only when the file changes.

        A row is {"id", "ip", "ips", "status", "hostname", "platform", "credentialSet"}. Rows from an older
        collector have no id or ips: ips is [ip] and the id "ip:<ip>". A replaced switch has ips [] (and is found by
        its id only)."""
        cached = self.files.get(self.store.path("latest.json"))
        if cached is None:
            return {}, {}
        raw = cached[0]
        if self._known[0] is not raw:
            by_ip, by_id = {}, {}
            for d in json.loads(raw).get("devices", []):
                ip = d.get("ip") or ""
                ips = [i for i in (d.get("ips") if isinstance(d.get("ips"), list) else None) or ([ip] if ip else [])
                       if isinstance(i, str)]
                row = {"id": d.get("id") or ("ip:" + ip if ip else ""), "ip": ip, "ips": ips, "status": d.get("status"),
                       **{k: d.get(k) or "" for k in ("hostname", "platform", "credentialSet")}}
                for i in ips:
                    by_ip[i] = row
                if row["id"]:
                    by_id[row["id"]] = row
            self._known = (raw, (by_ip, by_id))
        return self._known[1]

    def known_switches(self):
        """Every IP of every switch row in latest.json; only these may be refreshed (no logins to arbitrary addresses)."""
        return frozenset(self._index()[0])

    def switch_row(self, ip=None, key=None):
        """The row owning an IP (any of its ips) or an id, or None."""
        by_ip, by_id = self._index()
        return by_ip.get(ip) if ip is not None else by_id.get(key)

    def switch_status(self, ip):
        """Status of the switch owning this IP in latest.json ("ok", "warning", "failed", "no-ssh", "down"), or None."""
        row = self.switch_row(ip=ip)
        return row["status"] if row else None

    def finish_request(self, request, client_address):
        # TLS handshake in the worker thread so a slow client cannot stall accept().
        if self.ssl_ctx is None:
            return super().finish_request(request, client_address)
        request.settimeout(30)
        try:
            tls = self.ssl_ctx.wrap_socket(request, server_side=True)
        except (ssl.SSLError, OSError):
            return
        try:
            super().finish_request(tls, client_address)
        finally:
            try:
                tls.close()
            except OSError:
                pass

    def server_close(self):
        super().server_close()
        self.terminals.close_all("restart")

    def _spawn_run(self, email):
        self._spawn(["run", "--trigger", "manual", "--by", email], "manual-run.log")

    def _spawn_refresh(self, email, ip):
        # --locked: this request already holds refresh.lock; the child releases it when done.
        self._spawn(["refresh", "--ip", ip, "--by", email, "--locked"], "refresh.log")

    def _spawn_forget(self, email, ip, key=None):
        # By id for a switch given by its key (a replaced switch has no IP). Both values were validated by the handler.
        target = ["--id", key] if key else ["--ip", ip]
        self._spawn(["forget", *target, "--by", email, "--locked"], "refresh.log")

    def _spawn(self, args, log_name):
        python = self.cfg["server"]["python"] or sys.executable
        cmd = [python, "-m", "netmon", "--config", self.cfg["_path"], *args]
        logfile = open(self.store.path(log_name), "ab")
        flags = 0
        if os.name == "nt":
            flags = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.DETACHED_PROCESS
        subprocess.Popen(cmd, cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                         stdout=logfile, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, creationflags=flags)


def serve(cfg, dev_http=False):
    srv = cfg["server"]
    if not srv["google_client_id"] or not srv["network_team"]:
        raise SystemExit("server.google_client_id and server.network_team must be set in config.toml")
    if dev_http:
        cfg["server"]["host"] = "127.0.0.1"
        cfg["server"]["allowed_origins"] = list(srv["allowed_origins"]) + ["http://127.0.0.1:8765"]
    ctx = None
    if not dev_http:
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.minimum_version = ssl.TLSVersion.TLSv1_2
        ctx.load_cert_chain(srv["cert_file"], srv["key_file"])
    httpd = NetmonServer(cfg, ssl_ctx=ctx)
    if httpd.cctv is not None:
        if not cfg["cctv"]["viewers"]:
            log.warning("[cctv] viewers is empty: nobody can open the CCTV dashboard")
        httpd.cctv.start()
        log.info("CCTV: reading SolarWinds %s every %s min", cfg["cctv"]["solarwinds_host"], cfg["cctv"]["poll_minutes"])
        cc = cfg["cctv"]
        if cc["source"] == "sheet" and cc["recording_check"]:
            from .cctv_recording_service import RecordingPoller
            httpd.recording = RecordingPoller(cfg, httpd.cctv.store, publish=httpd.cctv.refresh_and_wait)
            httpd.recording.start()
            log.info("CCTV recording check: every %s min", cc["recording_minutes"])
    httpd.terminals.start()
    log.info("netmon API listening on %s://%s:%s", "http" if dev_http else "https", srv["host"], srv["port"])
    try:
        httpd.serve_forever()
    finally:
        httpd.server_close()
