import unittest

from netmon import parse
from tests import fixtures as fx

try:
    from ntc_templates.parse import parse_output
except ImportError:  # parsers that rely on TextFSM need the collector requirements installed
    parse_output = None


class Helpers(unittest.TestCase):
    def test_short_interface_names_join_across_sources(self):
        cases = {"GigabitEthernet1/0/1": "Gi1/0/1", "gi1/0/1": "Gi1/0/1", "GE1/0/5": "Gi1/0/5",
                 "TenGigabitEthernet1/1/4": "Te1/1/4", "te1/0/1": "Te1/0/1", "XG1/0/2": "Te1/0/2",
                 "Ethernet1/10": "Eth1/10", "Eth1/10": "Eth1/10", "TwentyFiveGigE1/0/1": "Twe1/0/1",
                 "Port-channel10": "Po10", "FastEthernet0/1": "Fa0/1", "mgmt0": "mgmt0", "Port 1": "Port 1"}
        for raw, want in cases.items():
            self.assertEqual(parse.short_if(raw), want, raw)

    def test_mac_and_names(self):
        self.assertEqual(parse.norm_mac("00AA.BBCC.DD01"), "00:aa:bb:cc:dd:01")
        self.assertEqual(parse.norm_mac("00-aa-bb-cc-dd-01"), "00:aa:bb:cc:dd:01")
        self.assertEqual(parse.norm_mac("not a mac"), "")
        self.assertEqual(parse.base_name("core-n9k-01(FDO12345ABC)"), "core-n9k-01")
        self.assertEqual(parse.base_name("DSW-Test-01.example.local"), "dsw-test-01")

    def test_platform_classification(self):
        self.assertEqual(parse.classify_show_version("Cisco Nexus Operating System (NX-OS) Software"), "cisco_nxos")
        self.assertEqual(parse.classify_show_version(fx.IOS_VERSION), "cisco_ios")
        self.assertEqual(parse.classify_show_version("Active-image: flash://system/images/image.bin\n  Version: 3.2.1.1"), "cisco_s300")
        self.assertEqual(parse.classify_show_version("garbage"), "")


