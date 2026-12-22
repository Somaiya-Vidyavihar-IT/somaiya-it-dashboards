# netmon: campus network collector and API

Backend for the hub's **Network Monitoring** dashboard (`site/network-monitoring/`) and **CCTV Monitoring** dashboard (`site/cctv-monitoring/`, see [CCTV dashboard](#cctv-dashboard)). It runs on a campus server (Ubuntu or Windows), never on GitHub Pages. Several servers can share one CCTV sheet, each checking its own campuses (see [Campuses](#campuses-campus)).

- **Collector:** logs in over SSH with a read-only account and sends only `show` commands to the Nexus 9K core, the Catalyst / SG / CBS / C1300 distribution and access switches, and the Aruba WLCs. The workflow follows the network team's LLD: sweep the configured subnets for TCP/22, log in, `show version`, CDP + LLDP neighbours, crawl new neighbours inside the configured subnets, then write reports.
- **Outputs** (in `data_dir`): `latest.json` (the dashboard snapshot), timestamped snapshots, `inventory-latest.xlsx` (Devices, Connectivity Matrix, Access Points, Problem Ports, Findings, Neighbours) and `topology-latest.dot` (Graphviz).
- **API:** a small HTTPS server that serves those files only to Google accounts on the IT Network Team allowlist, and lets the same team start a run.

Nothing here writes to devices. Every command is asserted at import time to start with `show `.

## Schedule

