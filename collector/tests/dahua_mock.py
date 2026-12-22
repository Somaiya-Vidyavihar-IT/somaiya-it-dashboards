"""A small Dahua NVR that speaks the web JSON-RPC wire format, for tests only (127.0.0.1, invented data).

Request/response shapes follow the 2 December probe of the real NVRs (DH-NVR4832-4KS2 / NVR5816, 2018-2021
firmware): POST /RPC2_Login (two-stage challenge login) and POST /RPC2 with the session in the JSON body and in
the DhWebClientSessionID cookie. Channel numbers on the wire are 0-based, as on the NVR.

channels: {wire_index: {"ip": str | None, "name": str, "enabled": bool, "files": [file, ...],
                        "camera_ip": str (what getCameraAll reports, if different)}}
file: {"start": "YYYY-MM-DD HH:MM:SS" (NVR local time), "end": ..., "stream": "Main", "flags": ["Timing"]}
"""
import hashlib
import json
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

USER = "svvmonitor"
REALM = "Login to TEST-NVR-0001"
AUTHORITY = {"code": 285278249, "message": "Authority:check failure."}
BAD_SESSION = {"code": 287637505, "message": "Invalid session in request data!"}
NVR_TIME = "2026-01-07 12:00:05"


def md5u(text):
    return hashlib.md5(text.encode("utf-8")).hexdigest().upper()


