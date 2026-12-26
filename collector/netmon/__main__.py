"""netmon command line.

  python -m netmon [--config PATH] run [--trigger scheduled|manual] [--by EMAIL]
  python -m netmon [--config PATH] reach
  python -m netmon [--config PATH] uplinks
  python -m netmon [--config PATH] refresh --ip 10.0.0.1 [--by EMAIL]
  python -m netmon [--config PATH] forget --ip 10.0.0.1 | --id SWITCH_ID [--by EMAIL]
  python -m netmon [--config PATH] serve [--dev-http]
  python -m netmon [--config PATH] capture --ip 10.0.0.1 [--platform auto|cisco_ios|cisco_nxos|cisco_s300] | --wlc 10.0.0.5
  python -m netmon [--config PATH] cctv
  python -m netmon [--config PATH] apsaver [--report [--nights N]]
  python -m netmon [--config PATH] ntp-set --all | --pilot | --institute NAME ... | --ip 10.0.0.1 ... [--samples]
  python -m netmon [--config PATH] ntp-set --all | --pilot | --institute NAME ... | --ip 10.0.0.1 ... --apply --by NAME
  python -m netmon [--config PATH] ntp-set --check-pilot
  python -m netmon [--config PATH] ntp-set --mark-tested "CBS350 3.5" --ip 10.0.0.1 --by NAME
  python -m netmon [--config PATH] ntp-set --clear-journal 10.0.0.1 --by NAME
  python -m netmon [--config PATH] set-password switch --set NAME | wlc | solarwinds | smtp | nvr | hikvision
  python -m netmon [--config PATH] assets
  python -m netmon [--config PATH] cctv-mail-test --to ADDRESS
  python -m netmon [--config PATH] cctv-recording
  python -m netmon [--config PATH] check-config
  python -m netmon [--config PATH] fingerprint
  python -m netmon [--config PATH] make-cert --host netmon.somaiya.edu [--ip VM_IP]
  python -m netmon [--config PATH] import-pfx wildcard.pfx
"""
import argparse
import getpass
import logging
import os
import sys

from . import config as config_mod