class CustomParsers(unittest.TestCase):
    def test_cdp_detail_text_ios_and_sx(self):
        ios = parse.cdp_detail_text(fx.IOS_CDP_DETAIL)
        self.assertEqual(len(ios), 2)
        self.assertEqual(ios[0]["name"], "dsw-test-01.example.local")
        self.assertEqual((ios[0]["localPort"], ios[0]["remotePort"], ios[0]["ip"]), ("Te1/0/1", "Te1/1/4", "10.0.1.1"))
        self.assertIn("Switch", ios[0]["caps"])
        self.assertIn("Phone", ios[1]["caps"])
        sx = parse.cdp_detail_text(fx.SX_CDP_DETAIL)
        self.assertEqual(len(sx), 1)
        self.assertEqual((sx[0]["name"], sx[0]["ip"], sx[0]["localPort"], sx[0]["remotePort"]),
                         ("asw-test-02", "10.0.1.2", "Gi1/0/1", "Gi1/0/28"))

    def test_error_counters_use_receive_errors_and_skip_dashes(self):
        self.assertEqual(parse.error_counters(fx.IOS_COUNTERS_ERRORS), {"Gi1/0/1": 0, "Gi1/0/2": 150, "Te1/1/1": 0})
        self.assertEqual(parse.error_counters(fx.NXOS_COUNTERS_ERRORS), {"Eth1/1": 7})

    def test_poe_totals_three_formats(self):
        self.assertEqual(parse.poe_totals(fx.IOS_POE), (1480.0, 645.8))
        self.assertEqual(parse.poe_totals(fx.SX_POE_TABLE), (375.0, 300.0))
        self.assertEqual(parse.poe_totals(fx.SG300_POE_KV), (180.0, 10.0))
        self.assertIsNone(parse.poe_totals("% Invalid input detected"))

    def test_poe_ports_sx(self):
        rows = parse.poe_ports_sx(fx.SX_POE_TABLE)
        self.assertEqual([(r["port"], r["oper"], r["powerW"], r["class"]) for r in rows],
                         [("Gi1/0/1", "on", 12.4, "4"), ("Gi1/0/2", "off", 0.0, "0")])

    def test_cpu(self):
        self.assertEqual(parse.cpu_percent("CPU utilization for five seconds: 9%/1%; one minute: 7%; five minutes: 6%"), 7)
        self.assertEqual(parse.cpu_percent("five seconds: 12%; one minute: 85%; five minutes: 40%"), 85)
        self.assertEqual(parse.cpu_percent("CPU states  :   3.06% user,   2.80% kernel,   94.14% idle"), 6)
        self.assertIsNone(parse.cpu_percent(""))

    def test_aruba_tables(self):
        clients = parse.ap_clients(parse.fixed_table(fx.ARUBA_AP_ACTIVE))
        self.assertEqual(clients, {"ap-lib-01": 12, "ap-lib-02": 4})
        self.assertEqual(parse.ap_clients(parse.fixed_table(fx.ARUBA_AP_ACTIVE_RADIO)), {"ap-hall-01": 9})
        lldp = parse.ap_lldp(parse.fixed_table(fx.ARUBA_AP_LLDP))
        self.assertEqual(lldp, {"ap-lib-01": {"switch": "asw-test-02", "switchIp": "10.0.1.2", "port": "Gi1/0/1"},
                                "ap-hall-07": {"switch": "asw-test-03-SG300", "switchIp": "", "port": "Gi22"}},
                         "switch comes from 'Chassis Name/ID', never the 'Neighbor' index; 'Not received' is blank")

    def test_sx_cdp_real_format_gives_ips(self):
        """Regression (live SG/CBS captures): 65 switch neighbours had no IP because SG/CBS print
        'Addresses: / IP x' and 'Primary Management Address: IP x,' rather than 'IP address: x'."""
        rows = {n["localPort"]: n for n in parse.cdp_detail_text(fx.SX_CDP_DETAIL_REAL)}
        self.assertEqual((rows["Gi21"]["name"], rows["Gi21"]["ip"], rows["Gi21"]["chassis"]),
                         ("switch000001", "10.0.19.85", "00:7e:95:00:00:01"), "SysName used when Device-ID is a MAC")
        self.assertEqual((rows["Gi23"]["ip"], rows["Gi23"]["remotePort"]), ("10.0.19.5", "Gi1/0/10"))

    def test_sx_lldp_summary_wraps_and_capabilities(self):
        from netmon import build
        rows = {n["localPort"]: n for n in parse.lldp_summary_sx(fx.SX_LLDP_SUMMARY_REAL)}
        self.assertEqual(sorted(rows), ["Gi16", "Gi21", "Gi24", "Gi25", "Gi27"], "a wrapped '-…' line must not end the table")
        self.assertEqual(rows["Gi25"]["name"], "asw-test-2ND-CLS1-AS02-SG350")
        self.assertEqual(rows["Gi24"]["name"], "LAB_2ndFloor_StaffRoom")
        self.assertEqual(rows["Gi16"]["remotePort"], "d8:cb:8a:00:12:10")
        self.assertEqual({p: build.neighbor_kind(n) for p, n in rows.items()},
                         {"Gi16": "other", "Gi21": "switch", "Gi24": "ap", "Gi25": "switch", "Gi27": "switch"})

    def test_sx_identity_both_firmware_families(self):
        sg = parse.version_sx([], [], [], fx.SG300_VERSION, fx.CBS_SYSTEM, fx.SG300_SYSTEM_ID)
        self.assertEqual((sg["version"], sg["serial"]), ("1.4.11.5", "DNITEST0001"))
        cbs = parse.version_sx([], [], [], fx.CBS_VERSION, fx.CBS_SYSTEM, fx.CBS_SYSTEM_ID)
        self.assertEqual((cbs["hostname"], cbs["model"], cbs["version"], cbs["serial"], cbs["mac"], cbs["uptime"]),
                         ("asw-test-cbs", "CBS350-24FP-4G", "3.2.1.1", "FOCTEST0002", "40:14:82:00:00:78", "86,05:32:10"))

    def test_sx_unit_serials(self):
        stack = parse.version_sx([], [], [], fx.CBS_VERSION, fx.CBS_SYSTEM, fx.SX_SYSTEM_ID_STACK)
        self.assertEqual(stack["serial"], "FOC0000SX01")
        self.assertEqual(stack["serials"], ["FOC0000SX01", "FOC0000SX02"])
        self.assertEqual(parse.version_sx([], [], [], fx.CBS_VERSION, fx.CBS_SYSTEM, fx.CBS_SYSTEM_ID)["serials"], ["FOCTEST0002"])
        self.assertEqual(parse.version_sx([], [], [], fx.SG300_VERSION, fx.CBS_SYSTEM, fx.SG300_SYSTEM_ID)["serials"], ["DNITEST0001"])
        self.assertEqual(parse.version_sx([], [], [], "", "", "")["serials"], [])

    def test_c1300_model_is_not_catalyst(self):
        """Regression (live, 2026-11-06): C1300 descriptions start with 'Catalyst', so every C1300
        showed model 'Catalyst'. The per-unit Type table wins; otherwise skip the family word."""
        desc_only = "System Description:      Catalyst 1300-48P-4X 48-Port Gigabit PoE+ Managed Switch\n"
        self.assertEqual(parse.version_sx([], [], [], "", desc_only, "")["model"], "C1300-48P-4X")
        with_unit = desc_only + "\nUnit          Type          \n---- ---------------------- \n 1        C1300-48P-4X  \n"
        self.assertEqual(parse.version_sx([], [], [], "", with_unit, "")["model"], "C1300-48P-4X")
        self.assertEqual(parse.sx_model_from_description("SG300-28 28-Port Gigabit Managed Switch"), "SG300-28")
        self.assertEqual(parse.sx_model_from_description(""), "")

    def test_sx_lldp_port_detail_both_layouts(self):
        a = parse.lldp_port_detail_sx(fx.SX_LLDP_PORT_SIMPLE)
        self.assertEqual((a["ip"], a["caps"], a["name"]), ("10.0.28.21", "Bridge, Router", "asw-test-hpc-01"))
        b = parse.lldp_port_detail_sx(fx.SX_LLDP_PORT_BLOCK)
        self.assertEqual((b["ip"], b["caps"]), ("10.0.28.22", "B, R"), "IPv6 and ifIndex lines are skipped")
        self.assertEqual(parse.lldp_port_detail_sx("% No neighbors found")["ip"], "")

    def test_lookup_fills_ips_for_lldp_only_switches_and_stays_read_only(self):
        """Regression (live): 68 switches were seen only in SG/CBS LLDP summaries, which carry no IP."""
        from netmon import devices
        rec = {"warnings": [], "neighbors": parse.merge_neighbors([], parse.lldp_summary_sx(fx.SX_LLDP_SUMMARY_REAL))}
        bad = parse._nbr("gi1; reload", "evil", "", "gi1", caps="B")  # device-supplied text must never become a command
        bad["via"] = ["lldp"]
        rec["neighbors"].append(bad)
        sent, raw = [], {}

        class Conn:
            def send_command(self, cmd, read_timeout=None):
                sent.append(cmd)
                return fx.SX_LLDP_PORT_SIMPLE if cmd.endswith("gi21") else fx.SX_LLDP_PORT_BLOCK

        devices.lldp_details_sx(Conn(), rec, 10, raw)
        self.assertEqual(sent, ["show lldp neighbors gi21", "show lldp neighbors gi25", "show lldp neighbors gi27"],
                         "switches only: not the AP (W), the 'O' device, or a malformed port")
        ips = {n["localPort"]: n["ip"] for n in rec["neighbors"]}
        self.assertEqual((ips["Gi21"], ips["Gi25"], ips["Gi24"]), ("10.0.28.21", "10.0.28.22", ""))
        self.assertEqual(sorted(raw), sorted(sent), "capture keeps the raw per-port output")
        self.assertTrue(all(c.startswith("show lldp neighbors ") for c in sent))

    def test_sg500x_per_unit_tables_and_prompt_hostname(self):
        """Regression (live SG500X distributions): name, model and version came out empty."""
        ident = parse.version_sx([], [], [], fx.SG500X_VERSION, fx.SG500X_SYSTEM, fx.CBS_SYSTEM_ID)
        self.assertEqual((ident["model"], ident["version"], ident["uptime"], ident["serial"]),
                         ("SG500X-24", "1.4.11.2", "05,20:52:32", "FOCTEST0002"))
        self.assertEqual(ident["hostname"], "")
        from unittest import mock
        from netmon import config, devices
        cfg = config.validate({"collector": {"switch_username": "u"}, "subnets": [{"cidr": "10.0.0.0/24"}]})
        conn = mock.Mock(base_prompt="dsw-test-sg500x")
        texts = {"show version": fx.SG500X_VERSION, "show system": fx.SG500X_SYSTEM}
        conn.send_command.side_effect = lambda cmd, **kw: texts.get(cmd, "")
        with mock.patch.object(devices, "_connect", return_value=conn):
            rec = devices.collect("10.0.0.9", "cisco_s300", "u", "p", cfg)
        self.assertEqual((rec["hostname"], rec["model"]), ("dsw-test-sg500x", "SG500X-24"), "hostname from the CLI prompt")

    def test_mac_fallback_only_when_the_usual_commands_give_none(self):
        """Seen live: an SG500X stack has no MAC in 'show system', a Nexus 3548 rejects 'show vdc'."""
        from unittest import mock
        from netmon import config, devices
        cfg = config.validate({"collector": {"switch_username": "u"}, "subnets": [{"cidr": "10.0.0.0/24"}]})
        stack = ("Unit Model Name     MAC Address       Software  Master   Status\n"
                 "---- -------------- ----------------- --------- -------- ------\n"
                 "1    SG500X-24      00:aa:bb:00:00:11 1.4.11.2  Enabled  master\n")
        sprom = "Chassis specific block:\n MAC Addresses   : 00-aa-bb-00-00-01\n"

        def run(platform, texts):
            conn = mock.Mock(base_prompt="sw-test")
            conn.send_command.side_effect = lambda cmd, **kw: texts.get(cmd, "")
            with mock.patch.object(devices, "_connect", return_value=conn):
                rec = devices.collect("10.0.0.9", platform, "u", "p", cfg)
            return rec, [c[0][0] for c in conn.send_command.call_args_list], {c["command"]: c for c in rec["commands"]}
        rec, sent, log = run("cisco_s300", {"show version": fx.SG500X_VERSION, "show system": fx.SG500X_SYSTEM,
                                            "show stack": stack})
        self.assertEqual(rec["mac"], "00:aa:bb:00:00:11")
        self.assertEqual((log["show stack"]["purpose"], log["show stack"]["result"]), ("mac", "ok"))
        self.assertIn("show stack", sent)
        rec, sent, log = run("cisco_nxos", {"show vdc": "% Incomplete command at '^' marker.", "show sprom backplane": sprom})
        self.assertEqual(rec["mac"], "00:aa:bb:00:00:01")
        self.assertEqual(log["show vdc"]["result"], "rejected")
        # A switch whose usual commands give the MAC gets no extra command.
        vdc = ("vdc_id  vdc_name   state   mac                 type        lc\n"
               "------  --------   -----   ----------          ---------   ------\n"
               "1       sw-test    active  00:aa:bb:00:00:02   Ethernet    m1 f1\n")
        rec, sent, _ = run("cisco_nxos", {"show vdc": vdc})
        self.assertEqual(rec["mac"], "00:aa:bb:00:00:02")
        self.assertNotIn("show sprom backplane", sent)

    def test_show_system_is_asked_again_after_a_timeout(self):
        """Seen live: 'show system' on a CBS350 and a C1300 timed out once, which blanked model and MAC."""
        from unittest import mock
        from netmon import config, devices
        cfg = config.validate({"collector": {"switch_username": "u"}, "subnets": [{"cidr": "10.0.0.0/24"}]})
        system = ("System Description:      CBS350-24P-4G 24-Port Gigabit PoE Managed Switch\n"
                  "System Name:             sw-test\n"
                  "System MAC Address:      00:aa:bb:00:00:21\n")

        def run(platform, fails, texts):
            asked = []

            def answer(cmd, **kw):
                asked.append(cmd)
                if cmd in fails and asked.count(cmd) <= fails[cmd]:
                    raise TimeoutError("read timed out")
                return texts.get(cmd, "")
            conn = mock.Mock(base_prompt="sw-test")
            conn.send_command.side_effect = answer
            with mock.patch.object(devices, "_connect", return_value=conn):
                rec = devices.collect("10.0.0.9", platform, "u", "p", cfg)
            return rec, asked, [(c["command"], c["result"]) for c in rec["commands"]]
        # One timeout: asked again, model and MAC read, no warning left behind.
        rec, asked, log = run("cisco_s300", {"show system": 1}, {"show system": system})
        self.assertEqual(asked.count("show system"), 2)
        self.assertEqual((rec["model"], rec["mac"]), ("CBS350-24P-4G", "00:aa:bb:00:00:21"))
        self.assertIn(("show system", "failed"), log)
        self.assertIn(("show system", "ok"), log)
        self.assertNotIn("show system: SSH timed out", rec["warnings"])
        # Two timeouts: asked only twice, then logged as failed with the usual warning.
        rec, asked, log = run("cisco_s300", {"show system": 2}, {})
        self.assertEqual(asked.count("show system"), 2)
        self.assertIn("show system: SSH timed out", rec["warnings"])
        # Other commands are not asked again.
        rec, asked, _ = run("cisco_s300", {"show cpu utilization": 1}, {"show system": system})
        self.assertEqual(asked.count("show cpu utilization"), 1)

    def test_collect_logs_every_command_and_how_it_was_read(self):
        """The dashboard lists the commands sent to each switch so the team can see which to change."""
        from unittest import mock
        from netmon import config, devices
        cfg = config.validate({"collector": {"switch_username": "u"}, "subnets": [{"cidr": "10.0.0.0/24"}]})
        conn = mock.Mock(base_prompt="asw-test")

        def answer(cmd, **kw):
            if cmd == "show cpu utilization":
                raise TimeoutError("read timed out")
            if cmd == "show power inline":
                return "                                     ^\n% Invalid input detected at '^' marker."
            return {"show version": fx.SG500X_VERSION, "show system": fx.SG500X_SYSTEM}.get(cmd, "")
        conn.send_command.side_effect = answer
        with mock.patch.object(devices, "_connect", return_value=conn):
            rec = devices.collect("10.0.0.9", "cisco_s300", "u", "p", cfg)
        log = {c["command"]: c for c in rec["commands"]}
        self.assertEqual([c["command"] for c in rec["commands"]][:2], devices.SESSION_SETUP["cisco_s300"])
        self.assertEqual(log["terminal datadump"]["result"], "setup")
        sent = [c[0][0] for c in conn.send_command.call_args_list]
        self.assertEqual([c for c in log if c.startswith("show ")], sent, "every command sent is listed, in order")
        self.assertEqual(log["show cpu utilization"]["result"], "failed")
        self.assertEqual(log["show power inline"]["result"], "rejected")
        self.assertIn("Invalid input", log["show power inline"]["detail"])
        self.assertEqual(log["show version"]["result"], "ok")
        self.assertGreater(log["show version"]["lines"], 3)
        self.assertTrue(all(c["purpose"] for c in rec["commands"]))

    def test_cbs_poe_table(self):
        self.assertEqual(parse.poe_totals(fx.CBS_POE), (370.0, 183.0))
        ports = {p["port"]: (p["oper"], p["powerW"], p["class"]) for p in parse.poe_ports_sx(fx.CBS_POE)}
        self.assertEqual(ports, {"Gi1": ("fault", 0.0, ""), "Gi3": ("on", 10.138, "4"), "Gi12": ("on", 0.798, "0"),
                                 "Gi14": ("searching", 0.0, "")})

    def test_mac_device_id_becomes_chassis(self):
        n = parse._nbr("Gi1/0/1", "5017ff000001", "", "gi28")
        self.assertEqual(n["chassis"], "50:17:ff:00:00:01")
        self.assertEqual(parse._nbr("Gi1/0/1", "dsw-01", "", "gi28")["chassis"], "")

    def test_interface_status_fallback_reads_every_status(self):
        rows = {r["port"]: r for r in parse.ports_status_text(fx.NXOS_INTERFACE_STATUS)}
        self.assertEqual([rows[p]["status"] for p in ("Eth1/1", "Eth1/37", "Eth1/38", "Eth1/39", "Eth1/49")],
                         ["connected", "inactive", "err-disabled", "notconnect", "sfpAbsent"])
        self.assertEqual(rows["Eth1/1"]["name"], "UPLINK TO DSW 01")
        self.assertEqual((rows["Eth1/37"]["vlan"], rows["Eth1/1"]["speed"]), ("30", "10G"))
        self.assertEqual(rows["Eth1/37"]["name"], "")
        self.assertEqual(len(rows), 6)

    def test_aruba_ap_database_fallback(self):
        aps = parse.ap_database_table(parse.fixed_table(fx.ARUBA_AP_DATABASE_LONG))
        self.assertEqual([(a["name"], a["model"], a["ip"], a["serial"], a["mac"]) for a in aps],
                         [("ap-lib-01", "515", "10.60.0.11", "CNTEST0001", "20:4c:03:00:00:01"),
                          ("ap-hall-09", "303", "10.60.0.19", "CNTEST0009", "20:4c:03:00:00:09")])
        self.assertTrue(aps[0]["status"].startswith("Up"))
        # Active controller from "Switch IP"; "Standby IP" 0.0.0.0 means no standby.
        self.assertEqual([(a["controller"], a["standby"]) for a in aps], [("10.0.0.5", ""), ("10.0.0.5", "")])

    def test_ap_controller_and_standby_from_template_rows(self):
        rows = [{"AP_NAME": "ap-1", "PRIMARY": "10.0.0.6", "STANDBY": "10.0.0.7", "STATUS": "Up 1d", "MAC_ADDRESS": "20:4c:03:00:00:01"},
                {"AP_NAME": "ap-2", "PRIMARY": "N/A", "STANDBY": "0.0.0.0", "STATUS": "Down"}]
        self.assertEqual([(a["controller"], a["standby"]) for a in parse.ap_database(rows)], [("10.0.0.6", "10.0.0.7"), ("", "")])

    def test_nxos_vdc_mac(self):
        # Layout of NX-OS 'show vdc' (vdc_id vdc_name state mac type lc), as in the ntc template; invented values.
        text = ("Switchwide mode is m1 f1 m1xl f2 m2xl f2e f3 m3\n\n"
                "vdc_id  vdc_name                          state               mac                 type        lc\n"
                "------  --------                          -----               ----------          ---------   ------\n"
                "1       core-test-01                      active              00:3A:9C:00:00:01   Ethernet    m1 f1 m1xl m2xl\n")
        self.assertEqual(parse.nxos_vdc_mac(text), "00:3a:9c:00:00:01")
        self.assertEqual(parse.nxos_vdc_mac("% Invalid command at '^' marker."), "")

    def test_sprom_mac(self):
        # Layout seen live on a Nexus 3548 ('show sprom backplane'); invented values.
        text = ("DISPLAY backplane sprom contents:\nCommon block:\n Block Signature : 0xabab\n"
                " Product Number  : N3K-C3548P-10G\n Serial Number   : FOCTEST0001\n"
                "Chassis specific block:\n Block Signature : 0x6001\n Stackmib OID    : 0\n"
                " MAC Addresses   : 00-aa-bb-00-00-01\n Number of MACs  : 96\n")
        self.assertEqual(parse.sprom_mac(text), "00:aa:bb:00:00:01")
        self.assertEqual(parse.sprom_mac(""), "")

    def test_stack_mac_sx(self):
        # Layout seen live on an SG500X in stack mode ('show stack'); invented values. The master unit wins.
        text = ("\nCurrent stack mode is  : native\nTopology is Chain\n\n\n"
                "Unit Model Name     MAC Address       Software  Master   Status\n"
                "---- -------------- ----------------- --------- -------- ------\n"
                "1    SG500X-24      00:aa:bb:00:00:11 1.4.11.2  Enabled  slave\n"
                "2    SG500X-24      00:aa:bb:00:00:22 1.4.11.2  Enabled  master\n\n\n"
                "Unit Port  Connected  Port    Administrative Operational\n"
                "1    S1-XG unknown   down     Auto           N/A\n")
        self.assertEqual(parse.stack_mac_sx(text), "00:aa:bb:00:00:22")
        self.assertEqual(parse.stack_mac_sx(text.replace("master", "slave")), "00:aa:bb:00:00:11")
        self.assertEqual(parse.stack_mac_sx("% Unrecognized command"), "")

    def test_merge_neighbors_records_both_protocols(self):
        cdp = [parse._nbr("Te1/0/1", "dsw-test-01.example.local", "10.0.1.1", "Te1/1/4", caps="Router Switch")]
        lldp = [parse._nbr("TenGigabitEthernet1/0/1", "dsw-test-01", "", "Te1/1/4", chassis="00aa.bbcc.dd99")]
        merged = parse.merge_neighbors(cdp, lldp)
        self.assertEqual(len(merged), 1)
        self.assertEqual(merged[0]["via"], ["cdp", "lldp"])
        self.assertEqual(merged[0]["chassis"], "00:aa:bb:cc:dd:99")
        self.assertEqual(merged[0]["ip"], "10.0.1.1")


