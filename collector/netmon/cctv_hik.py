"""Read-only Hikvision NVR client (ISAPI over HTTP, Digest login) for the CCTV recording check.

Same interface and exceptions as cctv_nvr.NvrClient (login, logout, device, clock, disks, channels, find_files),
so the recording round treats both brands alike.

Safety rules:
- Only the requests in ALLOWED are ever sent: GETs of status pages and POST /ISAPI/ContentMgmt/search (a read).
  Anything else raises before sending.
- Digest login is done here, not by urllib's handler: that handler resends a refused password up to five times,
  which can lock a Hikvision account. Here a password goes out once per client; a refused login raises
  NvrLoginRefused and is never retried. A "stale nonce" answer is not a refusal: the request is repeated once
  with the new nonce.
- Never HTTP Basic: a challenge that offers only Basic is refused before any password is sent.
- Only the digest hash of the password (HA1) is kept, in memory, for the client's lifetime; the password is dropped.
- Camera details from InputProxy: only channel/ip/name are kept (the camera user name is dropped).
- NVR times: search times are sent and read as NVR local time (IST) when times="local" (Hikvision firmware
  commonly writes local time with a "Z" suffix); an explicit +hh:mm offset in an answer is always honoured.
  Everything returned is UTC-aware.
"""
import hashlib
import http.client
import logging
import os
import re
import time
import urllib.error
import urllib.request
import uuid
import xml.etree.ElementTree as ET
from datetime import datetime, timezone

from .cctv_mail import IST
from .cctv_nvr import UA, NvrError, NvrLoginRefused, NvrTimeout, NvrUnreachable, _ip, _is_timeout

log = logging.getLogger("netmon.cctv.hik")

LOGIN_PATH = "/ISAPI/Security/userCheck"
SEARCH_PATH = "/ISAPI/ContentMgmt/search"
ALLOWED = frozenset({
    ("GET", LOGIN_PATH), ("GET", "/ISAPI/System/deviceInfo"), ("GET", "/ISAPI/System/time"),
    ("GET", "/ISAPI/ContentMgmt/Storage"), ("GET", "/ISAPI/ContentMgmt/InputProxy/channels"),
    ("POST", SEARCH_PATH),
})
PAGE = 50                                  # search results per request
MAX_BODY = 8 * 1024 * 1024
TIME_FMT = "%Y-%m-%dT%H:%M:%SZ"
TIMING = ("timing",)                       # record types that mean continuous (scheduled) recording


class NvrNotHikvision(NvrError):
    """The device has no ISAPI login (not a Hikvision); no password was sent."""


def md5(text):
    return hashlib.md5(text.encode("utf-8")).hexdigest()


def _challenges(headers):
    """{"digest": {...}, "basic": {...}} from the WWW-Authenticate headers."""
    out = {}
    values = (headers.get_all("WWW-Authenticate") if headers is not None else None) or []
    for value in values:
        scheme, _, rest = value.strip().partition(" ")
        out[scheme.lower()] = {k.lower(): v1 if v1 else v2
                               for k, v1, v2 in re.findall(r'(\w+)\s*=\s*(?:"([^"]*)"|([^\s,]+))', rest)}
    return out


def _xml(body):
    """Root element with namespaces stripped, or None."""
    if not body:
        return None
    try:
        root = ET.fromstring(body)
    except ET.ParseError:
        return None
    for el in root.iter():
        if isinstance(el.tag, str) and "}" in el.tag:
            el.tag = el.tag.split("}", 1)[1]
    return root


def _text(el, path):
    if el is None:
        return None
    found = el.find(path)
    value = (found.text or "").strip() if found is not None else ""
    return value or None


def _status_note(root):
    """A short reason from an ISAPI ResponseStatus / userCheck body ("" when there is none)."""
    if root is None:
        return ""
    bits = [b for b in (_text(root, "statusString"), _text(root, "subStatusCode")) if b]
    if _text(root, "retryLoginTime"):
        bits.append("attempts left %s" % _text(root, "retryLoginTime"))
    if (_text(root, "lockStatus") or "").lower() == "lock":
        bits.append("account locked" + (" for %s s" % _text(root, "unlockTime") if _text(root, "unlockTime") else ""))
    return ", ".join(bits)


