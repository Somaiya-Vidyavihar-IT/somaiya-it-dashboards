# Fee Migration Dashboard Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A read-only "Fee Migration" page in the hub that shows management the Oracle → Salesforce fee migration progress from the tool's "Fee Migration Status" Google Sheet.

**Architecture:** One buildless page `site/fee-migration/index.html`, built like `site/uat-observations/index.html`: a first inline `<script>` holding a pure mapper `FeeSheet` (no DOM), then the UI script using the shared session (`site/shared/session.js`), the read-only Sheets scope, and `site/shared/table-sort.js`. Tests load the page's inline scripts in `node:vm` with synthetic rows, like `tests/uat.cjs`.

**Tech Stack:** HTML, CSS, browser JavaScript (no framework, no build), Google Sheets API v4 `values` endpoints, Node.js built-ins for tests.

**Spec:** `docs/superpowers/specs/2026-12-11-fee-migration-dashboard-design.md`

## Global Constraints

- Buildless `site/`; no new dependencies. Read-only scope only; same OAuth client and scopes as UAT.
- Escape every Sheet cell before inserting HTML. No `localStorage` / `sessionStorage`. No `client_secret`.
- 30-second refresh of the Status tab while visible, refresh on focus / visibility; Activity at most every 2 minutes.
- Production org is `somaiya-prod`; every other org's rows are excluded and counted.
- Step order: `01, 02, 03, 04, 05, 06, 06a, 06b, 07, 08, 09, 10, 11`.
- Step 11 values: `Not run`, `Matched`, `Mismatch`, `Signed off`. File-step values: `Ready`, `In progress`, `Problems`, `Verified`, `Locked`.
- Stage labels (exact): `Signed off`, `Reconciled`, `Reconciliation mismatch`, `Waiting for previous year`, `Problems to fix`, `Ready to reconcile`, `In progress`, `Ready to start`, `Not built`.
- Somaiya branding (Arial, `#B7202E`, `#ED1C24`, grey, white); accessible names, keyboard, visible focus.
- One release token for every `?v=` and the hub's embed URL (`tests/table-sort.cjs` enforces). Bump it to `2026-12-11-1`.
- Hub repo is public: no student data, no real sheet rows, no staff emails in fixtures (use `@fixture.example`).
- Work on `dev`. Push only when the user asks.

## Review Focus

