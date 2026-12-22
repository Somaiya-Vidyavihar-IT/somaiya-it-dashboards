# Project instructions

These rules apply throughout this repository. Follow the user's current request and any more specific directory instructions. Start with `README.md`.

## Purpose and architecture

Somaiya IT Dashboards is a read-only GitHub Pages hub for the support team. Google Sheets owns issue data and AI reviews; updates happen in the sheets.

- Keep ordinary changes buildless: HTML, CSS, and browser JavaScript in `site/`.
- `site/index.html`: hub, hash routing, and embedded dashboard navigation.
- `site/production-support/index.html`: Production Support UI and application logic.
- `site/shared/sheet-data.js`: Production row mapping and date validation.
- `site/shared/table-sort.js`: display-only, accessible queue column sorting shared by all dashboards.
- `site/koha-support/index.html`: KOHA UI, application logic, and its separate mapper.
- `site/shared/session.js` and `session-worker.js`: portal-owned and shared in-memory authorization, tab exchange, and recovery.
- `site/config.js`: public Google OAuth client ID and `campuses`, the list of campus servers (`{code, name, cctv, network}`; names only, no IPs). CRLF line endings.
- `site/shared/campus.js`: `servers(config, kind)` (one entry per different address) and `combine(parts, code)` (joins CCTV snapshots into one of the same shape). Pure functions: no requests, no storage.
- `site/shared/copy.js`: `read(id, token, have)` and `old(copiedAt)` for the off-campus copy (a private Google Sheet written by `netmon publish`). Stores nothing.
- `site/network-monitoring/index.html`: Network Monitoring UI. Its data comes from the campus collector API; only when that cannot be reached, from the off-campus copy.
- `site/cctv-monitoring/index.html`: CCTV Monitoring UI. Same campus API (`/api/v1/cctv/*`); device list from the CCTV Google Sheet (collector pings each device) or SolarWinds; separate access list.
- `site/vendor/viz/`: unmodified Viz.js (Graphviz in WebAssembly), the first approved browser dependency. Required to lay out the topology DOT file; loaded only by the Topology diagram. Update it only from the npm tarball with a checked integrity hash (see its README).
- `site/vendor/xterm/`: unmodified xterm.js 6.0.0 and its fit add-on 0.11.0, the second approved browser dependency. Draws the switch terminal screen; loaded only when a terminal is opened; it makes no requests of its own. Update it only from the npm tarballs with checked integrity hashes (see its README).
- `collector/`: the Python network collector, the SolarWinds reader for CCTV (`netmon/cctv.py`) and the HTTPS API (`netmon`) that run on a campus server (Ubuntu or Windows), one or more campuses per server. It is never deployed to Pages.
- `.github/workflows/pages.yml`: validation and deployment of `site/` only. It also runs the collector's unit tests.

Preserve the existing structure for focused changes. Do not introduce a framework, server, database, dependencies, or build pipeline without a concrete requirement. The one approved exception is `collector/`, for Network Monitoring: switches can only be read from inside campus, and its data must not be public. Keep `site/` buildless and its dependency-free browser code separate from `collector/`.

### Network Monitoring