def main(argv=None):
    ap = argparse.ArgumentParser(prog="netmon", description="Read-only campus network collector and API")
    ap.add_argument("--config", default=None, help="config.toml path (default: NETMON_CONFIG or C:\\netmon\\config.toml)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="full discovery run (LLD workflow)")
    r.add_argument("--trigger", default="scheduled", choices=["scheduled", "manual"])
    r.add_argument("--by", default="")
    sub.add_parser("reach", help="15-minute TCP/22 reachability check")
    sub.add_parser("uplinks", help="10-minute uplink load check (outgoing rate of switch uplink ports)")
    sub.add_parser("wlc", help="hourly WLC read: read the Aruba WLCs again and rebuild the snapshot's AP data")
    sv = sub.add_parser("apsaver", help="AP power-saving pilot, log-only: check the pilot APs' clients (every 10 min "
                                        "at night) and record which ports would be turned off / on; never changes a switch")
    sv.add_argument("--report", action="store_true", help="print the summary of the last nights instead of checking")
    sv.add_argument("--nights", type=int, default=14)
    nt = sub.add_parser("ntp-set", help="check which access switches need NTP and whether the saved login can configure "
                                        "them (read-only: show commands and ping); with --apply, set NTP on them "
                                        "(needs [ntp] enabled = true)")
    which = nt.add_mutually_exclusive_group()  # one of them, or --mark-tested with one --ip: _ntp_set_options
    which.add_argument("--all", action="store_true", help="every access switch that needs NTP")
    which.add_argument("--pilot", action="store_true", help="one switch per model and firmware")
    which.add_argument("--institute", action="append", default=[], help="an institute as named on the dashboard (repeatable)")
    which.add_argument("--ip", action="append", default=[], help="one switch (repeatable)")
    which.add_argument("--check-pilot", action="store_true", help="15 minutes after a pilot: check the pilot switches again "
                                                                  "(read-only) and record the types that passed")
    which.add_argument("--clear-journal", metavar="IP", default=None, help="take one switch off the tool's list of unfinished "
                                                                           "switches, after it was finished by hand (asks first; "
                                                                           "the switch is not touched)")
    nt.add_argument("--mark-tested", metavar="TYPE", default=None, help='record a type piloted by hand, e.g. "CBS350 3.5", '
                                                                        "with --ip of the switch piloted by hand (read first, "
                                                                        "read-only; asks first)")
    nt.add_argument("--samples", action="store_true", help="also save the output of the fixed show commands, without secrets")
    nt.add_argument("--apply", action="store_true", help="CHANGE the switches: password aging off, NTP set (asks first)")
    nt.add_argument("--by", default="", help="who runs --apply, --mark-tested or --clear-journal (for the records)")
    f = sub.add_parser("refresh", help="re-read one switch from the last full run and rebuild the snapshot")
    f.add_argument("--ip", required=True)
    f.add_argument("--by", default="")
    f.add_argument("--locked", action="store_true", help=argparse.SUPPRESS)  # the API already took refresh.lock
    fg = sub.add_parser("forget", help="remove a Down or SSH-failed switch (never a core seed) from the dashboard, "
                                       "stop logging in to it, and rebuild the snapshot")
    fgw = fg.add_mutually_exclusive_group(required=True)
    fgw.add_argument("--ip", help="any IP of the switch")
    fgw.add_argument("--id", help="the switch id from the dashboard (a replaced switch has no IP left)")
    fg.add_argument("--by", default="")
    fg.add_argument("--locked", action="store_true", help=argparse.SUPPRESS)  # the API already took refresh.lock
    sub.add_parser("cctv", help="check cameras and NVRs once (the API does this every few minutes)")
    sub.add_parser("cctv-recording", help="check what the NVRs record, once (the API does this every recording_minutes)")
    sub.add_parser("assets", help="update the IT Asset Register's dashboard Sheet from the register and netmon's saved results "
                                  "(no device login)")
    mt = sub.add_parser("cctv-mail-test", help="send one test email with the CCTV mail settings (ignores the Emails switches)")
    mt.add_argument("--to", required=True)
    s = sub.add_parser("serve", help="HTTPS API for the hub page")
    s.add_argument("--dev-http", action="store_true", help="local testing only: plain HTTP on 127.0.0.1")
    c = sub.add_parser("capture", help="save raw read-only command output from one device for parser checks")
    g = c.add_mutually_exclusive_group(required=True)
    g.add_argument("--ip")
    g.add_argument("--wlc")
    c.add_argument("--platform", default="auto", choices=sorted(config_mod.PLATFORMS))
    c.add_argument("--set", dest="cred_set", default="", help="switch credential set to use (default: try each)")
    p = sub.add_parser("set-password", help="store a password in Windows Credential Manager")
    p.add_argument("kind", choices=["switch", "wlc", "solarwinds", "smtp", "nvr", "hikvision"])
    p.add_argument("--set", dest="cred_set", default="", help="switch credential set name from config.toml")
    sub.add_parser("check-config", help="validate config.toml and credentials")
    sub.add_parser("fingerprint", help="read the SSH banner and web page title of every collected switch, per model "
                                       "(no login), to write the Cisco patterns of the campus IP scan from")
    x = sub.add_parser("import-pfx", help="convert the wildcard certificate (.pfx) to the PEM files in config.toml")
    x.add_argument("pfx")
    m = sub.add_parser("make-cert", help="create a self-signed certificate for the API (until a trusted one is used)")
    m.add_argument("--host", required=True, help="DNS name users open, e.g. netmon.somaiya.edu")
    m.add_argument("--ip", action="append", default=[], help="also valid for this IP address (repeatable)")
    args = ap.parse_args(argv)
    if args.cmd == "ntp-set":
        _ntp_set_options(nt, args)

    try:
        cfg = config_mod.load(args.config)
    except config_mod.ConfigError as exc:
        print(f"Config problem: {exc}", file=sys.stderr)
        return 2
    data_dir = cfg["collector"]["data_dir"]
    os.makedirs(os.path.join(data_dir, "logs"), exist_ok=True)
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s",
        handlers=[logging.FileHandler(os.path.join(data_dir, "logs", f"netmon-{args.cmd}.log"), encoding="utf-8"),
                  logging.StreamHandler()])
    # Netmiko/paramiko are chatty and print full tracebacks for every refused SSH session; each
    # failure is already recorded on that switch's record (Findings tab), so keep them quiet.
    logging.getLogger("paramiko").setLevel(logging.CRITICAL)
    logging.getLogger("netmiko").setLevel(logging.WARNING)

    if args.cmd == "run":
        from .run import full_run
        return full_run(cfg, args.trigger, args.by)
    if args.cmd == "refresh":
        from .run import refresh_switch
        return refresh_switch(cfg, args.ip, args.by, locked=args.locked)
    if args.cmd == "forget":
        from .run import forget_switch
        return forget_switch(cfg, args.ip, args.by, locked=args.locked, key=args.id)
    if args.cmd == "reach":
        from .run import reach_run
        return reach_run(cfg)
    if args.cmd == "uplinks":
        from .uplinks import poll
        return poll(cfg)
    if args.cmd == "wlc":
        from .run import wlc_run
        return wlc_run(cfg)
    if args.cmd == "apsaver":
        from . import apsaver
        if args.report:
            print(apsaver.report(cfg, args.nights))
            return 0
        return apsaver.run(cfg)
    if args.cmd == "ntp-set":
        from . import ntpset
        if args.mark_tested is not None:
            return ntpset.mark_tested(cfg, args.mark_tested, args.by, ip=args.ip[0])
        if args.clear_journal is not None:
            return ntpset.clear_journal(cfg, args.clear_journal, args.by)
        if args.check_pilot:
            return ntpset.check_pilot(cfg)
        change = {"apply": True, "by": args.by} if args.apply else {}
        return ntpset.run(cfg, every=args.all, institutes=args.institute, ips=args.ip, pilot=args.pilot, samples=args.samples,
                          **change)
    if args.cmd == "cctv-recording":
        return _cctv_recording(cfg)
    if args.cmd == "assets":
        from .assets import run
        return run(cfg)
    if args.cmd == "cctv-mail-test":
        return _cctv_mail_test(cfg, args.to)
    if args.cmd == "cctv":
        return _cctv(cfg)
    if args.cmd == "serve":
        from .server import serve
        serve(cfg, dev_http=args.dev_http)
        return 0
    if args.cmd == "capture":
        return _capture(cfg, args)
    if args.cmd == "set-password":
        from . import creds
        if args.kind == "switch" and not args.cred_set:
            names = ", ".join(s["name"] for s in cfg["collector"]["switch_credential_sets"])
            raise SystemExit(f"Add --set NAME. Configured switch credential sets: {names}")
        label = {"switch": f"switch set '{args.cred_set}'", "wlc": "WLC", "solarwinds": "SolarWinds (read-only)",
                 "smtp": f"the CCTV email account {cfg['cctv']['smtp_username']}",
                 "nvr": "NVR (read-only svvmonitor)",
                 "hikvision": f"Hikvision NVR (read-only {cfg['cctv']['hikvision_username']})"}[args.kind]
        pw = getpass.getpass(f"Password for {label} (typing is hidden): ")
        if not pw or pw != getpass.getpass("Type it again: "):
            raise SystemExit("Passwords were empty or did not match; nothing stored.")
        user = creds.store(cfg, args.kind, pw, args.cred_set or None)
        print(f"Stored the {label} password for user {user} in Windows Credential Manager.")
        return 0
    if args.cmd == "fingerprint":
        return _fingerprint(cfg)
    if args.cmd == "make-cert":
        return _make_cert(cfg, args.host, args.ip)
    if args.cmd == "import-pfx":
        return _import_pfx(cfg, args.pfx)
    if args.cmd == "check-config":
        from . import creds
        print(f"Config OK: {len(cfg['subnets'])} subnets, {len(cfg['wlc']['hosts'])} WLCs, "
              f"{len(cfg['server']['network_team'])} network-team emails")
        mgmt = cfg["collector"]["management_nets"]
        if mgmt:
            host_bits = [str(n) for raw, n in zip(cfg["collector"]["management_ranges"], mgmt) if str(n) != raw.strip()]
            note = f" ({len(host_bits)} with host bits, read as {', '.join(host_bits)})" if host_bits else ""
            print(f"  management ranges: {len(mgmt)}{note}")
        else:
            print("  management ranges: none (switches are matched by IP only)")
        missing = 0
        for label, user, stored in creds.status(cfg):
            print(f"  {label:20} user {user or '(none)':20} password {'stored' if stored else 'MISSING'}")
            missing += not stored
        if not cfg["collector"]["seeds"] and not any(s["sweep"] for s in cfg["subnets"]):
            print("  WARNING: collector.seeds is empty; with sweep = false nothing will be discovered.")
        for f in (cfg["server"]["cert_file"], cfg["server"]["key_file"]):
            print(f"  {'found  ' if f and os.path.exists(f) else 'MISSING'} {f or '(not set)'}")
        cc = cfg["cctv"]
        if cc["enabled"] and cc["source"] == "sheet":
            sa = cc["service_account_file"]
            if cc["email_config_tab"]:
                tabs = (f"tabs from the Email Config Monitor column (VM list: "
                        f"{', '.join(cc['sheet_tabs']) or 'none'}, used only until that column exists)")
            else:
                tabs = f"tabs {', '.join(cc['sheet_tabs'])}"
            print(f"  CCTV: sheet {cc['sheet_id'][:12]}..., {tabs}, {cc['check']} check, "
                  f"{len(cc['viewers'])} viewer emails, every {cc['poll_minutes']} min")
            print(f"  {'found  ' if os.path.exists(sa) else 'MISSING'} {sa} (service account key for the CCTV sheet)")
            print(f"  CCTV emails: from {cc['mail_from']} via {cc['smtp_host']}:{cc['smtp_port']} "
                  f"({'login ' + cc['smtp_username'] if cc['smtp_username'] else 'relay, no login'}); per-entity Emails "
                  f"column (Off / Test / On) and recipients in the sheet tab '{cc['email_config_tab']}'; team copy: {', '.join(cc['email_team']) or 'NONE'}")
            print(f"  CCTV system emails: to {', '.join(cc['system_to'] or cc['email_team']) or 'NONE'}"
                  f"{' (email_team)' if not cc['system_to'] and cc['email_team'] else ''}; cc {', '.join(cc['system_cc']) or '-'}")
            missing += not os.path.exists(sa)
            if cc["recording_check"]:
                try:
                    found = bool(cc["nvr_username"] and creds._lookup(cfg, "nvr", cc["nvr_username"]))
                except creds.CredentialError:
                    found = False
                print(f"  CCTV recording check: on, user {cc['nvr_username']}, password {'found' if found else 'MISSING'}, "
                      f"every {cc['recording_minutes']} min")
                missing += not found
                if cc["nvr_users"]:
                    print("  CCTV NVRs with another user name: "
                          + ", ".join(f"{ip} {name}" for ip, name in cc["nvr_users"].items()))
                if cc["nvr_old_login"]:
                    print(f"  CCTV older NVR login allowed for: {', '.join(cc['nvr_old_login'])}")
                hik = False
                if cc["hikvision_username"]:
                    try:
                        hik = bool(creds._lookup(cfg, "hikvision", cc["hikvision_username"]))
                    except creds.CredentialError:
                        hik = False
                    print(f"  CCTV Hikvision NVRs: user {cc['hikvision_username']}, password {'found' if hik else 'MISSING'}, "
                          f"search times {cc['hikvision_times']}")
                else:
                    print("  CCTV Hikvision NVRs: not set up (hikvision_username empty); Hikvision NVRs show no-password")
            else:
                print("  CCTV recording check: off")
            if not cc["email_team"]:
                print("  WARNING: cctv.email_team is empty; entities in Test get nothing and the team copy of urgent "
                      "emails goes to nobody" + ("" if cc["system_to"] else ", nor do system-problem emails (no system_to)")
                      + ". Add email_team = [\"...\"] under [cctv].")
        elif cc["enabled"]:
            print(f"  CCTV: SolarWinds {cc['solarwinds_host']}:{cc['solarwinds_port']}, {len(cc['viewers'])} viewer emails, "
                  f"{len(cc['camera_ranges_nets'])} camera ranges, every {cc['poll_minutes']} min")
        else:
            print("  CCTV: off (set cctv.sheet_id with source = \"sheet\", or cctv.solarwinds_host)")
        if cc["enabled"] and not cc["viewers"]:
            print("  WARNING: cctv.viewers is empty; nobody can open the CCTV dashboard.")
        reg = cfg["assets"]
        if reg["register_id"]:
            count, key = len(reg["approved_time_servers"]), reg["service_account_file"]
            print(f"  Asset register: on, {count} approved time server{'s' * (count != 1)}")
            print(f"  {'found  ' if os.path.exists(key) else 'MISSING'} {key} (service account key for the asset register)")
            missing += not os.path.exists(key)
        else:
            print("  Asset register: off")
        sv = cfg["ap_saver"]
        if sv["enabled"]:
            print(f"  AP saver: LOG-ONLY, APs in {', '.join(sv['ap_subnets'])}, checks {sv['start']}-{sv['end']} IST, "
                  f"off after {sv['zero_checks']} checks with 0 clients (no switch is ever changed)")
        else:
            print("  AP saver: off")
        ntp = cfg["ntp"]
        if ntp["servers"]:
            waiting = len(ntp["wait_institutes"])
            print(f"  NTP tool: {len(ntp['servers'])} server{'s' * (len(ntp['servers']) != 1)}, "
                  f"{waiting} institute{'s' * (waiting != 1)} waiting" + (", changes ON" if ntp["enabled"] else " (read-only check)"))
        else:
            print("  NTP tool: not set up")
        return 1 if missing else 0



