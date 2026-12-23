import gzip
import http.client
import json
import os
import tempfile
import threading
import unittest
from unittest import mock

from netmon import config
from netmon.server import NetmonServer, Verifier
from netmon.store import Store

CLIENT = "fixture.apps.googleusercontent.com"
ORIGIN = "https://somaiya-vidyavihar-it.github.io"


def info(email="net@somaiya.edu", aud=CLIENT, verified="true", expires=3000):
    return {"aud": aud, "azp": aud, "email": email, "email_verified": verified, "expires_in": str(expires)}


class VerifierRules(unittest.TestCase):
    def make(self, result):
        calls = []

        def fetch(token):
            calls.append(token)
            if isinstance(result, Exception):
                raise result
            return result
        return Verifier(CLIENT, ["somaiya.edu"], ["net@somaiya.edu"], fetch=fetch), calls

    def test_allowlisted_team_member_passes_and_is_cached(self):
        v, calls = self.make(info())
        self.assertEqual(v.check("tok")[:2], (200, "net@somaiya.edu"))
        self.assertEqual(v.check("tok")[0], 200)
        self.assertEqual(len(calls), 1, "second check served from cache")

    def test_expires_at_is_the_real_expiry_not_the_cache_limit(self):
        now = [1000.0]
        v = Verifier(CLIENT, ["somaiya.edu"], ["net@somaiya.edu"], fetch=lambda t: info(), clock=lambda: now[0])
        self.assertEqual(v.expires_at("tok"), 0.0)
        self.assertEqual(v.check("tok")[0], 200)
        self.assertEqual(v.expires_at("tok"), 4000)
        self.assertEqual(v.expires_at("other"), 0.0)
        now[0] = 1100.0
        self.assertEqual(v.check("tok")[0], 200)
        self.assertEqual(v.expires_at("tok"), 4000)

    def test_rejections(self):
        cases = [(None, 401), (info(aud="other.apps.googleusercontent.com"), 401), (info(verified="false"), 401),
                 (info(expires=0), 401), (info(email="x@gmail.com"), 403), (info(email="other@somaiya.edu"), 403),
                 (OSError("offline"), 503)]
        for result, status in cases:
            v, _ = self.make(result)
            self.assertEqual(v.check("tok")[0], status, result)
        v, calls = self.make(info())
        self.assertEqual(v.check("")[0], 401)
        self.assertEqual(calls, [], "empty token never reaches Google")

    def test_while_the_hub_changes_client_either_listed_id_passes_and_no_other(self):
        def status(ids, **claims):
            return Verifier(ids, ["somaiya.edu"], ["net@somaiya.edu"], fetch=lambda t: {**info(), **claims}).check("tok")[0]
        both = [CLIENT, "new.apps.googleusercontent.com"]
        for aud in both:
            self.assertEqual(status(both, aud=aud, azp=aud), 200, aud)
        other = "other.apps.googleusercontent.com"
        self.assertEqual(status(both, aud=other, azp=other), 401)
        self.assertEqual(status([CLIENT], aud=both[1], azp=both[1]), 401, "once removed, the old ID stops working")
        self.assertEqual(status(both, aud=None, azp=None), 401)
        self.assertEqual(status(both, aud="apps.googleusercontent.com", azp=""), 401, "part of an ID is not an ID")
        self.assertEqual(status(CLIENT, aud="apps.googleusercontent.com", azp=""), 401)


