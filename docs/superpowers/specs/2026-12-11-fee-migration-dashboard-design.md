# Fee Migration progress dashboard: design

Date: 2026-12-11 · Status: approved 2026-12-11

## Intent

Somaiya is moving every student's fee history from Oracle (current ERP) into Salesforce (new ERP), one
institute → programme type → batch → academic year at a time, across 29 institutes. The IT Database Lead built
the **Fee Migration app**: the tool the Finance / IT team works in (download upload files in order, verify each upload
against Salesforce, reconcile every student with Oracle, lead sign-off). The handover asks for that app to be hosted on
a campus server for authorised users.

**Management** wants to follow the migration's progress. They do not do the work and should not need an account on
the tool. This design adds a read-only **Fee Migration** page to the hub for them.

The tool and the dashboard are separate things:

| | Tool (the tool) | Dashboard (this design) |
|---|---|---|
| Users | Finance / IT team doing the migration | Management following progress |
| What they do | Download, verify, reconcile, sign off | Look |
| Data | Student-level, on the campus server | Counts and statuses only |
| Where | Private repository, internal Ubuntu VM, campus-only | New page in this hub (GitHub Pages, works off campus) |

Hosting the tool (private repo, Ubuntu VM, nginx, Salesforce and Google setup) is **not** part of this design.

## Goals

- One page where management sees, without asking anyone: how many batch-years are signed off, reconciled, in
  progress, stuck on problems; per institute; and who has been working recently.
- Works off campus, with the hub's existing shared Google sign-in.
- Same look, refresh and accessibility as the other hub dashboards.

## Non-goals

- Any action on the migration: no download, verify, reconcile or sign-off. Those stay in the tool.
- Student-level data of any kind (names, IDs, amounts, issue lists, retry files).
- Showing UAT trial progress as if it were production.
- Historical trends (progress over time). The Sheet keeps only current status plus an activity log.

## Anti-goals (a failure even if it works)

- Student data or secrets reaching this **public** repository, a browser cache or an export.
- Management reading "100% done" when the Sheet simply has no rows for years nobody has touched yet.
- The page disagreeing with the tool's own Progress summary about a batch-year's stage.

## Constraints

- Hub rules (`AGENTS.md`): buildless `site/`, read-only Sheets scope, shared session (`site/shared/session.js`),
  escape all cell text, 30-second refresh while visible, Asia/Kolkata dates, Somaiya branding, one release token.
- The hub repository is public (organisation on GitHub Free; no paid plan for now). Only the Sheet ID and code go in it.
- Access is controlled by Google: only people the Sheet is shared with (Viewer) see data.
- The Sheet does not exist until the tool is deployed and its Sheet copy is switched on
  (`[google_sheet] enabled = true`, service account as Editor). Until then the page must say so plainly.

## Approaches

1. **Read the tool's "Fee Migration Status" Google Sheet** (picked). The tool already copies progress to a Sheet with a
   *Status* and an *Activity* tab, counts only. The hub reads it with the existing shared sign-in; nothing in the tool
   changes; the page keeps showing the last copy if the tool's server is down.
2. Call the tool's server directly (like Network / CCTV call the campus API). Live, but needs a new API and CORS in
   the tool, and works only on campus, which management would lose off campus.
3. Embed the tool's own Progress summary page. The tool sends `X-Frame-Options: DENY`, and every manager would need to
   be on its user list.

Picked 1 in conversation: it fits the hub's Sheets pattern, keeps student data on the tool's server and works off campus.

## Data source (contract)

Spreadsheet: "Fee Migration Status" (ID set in the page once created). Written by the tool's `sheets.py`
with `valueInputOption=RAW`, so every cell is a string. Columns are matched **by header name**, not position.

**Status** tab, one row per org × institute × programme type × batch × year × step, kept current (upsert by Key):

