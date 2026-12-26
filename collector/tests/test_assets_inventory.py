"""IT Asset Register: the register and netmon's results as one list. Every name, serial, address and MAC is made up."""
import copy
import logging
import time
import unittest
from datetime import datetime, timedelta, timezone

from netmon.assets_inventory import Cleaner, InventoryError, build

NOW = datetime(2026, 12, 22, 11, 0, tzinfo=timezone.utc)
APPROVED = {"192.0.2.1"}
HEAD = ["Asset ID", "Asset Name", "Main Category", "Asset Type", "Campus", "Location (building / room)",
        "Responsible Division", "IP Address / Hostname", "Asset Status", "NTP Applicability",
        "NTP Synchronization Status", "Remarks", "Exception Reason"]
PENDING_HEAD = ["Category", "Division", "Contact", "Asset list", "Access", "Due date"]
NET, TV = "Network Infrastructure", "CCTV & Surveillance"


def ago(hours):
    return (NOW - timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M:%SZ")


def row(**kw):
    cells = {"Asset ID": "VV-VM-001", "Asset Name": "Example server", "Main Category": "Servers & Storage",
             "Asset Type": "Virtual server", "Campus": "Vidyavihar", "Location (building / room)": "Example room",
             "Responsible Division": "Server team", "Asset Status": "To confirm", "NTP Applicability": "Under Review",
             "NTP Synchronization Status": "Unknown"}
    names = {"id": "Asset ID", "name": "Asset Name", "category": "Main Category", "type": "Asset Type", "campus": "Campus",
             "location": "Location (building / room)", "division": "Responsible Division", "ip": "IP Address / Hostname",
             "status": "Asset Status", "ntp": "NTP Applicability", "sync": "NTP Synchronization Status",
             "remarks": "Remarks", "exception": "Exception Reason"}
    cells.update({names[k]: v for k, v in kw.items()})
    return [cells.get(h, "") for h in HEAD]


def switch_row(**kw):
    return row(**{"id": "VV-SW-050", "name": "Library switch", "category": NET, "type": "Switch", "division": "Network",
                  "location": "Library, floor 1", "ip": "192.0.2.5", **kw})


def switch(n=5, serial="", age_h=1, **kw):
    ip = f"192.0.2.{n}"
    return {"id": serial or f"ip:{ip}", "ip": ip, "ips": [ip], "serial": serial, "serials": [serial] if serial else [],
            "mac": "", "hostname": f"example-sw-{n}", "institute": "Example Institute", "status": "ok",
            "clock": {"readAt": ago(age_h), "ntp": "synced", "offsetSec": 4,
                      "servers": [{"host": "192.0.2.1", "status": "in use", "default": False}]}, **kw}


def ap(n=1, **kw):
    return {"name": f"example-ap-{n}", "serial": f"APSER{n:04}", "mac": f"02:00:00:00:00:{n:02x}", "ip": f"198.51.100.{n}",
            "institute": "Example Institute", "status": "Up", "switchIp": "192.0.2.5", "port": f"gi{n}", **kw}


def cctv_device(kind="camera", n=20, **kw):
    return {"kind": kind, "campus": "SVV", "ip": f"192.0.2.{n}", "name": f"Example {kind} {n}", "tab": "Entity A",
            "institute": "Entity A", "serial": "", "status": "up", **kw}


def recorder(n=30, **kw):
    return cctv_device("nvr", n, recordingCheck={"status": "ok", "checkedAt": ago(1), "clockOffsetMin": 0.2}, **kw)


class Case(unittest.TestCase):
    def run_build(self, register=(), switches=None, aps=(), cctv=None, state=None, pending=(), now=NOW, logs=False, **extra):
        latest = {"devices": [switch()] if switches is None else switches, "aps": list(aps)}
        snapshot = {"devices": [cctv_device()] if cctv is None else cctv, **extra}
        with self.assertLogs("netmon", "INFO") as got:
            logging.getLogger("netmon.assets").info("start")
            result = build([HEAD, *(register or [row()])], [PENDING_HEAD, *pending], latest, snapshot, state or {}, APPROVED, now)
        self.logged = "\n".join(got.output)
        self.assets, self.pending, self.state = result
        return self.assets

    def one(self, **want):
        found = [a for a in self.assets if all(a[k] == v for k, v in want.items())]
        self.assertEqual(len(found), 1, (want, self.assets))
        return found[0]

    def of(self, kind):
        return [a for a in self.assets if a["type"] == kind]


class Joining(Case):
    def test_each_kind_has_its_fixed_values(self):
        self.run_build(aps=[ap()], cctv=[recorder(), cctv_device(campus="SAV")])
        self.assertEqual(self.one(type="Switch"), {
            "id": "VV-SW-001", "name": "example-sw-5", "category": NET, "type": "Switch", "campus": "Vidyavihar",
            "location": "Example Institute", "division": NET, "assetStatus": "Active", "ntpStatus": "Compliant",
            "reason": "", "action": "", "access": "Accessible", "lastChecked": ago(1)})
        got = self.one(type="Wi-Fi Access Point")
        self.assertEqual((got["id"], got["category"], got["division"], got["ntpStatus"], got["lastChecked"]),
                         ("VV-AP-001", NET, NET, "Under review", ""))
        got = self.one(type="NVR")
        self.assertEqual((got["id"], got["category"], got["division"], got["location"], got["reason"]),
                         ("VV-NVR-001", TV, TV, "Entity A", "Clock correct, NTP not confirmed"))
        got = self.one(type="IP Camera")
        self.assertEqual((got["id"], got["campus"], got["ntpStatus"]), ("AV-CAM-001", "Ayurvihar", "Under review"))

    def test_switch_in_both_is_one_asset(self):
        self.run_build([switch_row()])
        got = self.one(type="Switch")
        self.assertEqual((got["id"], got["name"], got["location"], got["division"], got["ntpStatus"]),
                         ("VV-SW-050", "Library switch", "Library, floor 1", "Network", "Compliant"))

    def test_starting_values_do_not_override_netmon(self):
        self.run_build([switch_row(status="To confirm", ntp="Under Review")])
        got = self.one(type="Switch")
        self.assertEqual((got["assetStatus"], got["ntpStatus"]), ("Active", "Compliant"))

    def test_deliberate_values_do(self):
        self.run_build([switch_row(status="inactive")])
        self.assertEqual((self.one(type="Switch")["assetStatus"], self.one(type="Switch")["ntpStatus"]), ("Inactive", "Inactive"))
        self.run_build([switch_row(ntp="no", exception="Example reason")])
        self.assertEqual((self.one(type="Switch")["ntpStatus"], self.one(type="Switch")["reason"]), ("Not applicable", "Example reason"))
        self.run_build([row(id="VV-CAM-9", category=TV, type="IP Camera", ip="192.0.2.20", ntp="Yes")])
        self.assertEqual(self.one(type="IP Camera")["ntpStatus"], "Cannot verify")

    def test_same_ip_on_two_campuses_stays_two(self):
        self.run_build([switch_row(id="AV-SW-001", campus="Ayurvihar")])
        self.assertEqual({(a["id"], a["campus"], a["reason"]) for a in self.of("Switch")},
                         {("AV-SW-001", "Ayurvihar", "Not found by netmon"), ("VV-SW-001", "Vidyavihar", "")})

    def test_same_cctv_ip_on_two_campuses_stays_two(self):
        self.run_build(cctv=[cctv_device(), cctv_device(campus="SAV", tab="Entity B")])
        self.assertEqual({a["id"] for a in self.of("IP Camera")}, {"VV-CAM-001", "AV-CAM-001"})

    def test_an_address_typed_for_something_else_hides_no_asset(self):
        """A wrong address in the register: a server typed with a switch's address stays an asset of its own."""
        self.run_build([row(ip="192.0.2.5")])
        self.assertEqual({a["id"] for a in self.assets}, {"VV-VM-001", "VV-SW-001", "VV-CAM-001"})
        self.assertRegex(self.logged, r"1 register row.* address of another kind")

    def test_two_rows_for_two_addresses_of_one_switch_are_one_asset(self):
        self.run_build([switch_row(), switch_row(id="VV-SW-051", ip="192.0.2.6")], [switch(ips=["192.0.2.5", "192.0.2.6"])])
        self.assertEqual([a["id"] for a in self.of("Switch")], ["VV-SW-050"])

    def test_an_old_inactive_row_does_not_hide_the_live_switch(self):
        self.run_build([switch_row(id="VV-SW-010", status="Inactive"), switch_row()])
        self.assertEqual({(a["id"], a["ntpStatus"]) for a in self.of("Switch")}, {("VV-SW-010", "Inactive"), ("VV-SW-050", "Compliant")})

    def test_repeated_rows_are_reported(self):
        self.run_build([switch_row(), switch_row(id="VV-SW-051")])
        self.assertEqual([a["id"] for a in self.of("Switch")], ["VV-SW-050"])
        self.assertRegex(self.logged, "WARNING.*1 register rows repeat")

    def test_register_only_rows_use_the_same_words_as_netmon(self):
        self.run_build([switch_row(ip="", campus="svv", type="Network switch", category="network infrastructure", status="inactive")])
        got = self.one(id="VV-SW-050")
        self.assertEqual((got["type"], got["category"], got["campus"], got["assetStatus"]), ("Switch", NET, "Vidyavihar", "Inactive"))

    def test_a_switch_that_is_no_network_switch(self):
        self.run_build([row(id="VV-AV-001", category="AV Equipment", type="HDMI Switch")])
        got = self.one(id="VV-AV-001")
        self.assertEqual((got["type"], got["ntpStatus"]), ("HDMI Switch", "Under review"))

    def test_register_switch_unknown_to_netmon(self):
        self.run_build([switch_row(ip="192.0.2.77")])
        got = self.one(id="VV-SW-050")
        self.assertEqual((got["ntpStatus"], got["reason"], got["action"], got["access"]),
                         ("Cannot verify", "Not found by netmon", "Check the address in the register", "Access pending"))

    def test_register_only_assets(self):
        self.run_build([row(), row(id="VV-VM-002", ntp="Yes"), row(id="VV-VM-003", ntp="Yes", sync="Synchronized"),
                        row(id="VV-VM-004", ntp="No"), row(id="VV-VM-005", status="Inactive")])
        self.assertEqual([(a["id"], a["ntpStatus"], a["reason"], a["access"]) for a in self.of("Virtual server")], [
            ("VV-VM-001", "Under review", "NTP support not confirmed", "Access pending"),
            ("VV-VM-002", "Cannot verify", "No check yet", "Access pending"),
            ("VV-VM-003", "Cannot verify", "Reported by owner, not verified", "Access pending"),
            ("VV-VM-004", "Under review", "Exception reason missing", "Access pending"),
            ("VV-VM-005", "Inactive", "", "Access pending")])

    def test_unknown_words_are_kept(self):
        self.run_build([row(category="Robots", type="Robot", campus="Moon", status="Lent out", ntp="Maybe")])
        got = self.one(type="Robot")
        self.assertEqual((got["category"], got["campus"], got["assetStatus"], got["ntpStatus"]),
                         ("Robots", "Moon", "Lent out", "Under review"))

    def test_a_campus_code_this_job_does_not_know_is_kept(self):
        self.run_build(cctv=[cctv_device(campus="NEW")], campuses=[{"code": "NEW", "name": "New campus"}])
        got = self.one(type="IP Camera")
        self.assertEqual((got["id"], got["campus"]), ("NEW-CAM-001", "New campus"))

    def test_columns_are_found_by_name(self):
        turn = lambda rows: [list(reversed(r)) for r in rows]
        latest, cctv = {"devices": [switch()], "aps": []}, {"devices": [cctv_device()]}
        pending = [["AV", "AV team", "Contact one", "Not received", "Pending", "2026-12-23"]]
        plain = build([HEAD, switch_row()], [PENDING_HEAD, *pending], latest, cctv, {"ids": {}}, APPROVED, NOW)
        other = build([[f" {h.upper()} " for h in reversed(HEAD)], *turn([switch_row()])], turn([PENDING_HEAD, *pending]),
                      latest, cctv, {"ids": {}}, APPROVED, NOW)
        self.assertEqual(plain, other)

    def test_short_and_blank_rows(self):
        self.run_build([row()[:4], [], ["", " "]])
        self.assertEqual(len(self.of("Virtual server")), 1)

    def test_pending_rows(self):
        self.run_build(pending=[["AV Equipment", "AV team", "Contact one", "Not received", "Pending", "2026-12-23"], ["", ""]])
        self.assertEqual(self.pending, [{"category": "AV Equipment", "division": "AV team", "contact": "Contact one",
                                         "list": "Not received", "access": "Pending", "due": "2026-12-23"}])

    def test_sorted_by_category_type_and_id(self):
        self.run_build([row(id="VV-VM-1000"), row(id="VV-VM-999"), row(id="A-1", category="Biometrics", type="Reader")])
        self.assertEqual([a["id"] for a in self.assets], ["A-1", "VV-CAM-001", "VV-SW-001", "VV-VM-999", "VV-VM-1000"])


class Texts(unittest.TestCase):
    def test_ipv6_after_a_label_or_before_punctuation(self):
        for text, want in (("IP:2001:db8::5", "IP"), ("Interface:2001:db8::5 rack 4", "Interface: rack 4"),
                           ("mgmt 2001:db8::5.", "mgmt"), ("at 2001:db8::5: rack", "at rack"), ("2001:db8::/64", ""),
                           ("Time 10:20:30", "Time 10:20:30"), ("Slot a::b", "Slot a::b"), ("Note: face it", "Note: face it")):
            self.assertEqual(Cleaner([])(text), want, text)

    def test_a_long_cell_is_quick(self):
        for text in ("x" * 50000, "a" * 50000, "ab:" * 16000, "x:" * 25000):
            start = time.monotonic()
            Cleaner([])(text)
            self.assertLess(time.monotonic() - start, 2)

    def test_words_and_asset_ids_in_a_serial_column_remove_nothing(self):
        clean = Cleaner(["VV-SW-0", "vv-cam-012", "floor 1", "ABC1234", "AB 1234 56"])
        for text in ("VV-SW-001", "VV-CAM-012", "Block A floor 1"):
            self.assertEqual(clean(text), text)
        for text in ("SNABC1234", "sw-abc1234-x", "Unit AB 1234 56"):
            self.assertNotRegex(clean(text), r"(?i)abc1234|AB 1234")


class Counting(Case):
    def test_replaced_switch_left_out(self):
        self.run_build(switches=[switch(), switch(6, ip="", ips=[], status="down", id="OLDSER1", clock=None)])
        self.assertEqual(len(self.of("Switch")), 1)

    def test_shared_camera_counted_once(self):
        shared = cctv_device(tab="Common", institute="Common", campus="SAV")
        self.run_build(cctv=[shared, cctv_device()], rules={"sharedTabs": ["Common"]})
        got = self.one(type="IP Camera")
        self.assertEqual((got["location"], got["campus"]), ("Entity A", "Vidyavihar"))  # its own entity, not the shared tab

    def test_cameras_on_recorder_ports_are_told_apart(self):
        """Every recorder gives its own ports the same addresses, so the address alone says nothing."""
        def port(tab, n=65):
            return cctv_device(ip=f"10.1.1.{n}", name=f"Port {n}", tab=tab, institute=tab, status="unknown", behindNvr=True, key=f"10.1.1.{n}@{tab}")
        ports = [port("Entity A"), port("Entity A", 66), port("Entity B")]
        listed = row(id="VV-CAM-900", category=TV, type="IP Camera", ip="10.1.1.65")
        self.run_build([row(), listed], cctv=[cctv_device(), *ports])
        found = [a for a in self.of("IP Camera") if a["reason"] != "Not found by netmon"]
        self.assertEqual(sorted((a["name"], a["location"]) for a in found if a["id"] != "VV-CAM-900"),
                         [("Example camera 20", "Entity A"), ("Port 65", "Entity A"), ("Port 65", "Entity B"), ("Port 66", "Entity A")])
        ids = {a["id"] for a in found}
        self.run_build(cctv=[cctv_device(), *reversed(ports)], state=self.state)
        self.assertEqual({a["id"] for a in self.of("IP Camera")}, ids - {"VV-CAM-900"})  # they keep their IDs

    def test_access(self):
        for status, want in (("ok", "Accessible"), ("failed", "Not accessible"), ("no-ssh", "Not accessible"),
                             ("unreachable", "Not accessible"), ("warning", "Not accessible"), ("down", "Not accessible")):
            self.run_build(switches=[switch(status=status)])
            self.assertEqual(self.one(type="Switch")["access"], want, status)
        for status, want in (("up", "Accessible"), ("warning", "Accessible"), ("down", "Not accessible"),
                             ("unmonitored", "Access pending"), ("unknown", "Access pending")):
            self.run_build(cctv=[cctv_device(status=status)])
            self.assertEqual(self.one(type="IP Camera")["access"], want, status)
        for status, want in (("ok", "Accessible"), ("partial", "Accessible"), ("unreachable", "Not accessible"),
                             ("login-refused", "Not accessible"), ("paused", "Not accessible"), ("ping-down", "Not accessible"),
                             ("stopped", "Not accessible"), ("stale", "Access pending"), ("not-checked", "Access pending"),
                             ("no-password", "Access pending")):
            self.run_build(cctv=[cctv_device("nvr", recordingCheck={"status": status})])
            self.assertEqual(self.one(type="NVR")["access"], want, status)
        self.run_build(cctv=[cctv_device("nvr")])  # the recording check is off
        self.assertEqual(self.one(type="NVR")["access"], "Access pending")
        for status, want in (("Up 3d:2h", "Accessible"), ("Down", "Not accessible"), ("Not in WLC", "Access pending"), ("", "Access pending")):
            self.run_build(aps=[ap(status=status)])
            self.assertEqual(self.one(type="Wi-Fi Access Point")["access"], want, status)


class Ids(Case):
    def ids(self):
        return {a["name"]: a["id"] for a in self.assets if a["type"] == "Switch"}

    def test_ids_are_stable(self):
        self.run_build(switches=[switch(5), switch(6)])
        first = self.ids()
        self.run_build(switches=[switch(4), switch(6), switch(5)], state=self.state)
        self.assertEqual(self.ids(), {**first, "example-sw-4": "VV-SW-003"})

    def test_removed_device_number_is_not_reused(self):
        self.run_build(switches=[switch(5), switch(6)])
        self.run_build(switches=[switch(5)], state=self.state)
        self.run_build(switches=[switch(5), switch(7)], state=self.state)
        self.assertEqual(self.ids()["example-sw-7"], "VV-SW-003")
        self.run_build(switches=[switch(5), switch(6)], state=self.state)
        self.assertEqual(self.ids()["example-sw-6"], "VV-SW-002")

    def test_first_serial_keeps_the_id(self):
        self.run_build(switches=[switch(4), switch(5)])
        before = self.ids()["example-sw-5"]
        self.run_build(switches=[switch(4), switch(5, serial="SER12345", status="failed", clock=None)], state=self.state)
        self.assertEqual(self.ids()["example-sw-5"], before)
        self.assertEqual(self.one(name="example-sw-5")["ntpStatus"], "Compliant")  # its check moved too
        self.assertEqual(self.state["ids"]["sw:SER12345"], before)
        self.assertNotIn("sw:ip:192.0.2.5", self.state["ids"])

    def test_a_stack_known_by_another_member_keeps_the_id(self):
        self.run_build(switches=[switch(4, serial="SER00001"), switch(5, serial="SER00002")])
        before = self.ids()
        self.run_build(switches=[switch(4, serial="SER00001"), switch(5, id="SER00009", serial="SER00009", serials=["SER00009", "SER00002"])],
                       state=self.state)
        self.assertEqual(self.ids(), before)

    def test_an_access_points_first_serial_keeps_the_id(self):
        self.run_build(aps=[ap(1, serial="")])
        self.run_build(aps=[ap(1), ap(2)], state=self.state)
        self.assertEqual({a["name"]: a["id"] for a in self.of("Wi-Fi Access Point")},
                         {"example-ap-1": "VV-AP-001", "example-ap-2": "VV-AP-002"})

    def test_an_access_point_that_leaves_the_controllers_list_keeps_its_id(self):
        self.run_build(aps=[ap(1)])
        self.run_build(aps=[ap(1, serial="", status="Not in WLC"), ap(2)], state=self.state)
        self.assertEqual({a["name"]: a["id"] for a in self.of("Wi-Fi Access Point")},
                         {"example-ap-1": "VV-AP-001", "example-ap-2": "VV-AP-002"})
        self.run_build(aps=[ap(1)], state=self.state)
        self.assertEqual(self.one(type="Wi-Fi Access Point")["id"], "VV-AP-001")

    def test_an_id_once_typed_in_the_register_is_not_given_to_another_device(self):
        self.run_build([switch_row(id="VV-SW-002")], [switch(5), switch(6)])
        self.run_build(switches=[switch(4), switch(5), switch(6)], state=self.state)
        self.assertEqual(self.ids(), {"example-sw-6": "VV-SW-001", "example-sw-4": "VV-SW-003", "example-sw-5": "VV-SW-004"})

    def test_a_live_device_never_loses_its_id_to_another(self):
        one, two = switch(4, serial="SER00001"), switch(5, serial="SER00002")
        self.run_build(switches=[one, two])
        before = self.ids()
        both = ["SER00009", "SER00001"]  # a new key that lists a serial of a switch that is still there
        self.run_build(switches=[switch(6, id="SER00009", serial="SER00009", serials=both), one, two], state=self.state)
        self.assertEqual(self.ids(), {**before, "example-sw-6": "VV-SW-003"})

    def test_an_old_key_never_replaces_the_id_a_device_has(self):
        state = {"ids": {"sw:ip:192.0.2.5": "VV-SW-001", "sw:SER12345": "VV-SW-002"}, "next": {"VV-SW": 3}, "checks": {}}
        self.run_build(switches=[switch(5, serial="SER12345")], state=state)
        self.assertEqual(self.one(type="Switch")["id"], "VV-SW-002")

    def test_id_skips_numbers_typed_in_the_register(self):
        self.run_build([switch_row(id="vv-sw-1", ip="192.0.2.77")])
        self.assertEqual(self.one(name="example-sw-5")["id"], "VV-SW-002")

    def test_more_digits_after_999(self):
        self.run_build(state={"ids": {}, "next": {"VV-SW": 1000}, "checks": {}})
        self.assertEqual(self.one(type="Switch")["id"], "VV-SW-1000")

    def test_a_lost_counter_gives_no_number_twice(self):
        self.run_build(switches=[switch(5), switch(6)])
        self.run_build(switches=[switch(4), switch(6)], state={"ids": self.state["ids"]})
        self.assertEqual(self.ids(), {"example-sw-4": "VV-SW-003", "example-sw-6": "VV-SW-002"})

    def test_a_replacement_recorder_at_the_same_address_keeps_the_id(self):
        self.run_build(cctv=[recorder(30, serial="NVRSER001")])
        self.run_build(cctv=[recorder(29), recorder(30, serial="NVRSER002", name="New recorder")], state=self.state)
        self.assertEqual(self.one(name="New recorder")["id"], "VV-NVR-001")

    def test_two_assets_with_one_id_are_reported(self):
        self.run_build()
        self.run_build([row(id="VV-SW-001")], state=self.state)
        self.assertRegex(self.logged, "WARNING.*1 asset ID")

    def test_lost_state_is_reported(self):
        self.run_build()
        self.assertRegex(self.logged, "WARNING.*no saved IDs")
        self.run_build(state=self.state)
        self.assertNotIn("no saved IDs", self.logged)

    def test_the_given_state_is_not_changed(self):
        self.run_build(switches=[switch(5)])
        given = self.state
        before = copy.deepcopy(given)
        self.run_build(switches=[switch(5, serial="SER12345"), switch(6)], state=given, now=NOW + timedelta(days=3))
        self.assertEqual(given, before)


class Checks(Case):
    def test_missed_read_keeps_the_last_good_check(self):
        self.run_build(switches=[switch(age_h=5)])
        self.run_build(switches=[switch(status="failed", clock=None)], state=self.state)
        got = self.one(type="Switch")
        self.assertEqual((got["ntpStatus"], got["access"], got["lastChecked"]), ("Compliant", "Not accessible", ago(5)))

    def test_the_check_moves_with_the_first_serial_also_when_the_register_gives_the_id(self):
        self.run_build([switch_row()], [switch(age_h=5)])
        self.run_build([switch_row()], [switch(serial="SER12345", status="failed", clock=None)], state=self.state)
        self.assertEqual(self.one(type="Switch")["ntpStatus"], "Compliant")

    def test_another_switch_at_the_address_does_not_inherit_the_check(self):
        self.run_build(switches=[switch(age_h=5)])
        self.run_build(switches=[switch(serial="SER12345", hostname="replacement-sw", clock=None)], state=self.state)
        got = self.one(name="replacement-sw")
        self.assertEqual((got["id"], got["ntpStatus"]), ("VV-SW-001", "Cannot verify"))

    def test_old_checks_are_dropped_but_not_ids(self):
        self.run_build(switches=[switch(age_h=47)])
        self.run_build(switches=[switch(status="failed", clock=None)], state=self.state, now=NOW + timedelta(hours=2))
        got = self.one(type="Switch")
        self.assertEqual((got["ntpStatus"], got["reason"], got["lastChecked"]), ("Cannot verify", "No good check in 48 hours", ""))
        self.assertEqual(self.state["checks"], {})
        self.assertEqual(self.state["ids"]["sw:ip:192.0.2.5"], "VV-SW-001")

    def test_a_newly_approved_server_applies_to_the_stored_check(self):
        other = [{"host": "192.0.2.9", "status": "in use", "default": False}]
        clock = dict(switch()["clock"], servers=other)
        self.run_build(switches=[switch(clock=clock)])
        self.assertEqual(self.one(type="Switch")["ntpStatus"], "NTP pending")
        assets, _, _ = build([HEAD, row()], [PENDING_HEAD], {"devices": [switch(status="failed", clock=None)], "aps": []},
                             {"devices": [cctv_device()]}, self.state, {"192.0.2.9"}, NOW)
        self.assertEqual([a["ntpStatus"] for a in assets if a["type"] == "Switch"], ["Compliant"])


class Privacy(Case):
    SERIAL, MAC = "SER12345", "02:ab:cd:00:00:01"

    def test_addresses_never_leave(self):
        dirty = f"192.0.2.5 {self.SERIAL} {self.MAC} 02ab.cd00.0001 02abcd000001 198.51.100.7/24 10-1-2-3 2001:db8::5"
        fields = ("id", "name", "category", "type", "campus", "location", "division", "ip", "status", "ntp", "sync",
                  "remarks", "exception")
        rows = [row(**{f: "Example " + dirty for f in fields}), row(**{**{f: dirty for f in fields}, "ntp": "No"}),
                switch_row(**{f: "Vidyavihar Switch " + dirty for f in fields if f not in ("type", "ip")})]
        words = dict(hostname=f"sw {dirty}", institute=dirty)
        self.run_build(rows, [switch(serial=self.SERIAL, mac=self.MAC, **words), switch(6, hostname="192.0.2.6")],
                       [ap(name=self.MAC, serial="APSER0001", mac=self.MAC, institute=dirty)],
                       [cctv_device(name="192.0.2.20", institute=dirty, tab=dirty, serial="CAM-SER/77"),
                        recorder(name=f"Gate cam-ser/77 {dirty}")],
                       pending=[[f"AV {dirty}"] * 6])
        cells = [str(v) for a in [*self.assets, *self.pending] for k, v in a.items() if k != "lastChecked"]
        for cell in cells:
            self.assertNotRegex(cell, r"\d+\.\d+\.\d+\.\d+|10-1-2-3|2001:db8")
            for secret in (self.SERIAL, self.MAC, "02ab.cd00.0001", "02abcd000001", "cam-ser/77", "APSER0001"):
                self.assertNotIn(secret.lower(), cell.lower())
        self.assertEqual(self.one(id="VV-SW-001")["name"], "VV-SW-001")  # its name was only an address
        self.assertEqual(self.one(id="VV-AP-001")["name"], "VV-AP-001")
        self.assertEqual(self.one(id="VV-NVR-001")["name"], "Gate")

    def test_other_ways_to_write_an_address(self):
        for text in ("192.0.2.x", "192.0.2.*", "192 0 2 5", "192,0,2,5", "192_0_2_5", "02 ab cd 00 00 01", "2:ab:cd:0:0:1", "fe80::1"):
            self.run_build([row(name=f"Example {text}")])
            self.assertEqual(self.one(id="VV-VM-001")["name"], "Example", text)

    def test_a_mac_of_digits_only_is_known_in_every_form(self):
        for text in ("020000000001", "0200-0000-0001", "0200.0000.0001", "02-00-00-00-00-01"):
            self.run_build([row(name=f"Example {text}")], aps=[ap(1)])
            self.assertEqual(self.one(id="VV-VM-001")["name"], "Example", text)

    def test_an_address_that_starts_like_a_time_servers_leaves_nothing(self):
        self.run_build(switches=[switch(15, hostname="192.0.2.15")], cctv=[cctv_device(n=19, name="192.0.2.19")])
        self.assertEqual({a["name"] for a in self.assets if a["type"] != "Virtual server"}, {"VV-SW-001", "VV-CAM-001"})

    def test_a_very_long_cell_does_not_hold_up_the_job(self):
        import time
        start = time.monotonic()
        self.run_build([row(name="1" * 50_000)])
        self.assertLess(time.monotonic() - start, 5)

    def test_a_time_server_name_never_leaves(self):
        clock = dict(switch()["clock"], servers=[{"host": "ntp7.example.org", "status": "up", "default": False}])
        self.run_build([row(ntp="No", exception="Follows NTP7.example.org only")], [switch(clock=clock)])
        self.assertEqual(self.one(id="VV-VM-001")["reason"], "Follows only")

    def test_ordinary_text_stays_as_typed(self):
        for text in ("Block A (floor 2)", "Room 10.2", "Rack 1-2-3", "R&D - Lab", "=1+1", "Version 2.4.1", "10:30 shift", "2024-0001-0002",
                     "9820-1234-5678", "Racks 1-2-3-4", "Racks 1 2 3 4", "Lab a::b", "10:30:45", "98 20 12 34 56 78"):
            self.run_build([row(name=text)])
            self.assertEqual(self.one(id="VV-VM-001")["name"], text)

    def test_what_an_address_leaves_behind_is_tidied(self):
        self.run_build([row(name="Main switch (192.0.2.5)", location="192.0.2.5 - Block A")])
        got = self.one(id="VV-VM-001")
        self.assertEqual((got["name"], got["location"]), ("Main switch", "Block A"))

    def test_the_log_has_no_asset_text(self):
        self.run_build([switch_row(), row(ip="192.0.2.5", id="VV-CAM-001")])
        for text in ("192.0.2", "example-sw", "Library", "VV-CAM"):
            self.assertNotIn(text, self.logged)


class Errors(Case):
    GOOD = dict(register=[HEAD, row()], pending=[PENDING_HEAD], latest={"devices": [switch()], "aps": []},
                cctv={"devices": [cctv_device()]}, state={"ids": {}})

    def test_errors(self):
        no_col = lambda head, name: [[c for c in head if c != name]]
        replaced = switch(ip="", ips=[], status="down")
        old_ap = {"ids": {"ap:APSER0001": "VV-AP-001"}, "next": {}, "checks": {}}
        for code, change in (
            ("register-empty", {"register": []}), ("register-empty", {"register": [HEAD]}),
            ("register-empty", {"register": [HEAD, ["", " "]]}),
            ("register-columns", {"register": [*no_col(HEAD, "Exception Reason"), row()]}),
            ("pending-columns", {"pending": []}), ("pending-columns", {"pending": no_col(PENDING_HEAD, "Due date")}),
            ("no-switches", {"latest": {}}), ("no-switches", {"latest": None}), ("no-switches", {"latest": {"devices": [replaced]}}),
            ("no-cctv", {"cctv": {}}), ("no-cctv", {"cctv": None}), ("no-cctv", {"cctv": {"devices": []}}),
            ("no-cctv", {"cctv": {"devices": [cctv_device(), cctv_device(campus=None, n=21)]}}),
            ("no-access-points", {"state": old_ap}),
            ("wlc-failed", {"latest": {"devices": [switch()], "aps": [ap()], "findings": [{"type": "wlc-failed"}]}}),
        ):
            with self.subTest(code=code, change=change), self.assertRaises(InventoryError) as got:
                args = {**self.GOOD, **change}
                build(args["register"], args["pending"], args["latest"], args["cctv"], args["state"], APPROVED, NOW)
            self.assertEqual(got.exception.code, code)

    def test_an_entity_that_lost_its_devices_is_not_zero_devices(self):
        two = [cctv_device(), cctv_device(n=21, tab="Entity B")]
        both = {"emailConfig": {"monitor": ["Entity A", "Entity B"]}, "rules": {"sheetTabs": ["Entity A", "Entity B"]}}
        self.run_build(cctv=two, **both)
        seen = self.state
        renamed = {**both, "rules": {"sheetTabs": ["Entity A"]}}  # still Monitor = Yes, but its tab is gone
        for still in (both, renamed):
            with self.assertRaises(InventoryError) as got:
                self.run_build(cctv=two[:1], state=seen, **still)
            self.assertEqual(got.exception.code, "cctv-entity-missing")
        self.run_build(cctv=two[:1], state=seen, emailConfig={"monitor": ["Entity A"]}, rules={"sheetTabs": ["Entity A"]})
        self.assertEqual(len(self.of("IP Camera")), 1)  # taken off the list on purpose
        self.run_build(cctv=two[:1], **both)  # a new entity whose list is still empty
        self.assertEqual(len(self.of("IP Camera")), 1)

    def test_no_access_points_is_fine_when_there_never_were_any(self):
        self.run_build()
        self.assertEqual(self.of("Wi-Fi Access Point"), [])


if __name__ == "__main__":
    unittest.main()