class HikClient:
    def __init__(self, host, port, username, password, timeout, search_timeout, delay=0.2, times="local"):
        self.base = "http://%s:%d" % (host, int(port))
        self.username = username
        self._password = password
        self.timeout = timeout
        self.search_timeout = search_timeout
        self.delay = delay
        self.local_times = times != "utc"
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        self._attempted = False
        self._proven = False
        self._ha1 = None
        self._digest = None                # the server's Digest challenge in use
        self._nc = 0

    def __repr__(self):
        return "HikClient(%s, user=%s)" % (self.base, self.username)

    def __enter__(self):
        self.login()
        return self

    def __exit__(self, *exc):
        self.logout()
        return False

    # ------------------------------------------------------------------ transport
    def _send(self, method, path, body, timeout, auth):
        """One HTTP request: (status, headers, body bytes). Raises NvrTimeout / NvrUnreachable on transport errors."""
        if (method, path) not in ALLOWED:
            raise NvrError("%s %s is not on the read-only list; not sent" % (method, path))
        if self.delay:
            time.sleep(self.delay)
        req = urllib.request.Request(self.base + path, data=body, method=method, headers={"User-Agent": UA})
        if body is not None:
            req.add_header("Content-Type", "application/xml")
        if auth:
            req.add_header("Authorization", auth)
        try:
            with self._opener.open(req, timeout=timeout) as r:
                return r.status, r.headers, r.read(MAX_BODY)
        except urllib.error.HTTPError as e:
            try:
                data = e.read(MAX_BODY)
            except (OSError, http.client.HTTPException):
                data = b""
            finally:
                e.close()
            return e.code, e.headers, data
        except (urllib.error.URLError, OSError) as e:
            raise (NvrTimeout if _is_timeout(e) else NvrUnreachable)(
                "%s %s: %s" % (method, path, getattr(e, "reason", e))) from None
        except http.client.HTTPException as e:
            raise (NvrError if self._proven else NvrUnreachable)(
                "%s %s: bad HTTP answer (%s)" % (method, path, type(e).__name__)) from None

    def _authorization(self, method, path):
        d = self._digest
        self._nc += 1
        ha2 = md5("%s:%s" % (method, path))
        parts = ['username="%s"' % self.username, 'realm="%s"' % d.get("realm", ""), 'nonce="%s"' % d.get("nonce", ""),
                 'uri="%s"' % path, 'algorithm="MD5"']
        qops = [q.strip() for q in d.get("qop", "").split(",") if q.strip()]
        if "auth" in qops:
            nc, cnonce = "%08x" % self._nc, os.urandom(8).hex()
            response = md5("%s:%s:%s:%s:auth:%s" % (self._ha1, d.get("nonce", ""), nc, cnonce, ha2))
            parts += ['qop=auth', 'nc=%s' % nc, 'cnonce="%s"' % cnonce]
        else:
            response = md5("%s:%s:%s" % (self._ha1, d.get("nonce", ""), ha2))
        parts.append('response="%s"' % response)
        if "opaque" in d:
            parts.append('opaque="%s"' % d["opaque"])
        return "Digest " + ", ".join(parts)

    def _request(self, method, path, body=None, search=False):
        """One authenticated request after login; returns the parsed XML root. Any non-200 answer raises NvrError.
        Timeouts: NvrTimeout for searches, NvrUnreachable otherwise (as NvrClient)."""
        if not self._proven:
            raise NvrError("not logged in")
        timeout = self.search_timeout if search else self.timeout
        for attempt in (1, 2):
            try:
                status, headers, data = self._send(method, path, body, timeout, self._authorization(method, path))
            except NvrTimeout as e:
                if search:
                    raise
                raise NvrUnreachable(str(e)) from None
            if status != 401:
                break
            digest = _challenges(headers).get("digest") or {}
            if attempt == 1 and digest.get("stale", "").lower() == "true":
                self._digest, self._nc = digest, 0         # nonce expired: not a refusal, repeat once
                continue
            self._proven = False
            raise NvrError("%s %s: the NVR ended the login (HTTP 401)" % (method, path))
        root = _xml(data)
        if status != 200:
            note = _status_note(root)
            raise NvrError("%s %s: HTTP %s%s" % (method, path, status, " (%s)" % note if note else ""))
        if root is None:
            raise NvrError("%s %s: HTTP %s, no XML" % (method, path, status))
        return root

    # ------------------------------------------------------------------ login / logout
    def login(self):
        """One login attempt per client, never retried. Only the digest hash of the password is kept."""
        if self._attempted:
            raise NvrError("login already attempted with this client; make a new one")
        self._attempted = True
        password, self._password = self._password, None
        try:
            status, headers, _ = self._send("GET", LOGIN_PATH, None, self.timeout, None)
        except NvrTimeout as e:
            raise NvrUnreachable(str(e)) from None
        if status != 401:
            raise NvrNotHikvision("no Hikvision login challenge at %s (HTTP %s); no password sent" % (LOGIN_PATH, status))
        ch = _challenges(headers)
        digest = ch.get("digest")
        if not digest:
            if "basic" in ch:
                raise NvrLoginRefused("NVR offers only Basic login", password_sent=False)
            raise NvrNotHikvision("no Digest login challenge at %s; no password sent" % LOGIN_PATH)
        if digest.get("algorithm", "MD5").upper() != "MD5":
            raise NvrLoginRefused("NVR login uses digest algorithm %r, which is not supported" % digest["algorithm"],
                                  password_sent=False)
        self._digest, self._nc = digest, 0
        self._ha1 = md5("%s:%s:%s" % (self.username, digest.get("realm", ""), password))
        del password
        try:
            status, headers, data = self._send("GET", LOGIN_PATH, None, self.timeout, self._authorization("GET", LOGIN_PATH))
        except NvrTimeout as e:
            raise NvrUnreachable(str(e)) from None
        root = _xml(data)
        if status != 200 or (_text(root, "statusValue") not in (None, "200")):
            note = _status_note(root)
            self._ha1 = None
            raise NvrLoginRefused("NVR refused the login (HTTP %s%s); one attempt made, not retried"
                                  % (status, ", " + note if note else ""))
        self._proven = True

    def logout(self):
        """Digest has no session to close; forget the hash. Never raises."""
        self._proven = False
        self._ha1 = None

    # ------------------------------------------------------------------ reads
    def device(self):
        root = self._request("GET", "/ISAPI/System/deviceInfo")
        ver, built = _text(root, "firmwareVersion"), _text(root, "firmwareReleasedDate")
        return {"model": _text(root, "model"), "serial": _text(root, "serialNumber"),
                "firmware": ("%s (%s)" % (ver, built) if built else ver) if ver else None}

    def _parse_time(self, text):
        text = str(text or "").strip()
        if not text:
            return None
        local = self.local_times and (text.endswith("Z") or not re.search(r"[+-]\d\d:?\d\d$", text))
        try:
            dt = datetime.fromisoformat(text[:-1] if text.endswith("Z") else text)
        except ValueError:
            return None
        if local:
            dt = dt.replace(tzinfo=IST)
        elif dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)

    def _fmt_time(self, dt):
        if dt.tzinfo is None:
            raise ValueError("find_files needs timezone-aware datetimes")
        return dt.astimezone(IST if self.local_times else timezone.utc).strftime(TIME_FMT)

    def clock(self):
        text = _text(self._request("GET", "/ISAPI/System/time"), "localTime")
        if text and re.search(r"[+-]\d\d:?\d\d$", text):
            t = self._parse_time(text)                     # localTime with its offset: exact
        else:
            try:
                t = datetime.fromisoformat((text or "").rstrip("Z")).replace(tzinfo=IST).astimezone(timezone.utc)
            except ValueError:
                t = None
        if t is None:
            raise NvrError("/ISAPI/System/time gave no readable time")
        return t

    def disks(self):
        root = self._request("GET", "/ISAPI/ContentMgmt/Storage")
        return [{"name": _text(h, "hddName") or "hdd%s" % (_text(h, "id") or "?"), "state": _text(h, "status")}
                for h in root.iter("hdd")]

    def channels(self):
        """1-based IP channels from InputProxy. Only channel/ip/name/enabled leave this method."""
        root = self._request("GET", "/ISAPI/ContentMgmt/InputProxy/channels")
        out = []
        for ch in root.iter("InputProxyChannel"):
            try:
                n = int(_text(ch, "id"))
            except (TypeError, ValueError):
                continue
            ip = _ip(_text(ch, "sourceInputPortDescriptor/ipAddress"))
            out.append({"channel": n, "ip": ip, "name": _text(ch, "name") or "", "enabled": bool(ip)})
        return sorted(out, key=lambda c: c["channel"])

    def find_files(self, channel, start, end, limit):
        """Main-stream recordings of a 1-based channel overlapping [start, end], oldest first, at most `limit`,
        as {"start", "end" (UTC-aware), "stream", "flags"}. Any NVR error raises; timeouts are NvrTimeout."""
        track = int(channel) * 100 + 1
        search_id = str(uuid.uuid4()).upper()
        files, position = [], 0
        while len(files) < limit:
            count = min(PAGE, limit - len(files))
            body = ('<?xml version="1.0" encoding="UTF-8"?><CMSearchDescription><searchID>%s</searchID>'
                    '<trackList><trackID>%d</trackID></trackList><timeSpanList><timeSpan><startTime>%s</startTime>'
                    '<endTime>%s</endTime></timeSpan></timeSpanList><maxResults>%d</maxResults>'
                    '<searchResultPostion>%d</searchResultPostion><metadataList><metadataDescriptor>'
                    '//recordType.meta.std-cgi.com</metadataDescriptor></metadataList></CMSearchDescription>'
                    % (search_id, track, self._fmt_time(start), self._fmt_time(end), count, position))
            root = self._request("POST", SEARCH_PATH, body.encode("utf-8"), search=True)
            state = (_text(root, "responseStatusStrg") or "").upper()
            if state == "NO MATCHES":
                break
            if (_text(root, "responseStatus") or "true").lower() != "true" or state not in ("OK", "MORE"):
                raise NvrError("recording search on channel %s: %s" % (channel, state or "no status"))
            items = list(root.iter("searchMatchItem"))
            for item in items[:count]:
                s, e = self._parse_time(_text(item, "timeSpan/startTime")), self._parse_time(_text(item, "timeSpan/endTime"))
                if s is None or e is None:
                    continue
                kinds = [str(m.text or "").strip().rsplit("/", 1)[-1] for m in item.iter("metadataDescriptor")]
                flags = ["Timing" if k.lower() in TIMING else k for k in kinds if k]
                files.append({"start": s, "end": e, "stream": "Main", "flags": flags})
            position += len(items)
            if state != "MORE" or not items:
                break
        return files[:limit]