| Header | Example / meaning |
|---|---|
| Key | `somaiya-prod\|16_KJSSE\|Bachelor Degree\|2023-27\|2023-24_<year>\|04_Fee_Plan` |
| Salesforce org | `somaiya-prod` (production) or `somaiya-uat` (trial) |
| Institute | Folder name `<id>_<CODE>`, e.g. `16_KJSSE` |
| Programme type | e.g. `Bachelor Degree` |
| Batch | e.g. `2023-27` |
| Academic year | Year folder name `<AY>_<year>`, starts `YYYY-YY` (exact suffix to confirm from the first real rows) |
| Step | `01` … `10`, `06a`, `06b`, `11` |
| Step name | e.g. `Fee plan`, `Reconciliation` |
| Files | Number of files in the step (blank for 11) |
| Verified | Number verified (blank for 11) |
| Status | Steps 01–10: `Ready`, `In progress`, `Problems`, `Verified`, `Locked`. Step 11: `Not run`, `Matched`, `Mismatch`, `Signed off` |
| Last result | Short text, e.g. `2 problem(s) in 160 rows…`; step 11: `3 of 120 students differ; signed off by …` |
| Last action by | Email of whoever acted on **this year** last (written for all steps of the year at once) |
| Updated | `YYYY-MM-DD HH:MM:SS`, the tool server's local time (the VM is set to Asia/Kolkata) |

**Activity** tab, appended, one row per action: Time, User, Salesforce org, Action, Institute, Programme type, Batch,
Academic year, File, Result.

Important facts from the tool's code (`engine.py`, `sheets.py`):

- Status rows for a batch-year appear only after someone first acts on that year. Built-but-untouched years and
  institutes not started are **absent**, not "0 %".
- "Last action by" / "Updated" are per year, not per step.
- Step order is 01, 02, 03, 04, 05, 06, 06a, 06b, 07, 08, 09, 10, 11. 06a / 06b exist only for some years.

## Design

### Page

`site/fee-migration/index.html`, route `#fee-migration`, tab label "Fee Migration", hub card tagged
"READ-ONLY · GOOGLE SHEETS". Built like `site/uat-observations/index.html`: inline mapper, same shared session,
connect / refresh / disconnect controls, 30-second refresh while visible, last-sync line, stale-data errors.

Reads only the two tabs with the read-only scope. Production rows only: rows whose Salesforce org is not
`somaiya-prod` are ignored and counted in a quiet note ("12 UAT trial rows not shown").

### Stage of a batch-year (same rules as the tool's Progress summary)