| Task | When | Command |
|---|---|---|
| `netmon-full-run` | 08:00 and 16:30 IST | `python -m netmon run` |
| `netmon-reach` | every 15 minutes | `python -m netmon reach` (TCP/22 to known switches and WLCs, no login) |
| `netmon-uplinks` | every 10 minutes (stopped after 9) | `python -m netmon uplinks` (outgoing load of uplink ports; read-only `show` commands) |
| `netmon-wlc` | every hour at :20 (stopped after 20 min) | `python -m netmon wlc` (Aruba WLCs read again; the snapshot's AP data is rebuilt, no switch logins) |
| `netmon-apsaver` | every 10 minutes (stopped after 5 min) | `python -m netmon apsaver` (AP power-saving pilot, log-only; does nothing unless `[ap_saver] enabled = true`) |
| `netmon-publish` (Ubuntu only) | every 5 minutes, at :03, :08, ... (stopped after 3 min) | `python -m netmon publish` (copies changed dashboard files to two private Google Sheets; does nothing unless `[publish]` is set) |
| `netmon-api` | at startup, auto-restart | `python -m netmon serve` |
| Run now (dashboard) | on demand, IT Network Team | same as the full run; one run at a time |
| CCTV: SolarWinds read | every `cctv.poll_minutes` (5) inside `netmon-api`, and on demand | `python -m netmon cctv` runs one read by hand |

**Progress per switch.** Every full run (scheduled or Run now) writes `data\run-progress.json`: one item per switch and WLC with its state (waiting, running, ok, failed, no-ssh), time taken, how it was found (core seed, last run, neighbour of X port) and any error. The API serves it at `/api/v1/progress`, and the page shows it as a live list under the run status, polled every 5 seconds while a run is going.
| Refresh switch / Reconnect (dashboard, switch details) | on demand, IT Network Team | `python -m netmon refresh --ip <IP>` |

**Single-switch refresh.** Logs in to that one switch only (every credential set again, remembered one first) and re-runs its `show` commands. The snapshot is then rebuilt from the last full run's raw data (`data\state\last-run.json`) with that switch replaced, so links, roles, findings and APs stay consistent; no other switch or WLC is contacted, and new neighbours it reveals wait for the next full run. Only switches already in the last full run can be refreshed, one at a time (`state\refresh.lock`), and not while a full run is going. It needs one full run with this version first (that run writes `last-run.json`).

**IP phones that look like switches.** Some phones advertise the LLDP "bridge" capability, so they look like switches. Neighbours named or described as one of `collector.phone_models` (default `["X1SG", "X301G", "X3SG"]`, Fanvil models seen on campus) are treated as phones: never probed on tcp/22, never logged in to, never listed as switches. Add a model to the list in `config.toml` when another one turns up.

**Campus IP scan (Cisco only).** Every address of the subnets with `sweep = true` is probed on tcp 22, 443 and 80 (`collector.scan_ports`). Seeds, last run's switches and known switches are logged in to as before. Any other host gets the switch credential sets only if it identifies as Cisco: its SSH banner (read on connect; nothing is sent) matches `collector.cisco_ssh_banners`, or one unauthenticated `GET /` (HTTPS then HTTP, certificate not checked, 64 KB read) returns a page title or `Server` header matching `collector.cisco_web_patterns`. Non-Cisco hosts are only counted. Cisco hosts with a web page but no SSH are listed on the Discovery tab ("Cisco web UI only (no SSH)"); the collector never logs in to web pages. Switches reported by CDP/LLDP neighbours are read without this check. Write the patterns from real data: `C:\netmon\netmon fingerprint` reads the banner and web title of every collected switch, per model, without logging in, and saves `data\fingerprint.txt` (internal: keep it out of git).

**Neighbour issues.** The "Neighbour issues" tab lists switches whose CDP/LLDP command failed, was rejected, fell back from the template, or returned no neighbours, so a switch that hides the links behind it is easy to spot.

**Known switches, Not answering, Down, Remove.** Every switch the collector has read is remembered in `data\state\known-switches.json` (last-known inventory and uplinks). A known switch that does not answer is shown as "Not answering", and as "Down" after 2 consecutive failed reachability checks (the 15-minute check or a run's own probe; a full run checks the known switches first, before the campus sweep, and two checks less than 5 minutes apart count as one). Down rows stay until a network team member presses **Remove** on the page (`POST /api/v1/forget`, or `C:\netmon\netmon forget --ip 10.0.0.5` by hand). Remove also works on an "SSH failed" row: the collector then stops logging in to that address unless a later run finds it again as a CDP/LLDP neighbour or as a Cisco host in the subnet scan (use it when an address now belongs to another device). Core seeds can never be removed. A known switch whose subnet is no longer in `config.toml` (or is excluded) is not checked or listed. A switch that answers again shows "Answering again (read at the next full run)".

**AP power-saving pilot, log-only (`netmon-apsaver`).** Off unless `[ap_saver] enabled = true`. From `start` to `end` (IST, default 19:30-06:00) each run sends one read-only `show ap active` to the WLC(s) of the pilot APs (the APs in the latest snapshot whose IP is in `ap_subnets`) and counts each AP's clients. An AP with 0 clients on `zero_checks` (3) checks in a row is recorded as "would turn off" with its switch and port; at the first run after `end` every such AP is recorded as "would turn on" and the night's summary (off time, clients that appeared while it would have been off, estimated Wh from the port's PoE reading) goes to `data\ap-saver-history.json` (last 60 nights); `data\state\ap-saver.json` holds tonight. A count that cannot be read (WLC down, AP not active) never counts as 0. The WOULD lines also go to `audit.log`. `C:\netmon\netmon apsaver --report` prints the last 14 nights as text. It never logs in to a switch: `mode` accepts only "log".

**Hourly WLC read (`netmon-wlc`).** `C:\netmon\netmon wlc` sends the same read-only `show ap database long`, `show ap active` and `show ap lldp neighbors` to every WLC as a full run does, then rebuilds the snapshot from `data\state\last-run.json` with the new AP data (like a single-switch refresh, but no switch is logged in to). The snapshot keeps its full-run time; `wlcReadAt` in the snapshot and `data\wlc-status.json` say when the WLCs were read, and the page reloads when that changes. A WLC that fails on an hourly read keeps its last good AP data (so its APs are not shown as "Not in WLC" for an hour) and gets a `wlc-stale` finding; the next good read clears it. Skipped while a full run goes (it reads the WLCs itself). The few-second rebuild takes `state\refresh.lock`, so it never overlaps a switch refresh or removal (it waits up to 3 minutes for one to finish). Needs one full run first (`last-run.json`).

**AP down time, controller and MAC.** The WLC says only "Down", with no time, so after every WLC read (full run and hourly) the collector notes in `data\state\ap-down.json` when it first saw each AP not up; the Wireless APs tab shows "since <time> · <how long>", right to within an hour. An AP that is up again is dropped; one on a WLC that could not be read keeps its time. The first time the file is made, each AP's current down streak is taken from the saved full-run snapshots (up to 60, about a month); an AP already down in the oldest one shows "at least since". The AP's controller is the WLC's "Switch IP" column (its active controller, with "Standby IP" when there is one); the MAC is the WLC's wired MAC.

**Switch clock and NTP (`netmon/clock.py`).** Sent last on every switch login of a full run or Refresh: Catalyst `show clock detail`, `show ntp status`, `show ntp associations`; Nexus `show clock`, `show ntp peers`, `show ntp peer-status`; SG / CBS / C1300 `show clock`, `show sntp status`, and `show sntp configuration` only when the status lists no server (its MD5 key block is removed on arrival, also from the `capture` login trace). The clock is compared with the collector host's own clock, so keep that host on NTP. A refused command, a timeout or an unfamiliar layout is "Could not read", never "Not configured". A switch with only the internet servers it was shipped with, not synced, is "Default servers only". A zone label without a UTC offset is overruled when the clock is right in the other zone (IST or UTC). Setting: `clock_threshold_seconds = 120` (a clock further off is highlighted). The result does not change a switch's State and adds no findings. Checked against a live run of 451 switches (2026-12-17).

**Switch MAC.** Read from what the switch already reports: Catalyst `show version` (base Ethernet MAC), SG / CBS / C1300 `show system` (System MAC Address), and on Nexus one extra read-only command, `show vdc` (the VDC MAC; NX-OS `show version` has none). When these give no MAC, one fallback is sent: `show sprom backplane` on Nexus (a Nexus 3548 rejects `show vdc`) and `show stack` on SG / CBS (an SG500X in stack mode has no MAC in `show system`; the master unit's MAC is used). On SG / CBS / C1300, `show system` is asked once more when it times out: it carries the model and the MAC, and a one-off timeout once left both blank on two switches. The details list then shows the timed-out attempt and the second answer. Shown in the Switches table, the switch details, search and the Excel Devices sheet; a Down switch keeps the MAC of its last read.

**Uplink load (`netmon-uplinks`).** `C:\netmon\netmon uplinks` reads the outgoing rate of every uplink port (output rate against the port's bandwidth; a port-channel is shown as the bundle plus its member ports) and writes `data\uplinks.json`. Core and distribution switches are read every 10 minutes, other switches when their last reading is 30 minutes old or more. Task Scheduler stops a round after 9 minutes, so the poller starts no switch after 7 minutes and writes its results as it goes; switches it did not reach are read first in the next round (core and distribution first, then the oldest readings). Task Scheduler history showing LastTaskResult `0x41306` for `netmon-uplinks` means a round was stopped at the time limit. Only the credential set that last worked for that switch is tried (no failed-login attempts added). An uplink at 75 % or more outgoing raises an alert at the first reading and clears when it drops below 75 %. SG / CBS / C1300 switches give byte totals, not a rate (`show interfaces counters`), so the poller reads the link speeds (`show interfaces status`) and then each uplink's counters (`show interfaces counters gi26`, port by port, because an SG300-28 garbles the full table) twice, 30 seconds apart, in one login: the rate is the bytes sent in between divided by the time (network team choice, 2026-11-27). Each such switch keeps a worker busy for about 30 seconds longer. Numbers too wide for their column (C1300) continue on the next line and are joined; a line the reader does not recognise ends the block, so numbers after it are never filed under the wrong heading; a port that is down (no speed), missing from the counters or whose counters were reset between the readings shows "Not read" with the reason. Bundles on these switches are not read yet, so their uplinks are shown as single ports. The page shows this on the "Uplink load" tab, an Overview tile and rows in the switch dialog.

**API:** `GET /api/v1/uplinks` returns that file (`{}` before the first round); `POST /api/v1/forget` (body `{"ip": "10.0.0.5"}`) removes a Down or SSH-failed switch (never a core seed). Both are for the network team only; the forget request is written to `audit.log`. `API_VERSION` is 6.

**Switch terminal.** `netmon/terminal.py` and `netmon/termlogin.py` serve a live command line to one switch at a time (`/api/v1/terminal/*`, shown on the page as a button in the switch details). It uses only the login set remembered for that switch. Who sees it: only the people in `[terminal] users` in `config.toml` (they must also be in `server.network_team`; `/api/v1/me` answers `canTerminal`). The list is empty by default. Adding or removing a person needs a restart of `netmon-api`. Sessions end after 5 minutes idle, when the sign-in ends or the browser is gone; at most 3 run at once. Typed text and switch output are never logged; the audit log has only the open and close lines. This is the one place where the collector side sends what a person types; everything else stays show-only.

**No SSH from the collector.** A neighbour switch whose management IP is in a configured subnet but does not answer tcp/22 from the collector is listed as its own switch (state "No SSH from collector", linked under the switch that sees it, with a `no-ssh` warning finding) instead of only an info finding. The 15-minute check skips it. Reconnect on it checks tcp/22 first and logs in only if it now answers; the switches behind it are crawled by the next full run. Output goes to `data\refresh.log`; the result to `data\refresh-status.json`.

## Off-campus copy (`[publish]`, `netmon/publish.py`)

`netmon publish` copies the files the API serves to two private Google Sheets, so the dashboards can show a recent, view-only copy when this server cannot be reached. Runs, checks, refreshes, removals and the terminal are never available through it. It logs in to no switch or NVR.

| Setting | Files copied |
|---|---|
| `network_sheet_id` | `latest.json`, `reachability.json`, `uplinks.json` |
| `cctv_sheet_id` | `cctv.json` |

- **What leaves the campus:** these files complete, with names, IPs, serials, MACs and faults. `latest.json` also names the read-only account that logs in to each switch and says where its password has expired; `cctv.json` also has the email recipients. No passwords are in them. The cells are compressed, not encrypted: only the sheet's sharing protects them.
- **Setup:** two new spreadsheets with one tab named `Copy`, link sharing off. Share both with the account in `cctv.service_account_file` as Editor and each with its dashboard's viewers as Viewer. Put the two IDs under `[publish]`, run `sudo netmon check-config` and `sudo netmon publish`, then enable `netmon-publish.timer`. A blank ID is off. The CCTV source sheet is refused, and the account stays Viewer there.
- **Each round** sends the files that changed plus the time of the copy, in one request per sheet. After an error (exit code 1, reason in `logs/netmon-publish.log`) the next round sends the same files again. Exit code 2: another publish was running.
- **`sudo netmon publish --all`** sends every file again. Use it after someone changed or cleared the cells by hand: netmon remembers what it sent (`data/state/publish.json`) and does not read the sheet.
- **Access** has two places: the server list (`network_team`, `cctv.viewers`) and the sheet's sharing. Add or remove a person in both.
- **Ubuntu only:** `install-tasks.ps1` creates no Windows task for it.

## Install or update on Ubuntu

`deploy/setup-ubuntu.sh` installs or updates the code, the Python packages, the `netmon` command and the systemd units. Python must be 3.11 or newer.

```bash
sudo bash setup-ubuntu.sh <commit>           # 7 to 40 characters, already on GitHub; use this script from that same commit
bash setup-ubuntu.sh --render <folder>       # only write the command and the units into a folder, to look at them
```

What it does, in order: downloads the commit beside the running version, runs the unit tests as user `netmon`, writes the release number (the first 7 characters) to `collector/RELEASE`, swaps the new version in, writes the units. If a step before the swap fails, the running version is not changed. If a unit test fails, run it again first: one timing test has failed under load and passed on the rerun.

What it never does: enable, start or restart a service, or change `config.toml`, `/etc/netmon`, `tls`, `secrets`, `data` or any `*.service.d` drop-in. After it, by hand:

1. New server only: create `/opt/netmon/config.toml` from `config.example.toml` with the Linux paths, and `/etc/netmon/passwords.env`.
2. `sudo netmon check-config`. **Updating from a version before `[campus]`:** add that section to `config.toml` before running the script. The timed jobs use the new code from the swap on and stop with an error without it.
3. `sudo systemctl restart netmon-api`. The API runs the old code until then. Every start uses one login attempt on each NVR whose login is not on hold.
4. New server only: enable the timers it needs.

The script ends by printing the command that goes back to the previous version. Going back does not change the units back.

## Install on the collector host (Windows 10/11 or Windows Server)

A plain-language, step-by-step guide for the network team is kept in the network project (`network/runbooks/netmon-vm-setup.md`). Short version, in an elevated PowerShell. `<…>` values are placeholders.

1. **Service account.** Create a local account such as `svc-netmon` (Computer Management → Local Users). It runs the scheduled tasks and owns the stored passwords.
2. **Python 3.13 (64-bit)** from python.org, installed for all users.
3. **Install the collector.** Download this repository, then run from `collector\deploy`:
   ```powershell
   powershell -ExecutionPolicy Bypass -File .\setup-host.ps1 -ServiceAccount '<VM_NAME>\svc-netmon'
   ```
   This creates `C:\netmon` (code, Python packages, `config.toml` if missing, and the `C:\netmon\netmon` command) and restricts the folder to Administrators, SYSTEM and the service account.
4. **Config.** Edit `C:\netmon\config.toml`: subnets with institutes (`sweep = false` for whole institute ranges, plus the Nexus core IPs as `seeds`), switch credential set names and usernames, WLC IPs and username, and the `network_team` emails. Keep Windows paths in single quotes.
5. **Passwords** go into Windows Credential Manager under the service account (`runas /user:<VM_NAME>\svc-netmon powershell`):
   ```powershell
   C:\netmon\netmon set-password switch --set set1     # repeat for set2, set3
   C:\netmon\netmon set-password wlc
   C:\netmon\netmon check-config
   ```
6. **Certificate.** Either a self-signed certificate (each team member accepts a browser warning once):
   ```powershell
   C:\netmon\netmon make-cert --host netmon.somaiya.edu
   ```
   or a trusted wildcard certificate later: `C:\netmon\netmon import-pfx <PATH>.pfx`. Restart `netmon-api` after changing it.
7. **DNS:** an internal A record `netmon.somaiya.edu` → this VM.
8. **Firewall.** Allow the API port only from IT staff subnets:
   ```powershell
   New-NetFirewallRule -DisplayName "netmon API" -Direction Inbound -Protocol TCP -LocalPort 8443 -RemoteAddress <IT_STAFF_SUBNETS> -Action Allow
   ```
9. **Validate the parsers on real gear before go-live.** Capture one device of each model and each WLC. This is read-only and the output is saved under `data\captures` (never commit it):
   ```powershell
   C:\netmon\netmon capture --ip <SWITCH_IP>
   C:\netmon\netmon capture --wlc <WLC_IP>
   ```
   Check the printed summary: hostname, model, serial, neighbours, PoE and CPU. The SG/CBS/C1300 CDP, PoE and CPU parsers and the Aruba `show ap active` / `show ap lldp neighbors` parsers are tolerant custom parsers, so confirm them first.
10. **First run and scheduled tasks.** The service account needs the Windows right **Log on as a batch job**, or the tasks are registered but never start (`LastTaskResult 267011`). Grant it in `secpol.msc` (started from the elevated window) → Local Policies → User Rights Assignment. On a domain-joined host, pick the computer under *Locations…* to find a local account. `install-tasks.ps1` checks the right, starts `netmon-api`, and reports whether Windows actually launched it.
    ```powershell
    C:\netmon\netmon run
    .\install-tasks.ps1 -ServiceAccount '<VM_NAME>\svc-netmon'
    curl.exe -k https://localhost:8443/api/v1/health
    ```
    `install-tasks.ps1` registers `netmon-full-run`, `netmon-reach`, `netmon-uplinks`, `netmon-wlc`, `netmon-apsaver` and `netmon-api`. When updating an older install, re-run it elevated so `netmon-uplinks` and `netmon-wlc` are created, and restart `netmon-api`.
11. **Hub.** Add the server's address to its campuses in `site/config.js` (`campuses`, see the [main README](../README.md#campuses)) and publish (`dev` first).

### Commands added in this release

```powershell
C:\netmon\netmon fingerprint                  # read-only: SSH banner + web title of every collected switch model -> data\fingerprint.txt
C:\netmon\netmon uplinks                      # one uplink load round (the netmon-uplinks task runs this)
C:\netmon\netmon wlc                          # read the WLCs again now (the netmon-wlc task runs this every hour)
C:\netmon\netmon ntp-set --pilot --samples    # read-only: does the saved login work on one switch per model and firmware; saves cleaned output
C:\netmon\netmon ntp-set --all                # read-only: the same check on every access switch that needs NTP -> data\ntp\check-*.xlsx
C:\netmon\netmon ntp-set --institute NAME --apply --by NAME  # CHANGES switches: aging off, NTP, wait for sync, new login, save (also --ip IP ... or --all); needs [ntp] enabled = true
C:\netmon\netmon ntp-set --pilot --apply --by NAME      # the same on one switch per untested model and firmware (3 at a time)
C:\netmon\netmon ntp-set --check-pilot                  # 15 minutes after a pilot save: read the pilot switches again; a type that passes is then taken by normal runs
C:\netmon\netmon ntp-set --mark-tested "CBS350 3.5" --by NAME  # record a type that passed a pilot made by hand
C:\netmon\netmon forget --ip 10.0.0.5         # remove a Down or SSH-failed switch (example address); the page's Remove button does the same
```

`ntp-set` needs an `[ntp]` section with the NTP `servers` in `config.toml`. It sends show commands and pings, changes nothing, and lists the result per switch (OK so far, No admin rights, Password expired, Login failed, No saved login, Could not read). Ctrl+C stops it and keeps what was read.

The `--apply` options change production switches and are off until `[ntp] enabled = true` (default `false`). They need `--by NAME`, show the list and the exact lines first, and start only when the person types the number of switches. At most 30 switches per run, 5 at a time; no new switch after the first failure, after Ctrl+C or in the 45 minutes before a discovery run. Results: `data\ntp\apply-*.xlsx`, `data\ntp\<date>\<ip>.txt` and `data\audit.log`. A switch that needs a person stays open in a hold prompt (`r`, `t`, `close NAME`) and in `data\state\ntp-journal.json`.

Run `fingerprint` once after updating and before trusting the scan. If Nexus, SG, CBS or C1300 switches do not match the default Cisco patterns, add patterns to `cisco_ssh_banners` / `cisco_web_patterns` in `C:\netmon\config.toml`.

New `[collector]` settings (all optional; defaults shown): `poe_threshold = 75` (percent of PoE budget), `uplink_threshold = 75`, `uplink_fast_minutes = 10`, `uplink_slow_minutes = 30`, `uplink_workers = 16`, `scan_ports = [22, 443, 80]`, `cisco_ssh_banners = ["(?i)cisco"]`, `cisco_web_patterns = ["(?i)cisco"]`. The scan needs the collector host to be allowed tcp 22, 80 and 443 to every subnet with `sweep = true`; allow this before the first run.

### One switch, several IPs

A switch (or stack) that answers on more than one address is listed once. The collector keeps an identity map in `state/identity.json` (serial numbers, the main IP, every other IP seen). The main IP is the one in a `management_ranges` prefix when there is one, otherwise the first one that answered. The other IPs show as `+N` on the Switches row and in the details dialog, and are skipped in a full run ("Skipped (other IP)" on the Discovery tab); they are re-checked once a day in case they belong to a different switch. When the main IP stops answering but another IP does, the switch shows "Up · warning" instead of Down. Remove works on the whole switch (one button, every IP). The identity map can be deleted at any time: the next full run rebuilds it, logging in to every IP as it did before.

### Credential sets

Switches can use several read-only accounts. `switch_credential_sets` lists them in the order to try. For each switch the collector tries the set that worked last time first, then the others, and remembers the winner in `data\state\credentials.json` (set names only). A switch where every set fails is shown as "SSH authentication failed with all N credential sets". A new switch costs at most N−1 failed logins, once.

## CCTV dashboard

The CCTV page shows cameras and NVRs up or down, the NVR inventory, and everything down longer than `cctv.escalate_hours` (48). It runs inside `netmon-api` as a background thread (no extra scheduled task), every `poll_minutes`; **Check now** on the page wakes it early (one round at a time; requests are written to `audit.log`). `C:\netmon\netmon cctv` does one round by hand and prints a summary. Outputs: `data\cctv.json` (the page snapshot) and `data\cctv-status.json`. `cctv.source` picks where the device list comes from.

### Sheet mode (`source = "sheet"`): the CCTV Google Sheet is the master list

`netmon/cctv_sheet.py` reads the monitored tabs (only finished tabs) of the sheet `sheet_id`. **Which tabs:** an entity is monitored when its row in the Email Config tab has **Monitor = Yes** (Yes in any case; No or blank = not monitored; anything else = not monitored plus a Sheet problem). The column is found by a header that starts with "Monitor" (for example "Monitor" or "Monitor?") and does not contain "SPOC", "team", "email", "cc" or "escalat", so a column such as "Monitoring SPOC" stays an address column. The list is decided at each sheet read: (1) a Monitor column with at least one Yes gives those tabs, in sheet order; (2) a Monitor column with no Yes keeps the previous list (else `sheet_tabs`) and adds a Sheet problem, so clearing the column by accident never stops monitoring; (3) no Monitor column uses `sheet_tabs` from the VM config; if the column was in use before (header renamed or column deleted) a Sheet problem says so, and while `sheet_tabs` is empty the previous list is kept instead; (4) an unreadable Email Config tab keeps the previous list (else `sheet_tabs`). A Yes row naming a tab that does not exist (or the Email Config tab itself) is skipped with a Sheet problem and the other tabs are still read. `cctv.json` records the result in `rules.sheetTabs` and `rules.tabsFrom` (`email-config`, `previous`, `config`, `none`); the Connection tab and `netmon cctv` show it. `sheet_tabs` is optional when `email_config_tab` is set and is only the fallback until the column exists. The collector checks every device itself.

- **Reading the sheet:** a Google **service account** with the read-only Sheets scope (JWT bearer, no extra packages). Its JSON key is only on the collector host (`service_account_file`, default `C:\netmon\secrets\cctv-sheet.json`, readable by Administrators and the service account); the sheet is shared with the account's email as **Viewer**, and the Google Sheets API is enabled in its project. The sheet is re-read at most every `sheet_minutes` (15); if a read fails, the last good copy is used and the page says so.
- **Rows:** in each tab the header row is the first row with an `IP` cell. Columns: `Location`, `Device Type` or `Particulars`, `IP`, and when present `Model`, `Serial No.`, `Warranty`, `Date of Expiry`, `Status`. A type containing "NVR" is an NVR; camera/CCTV/dome/bullet/PTZ is a camera; HDD rows are skipped. A camera is linked to the nearest NVR row above it in its tab. The tab name is the entity. Rows with a bad or duplicate IP, a blank or unknown type are not monitored and are listed on the page under **Sheet problems** with tab and row.
- **Shared tabs:** `shared_tabs` (default empty) names tabs that list cameras also listed in their own entity's tab, such as a security team's tab of common entrances and roads. An IP in one entity tab and one shared tab is not a duplicate: it is pinged once and counted once in the campus totals, but shown under both tabs (the Cameras table says "also <tab>"), and both entities get its emails and daily-report lines. Recorded on one NVR of each tab is not "Recorded twice". An IP in two entity tabs, or twice in one tab, is still a sheet problem.
- **Up/down:** ICMP echo from the collector (`check = "ping"`; Windows `IcmpSendEcho`, no admin rights needed) or a TCP connect to `tcp_ports` (`check = "tcp"`, default 80 and 554), `check_tries` attempts (default 5, all sent, one after another) with `check_timeout_ms` each, `check_workers` devices in parallel. A device is **up** when at least `check_up_percent` (default 80) of its attempts answer, so 4 of 5; fewer is **down**. The page shows the replies (e.g. `3/5`) when some but not all answered. The collector host needs ICMP (or those ports) to the camera and NVR subnets.
- **Down since:** the collector's own history (`data\state\cctv-reach.json`): "observed" (exact to one round) when a device that answered earlier stops answering; "at least since" when it was already down the first time it was checked.
- **Setup:** copy the key to `service_account_file`, set `source`, `sheet_id` and `viewers` in `[cctv]` (and `sheet_tabs` only if the Email Config tab has no Monitor column yet), run `C:\netmon\netmon check-config` and `C:\netmon\netmon cctv`, then restart `netmon-api`.

### Campuses (`[campus]`)

Several servers can read the same sheet. The sheet says which campus an entity is on; `config.toml` says which campuses a server checks. A server reads, pings and emails about only its own entities (`netmon/campus.py`).

**In the sheet**

- A tab named `Campuses` with the header `Code | Name`, one row per campus. Codes are 2 to 12 letters, digits or `-`.
- A column with the header `Campus` (exactly) in the Email Config tab, holding one code per entity.

**In `config.toml`**

```toml
[campus]
serves = ["<CODE>"]          # required in sheet mode, no default; may be several codes
report_unassigned = true     # on exactly one server
```

List each code on **one** server only, or two servers email about the same entity. A change to `serves` needs a restart of `netmon-api` and counts from its first round.

| Entity with Monitor = Yes | Result |
|---|---|
| Code in `serves` | Checked and emailed by this server |
| Another code from the Campuses tab | Left to its own server; nothing is reported here |
| Blank or unknown code | Not checked anywhere; the `report_unassigned` server lists it as a sheet problem |
| Campus column or Campuses tab missing or unreadable | The last good list is kept and the problem is reported. A server that never had a good list checks nothing and says so |

Good to know:

- A code in `serves` that is not in the Campuses tab is always reported.
- An entity listed in `cctv.sheet_tabs` without a campus is reported while that list is in use.
- Setting a server's last entity to Monitor = No stops its checks. The previous list is kept only when no entity on any campus is marked Yes.
- After a change to `serves`, the recording check waits until a camera check with the new campuses has finished, so it never logs in to another server's NVRs.
- **Not reported by the collector:** an entity whose code is in the Campuses tab but in no server's `serves`. The CCTV page shows such a campus as "not loaded" only if it is listed in `site/config.js`. Set up the server before giving entities its code.
- When an entity moves to another campus, each server sees it at its next sheet read, so for up to `sheet_minutes` (15) both or neither may check it. **Check now** on both servers ends that at once.
- System emails say which server they are from: `[CCTV <CODE>] Monitoring problems to fix`. Entity emails do not change.
- `cctv.json` carries `campus` on every device and sheet problem, `campuses` and `entityCampus`. `/api/v1/me` and `/api/v1/cctv/me` carry `campuses` and `release`.
- One server cannot check two campuses that use the same addresses: a repeated IP on one server is a sheet problem. On different servers it is fine.

### Emails (sheet mode, `netmon/cctv_mail.py`)

Sent as `mail_from` (itsurveillance@somaiya.edu). **Each entity's switch and all recipients are in the sheet's `email_config_tab`** ("Email Config"), read separately from the camera tabs, so a missing or broken email tab never stops monitoring (emails just count as Off):

```text
Institute Name | Emails | IT SPOC | CC | CC | Escalation   <- header row; labels may repeat; one address per cell
VTI            | Test   | spoc@...| cc@...| partner@... | head@...
```

**Emails** (header `Emails`, also `Email switch`, `Emails switch` or `Email alerts`) is one switch per entity, case and surrounding spaces ignored: **Off** = nothing is sent for that entity (its outages are still remembered, so switching it on later sends no old news, and its mails still waiting are dropped); **Test** = everything only to `email_team`, with "[TEST]" and the would-be recipients in the text; **On** = the real recipients. A blank cell or no Emails column means Test; any other value, or two switch columns that disagree, means Test plus a sheet problem, so a mistake never mails anyone outside the team. An unreadable tab means Off. On the Connection tab an entity is **Live** (On) or **Trial (Test)** / **Trial (Off)**. The old A1 `Emails | On` switch row is no longer used: if it is still there it is ignored and listed as a sheet problem until it is deleted. Switching an entity from Test to On does not resend escalations already sent in Test; its next daily report shows everything down.

`Institute Name` is the monitored tab's name. **IT SPOC** and **Vendor** / **Partner** cells are To; **CC** and **SVV IT SPOC** cells are Cc; a header starting with `To ` or `CC ` decides instead (e.g. `To SVV IT SPOC`); **Escalation** cells are added only to escalations. `email_team` (its own list under `[cctv]`; it never falls back to `server.network_team`, which is only dashboard access) gets every Test mail and is copied on urgent mails and escalations; if it is empty, those go to nobody (check-config warns). The daily system-problem mail and the "stopped checking" mail go To `system_to` (blank = `email_team`) and Cc `system_cc`, never marked [TEST], and are not sent when every entity is Off. The subject of both names the server, e.g. `[CCTV <CODE>] Monitoring problems to fix`. Cells that are not one valid address, columns without a known header, duplicate entities and monitored entities without an IT SPOC are listed as sheet problems (tab "Email Config").

| Email | When | To |
|---|---|---|
| NVR down / back up | an NVR fails `nvr_down_checks` (2) rounds in a row; back up when it answers again | site + team |
| Cameras down at once / back up | ≥ `mass_down_min` (5) cameras, or ≥ `mass_down_fraction` (half) of a site, go down in one round; back up when ≥ 80 % answer | site + team |
| Daily site report | at `digest_time` (09:00 IST), per site, only if something is down or changed since the last report; single camera outages are only reported here | site |
| Escalation | once when a device passes `escalate_hours` (48 h) down, once more after `escalate_again_days` (7) | site + Escalation + team |
| Monitoring problems | with the daily reports, if the sheet could not be re-read or has problems; and once a day after an hour of failed rounds | team |

- **No floods, no repeats:** what was mailed per outage is kept in `data\state\cctv-mail.json`, so restarts never resend. Devices already down when an entity is first seen or emails are first evaluated, and anything that happened while its entity was Off, never produce urgent mails; they appear in the next daily report. More than `urgent_per_site_hour` (4) urgent mails for one entity in an hour are held for the daily report.
- **Sending:** SMTP with STARTTLS to `smtp_host:smtp_port`, as `smtp_username` with its password from Credential Manager (`C:\netmon\netmon set-password smtp`, e.g. a Google app password for itsurveillance@somaiya.edu), or without login through a relay that allows this host (`smtp-relay.gmail.com`). Mails that cannot be sent wait in an outbox and are retried each round for 24 hours; the page's Connection tab shows Live / Trial (Test) / Trial (Off) per entity with the counts, last sent, waiting mails, the last error and the recipients per entity. Switching an entity Off (or renaming or deleting its row) drops its mails still waiting, and a mail written for its real recipients is dropped once the entity is no longer On; system mails waiting are dropped only when every entity is Off. "Back up" mails follow only a "down" mail that was actually sent (Test or On).
- **Try the mail route** before turning an entity to Test or On: `C:\netmon\netmon cctv-mail-test --to you@somaiya.edu` (ignores the Emails switches).
- Mails are plain text: site, location, device type, NVR, IP, since when, and the dashboard link.

### Recording check (`recording_check`, `netmon/cctv_recording.py`, sheet mode)

Off by default. When on, `netmon-api` runs a second background thread every `recording_minutes` that logs in to each NVR **read-only** (Dahua RPC2; never HTTP Basic, never CGI) and judges whether every camera in the sheet recorded in the last `recording_window_hours`: OK, gaps (longer than `recording_gap_minutes`), not recording, motion only, or outside the recording hours given in the Email Config tab. It also reads each NVR's retention (once a day from `retention_time` IST, looking back `retention_search_days`; the recording searches of all channels go first, retention uses what is left of the NVR's 15-minute budget and goes on in the next round where it stopped, and stops early once a channel holds 30+ days), disk state and clock. The CCTV page shows the result (Cameras and NVRs columns, a Recording tab, three Overview tiles, a Connection block) and the daily report lists it; a fault that lasts `recording_escalate_days` is escalated once.

Config keys under `[cctv]` (all optional; defaults):

| Key | Default |
|---|---|
| `recording_check` | `false` |
| `nvr_username` | `"svvmonitor"` (password: `C:\netmon\netmon set-password nvr`, stored in Credential Manager, never in the config) |
| `nvr_port` | `80` |
| `recording_minutes` | `60` |
| `recording_window_hours` | `24` |
| `recording_gap_minutes` | `120` |
| `retention_min_days` | `15` |
| `retention_time` | `"07:00"` |
| `retention_search_days` | `30` |
| `recording_escalate_days` | `7` |
| `clock_tolerance_minutes` | `2` |
| `recording_workers` | `4` |
| `nvr_timeout_s` | `20` |
| `nvr_search_timeout_s` | `60` |
| `report_rows_max` | `0` (all rows) |

- **One-off round:** `C:\netmon\netmon cctv-recording` runs one round by hand and prints a summary, for checking a new setup. It is separate from the API: it does **not** share the API's login pause (the in-memory memory of an NVR that refused the password), so run it once, not in a loop; repeated logins with a wrong password could lock the NVR account.
- **Login refused / paused:** an NVR that refuses the login is paused (no more logins to it) until the stored NVR password changes or `netmon-api` restarts. Fix: check `svvmonitor` on that NVR, then run `C:\netmon\netmon set-password nvr` (or restart `netmon-api` if the password did not change, e.g. the account was only unlocked or its rights fixed on the NVR).
- **Files written** (in `data\`): `cctv-recording.json` (the last result, merged into `cctv.json` for the page), `cctv-recording-status.json` (last attempt: time, ok, error) and `state\cctv-recording.json` (fault days and daily retention). A result older than 3 x `recording_minutes` is never judged from: every camera shows "not-checked" and the page and the page's Connection tab says since when.
- **Rollback:** set `recording_check = false` under `[cctv]` and restart `netmon-api`. The page then hides the Recording tab and columns; the data files are left in place and ignored.

### SolarWinds mode (`source = "solarwinds"`)

SolarWinds already polls these devices; `netmon/cctv.py` only reads its results through the SolarWinds Information Service (`https://<host>:17774/SolarWinds/InformationService/v3/Json/Query`) with a **read-only** SolarWinds account. Every statement is checked to be a SWQL `SELECT` before it is sent.

- **Which nodes are cameras/NVRs** (SolarWinds has no built-in camera type): the node custom property `type_property` (`Device_Type`) in `nvr_types` / `camera_types`; else, untagged, a name matching `nvr_name_pattern` is an NVR; else, untagged, an IP in `camera_ranges` is a camera. A node tagged as anything else (e.g. `SWITCH`) is never a camera. Institute: the `institute_property` (`InstituteName`) or the matching `[[subnets]]` institute.
- **Down since:** the last SolarWinds node-down event (`Orion.Events`, EventType 1, UTC). SolarWinds keeps about 30 days of events; older outages show as "before <oldest event>" and count as escalated. If events cannot be read, the first read that saw it down is used ("at least since"). Kept in `data\state\cctv-state.json`.
- **Not in SolarWinds:** with `ipam_ranges` set, live IPs that SolarWinds IPAM sees in those CCTV subnets but that are not SolarWinds nodes (checked at most hourly).
- **Certificate:** SWIS usually has a self-signed certificate. Its SHA-256 fingerprint is pinned: `solarwinds_cert_sha256`, or else the one seen first (`data\state\solarwinds-cert.json`; delete it after SolarWinds renews its certificate).
- **Setup:** fill `[cctv]` in `config.toml` (see `config.example.toml`), then as the service account `C:\netmon\netmon set-password solarwinds`, `C:\netmon\netmon cctv` (test read), and restart `netmon-api`. The collector host needs TCP 17774 to the SolarWinds main polling engine.
**Either mode:** no check that video was recorded: ping and SolarWinds only show that a device answers. Emails exist only in sheet mode.

## Access control

The page sends the hub's shared Google access token as `Authorization: Bearer`. The API:

1. checks it with Google `tokeninfo` (sent in the POST body). It must be issued to the hub's OAuth client ID, have a verified email, an allowed domain, and time left;
2. requires the email to be in `server.network_team` for the network routes (`/api/v1/*`), or in `cctv.viewers` for the CCTV routes (`/api/v1/cctv/me`, `status`, `snapshot`, `POST refresh`). The two lists are separate: one gives no access to the other dashboard;
3. caches a successful check for at most 5 minutes, keyed by a SHA-256 hash of the token. Tokens are never logged or written to disk;
4. answers CORS only for `server.allowed_origins` (the hub origin), including the Private Network Access preflight.

The token also carries the hub's read-only Sheets scope, because the hub shares one session. The API only forwards it to Google `tokeninfo`. `audit.log` records every Run now, switch refresh and CCTV read request with the requester's email.

## Data handling

`data_dir` holds switch names, IPs, serials and topology, and camera/NVR names and IPs: treat it as internal. With `[publish]` set, part of it is also in two private Google Sheets (see [Off-campus copy](#off-campus-copy-publish-netmonpublishpy)). Snapshots, reports and captures are pruned after `keep_days`. Lost links stay flagged until they age out. Back up `config.toml`; `data_dir` can be rebuilt by running the collector.

## Development

```sh
cd collector
python -m venv .venv && .venv/bin/pip install -r requirements.txt   # Windows: .venv\Scripts\pip
python -m unittest discover -s tests -t .
python -m netmon --config <test-config.toml> serve --dev-http        # plain HTTP on 127.0.0.1 only
```

Tests use only synthetic fixtures (`tests/fixtures.py`). Never paste real captures into the repository; it is public.
