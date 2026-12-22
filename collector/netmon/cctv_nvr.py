"""Read-only Dahua NVR client (web JSON-RPC, "RPC2") for the CCTV recording check.

Ported from the 2 December probe (network/runbooks/cctv-nvr-probe.py, RpcClient + RpcBackend), which worked
against the campus NVRs. Wire behaviour kept: two-stage challenge login on /RPC2_Login, session in the JSON body
and in the DhWebClientSessionID cookie, keepAlive every 30 s during long work, <service>.factory.instance
fallback for storage, mediaFileFind create -> findFile -> findNextFile ... -> close -> destroy.

Safety rules:
- Only the methods in ALLOWED_METHODS are ever sent (all reads); anything else raises before sending.
- One password attempt per client: a refused login raises NvrLoginRefused and the client never retries.
- OldDigest (NVRs from about 2016) sends a code that depends only on the password, so whoever sees it can reuse it.
  It is sent only to the NVRs listed in cctv.nvr_old_login; any other NVR asking for it gets no password.
- Never HTTP Basic, never CGI: a challenge that offers only Basic is refused before any password is sent.
- Camera passwords in RemoteDevice / getCameraAll answers are dropped at once: only channel/ip/name/enabled
  are kept or returned.
- NVR times are NVR local time (IST); everything returned is UTC-aware.
"""
import hashlib
import http.client
import json
import logging
import re
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

from .cctv_mail import IST

log = logging.getLogger("netmon.cctv.nvr")

ALLOWED_METHODS = frozenset({
    "global.login", "global.logout", "global.keepAlive", "global.getCurrentTime",
    "magicBox.getDeviceType", "magicBox.getSerialNo", "magicBox.getSoftwareVersion",
    "storage.getDeviceAllInfo", "storage.factory.instance",
    "configManager.getConfig",
    "LogicDeviceManager.getCameraAll",
    "mediaFileFind.factory.create", "mediaFileFind.findFile", "mediaFileFind.findNextFile",
    "mediaFileFind.close", "mediaFileFind.destroy",
})
# cleanup calls go out without a keepAlive first: a failing keepAlive must never keep logout / close / destroy back
NO_KEEPALIVE_BEFORE = frozenset({"global.keepAlive", "global.logout", "mediaFileFind.close", "mediaFileFind.destroy"})
LOGIN_SCHEMES = ("Default", "OldDigest")  # "Basic" is never used; OldDigest only for NVRs listed in cctv.nvr_old_login
TIME_FMT = "%Y-%m-%d %H:%M:%S"
PAGE = 100                                # findNextFile count
UA = "svv-netmon-cctv/1"
PLACEHOLDER_IPS = ("", "0.0.0.0", "192.168.0.0")
REMOTE_PREFIX = "uuid:System_CONFIG_NETCAMERA_INFO_"


class NvrError(Exception):
    pass


class NvrUnreachable(NvrError):
    pass


class NvrLoginRefused(NvrError):
    def __init__(self, message, password_sent=True):
        super().__init__(message)
        self.password_sent = password_sent


class NvrTimeout(NvrError):
    pass


class NvrNotDahua(NvrError):
    """The device did not answer the Dahua login challenge (another brand); no password was sent."""


def md5u(text):
    return hashlib.md5(text.encode("utf-8")).hexdigest().upper()


def old_digest(password):
    """The 8-character code of Dahua's OldDigest login: pairs of MD5 bytes, mod 62, as 0-9 A-Z a-z (taken from the
    NVR web page, rpcLogin.js DH_Superencipherment)."""
    d = hashlib.md5(password.encode("utf-8")).digest()
    return "".join("0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"[(d[i] + d[i + 1]) % 62]
                   for i in range(0, 16, 2))


def _is_timeout(exc):
    return isinstance(exc, TimeoutError) or isinstance(getattr(exc, "reason", None), TimeoutError)


def _parse_ist(text):
    text = re.sub(r"(?<=[-:]) (?=\d)", "0", str(text or "").strip())   # older NVRs: "2026-12- 9 17: 0: 1"
    try:
        return datetime.strptime(text, TIME_FMT).replace(tzinfo=IST).astimezone(timezone.utc)
    except ValueError:
        return None


def _fmt_ist(dt):
    if dt.tzinfo is None:
        raise ValueError("find_files needs timezone-aware datetimes")
    return dt.astimezone(IST).strftime(TIME_FMT)


def _ip(value):
    value = str(value or "").strip()
    return None if value in PLACEHOLDER_IPS else value