@unittest.skipIf(parse_output is None, "ntc-templates not installed (pip install -r requirements.txt)")
class TextFsmNormalisers(unittest.TestCase):
    def test_ios_version(self):
        v = parse.version_ios(parse_output(platform="cisco_ios", command="show version", data=fx.IOS_VERSION))
        self.assertEqual(v["hostname"], "asw-test-01")
        self.assertEqual(v["model"], "WS-C2960X-48FPD-L")
        self.assertEqual(v["serial"], "FOC0000TEST")
        self.assertEqual(v["version"], "15.2(7)E8")
        self.assertTrue(v["uptime"].startswith("1 year"))

    def test_ios_stack_serials(self):
        v = parse.version_ios(parse_output(platform="cisco_ios", command="show version", data=fx.IOS_SHOW_VERSION_STACK))
        self.assertEqual(v["serial"], "FOC0000TEST")
        self.assertEqual(v["serials"], ["FOC0000TEST", "FOC0000TES2"])
        single = parse.version_ios(parse_output(platform="cisco_ios", command="show version", data=fx.IOS_VERSION))
        self.assertEqual(single["serials"], ["FOC0000TEST"])
        self.assertEqual(parse.version_ios([])["serials"], [])

    def test_nxos_serials(self):
        v = parse.version_nxos([{"HOSTNAME": "csw-test-01", "OS": "9.3(8)", "PLATFORM": "N9K-C93180YC-FX",
                                 "SERIAL": "FOC0000NX01", "UPTIME": "1 day"}])
        self.assertEqual((v["serial"], v["serials"]), ("FOC0000NX01", ["FOC0000NX01"]))
        self.assertEqual(parse.version_nxos([])["serials"], [])

    def test_ios_cdp_template_matches_custom_parser(self):
        rows = parse.cdp_textfsm(parse_output(platform="cisco_ios", command="show cdp neighbors detail", data=fx.IOS_CDP_DETAIL))
        custom = parse.cdp_detail_text(fx.IOS_CDP_DETAIL)
        key = lambda n: (n["name"], n["ip"], n["localPort"], n["remotePort"])
        self.assertEqual([key(n) for n in rows], [key(n) for n in custom])

    def test_template_failure_is_contained(self):
        """Regression (live Nexus capture, 2026-11-05): the NX-OS template raises on status 'inactive'.
        parse_rows must turn that into a warning, and the device record must still get its ports."""
        from netmon import devices
        warnings = []
        rows = devices.parse_rows("cisco_nxos", "show interface status", fx.NXOS_INTERFACE_STATUS, warnings)
        self.assertEqual(rows, [])
        self.assertTrue(warnings and "used fallback" in warnings[0], warnings)
        rec = {"warnings": [], "hostname": ""}
        results = {"ports": (rows, fx.NXOS_INTERFACE_STATUS)}
        devices._normalise(rec, "cisco_nxos", results)
        self.assertEqual(len(rec["ports"]), 6)

    def test_nxos_cdp_interface_address_ip_is_kept(self):
        """Regression (live Nexus capture): the template returned no IP for 18 of 33 neighbours that
        only send 'Interface address(es)', so the crawl could not reach their institutes."""
        rows = parse_output(platform="cisco_nxos", command="show cdp neighbors detail", data=fx.NXOS_CDP_INTERFACE_ADDRESS)
        self.assertTrue(all(not parse.cdp_textfsm(rows)[i]["ip"] for i in range(len(rows))), "template still drops it")
        from netmon import devices
        rec = {"warnings": [], "hostname": ""}
        devices._normalise(rec, "cisco_nxos", {"cdp": (rows, fx.NXOS_CDP_INTERFACE_ADDRESS)})
        got = {n["name"]: (n["ip"], n["chassis"]) for n in rec["neighbors"]}
        self.assertEqual(got["dsw-test-sg5"], ("10.0.21.5", ""))
        # MAC Device-ID with a System Name line: named by hostname, MAC kept as chassis, listed once.
        self.assertEqual(got["asw-test-sg300"], ("10.0.21.9", "50:17:ff:00:00:01"))
        # MAC Device-ID and no System Name: the MAC is the name and the chassis.
        self.assertEqual(got["5017ff000002"], ("10.0.21.10", "50:17:ff:00:00:02"))
        self.assertEqual(len(rec["neighbors"]), 3, [n["name"] for n in rec["neighbors"]])
        self.assertEqual(len({n["localPort"] for n in rec["neighbors"]}), 3, "one entry per port")

    def test_ap_database_reads_every_block(self):
        """Regression (live WLC, 348 APs): only the first ~32-row block was read, and the template put
        'Down' into Flags when Flags was empty, leaving Status blank."""
        text = fx.ARUBA_AP_DATABASE_BLOCKS
        rows = parse_output(platform="aruba_os", command="show ap database long", data=text)
        best = parse.ap_database_best(rows, text)
        self.assertEqual([(a["name"], a["status"].split()[0], a["flags"]) for a in best],
                         [("ap-blk1-up", "Up", ""), ("ap-blk1-down", "Down", ""),
                          ("LAB Block Two Corridor AP", "Up", ""), ("ap-blk2-flagged", "Down", "N")])
        self.assertEqual(best[2]["group"], "campus-west")

    def test_wlc_warns_when_ap_count_differs_from_its_total(self):
        from unittest import mock
        from netmon import config, wlc
        cfg = config.validate({"collector": {"switch_username": "u"}, "subnets": [{"cidr": "10.0.0.0/24"}]})
        good = fx.ARUBA_AP_DATABASE_BLOCKS
        short = good.replace("Total APs:4", "Total APs:5")
        for text, warned in ((good, False), (short, True)):
            conn = mock.Mock()
            conn.send_command.side_effect = lambda cmd, read_timeout=None, t=text: t if "database" in cmd else ""
            with mock.patch("netmon.wlc._connect", return_value=conn):
                rec = wlc.collect("10.0.0.5", "u", "p", cfg)
            self.assertEqual(len(rec["aps"]), 4)
            self.assertEqual(any("Total APs: 5" in w for w in rec["warnings"]), warned)

    def test_ap_database_keeps_names_with_spaces(self):
        text = fx.ARUBA_AP_DATABASE_SPACES
        rows = parse_output(platform="aruba_os", command="show ap database long", data=text)
        best = parse.ap_database_best(rows, text)
        self.assertEqual([a["name"] for a in best], ["ap-lib-01", "LAB_ Research Room", "LAB_IT LAB"])
        self.assertEqual(best[2]["mac"], "20:4c:03:00:00:32")

    def test_ios_poe_ports(self):
        rows = parse.poe_ports_ios(parse_output(platform="cisco_ios", command="show power inline", data=fx.IOS_POE))
        self.assertEqual([(r["port"], r["oper"], r["powerW"]) for r in rows], [("Gi1/0/1", "on", 15.4), ("Gi1/0/2", "off", 0.0)])


