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
- `site/fee-migration/index.html`: Fee Migration progress UI and its mapper `FeeSheet` (reads the Fee Migration tool's status Sheet).
- `site/shared/session.js` and `session-worker.js`: portal-owned and shared in-memory authorization, tab exchange, and recovery.
- `site/config.js`: public Google OAuth client ID and the campus network API address (`netmonApiBase`).
- `site/seo-monitoring/index.html`: SEO Monitoring **prototype**, linked only from the dev preview. Findings, figures and proposal text stay in its private Sheet, never in this public repository.
- `site/netsuite-sync/index.html`: NetSuite Sync status UI and its mapper `NsSheet`, linked only from the dev preview while it shows `sample.js` (made-up data).
- `netsuite-sync/`: the Python job that reads Salesforce production and fills the NetSuite Sync status Sheet. It runs on the internal AWS server and is never deployed to Pages.
- `site/network-monitoring/index.html`: Network Monitoring UI. Its data comes from the campus collector API, not Google Sheets.
- `site/cctv-monitoring/index.html`: CCTV Monitoring UI. Same campus API (`/api/v1/cctv/*`); device list from the CCTV Google Sheet (collector pings each device) or SolarWinds; separate access list.
- `site/vendor/viz/`: unmodified Viz.js (Graphviz in WebAssembly), the one approved browser dependency. Required to lay out the topology DOT file; loaded only by the Topology diagram. Update it only from the npm tarball with a checked integrity hash (see its README).
- `collector/`: the Python network collector, the SolarWinds reader for CCTV (`netmon/cctv.py`) and the HTTPS API (`netmon`) that run on a campus Windows host. It is never deployed to Pages.
- `.github/workflows/pages.yml`: validation and deployment of `site/` only. It also runs the collector's unit tests.

Preserve the existing structure for focused changes. Do not introduce a framework, server, database, dependencies, or build pipeline without a concrete requirement. The approved exceptions are `collector/`, for Network Monitoring (switches can only be read from inside campus, and its data must not be public), and `netsuite-sync/` (Salesforce needs a login that must never reach the browser). Keep `site/` buildless and its dependency-free browser code separate from both.

### Network Monitoring

- The page shares the hub's Google session and requests the same scopes. It calls `netmonApiBase` with `Authorization: Bearer <token>`. The API verifies the token with Google (hub client ID, verified email, allowed domain) and allows only emails on its IT Network Team list. It holds no data until the API answers.
- The API is campus-only (internal DNS, Windows Firewall) and answers CORS only for the hub origin. Treat 401 from the API as expiry, 403 as access denied (clear data, keep the session) and network errors as "campus only".
- Snapshot contract (`schema: 1`): `summary`, `institutes`, `devices` (ip, hostname, institute, role core/distribution/access/unknown, platform, model, serial, mac (the switch's own MAC), version, uptime, status ok/failed, cpu, poe, ports, errDelta, flags, neighbors, commands: every line sent in the last run with purpose, result ok/fallback/rejected/failed/setup, detail, lines, seconds), `links` (a/aPort/b/bPort, via, status up/down/lost/unknown, uplink, downstream), `problemPorts`, `aps` (Aruba WLC data joined with switch CDP/LLDP and PoE; `seenBy`; `controller`/`standby` from the WLC's Switch IP / Standby IP; `downSince` + `downSinceAtLeast` for APs not up, from `state/ap-down.json`), `findings`, `wlcReadAt` (when the AP data was read: the hourly WLC read or the full run). Reachability comes separately from `/api/v1/reachability`.
- All device text (LLDP/CDP names, descriptions) is untrusted. Escape it in HTML, keep it out of Excel formulas (`reports.safe_cell`) and quote it in DOT.
- The collector is read-only: only `show` commands, asserted at import. Never add configuration commands.
- `[ap_saver]` (`netmon/apsaver.py`, AP power-saving pilot) is log-only: one `show ap active` per WLC, no switch login, `mode` accepts only "log". Turning switch ports off/on is a separate, explicitly approved change to the read-only rule above; do not add it without that approval.
- Never commit `collector/config.toml`, collected data, captures, certificates or real device output. Fixtures are synthetic.

### CCTV Monitoring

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

### Fee Migration

`site/fee-migration/index.html` (`#fee-migration`) is read-only progress for management. It reads spreadsheet `FeeSheet.SHEET_ID` = `1q7XJwOWO_hsh_Ajakq5L4Mp61ESJ1ebwJP13Axjm1PM` (blank would mean not set up: no Sheets request; a Sheet without a `Status` tab yet answers 400, shown as "no Status tab yet" and the view cleared), tabs **Status** (`Status!A:N`, every refresh) and **Activity**. Both are written by the Fee Migration tool's `sheets.py` (RAW strings). Columns are matched by name; a missing header is an error that clears the view, not partial numbers.

- One org at a time: "Showing: Production" (default, `somaiya-prod`) or "UAT trial" (`somaiya-uat`, the proof of
  concept, under a yellow "not real migration progress" notice). Rows of the other org are excluded and counted.
  Switching re-maps the last rows read; it does not read the Sheet again.
- Group by Institute, Programme type, Batch, Academic year. File steps are every step except 11, including 06a / 06b. Stage rules mirror the tool's `engine.summary()`; keep them in step with the design doc. Step 11 uses only the row whose Status is `Not run`, `Matched`, `Mismatch` or `Signed off` (the tool can write an extra step-11 row); step 11 never counts in Files.
- "Signed off by" is parsed from step 11's Last result only when Signed off. There is no sign-off date. Last action by / Updated are per year.
- Activity grows forever: read `Activity!1:1`, then `Activity!A:A`, then only the last 200 rows; show 50 newest production rows; at most every 2 minutes. An Activity failure keeps the Status view.
- Absent years are absent; never show them as 0 % or not started. No student data in the Sheet, fixtures or exports.

### NetSuite Sync

`site/netsuite-sync/index.html` (`#netsuite-sync`) shows, per SVU institute, whether Daily Transactions and Demand data reach Oracle NetSuite from Salesforce **production**. Design: `docs/superpowers/specs/2026-12-17-netsuite-sync-dashboard-design.md`. **All policy (rules, what is shown, who sees it) is Anand sir's decision**: do not change a rule without it.

- `netsuite-sync/` (`python -m nssync --config ...`) runs every 30 minutes, reads three fixed `SELECT` statements and replaces all tabs in one request. A failed read keeps the old figures and writes only Last attempt and Last result. It never writes to Salesforce; never add another query type, and never log a record, a query or a token.
- Sheet tabs, all cells text, columns matched by name, times IST: **Info** (Data as of, Last attempt, Last result, Institutes, Records outside SVU), **Daily** / **Demand** (Institute, Records, Successful, Synced up to / Categories, Last sent, Counts date, Sent ok, Sent failed, Pending), **Failures** (Sync, Institute, Date, Bank account, Category, Last failed, Failed attempts). `rules.HEADERS` and `NsSheet` must stay in step.
- Only `SUCCESS` is success. A failure is pending until a later success with the same key: Daily = institute + transaction date + bank account (`Remittance_Account__c`), Demand = institute + voucher date + category (`rules.DAILY_KEY`, `rules.DEMAND_KEY`). The Sheet holds the bank account as bank name and Salesforce code, `Bank One (RA-00001)` (the job never reads the account number), with any long number cut to its last four digits.
- Salesforce saves a Demand record only on success. While the Sheet holds no failed Demand record, the page says "Failures are not recorded in Salesforce" and never shows 0.
- The page works out Up to date (0 to 3 days), Lagging (4 to 30) and Behind from today's date in IST, warns when the figures are over 90 minutes old or the last read failed, and shows "Not read yet today" when the counts are of an earlier day.
- A blank `NsSheet.SHEET_ID` means sample mode: no Sheets request. At go-live set it, delete `sample.js` and the sample mode, and move the hub link to the normal tabs and cards.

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

For `netsuite-sync/` changes, run `python -m unittest discover -s tests -t .` from `netsuite-sync/` (CI does this too). Its tests use made-up records and prove nothing about production Salesforce.

For documentation-only changes, check paths, commands, and consistency with the code; avoid unrelated application edits or redundant test runs.

Use approved browser tooling for relevant live checks when available. Distinguish fixture results from live results. Do not add test records to production sheets. If Google account selection requires the user, explain the specific action and do not claim success before it completes.

## Delivery

- Keep changes scoped and preserve unrelated work.
- Preserve asset/link behavior under the `/somaiya-it-dashboards/` Pages subpath.
- Account for cached pages/mappers using the versioned resource/navigation pattern: one release token for every shared-script `?v=` and the hub's embedded-dashboard URL, changed together. `tests/table-sort.cjs` enforces a single token.
- Test changes on the `dev` branch first: the workflow publishes `main` at the Pages root and `dev` under `/dev/`. Merge `dev` into `main` only when publication is requested.
- When publication is requested or already authorized, use the configured repository workflow and verify the relevant Actions run. A local edit or commit alone does not establish deployment success.
- Report concrete changes, relevant checks, and remaining limitations without exposing credentials or private response text.
- Update README and agent guidance when architecture, data contracts, commands, or deployment behavior changes.

## Current limits

Google authorization expires; there is no indefinite automatic renewal. Closing all hub/dashboard contexts ends the in-memory session. Unattended daily delivery, persistent daily snapshots, reopen/deletion history, and historical AI review versions are not implemented. Full mobile support and wider account/device acceptance testing remain follow-up work.

Network Monitoring: no alerting (dashboard only), no SNMP counters or utilisation graphs, and no error counters on SG/CBS/C1300. Up/down is a 15-minute TCP/22 check. The SG/CBS CDP, PoE and CPU parsers and the Aruba `show ap active`/`show ap lldp neighbors` parsers need validating against real captures. Deploying the collector host, its certificate, DNS and firewall is done on campus and not by this workflow.