def _on(value):
    if value is None:
        return True
    if isinstance(value, str):
        return value.strip().lower() == "true"
    return bool(value)


def _refused(reply):
    return "authority" in str((reply.get("error") or {}).get("message") or "").lower()


def _file(item):
    start, end = _parse_ist(item.get("StartTime")), _parse_ist(item.get("EndTime"))
    if start is None or end is None:
        return None
    flags = item.get("Flags") or []
    return {"start": start, "end": end, "stream": str(item.get("VideoStream") or "Main"),
            "flags": [str(x) for x in (flags if isinstance(flags, list) else [flags])]}


class NvrClient:
    KEEPALIVE_S = 30

    def __init__(self, host, port, username, password, timeout, search_timeout, delay=0.2, old_login=False):
        self.base = "http://%s:%d" % (host, int(port))
        self.username = username
        self._password = password
        self.timeout = timeout
        self.search_timeout = search_timeout
        self.delay = delay              # pause before every request, as the probe did, so the NVR is not loaded
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        self._session = None
        self._seq = 0
        self._attempted = False
        self.old_login = bool(old_login)   # this NVR may be sent the OldDigest code
        self._proven = False
        self._last_alive = 0.0
        self._in_search = False

    def __repr__(self):
        return "NvrClient(%s, user=%s)" % (self.base, self.username)

    def __enter__(self):
        self.login()
        return self

    def __exit__(self, *exc):
        self.logout()
        return False

    # ------------------------------------------------------------------ transport
    def _post(self, path, payload, timeout):
        if self.delay:
            time.sleep(self.delay)
        self._seq += 1
        payload["id"] = self._seq
        if self._session is not None:
            payload["session"] = self._session
        req = urllib.request.Request(self.base + path, data=json.dumps(payload).encode("utf-8"),
                                     headers={"User-Agent": UA, "Content-Type": "application/json"})
        if self._session is not None:
            req.add_header("Cookie", "DhWebClientSessionID=%s" % self._session)
        try:
            with self._opener.open(req, timeout=timeout) as r:
                status, body = r.status, r.read()
        except urllib.error.HTTPError as e:
            status = e.code
            try:
                body = e.read()
            except (OSError, http.client.HTTPException):
                body = b""
        except (urllib.error.URLError, OSError) as e:
            raise (NvrTimeout if _is_timeout(e) else NvrUnreachable)(
                "%s: %s" % (payload.get("method"), getattr(e, "reason", e))) from None
        except http.client.HTTPException as e:      # BadStatusLine, IncompleteRead, LineTooLong: not OSError
            raise (NvrError if self._proven else NvrUnreachable)(
                "%s: bad HTTP answer (%s)" % (payload.get("method"), type(e).__name__)) from None
        try:
            data = json.loads(body.decode("utf-8", "replace")) if body else None
        except ValueError:
            data = None
        return status, data if isinstance(data, dict) else None

    def _call(self, method, params=None, obj=None, search=False):
        """One RPC after login. Refuses, before sending, anything not in ALLOWED_METHODS.

        Search calls use search_timeout, the rest timeout. A timeout is NvrTimeout anywhere inside find_files
        and NvrUnreachable elsewhere."""
        if method not in ALLOWED_METHODS or method == "global.login":
            raise NvrError("method %r is not on the read-only list; not sent" % method)
        if not self._proven:
            raise NvrError("not logged in")
        if method not in NO_KEEPALIVE_BEFORE and time.monotonic() - self._last_alive > self.KEEPALIVE_S:
            self._keepalive()
        payload = {"method": method, "params": params}
        if obj is not None:
            payload["object"] = obj
        try:
            status, data = self._post("/RPC2", payload, self.search_timeout if search else self.timeout)
        except NvrTimeout as e:
            if search or self._in_search:
                raise
            raise NvrUnreachable(str(e)) from None
        if data is None:
            raise NvrError("%s: HTTP %s, no JSON" % (method, status))
        msg = str((data.get("error") or {}).get("message") or "").lower()
        if "session" in msg and ("invalid" in msg or "timeout" in msg):
            self._proven = False
            raise NvrError("the NVR ended the login session (%s)" % msg)
        if data.get("error"):
            log.debug("%s %s: %s", self.base, method, data["error"].get("message"))
        return data

    def _keepalive(self):
        self._last_alive = time.monotonic()
        self._call("global.keepAlive", {"timeout": 300, "active": True})

    def _read(self, method, params=None):
        """A read that may need an object: retry once with <service>.factory.instance (allowed for storage only)."""
        r = self._call(method, params)
        instance = method.rsplit(".", 1)[0] + ".factory.instance"
        if r.get("params") is None and r.get("result") is not True and not _refused(r) \
                and instance in ALLOWED_METHODS:
            obj = self._call(instance).get("result")
            if obj and obj is not True:
                r2 = self._call(method, params, obj)
                if r2.get("params") is not None or r2.get("result") is True:
                    return r2
        return r

    # ------------------------------------------------------------------ login / logout
    def login(self):
        """One login attempt per client, never retried. The password is dropped from memory after use."""
        if self._attempted:
            raise NvrError("login already attempted with this client; make a new one")
        self._attempted = True
        password, self._password = self._password, None
        base = {"userName": self.username, "clientType": "Web3.0", "loginType": "Direct"}
        try:
            status, data = self._post("/RPC2_Login", {"method": "global.login", "params": dict(base, password="")},
                                      self.timeout)
        except NvrTimeout as e:
            raise NvrUnreachable(str(e)) from None
        if data is None:
            raise NvrNotDahua("the NVR did not answer the login challenge with JSON (HTTP %s); no password sent"
                              % status)
        self._session = data.get("session")
        p = data.get("params") or {}
        enc = p.get("encryption") or "Default"
        if enc == "Basic":
            raise NvrLoginRefused("NVR offers only Basic login", password_sent=False)
        if enc not in LOGIN_SCHEMES:
            raise NvrLoginRefused("NVR login uses encryption %r, which is not supported" % enc, password_sent=False)
        if enc == "OldDigest" and not self.old_login:
            raise NvrLoginRefused("NVR uses the older login (OldDigest); no password sent. To allow it, add this NVR's "
                                  "IP to nvr_old_login under [cctv] in config.toml", password_sent=False)
        realm, rnd = p.get("realm", ""), p.get("random", "")
        hashed = old_digest(password) if enc == "OldDigest" else \
            md5u("%s:%s:%s" % (self.username, rnd, md5u("%s:%s:%s" % (self.username, realm, password))))
        try:
            status, data = self._post("/RPC2_Login", {"method": "global.login",
                                                      "params": dict(base, password=hashed, authorityType=enc)},
                                      self.timeout)
        except NvrTimeout as e:
            raise NvrUnreachable(str(e)) from None
        if data is None or data.get("result") is not True:
            d = data or {}
            err, p = d.get("error") or {}, d.get("params") or {}
            extra = []
            if "remainLoginTimes" in p:
                extra.append("attempts left %s" % p.get("remainLoginTimes"))
            if p.get("remainLockSecond"):
                extra.append("locked for %s s" % p.get("remainLockSecond"))
            raise NvrLoginRefused("NVR refused the login (%s%s); one attempt made, not retried"
                                  % (err.get("message") or "HTTP %s" % status,
                                     ", " + ", ".join(extra) if extra else ""))
        self._session = data.get("session", self._session)
        self._proven = True
        self._keepalive()

    def logout(self):
        """Never raises."""
        if not self._proven:
            return
        try:
            self._call("global.logout")
        except Exception as e:      # noqa: BLE001 - logout must never raise
            log.debug("%s logout: %s", self.base, e)
        finally:
            self._proven = False
            self._session = None

    # ------------------------------------------------------------------ reads
    def device(self):
        out = {}
        for key, method, field in (("model", "magicBox.getDeviceType", "type"),
                                   ("serial", "magicBox.getSerialNo", "sn"),
                                   ("firmware", "magicBox.getSoftwareVersion", "version")):
            v = (self._call(method).get("params") or {}).get(field)
            if isinstance(v, dict):
                ver, built = v.get("Version"), v.get("BuildDate")
                v = ("%s (%s)" % (ver, built) if built else ver) if ver else None
            out[key] = str(v) if v not in (None, "") else None
        return out

    def clock(self):
        t = _parse_ist((self._call("global.getCurrentTime").get("params") or {}).get("time"))
        if t is None:
            raise NvrError("global.getCurrentTime gave no readable time")
        return t

    def disks(self):
        p = self._read("storage.getDeviceAllInfo").get("params")
        info = p.get("info") if isinstance(p, dict) else p
        return [{"name": d.get("Name"), "state": d.get("State")} for d in (info or []) if isinstance(d, dict)]

    def _config_table(self, name):
        return (self._call("configManager.getConfig", {"name": name}).get("params") or {}).get("table")

    def channels(self):
        """1-based channel list: RemoteDevice merged with getCameraAll (getCameraAll wins for the IP),
        names from ChannelTitle. Only channel/ip/name/enabled leave this method; nothing else is kept."""
        rows = {}   # wire index (0-based) -> {"ip", "name", "enabled"}
        table = self._config_table("RemoteDevice")
        for key, dev in (table.items() if isinstance(table, dict) else ()):
            if not (isinstance(key, str) and key.startswith(REMOTE_PREFIX) and isinstance(dev, dict)):
                continue
            try:
                i = int(key[len(REMOTE_PREFIX):])
            except ValueError:
                continue
            ip = _ip(dev.get("Address"))
            rows[i] = {"ip": ip, "name": str(dev.get("Name") or ""), "enabled": bool(ip) and _on(dev.get("Enable"))}

        cams = (self._call("LogicDeviceManager.getCameraAll").get("params") or {}).get("camera")
        for n, cam in enumerate(cams if isinstance(cams, list) else ()):
            if not isinstance(cam, dict):
                continue
            try:
                i = int(cam.get("Channel", n))
            except (TypeError, ValueError):
                i = n
            info = cam.get("DeviceInfo") if isinstance(cam.get("DeviceInfo"), dict) else {}
            ip = _ip(info.get("Address"))
            row = rows.setdefault(i, {"ip": None, "name": "", "enabled": False})
            if ip:
                row["ip"], row["enabled"] = ip, _on(cam.get("Enable"))
            row["name"] = row["name"] or str(info.get("Name") or "")

        titles = self._config_table("ChannelTitle")
        found = bool(rows)
        for i, t in enumerate(titles if isinstance(titles, list) else ()):
            name = str(t.get("Name") or "") if isinstance(t, dict) else ""
            if i in rows:
                rows[i]["name"] = name or rows[i]["name"]
            elif not found:     # no camera source answered: list the channels, none enabled (no address)
                rows[i] = {"ip": None, "name": name, "enabled": False}

        return [{"channel": i + 1, "ip": r["ip"], "name": r["name"], "enabled": r["enabled"]}
                for i, r in sorted(rows.items()) if i >= 0]

    def find_files(self, channel, start, end, limit):
        """Recording files of a 1-based channel overlapping [start, end] (aware datetimes), at most `limit`,
        as {"start", "end" (UTC-aware), "stream", "flags"}. The finder is always closed and destroyed.

        Any NVR error raises (never a short or empty list, which would read as a recording fault); any
        timeout in here (create, keepAlive, search) is NvrTimeout."""
        cond = {"Channel": int(channel) - 1, "StartTime": _fmt_ist(start), "EndTime": _fmt_ist(end),
                "Types": ["dav"]}
        self._in_search = True
        try:
            r = self._call("mediaFileFind.factory.create")
            obj = r.get("result")
            if not obj or obj is True:
                raise NvrError("mediaFileFind.factory.create failed: %s" % (r.get("error") or r.get("result")))
            try:
                return self._search(obj, cond, limit)
            finally:
                for method in ("mediaFileFind.close", "mediaFileFind.destroy"):
                    try:
                        self._call(method, None, obj)
                    except NvrError as e:
                        log.debug("%s %s: %s", self.base, method, e)
        finally:
            self._in_search = False

    def _search(self, obj, cond, limit):
        r = self._call("mediaFileFind.findFile", {"condition": cond}, obj, search=True)
        err = r.get("error")
        if err:
            # Seen live (2026-12-04, Dahua firmware 2021): a channel with no recordings answers result false and an
            # error whose message is empty. Any error with a message is a real fault.
            if not str((err if isinstance(err, dict) else {}).get("message") or "").strip() and r.get("result") is not True:
                return []
            raise NvrError("mediaFileFind.findFile: %s" % (err if isinstance(err, dict) else {}).get("message"))
        if r.get("result") is not True:
            return []                     # result false with no error object: nothing matches
        files = []
        while len(files) < limit:
            count = min(PAGE, limit - len(files))
            r = self._call("mediaFileFind.findNextFile", {"count": count}, obj, search=True)
            if r.get("error"):
                raise NvrError("mediaFileFind.findNextFile: %s" % (r.get("error") or {}).get("message"))
            p = r.get("params") or {}
            batch = [i for i in (p.get("infos") or p.get("items") or []) if isinstance(i, dict)]
            readable = [f for f in map(_file, batch[:count]) if f]
            if batch and not readable:        # an empty list would read as "not recording"
                raise NvrError("mediaFileFind.findNextFile: no readable file times")
            files.extend(readable)
            if len(batch) < count:
                break
        return files