class UplinkParsers(unittest.TestCase):
    def test_ios_interface_rate(self):
        self.assertEqual(parse.interface_rate("cisco_ios", fx.IOS_SHOW_INTERFACE),
                         {"outBps": 412345000, "bwKbps": 1000000, "interval": "5 minute"})

    def test_nxos_interface_rate(self):
        # The first load interval (30 seconds) is the one used; its bits/sec line, not the rounded Gbps one.
        self.assertEqual(parse.interface_rate("cisco_nxos", fx.NXOS_SHOW_INTERFACE),
                         {"outBps": 7700000000, "bwKbps": 10000000, "interval": "30 seconds"})
        self.assertEqual(parse.interface_rate("cisco_nxos", fx.NXOS_SHOW_INTERFACE_BPS_ONLY),
                         {"outBps": 2500000000, "bwKbps": 10000000, "interval": ""})
        self.assertEqual(parse.interface_rate("cisco_ios", ""), {"outBps": None, "bwKbps": None, "interval": ""})

    def test_rate_without_bandwidth_is_not_read(self):
        """Review Focus 3: no BW (or BW 0) means no percentage and no alert, never a division error."""
        from netmon import uplinks
        rate = parse.interface_rate("cisco_ios", fx.IOS_SHOW_INTERFACE_NO_BW)
        self.assertEqual((rate["outBps"], rate["bwKbps"]), (2000, None))
        r = uplinks.reading(rate, 75)
        self.assertEqual((r["outPct"], r["state"], r["alert"], r["bwMbps"]), (None, "not-read", False, None))
        zero = parse.interface_rate("cisco_ios", fx.IOS_SHOW_INTERFACE.replace("BW 1000000 Kbit", "BW 0 Kbit"))
        self.assertEqual(zero["bwKbps"], 0)
        r = uplinks.reading(zero, 75)
        self.assertEqual((r["outPct"], r["state"], r["alert"]), (None, "not-read", False))
        self.assertTrue(r["detail"])
        ok = uplinks.reading(parse.interface_rate("cisco_ios", fx.IOS_SHOW_INTERFACE), 75)
        self.assertEqual((ok["outPct"], ok["state"], ok["alert"], ok["bwMbps"]), (41.2, "ok", False, 1000))

    def test_ios_etherchannel_members(self):
        self.assertEqual(parse.port_channels("cisco_ios", fx.IOS_ETHERCHANNEL_SUMMARY),
                         {"Po1": ["Gi1/0/49", "Gi1/0/50"], "Po2": ["Te1/1/1", "Te1/1/2", "Te1/1/3", "Te1/1/4"]})
        self.assertEqual(parse.port_channels("cisco_ios", "% Invalid input detected at '^' marker."), {})

    def test_nxos_port_channel_members(self):
        self.assertEqual(parse.port_channels("cisco_nxos", fx.NXOS_PORT_CHANNEL_SUMMARY),
                         {"Po10": ["Eth1/49", "Eth1/50"], "Po20": ["Eth1/51", "Eth1/52", "Eth1/53"]})

    def test_mgig_ports_join_cdp_and_bundle_members(self):
        """MINOR 5: IOS-XE multigigabit ports (2.5G Tw, 5G Fi) in CDP/LLDP and in the bundle summary."""
        from netmon import uplinks
        for raw, want in {"TwoGigabitEthernet1/0/1": "Tw1/0/1", "Tw1/0/1": "Tw1/0/1", "tw1/0/2": "Tw1/0/2",
                          "FiveGigabitEthernet1/0/3": "Fi1/0/3", "Fi1/0/3": "Fi1/0/3", "fi1/0/4": "Fi1/0/4",
                          "TwentyFiveGigE1/1/1": "Twe1/1/1", "Twe1/1/1": "Twe1/1/1"}.items():
            self.assertEqual(parse.short_if(raw), want, raw)
        text = ("Group  Port-channel  Protocol    Ports\n"
                "------+-------------+-----------+-----------------------------------------------\n"
                "3      Po3(SU)         LACP      Tw1/0/47(P)     Fi1/0/48(P)\n")
        self.assertEqual(parse.port_channels("cisco_ios", text), {"Po3": ["Tw1/0/47", "Fi1/0/48"]})
        selected = [{"port": parse.short_if("TwoGigabitEthernet1/0/47"), "neighbor": "dsw-test-01"},
                    {"port": parse.short_if("FiveGigabitEthernet1/0/48"), "neighbor": "dsw-test-01"}]
        self.assertEqual([t[:3] for t in uplinks._plan(selected, {"Po3": ["Tw1/0/47", "Fi1/0/48"]})],
                         [("Po3", "bundle", "Po3"), ("Tw1/0/47", "member", "Po3"), ("Fi1/0/48", "member", "Po3")])

    def test_sx_counters_cbs350(self):
        got = parse.counter_octets(fx.SX_COUNTERS_CBS350)
        self.assertEqual(len(got), 28 + 8, "28 ports and 8 port-channels")
        self.assertEqual(got["Gi24"], {"in": 380353629057, "out": 37884659241})
        self.assertEqual(got["Gi1"], {"in": 1806044466, "out": 7491776663})
        self.assertEqual(got["Gi9"], {"in": 0, "out": 0})
        self.assertEqual(got["Po1"], {"in": 0, "out": 0})

    def test_sx_counters_c1300_joins_wrapped_numbers(self):
        """C1300: a number wider than its column continues on the next line; those digits end the number."""
        got = parse.counter_octets(fx.SX_COUNTERS_C1300)
        self.assertEqual(len(got), 28 + 8)
        self.assertEqual(got["Gi1/0/3"], {"in": 12604794801730, "out": 78710636854})
        self.assertEqual(got["Gi1/0/4"], {"in": 12563817146068, "out": 78696946244})
        self.assertEqual(got["Te1/0/1"], {"in": 3776351085438, "out": 50147171886056})
        self.assertEqual(got["Te1/0/2"], {"in": 24926652478858, "out": 1985010996457})
        self.assertEqual(got["Te1/0/3"], {"in": 5128000768, "out": 1513960064045})
        self.assertEqual(got["Gi1/0/1"], {"in": 45461468579, "out": 144471453660})
        self.assertEqual(got["Te1/0/4"], {"in": 0, "out": 0})

    def test_sx_counters_unclear_values_are_left_out(self):
        head = ("      Port       OutUcastPkts OutMcastPkts OutBcastPkts  OutOctets\n"
                "---------------- ------------ ------------ ------------ ------------\n")
        row = "    te1/0/1      38616338249    2360415      2615098    501471718860\n"
        # Wrapped digits outside every column: the value is unsure, so it is not reported.
        self.assertEqual(parse.counter_octets(head + row + "                                                       5\n"), {})
        # A wrapped packet count (not the octets column) leaves the octets as they are.
        self.assertEqual(parse.counter_octets(head + row + "                     7\n"),
                         {"Te1/0/1": {"out": 501471718860}})
        # Digits before any port row, rows with the wrong number of values, rejections: nothing.
        self.assertEqual(parse.counter_octets(head + "                                                        56\n"), {})
        self.assertEqual(parse.counter_octets(head + "    te1/0/1      38616338249    2360415\n"), {})
        self.assertEqual(parse.counter_octets("% Unrecognized command\n"), {})
        self.assertEqual(parse.counter_octets(""), {})
        # Without the dashes line the columns are unknown: a wrapped value is not trusted.
        self.assertEqual(parse.counter_octets(head.splitlines()[0] + "\n" + row + " " * 56 + "56\n"), {})

    def test_sx_counters_per_port_output(self):
        """SG300 `show interfaces counters gi26`: In and Out blocks for one port, then error-counter lines."""
        self.assertEqual(parse.counter_octets(fx.SX_COUNTERS_SG300_PORT),
                         {"Gi26": {"in": 8954861015, "out": 47884710482}})

    def test_sx_counters_rows_after_a_garbled_line_are_ignored(self):
        """Seen live on an SG300-28: the full table comes back with one garbled line where the OutOctets
        header should be; the Out rows that follow must never be filed as In numbers."""
        text = ("      Port       InUcastPkts  InMcastPkts  InBcastPkts    InOctets   \n"
                "---------------- ------------ ------------ ------------ ------------ \n"
                "      gi25            0            0            0            0       \n"
                "      gi26         14649357      203894       324991     8954858274  \n"
                "3635672    268    21780     gi25            0          0         0       0     gi26  35159605  h  astPkts\n"
                "      gi25            0            0            0            0       \n"
                "      gi26         35159605     16669847     17221800   47884589168  \n")
        self.assertEqual(parse.counter_octets(text), {"Gi25": {"in": 0}, "Gi26": {"in": 8954858274}})

    def test_sx_port_speeds(self):
        """Link speed in Mbps from SG/CBS/C1300 'show interfaces status'; down ports ('--') are left out."""
        cbs = parse.port_speeds(fx.SX_STATUS_CBS350)
        self.assertEqual((cbs["Gi1"], cbs["Gi24"]), (1000, 1000))
        self.assertNotIn("Gi2", cbs)
        self.assertNotIn("Po1", cbs)
        self.assertEqual(len(cbs), 9, "gi1, 3, 4, 6, 7, 8, 13, 15 and 24 are up")
        c13 = parse.port_speeds(fx.SX_STATUS_C1300)
        self.assertEqual((c13["Gi1/0/1"], c13["Gi1/0/3"], c13["Te1/0/1"], c13["Te1/0/3"]), (1000, 100, 10000, 10000))
        self.assertNotIn("Te1/0/4", c13)
        # A bundle that is up reports its speed in the port-channel block.
        up = fx.SX_STATUS_C1300.replace("Po2         --     --      --      --       --    Not Present",
                                        "Po2       Gigabit  Full    2000   Enabled  Off      Up")
        self.assertEqual(parse.port_speeds(up)["Po2"], 2000)
        self.assertEqual(parse.port_speeds("% Unrecognized command\n"), {})
        self.assertEqual(parse.port_speeds(""), {})


if __name__ == "__main__":
    unittest.main()