def _ntp_set_options(parser, args):
    """The combinations argparse cannot express. parser.error() exits with code 2."""
    marking, clearing = args.mark_tested is not None, args.clear_journal is not None
    if marking and (len(args.ip) != 1 or args.all or args.pilot or args.institute or args.check_pilot or clearing):
        parser.error("--mark-tested needs one --ip IP: the switch piloted by hand (and no other selection)")
    if not (marking or clearing or args.all or args.pilot or args.institute or args.ip or args.check_pilot):
        parser.error("one of --all, --pilot, --institute, --ip, --check-pilot, --mark-tested or --clear-journal is needed")
    other = args.check_pilot or marking or clearing
    if args.apply and other:
        parser.error("--apply goes with --ip, --institute, --all or --pilot")
    if args.samples and (args.apply or other):
        parser.error("--samples belongs to the read-only check")
    if (args.apply or marking or clearing) and not args.by.strip():
        parser.error("--apply, --mark-tested and --clear-journal need --by NAME: who runs it")

def _cctv_mail_test(cfg, to):
    from datetime import datetime, timezone
    from .cctv_mail import EMAIL_RE, build_message, render_html, render_text, smtp_sender
    cc = cfg["cctv"]
    if not EMAIL_RE.fullmatch(to):
        raise SystemExit(f"{to!r} is not one email address")
    sections = [
        ("p", "This is a test from the CCTV monitoring collector. Sent via "
              f"{cc['smtp_host']}:{cc['smtp_port']} as {cc['mail_from']}"
              + (f" (login {cc['smtp_username']})" if cc["smtp_username"] else " (relay, no login)")
              + ". If you can read this, the mail settings work. Each entity's Off / Test / On switch is its Emails "
              "column in the sheet's " + cc["email_config_tab"] + " tab. The table below is a SAMPLE of the layout, not real devices."),
        ("table", "Sample", [({"kind": "nvr", "ip": "192.0.2.1", "name": "SAMPLE Server room NVR"}, "DOWN",
                              "16 Nov 2026, 10:05 IST (25 min)"),
                             ({"kind": "camera", "ip": "192.0.2.15", "name": "SAMPLE Main gate camera",
                               "nvr": "SAMPLE Server room NVR (192.0.2.1)"}, "UP", "16 Nov 2026, 11:40 IST (down 2 h 5 min)")],
         "Down Since / Back Up At")]
    item = {"id": f"<cctv-test-{int(datetime.now(timezone.utc).timestamp())}@{cc['mail_from'].split('@')[-1]}>",
            "kind": "test", "site": "", "to": [to], "cc": [], "subject": "[CCTV] Test email from the monitoring collector",
            "body": render_text("Dear IT Network Team,", sections), "html": render_html(cc, "Dear IT Network Team,", sections)}
    try:
        smtp_sender(cfg)([build_message(cc, item)])
    except Exception as exc:
        print(f"Sending failed: {exc.__class__.__name__}: {exc}")
        print("Check: smtp_host/port, outbound TCP to it, smtp_username + set-password smtp (app password), "
              "or the relay allowing this host.")
        return 1
    print(f"Sent a test email to {to} from {cc['mail_from']} via {cc['smtp_host']}:{cc['smtp_port']}.")
    return 0


