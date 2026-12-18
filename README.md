# Somaiya IT Dashboards

A read-only support dashboard hub for Somaiya Vidyavihar IT, hosted on GitHub Pages. Issue updates and AI reviews are maintained in Google Sheets and read directly after Google authorization. Network Monitoring and CCTV Monitoring read the campus collector API instead (see below).

- [Live dashboard hub](https://somaiya-vidyavihar-it.github.io/somaiya-it-dashboards/)
- [Repository](https://github.com/Somaiya-Vidyavihar-IT/somaiya-it-dashboards)
- [Project/agent rules](AGENTS.md)
- [Claude working notes](claude.md)

The site uses static HTML, CSS, and browser JavaScript. There is no application server, database, dependency installation, or build step.

## Features

### Production Support

Tracks pending/resolved issues, module, priority, owner, supplied progress, reported dates, target dates, and recorded closure dates. Includes critical/urgent issues, overdue targets, workload, queue health, searchable details, and daily reports.

- **SVU Dependency pending:** unresolved rows with the SVU Dependency status, including the supported Dependancy spelling.
- **Ken 42 pending:** all other unresolved rows, including Pending, In Progress, and To Do. This grouping follows status; it does not read a separate dependency field.

### KOHA Library Support

Tracks library software issues by library/institute, category, request type, status, assigned team, reported date, and assignment date. Includes recurring issues, unassigned pending issues, queue aging, workload, and daily reports.

### UAT Observations

`site/uat-observations/index.html` adds the SF-ABACUS Access Control & ID Cards report at `#uat-observations`. It reads only spreadsheet `1zUAI44uCROMww_23Jg1Rdm_9sgwaiSY3YRzkI0PM-W4`, tab **UAT Obervations** (intentional source spelling), using the same shared Google authorization.

Headers: Sr No., Date Marked, Observations, Status, Remarks, Remarks from Somaiya IT/ID Office team. Columns are matched by name. Optional AI Review is supporting text in search, details, and exports. Dates accept Sheets serial values and day/month/year strings. Only explicit vertical merges in Date Marked share their anchor date; ordinary blank dates remain unknown. Rows without observation text are excluded and non-empty exclusions are counted in warnings.

Done and Already Done count as Marked Done; Working as expected is separate. All other or blank statuses remain outstanding. These are sheet statuses, never inferred IT acceptance. Vendor/team remarks remain separate escaped text. No owners, module, priorities, closure dates, or acceptance decisions are invented. Daily snapshots group Date Marked using current statuses and remarks; historical pending and daily resolved figures are unavailable. CSV exports follow the current queue and combined filters.

`tests/uat.cjs` adds synthetic mapping, merged dates, filters, rendering, exports, and connection lifecycle checks to `node tests/check.cjs`. Keep the existing Production and KOHA contracts unchanged.

### Fee Migration

`site/fee-migration/index.html` adds a read-only progress view of the Oracle → Salesforce fee migration for management at `#fee-migration`. It reads the **Fee Migration Status** spreadsheet that the Fee Migration tool (a separate, campus-only server app in its own private repository) keeps current: tab **Status** in full every 30 seconds and tab **Activity** at most every 2 minutes, with the same shared Google authorization. The Sheet is `1q7XJwOWO_hsh_Ajakq5L4Mp61ESJ1ebwJP13Axjm1PM` (`FeeSheet.SHEET_ID`; blank would mean "not set up yet"). Until the app writes its first progress the Sheet has no `Status` tab and the page says so; `FeeSheet.TOOL_URL` (blank hides it) links to the tool.

Status headers: Key, Salesforce org, Institute, Programme type, Batch, Academic year, Step, Step name, Files, Verified, Status, Last result, Last action by, Updated. Activity headers: Time, User, Salesforce org, Action, Institute, Programme type, Batch, Academic year, File, Result. Columns are matched by name. A "Showing" switch picks production (`somaiya-prod`, default) or the UAT trial (`somaiya-uat`, the proof of concept, clearly labelled as not real progress); rows of the other org are counted in a note. A batch-year's stage follows the tool's own Progress summary (design: `docs/superpowers/specs/2026-12-11-fee-migration-dashboard-design.md`). Years nobody has started are absent from the Sheet and are not shown as 0 %. The Sheet holds counts and statuses only; student data stays on the tool's server.

`tests/fee-migration.cjs` adds synthetic stage rules, step-11 handling, activity window, rendering, escaping, CSV and connection lifecycle checks to `node tests/check.cjs`.

## NetSuite Sync (preview, sample data)

`site/netsuite-sync/index.html` (`#netsuite-sync`) shows whether each SVU institute's daily transactions and fee demand reach Oracle NetSuite from Salesforce: status, last sent, sent today and the dates that failed. It is linked only from the dev preview and shows made-up data until it is connected.

When live it reads a private Google Sheet with the hub's shared sign-in. The job in `netsuite-sync/` fills that Sheet from Salesforce production every 30 minutes, read-only; setup is in [netsuite-sync/README.md](netsuite-sync/README.md). Only people the Sheet is shared with can see the figures.

`tests/netsuite-sync.cjs` is part of `node tests/check.cjs`; the job's own tests are in `netsuite-sync/tests/`.

### SEO Monitoring (prototype, dev preview only)

`site/seo-monitoring/index.html` (`#seo-monitoring`) is a working prototype of the finished dashboard for search performance and technical problems on every Somaiya website: Overview, Website (tabs: Summary, Searches, Problems, Pages, Statistics, History), Problems and Connection, with a view of each page (links in and out, main address, markup and its problems), CSV export and a printable report, plus the proposal (linked from the page footer). The hub links to it only on `/dev/` (and on `127.0.0.1`), never on the live site. It reads one private Sheet (`SeoSheet.SHEET_ID`; tabs Proposal, Sites, Checked, Problems, Problem pages, Page details, Sample data) with the shared Google sign-in, on connecting and on **Refresh** only. Hiding a problem lasts until the page is reloaded. Figures that cannot be collected yet are made up by `SeoSample` in the page (the same on every visit) and labelled as sample data on the page and in exports; real results are marked Real. `tests/seo-monitoring.cjs` covers it.

### Network Monitoring

`site/network-monitoring/index.html` (`#network-monitoring`) shows the campus switching estate: the Nexus 9K core, the Catalyst / SG / CBS / C1300 distribution and access switches, and the Aruba APs. It covers inventory, a core → distribution → access topology, up/down, lost or down uplinks, err-disabled ports and error bursts, PoE budget, CPU, and an AP inventory that joins WLC data with switch CDP/LLDP and PoE. Excel and Graphviz DOT exports come from the API. **Topology → Diagram (DOT)** draws the same DOT file in the browser (pan, zoom, zoom to an institute, full screen, select a switch for details). Switch details also list every command the collector sent to that switch in the last full run, what it is used for, and whether it was read, needed the fallback parser, was rejected by the switch or failed; the commands themselves are set per platform in `collector/netmon/devices.py` using Viz.js, a WebAssembly build of Graphviz kept in `site/vendor/viz/` and loaded only when the diagram is opened.

- **Data source:** `collector/` (`netmon`), a read-only Python collector and HTTPS API on a campus Windows host. Full runs happen at 08:00 and 16:30 IST and on demand; a TCP/22 up/down check runs every 15 minutes. See [collector/README.md](collector/README.md).
- **Access:** the page uses the shared hub Google session. The API checks the token with Google and allows only the IT Network Team list. Others see "Access denied" and no data. The API is reachable only on campus/VPN; no network data is stored on GitHub, Pages or Google.
- **Configuration:** `netmonApiBase` in `site/config.js` (blank shows "Not configured").
- **Run discovery now:** available to the IT Network Team; one run at a time, and each request is audited on the collector host.

### CCTV Monitoring

`site/cctv-monitoring/index.html` (`#cctv-monitoring`) shows the campus cameras and NVRs: cameras and NVRs up or down, an NVR inventory, cameras by institute with filters, everything down for more than two days (longest first), and live addresses in the SolarWinds IPAM CCTV subnets that SolarWinds does not poll. NVR and camera lists download as CSV (current filters, formula-safe).

- **Data source:** either the **CCTV Google Sheet** (the master list; the campus collector reads the finished tabs with a read-only service account and pings every NVR and camera itself, `collector/netmon/cctv_sheet.py`), or **SolarWinds** (read with a read-only account, SWQL `SELECT` only, `collector/netmon/cctv.py`). The source is set on the collector; see [collector/README.md](collector/README.md#cctv-dashboard). In sheet mode a **Sheet problems** tab lists rows that are not monitored (bad or duplicate IPs, unknown types) with tab and row.
- **Access:** its own list (`cctv.viewers` on the collector), separate from the IT Network Team list: being on one gives no access to the other dashboard. Same shared hub Google session, same campus-only API address (`netmonApiBase`).
- **Recording check (optional, off by default):** the collector can also log in to each NVR read-only and show whether every camera recorded (Recording column, Recording tab, NVR retention, disks and clock). See [collector/README.md](collector/README.md#recording-check-recording_check-netmoncctv_recordingpy-sheet-mode).
- **Check now:** available to everyone on the CCTV list; one round at a time, audited on the collector host.
- **Emails (sheet mode):** from itsurveillance@somaiya.edu: NVR down/back up, many cameras down at once, a daily site report, escalations after 2 and 7 days, and monitoring problems. One switch per entity (its Emails column: Off / Test / On) and the recipients are in the sheet's Email Config tab; the Connection tab shows each entity as Live / Trial (Test) / Trial (Off), the last email and the recipients. See [collector/README.md](collector/README.md#emails-sheet-mode-netmoncctv_mailpy).
- **Not yet:** checking that video was actually recorded (needs the NVRs' own APIs).

### AI Review in the dashboards

The optional **AI Review** column supplies supporting analysis:

- Expandable queue previews and the full review in issue details.
- Review text search, review-available/no-review filters, and pending-review coverage.
- A shortcut to pending issues without a review.
- Current reviews in daily reports, CSV exports, text digests, and the print view.

Blank or whitespace-only cells display **No AI review available**. Reviews retain line breaks and are escaped as text. They do not change status, priority, ownership, progress, or dates. Historical report views show current reviews; past review versions are not stored. The dashboard does not generate or write reviews.

## Using the hub

1. Open a dashboard and select **Connect with Google**.
2. Choose an authorized organization account that can read its source sheet.
3. Use the tabs in the hub header, or **All dashboards**, to switch dashboards with the shared connection. Inside the hub, dashboards hide the logo, account, and disconnect controls the hub header already shows (`site/shared/embed.js`).
4. Use filters, column sorting, details (Esc, ×, or a tap outside closes them), and **Daily reports**. Make updates in Google Sheets. Queue headers are buttons: select one to sort ascending, again for descending; blank values stay last.
5. **Disconnect all**, or a dashboard's disconnect action, clears the shared authorization and connected views.

Refresh runs every 30 seconds while visible and on return to the page. Last successful sync and stale-data errors are shown. Network/browser delays can affect timing.

## Source sheets

Only the configured tab's cell values are fetched. Spreadsheet metadata locates the tab. Columns are matched by normalized names rather than fixed positions.

| Dashboard | Spreadsheet | Allowed tab |
| --- | --- | --- |
| Production Support | [KJS Master Tracker](https://docs.google.com/spreadsheets/d/1Slj1cNkj4ZKE1-lXc1Ci-wwaibIEu0-lcRNnxkb7keU/edit) | `All modules Bugs, Issues`; also accepts `All Module Bugs, Issues` |
| KOHA Library Support | [KOHA responses](https://docs.google.com/spreadsheets/d/1zNrZWjO8hSxGbHCbTuf7K7OEWu85V8Jg9DOse7r7HtA/edit?gid=122111389) | `Form Responses 1` |
| UAT Observations | [SF-ABACUS UAT](https://docs.google.com/spreadsheets/d/1zUAI44uCROMww_23Jg1Rdm_9sgwaiSY3YRzkI0PM-W4/edit) | `UAT Obervations` (source spelling) |
| Fee Migration | [Fee Migration Status](https://docs.google.com/spreadsheets/d/1q7XJwOWO_hsh_Ajakq5L4Mp61ESJ1ebwJP13Axjm1PM/edit) (SVV - IT shared drive, folder "Fee Migration": drive members only) | `Status`, `Activity` (written by the Fee Migration tool) |

### Production fields

Primary fields are Description, Module, Status, Type, Priority, Assigned To, ETA, and Date Reported. Optional fields include Issue ID, Resolution Date, Progress, Blocker, Notes, Last Updated, and AI Review. Aliases are defined in `site/shared/sheet-data.js`.

Completed, Resolved, and Closed map to Resolved. Other statuses remain unresolved; blank defaults to Pending. Progress is shown only when supplied and valid. Dates accept ISO `YYYY-MM-DD`, `DD-MM-YYYY`, and `DD/MM/YYYY`; invalid, future reported/resolved dates, and inconsistent closure dates are flagged.

### KOHA fields

| Sheet field | Dashboard use |
| --- | --- |
| Timestamp | Reported date |
| Case ID | Identifier; row reference when missing |
| Institute Name (formerly Test) | Library / institute |
| Librarian/Staff Name, Email ID, Contact Number | Reporter details |
| Issue Category | Category |
| Is it a repetitive issue? | Recurring indicator |
| Brief Description of the Issue | Description |
| Type of Request | Request type |
| Assigned To | Assigned team / owner |
| Assigned Date and Time | Assignment date, not resolution date |
| Status | Resolved/Completed/Closed map to Resolved; blank becomes Needs triage |
| Ourlib Comment, Remark | Support notes |
| Resolution Date | Optional recorded closure date |
| AI Review | Optional supporting analysis |
| Upload Screenshot (if available) | Optional screenshot links: previews in issue details, a count in the queue, and a Screenshots CSV column |

Screenshot cells may hold several links separated by commas or new lines. Only `https` links are kept; others are counted in a warning and not shown. Google Drive links show a preview loaded by the viewer's browser from Drive, so it appears only for someone signed in to Google in that browser with access to the file (Brave Shields or blocked third-party cookies can also stop it). Otherwise the details show a note and the **Open in Google Drive** link. Select a preview to open a full-screen viewer (arrow keys or ‹ › move between screenshots; Esc, ×, or the dark area closes it). The dashboard requests no Drive permission.

KOHA reads Google Sheets numeric serial dates to avoid display-format ambiguity. Its formatted-date fallback accepts ISO and the source's month/day/year timestamps. It does not use Production's day/month/year interpretation.

### Report accuracy

- Date boundaries use **Asia/Kolkata**.
- Populate **Resolution Date** to measure daily closures. Assignment dates are never substituted for closure dates.
- Missing closure dates make daily resolution counts unavailable or incomplete; warnings explain the limitation.
- Historical known-pending totals exclude uncertain timing and are not a complete audit trail.
- Populate stable **Issue ID / Case ID** values. Row references change when rows move; duplicate IDs are flagged in Production.
- Owners, classification, and AI reviews reflect the current sheet. Reopen/deletion history and past review versions require an audit log or snapshots.

## Google authorization and security

Google Identity Services' browser token flow requests:

```text
https://www.googleapis.com/auth/spreadsheets.readonly
https://www.googleapis.com/auth/userinfo.email
```

`site/config.js` holds the public OAuth client ID. This static version uses no client secret, service-account key, backend callback, or refresh-token store.

Authorization stays in shared browser memory. Embedded dashboards use the portal's session owner; SharedWorker and BroadcastChannel support other active pages and recovery. Reload can recover a connection while another connected hub/tab remains open. Closing all hub/dashboard contexts ends the in-memory session. Google authorization expiry requires reconnecting. After a reload or expiry, the header button reads **Reconnect** and signs in again as the last account with one click, without the account chooser when Google still holds the grant; **Connect with Google** under Sheet connection always offers the chooser. Google still needs that click, so reconnect is not automatic.

Tokens and fetched responses are not persisted in browser storage (only the last connected account email is kept in localStorage for Reconnect, and Disconnect removes it), source control, URLs, logs, or static JSON. User-requested report exports contain report data, not credentials. Never commit tokens, credential JSON, private keys, real spreadsheet responses, or screenshots containing private issue data.

The repository and Pages shell are public. Private data is read directly from Google after authorization; sheet permissions and Workspace policies govern access. The public shell does not provide private-site authentication.

### Google Cloud configuration

The existing project is **KJS Master Tracker** (`kjs-master-tracker`). For a replacement client or another origin:

1. Enable **Google Sheets API**.
2. Configure approved organization branding/contact information and the **Internal** audience for intended Workspace staff.
3. Configure the two scopes above.
4. Create an OAuth client of type **Web application**.
5. Add `https://somaiya-vidyavihar-it.github.io` to **Authorized JavaScript origins**, without the repository path. Add `http://127.0.0.1:8765` if authorized local Google testing is needed.
6. Put only the public client ID in `site/config.js`; keep downloaded credentials and secrets out of the project.
7. Ensure each intended account can read the relevant spreadsheet and is allowed by Workspace policies.

This popup flow needs no backend redirect URI. Future custom domains require the corresponding OAuth origin configuration.

## Repository structure

```text
AGENTS.md                         # Shared project/agent working rules
claude.md                         # Claude working notes
README.md                         # Usage, setup, contracts, and limits
site/
  index.html                      # Hub, hash routing, embedded navigation
  config.js                       # Public OAuth client ID
  assets/                         # Somaiya branding
  shared/
    sheet-data.js                 # Production mapping and date validation
    table-sort.js                 # Accessible queue column sorting
    session.js                    # Shared session client and recovery
    session-worker.js             # Shared session ownership
  production-support/index.html   # Production UI and logic
  koha-support/index.html         # KOHA UI, logic, and mapper
  uat-observations/index.html     # UAT Observations UI, logic, and mapper
  fee-migration/index.html        # Fee Migration progress UI and mapper (tool's status Sheet)
  netsuite-sync/index.html       # NetSuite Sync status UI and mapper (status Sheet); sample.js = made-up preview data
  network-monitoring/index.html   # Network Monitoring UI (data from the campus collector API)
  cctv-monitoring/index.html      # CCTV Monitoring UI (CCTV sheet or SolarWinds, via the campus collector API)
  vendor/viz/                     # Viz.js 3.31.0 (Graphviz in WebAssembly) for the topology diagram; see its README
netsuite-sync/                    # nssync: read-only Salesforce to status Sheet job (AWS server, not Pages)
collector/                        # netmon: read-only network + CCTV collector and HTTPS API (campus host, not Pages)
tests/
  check.cjs                       # Main checks, including KOHA fixtures
  browser-flow.cjs                 # Production fixture flow
  session.cjs                     # Session handoff, recovery, logout, expiry
  ai-review.cjs                   # Review mapping, escaping, filters, exports
  uat.cjs                         # UAT mapping, merged dates, filters, exports, lifecycle
  fee-migration.cjs               # Fee Migration stage rules, activity window, escaping, CSV, lifecycle
  network-monitoring.cjs          # Network page access, escaping, filters, Run now, switch refresh, expiry
  cctv-monitoring.cjs             # CCTV page routes, escaping, escalations, CSV, Read now, denial, expiry
  table-sort.cjs                  # Queue sorting, hub accessibility, release token
  koha-screenshots.cjs            # KOHA screenshot links, previews, export
.github/workflows/pages.yml       # Checks and Pages deployment
```

Keep future dashboards in `site/<name>/` with a hub entry. Preserve the Pages subpath, shared session contract, and versioned resource/navigation pattern when addressing stale cached code: every `?v=` on shared scripts and the hub's embedded-dashboard URL uses one release token (currently `2026-12-12-2`). Change all of them together for a release; `tests/table-sort.cjs` fails if they differ. Read agent guidance explicitly when using an assistant; `claude.md` is supplied with the requested lowercase filename.

## Local development and checks

Serve the static directory from the repository root:

```sh
python -m http.server 8765 --bind 127.0.0.1 --directory site
```

Open [the local hub](http://127.0.0.1:8765/). Python is needed only for this example server; another static server works. Live local Google authorization requires the origin in the OAuth client.

Run the CI application checks:

```sh
node tests/check.cjs
node tests/browser-flow.cjs
```

These use Node.js built-ins and synthetic fixtures; no dependency installation is required. `check.cjs` also invokes the session, AI Review, UAT, Fee Migration, table-sort, and KOHA screenshot suites. They cover mapping/date handling, authorization behavior, review safety/filtering, and export generation. They do not perform real Google consent or prove sheet permissions.

For user-visible changes, verify relevant live flows: connection, switching, another tab, reload recovery, refresh, filters/search, details, and affected reports. Never write test records into production sheets. For documentation-only changes, verify accuracy and paths against the repository.

## Publishing

The **Deploy Somaiya dashboard hub** Actions workflow publishes one Pages site from two branches:

| Branch | URL | Purpose |
| --- | --- | --- |
| `main` | [/somaiya-it-dashboards/](https://somaiya-vidyavihar-it.github.io/somaiya-it-dashboards/) | Live dashboards |
| `dev` | [/somaiya-it-dashboards/dev/](https://somaiya-vidyavihar-it.github.io/somaiya-it-dashboards/dev/) | Preview for testing before release |

1. In repository **Settings → Pages**, choose **GitHub Actions** as the source.
2. In **Settings → Environments → github-pages → Deployment branches and tags**, allow both `main` and `dev`.
3. Push changes to `dev`. The workflow checks out both branches, runs both Node commands on each, copies `main`'s `site/` to the root and `dev`'s `site/` to `/dev/`, and deploys.
4. Test the preview with real sign-in. The hub shows a **PREVIEW · DEV BRANCH** badge there. The preview uses the same origin, so no OAuth change is needed, and its session is kept separate from the live site's.
5. When it is ready, merge `dev` into `main` (a pull request is recommended) to publish it live.
6. Confirm the relevant Actions run succeeded, then verify affected deployed behavior. A successful commit alone is not deployment confirmation.

A failing `dev` branch fails its own pushes but never blocks deploying `main`; the preview is then left out until `dev` passes again. The preview is public like the live shell; Google sheet permissions still protect the data.

Keep documentation and tests outside `site/`; they are excluded from the Pages artifact but remain viewable in the public repository.

Use the existing Somaiya assets, Arial, Power Red `#B7202E`, Vitality Red `#ED1C24`, grey, and white. See the [Somaiya Brand Centre](https://brand.somaiya.edu.in/en/design-centre/).

## Remaining work and limits

- Comprehensive mobile layout work remains outstanding; existing small-screen CSS does not establish full mobile readiness.
- Unattended daily delivery requires a scheduled service and approved authorization design; it is not implemented on Pages.
- Persistent login after every hub/dashboard context closes is not implemented. Google authorization still expires.
- Daily snapshots, reopen/deletion history, and AI review version history are not stored.
- CCTV Monitoring shows whether video was recorded only when the optional recording check is on (`cctv.recording_check`); otherwise it shows only whether each device answers (ping, TCP or SolarWinds). Emails exist only in sheet mode.
- Wider acceptance checks should cover another support account, an account without sheet access, actual long-running expiry, global disconnect/reconnect, mobile devices, and downloaded CSV/PDF output.

## References

- [Google token model](https://developers.google.com/identity/oauth2/web/guides/use-token-model)
- [Google OAuth client setup](https://developers.google.com/identity/oauth2/web/guides/get-google-api-clientid)
- [GitHub Pages](https://docs.github.com/en/pages)