class ClientIds(unittest.TestCase):
    BASE = {"collector": {"seeds": ["192.0.2.1"], "management_ranges": ["192.0.2.0/24"], "switch_username": "u"},
            "subnets": [{"cidr": "192.0.2.0/24", "institute": "Test"}]}

    def ids(self, value):
        return config.validate({**self.BASE, "server": {"google_client_id": value}})["server"]["google_client_id"]

    def test_one_id_or_a_list_of_ids(self):
        self.assertEqual(self.ids(CLIENT), [CLIENT])
        self.assertEqual(self.ids([f" {CLIENT} ", "new.apps.googleusercontent.com"]), [CLIENT, "new.apps.googleusercontent.com"])

    def test_none_set_is_empty_so_the_server_does_not_start(self):
        self.assertEqual(self.ids(""), [])
        self.assertEqual(self.ids([]), [])

    def test_anything_that_is_not_a_google_client_id_is_refused(self):
        for bad in (5, {"a": CLIENT}, [CLIENT, ""], [CLIENT, 5], "fixture", [CLIENT, "https://new.apps.googleusercontent.com"],
                    f"{CLIENT}, new.apps.googleusercontent.com"):
            with self.assertRaisesRegex(config.ConfigError, "google_client_id", msg=bad):
                self.ids(bad)