def _cctv(cfg):
    from . import cctv
    from .store import Store
    if not cfg["cctv"]["enabled"]:
        raise SystemExit("CCTV is off: set cctv.sheet_id (source = \"sheet\") or cctv.solarwinds_host in config.toml first")
    store = Store(cfg["collector"]["data_dir"])
    st = cctv.poll_once(cfg, store, by="command line")
    if not st["ok"]:
        print(f"CCTV read failed: {st['error']}")
        return 1
    snap = store.read("cctv.json", default={}) or {}
    s = snap.get("summary", {})
    cam, nvr = s.get("cameras", {}), s.get("nvrs", {})
    if snap.get("source") == "sheet":
        print(f"Checked {snap.get('nodesRead')} devices from the CCTV sheet ({', '.join(snap.get('rules', {}).get('sheetTabs') or []) or 'no tabs'}, "
              f"from {snap.get('rules', {}).get('tabsFrom', 'config')}) by {cfg['cctv']['check']} in {st.get('seconds')} s.")
        if snap.get("sheetError"):
            print(f"  WARNING: sheet read failed, using the copy from {snap.get('sheetReadAt')}: {snap['sheetError']}")
        print(f"  Sheet problems (bad/duplicate IPs, unknown types): {s.get('sheetProblems')}")
    else:
        print(f"Read {snap.get('nodesRead')} SolarWinds nodes in {st.get('seconds')} s.")
    print(f"  Cameras: {cam.get('total')} ({cam.get('up')} up, {cam.get('warning')} warning, {cam.get('down')} down, "
          f"{cam.get('unmonitored')} not monitored)")
    print(f"  NVRs:    {nvr.get('total')} ({nvr.get('up')} up, {nvr.get('warning')} warning, {nvr.get('down')} down)")
    print(f"  Down more than {cfg['cctv']['escalate_hours']} h: {s.get('escalated')}")
    if snap.get("source") != "sheet" and cfg["cctv"]["ipam_ranges_nets"]:
        print(f"  Live in IPAM CCTV ranges but not in SolarWinds: {s.get('notInSolarWinds')}"
              + (f" (IPAM check failed: {snap.get('notInSolarWindsError')})" if snap.get("notInSolarWindsError") else ""))
    print(f"Saved {store.path('cctv.json')}")
    return 0