1. Sheet not created yet (`SHEET_ID` blank) → page shows "Fee Migration status is not set up yet" and never calls Google. Test in Task 3.
2. Viewer without access to the Sheet (403) → "not available to this account", session kept (no `SomaiyaSession.clear`). Test in Task 3.
3. A cell containing `<img onerror>` or `=HYPERLINK(...)` in Institute / Last result / Activity Result → rendered as text, CSV cell prefixed `'`. Tests in Tasks 1 and 3.
4. Duplicate step-11 rows (the tool's reconciliation-workbook quirk) → one reconciliation result, Files total unchanged. Test in Task 1.
5. Status tab with a renamed or missing header → error naming the header, no tiles with partial numbers. Test in Task 1.

---

### Task 1: Status mapper and stage rules

**Files:**
- Create: `site/fee-migration/index.html` (skeleton: `<head>`, the first inline `<script>` with `FeeSheet` only, placeholder `<main>`)
- Create: `tests/fee-migration.cjs`
- Modify: `tests/check.cjs` (add `require('./fee-migration.cjs');` after `require('./uat.cjs');`)

**Interfaces:**
- Produces (global `FeeSheet`, first inline `<script>` of the page):
  - `FeeSheet.SHEET_ID: string` (blank `''` for now), `FeeSheet.PROD_ORG = 'somaiya-prod'`, `FeeSheet.TOOL_URL: string` (blank)
  - `FeeSheet.STEP_ORDER: string[]` (constant above)
  - `FeeSheet.mapStatus(values: string[][]) -> {years: Year[], warnings: string[], otherOrgRows: number}`; throws `Error('Status tab is missing: <Header>, …')` when a required header is absent
  - `Year = {key, institute, programme, batch, year, steps: Step[], recon: {status, lastResult}, stage, nextStep, files, verified, signedBy, lastBy, updated}` where `key = [institute, programme, batch, year].join('|')`
  - `Step = {step, name, files: number, verified: number, status, lastResult}` (file steps only, sorted by `STEP_ORDER`)
  - `FeeSheet.stageOf(steps: Step[], reconStatus: string) -> string`
  - `FeeSheet.signedOffBy(lastResult: string, reconStatus: string) -> string`
  - `FeeSheet.totals(years: Year[]) -> {institutes, years, signedOff, reconciled, inProgress, problems, files, verified}`

- [ ] **Step 1: Write the failing tests in `tests/fee-migration.cjs`**

Load the page and run the first inline script in a `vm` context with only `console` (the mapper must not touch the DOM). Header row (reordered on purpose in one fixture): `Key, Salesforce org, Institute, Programme type, Batch, Academic year, Step, Step name, Files, Verified, Status, Last result, Last action by, Updated`. Assertions:

```js
// helper: row(org, inst, year, step, files, verified, status, last='') builds one Status row
assert.equal(stage(['01','Verified'],['04','Problems']),'Problems to fix');
assert.equal(stage(['01','Verified'],['04','In progress']),'In progress');          // verified sum > 0
assert.equal(stage(['01','In progress'],['04','Locked']),'Ready to start');          // only downloaded
assert.equal(stage(['01','Locked'],['04','Locked']),'Waiting for previous year');
assert.equal(stage(['01','Verified'],['06a','Locked']),'Waiting for previous year'); // first unverified is Locked
assert.equal(stage(['01','Verified'],['06b','Verified'],['10','Verified']),'Ready to reconcile');
assert.equal(stageRecon('Matched'),'Reconciled'); assert.equal(stageRecon('Mismatch'),'Reconciliation mismatch');
assert.equal(stageRecon('Signed off'),'Signed off');
// missing step 11 row → Not run; year with no file steps → Not built
// progress counts 06a/06b; step 11 never counted in files
// duplicate step-11 rows: one with Status 'ready'/'Ready' and Files 1, one with 'Matched' → recon.status 'Matched', files unchanged
assert.equal(FeeSheet.signedOffBy('0 of 120 students differ; signed off by Lead Fixture','Signed off'),'Lead Fixture');
assert.equal(FeeSheet.signedOffBy('signed off by Lead Fixture','Matched'),'');
// rows with org 'somaiya-uat' excluded; otherOrgRows === their count
// reordered columns give the same result; missing 'Status' header throws /Status tab is missing: Status/
// unknown Status 'Paused' kept as written, counts as neither done nor problem, warning mentions it
// nextStep = name of first non-Verified file step, '' for Reconciled / Signed off / Waiting / Ready to reconcile
// totals: reconciled includes signed off; problems = Problems to fix + Reconciliation mismatch
```

- [ ] **Step 2: Run it to verify it fails**

Run: `node tests/fee-migration.cjs`
Expected: FAIL (file or `FeeSheet` missing)

- [ ] **Step 3: Implement `FeeSheet` in the page's first inline `<script>`**

Match headers by `normalize` (trim, lower case, collapse spaces) as in UAT. Group by the four name columns of production rows. Parse Files / Verified with `Number(...)||0`. For step 11 keep the row whose Status is one of the four reconciliation values (last one wins). Stage rules exactly as the spec's numbered list. `signedOffBy` uses `/;?\s*signed off by (.+)$/i` only when status is `Signed off`. Sort years by institute, programme, batch, then the leading `YYYY-YY` of Academic year.

- [ ] **Step 4: Run it to verify it passes**

Run: `node tests/fee-migration.cjs`
Expected: prints `Passed Fee Migration mapping…` and exits 0

- [ ] **Step 5: Commit**

```bash
git add site/fee-migration/index.html tests/fee-migration.cjs tests/check.cjs
git commit -m "fee-migration: Status tab mapper and stage rules"
```

### Task 2: Activity mapper and bounded read

**Files:**
- Modify: `site/fee-migration/index.html` (extend `FeeSheet`)
- Modify: `tests/fee-migration.cjs`

**Interfaces:**
- Produces:
  - `FeeSheet.ACTIVITY_WINDOW = 200`, `FeeSheet.ACTIVITY_SHOW = 50`, `FeeSheet.ACTIVITY_EVERY_MS = 120000`
  - `FeeSheet.activityRange(columnA: string[][]) -> string` — given the values of `Activity!A:A`, returns the A1 range of the last `ACTIVITY_WINDOW` data rows, e.g. `Activity!A1801:J2000`; returns `''` when there are no data rows
  - `FeeSheet.mapActivity(header: string[], rows: string[][]) -> {rows: Activity[], otherOrgRows: number}`; `Activity = {time, user, action, institute, programme, batch, year, file, result}`, production only, newest first (by `time` text, ties keep sheet order reversed), at most `ACTIVITY_SHOW`

- [ ] **Step 1: Write the failing tests**

```js
assert.equal(run("FeeSheet.activityRange([['Time'],['a'],['b']])"),'Activity!A2:J3');
assert.equal(run("FeeSheet.activityRange([['Time']])"),'');
// 2000 data rows → 'Activity!A1802:J2001'
// mapActivity: header reordered, UAT rows excluded and counted, 60 prod rows → 50, newest first
```

- [ ] **Step 2: Run to verify it fails** — `node tests/fee-migration.cjs` → FAIL (`activityRange` not a function)
- [ ] **Step 3: Implement both functions** (header row read once with `Activity!1:1`; the UI in Task 3 fetches header, column A, then the window)
- [ ] **Step 4: Run to verify it passes** — `node tests/fee-migration.cjs` → exit 0
- [ ] **Step 5: Commit** — `git commit -am "fee-migration: Activity mapper with bounded read"`

### Task 3: Page UI, connection lifecycle and export

**Files:**
- Modify: `site/fee-migration/index.html` (markup, styles, second inline UI script, script tags for `embed.js`, `config.js`, `session.js`, `table-sort.js` with `?v=2026-12-11-1`, Google client script like UAT)
- Modify: `tests/fee-migration.cjs` (lifecycle part, modelled on the `(async()=>{…})()` block of `tests/uat.cjs`)

**Interfaces:**
- Consumes: everything `FeeSheet` produces in Tasks 1–2; `window.SomaiyaSession` (`subscribe`, `set`, `clear`) and `sortQueue(...)` exactly as the UAT page uses them.
- Produces: element ids the tests rely on: `google-connect`, `refresh`, `disconnect`, `sync-status`, `setup-note`, `tiles`, `institute-table`, `issue-table` (batch-year table; required by `tests/table-sort.cjs`), `filter-institute`, `filter-programme`, `filter-stage`, `search`, `reset`, `export`, `details`, `close-details`, `activity-list`, `tool-link`, `other-org-note`; function `csvCell(v)`.

Copy the UAT page's authorisation, token-expiry, refresh-on-focus, 30-second interval, details-dialog close and toast code, renaming only what differs. Reads: `GET …/values/Status!A:N` every refresh; Activity header / `A:A` / window (Task 2) at most every `ACTIVITY_EVERY_MS`. Views and copy per the spec's "What management sees" and "Honesty rules", including the note "Years nobody has started are not listed." under the tiles.

- [ ] **Step 1: Write the failing lifecycle tests**

```js
// SHEET_ID blank: connect → no fetch issued; setup-note text includes 'not set up yet'
// SHEET_ID set via ctx before run: fetch URLs include '/values/Status!A%3AN' (or encoded equivalent) and cache 'no-store'
// 403 from Status → sync-status includes 'not available to this account'; clears === 0
// 401 → SomaiyaSession.clear called once (expiry propagates)
// rendered table innerHTML contains '&lt;img' for an Institute cell '<img src=x onerror=alert(1)>'
// csvCell('=HYPERLINK("x")') starts with '"\''; export text has no 'access_token'
// html has no localStorage / sessionStorage / client_secret
// activity fetched once across two 30-second refreshes inside 2 minutes
```

- [ ] **Step 2: Run to verify it fails** — `node tests/fee-migration.cjs` → FAIL (missing element / function)
- [ ] **Step 3: Build the UI** to make the tests pass; `FeeSheet.TOOL_URL` blank hides `tool-link`.
- [ ] **Step 4: Run to verify it passes** — `node tests/fee-migration.cjs` → exit 0
- [ ] **Step 5: Look at it** — serve `site/` with `python -m http.server 8765 -d site`, open `http://127.0.0.1:8765/fee-migration/` in the browser pane, render a synthetic fixture through the console (nothing added to the repo), and check layout at desktop and 375 px width and keyboard focus on filters and rows. Keep the UAT page's embedded-mode CSS (`html.embedded #account-email`), which `tests/table-sort.cjs` checks.
- [ ] **Step 6: Commit** — `git commit -am "fee-migration: management progress page"`

### Task 4: Hub integration and release token

**Files:**
- Modify: `site/index.html` (route `'fee-migration':'Fee Migration'`, tab `<a href="#fee-migration">Fee Migration</a>` after UAT Observations, card with tag `READ-ONLY · GOOGLE SHEETS`, heading "Fee Migration", text "Follow the Oracle to Salesforce fee migration: batch-years signed off, reconciled, in progress or stuck, by institute.")
- Modify: every `?v=2026-11-27-1` in `site/` and the hub's `searchParams.set('v',…)` → `2026-12-11-1`
- Modify: `tests/table-sort.cjs` (add `'fee-migration'` to `pages`; tab regex and count 5 → 6)

- [ ] **Step 1: Update `tests/table-sort.cjs`** as above
- [ ] **Step 2: Run** `node tests/table-sort.cjs` → FAIL (5 tabs, two tokens)
- [ ] **Step 3: Edit the hub and bump the token** (`grep -rl "2026-11-27-1" site` lists every file)
- [ ] **Step 4: Run** `node tests/check.cjs` → all suites pass
- [ ] **Step 5: Commit** — `git commit -am "hub: add Fee Migration dashboard"`

### Task 5: Documentation and full verification

**Files:**
- Modify: `README.md` (section "Fee Migration" after UAT Observations; source table row "Fee Migration | Fee Migration Status (ID once created) | `Status`, `Activity`"; file tree line; tests line)
- Modify: `AGENTS.md` (Data contracts → "Fee Migration": tabs, headers, production-only rule, stage rules by reference to the spec, step-11 duplicate rule, Activity bounded read, no student data)
- Modify: `CLAUDE.md` (one line in "Start with the relevant files": `site/fee-migration/index.html`)

- [ ] **Step 1: Write the docs** (paths and commands checked against the files)
- [ ] **Step 2: Run** `node tests/check.cjs` and `node tests/browser-flow.cjs` → both exit 0
- [ ] **Step 3: Commit** — `git commit -am "docs: Fee Migration dashboard contract"`
- [ ] **Step 4: Report** fixture-only results; live check waits for the Sheet to exist. Ask before pushing to `dev`.