class ApiEndToEnd(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        cfg = config.validate({"collector": {"switch_username": "u", "data_dir": self.tmp.name},
                               "subnets": [{"cidr": "10.0.0.0/24"}],
                               "server": {"host": "127.0.0.1", "port": 0, "google_client_id": CLIENT,
                                          "network_team": ["net@somaiya.edu"]}})
        cfg["_path"] = "unused"
        self.runs = []
        verifier = Verifier(CLIENT, ["somaiya.edu"], ["net@somaiya.edu"],
                            fetch=lambda t: info() if t == "good" else info(email="other@somaiya.edu") if t == "outsider" else None)
        self.refreshes = []
        self.httpd = NetmonServer(cfg, verifier=verifier, start_run=self.runs.append,
                                  start_refresh=lambda email, ip: self.refreshes.append((email, ip)))
        self.store = Store(self.tmp.name)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.tmp.cleanup()

    def req(self, method, path, token=None, origin=ORIGIN, extra=None, body=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.httpd.server_address[1], timeout=5)
        headers = dict(extra or {})
        if body is not None:
            body = json.dumps(body).encode() if not isinstance(body, bytes) else body
            headers["Content-Type"] = "application/json"
        if token:
            headers["Authorization"] = "Bearer " + token
        if origin:
            headers["Origin"] = origin
        conn.request(method, path, body=body, headers=headers)
        resp = conn.getresponse()
        body = resp.read()
        conn.close()
        return resp, body

    def test_health_is_open_everything_else_needs_team_member(self):
        self.assertEqual(self.req("GET", "/api/v1/health")[0].status, 200)
        self.assertEqual(self.req("GET", "/api/v1/me")[0].status, 401)
        self.assertEqual(self.req("GET", "/api/v1/me", "bad")[0].status, 401)
        self.assertEqual(self.req("GET", "/api/v1/snapshot", "outsider")[0].status, 403)
        resp, body = self.req("GET", "/api/v1/me", "good")
        self.assertEqual(resp.status, 200)
        self.assertEqual(json.loads(body), {"email": "net@somaiya.edu", "canRun": True, "canTerminal": False, "apiVersion": 5})
        self.assertEqual(resp.getheader("Access-Control-Allow-Origin"), ORIGIN)
        self.assertEqual(resp.getheader("Cache-Control"), "no-store")

    def test_cors_only_for_the_hub_origin(self):
        resp, _ = self.req("OPTIONS", "/api/v1/me", extra={"Access-Control-Request-Private-Network": "true",
                                                           "Access-Control-Request-Method": "GET"})
        self.assertEqual(resp.status, 204)
        self.assertEqual(resp.getheader("Access-Control-Allow-Private-Network"), "true")
        self.assertIn("Authorization", resp.getheader("Access-Control-Allow-Headers"))
        self.assertEqual(self.req("OPTIONS", "/api/v1/me", origin="https://evil.example")[0].status, 403)
        resp, _ = self.req("GET", "/api/v1/me", "good", origin="https://evil.example")
        self.assertIsNone(resp.getheader("Access-Control-Allow-Origin"))

    def test_snapshot_served_gzip_and_downloads(self):
        self.assertEqual(self.req("GET", "/api/v1/snapshot", "good")[0].status, 404)
        self.store.write({"schema": 1, "devices": []}, "latest.json")
        resp, body = self.req("GET", "/api/v1/snapshot", "good", extra={"Accept-Encoding": "gzip"})
        self.assertEqual(resp.getheader("Content-Encoding"), "gzip")
        self.assertEqual(json.loads(gzip.decompress(body))["schema"], 1)
        with open(self.store.path("topology-latest.dot"), "wb") as fh:
            fh.write(b"graph campus {}\n")
        resp, body = self.req("GET", "/api/v1/download/topology.dot", "good")
        self.assertIn("attachment", resp.getheader("Content-Disposition"))
        self.assertEqual(body, b"graph campus {}\n")

    def test_progress_served_to_team_only(self):
        self.assertEqual(self.req("GET", "/api/v1/progress", "good")[0].status, 404)
        self.store.write({"startedAt": "x", "items": [{"ip": "10.0.0.1", "state": "running"}]}, "run-progress.json")
        self.assertEqual(self.req("GET", "/api/v1/progress", "outsider")[0].status, 403)
        resp, body = self.req("GET", "/api/v1/progress", "good")
        self.assertEqual(json.loads(body)["items"][0]["state"], "running")

    def test_uplinks_served_to_team_only(self):
        self.assertEqual(self.req("GET", "/api/v1/uplinks")[0].status, 401)
        self.assertEqual(self.req("GET", "/api/v1/uplinks", "outsider")[0].status, 403)
        resp, body = self.req("GET", "/api/v1/uplinks", "good")
        self.assertEqual((resp.status, json.loads(body)), (200, {}), "no uplinks.json yet: empty object, not an error")
        data = {"checkedAt": "2026-11-25T04:00:00Z", "threshold": 75,
                "ports": [{"ip": "10.0.0.1", "port": "Gi1/0/48", "outPct": 80.0, "alert": True}]}
        self.store.write(data, "uplinks.json")
        resp, body = self.req("GET", "/api/v1/uplinks", "good", extra={"Accept-Encoding": "gzip"})
        self.assertEqual(resp.status, 200)
        self.assertEqual(json.loads(gzip.decompress(body)), data)
        self.assertEqual(resp.getheader("Cache-Control"), "no-store")
        resp, body = self.req("GET", "/api/v1/uplinks/", "good")
        self.assertEqual(json.loads(body), data)

    def test_run_now_starts_once(self):
        self.assertEqual(self.req("POST", "/api/v1/run", "outsider")[0].status, 403)
        self.assertEqual(self.runs, [])
        self.assertEqual(self.req("POST", "/api/v1/run", "good")[0].status, 202)
        self.assertEqual(self.runs, ["net@somaiya.edu"])
        self.assertTrue(self.store.acquire({"trigger": "test"}))
        self.assertEqual(self.req("POST", "/api/v1/run", "good")[0].status, 409)
        resp, body = self.req("GET", "/api/v1/status", "good")
        self.assertTrue(json.loads(body)["running"])
        self.store.release()
        with open(self.store.path("audit.log"), encoding="utf-8") as fh:
            self.assertIn("run-request by=net@somaiya.edu", fh.read())


    def test_hourly_wlc_read_is_not_a_switch_refresh(self):
        """The hourly WLC read holds refresh.lock for its rebuild: status says not refreshing, and a Refresh
        or Remove pressed then gets a plain 'try again' instead of '<some switch> is being refreshed'."""
        self.store.write({"records": []}, "state", "last-run.json")
        self.store.write({"schema": 1, "devices": [{"ip": "10.0.0.1"}]}, "latest.json")
        self.store.write({"readAt": "2026-12-02T05:20:00Z", "trigger": "hourly", "error": None,
                          "wlcs": [{"host": "10.0.0.5", "ok": True, "aps": 2, "error": None}]}, "wlc-status.json")
        self.assertTrue(self.store.acquire({"action": "wlc", "by": "hourly WLC read"}, "refresh.lock"))
        status = json.loads(self.req("GET", "/api/v1/status", "good")[1])
        self.assertFalse(status["refreshing"])
        self.assertEqual(status["wlc"]["readAt"], "2026-12-02T05:20:00Z")
        resp, body = self.req("POST", "/api/v1/refresh", "good", body={"ip": "10.0.0.1"})
        self.assertEqual(resp.status, 409)
        self.assertIn("hourly WLC read", json.loads(body)["error"])
        self.assertEqual(self.refreshes, [])
        self.store.release("refresh.lock")

    def test_refresh_one_switch(self):
        post = lambda body, token="good": self.req("POST", "/api/v1/refresh", token, body=body)
        self.assertEqual(post({"ip": "10.0.0.1"}, "outsider")[0].status, 403)
        self.assertEqual(post({"ip": "10.0.0.1; whoami"})[0].status, 400)
        self.assertEqual(post({"ip": ["10.0.0.1"]})[0].status, 400)
        self.assertEqual(post(b"x" * 2000)[0].status, 400)
        self.assertEqual(post(b"not json")[0].status, 400)
        resp, body = post({"ip": "10.0.0.1"})
        self.assertEqual(resp.status, 409)
        self.assertIn("full discovery run with the updated collector", json.loads(body)["error"])
        self.store.write({"records": []}, "state", "last-run.json")
        self.store.write({"schema": 1, "devices": [{"ip": "10.0.0.1"}]}, "latest.json")
        self.assertEqual(post({"ip": "10.0.0.9"})[0].status, 404, "only switches from the last run")
        self.assertEqual(self.refreshes, [])
        self.assertEqual(post({"ip": "10.0.0.1"})[0].status, 202)
        self.assertEqual(self.refreshes, [("net@somaiya.edu", "10.0.0.1")])
        self.assertTrue(self.store.running("refresh.lock"), "the API takes the lock for the child process")
        resp, body = post({"ip": "10.0.0.1"})
        self.assertEqual(resp.status, 409)
        self.assertIn("10.0.0.1 is being refreshed", json.loads(body)["error"])
        status = json.loads(self.req("GET", "/api/v1/status", "good")[1])
        self.assertTrue(status["refreshing"])
        self.assertEqual((status["refresh"]["state"], status["refresh"]["ip"]), ("running", "10.0.0.1"))
        self.assertFalse(status["running"])
        self.store.release("refresh.lock")
        self.assertTrue(self.store.acquire({"trigger": "test"}))
        self.assertEqual(post({"ip": "10.0.0.1"})[0].status, 409, "not during a full run")
        self.store.release()
        resp, _ = self.req("OPTIONS", "/api/v1/refresh", extra={"Access-Control-Request-Method": "POST",
                                                                "Access-Control-Request-Headers": "content-type"})
        self.assertIn("Content-Type", resp.getheader("Access-Control-Allow-Headers"))
        with open(self.store.path("audit.log"), encoding="utf-8") as fh:
            self.assertIn("refresh-request ip=10.0.0.1 by=net@somaiya.edu", fh.read())


    def test_forget_a_down_switch(self):
        post = lambda body, token="good": self.req("POST", "/api/v1/forget", token, body=body)
        self.assertEqual(post({"ip": "10.0.0.2"}, None)[0].status, 401)
        self.assertEqual(post({"ip": "10.0.0.2"}, "outsider")[0].status, 403)
        self.assertEqual(post({"ip": "10.0.0.2; whoami"})[0].status, 400)
        self.assertEqual(post({"ip": None})[0].status, 400)
        self.store.write({"schema": 1, "devices": [{"ip": "10.0.0.1", "status": "ok"},
                                                   {"ip": "10.0.0.2", "status": "down"},
                                                   {"ip": "10.0.0.3", "status": "unreachable"},
                                                   {"ip": "10.0.0.4", "status": "down"},
                                                   {"ip": "10.0.0.5", "status": "unreachable"}]}, "latest.json")
        miss = lambda n: {"up": n == 0, "since": "2026-11-05T09:15:00Z", "latencyMs": None, "misses": n}
        self.store.write({"checkedAt": "x", "results": {"10.0.0.1": miss(3), "10.0.0.3": miss(1), "10.0.0.4": miss(0),
                                                        "10.0.0.5": miss(2)}}, "reachability.json")
        with mock.patch.object(self.httpd, "_spawn"):
            self.assertEqual(post({"ip": "10.0.0.5"})[0].status, 404,
                             "R7: Not answering in the snapshot is not removable, even with 2 live misses")
        self.store.release("refresh.lock")
        resp, body = post({"ip": "10.0.0.1"})
        self.assertEqual(resp.status, 404, "only Down switches (a collected switch is not removable)")
        self.assertIn("not listed as Down", json.loads(body)["error"])
        self.assertEqual(post({"ip": "10.0.0.9"})[0].status, 404)
        self.assertEqual(post({"ip": "10.0.0.3"})[0].status, 404, "Not answering with 1 miss is not Down yet")
        self.assertEqual(post({"ip": "10.0.0.4"})[0].status, 404, "Down in the snapshot but answering again now")
        self.assertTrue(self.store.acquire({"trigger": "test"}))
        self.assertEqual(post({"ip": "10.0.0.2"})[0].status, 409, "not during a full run")
        self.store.release()
        self.assertTrue(self.store.acquire({"ip": "10.0.0.1"}, "refresh.lock"))
        self.assertEqual(post({"ip": "10.0.0.2"})[0].status, 409, "not during a refresh")
        self.store.release("refresh.lock")
        with mock.patch.object(self.httpd, "_spawn") as spawn:
            resp, body = post({"ip": "10.0.0.2"})
        self.assertEqual(resp.status, 202)
        self.assertEqual(json.loads(body), {"started": True, "ip": "10.0.0.2"})
        self.assertEqual(spawn.call_args.args[0], ["forget", "--ip", "10.0.0.2", "--by", "net@somaiya.edu", "--locked"])
        self.assertTrue(self.store.running("refresh.lock"), "the API takes the lock for the child process")
        self.assertEqual(post({"ip": "10.0.0.2"})[0].status, 409, "one removal at a time")
        status = json.loads(self.req("GET", "/api/v1/status", "good")[1])
        self.assertTrue(status["refreshing"])
        self.assertEqual((status["refresh"]["action"], status["refresh"]["ip"]), ("forget", "10.0.0.2"))
        self.store.release("refresh.lock")
        with open(self.store.path("audit.log"), encoding="utf-8") as fh:
            self.assertIn("forget-request ip=10.0.0.2 by=net@somaiya.edu status=down", fh.read())

    def test_forget_an_ssh_failed_switch_but_never_a_seed(self):
        """R10: Remove also takes a switch whose SSH login fails (the collector stops logging in to it);
        a core seed is refused; a known switch now out of scope can be removed."""
        post = lambda body: self.req("POST", "/api/v1/forget", "good", body=body)
        self.store.write({"schema": 1, "devices": [{"ip": "10.0.0.6", "status": "failed"},
                                                   {"ip": "10.0.0.7", "status": "failed"}]}, "latest.json")
        self.httpd.cfg["collector"]["seeds"] = ["10.0.0.7"]
        from netmon import known
        known.save(self.store, {"10.9.0.1": {"ip": "10.9.0.1"}})
        resp, body = post({"ip": "10.0.0.7"})
        self.assertEqual(resp.status, 404)
        self.assertIn("core seed", json.loads(body)["error"])
        resp, body = post({"ip": "10.0.0.8"})
        self.assertIn("not listed as Down or SSH failed", json.loads(body)["error"])
        for ip in ("10.0.0.6", "10.9.0.1"):
            with mock.patch.object(self.httpd, "_spawn") as spawn:
                self.assertEqual(post({"ip": ip})[0].status, 202, ip)
            self.assertEqual(spawn.call_args.args[0][:3], ["forget", "--ip", ip])
            self.store.release("refresh.lock")
        with open(self.store.path("audit.log"), encoding="utf-8") as fh:
            text = fh.read()
        self.assertIn("forget-request ip=10.0.0.6 by=net@somaiya.edu status=failed", text)
        self.assertIn("forget-request ip=10.9.0.1 by=net@somaiya.edu status=not-listed", text)

    def _two_ip_switch(self, main_reach, other_reach, status="down"):
        self.store.write({"schema": 1, "devices": [
            {"id": "FOC0000AAAA", "ip": "10.0.0.2", "ips": ["10.0.0.2", "10.0.1.2"], "otherIps": ["10.0.1.2"],
             "status": status},
            {"id": "FOC0000OLD1", "ip": "", "ips": [], "otherIps": [], "status": "down"}]}, "latest.json")
        self.store.write({"checkedAt": "x", "results": {"10.0.0.2": main_reach, "10.0.1.2": other_reach}},
                         "reachability.json")

    def test_refresh_accepts_other_ip(self):
        self.store.write({"records": []}, "state", "last-run.json")
        self._two_ip_switch({"up": True, "misses": 0}, {"up": True, "misses": 0}, "ok")
        post = lambda body: self.req("POST", "/api/v1/refresh", "good", body=body)
        self.assertEqual(post({"ip": "10.0.1.2"})[0].status, 202)
        self.assertEqual(self.refreshes, [("net@somaiya.edu", "10.0.1.2")])
        self.store.release("refresh.lock")
        self.assertEqual(post({"ip": "10.0.9.9"})[0].status, 404)

    def test_forget_refused_when_other_ip_answers(self):
        post = lambda body: self.req("POST", "/api/v1/forget", "good", body=body)
        self._two_ip_switch({"up": False, "misses": 3}, {"up": True, "misses": 0})
        with mock.patch.object(self.httpd, "_spawn") as spawn:
            resp, body = post({"ip": "10.0.0.2"})
            self.assertEqual(resp.status, 404)
            self.assertIn("not listed as Down", json.loads(body)["error"])
            self.assertEqual(post({"ip": "10.0.1.2"})[0].status, 404, "any IP of the switch gives the same answer")
            self.assertEqual(post({"id": "FOC0000AAAA"})[0].status, 404)
        spawn.assert_not_called()
        self._two_ip_switch({"up": False, "misses": 3}, {"up": False, "misses": 2})
        with mock.patch.object(self.httpd, "_spawn") as spawn:
            self.assertEqual(post({"ip": "10.0.1.2"})[0].status, 202, "no IP answers: Down, removable by its other IP")
        self.assertEqual(spawn.call_args.args[0], ["forget", "--ip", "10.0.1.2", "--by", "net@somaiya.edu", "--locked"])
        self.store.release("refresh.lock")

    def test_forget_refused_when_any_ip_is_a_seed(self):
        self._two_ip_switch({"up": False, "misses": 3}, {"up": False, "misses": 3})
        self.httpd.cfg["collector"]["seeds"] = ["10.0.1.2"]
        resp, body = self.req("POST", "/api/v1/forget", "good", body={"ip": "10.0.0.2"})
        self.assertEqual(resp.status, 404)
        self.assertIn("core seed", json.loads(body)["error"])

    def test_forget_by_id_for_replaced_switch(self):
        post = lambda body: self.req("POST", "/api/v1/forget", "good", body=body)
        self._two_ip_switch({"up": True, "misses": 0}, {"up": True, "misses": 0}, "ok")
        with mock.patch.object(self.httpd, "_spawn") as spawn:
            resp, body = post({"id": "FOC0000OLD1"})
            self.assertEqual((resp.status, json.loads(body)), (202, {"started": True, "ip": "FOC0000OLD1"}))
        self.assertEqual(spawn.call_args.args[0], ["forget", "--id", "FOC0000OLD1", "--by", "net@somaiya.edu", "--locked"])
        self.store.release("refresh.lock")
        with open(self.store.path("audit.log"), encoding="utf-8") as fh:
            self.assertIn("forget-request ip=FOC0000OLD1 by=net@somaiya.edu status=down", fh.read())
        self.assertEqual(post({"id": "FOC0000NOPE"})[0].status, 404)
        for bad in ("FOC 0000", "FOC0000;ls", "a/b", "", 5, None):
            self.assertEqual(post({"id": bad})[0].status, 400, repr(bad))
        self.assertEqual(post({"id": "FOC0000OLD1", "ip": "10.0.0.2"})[0].status, 400, "exactly one of ip and id")

    def test_forget_old_rows_without_id_or_ips(self):
        self.store.write({"schema": 1, "devices": [{"ip": "10.0.0.2", "status": "down"}]}, "latest.json")
        with mock.patch.object(self.httpd, "_spawn"):
            self.assertEqual(self.req("POST", "/api/v1/forget", "good", body={"id": "ip:10.0.0.2"})[0].status, 202)
        self.store.release("refresh.lock")

    def test_post_bodies_never_leak_into_the_next_request(self):
        """Regression (live): an answer sent before reading the POST body broke the next request on
        the same keep-alive connection, which the page reported as "API unreachable"."""
        conn = http.client.HTTPConnection("127.0.0.1", self.httpd.server_address[1], timeout=5)
        headers = {"Authorization": "Bearer good", "Origin": ORIGIN, "Content-Type": "application/json"}
        for path, token in (("/api/v1/nothing-here", "good"), ("/api/v1/run", "bad"), ("/api/v1/refresh", "bad"),
                            ("/api/v1/forget", "bad")):
            conn.request("POST", path, body=b'{"ip": "10.0.0.1"}', headers=dict(headers, Authorization="Bearer " + token))
            resp = conn.getresponse()
            resp.read()
            self.assertIn(resp.status, (401, 404), path)
            conn.request("GET", "/api/v1/me", headers=headers)
            resp = conn.getresponse()
            self.assertEqual(resp.status, 200, f"same connection still works after POST {path}")
            resp.read()
        conn.close()


if __name__ == "__main__":
    unittest.main()


class ServeStartsRecording(unittest.TestCase):
    def serve(self, **cctv):
        from netmon import server
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        cfg = config.validate({"collector": {"switch_username": "u", "data_dir": tmp.name},
                               "subnets": [{"cidr": "10.0.0.0/24"}],
                               "server": {"host": "127.0.0.1", "port": 0, "google_client_id": CLIENT,
                                          "network_team": ["net@somaiya.edu"]},
                               "cctv": {"source": "sheet", "sheet_id": "x" * 44, "sheet_tabs": ["Lab"],
                                        "viewers": ["guard@somaiya.edu"], **cctv}})
        fake = mock.MagicMock()
        with mock.patch.object(server, "NetmonServer", return_value=fake),                 mock.patch("netmon.cctv_recording_service.RecordingPoller") as poller,                 mock.patch.object(server, "log") as log:
            server.serve(cfg, dev_http=True)
        return fake, poller, log

    def test_serve_starts_recording_only_when_on(self):
        fake, poller, _ = self.serve()
        fake.cctv.start.assert_called_once()
        poller.assert_not_called()

    def test_serve_starts_recording_thread_when_on(self):
        fake, poller, log = self.serve(recording_check=True, recording_minutes=30)
        poller.assert_called_once()
        poller.return_value.start.assert_called_once()
        self.assertIs(fake.recording, poller.return_value, "the API can start a round on request")
        self.assertIs(poller.call_args.kwargs["publish"], fake.cctv.refresh_and_wait)
        self.assertIn("CCTV recording check: every %s min", [c.args[0] for c in log.info.call_args_list])
        self.assertIn(30, [a for c in log.info.call_args_list for a in c.args[1:]])