def _cctv_recording(cfg):
    """One recording round over the NVRs in the last cctv.json; read-only on the NVRs."""
    from datetime import datetime, timezone
    from . import cctv_recording, creds
    from .store import Store
    if not cfg["cctv"]["recording_check"]:
        raise SystemExit("The CCTV recording check is off: set recording_check = true under [cctv] first")
    store = Store(cfg["collector"]["data_dir"])
    try:
        result = cctv_recording.run_round(cfg, store, datetime.now(timezone.utc))
    except creds.CredentialError:
        print("NVR password not stored: run netmon set-password nvr")
        return 1
    for n in result["nvrs"].values():
        verdicts = [c["verdict"] for c in n["channels"]]
        days = n.get("retentionDays")
        retention = "-" if days is None else "%g%s d" % (days, "+" if n.get("retentionPlus") else "")
        clock = n.get("clockOffsetMin")
        print("%s %s %s %d ch %d ok / %d gaps / %d not-recording retention %s clock %s"
              % (n["ip"], n.get("tab") or "-", n["status"], len(verdicts), verdicts.count("ok"), verdicts.count("gaps"),
                 verdicts.count("not-recording"), retention, "-" if clock is None else "%+g min" % clock))
    for p in result.get("problems") or []:
        print("  PROBLEM: %s" % p["issue"])
    print("Saved %s" % store.path(cctv_recording.RESULT_FILE))
    return 0


