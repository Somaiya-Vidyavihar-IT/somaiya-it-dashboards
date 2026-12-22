"""netmon publish: the off-campus copy in two private Google Sheets. No request leaves this file: `http` is a fake Google
that keeps the cells, and every ID and address is made up."""
import base64
import gzip
import hashlib
import io
import json
import os
import re
import tempfile
import time
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
from unittest import mock

from netmon import __main__ as cli, cctv_sheet, config, publish
from netmon.store import Store

NOW = datetime(2026, 12, 22, 10, 10, tzinfo=timezone.utc)
NET_ID = "made-up-network-copy-sheet"
CCTV_ID = "made-up-cctv-copy-sheet"
SOURCE_ID = "made-up-cctv-source-sheet"
NAMES = ["latest", "reachability", "uplinks"]


def raw_config(data_dir, **ids):
    return {"collector": {"switch_username": "example-user", "data_dir": data_dir},
            "subnets": [{"cidr": "192.0.2.0/28"}],
            "campus": {"serves": ["NORTH"]},
            "cctv": {"source": "sheet", "sheet_id": SOURCE_ID, "sheet_tabs": ["Example"],
                     "service_account_file": os.path.join(data_dir, "key.json")},
            "publish": ids}


class Pack(unittest.TestCase):
    def test_pack_round_trip_and_cell_limit(self):
        raw = os.urandom(200_000)
        cells = publish.pack(raw)
        self.assertTrue(all(len(c) <= 45_000 for c in cells))
        self.assertEqual(gzip.decompress(base64.b64decode("".join(cells))), raw)
        self.assertEqual(publish.pack(raw), cells)  # same input, same cells

    def test_too_large_file_is_refused(self):
        with mock.patch.object(publish, "MAX_CELLS", 2), self.assertRaises(publish.SheetError):
            publish.pack(os.urandom(200_000))