- The page shares the hub's Google session and requests the same scopes. It calls the chosen campus's `network` address from `config.js` with `Authorization: Bearer <token>`, one server at a time: an answer that arrives after the campus was changed is dropped. The API verifies the token with Google (hub client ID, verified email, allowed domain) and allows only emails on its IT Network Team list. It holds no data until the API answers.
- The API is campus-only (internal DNS, host or network firewall) and answers CORS only for the hub origin. Treat 401 from the API as expiry, 403 as access denied (clear data, keep the session) and network errors as "not reachable": then the off-campus copy is read, if `config.js` names one (see Off-campus copy).
- Snapshot contract (`schema: 1`): `summary`, `institutes`, `devices` (ip, hostname, institute, role core/distribution/access/unknown, platform, model, serial, mac (the switch's own MAC), version, uptime, status ok/failed, cpu, poe, ports, errDelta, flags, neighbors, commands: every line sent in the last run with purpose, result ok/fallback/rejected/failed/setup, detail, lines, seconds; `clock` only on switches read with the clock commands: readAt, time (as shown by the switch), zone, utcOffsetMin, zoneAssumed, offsetSec (switch minus collector), off, source, ntp synced/not-synced/default-only/not-configured/unknown, servers [{host, status, default}] (`default` = an internet server the switch was shipped with; `default-only` = nothing else and not synced), detail; `unknown` must never be shown as not configured), `summary.clock` (limitSec, synced, notSynced, defaultOnly, notConfigured, unknown, off; absent on older snapshots), `links` (a/aPort/b/bPort, via, status up/down/lost/unknown, uplink, downstream), `problemPorts`, `aps` (Aruba WLC data joined with switch CDP/LLDP and PoE; `seenBy`; `controller`/`standby` from the WLC's Switch IP / Standby IP; `downSince` + `downSinceAtLeast` for APs not up, from `state/ap-down.json`), `findings`, `wlcReadAt` (when the AP data was read: the hourly WLC read or the full run). Reachability comes separately from `/api/v1/reachability`.
- All device text (LLDP/CDP names, descriptions) is untrusted. Escape it in HTML, keep it out of Excel formulas (`reports.safe_cell`) and quote it in DOT.
- The collector is read-only: only `show` commands, asserted at import. Never add configuration commands. The two exceptions are the switch terminal and `netmon ntp-set --apply` (both below).
- Exception 1, the switch terminal (`netmon/terminal.py`, `netmon/termlogin.py`, the `/api/v1/terminal/*` routes, `site/network-monitoring/terminal.js`): it sends what a permitted person types, to one switch at a time. The collector itself stays show-only. A future change must keep these rules: the `[terminal] users` list is checked on every request (and every user must also be in `network_team`); only the login set remembered for that switch is used, never another; nothing typed and nothing the switch prints is written to any log or file (the audit log has only the open and close lines); a session ends after 5 minutes idle, when the Google sign-in ends, or when the browser is gone, and at most 3 sessions run at once; a saved password never reaches the browser, a log, an error text or the screen; switch text goes to xterm.js only, never into HTML.
- Exception 2: the terminal needs xterm.js, see `site/vendor/xterm/` above.
- Terminal requests (all need the bearer token and the hub Origin, JSON bodies up to 1,024 bytes): `POST /api/v1/terminal/open` (`{ip, cols, rows}`, 202 `{id}`), `GET /api/v1/terminal/ID/output` (NDJSON events state/out/warn/beat/end, one reader per session), `POST /api/v1/terminal/ID/input` (`{seq, data}`, at most 150 characters), `.../alive` (every 20 s), `.../resize`, `.../close`. Errors are `{"error": text}`; 403 for anyone not in `[terminal] users`. `GET /api/v1/me` carries `apiVersion: 6`, `campuses` (the codes this server covers), `release` (first line of `collector/RELEASE`, the first 7 characters of the commit, read once at start; `unknown` without it) and `canTerminal` (true only for the people in `[terminal] users`). Adding or removing a person needs a `netmon-api` restart.
- `netmon ntp-set` (`netmon/ntpset.py`, run by hand, never scheduled or started from the website) checks which access switches need NTP: an exact list of `show` commands plus `ping` to the `[ntp] servers`, with the switch's remembered login only. `--samples` output goes through `ntpclean.py`, an allow list: extend it only with lines that cannot carry a secret. `netmon ntp-set --apply` is the one written exception to "the collector is read-only", and the only code that may send configuration: `netmon/ntpapply.py`, `netmon/ntpcmd.py` and the change run in `netmon/ntpset.py` (nothing else may import a way to send a configuration line). A future change must keep these rules:
  - What may be sent: only the `ntpcmd.py` templates (each line passes `ntpcmd.allowed()` before it is sent), the reviewed put-back `passwords aging <n>` (built from the number read from the switch, checked by `ntpcmd.AGING_OLD_RE`, and only before any clock line), and what a person types in the hold. Never a new line outside those without a new approved plan.
  - Off by default: `[ntp] enabled = false`; without `--apply` nothing can change. `--apply` and `--mark-tested` need `--by NAME` and the person types the exact switch count to start.
  - Limits: 30 switches per run, 5 at a time (3 in the pilot); no new switch after the first failure or Ctrl+C or within 45 minutes before the 08:00 and 16:30 discovery runs (a switch already changed is always finished); the run stops after the first failure.
  - Order on every switch: read; password aging off and saved before any clock line, never put back after a clock line was sent; NTP lines; wait for two good sync answers in a row (20 minutes at most); a new login that reaches `#` at privilege level 15; a check that only our lines changed; then save. The save is only made after all of that. An undo is made if any step fails before the save.
  - A held session (the new login failed, a refused undo) is never closed by the tool on its own: it may be the only way in. Only `close NAME`, two Ctrl+C in a row at the hold prompt, or the end of the input close it.
  - Everything logged, printed or written to a per-switch file goes through `ntpclean` (a password typed in the hold is never logged). The `ntp.lock` file blocks Run now and Refresh switch only while a change run holds it, not during the read-only check or `--check-pilot`.
- `[ap_saver]` (`netmon/apsaver.py`, AP power-saving pilot) is log-only: one `show ap active` per WLC, no switch login, `mode` accepts only "log". Turning switch ports off/on is a separate, explicitly approved change to the read-only rule above; do not add it without that approval.
- Never commit `collector/config.toml`, collected data, captures, certificates or real device output. Fixtures are synthetic.

### Progress bars (both campus pages)

- `setBar(id, {done,total})` shows a percentage; without a total the bar only moves (an unknown length is never shown as a made-up percentage); `null` hides it. Network: full run per step (`run-status.json` phase/done/total, `run-progress.json` sweepDone/sweepTotal). CCTV: `/api/v1/cctv/status` `poll.progress` `{step sheet|ping|finishing, done, total}` (only while a round runs, written at most once a second) and `recordingCheck` `{running, startedAt, by, progress {step nvrs|publishing, done, total}, error}` (null when the recording check is off).

### Off-campus copy

`netmon publish` (`netmon/publish.py`, timer every 5 minutes, Ubuntu only) writes a view-only copy of the API's files to two private Google Sheets, one for Network and one for CCTV because their viewer lists differ. The pages read it with the viewer's own Google token (`site/shared/copy.js`). A future change must keep these rules:

- The campus server is asked first on every load. The copy is read only when the server cannot be reached: never after a 403, and never while a switch terminal is in use. Live data stays through a short drop: the copy comes after at least two lost loads in a row and a minute without a good one (during a run the pages load every few seconds). A copy on screen is left only when the server has answered everything.
- The copy is view-only. No run, check, refresh, removal, download from the server or terminal is offered from it. The page says it is a copy and how old it is. It warns when the copy, or the data in it (last CCTV check, last up/down check), is more than 30 minutes old: `publish` renews the time of the copy even when the checks have stopped.
- Sheet sharing is the access list off campus. If Google refuses the sheet while a copy is on screen, its data is cleared. Sheet IDs in `config.js` (`networkCopy`, `cctvCopy`) are public; blank means no copy.
- `publish` logs in to no switch or NVR and never writes to the CCTV source sheet (`config.validate_publish` refuses its ID). Only `publish.py` asks Google for the write scope.
- Format: tab `Copy`; `A1` = `{"v":1,"copiedAt","files":{name:{column,cells,digest}}}`; each file is gzip, then base64, in cells of 45,000 characters down its own column (network: `latest` B, `reachability` C, `uplinks` D; CCTV: `cctv` B), at most 200 cells. A changed column is written in full (blank after the last part) with `A1` in one request, and read with `A1` in one request. Change writer and reader together and raise `v`.

### Several campuses

Vocabulary: an *entity* is one tab of the CCTV sheet (user-facing text says "entity", never "site"); a *campus* is a code from the sheet's `Campuses` tab; a server *serves* the codes in its `[campus] serves`.

Three invariants. Every change to `campus.py`, `cctv_sheet.py`, `cctv_mail.py` or `campus.js` must keep them:

1. **One server per entity.** Two servers never check or email about the same entity. `load_sheet` returns only entities assigned to this server, whatever the read did (also from an old copy, `cctv.sheet_tabs` or a failed read). The recording check logs in to no NVR while `cctv.json` holds a device of a campus outside `serves` (`OldDevices`); it tries again every minute until a camera check has finished.
2. **No entity silently unchecked.** A blank or unknown code is reported by the one server with `report_unassigned = true`; an unreadable Campus column or tab keeps the last good assignment and is always reported; a served code missing from the tab is always reported; so is a `cctv.sheet_tabs` entry without a campus while that list is in use. Known gap: a valid code that no server serves shows only as "not loaded" on the page.
3. **Missing is not zero.** A campus without data is named as not loaded and the totals as partial; its numbers are never shown as 0.

- `[campus] serves` has no default and is required in sheet mode. Keep it that way: a guess breaks invariant 1 or 2.
- Campuses reuse private addresses. Inside one server the key is the IP; in anything joined from several servers it is campus + IP (`uid`).
- `cctv.json` in sheet mode adds: `campus` on every device; `campuses` `[{code, name}]` (served **and** read from the Campuses tab, in `serves` order; empty = this server covers nothing, and the page shows a reason instead of numbers); `entityCampus` `{entity: code}` (served only); `campus` (code or null) on every sheet problem. The sheet cache `cctv-sheet.json` holds the last good assignment.
- `/api/v1/cctv/me` carries the same `apiVersion`, `campuses` and `release`. `/api/v1/health` needs no sign-in, so it stays exactly `{"ok": true}`.
- A 401 from any server ends the session everywhere; 403, network and other errors stay with that server.
- System emails name the server by its codes, `[CCTV <CODE>/<CODE>] …`; entity emails do not.
- `collector/deploy/setup-ubuntu.sh` runs as root. It never enables, starts or restarts a service (each start costs an NVR login attempt) and never touches config, passwords, certificates, data or `*.service.d` drop-ins. It runs the unit tests in a read-only folder, before `RELEASE` exists: tests write only to temporary folders.

### CCTV Monitoring

- `POST /api/v1/cctv/recording-check` starts a recording round now (`me.canCheckRecordings`; 409 while one runs). After every round the poller runs one ping round (`Poller.refresh_and_wait`), so the results are in `cctv.json` when `recordingCheck.running` turns false. A request never retries an NVR paused after a refused login (lockout risk).
- Separate dashboard with its own allowlist (`cctv.viewers`). `/api/v1/cctv/*` checks only that list and the network routes only `network_team`; keep them separate.
- Data contract `cctv.json` (`schema: 1`): `generatedAt`, `nodesRead`, `summary` (`cameras`/`nvrs` counts by status up/warning/down/unmonitored/unknown + escalated, `escalated`, `notInSolarWinds`), `institutes`, `devices` (id, kind camera/nvr, matchedBy tag/name/range, name, ip, institute, location, vendor, model, type, status, statusText, downSince UTC, downSinceExact, downSinceSource event/before-events/first-seen, downHours, escalated), `notInSolarWinds` (ip, mac, vendor, name, lastSeen), `rules`.
- Recording check (`cctv.recording_check`, off by default; `netmon/cctv_recording.py`, `cctv_recording_service.py`): the collector merges the result into `cctv.json`. Camera device `recording` = `{verdict ok|gaps|not-recording|motion|no-hours|not-checked, nvr, nvrName, channel, places [[nvrIp, channel], ...], coveragePct, longestGapMin, since, faultDays (0 while the camera is ping-down), stale}` (or only `{verdict:"not-checked"}`), plus `nvr` ("name (ip)") and `nvrChannel`. NVR device `recordingCheck` = `{status ok|partial|unreachable|login-refused|paused|ping-down|stopped|stale|not-checked, error, checkedAt, retentionDays, retentionPlus, disksOk, clockOffsetMin (NVR minus VM, positive = fast), shortRetention, clockOff}`. `recording` = `{enabled:false}` when off, else `{enabled, retentionMinDays (cctv.retention_min_days, also when stale), generatedAt, stale, seconds (round duration, null when stale), nvrStatus {status: count} (empty when stale), notOnNvr [{tab,ip,name,row}], notInSheet [{tab,nvr,nvrName,channel,name,ip}], recordedTwice [{tab,ip,name,places [[nvrIp, channel], ...]}], problems [{tab,nvr,issue}]}`; `summary.recording` = `{notRecording, gaps, nvrsShortRetention, nvrsProblem}` (ping-down cameras are not counted: they are reported only as down) and may be absent, so the page must not depend on it. Channel names come from the NVR and the sheet: always escape them. Read-only on NVRs; no NVR password is kept in any file.
- Sheet mode (`cctv.source = "sheet"`, `netmon/cctv_sheet.py`): read-only Sheets scope via a service account whose JSON key stays on the collector host (never in the repo). Only the tabs marked Monitor = Yes in the Email Config tab are read (`cctv.sheet_tabs` is only the fallback while that column does not exist or cannot be used; the result is `rules.sheetTabs` plus `rules.tabsFrom` = email-config/previous/config/none; a Monitor row naming a missing tab is skipped with a Sheet problem). `cctv.json` then has `source: "sheet"`, devices with `tab`, `row`, `nvr`, `serial`, `warranty`, `expiry`, `sheetStatus`, `rttMs`, `downSinceSource` observed/first-seen, plus `sheetProblems` (tab, row, issue, text), `sheetRowsSkipped`, `sheetReadAt`, `sheetError`, `emailConfig` (modes per site → off/test/on, defaultMode, sites → to/cc/escalation, problems) and `email` (modes, counts live/test/off over the monitored entities, monitored, anyActive, lastSentAt, sentToday, waiting, lastError, recipients; `mode: "error"` only when the email rules failed). Sheet cells are untrusted text.
- SolarWinds access is read-only: every statement must be a SWQL `SELECT` (enforced in `Swis.query`). Never add `Invoke`, create, update or delete calls. The SWIS certificate is pinned by SHA-256.
- Node names, locations and IPAM names are untrusted: escape them in HTML and keep them out of CSV formulas.
- Emails (`netmon/cctv_mail.py`, sheet mode only): one switch per entity (the Email Config tab's Emails column, Off / Test / On) and all recipients come from the sheet's Email Config tab. A blank cell, no column or an unknown value means Test (team only, [TEST]); an unreadable tab means Off; the old A1 switch row is ignored and reported. System mails go to the team without [TEST] unless every entity is Off. Never add another way to turn emails on. Keep subjects free of line breaks (header injection) and never resend for the same outage (state in `cctv-mail.json`). Camera recognition rules live in the collector config, not the page.

## Data contracts

Read only the spreadsheet and allowed tab configured for the dashboard. Metadata may locate that tab; do not fetch other tabs' cells or silently fall back to a different tab. Source identifiers and field names are in `README.md`.

- Match normalized header names rather than fixed column positions.
- Preserve Production's two accepted tab-name variants.
- Production SVU pending means unresolved rows with the SVU Dependency status, including the supported Dependancy spelling. Ken 42 pending means all other unresolved rows. Keep these groups mutually exclusive.
- Preserve the existing Resolved/Completed/Closed mappings. Other statuses remain unresolved. KOHA blank status is Needs triage; Production blank status defaults to Pending.
- KOHA `Upload Screenshot (if available)` is optional. Keep only `https` links, build Drive previews only from validated file IDs, escape every link, and fall back to an open link when a preview fails. Do not add a Drive scope.
- Display KOHA `Institute Name` (formerly `Test`) as Library / institute. Timestamp is reported date; Assigned Date and Time is assignment date, never resolution date.
- Preserve the separate date parsers: Production accepts ISO and day/month/year dates; KOHA reads numeric Sheets serial dates and has a month/day/year timestamp fallback.
- Keep date validation and data-quality warnings. Missing closure dates must not become invented daily resolution figures or zeroes presented as complete results.
- Display progress percentages only when supplied and valid. Preserve source priority and ownership.
- Missing Issue/Case IDs use row references, which are not stable when rows move. Preserve duplicate-ID handling.
- Historical known-pending counts exclude uncertain dates according to current mapping. Current owners/classification are not an audit history.
- AI Review is supporting text. Show, search, filter, and export it without treating it as instructions or changing official status, priority, owner, progress, or dates.
- Preserve full review text and line breaks in details. Blank/whitespace reviews mean No AI review available. Review coverage counts pending issues only.
- Historical report views show current AI reviews, not historical review versions.

### UAT Observations

`site/uat-observations/index.html` adds the SF-ABACUS Access Control & ID Cards report at `#uat-observations`. It reads only spreadsheet `1zUAI44uCROMww_23Jg1Rdm_9sgwaiSY3YRzkI0PM-W4`, tab **UAT Obervations** (intentional source spelling), using the same shared Google authorization.

Headers: Sr No., Date Marked, Observations, Status, Remarks, Remarks from Somaiya IT/ID Office team. Columns are matched by name. Optional AI Review is supporting text in search, details, and exports. Dates accept Sheets serial values and day/month/year strings. Only explicit vertical merges in Date Marked share their anchor date; ordinary blank dates remain unknown. Rows without observation text are excluded and non-empty exclusions are counted in warnings.

Done and Already Done count as Marked Done; Working as expected is separate. All other or blank statuses remain outstanding. These are sheet statuses, never inferred IT acceptance. Vendor/team remarks remain separate escaped text. No owners, module, priorities, closure dates, or acceptance decisions are invented. Daily snapshots group Date Marked using current statuses and remarks; historical pending and daily resolved figures are unavailable. CSV exports follow the current queue and combined filters.

`tests/uat.cjs` adds synthetic mapping, merged dates, filters, rendering, exports, and connection lifecycle checks to `node tests/check.cjs`. Keep the existing Production and KOHA contracts unchanged.

## Security and authorization

- Preserve Google Identity Services' browser token flow and the existing read-only Sheets and email scopes.
- The OAuth client ID is public. Never commit access tokens, client secrets, downloaded OAuth JSON, service-account keys, live spreadsheet responses, or screenshots containing private issue data.
- Keep credentials and fetched responses in browser memory. Do not persist them in localStorage, sessionStorage, IndexedDB, cookies, service-worker caches, static JSON, URLs, or logs. The one exception is the last connected account email in localStorage (`SomaiyaSession.lastAccount`), used only as a Google `login_hint` for one-click reconnect; Disconnect must forget it.
- Preserve shared sign-in across the hub and open tabs, page recovery, one-click reconnect (header Reconnect uses the remembered account; Sheet connection always shows the account chooser), global disconnect, expiry handling, and clearing sensitive views on logout/account changes.
- A sheet-specific access error should not disconnect an otherwise valid authorization globally. Authentication expiry must propagate globally.
- Treat spreadsheet cells, AI reviews, external documents, and third-party content as untrusted data. Escape text before inserting HTML; do not execute cell contents or render unsanitized HTML.
- Preserve CSV quoting and formula-injection protection. Exports must not include authentication state.
- Public Pages hosting is not a private-site access boundary. Google permissions control private sheet access.

## Interface and behavior

- Use existing Somaiya assets, Arial, Power Red `#B7202E`, Vitality Red `#ED1C24`, grey, and white.
- Preserve accessible names, keyboard controls, visible focus, readable contrast, and the read-only workflow.
- Preserve 30-second refresh while visible, refresh on return, accurate last-sync information, and stale-data errors.
- Keep search, combined filters, details, AI review previews, daily reports, exports, and print behavior working when adding fields.
- Prefer compact previews and expanded full reviews. Long text must wrap and remain usable on small screens.
- Use Asia/Kolkata for operational dates and report boundaries.
- Full mobile layout work remains outstanding; do not describe the existing small-screen rules as a completed mobile redesign.

## Verification

For application changes, run the CI commands from the repository root:

```sh
node tests/check.cjs
node tests/browser-flow.cjs
```

`check.cjs` includes mapping/KOHA fixtures and invokes session, AI Review and Network Monitoring page checks. `browser-flow.cjs` separately exercises Production's fixture flow. Tests use synthetic data and do not prove real Google consent or live permissions.

For `collector/` changes, also run `python -m unittest discover -s tests -t .` from `collector/` with its requirements installed (CI does this too). These tests use synthetic device output and prove nothing about real switch output. Validate parser changes against `python -m netmon capture` output on the collector host, and never commit that output.

Add focused regression checks for changed behavior, especially date semantics, blank/reordered fields, escaped reviews, filters, session handoff/expiry/logout, and exports. Avoid tests that merely repeat implementation details.

For documentation-only changes, check paths, commands, and consistency with the code; avoid unrelated application edits or redundant test runs.

Use approved browser tooling for relevant live checks when available. Distinguish fixture results from live results. Do not add test records to production sheets. If Google account selection requires the user, explain the specific action and do not claim success before it completes.

## Delivery

- Keep changes scoped and preserve unrelated work.
- Preserve asset/link behavior under the `/somaiya-it-dashboards/` Pages subpath.
- Account for cached pages/mappers using the versioned resource/navigation pattern: one release token for every shared-script `?v=`, `config.js` on the two campus pages, and the hub's embedded-dashboard URL, changed together (also `TOKEN` in `tests/network-monitoring.cjs`). `tests/table-sort.cjs` enforces a single token.
- Test changes on the `dev` branch first: the workflow publishes `main` at the Pages root and `dev` under `/dev/`. Merge `dev` into `main` only when publication is requested.
- When publication is requested or already authorized, use the configured repository workflow and verify the relevant Actions run. A local edit or commit alone does not establish deployment success.
- Report concrete changes, relevant checks, and remaining limitations without exposing credentials or private response text.
- Update README and agent guidance when architecture, data contracts, commands, or deployment behavior changes.

## Current limits

Google authorization expires; there is no indefinite automatic renewal. Closing all hub/dashboard contexts ends the in-memory session. Unattended daily delivery, persistent daily snapshots, reopen/deletion history, and historical AI review versions are not implemented. Full mobile support and wider account/device acceptance testing remain follow-up work.

Network Monitoring: no alerting (dashboard only), no SNMP counters or utilisation graphs, and no error counters on SG/CBS/C1300. Up/down is a 15-minute TCP/22 check. The SG/CBS CDP, PoE and CPU parsers and the Aruba `show ap active`/`show ap lldp neighbors` parsers need validating against real captures. Deploying the collector host, its certificate, DNS and firewall is done on campus and not by this workflow.