def _fingerprint(cfg):
    """SSH banner + web title of every switch the last full run read (status ok), grouped by model.
    Read-only: the banner is read on connect without sending anything, and the web check is one
    unauthenticated GET /. No login. Output: data/fingerprint.txt (internal: keep it out of git)."""
    from collections import Counter
    from . import identify, scan
    from .store import Store
    store = Store(cfg["collector"]["data_dir"])
    devs = [d for d in (store.read("latest.json", default={}) or {}).get("devices", []) if d.get("status") == "ok"]
    if not devs:
        print("No collected switches in latest.json yet. Run a full discovery first.")
        return 1
    ips = [d["ip"] for d in devs]
    web_ports = [p for p in cfg["collector"]["scan_ports"] if p != 22]
    banners = scan.ssh_banners(ips)
    pages = identify.web_hints({ip: web_ports for ip in ips})
    groups, missed = Counter(), set()
    for d in devs:
        model, banner, page = d.get("model") or "(unknown model)", banners.get(d["ip"]) or "", pages.get(d["ip"]) or ""
        groups[(model, banner or "(none)", page or "(none) | (none)")] += 1  # page is "title | server"
        if not identify.is_cisco(banner, page, cfg):
            missed.add(model)
    lines = ["# netmon fingerprint: model | SSH banner | web title | Server header | switches",
             "# Read without logging in. Contains internal model data: keep it out of git.", ""]
    lines += [f"{m} | {b} | {p} | {n}" for (m, b, p), n in sorted(groups.items())]
    lines += ["", "Not recognised as Cisco by the current patterns (cisco_ssh_banners / cisco_web_patterns):"]
    lines += [f"  {m}" for m in sorted(missed)] or ["  (none: every model is recognised)"]
    path = store.path("fingerprint.txt")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    for line in lines:
        print(line)
    print(f"Saved {path}")
    return 0


