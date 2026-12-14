"""A small Hikvision NVR that speaks ISAPI with HTTP Digest login, for tests only (127.0.0.1, invented data).

channels: {id (1-based): {"ip": str | None, "name": str, "files": [(start, end, record type), ...]}}
File times are NVR local time "YYYY-MM-DD HH:MM:SS"; answers write them as local time with a "Z" suffix,
as the Hikvision firmware does, unless utc_times=True.
"""
import hashlib
import re
import threading
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

USER = "hikreader"
REALM = "TEST-HIK-0001"
NS = "http://www.hikvision.com/ver20/XMLSchema"
LOCAL_TIME = "2026-01-07T12:00:05+05:30"


def md5(text):
    return hashlib.md5(text.encode("utf-8")).hexdigest()


def _local(text):
    return datetime.strptime(text, "%Y-%m-%d %H:%M:%S")


class HikMock:
    def __init__(self, channels, password, user=USER, basic_only=False, stale_every=0, disks=None,
                 utc_times=False, locked=False, refuse_paths=()):
        self.channels = channels
        self.password = password
        self.user = user
        self.basic_only = basic_only
        self.stale_every = stale_every          # a new nonce after this many authenticated requests (0 = never)
        self.disks = disks if disks is not None else [("1", "hdd1", "ok"), ("2", "hdd2", "ok")]
        self.utc_times = utc_times
        self.locked = locked
        self.refuse_paths = set(refuse_paths)   # answered 403 (no rights)
        self.requests = []                      # (method, path, authorization header or None)
        self.failed_logins = 0
        self.searches = []                      # (track, start, end, max, position)
        self._nonce_n = 0
        self._served = 0
        self._lock = threading.Lock()
        self._server = None

    @property
    def nonce(self):
        return "nonce%04d" % self._nonce_n

    def start(self):
        mock = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                mock._handle(self, "GET", None)

            def do_POST(self):
                n = int(self.headers.get("Content-Length") or 0)
                mock._handle(self, "POST", self.rfile.read(n))

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self._server.serve_forever, daemon=True).start()
        return self._server.server_address[1]

    def stop(self):
        if self._server:
            self._server.shutdown()
            self._server.server_close()

    # ------------------------------------------------------------------ HTTP
    def _reply(self, h, status, body="", challenge=False, stale=False):
        data = body.encode("utf-8")
        h.send_response(status)
        if challenge:
            if self.basic_only:
                h.send_header("WWW-Authenticate", 'Basic realm="%s"' % REALM)
            else:
                h.send_header("WWW-Authenticate", 'Digest realm="%s", domain="::", qop="auth", nonce="%s", opaque="", '
                                                  'algorithm="MD5", stale="%s"' % (REALM, self.nonce,
                                                                                  "TRUE" if stale else "FALSE"))
        h.send_header("Content-Type", "application/xml")
        h.send_header("Content-Length", str(len(data)))
        h.end_headers()
        h.wfile.write(data)

    def _check(self, method, path, auth):
        """"ok" | "none" | "stale" | "bad" """
        if not auth or not auth.startswith("Digest "):
            return "none"
        p = dict((k, a or b) for k, a, b in re.findall(r'(\w+)=(?:"([^"]*)"|([^\s,]+))', auth[7:]))
        ha1 = md5("%s:%s:%s" % (self.user, REALM, self.password))
        ha2 = md5("%s:%s" % (method, p.get("uri", "")))
        want = md5("%s:%s:%s:%s:%s:%s" % (ha1, p.get("nonce"), p.get("nc"), p.get("cnonce"), p.get("qop"), ha2))
        if p.get("username") != self.user or p.get("uri") != path or p.get("response") != want:
            return "bad"
        if p.get("nonce") != self.nonce:
            return "stale"
        return "ok"

    def _handle(self, h, method, body):
        path = h.path
        auth = h.headers.get("Authorization")
        with self._lock:
            self.requests.append((method, path, auth))
        known = {("GET", "/ISAPI/Security/userCheck"), ("GET", "/ISAPI/System/deviceInfo"),
                 ("GET", "/ISAPI/System/time"), ("GET", "/ISAPI/ContentMgmt/Storage"),
                 ("GET", "/ISAPI/ContentMgmt/InputProxy/channels"), ("POST", "/ISAPI/ContentMgmt/search")}
        if (method, path) not in known:
            return self._reply(h, 404, "<html>Not Found</html>")
        with self._lock:
            state = self._check(method, path, auth)
            if state == "bad":
                self.failed_logins += 1
            if state == "ok" and self.stale_every:
                self._served += 1
                if self._served % self.stale_every == 0:
                    self._nonce_n += 1          # the next request with the old nonce is answered stale
        if self.locked and state != "none":
            return self._reply(h, 401, "<userCheck><statusValue>401</statusValue><statusString>Unauthorized"
                                       "</statusString><lockStatus>lock</lockStatus><unlockTime>1800</unlockTime>"
                                       "<retryLoginTime>0</retryLoginTime></userCheck>", challenge=True)
        if state == "none":
            return self._reply(h, 401, "", challenge=True)
        if state == "stale":
            return self._reply(h, 401, "", challenge=True, stale=True)
        if state == "bad":
            return self._reply(h, 401, "<userCheck><statusValue>401</statusValue><statusString>Unauthorized"
                                       "</statusString><lockStatus>unlock</lockStatus><unlockTime>0</unlockTime>"
                                       "<retryLoginTime>4</retryLoginTime></userCheck>", challenge=True)
        if path in self.refuse_paths:
            return self._reply(h, 403, '<ResponseStatus version="2.0" xmlns="%s"><statusCode>4</statusCode>'
                                       '<statusString>Invalid Operation</statusString><subStatusCode>notSupport'
                                       '</subStatusCode></ResponseStatus>' % NS)
        if path == "/ISAPI/Security/userCheck":
            return self._reply(h, 200, '<userCheck version="2.0" xmlns="%s"><statusValue>200</statusValue>'
                                       '<statusString>OK</statusString></userCheck>' % NS)
        if path == "/ISAPI/System/deviceInfo":
            return self._reply(h, 200, '<DeviceInfo version="2.0" xmlns="%s"><deviceName>NVR</deviceName>'
                                       '<model>DS-TEST16NI</model><serialNumber>DS-TEST0001</serialNumber>'
                                       '<firmwareVersion>V4.30.085</firmwareVersion>'
                                       '<firmwareReleasedDate>build 210513</firmwareReleasedDate></DeviceInfo>' % NS)
        if path == "/ISAPI/System/time":
            return self._reply(h, 200, '<Time version="2.0" xmlns="%s"><timeMode>NTP</timeMode><localTime>%s'
                                       '</localTime><timeZone>CST-5:30:00</timeZone></Time>' % (NS, LOCAL_TIME))
        if path == "/ISAPI/ContentMgmt/Storage":
            hdds = "".join("<hdd><id>%s</id><hddName>%s</hddName><status>%s</status></hdd>" % d for d in self.disks)
            return self._reply(h, 200, '<storage version="2.0" xmlns="%s"><hddList>%s</hddList></storage>' % (NS, hdds))
        if path == "/ISAPI/ContentMgmt/InputProxy/channels":
            items = "".join(
                "<InputProxyChannel><id>%d</id><name>%s</name><sourceInputPortDescriptor><proxyProtocol>HIKVISION"
                "</proxyProtocol><ipAddress>%s</ipAddress><managePortNo>8000</managePortNo><userName>admin</userName>"
                "</sourceInputPortDescriptor></InputProxyChannel>" % (n, c.get("name", ""), c.get("ip") or "0.0.0.0")
                for n, c in sorted(self.channels.items()))
            return self._reply(h, 200, '<InputProxyChannelList version="2.0" xmlns="%s">%s</InputProxyChannelList>'
                                       % (NS, items))
        return self._search(h, body)

    def _search(self, h, body):
        root = ET.fromstring(body)
        g = lambda tag: root.find(".//" + tag).text
        track, start, end = int(g("trackID")), g("startTime"), g("endTime")
        count, position = int(g("maxResults")), int(g("searchResultPostion"))
        with self._lock:
            self.searches.append((track, start, end, count, position))
        s = datetime.strptime(start.rstrip("Z"), "%Y-%m-%dT%H:%M:%S")
        e = datetime.strptime(end.rstrip("Z"), "%Y-%m-%dT%H:%M:%S")
        if self.utc_times:                       # the request is UTC; files are local (IST)
            s, e = s + timedelta(hours=5, minutes=30), e + timedelta(hours=5, minutes=30)
        ch = self.channels.get(track // 100) if track % 100 == 1 else None
        files = sorted((_local(a), _local(b), t) for a, b, t in (ch or {}).get("files", [])
                       if _local(b) > s and _local(a) < e)
        page = files[position:position + count]
        if not page:
            return self._reply(h, 200, '<CMSearchResult version="2.0" xmlns="%s"><responseStatus>true'
                                       '</responseStatus><responseStatusStrg>NO MATCHES</responseStatusStrg>'
                                       '<numOfMatches>0</numOfMatches></CMSearchResult>' % NS)
        more = position + count < len(files)

        def stamp(dt):
            if self.utc_times:
                return (dt - timedelta(hours=5, minutes=30)).strftime("%Y-%m-%dT%H:%M:%SZ")
            return dt.strftime("%Y-%m-%dT%H:%M:%SZ")
        items = "".join(
            "<searchMatchItem><sourceID>{X}</sourceID><trackID>%d</trackID><timeSpan><startTime>%s</startTime>"
            "<endTime>%s</endTime></timeSpan><mediaSegmentDescriptor><contentType>video</contentType>"
            "<playbackURI>rtsp://127.0.0.1/Streaming/tracks/%d</playbackURI></mediaSegmentDescriptor>"
            "<metadataMatches><metadataDescriptor>recordType.meta.hikvision.com/%s</metadataDescriptor>"
            "</metadataMatches></searchMatchItem>" % (track, stamp(a), stamp(b), track, t) for a, b, t in page)
        return self._reply(h, 200, '<CMSearchResult version="2.0" xmlns="%s"><responseStatus>true</responseStatus>'
                                   '<responseStatusStrg>%s</responseStatusStrg><numOfMatches>%d</numOfMatches>'
                                   '<matchList>%s</matchList></CMSearchResult>'
                                   % (NS, "MORE" if more else "OK", len(page), items))