Group Status rows by org + institute + programme type + batch + academic year. "File steps" = every step row of the
year except step 11, **including 06a / 06b when present**. Then, in order (this mirrors `engine.summary()` in the tool,
translated to the Sheet's step-level statuses):

1. Step 11 `Signed off` → **Signed off**
2. Step 11 `Matched` → **Reconciled**
3. Step 11 `Mismatch` → **Reconciliation mismatch**
4. The first file step (in step order) whose Status is not `Verified` is `Locked` → **Waiting for previous year**
5. Any file step `Problems` → **Problems to fix**
6. Every file step `Verified` → **Ready to reconcile**
7. Sum of Verified over file steps > 0 → **In progress**
8. Otherwise → **Ready to start** (a step that is only downloaded shows `In progress` in the Sheet, but the tool's
   summary still calls the year Ready to start; follow the tool)

Why rule 4 is exact: in the tool (`year_view`), a year whose previous year is not reconciled has every unverified file
`Locked`; in an open year, files after the first unverified one are `Locked` but the first unverified one never is.
`Problems` never occurs in a locked year. Step 11 only ever has `Not run`, `Matched`, `Mismatch`, `Signed off`.

Rows of a year are written together (the tool upserts every step of a year in one go), so a year normally has all its
file steps plus one step 11 row. If step 11 is missing, treat it as `Not run`. If a year has no file steps, show
**Not built** and exclude it from progress totals.

Next step = name of the first file step that is not `Verified`, shown only for In progress / Problems to fix /
Ready to start. Progress = sum of Verified ÷ sum of Files over file steps.

**Step 11 rows: use the reconciliation row only.** The tool's `units()` does not exclude the reconciliation workbook
it writes into `11_Reconciliation/`, so after the first reconciliation the Sheet may get an extra step-11 row with
the same Key and Files = 1. Take the step 11 row whose Status is one of the four reconciliation values; ignore other
step 11 rows; never count step 11 in Files. (Reported to the tool's owner; see Dependencies.)

**Signed off by** comes from step 11's Last result, which the tool writes as
`<n> of <m> students differ; signed off by <name>` (the first part only after a run). Extract with
`/;?\s*signed off by (.+)$/` when Status is `Signed off`; otherwise blank. No sign-off date is shown: the Sheet has
none (Updated is the year's last action).

### What management sees

1. **Overview tiles**: institutes started, batch-years in the Sheet, signed off, reconciled (incl. signed off),
   in progress, with problems (Problems to fix + Reconciliation mismatch). A note under the tiles states that years
   nobody has started are not in the Sheet yet.
2. **By institute**: one row per institute: batch-years, signed off, in progress, with problems, files verified of
   total, last update. Clicking filters the batch-year table.
3. **Batch-years** table (main view): institute, programme type, batch, academic year, stage (coloured chip),
   progress bar + "verified / files", next step, reconciliation result text, signed off by, last updated. Filters:
   institute, programme type, stage; search. Sortable with `site/shared/table-sort.js`. A row opens a details dialog
   with the per-step list (step, name, files, verified, status, last result).
4. **Recent activity**: last 50 production Activity rows, newest first: time, user, action, institute / programme /
   batch / year, file, result. The tool only appends to Activity and never trims it (tens of thousands of rows over
   the migration), so do not read the whole tab every 30 seconds: read column A to find the last row, then read only
   the last 200 rows (enough for 50 production rows unless the UAT trial is very busy), and refresh Activity at most
   every 2 minutes. The Status tab is read in full on every refresh (one row per step per batch-year; stays small).
5. **CSV export** of the filtered batch-year table (no activity, no auth state), with the hub's formula-injection
   protection.
6. A plain link "Open the Fee Migration tool (campus only)" to the tool's address, when configured. Blank hides it.

Text sketch:

```
FEE MIGRATION · Oracle → Salesforce                     Synced 14:32 · Refresh
[Institutes 3] [Batch-years 7] [Signed off 2] [Reconciled 3] [In progress 3] [Problems 1]
Years nobody has started yet are not listed.
By institute ─────────────────────────────────────────────
16_KJSSE   4 years · 2 signed off · 1 in progress · 1 problems · 412/530 files
Batch-years  [Institute ▾][Programme ▾][Stage ▾][Search…]        Export CSV
KJSSE  Bachelor Degree  2023-27  2023-24  ● Signed off      ██████████ 41/41  —
KJSSE  Bachelor Degree  2023-27  2024-25  ● Problems to fix ██████░░░░ 26/41  Payments
Recent activity ───────────────────────────────────────────
11 Dec 14:20  operator@…  verify  KJSSE 2023-27 2024-25  10_Payments…  2 problem(s) in 500 rows
```

### Honesty rules

- Absent years are absent; never shown as 0 % or "not started" unless the Sheet has them.
- If the Sheet is not configured or not shared with the viewer: "Fee Migration status is not available to this
  account" (sheet-specific error, session kept), per hub rules.
- Unknown Status values are shown as written and count as neither done nor problem; a warning counts them.
- Headers missing → clear error naming the missing header, no partial numbers.

### Configuration

In the page (like UAT): `SPREADSHEET_ID` (blank until created → "not set up yet" state), production org name
`somaiya-prod`, optional tool address. No secrets.

### Tests and docs

- `tests/fee-migration.cjs` (synthetic rows only), wired into `node tests/check.cjs`: header-by-name mapping,
  reordered columns, stage rules incl. 06a/06b and Locked, UAT rows excluded and counted, unknown status, escaping,
  CSV injection, not-configured and access-denied states, session lifecycle like `tests/uat.cjs`.
- Hub: route, tab, card; one release token bump.
- `README.md` and `AGENTS.md` → Data contracts → Fee Migration.

## What the builder decides

Exact layout and colours within the hub's style, chip colours per stage, tile order, how the details dialog lays out
steps, and the number of activity rows if 50 proves too many.

## Dependencies outside this repo

- Tool deployed with the Sheet copy on (tool owner / infra).
- Sheet created in a team Shared Drive; shared with the tool's service account (Editor) and with management (Viewer).
- The hub's OAuth client already has the read-only Sheets scope; no change.
- For the tool's owner (not blocking this page): `engine.units()` picks up the reconciliation workbook written into
  `11_Reconciliation/`, which looks like it adds an unverifiable file to the year, blocks re-running reconciliation
  after a Mismatch, and can duplicate the step 11 Key in the Status tab. Read from the code, not reproduced.

## Builder check (2026-12-11)

A reviewer read this design as the builder. Its questions were all answered from the tool's code and are folded in
above: the exact stage rules (06a / 06b, missing rows, Locked), where "signed off by" comes from, and the Activity
tab's growth. My calls: the Academic year is grouped by exact text and sorted by its leading `YYYY-YY`; Activity Time
is read like Updated; the campus-only tool address may go in the public page, like `netmonApiBase` in `site/config.js`.