class Publish(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = tmp.name
        self.store = Store(self.dir)
        self.cfg = config.validate(raw_config(self.dir, network_sheet_id=NET_ID, cctv_sheet_id=CCTV_ID))
        with open(self.cfg["cctv"]["service_account_file"], "w", encoding="utf-8") as fh:
            json.dump({"type": "service_account", "client_email": "copy@example.test", "private_key": "made up"}, fh)
        for name in [*NAMES, "cctv"]:
            self.save(name, {"file": name, "name": "Zoë <b>"})
        self.writes = {}    # sheet ID -> the last request body it accepted
        self.grid = {}      # sheet ID -> {cell address: text}, what a reader would find
        self.refuse = set()       # sheets that answer an error and change nothing
        self.lose_answer = set()  # sheets that take the write, but the answer never arrives
        patch = mock.patch.object(cctv_sheet, "access_token", return_value="made-up-token")
        self.token = patch.start()
        self.addCleanup(patch.stop)

    def save(self, name, data):
        self.store.write(data, f"{name}.json")

    def raw(self, name):
        with open(self.store.path(f"{name}.json"), "rb") as fh:
            return fh.read()

    def http(self, req):
        match = re.fullmatch(r"https://sheets\.googleapis\.com/v4/spreadsheets/([^/]+)/values:batchUpdate", req.full_url)
        self.assertTrue(match, req.full_url)
        self.assertEqual(req.get_method(), "POST")
        self.assertEqual(req.get_header("Authorization"), "Bearer made-up-token")
        self.assertEqual(req.get_header("Content-type"), "application/json")
        sheet, body = match.group(1), json.loads(req.data)
        if sheet in self.refuse:
            raise publish.SheetError("Google answered 503")
        self.writes[sheet] = body
        for block in body["data"]:
            column, row = re.match(r"Copy!([A-Z])(\d+)", block["range"]).groups()
            for i, (text,) in enumerate(block["values"]):
                self.grid.setdefault(sheet, {})[f"{column}{int(row) + i}"] = text
        if sheet in self.lose_answer:
            raise publish.SheetError("Cannot reach Google (TimeoutError)")
        return {}

    def publish(self, now=NOW, **kwargs):
        with self.assertLogs("netmon", "INFO") as logs:
            publish.log.info("start")
            code = publish.publish(self.cfg, http=self.http, now=now, **kwargs)
        self.logged = "\n".join(logs.output)
        return code

    def ranges(self, sheet):
        return [d["range"] for d in self.writes[sheet]["data"]]

    def meta(self, sheet):
        return json.loads(self.grid[sheet]["A1"])

    def read_copy(self, sheet, name):
        """What the browser does: the first `cells` cells of the column A1 names."""
        info = self.meta(sheet)["files"][name]
        text = "".join(self.grid[sheet][f"{info['column']}{row}"] for row in range(1, info["cells"] + 1))
        raw = gzip.decompress(base64.b64decode(text, validate=True))
        self.assertEqual(hashlib.sha256(raw).hexdigest()[:16], info["digest"])
        return raw

    def test_first_publish_writes_every_file_in_one_request_per_sheet(self):
        self.assertEqual(self.publish(), 0)
        self.assertEqual(len(self.writes), 2)
        net = self.writes[NET_ID]
        self.assertEqual(net["valueInputOption"], "RAW")
        self.assertEqual([d["range"] for d in net["data"]], ["Copy!A1", "Copy!B1:B200", "Copy!C1:C200", "Copy!D1:D200"])
        self.assertEqual([len(d["values"]) for d in net["data"]], [1, 200, 200, 200])
        self.assertEqual(net["data"][1]["values"][-1], [""])
        self.assertEqual(self.ranges(CCTV_ID), ["Copy!A1", "Copy!B1:B200"])

    def test_the_copy_reads_back_as_the_files(self):
        self.publish()
        meta = self.meta(NET_ID)
        self.assertEqual((meta["v"], meta["copiedAt"]), (1, "2026-12-22T10:10:00Z"))
        self.assertEqual({n: f["column"] for n, f in meta["files"].items()}, {"latest": "B", "reachability": "C", "uplinks": "D"})
        for name in NAMES:
            self.assertEqual(self.read_copy(NET_ID, name), self.raw(name))
        self.assertEqual(self.read_copy(CCTV_ID, "cctv"), self.raw("cctv"))

    def test_unchanged_files_write_only_the_time(self):
        self.publish()
        self.writes.clear()
        self.publish(now=NOW + timedelta(minutes=5))
        self.assertEqual([d["range"] for d in self.writes[NET_ID]["data"]], ["Copy!A1"])
        self.assertEqual(self.meta(NET_ID)["copiedAt"], "2026-12-22T10:15:00Z")
        self.assertEqual(set(self.meta(NET_ID)["files"]), {"latest", "reachability", "uplinks"})

    def test_a_shorter_file_leaves_nothing_of_the_longer_one(self):
        self.save("latest", {"noise": base64.b64encode(os.urandom(100_000)).decode()})
        self.publish()
        self.assertGreater(self.meta(NET_ID)["files"]["latest"]["cells"], 1)
        self.save("latest", {"small": True})
        self.publish()
        self.assertEqual(self.ranges(NET_ID), ["Copy!A1", "Copy!B1:B200"])
        self.assertEqual(self.read_copy(NET_ID, "latest"), self.raw("latest"))
        self.assertEqual({self.grid[NET_ID][f"B{row}"] for row in range(2, 201)}, {""})

    def test_failed_write_is_sent_again_next_time(self):
        self.refuse = {NET_ID}
        self.assertEqual(self.publish(), 1)
        self.refuse = set()
        self.assertEqual(self.publish(), 0)
        self.assertEqual(self.ranges(NET_ID), ["Copy!A1", "Copy!B1:B200", "Copy!C1:C200", "Copy!D1:D200"])

    def test_a_write_whose_answer_was_lost_is_not_trusted(self):
        """Google may have taken the write. When the file then goes back to its old content, the column must be sent
        again: the remembered digest is the old one, but the column holds the new text."""
        old = self.raw("uplinks")
        self.publish()
        self.save("uplinks", {"changed": True})
        self.lose_answer = {NET_ID}
        self.assertEqual(self.publish(), 1)
        self.lose_answer = set()
        with open(self.store.path("uplinks.json"), "wb") as fh:
            fh.write(old)
        self.assertEqual(self.publish(), 0)
        self.assertEqual(self.read_copy(NET_ID, "uplinks"), old)

    def test_one_sheet_failing_does_not_stop_the_other(self):
        for error in (publish.SheetError("Google answered 403"), ValueError("not JSON")):
            with self.subTest(error=error):
                self.writes.clear()

                def http(req, error=error):
                    if NET_ID in req.full_url:
                        raise error
                    return self.http(req)
                with self.assertLogs("netmon", "ERROR"):
                    self.assertEqual(publish.publish(self.cfg, http=http, now=NOW), 1)
                self.assertEqual(list(self.writes), [CCTV_ID])

    def test_missing_file_is_left_out(self):
        os.remove(self.store.path("uplinks.json"))
        self.assertEqual(self.publish(), 0)
        self.assertEqual(set(self.meta(NET_ID)["files"]), {"latest", "reachability"})

    def test_new_sheet_id_gets_everything(self):
        self.publish()
        new = "made-up-second-network-copy"
        self.cfg["publish"]["network_sheet_id"] = new
        self.publish()
        self.assertEqual(self.ranges(new), ["Copy!A1", "Copy!B1:B200", "Copy!C1:C200", "Copy!D1:D200"])

    def test_everything_flag_sends_unchanged_files(self):
        self.publish()
        self.publish(everything=True)
        self.assertEqual(self.ranges(NET_ID), ["Copy!A1", "Copy!B1:B200", "Copy!C1:C200", "Copy!D1:D200"])
        self.assertEqual(self.ranges(CCTV_ID), ["Copy!A1", "Copy!B1:B200"])

    def test_off_without_sheet_ids(self):
        self.cfg = config.validate(raw_config(self.dir))
        self.assertEqual(self.publish(), 0)
        self.assertEqual(self.writes, {})
        self.token.assert_not_called()

    def test_no_token_is_reported_once_and_nothing_is_written(self):
        self.token.side_effect = publish.SheetError("Cannot reach Google (URLError)")
        self.assertEqual(self.publish(), 1)
        self.assertEqual(self.writes, {})
        self.assertEqual(self.logged.count("ERROR"), 1)

    def test_the_log_has_no_content_and_no_token(self):
        self.publish()
        self.assertIn("network", self.logged)
        self.assertIn("CCTV", self.logged)
        for secret in ("made-up-token", self.grid[NET_ID]["B1"][:40], "Zoë"):
            self.assertNotIn(secret, self.logged)

    def test_only_one_publish_at_a_time(self):
        """A publish by hand beside the timer could leave the older text in a column that is remembered as the newer."""
        self.assertTrue(self.store.acquire({}, "publish.lock"))
        self.assertEqual(self.publish(), 2)
        self.assertEqual(self.writes, {})
        stopped = time.time() - 5 * 60  # left by a publish that systemd stopped
        os.utime(self.store.path("state", "publish.lock"), (stopped, stopped))
        self.assertEqual(self.publish(), 0)
        self.assertEqual(self.publish(), 0)  # and it gives its own lock back

    def test_write_scope_is_asked_only_here(self):
        self.publish()
        self.assertEqual(self.token.call_args.kwargs["scope"], "https://www.googleapis.com/auth/spreadsheets")
        self.assertEqual(cctv_sheet.SCOPE, "https://www.googleapis.com/auth/spreadsheets.readonly")


class TokenScope(unittest.TestCase):
    def test_the_token_request_carries_the_scope_and_reads_only_by_default(self):
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric import rsa
        pem = rsa.generate_private_key(public_exponent=65537, key_size=2048).private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode()
        key = {"client_email": "copy@example.test", "private_key": pem}
        asked = []

        def http(req):
            claims = req.data.decode().split("assertion=")[1].split(".")[1]
            asked.append(json.loads(base64.urlsafe_b64decode(claims + "=" * (-len(claims) % 4)))["scope"])
            return {"access_token": "made-up-token"}
        cctv_sheet.access_token(key, http=http)
        cctv_sheet.access_token(key, http=http, scope=publish.WRITE_SCOPE)
        self.assertEqual(asked, ["https://www.googleapis.com/auth/spreadsheets.readonly",
                                 "https://www.googleapis.com/auth/spreadsheets"])


class Config(unittest.TestCase):
    def ids(self, **ids):
        return config.validate(raw_config("unused", **ids))["publish"]

    def test_config_refuses_unsafe_sheet_ids(self):
        for ids in ({"network_sheet_id": SOURCE_ID}, {"cctv_sheet_id": SOURCE_ID},
                    {"network_sheet_id": NET_ID, "cctv_sheet_id": NET_ID},
                    {"network_sheet_id": "too-short"}, {"cctv_sheet_id": f"https://example.test/{CCTV_ID}"}):
            with self.subTest(ids=ids), self.assertRaisesRegex(config.ConfigError, "publish"):
                self.ids(**ids)

    def test_blank_or_missing_ids_are_off_and_one_alone_is_allowed(self):
        self.assertEqual(self.ids(), {"network_sheet_id": "", "cctv_sheet_id": ""})
        self.assertEqual(self.ids(network_sheet_id=f" {NET_ID} "), {"network_sheet_id": NET_ID, "cctv_sheet_id": ""})


class CommandLine(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cfg = config.validate(raw_config(tmp.name, network_sheet_id=NET_ID))

    def main(self, *args):
        out = io.StringIO()
        with mock.patch.object(config, "load", return_value=self.cfg), mock.patch("logging.basicConfig"), \
                mock.patch("logging.FileHandler"), mock.patch("netmon.creds.status", return_value=[]), redirect_stdout(out):
            return cli.main(list(args)), out.getvalue()

    def test_publish_and_its_all_option(self):
        with mock.patch.object(publish, "publish", return_value=1) as run:
            self.assertEqual(self.main("publish")[0], 1)
            self.assertFalse(run.call_args.kwargs["everything"])
            self.main("publish", "--all")
            self.assertTrue(run.call_args.kwargs["everything"])

    def test_check_config_says_what_is_copied(self):
        self.assertIn("Off-campus copy: network on, CCTV off", self.main("check-config")[1])


if __name__ == "__main__":
    unittest.main()