class DahuaMock:
    SLOW_S = 3.0

    def __init__(self, channels, password, basic_only=False, old_digest=None, slow_channels=(), refuse=("getCameraAll",),
                 storage_needs_instance=False, user=USER, error_channels=(), page_error_channels=(),
                 slow_methods=(), garbage_methods=None, empty_error_channels=(), space_times=False):
        self.channels = channels
        self.password = password
        self.basic_only = basic_only
        self.space_times = space_times    # file times padded with spaces ("2026-12- 9 17: 0: 1"), as the older NVRs do
        self.old_digest = old_digest      # the 8-character code an older NVR expects (no random, as on the real ones)
        self.slow_channels = set(slow_channels)
        self.refuse = set(refuse)
        self.storage_needs_instance = storage_needs_instance
        self.user = user
        self.error_channels = set(error_channels)            # findFile answers an error object (not Authority)
        self.page_error_channels = set(page_error_channels)  # findNextFile errors after the first page
        self.empty_error_channels = set(empty_error_channels)  # findFile: error with an empty message (no files)
        self.slow_methods = set(slow_methods)                # answered only after SLOW_S (or stop)
        self.garbage_methods = dict(garbage_methods or {})   # method -> raw bytes written instead of HTTP
        self.logins = 0            # second-stage login requests (the ones that carry a password hash)
        self.calls = []            # every method name received, in order
        self.login_params = []     # second-stage login params as sent (hash only, never a password)
        self.finders_open = set()
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._challenges = {}      # session -> random
        self._sessions = set()     # logged-in sessions
        self._finders = {}         # finder object -> None | [wire channel, files not yet returned, pages served]
        self._finder_session = {}  # finder object -> session; logout frees them, as the NVR does
        self._next = 1000
        self._server = None
        self._thread = None

    # ------------------------------------------------------------------ lifecycle
    def start(self):
        mock = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                length = int(self.headers.get("Content-Length") or 0)
                try:
                    req = json.loads(self.rfile.read(length).decode("utf-8"))
                except ValueError:
                    req = None
                cookie = self.headers.get("Cookie") or ""
                garbage = mock.garbage_methods.get(req.get("method")) if isinstance(req, dict) else None
                if garbage is not None:
                    with mock._lock:
                        mock.calls.append(req.get("method"))
                    self.close_connection = True
                    try:
                        self.wfile.write(garbage)
                    except OSError:
                        pass
                    return
                if not isinstance(req, dict):
                    body = b"not json"
                elif self.path == "/RPC2_Login":
                    body = json.dumps(mock._login(req)).encode("utf-8")
                elif self.path == "/RPC2":
                    body = json.dumps(mock._rpc(req, cookie)).encode("utf-8")
                else:
                    self.send_error(404)
                    return
                try:
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                except OSError:
                    pass   # the client gave up (timeout test)

            def do_GET(self):
                with mock._lock:
                    mock.calls.append("GET " + self.path)
                self.send_error(404)

            def log_message(self, *args):
                pass

        class Server(ThreadingHTTPServer):
            daemon_threads = True
            block_on_close = False

            def handle_error(self, request, client_address):
                pass

        self._server = Server(("127.0.0.1", 0), Handler)
        self._thread = threading.Thread(target=self._server.serve_forever, kwargs={"poll_interval": 0.05},
                                        daemon=True)
        self._thread.start()
        return self._server.server_address[1]

    def stop(self):
        self._stop.set()
        if self._server:
            self._server.shutdown()
            self._server.server_close()
            self._server = None

    # ------------------------------------------------------------------ login
    def _session(self):
        with self._lock:
            self._next += 1
            return "S%d" % self._next

    def _login(self, req):
        p = req.get("params") or {}
        with self._lock:
            self.calls.append(req.get("method"))
        if req.get("method") != "global.login":
            return {"id": req.get("id"), "result": False, "error": {"code": 268894209, "message": "Unknown method"}}
        if not p.get("password"):
            session = self._session()
            rnd = "R%s" % session
            with self._lock:
                self._challenges[session] = rnd
            return {"id": req.get("id"), "result": False, "session": session,
                    "error": {"code": 268632079, "message": "Component error: login challenge!"},
                    "params": {"encryption": "Basic" if self.basic_only else "OldDigest" if self.old_digest else "Default",
                               "random": "" if self.old_digest else rnd, "realm": REALM}}
        with self._lock:
            self.logins += 1
            self.login_params.append(dict(p))
            rnd = self._challenges.pop(req.get("session"), None)
        want = md5u("%s:%s:%s" % (self.user, rnd, md5u("%s:%s:%s" % (self.user, REALM, self.password))))
        ok = (rnd is not None and not self.basic_only and p.get("userName") == self.user and p.get("password") == want
              and p.get("clientType") == "Web3.0" and p.get("loginType") == "Direct"
              and p.get("authorityType") == "Default")
        if self.old_digest:
            ok = (rnd is not None and p.get("userName") == self.user and p.get("password") == self.old_digest
                  and p.get("authorityType") == "OldDigest")
        if not ok:
            return {"id": req.get("id"), "result": False, "session": req.get("session"),
                    "error": {"code": 268632085, "message": "User or password not valid"},
                    "params": {"remainLoginTimes": 4, "remainLockSecond": 0}}
        with self._lock:
            self._sessions.add(req.get("session"))
        return {"id": req.get("id"), "result": True, "session": req.get("session"),
                "params": {"keepAliveInterval": 60}}

    # ------------------------------------------------------------------ RPC
    def _rpc(self, req, cookie):
        method = req.get("method") or ""
        session = req.get("session")
        with self._lock:
            self.calls.append(method)
            valid = session in self._sessions and ("DhWebClientSessionID=%s" % session) in cookie
        rid = req.get("id")
        if not valid:
            return {"id": rid, "result": False, "error": BAD_SESSION}
        short = method.rsplit(".", 1)[-1]
        if method in self.refuse or short in self.refuse:
            return {"id": rid, "result": False, "error": AUTHORITY}
        p = req.get("params") or {}
        obj = req.get("object")
        handler = getattr(self, "_m_" + method.replace(".", "_"), None)
        if handler is None:
            return {"id": rid, "result": False, "error": {"code": 268894209, "message": "Method not found"}}
        out = handler(p, obj, session)
        if method in self.slow_methods:
            self._stop.wait(self.SLOW_S)
        out["id"] = rid
        out["session"] = session
        return out

    def _m_global_keepAlive(self, p, obj, session):
        return {"result": True, "params": {"timeout": 300}}

    def _m_global_logout(self, p, obj, session):
        with self._lock:
            self._sessions.discard(session)
            for fid in [f for f, s in self._finder_session.items() if s == session]:
                self.finders_open.discard(fid)
                self._finders.pop(fid, None)
                self._finder_session.pop(fid, None)
        return {"result": True}

    def _m_global_getCurrentTime(self, p, obj, session):
        return {"result": True, "params": {"time": NVR_TIME}}

    def _m_magicBox_getDeviceType(self, p, obj, session):
        return {"result": True, "params": {"type": "DHI-NVR-TEST"}}

    def _m_magicBox_getSerialNo(self, p, obj, session):
        return {"result": True, "params": {"sn": "TESTSERIAL0001"}}

    def _m_magicBox_getSoftwareVersion(self, p, obj, session):
        return {"result": True, "params": {"version": {"Version": "4.001.0000000.1", "BuildDate": "2021-01-02",
                                                       "WebVersion": "4.0.1"}}}

    def _m_storage_factory_instance(self, p, obj, session):
        return {"result": 7001}

    def _m_storage_getDeviceAllInfo(self, p, obj, session):
        if self.storage_needs_instance and obj != 7001:
            return {"result": False, "error": {"code": 268894210, "message": "Request object not found"}}
        return {"result": True, "params": {"info": [
            {"Name": "/dev/sda", "State": "Success", "HealthDataFlag": 0,
             "Detail": [{"Path": "/dev/sda1", "Type": "ReadWrite", "TotalBytes": 4e12, "UsedBytes": 4e12,
                         "IsError": False}]},
            {"Name": "/dev/sdb", "State": "Error", "HealthDataFlag": 1, "Detail": []}]}}

    def _m_configManager_getConfig(self, p, obj, session):
        name = p.get("name")
        if name == "RemoteDevice":
            table = {}
            for i, ch in self.channels.items():
                table["uuid:System_CONFIG_NETCAMERA_INFO_%d" % i] = {
                    "Address": ch.get("ip") or "0.0.0.0", "Enable": bool(ch.get("enabled", True)),
                    "Name": ch.get("name", ""), "DeviceType": "IPC-TEST", "Port": 37777, "HttpPort": 80,
                    "UserName": "admin", "Password": "secret-cam-pw", "Vendor": "Private",
                    "VideoInputs": [{"Name": "", "MainStreamUrl": "", "ServiceType": "AUTO"}]}
            return {"result": True, "params": {"table": table}}
        if name == "ChannelTitle":
            top = max(self.channels) + 1 if self.channels else 0
            return {"result": True, "params": {"table": [
                {"Name": (self.channels.get(i) or {}).get("title", "Channel%d" % (i + 1))} for i in range(top)]}}
        return {"result": False, "error": AUTHORITY}

    def _m_LogicDeviceManager_getCameraAll(self, p, obj, session):
        cams = []
        for i, ch in sorted(self.channels.items()):
            ip = ch.get("camera_ip", ch.get("ip"))
            cams.append({"Channel": i, "Enable": bool(ch.get("enabled", True)) and bool(ip), "Type": "Remote",
                         "DeviceInfo": {"Address": ip or "", "Name": ch.get("name", ""), "Enable": True,
                                        "UserName": "admin", "Password": "secret-cam-pw"}})
        return {"result": True, "params": {"camera": cams}}

    # ------------------------------------------------------------------ mediaFileFind
    def _m_mediaFileFind_factory_create(self, p, obj, session):
        with self._lock:
            self._next += 1
            fid = self._next
            self.finders_open.add(fid)
            self._finders[fid] = None
            self._finder_session[fid] = session
        return {"result": fid}

    def _m_mediaFileFind_findFile(self, p, obj, session):
        cond = p.get("condition") or {}
        if obj not in self.finders_open or cond.get("Types") != ["dav"]:
            return {"result": False, "error": {"code": 268894210, "message": "Request object not found"}}
        ch = cond.get("Channel")
        if ch in self.slow_channels:
            self._stop.wait(self.SLOW_S)
        if ch in self.error_channels:
            return {"result": False, "error": {"code": 268959743, "message": "Unknown error"}}
        if ch in self.empty_error_channels:     # how the 2021 Dahua firmware answers a channel with no recordings
            return {"result": False, "error": {"code": 268959743, "message": ""}}
        files = [f for f in (self.channels.get(ch) or {}).get("files", [])
                 if f["end"] > cond.get("StartTime", "") and f["start"] < cond.get("EndTime", "")]
        self._finders[obj] = [ch, sorted(files, key=lambda f: f["start"]), 0]
        return {"result": True}

    def _m_mediaFileFind_findNextFile(self, p, obj, session):
        state = self._finders.get(obj)
        if not state:
            return {"result": False, "error": {"code": 268894210, "message": "Request object not found"}}
        ch, files, served = state
        if served and ch in self.page_error_channels:
            return {"result": False, "error": {"code": 268959743, "message": "Unknown error"}}
        state[2] = served + 1
        count = int(p.get("count") or 0)
        batch, state[1] = files[:count], files[count:]
        infos = [{"Channel": ch, "StartTime": f["start"], "EndTime": f["end"], "Type": "dav",
                  "VideoStream": f.get("stream", "Main"), "Flags": list(f.get("flags", ["Timing"])),
                  "Events": ["AlarmLocal"], "Length": 360579072, "Disk": 0, "Partition": 0,
                  "FilePath": "/mnt/dvr/sda0/x.dav"} for f in batch]
        if self.space_times:
            for i in infos:
                i.update({k: re.sub(r"(?<=[-: ])0(?=\d)", " ", i[k]) for k in ("StartTime", "EndTime")})
        return {"result": True, "params": {"found": len(infos), "infos": infos}}

    def _m_mediaFileFind_close(self, p, obj, session):
        if obj in self._finders:
            self._finders[obj] = None
        return {"result": True}

    def _m_mediaFileFind_destroy(self, p, obj, session):
        with self._lock:
            self.finders_open.discard(obj)
            self._finders.pop(obj, None)
            self._finder_session.pop(obj, None)
        return {"result": True}
