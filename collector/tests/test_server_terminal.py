import http.client
import json
import logging
import os
import re
import socket
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

from netmon import config, creds, server
from netmon.server import NetmonServer, Verifier
from tests import test_terminal as fake

API = "/api/v1/terminal/"
REAL_LOOKUP = creds._lookup
NOT_OPEN = "This terminal is not open any more."
CLIENT = "fixture.apps.googleusercontent.com"
ORIGIN = "https://somaiya-vidyavihar-it.github.io"


def base(**terminal):
    raw = {"collector": {"switch_username": "u"}, "subnets": [{"cidr": "10.0.0.0/24"}],
           "server": {"network_team": ["net@somaiya.edu", "lead@somaiya.edu"]}}
    if terminal:
        raw["terminal"] = terminal
    return raw


class TerminalConfig(unittest.TestCase):
    def test_missing_section_means_nobody(self):
        self.assertEqual(config.validate(base())["terminal"], {"users": []})

    def test_users_are_lower_cased_trimmed_and_sorted(self):
        raw = base(users=["Net@Somaiya.edu ", "lead@somaiya.edu"])
        self.assertEqual(config.validate(raw)["terminal"], {"users": ["lead@somaiya.edu", "net@somaiya.edu"]})

    def test_text_instead_of_list_is_refused(self):
        with self.assertRaisesRegex(config.ConfigError, r"terminal\.users"):
            config.validate(base(users="net@somaiya.edu"))

    def test_user_outside_the_network_team_is_refused(self):
        with self.assertRaisesRegex(config.ConfigError, "must also be in server.network_team"):
            config.validate(base(users=["other@somaiya.edu"]))