def _make_cert(cfg, host, ips):
    import datetime
    import ipaddress
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID
    cert_file, key_file = cfg["server"]["cert_file"], cfg["server"]["key_file"]
    if not cert_file or not key_file:
        raise SystemExit("Set server.cert_file and server.key_file in config.toml first")
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, host),
                      x509.NameAttribute(NameOID.ORGANIZATION_NAME, "Somaiya Vidyavihar IT (netmon self-signed)")])
    alt = [x509.DNSName(host)] + [x509.IPAddress(ipaddress.ip_address(i)) for i in ips]
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(now - datetime.timedelta(minutes=5))
            .not_valid_after(now + datetime.timedelta(days=397))  # browsers reject longer server certs
            .add_extension(x509.SubjectAlternativeName(alt), critical=False)
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
            .sign(key, hashes.SHA256()))
    os.makedirs(os.path.dirname(cert_file), exist_ok=True)
    with open(cert_file, "wb") as fh:
        fh.write(cert.public_bytes(serialization.Encoding.PEM))
    with open(key_file, "wb") as fh:
        fh.write(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                   serialization.NoEncryption()))
    print(f"Self-signed certificate for {host} written to {cert_file}, valid until {cert.not_valid_after_utc:%Y-%m-%d}.")
    print("Each team member opens https://" + host + ":" + str(cfg["server"]["port"]) + "/api/v1/health once and accepts the warning.")
    return 0


def _import_pfx(cfg, pfx_path):
    from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat, pkcs12
    cert_file, key_file = cfg["server"]["cert_file"], cfg["server"]["key_file"]
    if not cert_file or not key_file:
        raise SystemExit("Set server.cert_file and server.key_file in config.toml first")
    password = getpass.getpass("PFX password (blank if none): ").encode() or None
    with open(pfx_path, "rb") as fh:
        key, cert, chain = pkcs12.load_key_and_certificates(fh.read(), password)
    if key is None or cert is None:
        raise SystemExit("The PFX does not contain both a private key and a certificate")
    os.makedirs(os.path.dirname(cert_file), exist_ok=True)
    with open(cert_file, "wb") as fh:
        for c in [cert, *(chain or [])]:
            fh.write(c.public_bytes(Encoding.PEM))
    with open(key_file, "wb") as fh:
        fh.write(key.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption()))
    print(f"Wrote {cert_file} (certificate + {len(chain or [])} chain) and {key_file}.")
    print("Restrict the key to the service account, e.g.:")
    print(f'  icacls "{key_file}" /inheritance:r /grant:r "<SERVICE_ACCOUNT>:R" "Administrators:F"')
    return 0


