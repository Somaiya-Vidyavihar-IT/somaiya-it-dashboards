import http.client
import json
import tempfile
import threading
import unittest

from netmon import config
from netmon.server import NetmonServer, Verifier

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
        self.assertEqual((status, body["canTerminal"], body["apiVersion"]), (200, True, 5))
        status, body = self.me("b")
        self.assertEqual((status, body["canTerminal"], body["apiVersion"]), (200, False, 5))