class MeCanTerminal(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        raw = base(users=["net@somaiya.edu"])
        raw["collector"]["data_dir"] = self.tmp.name
        raw["server"].update({"host": "127.0.0.1", "port": 0, "google_client_id": CLIENT})
        cfg = config.validate(raw)
        cfg["_path"] = "unused"

        def fetch(token):
            email = {"a": "net@somaiya.edu", "b": "lead@somaiya.edu"}.get(token)
            return email and {"aud": CLIENT, "azp": CLIENT, "email": email, "email_verified": "true",
                              "expires_in": "3000"}
        verifier = Verifier(CLIENT, ["somaiya.edu"], cfg["server"]["network_team"], fetch=fetch)
        self.httpd = NetmonServer(cfg, verifier=verifier, start_run=lambda *a: None,
                                  start_refresh=lambda *a: None)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.tmp.cleanup()

    def me(self, token):
        conn = http.client.HTTPConnection("127.0.0.1", self.httpd.server_address[1], timeout=5)
        conn.request("GET", "/api/v1/me", headers={"Authorization": "Bearer " + token, "Origin": ORIGIN})
        resp = conn.getresponse()
        body = json.loads(resp.read())
        conn.close()
        return resp.status, body

    def test_can_terminal_follows_the_list(self):
        status, body = self.me("a")
        self.assertEqual((status, body["canTerminal"], body["apiVersion"]), (200, True, 6))
        status, body = self.me("b")
        self.assertEqual((status, body["canTerminal"], body["apiVersion"]), (200, False, 6))


class TerminalApi(unittest.TestCase):
    """The terminal requests over HTTP. The real Manager, with a fake login and a fake TCP connection."""
    TEAM = ["net@somaiya.edu", "lead@somaiya.edu", "desk@somaiya.edu"]
    TOKENS = {"a": ("net@somaiya.edu", 3000), "a-renewed": ("net@somaiya.edu", 9000), "lead": ("lead@somaiya.edu", 3000),
              "desk": ("desk@somaiya.edu", 3000), "outsider": ("other@somaiya.edu", 3000)}
    ROWS = [
        {"id": "SN1", "ip": "10.0.0.5", "ips": ["10.0.0.7", "10.0.0.5", "10.0.0.6"], "status": "ok",
         "hostname": "asw-test-01", "platform": "cisco_s300", "credentialSet": "set2"},
        {"id": "SN2", "ip": "10.0.0.66", "ips": ["10.0.0.66", "10.9.9.9", "10.0.0.8"], "status": "ok",
         "hostname": "asw-test-02", "platform": "cisco_ios", "credentialSet": "set1"},
        {"id": "SN3", "ip": "10.0.0.67", "ips": ["10.0.0.67"], "status": "ok",
         "hostname": "asw-test-03", "platform": "cisco_ios", "credentialSet": "set1"},
        {"id": "SN4", "ip": "10.0.0.20", "ips": ["10.0.0.20"], "status": "failed", "credentialSet": ""},
        {"id": "SN5", "ip": "10.0.0.21", "ips": ["10.0.0.21"], "status": "warning", "credentialSet": "set1"},
        {"id": "SN6", "ip": "10.0.0.22", "ips": ["10.0.0.22"], "status": "ok", "credentialSet": ""},
        {"ip": "10.0.0.23", "status": "down"},
    ]

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        sets = [{"name": "set1", "username": "user-one"}, {"name": "set2", "username": "user-two"}]
        self.cfg = config.validate({
            "collector": {"switch_credential_sets": sets, "data_dir": tmp.name, "exclude": ["10.0.0.66/31"]},
            "subnets": [{"cidr": "10.0.0.0/24"}], "terminal": {"users": self.TEAM[:2]},
            "server": {"host": "127.0.0.1", "port": 0, "google_client_id": CLIENT, "network_team": self.TEAM}})
        self.cfg["_path"] = "unused"
        self.passwords = {"set1": "fixture-pass-1", "set2": "fixture-pass-2"}
        self.patch("netmon.creds._lookup", lambda cfg, kind, user, set_name=None: self.passwords.get(set_name, ""))
        self.patch("netmon.server.BEAT_SECONDS", 0.2)
        self.log = []
        handler = logging.Handler(logging.DEBUG)
        handler.emit = lambda record: self.log.append(logging.Formatter("%(message)s").format(record))
        ours = logging.getLogger("netmon")
        ours.addHandler(handler)
        self.addCleanup(ours.removeHandler, handler)
        self.addCleanup(ours.setLevel, ours.level)
        ours.setLevel(logging.DEBUG)

        def fetch(token):
            email, left = self.TOKENS.get(token, (None, 0))
            return email and {"aud": CLIENT, "azp": CLIENT, "email": email, "email_verified": "true",
                              "expires_in": str(left)}
        self.httpd = NetmonServer(self.cfg, verifier=Verifier(CLIENT, ["somaiya.edu"], self.TEAM, fetch=fetch))
        self.store, self.manager = self.httpd.store, self.httpd.terminals
        self.manager.open_shell, self.manager.connect = self.open_shell, self.connect
        self.store.write({"schema": 1, "devices": self.ROWS}, "latest.json")
        self.shells, self.logins, self.tried, self.dead, self.crashes = [], [], [], set(), []
        self.httpd.handle_error = lambda request, client: self.crashes.append(sys.exc_info()[1])
        threading.Thread(target=self.httpd.serve_forever, args=(0.05,), daemon=True).start()
        self.addCleanup(self.stop)

    def stop(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        for shell in self.shells:
            shell.switch.close()
        self.assertEqual(self.crashes, [], "no request ended in a traceback")

    def patch(self, name, value):
        patcher = mock.patch(name, value)
        patcher.start()
        self.addCleanup(patcher.stop)

    def connect(self, address, timeout):
        self.tried.append(address[0])
        if address[0] in self.dead:
            raise TimeoutError("timed out")
        return fake.FakeSock()

    def open_shell(self, ip, platform, username, password, cfg, cols, rows, sock):
        self.logins.append((ip, platform, username, password, cols, rows))
        self.shells.append(fake.FakeShell())
        return self.shells[-1]

    # --- requests ---

    def connection(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.httpd.server_address[1], timeout=5)
        self.addCleanup(conn.close)
        return conn

    def send(self, method, path, body=None, token="a", origin=ORIGIN, conn=None):
        """The response; its body is not read yet."""
        conn = conn or self.connection()
        headers = {k: v for k, v in (("Origin", origin), ("Authorization", token and "Bearer " + token)) if v}
        if body is not None and not isinstance(body, bytes):
            body = json.dumps(body).encode()
        conn.request(method, path if path.startswith("/") else API + path, body=body, headers=headers)
        return conn.getresponse()

    def call(self, method, path, body=None, **kwargs):
        resp = self.send(method, path, body, **kwargs)
        return resp.status, json.loads(resp.read())

    def post(self, path, body=None, **kwargs):
        return self.call("POST", path, body, **kwargs)

    def open(self, ip="10.0.0.5", **kwargs):
        status, body = self.post("open", {"ip": ip, "cols": 100, "rows": 30}, **kwargs)
        self.assertEqual(status, 202, body)
        self.assertEqual(list(body), ["id"])
        return body["id"]

    def open_and_read(self, **kwargs):
        """(id, output response, shell) once the login is done."""
        sid = self.open(**kwargs)
        output = self.send("GET", f"{sid}/output", token=kwargs.get("token", "a"))
        self.assertEqual(output.status, 200)
        self.assertEqual([self.event(output)["state"] for _ in range(2)], ["connecting", "open"])
        return sid, output, self.shells[-1]

    def event(self, output, beats=False):
        """The next event of the output; None after the last one."""
        while True:
            line = output.readline()
            if not line:
                return None
            self.assertTrue(line.endswith(b"\n"), line)
            event = json.loads(line)
            if beats or event["t"] != "beat":
                return event

    def raw(self, data):
        """Everything the server sends back on one connection for `data`, until it closes (or 2 s pass)."""
        got, until = b"", time.monotonic() + 2
        with socket.create_connection(self.httpd.server_address, timeout=2) as sock:
            sock.sendall(data)
            try:
                while time.monotonic() < until and (chunk := sock.recv(65536)):
                    got += chunk
            except TimeoutError:
                pass
        return got

    def audit(self, kind):
        try:
            with open(self.store.path("audit.log"), encoding="utf-8") as fh:
                return [line for line in fh.read().splitlines() if f" {kind} " in line]
        except FileNotFoundError:
            return []


ID = "0123456789abcdef0123456789abcdef"
REQUESTS = [("POST", "open", {"ip": "10.0.0.5", "cols": 80, "rows": 24}), ("GET", f"{ID}/output", None),
            ("POST", f"{ID}/input", {"seq": 1, "data": "x"}), ("POST", f"{ID}/alive", None),
            ("POST", f"{ID}/resize", {"cols": 80, "rows": 24}), ("POST", f"{ID}/close", None)]


class TerminalAccess(TerminalApi):
    REFUSALS = [
        ({"origin": None}, 403, "Origin not allowed"),
        ({"origin": "https://evil.example"}, 403, "Origin not allowed"),
        ({"origin": None, "token": None}, 403, "Origin not allowed"),
        ({"token": None}, 401, "Connect with Google to view the network dashboard."),
        ({"token": "bad"}, 401, "Google authorization is invalid or expired. Connect with Google again."),
        ({"token": "outsider"}, 403, "This account is not on the IT Network Team list for the network dashboard."),
        ({"token": "desk"}, 403, "This account may not use the switch terminal.")]

    def test_nobody_else_reaches_the_manager(self):
        """Each refusal on one connection: the next request on it still works."""
        self.httpd.terminals = manager = mock.Mock()
        conn = self.connection()
        for method, path, body in REQUESTS:
            for who, status, message in self.REFUSALS:
                with self.subTest(request=path, **who):
                    self.assertEqual(self.call(method, path, body, conn=conn, **who), (status, {"error": message}))
                    self.assertEqual(self.call("GET", "/api/v1/me", conn=conn)[0], 200)
        self.assertEqual(manager.mock_calls, [])
        self.httpd.terminals = self.manager

    def test_an_empty_list_turns_it_off(self):
        self.cfg["terminal"]["users"] = []
        for method, path, body in REQUESTS:
            self.assertEqual(self.call(method, path, body)[0], 403, path)

    def test_unknown_paths_are_404_after_the_permission_checks(self):
        sid = self.open()
        unknown = [("GET", "open"), ("GET", f"{sid}/input"), ("GET", f"{sid}/close"), ("POST", f"{sid}/output"),
                   ("POST", f"{sid}/reload"), ("POST", sid), ("GET", sid), ("POST", "short/close"), ("GET", ""),
                   ("POST", ""), ("POST", f"{sid.upper()}x/close"), ("POST", f"{sid}/close/now"),
                   ("POST", f"x{sid}/close"), ("GET", f"..%2f{sid}/output"), ("POST", f"{sid}%0a/close")]
        for method, path in unknown:
            with self.subTest(method=method, path=path):
                self.assertEqual(self.call(method, path, token="desk")[0], 403)
                self.assertEqual(self.call(method, path), (404, {"error": "Not found"}))
        self.assertFalse(self.manager.get(sid, "net@somaiya.edu").ended)

    def test_another_persons_terminal_is_not_there(self):
        sid = self.open()
        for method, path, body in REQUESTS[1:]:
            with self.subTest(request=path):
                self.assertEqual(self.call(method, path.replace(ID, sid), body, token="lead"), (404, {"error": NOT_OPEN}))
                self.assertEqual(self.call(method, path, body), (404, {"error": NOT_OPEN}))
        self.assertFalse(self.manager.get(sid, "net@somaiya.edu").ended)

    def test_browser_rules_are_those_of_the_other_requests(self):
        names = ("Access-Control-Allow-Origin", "Access-Control-Expose-Headers", "Vary", "Cache-Control",
                 "X-Content-Type-Options")

        def headers(method, path, body=None, **kwargs):
            resp = self.send(method, path, body, **kwargs)
            if not path.endswith("/output"):
                resp.read()
            return resp.status, [resp.getheader(n) for n in names]
        usual = headers("GET", "/api/v1/me")[1]
        self.assertEqual(usual[0], ORIGIN)
        sid = self.open()
        self.assertEqual(headers("GET", f"{sid}/output"), (200, usual))
        self.assertEqual(headers("POST", f"{sid}/alive"), (200, usual))
        self.assertEqual(headers("POST", "open", b"no"), (400, usual))
        self.assertIsNone(headers("POST", f"{sid}/alive", origin="https://evil.example")[1][0])
        for path in ("open", f"{sid}/input"):
            for origin, status in ((ORIGIN, 204), ("https://evil.example", 403), (None, 403)):
                self.assertEqual(headers("OPTIONS", path, token=None, origin=origin)[0], status)


class TerminalOpen(TerminalApi):
    def test_the_login_comes_from_the_dashboard_data_not_from_the_request(self):
        status, body = self.post("open", {
            "ip": "10.0.0.5", "cols": 100, "rows": 30, "ips": ["10.0.0.99"], "platform": "cisco_ios",
            "credentialSet": "set1", "user": "someone", "password": "x", "hostname": "other", "reason": "idle"})
        self.assertEqual(status, 202)
        self.assertRegex(body["id"], "^[0-9a-f]{32}$")
        self.assertTrue(fake.eventually(lambda: self.logins))
        self.assertEqual(self.logins, [("10.0.0.5", "cisco_s300", "user-two", "fixture-pass-2", 100, 30)])
        line, = self.audit("terminal-open")
        self.assertIn(f' ip=10.0.0.5 switch="asw-test-01" set=set2 by=net@somaiya.edu from=127.0.0.1 '
                      f'session={body["id"][:6]}', line)

    def test_the_main_ip_first_then_the_others(self):
        self.dead = {"10.0.0.5", "10.0.0.7", "10.0.0.6"}
        self.open("10.0.0.6")  # any IP names the switch
        self.assertTrue(fake.eventually(lambda: len(self.tried) == 3), self.tried)
        self.assertEqual(self.tried, ["10.0.0.5", "10.0.0.7", "10.0.0.6"])

    def test_excluded_and_out_of_scope_addresses_are_never_used(self):
        self.open("10.0.0.66")
        self.assertTrue(fake.eventually(lambda: self.logins))
        self.assertEqual((self.tried, self.logins[0][0]), (["10.0.0.8"], "10.0.0.8"))
        self.assertEqual(self.post("open", {"ip": "10.0.0.67", "cols": 80, "rows": 24}),
                         (409, {"error": "Every IP of 10.0.0.67's switch is now out of scope or excluded."}))
        self.assertEqual(self.tried, ["10.0.0.8"])

    def test_only_switches_that_the_dashboard_can_log_in_to(self):
        ask = lambda ip: self.post("open", {"ip": ip, "cols": 80, "rows": 24})
        self.assertEqual(ask("10.0.0.99"),
                         (404, {"error": "This address is not a switch from the last full discovery run."}))
        for ip in ("10.0.0.20", "10.0.0.21", "10.0.0.22", "10.0.0.23"):
            with self.subTest(ip=ip):
                self.assertEqual(ask(ip), (409, {"error": "The dashboard cannot log in to this switch. "
                                                          "Use Reconnect first."}))
        os.remove(self.store.path("latest.json"))
        self.assertEqual(ask("10.0.0.5")[0], 404)
        self.assertEqual((self.tried, self.audit("terminal-open")), ([], []))

    def test_another_login_is_never_used_instead(self):
        for self.passwords in ({"set1": "fixture-pass-1"}, {}):
            with self.subTest(stored=list(self.passwords)):
                self.assertEqual(self.post("open", {"ip": "10.0.0.5", "cols": 80, "rows": 24}), (409, {
                    "error": "The password for this switch's login is not stored on the campus server."}))
        self.assertEqual((self.tried, self.audit("terminal-open")), ([], []))

    def test_passwords_that_cannot_be_read_are_not_called_missing(self):
        self.patch("netmon.creds._lookup", REAL_LOOKUP)
        with mock.patch("keyring.get_password", side_effect=RuntimeError("backend locked")):
            self.assertEqual(self.post("open", {"ip": "10.0.0.5", "cols": 80, "rows": 24}), (409, {
                "error": "The saved passwords could not be read on the campus server."}))
        self.assertTrue(any("backend locked" in line for line in self.log), "the true reason is in the log")
        with mock.patch("keyring.get_password", return_value=None):
            self.assertEqual(self.post("open", {"ip": "10.0.0.5", "cols": 80, "rows": 24}), (409, {
                "error": "The password for this switch's login is not stored on the campus server."}))
        self.assertEqual((self.tried, self.audit("terminal-open")), ([], []))

    def test_requests_that_make_no_sense(self):
        good = {"ip": "10.0.0.5", "cols": 80, "rows": 24}
        bodies = [None, b"", b"no", b"\xff\xfe", b"null", b"[]", b'"10.0.0.5"', b"[" * 1000, {}, dict(good, ip=None),
                  dict(good, ip=["10.0.0.5"]), dict(good, ip="10.0.0.5; x"), dict(good, ip=167772165), {"ip": "10.0.0.5"}]
        bodies += [dict(good, cols=n) for n in ("80", 80.5, 80.0, None, True, [80])] + [dict(good, rows="24")]
        bodies += [b'{"ip": "10.0.0.5", "cols": NaN, "rows": 24}', b'{"ip": "10.0.0.5", "cols": 1e999, "rows": 24}']
        for body in bodies:
            with self.subTest(body=body):
                self.assertEqual(self.post("open", body)[0], 400)
        self.assertEqual((self.tried, self.audit("terminal-open")), ([], []))

    def test_window_sizes_are_moved_into_the_limits(self):
        for asked, used in (((20, 5), (20, 5)), ((300, 120), (300, 120)), ((19, 4), (20, 5)), ((301, 121), (300, 120)),
                            ((-1, 0), (20, 5)), ((10 ** 30, 10 ** 30), (300, 120))):
            with self.subTest(asked=asked):
                self.logins.clear()
                status, body = self.post("open", {"ip": "10.0.0.5", "cols": asked[0], "rows": asked[1]})
                self.assertEqual(status, 202)
                self.assertTrue(fake.eventually(lambda: self.logins))
                self.assertEqual(self.logins[0][4:], used)
                self.assertTrue(fake.eventually(lambda: self.manager.get(body["id"], "net@somaiya.edu")._open))
                shell = self.shells[-1]
                self.assertEqual(self.post(f'{body["id"]}/resize', {"cols": asked[0], "rows": asked[1]}),
                                 (200, {"ok": True}))
                self.assertTrue(shell.resized.wait(5))
                self.assertEqual(shell.sizes, [used])
                self.post(f'{body["id"]}/close')

    def test_the_fourth_terminal(self):
        for _ in range(3):
            self.open()
        self.assertEqual(self.post("open", {"ip": "10.0.0.5", "cols": 80, "rows": 24}, token="lead"),
                         (409, {"error": "3 terminals are already open. Close one first."}))

    def test_no_login_when_it_cannot_be_written_down(self):
        self.store.audit = mock.Mock(side_effect=PermissionError("locked"))
        self.assertEqual(self.post("open", {"ip": "10.0.0.5", "cols": 80, "rows": 24}),
                         (500, {"error": "The terminal could not be started on the server."}))
        self.assertEqual(self.tried, [])


class TerminalSession(TerminalApi):
    def test_the_output_arrives_line_by_line(self):
        sid, output, shell = self.open_and_read()
        self.assertEqual([output.getheader(n) for n in (
            "Content-Type", "Transfer-Encoding", "Connection", "Cache-Control", "Content-Length", "Content-Encoding")],
            ["application/x-ndjson", "chunked", "close", "no-store", None, None])
        self.assertEqual(self.event(output, beats=True), {"t": "beat"})
        for text in ("\r\nasw-test-01#", "caf\u00e9 \x1b[2J\n"):  # the next one only after this one was read
            shell.switch.sendall(text.encode())
            self.assertEqual(self.event(output), {"t": "out", "d": text})
        self.assertEqual(self.event(output, beats=True), {"t": "beat"})
        self.assertEqual(self.post(f"{sid}/close"), (200, {"ok": True}))
        self.assertEqual(self.event(output), {"t": "end", "reason": "user", "message": "Disconnected."})
        self.assertIsNone(self.event(output, beats=True), "nothing after the end")
        line, = self.audit("terminal-close")
        self.assertIn("reason=user", line)

    def test_the_first_lines(self):
        output = self.send("GET", f"{self.open()}/output")
        state = {"t": "state", "user": "user-two", "ip": "10.0.0.5", "note": ""}
        self.assertEqual([self.event(output), self.event(output)],
                         [dict(state, state="connecting"), dict(state, state="open")])

    def test_one_reader(self):
        sid, output, shell = self.open_and_read()
        self.assertEqual(self.call("GET", f"{sid}/output"),
                         (409, {"error": "This terminal is already shown in another window."}))
        shell.switch.sendall(b"still here")
        self.assertEqual(self.event(output)["d"], "still here")

    def test_the_browser_goes_away(self):
        for busy in (False, True):
            with self.subTest(busy=busy):
                sid, output, shell = self.open_and_read()
                session = self.manager.get(sid, "net@somaiya.edu")
                output.close()  # the connection closes with it ("Connection: close")
                if busy:
                    try:
                        shell.switch.sendall(b"x" * 300_000)
                    except OSError:  # the session may already have ended and closed the switch side (seen on Linux)
                        pass
                self.assertTrue(session.freed.wait(5))
                self.assertIn("reason=browser-gone", self.audit("terminal-close")[-1])
        self.assertTrue(fake.eventually(lambda: not fake.session_threads()))
        self.assertEqual(self.crashes, [])

    def test_the_browser_stops_reading(self):
        self.patch("netmon.server.Handler.timeout", 0.5)
        sid, output, shell = self.open_and_read()
        session = self.manager.get(sid, "net@somaiya.edu")
        shell.switch.settimeout(0.1)
        until = time.monotonic() + 10
        while not session.ended and time.monotonic() < until:
            try:
                shell.switch.send(b"x" * 65536)
            except OSError:  # nobody reads
                pass
        self.assertTrue(session.freed.wait(5))
        self.assertIn("reason=browser-gone", self.audit("terminal-close")[0])

    def test_the_switch_goes_away(self):
        sid, output, shell = self.open_and_read()
        shell.switch.close()
        self.assertEqual(self.event(output)["reason"], "switch")
        self.assertIsNone(self.event(output))
        self.assertEqual(self.post(f"{sid}/input", {"seq": 1, "data": "x"}),
                         (409, {"error": "The switch closed the session."}))
        self.assertTrue(fake.eventually(lambda: self.audit("terminal-close")))
        self.assertIn("reason=switch", self.audit("terminal-close")[0])

    def test_typing(self):
        sid, _, shell = self.open_and_read()
        for seq, data in ((1, "show ver"), (2, "sion\r"), (2, "sion\r"), (3, ""), (4, "\x03\u00e9")):
            self.assertEqual(self.post(f"{sid}/input", {"seq": seq, "data": data}), (200, {"ok": True}))
        self.assertEqual(shell.received(16), "show version\r\x03\u00e9".encode())
        self.assertTrue(shell.nothing_more())
        self.assertEqual(self.post(f"{sid}/input", {"seq": 9, "data": "x"}),
                         (409, {"error": "Typing was sent out of order. Reconnect."}))

    def test_only_typing_that_may_be_sent_again_says_so(self):
        sid, _, shell = self.open_and_read()
        shell.channel.window = 2
        with mock.patch("netmon.terminal.TYPE_WAIT", 0.1):
            self.assertEqual(self.post(f"{sid}/input", {"seq": 1, "data": "abcd"}),
                             (409, {"error": "The switch is not taking input right now.", "retry": True}))
        shell.channel.window = None
        self.assertTrue(fake.eventually(lambda: self.post(f"{sid}/input", {"seq": 1, "data": "abcd"})[0] == 200))
        self.assertEqual(shell.received(4), b"abcd")
        self.assertTrue(shell.nothing_more())

    def test_typing_and_sizes_that_make_no_sense(self):
        sid, _, shell = self.open_and_read()
        bodies = [None, b"no", b"[]", b"[" * 1000, {}, {"seq": 1}, {"data": "x"}, {"seq": "1", "data": "x"},
                  {"seq": 1.0, "data": "x"}, {"seq": True, "data": "x"}, {"seq": 0, "data": "x"},
                  {"seq": 1, "data": None}, {"seq": 1, "data": ["x"]}, {"seq": 1, "data": "x" * 1010}]
        conn = self.connection()
        for body in bodies[:-1]:
            with self.subTest(body=body):
                self.assertEqual(self.post(f"{sid}/input", body, conn=conn)[0], 400)
        self.assertEqual(self.post(f"{sid}/input", bodies[-1])[0], 400, "over 1,024 bytes")
        for body in (None, b"no", {"cols": 80}, {"cols": 80, "rows": "24"}, {"cols": 80.5, "rows": 24}):
            with self.subTest(body=body):
                self.assertEqual(self.post(f"{sid}/resize", body, conn=conn)[0], 400)
        self.assertEqual(self.post(f"{sid}/input", {"seq": 1, "data": "x"}, conn=conn)[0], 200)
        self.assertEqual((shell.received(1), shell.sizes), (b"x", []))

    def test_alive_passes_on_the_renewed_sign_in(self):
        sid = self.open()
        session = self.manager.get(sid, "net@somaiya.edu")
        first = session._expires
        self.assertAlmostEqual(first, time.time() + 3000, delta=30)
        self.assertEqual(self.post(f"{sid}/alive", {}, token="a-renewed"), (200, {"ok": True}))
        self.assertEqual(session._expires, self.httpd.verifier.expires_at("a-renewed"))
        self.assertAlmostEqual(session._expires, first + 6000, delta=30)
        self.assertEqual(self.post(f"{sid}/alive"), (200, {"ok": True}))
        self.assertAlmostEqual(session._expires, first + 6000, delta=30)

    def test_the_reason_never_comes_from_the_request(self):
        sid = self.open()
        self.assertEqual(self.post(f"{sid}/close", {"reason": "idle"}), (200, {"ok": True}))
        self.assertEqual(self.post(f"{sid}/close", b"no"), (200, {"ok": True}), "closing twice is fine")
        self.assertEqual([line.rsplit(" reason=")[1].split()[0] for line in self.audit("terminal-close")], ["user"])

    def test_the_log_shows_no_id_no_typing_and_no_secret(self):
        sid, output, shell = self.open_and_read()
        short = sid[:6]
        self.post(f"{sid}/input", {"seq": 1, "data": "typed-text"})
        shell.switch.sendall(b"printed-text")
        self.event(output)
        for token in ("desk", "outsider", None):
            self.post(f"{sid}/alive", token=token)
        self.post(f"{sid}/alive", origin=None)
        self.post(f"{sid}/nothing")
        self.post(f"{sid}")
        self.call("GET", f"{API}/{sid.upper()}//output?x={sid}")
        self.call("GET", f"%2f{sid}/output")
        self.post(f"{sid}/input", b"x" * 2000)
        self.send("DELETE", f"{sid}/close").read()
        for line in (f"GET {API}{sid}/output HTTP/9.9", f"GET {API}{sid}/output HTTP/1.1 x", f"POST {API}{sid}/close"):
            with socket.create_connection(self.httpd.server_address, timeout=5) as sock:
                sock.sendall(line.encode() + b"\r\n\r\n")
                while sock.recv(4096):
                    pass
        self.post(f"{sid}/close")
        self.event(output)
        text = "\n".join(self.log)
        for secret in (sid, sid[:7], "typed-text", "printed-text", "fixture-pass", "Bearer", "a-renewed"):
            self.assertNotIn(secret.lower(), text.lower())
        self.assertIn(f'"GET {API}{short}/output HTTP/1.1" 200', text)
        self.assertGreaterEqual(text.lower().count(short), 13)
        self.assertIn(f'"POST {API}open HTTP/1.1" 202', text)


class TerminalLog(TerminalApi):
    def test_typing_and_signs_of_life_that_worked_are_not_logged(self):
        sid, _, shell = self.open_and_read()
        short = sid[:6]
        self.assertEqual(self.post(f"{sid}/input", {"seq": 1, "data": "x"})[0], 200)
        self.assertEqual(self.post(f"{sid}/alive")[0], 200)
        self.assertEqual(self.post(f"{sid}/input", {"seq": 9, "data": "x"})[0], 409)
        self.assertEqual(self.post(f"{sid}/alive", token="desk")[0], 403)
        self.assertEqual(self.post(f"{sid}/input", b"no")[0], 400)
        self.assertEqual(self.post(f"{sid}/resize", {"cols": 80, "rows": 24})[0], 200)
        self.assertEqual(self.post(f"{sid}/close")[0], 200)
        text = "\n".join(self.log)
        for gone in ("input HTTP/1.1\" 200", "alive HTTP/1.1\" 200"):
            self.assertNotIn(gone, text)
        for kept in ("input HTTP/1.1\" 409", "alive HTTP/1.1\" 403", "input HTTP/1.1\" 400",
                     "resize HTTP/1.1\" 200", "close HTTP/1.1\" 200", "output HTTP/1.1\" 200", "open HTTP/1.1\" 202"):
            self.assertIn(kept, text)
        self.assertNotIn(sid, text)
        self.assertIn(short, text)

    def test_a_body_that_is_not_read_never_becomes_a_logged_request(self):
        sid = self.open()
        head = f"Host: x\r\nOrigin: {ORIGIN}\r\nAuthorization: Bearer a\r\n"
        leftover = 'xx {"seq": 1, "data": "typed-secret"} HTTP/1.1\r\nAuthorization: Bearer leftover-token\r\n\r\n'
        chunked = f"{len(leftover):x}\r\n{leftover}\r\n0\r\n\r\n"
        cases = [f"POST {API}{sid}/input HTTP/1.1\r\n{head}Transfer-Encoding: chunked\r\n\r\n{chunked}",
                 f"POST {API}{sid}/input HTTP/1.1\r\n{head}Transfer-Encoding: chunked\r\nContent-Length: 5\r\n\r\n"
                 f"{chunked}",
                 f"GET /api/v1/me HTTP/1.1\r\n{head}Content-Length: {len(leftover)}\r\n\r\n{leftover}",
                 f"GET /api/v1/me HTTP/1.1\r\n{head}Content-Length: x\r\n\r\n{leftover}",
                 f"GET /api/v1/me HTTP/1.1\r\n{head}Transfer-Encoding: chunked\r\n\r\n{chunked}",
                 f"OPTIONS {API}{sid}/input HTTP/1.1\r\n{head}Content-Length: {len(leftover)}\r\n\r\n{leftover}"]
        for request in cases:
            with self.subTest(request=request.split("\r\n")[0]):
                got = self.raw(request.encode())
                self.assertEqual(got.count(b"HTTP/1.1 "), 1, got)
        self.assertEqual(self.raw(cases[0].encode()).split(b"\r\n")[0], b"HTTP/1.1 400 Bad Request")
        text = "\n".join(self.log)
        for secret in ("typed-secret", "leftover-token", "Bearer"):
            self.assertNotIn(secret, text)
        self.assertEqual(self.post(f"{sid}/input", {"seq": 1, "data": "x"})[0], 200, "the session is untouched")

    def test_more_than_one_content_length_is_refused(self):
        sid = self.open()
        head = f"Host: x\r\nOrigin: {ORIGIN}\r\nAuthorization: Bearer a\r\n"
        leftover = 'xx {"seq": 1, "data": "typed-secret"} HTTP/1.1\r\nAuthorization: Bearer leftover-token\r\n\r\n'
        first = '{"seq": 1, "data": "a"}'
        body = first + leftover
        lengths = [(len(first), len(body)), (len(first), len(first)), (len(body), len(first))]
        cases = [f"POST {API}{sid}/input HTTP/1.1\r\n{head}Content-Length: {a}\r\nContent-Length: {b}\r\n\r\n{body}"
                 for a, b in lengths]
        cases += [f"POST {API}{sid}/input HTTP/1.1\r\n{head}Content-Length: {len(first)}, {len(body)}\r\n\r\n{body}"]
        cases += [f"{method} {path} HTTP/1.1\r\n{head}Content-Length: 0\r\nContent-Length: 0\r\n\r\n{leftover}"
                  for method, path in (("GET", "/api/v1/me"), ("OPTIONS", f"{API}{sid}/input"), ("GET", f"{API}{sid}/output"))]
        for request in cases:
            with self.subTest(request=request.split("\r\n")[0], lengths=re.findall("Content-Length: [^\r]*", request)):
                got = self.raw(request.encode())
                self.assertEqual(re.findall(rb"HTTP/1\.1 (\d+) ", got), [b"400"], got)
        text = "\n".join(self.log)
        for secret in ("typed-secret", "leftover-token", "Bearer"):
            self.assertNotIn(secret, text)
        self.assertEqual(self.post(f"{sid}/input", {"seq": 1, "data": "x"})[0], 200, "nothing was typed")

    def test_a_target_that_is_not_an_address(self):
        follow = b"GET /api/v1/health HTTP/1.1\r\nHost: x\r\nConnection: close\r\n\r\n"
        for request in (b"GET http://[/api/v1/me HTTP/1.1\r\nHost: x\r\n\r\n",
                        b"POST http://[/api/v1/terminal/open HTTP/1.1\r\nHost: x\r\nContent-Length: 2\r\n\r\n{}"):
            with self.subTest(request=request[:30]):
                got = self.raw(request + follow)
                self.assertEqual(re.findall(rb"HTTP/1\.1 (\d+) ", got),
                                 [b"400", b"200"], got)
                self.assertIn(b'{"error": "That is not a valid address."}', got)


class TerminalServer(TerminalApi):
    def test_stopping_the_server_ends_every_terminal(self):
        _, output, _ = self.open_and_read()
        sid = self.open(token="lead")
        self.httpd.shutdown()
        self.httpd.server_close()
        self.assertEqual(self.event(output), {"t": "end", "reason": "restart", "message": "The campus server restarted."})
        self.assertTrue(self.manager.get(sid, "lead@somaiya.edu").ended)
        self.assertEqual([line.count("reason=restart") for line in self.audit("terminal-close")], [1, 1])

    def test_the_error_is_the_real_one_when_the_address_cannot_be_used(self):
        cfg = dict(self.cfg, server=dict(self.cfg["server"], host="10.255.255.254"))
        with self.assertRaises(OSError):
            NetmonServer(cfg)

    def test_serve_runs_the_limits_and_closes_on_the_way_out(self):
        httpd = mock.MagicMock(cctv=None)
        httpd.serve_forever.side_effect = KeyboardInterrupt
        with mock.patch.object(server, "NetmonServer", return_value=httpd), self.assertRaises(KeyboardInterrupt):
            server.serve(self.cfg, dev_http=True)
        self.assertEqual([c[0] for c in httpd.mock_calls], ["terminals.start", "serve_forever", "server_close"])


if __name__ == "__main__":
    unittest.main()