def _clean_trace(path):
    """The login trace holds the whole session: take the MD5 keys of 'show sntp configuration' out of it."""
    from .clock import drop_keys
    try:
        with open(path, encoding="utf-8", errors="replace", newline="") as fh:
            text = fh.read()
        clean = drop_keys(text)
        if clean != text:
            with open(path, "w", encoding="utf-8", newline="") as fh:
                fh.write(clean)
    except FileNotFoundError:
        pass  # the login never got far enough to write one


def _capture(cfg, args):
    from . import creds, devices, wlc
    from .store import Store, stamp
    store = Store(cfg["collector"]["data_dir"])
    raw = {}
    if args.wlc:
        user, pw = creds.get(cfg)
        rec = wlc.collect(args.wlc, user, pw, cfg, raw_sink=raw)
        target, platform = args.wlc, "aruba_os"
    else:
        sets = [s for s in creds.switch_sets(cfg) if not args.cred_set or s[0] == args.cred_set]
        if not sets:
            raise SystemExit(f"No stored password for credential set {args.cred_set!r}")
        # Same knowledge as the full run: the driver and credential set that worked last time.
        learned = (store.read("state", "platforms.json", default={}) or {}).get(args.ip)
        known_set = (store.read("state", "credentials.json", default={}) or {}).get(args.ip)
        sets = sorted(sets, key=lambda s: s[0] != known_set)
        target, platform, rec, errors, logs = args.ip, args.platform, None, [], []
        for name, user, pw in sets:
            raw.clear()
            # Login trace per credential set, to see where a stalled login stops.
            cfg["collector"]["_session_log"] = store.path("captures", f"login-{args.ip}-{name}-{stamp()}.log")
            logs.append(cfg["collector"]["_session_log"])
            try:
                platform = args.platform if args.platform != "auto" else learned or devices.detect_platform(args.ip, user, pw, cfg)
            except Exception as exc:
                errors.append(f"set {name}: {devices._short_error(exc)}")
                print(f"Credential set {name}: {devices._short_error(exc)}, trying the next one")
                continue
            rec = devices.collect(args.ip, platform, user, pw, cfg, raw_sink=raw)
            _clean_trace(cfg["collector"]["_session_log"])
            if not rec["ok"]:
                errors.append(f"set {name}: {rec['error']}")
                print(f"Credential set {name}: {rec['error']}, trying the next one")
                rec = None
                continue
            print(f"Logged in with credential set {name} as {platform}")
            break
        cfg["collector"].pop("_session_log", None)
        if rec is None:
            print("Login traces (what the switch printed; passwords are masked):")
            for log_path in logs:
                print(f"  {log_path}")
            raise SystemExit(f"Could not log in to {args.ip}: " + "; ".join(errors))
    path = store.path("captures", f"capture-{target}-{stamp()}.txt")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(f"# netmon capture {target} platform={platform}\n# Contains real device output: keep it out of git.\n")
        for cmd, text in raw.items():
            fh.write(f"\n===== {cmd} =====\n{text}\n")
    print(f"Saved raw output to {path}")
    print(f"Parsed: ok={rec['ok']} error={rec.get('error')} warnings={rec.get('warnings')}")
    if not args.wlc:
        print(f"  hostname={rec['hostname']} model={rec['model']} serial={rec['serial']} version={rec['version']}")
        print(f"  neighbours={len(rec['neighbors'])} ports={len(rec['ports'])} poe={rec['poe']} cpu={rec['cpu']}")
    else:
        print(f"  aps={len(rec['aps'])} clients={len(rec['clients'])} apLldp={len(rec['apLldp'])}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
