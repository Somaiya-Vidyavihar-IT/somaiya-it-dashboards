# NetSuite Sync Dashboard Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A read-only hub page showing, per SVU institute, whether Daily Transactions and Demand data are reaching NetSuite from Salesforce.

**Architecture:** A Python job reads three Salesforce objects every 30 minutes, works out the facts per institute and replaces four tabs of a private Google Sheet in one request. The hub page reads that Sheet with the shared Google sign-in and works out the day-based statuses itself.

**Tech Stack:** Buildless HTML/JS in `site/`, Node fixture tests, Python 3.14 with `cryptography` only, `unittest`, systemd.

**Spec:** `docs/superpowers/specs/2026-12-17-netsuite-sync-dashboard-design.md`

## Global Constraints

- This repository is public: no keys, settings, Sheet contents, server addresses, usernames or real institute figures. Fixtures are made up.
- No commits, branches or pushes without Adnan's OK. Each task ends with its tests passing and the work uncommitted.
- `site/seo-monitoring/`, `tests/seo-monitoring.cjs` and the SEO spec hold someone else's uncommitted work: do not touch them.
- Existing pages and shared scripts stay as they are. Use the current release token, `2026-12-12-2`.
- Salesforce: only the three fixed `SELECT` statements in Task 2. Sheets scope in the page: read-only.
- Success is exactly `SUCCESS`. Any other status, including blank, is a failure.
- Display: dates `dd-MMM-yy`, times `dd-MMM-yy HH:mm` IST, `-` for blanks. "Today" is Asia/Kolkata.
- Stale limit: 90 minutes. Job interval: 30 minutes.
- Policy is Anand sir's. Build his email's rules as written. From the spec's "Policy" table, only the failed-dates list is built before his yes.

## Review Focus

1. The Salesforce user loses access and gets an empty institute list: the job must fail and keep the old figures, not write an empty Sheet (Task 2).
2. The job stops and midnight passes: "Sent today" must read "Not read yet today", not yesterday's counts or `-` (Task 3).
3. Two accounts with the same name: their figures and failures must not mix (Task 1).
4. A Demand failure for one category followed by an "All categories" success: it stays pending, because the category differs (Task 1).
5. A failed record without a transaction date: it is counted and listed with "-" as its date, not dropped (Task 1).

## Files

| File | Responsibility |
|---|---|
| `netsuite-sync/nssync/rules.py` | Records to Sheet rows. Pure, no network |
| `netsuite-sync/nssync/google_jwt.py` | RS256 signing, used by both logins |
| `netsuite-sync/nssync/salesforce.py` | Login and the three queries, all result pages |
| `netsuite-sync/nssync/sheet.py` | Replaces the tabs, records a failed attempt |
| `netsuite-sync/nssync/__main__.py` | Settings, one run, exit code |
| `netsuite-sync/tests/` | Unit tests |
| `netsuite-sync/config.example.ini`, `requirements.txt`, `README.md`, `deploy/` | Setup and systemd units |
| `site/netsuite-sync/index.html` | Mapper `NsSheet` and the page |
| `site/netsuite-sync/sample.js` | Made-up data for the preview. Deleted at go-live |
| `tests/netsuite-sync.cjs` | Mapper and page tests |
| `site/index.html`, `tests/check.cjs`, `.github/workflows/pages.yml`, `.gitignore`, `AGENTS.md`, `README.md` | Wiring and docs |

## The Sheet (contract between job and page)

All cells are strings. Times are `YYYY-MM-DD HH:MM` IST, dates `YYYY-MM-DD`, blank when unknown.

- **Info**, one row: Data as of, Last attempt, Last result (`ok` or an error code), Institutes, Records outside SVU
- **Daily**: Institute, Records, Successful, Synced up to, Last sent, Counts date, Sent ok, Sent failed, Pending
- **Demand**: Institute, Records, Successful, Categories, Last sent, Counts date, Sent ok, Sent failed, Pending
- **Failures**: Sync (`Daily`/`Demand`), Institute, Date, Category, Last failed, Failed attempts

---

### Task 1: Rules

**Files:** Create `netsuite-sync/nssync/__init__.py`, `netsuite-sync/nssync/rules.py`, `netsuite-sync/tests/__init__.py`, `netsuite-sync/tests/test_rules.py`

**Interfaces:**
- Consumes: Salesforce records as dicts, as the REST API returns them.
- Produces: `build(institutes: list[dict], daily: list[dict], demand: list[dict], now: datetime) -> dict[str, list[list[str]]]` with keys `Info`, `Daily`, `Demand`, `Failures`, each a list of rows with the header first. Constants `HEADERS: dict[str, list[str]]`.

- [ ] **Step 1: Write the failing tests.** Helpers `inst(id, name)`, `daily(inst, status, date, created)`, `demand(inst, status, category, created, voucher)` build API-shaped dicts. `NOW` is 2026-12-17 15:30 IST. `row(result, tab, institute)` returns that row as a dict by header.

```python
def test_every_institute_in_both_tabs(self):
    r = build([inst('1', 'Inst A')], [], [], NOW)
    self.assertEqual(row(r, 'Daily', 'Inst A')['Records'], '0')
    self.assertEqual(row(r, 'Demand', 'Inst A')['Records'], '0')

def test_faculty_and_fll_only_with_records(self):
    a = [inst('1', 'Faculty of X'), inst('2', 'FLL'), inst('3', 'Faculty of Y')]
    r = build(a, [daily('3', 'SUCCESS', '2026-12-16', '2026-12-17T05:00:00.000+0000')], [], NOW)
    for tab in ('Daily', 'Demand'):
        self.assertEqual([x[0] for x in r[tab][1:]], ['Faculty of Y'])

def test_daily_key_is_institute_and_date(self):
    bad, ok = '2026-12-17T05:00:00.000+0000', '2026-12-17T06:00:00.000+0000'
    for ok_date, want in (('2026-12-16', '0'), ('2026-12-15', '1')):
        r = build([inst('1', 'Inst A')], [daily('1', 'FAILED', '2026-12-16', bad), daily('1', 'SUCCESS', ok_date, ok)], [], NOW)
        self.assertEqual(row(r, 'Daily', 'Inst A')['Pending'], want)

def test_later_success_same_key_clears_and_earlier_does_not(self):
    ok, bad = '2026-12-17T06:00:00.000+0000', '2026-12-17T05:00:00.000+0000'
    for s, f, want in ((ok, bad, '0'), (bad, ok, '1')):
        r = build([inst('1', 'Inst A')], [daily('1', 'SUCCESS', '2026-12-16', s),
                                         daily('1', 'FAILURE', '2026-12-16', f)], [], NOW)
        self.assertEqual(row(r, 'Daily', 'Inst A')['Pending'], want)

def test_attempts_count_only_after_last_success(self):
    r = build([inst('1', 'Inst A')], [
        daily('1', 'FAILED', '2026-12-16', '2026-12-16T05:00:00.000+0000'),
        daily('1', 'SUCCESS', '2026-12-16', '2026-12-16T06:00:00.000+0000'),
        daily('1', 'FAILED', '2026-12-16', '2026-12-17T05:00:00.000+0000'),
        daily('1', '', '2026-12-16', '2026-12-17T06:00:00.000+0000')], [], NOW)
    self.assertEqual(r['Failures'][1], ['Daily', 'Inst A', '2026-12-16', '', '2026-12-17 11:30', '2'])

def test_demand_key_is_institute_voucher_date_and_category(self):
    bad, ok = '2026-12-15T05:00:00.000+0000', '2026-12-16T05:00:00.000+0000'
    for cat, voucher, want in (('Domestic', '2026-12-15', '0'), ('Domestic', '2026-12-16', '1'), ('All categories', '2026-12-15', '1')):
        r = build([inst('1', 'Inst A')], [], [demand('1', 'FAILED', 'Domestic', bad, '2026-12-15'),
                                             demand('1', 'SUCCESS', cat, ok, voucher)], NOW)
        self.assertEqual(row(r, 'Demand', 'Inst A')['Pending'], want)

def test_counts_use_ist_day(self):
    # 18:29 UTC on the 16th is 23:59 IST on the 16th; 18:30 UTC is 00:00 IST on the 17th
    r = build([inst('1', 'Inst A')], [
        daily('1', 'SUCCESS', '2026-12-15', '2026-12-16T18:29:00.000+0000'),
        daily('1', 'SUCCESS', '2026-12-16', '2026-12-16T18:30:00.000+0000')], [], NOW)
    d = row(r, 'Daily', 'Inst A')
    self.assertEqual((d['Sent ok'], d['Sent failed'], d['Counts date']), ('1', '0', '2026-12-17'))
    self.assertEqual((d['Synced up to'], d['Last sent']), ('2026-12-16', '2026-12-17 00:00'))

def test_same_name_kept_apart(self):
    r = build([inst('001AAAA1', 'Inst A'), inst('001BBBB2', 'Inst A')], [], [], NOW)
    self.assertEqual([x[0] for x in r['Daily'][1:]], ['Inst A (AAA1)', 'Inst A (BBB2)'])

def test_info(self):
    r = build([inst('1', 'Inst A')], [daily('9', 'SUCCESS', '2026-12-16', '2026-12-17T05:00:00.000+0000')], [], NOW)
    self.assertEqual(r['Info'][1], ['2026-12-17 15:30', '2026-12-17 15:30', 'ok', '1', '1'])
```

Also assert: a failure with a blank transaction date is pending, with a blank Date in Failures; Demand "Categories" are the distinct successful ones, sorted, joined with `, `; a success with a blank transaction date does not change "Synced up to".

- [ ] **Step 2: Run** `python -m unittest discover -s tests -t .` from `netsuite-sync/`. Expected: import error for `nssync.rules`.
- [ ] **Step 3: Implement `build`.** The keys are two constants, `DAILY_KEY = ('Institute__c', 'Transaction_Date__c')` and `DEMAND_KEY = ('Institute__c', 'Voucher_Date__c', 'Category__c')`, so a decision by Anand sir changes one line. "Date" in Failures is the transaction date (Daily) or voucher date (Demand). A key is pending when its newest failure has no later success. Institutes are sorted by name; failures by institute, then date, newest first.
- [ ] **Step 4: Run again.** Expected: all pass.

### Task 2: Salesforce, Sheet and the run

**Files:** Create `netsuite-sync/nssync/google_jwt.py`, `salesforce.py`, `sheet.py`, `__main__.py`, `netsuite-sync/config.example.ini`, `netsuite-sync/requirements.txt` (`cryptography>=41`), `netsuite-sync/tests/test_io.py`. Modify `.gitignore`, `.github/workflows/pages.yml`.

**Interfaces:**
- Consumes: `build`, `HEADERS`.
- Produces:
  - `google_jwt.sign(claims: dict, key_pem: bytes) -> str`
  - `class JobError(Exception)` in `nssync/__init__.py`, with `.code`, a short fixed word
  - `salesforce.Client(settings, http)` with `.read_all() -> tuple[list, list, list]` (institutes, daily, demand)
  - `sheet.Sheet(settings, http)` with `.replace(tables: dict)` and `.failed(when: str, code: str)`
  - `__main__.run(settings, http, now) -> int` (0 ok, 1 failed)
  - `http(method: str, url: str, headers: dict, body: bytes | None) -> tuple[int, bytes]`, injected so tests need no network

Queries, exact:

```python
INSTITUTES = "SELECT Id, Name FROM Account WHERE Parent.Name = 'Somaiya Vidyavihar University' ORDER BY Name"
DAILY = "SELECT Institute__c, Status__c, Transaction_Date__c, CreatedDate FROM Daily_Transaction_Sync__c"
DEMAND = "SELECT Institute__c, Status__c, Category__c, Voucher_Date__c, CreatedDate FROM Demand_Sync__c"
```

Settings (`config.ini`, path from `--config`): `[salesforce] my_domain_url, audience, client_id, username, key_file`; `[sheet] spreadsheet_id, key_file`.

- [ ] **Step 1: Write the failing tests** in `test_io.py` with a fake `http` that records calls and a throwaway RSA key made in `setUpClass`. Each asserts:
  - `test_follows_every_page`: 2,500 daily records over two pages (`nextRecordsUrl`) all reach `read_all`.
  - `test_incomplete_result_is_an_error`: records received differ from `totalSize` → `JobError` code `salesforce-incomplete`.
  - `test_no_institutes_is_an_error`: empty institute list → code `no-institutes`.
  - `test_token_goes_only_to_my_domain`: a token answer whose `instance_url` is another host → code `salesforce-login`, and no query is sent.
  - `test_replace_is_one_request`: exactly one `:batchUpdate` POST, holding `updateSheetProperties` (row count = rows, at least 2) and `updateCells` for all four tabs with `fields: userEnteredValue`; every value is a `stringValue`, including `=HYPERLINK("x")`.
  - `test_failed_read_keeps_figures`: DEMAND answers 500 → `run` returns 1; the only write is `Info!B2:C2` = `['2026-12-17 15:30', 'salesforce-http-500']`.
  - `test_failed_write_is_reported`: Sheets answers 403 → `run` returns 1, no exception.
  - `test_log_has_no_record_content`: captured output after a success and after a Salesforce error body quoting a query contains no institute name or query text.
  - `test_only_selects`: every Salesforce data call is a GET to `/services/data/`.
- [ ] **Step 2: Run the tests.** Expected: import errors.
- [ ] **Step 3: Implement.** Salesforce login: JWT bearer grant to `{my_domain_url}/services/oauth2/token`, `aud` = `audience`. Sheets login: service account JWT, scope `https://www.googleapis.com/auth/spreadsheets`. Missing tabs are created before the first replace. Error codes: `salesforce-login`, `salesforce-http-<n>`, `salesforce-incomplete`, `salesforce-network`, `no-institutes`, `sheet-login`, `sheet-http-<n>`, `sheet-network`, `settings`, `unexpected`. Request timeout 60 s. Success prints counts only.
- [ ] **Step 4: Run the tests.** Expected: all pass.
- [ ] **Step 5: Wire up.** `.gitignore`: `netsuite-sync/config.ini`, `netsuite-sync/*.json`. `pages.yml`: in both check steps, after the collector block, the same guarded block for `netsuite-sync/requirements.txt` with its own venv names. Check with `git check-ignore netsuite-sync/config.ini`.

### Task 3: Page mapper

**Files:** Create `site/netsuite-sync/index.html` (first inline script only), `tests/netsuite-sync.cjs`. Modify `tests/check.cjs` (add `require('./netsuite-sync.cjs');` after the SEO line).

**Interfaces:**
- Produces `NsSheet`, frozen, no DOM or network: `SHEET_ID` (`''` for now), `RANGES`, `STALE_MIN` (90), `map({info,daily,demand,failures}) -> {info, daily:[], demand:[], failures:[]}` (each argument is a tab's `values`), `dailyStatus(row, today)` and `demandStatus(row)` `-> {label, tone, rank}` (tone `grey|red|amber|green`), `sentToday(row, today) -> string`, `summary(rows, today) -> string`, `freshness(info, nowMs) -> string` (blank when fine), `fmtDate(iso)`, `fmtTime(text)`.

- [ ] **Step 1: Write the failing tests**, loading the script with `vm` as `tests/fee-migration.cjs` does. `T='2026-12-17'`; `d(o)` and `m(o)` are mapped rows with defaults of 5 records, 5 successful, 0 pending.

```js
const day=(upTo,o={})=>N.dailyStatus(d({syncedUpTo:upTo,...o}),T).label;
assert.equal(day('2026-12-17'),'Up to date');assert.equal(day('2026-12-14'),'Up to date');
assert.equal(day('2026-12-13'),'Lagging');assert.equal(day('2026-11-17'),'Lagging');
assert.equal(day('2026-11-16'),'Behind');
assert.equal(day('',{records:0,successful:0}),'Not started');
assert.equal(day('2026-12-17',{pending:2}),'Failure pending (2)');
assert.equal(day('',{successful:0}),'No successful sync');
assert.equal(N.demandStatus(m({})).label,'Synced');
assert.equal(N.sentToday(d({countsDate:T,ok:4,failed:0}),T),'4 ok');
assert.equal(N.sentToday(d({countsDate:T,ok:4,failed:1}),T),'4 ok / 1 failed');
assert.equal(N.sentToday(d({countsDate:T,ok:0,failed:2}),T),'0 ok / 2 failed');
assert.equal(N.sentToday(d({countsDate:T,ok:0,failed:0}),T),'-');
assert.equal(N.sentToday(d({countsDate:'2026-12-16',ok:4,failed:0}),T),'Not read yet today');
assert.equal(N.fmtDate('2026-12-16'),'16-Dec-26');assert.equal(N.fmtTime('2026-12-17 11:05'),'17-Dec-26 11:05');assert.equal(N.fmtDate(''),'-');
assert.equal(N.summary([d({countsDate:T,ok:9,failed:1,pending:2}),d({records:0,successful:0,countsDate:T,ok:0,failed:0})],T),'Started: 1 / 2 | Pending failures: 2 | Sent today: 9 ok, 1 failed');
```

Also: success with a blank "Synced up to" → "Behind"; a future date → "Up to date"; reordered and differently cased headers map the same; a missing column throws naming tab and column; an Info tab without a data row throws; a count that is not a number throws. `freshness`: blank at 90 minutes with `ok`; at 91 minutes says how old the figures are; with any other last result says the last read failed, when, and shows the code.

- [ ] **Step 2: Run** `node tests/netsuite-sync.cjs`. Expected: fails, no page.
- [ ] **Step 3: Implement `NsSheet`.**
- [ ] **Step 4: Run** it again. Expected: pass.

### Task 4: The page

**Files:** Modify `site/netsuite-sync/index.html`, `tests/netsuite-sync.cjs`. Create `site/netsuite-sync/sample.js`.

**Interfaces:** Consumes `NsSheet`, `SomaiyaSession`, `SomaiyaTableSort.init`. `sample.js` sets `window.NS_SAMPLE={info,daily,demand,failures}` in Sheet form, with times relative to now so every status appears.

Use `impeccable` so it matches Fee Migration. Copy that page's header, sync panel, connection section, session handling, refresh timers and colours; no changes to shared files.

- Title "SVU → NetSuite Sync Status"; sections "Daily Transactions" and "Demand Sync", each with summary line, status filter and sortable table, columns in the spec's order.
- Reads all four tabs with one `values:batchGet`. Any error clears nothing already shown except on sign-out, access loss (403/404) or a missing column.
- "Failure pending (n)" is a button opening a dialog: Date, Category (Demand only), Last failed, Failed attempts.
- Note beside Refresh: "Refresh reloads the latest copy. Salesforce is read every 30 minutes."
- When "Records outside SVU" is above 0, a quiet note gives the number.
- While `SHEET_ID` is blank: sample data under a yellow notice, "Sample data: every figure here is made up."

- [ ] **Step 1: Write the failing page tests** with a fake DOM and fake Google, as in `tests/fee-migration.cjs`:
  - sample mode shows the notice and makes no Sheets request
  - with a Sheet ID, one `batchGet` with the four ranges, `cache: 'no-store'`; `NS_SAMPLE` is never used
  - an institute named `<img src=x onerror=alert(1)>` is escaped in both tables and the dialog
  - the status filter narrows only its own table
  - the dialog lists only that institute's failures for that sync
  - a 403 clears the figures, names the Sheet as not shared, and keeps the Google session
  - a 500 after a good read keeps the figures and says they may be old
  - a 401 clears the shared session
  - a missing column shows the error and no table rows
  - disconnect clears the figures
  - the source has no `localStorage`, `sessionStorage` or write scope
- [ ] **Step 2: Run** `node tests/netsuite-sync.cjs`. Expected: the new tests fail.
- [ ] **Step 3: Build the page and `sample.js`.**
- [ ] **Step 4: Run** it again. Expected: pass.
- [ ] **Step 5: Look at it.** Serve `site/` locally; at 1440 px and 390 px check both tables, filters, sorting, the dialog, keyboard use and focus, against the email section by section. Fix what differs; list what is left and why.

### Task 5: Hub link and docs

**Files:** Modify `site/index.html`, `AGENTS.md`, `README.md`, `CLAUDE.md`. Create `netsuite-sync/README.md`, `netsuite-sync/deploy/netsuite-sync.service`, `netsuite-sync/deploy/netsuite-sync.timer`.

- [ ] **Step 1: Hub.** In the existing preview-only block, add route `netsuite-sync` ("NetSuite Sync"), its tab and a card tagged "PREVIEW · SAMPLE DATA". The live hub does not show it yet.
- [ ] **Step 2: Service files.** `Type=oneshot`, own user `netsuitesync`, `NoNewPrivileges=yes`, `PrivateTmp=yes`, `ProtectSystem=strict`, `ProtectHome=yes`, `TimeoutStartSec=10min`. Timer: `OnCalendar=*:00/30`, `Persistent=true`. Runs are started only through the service, so they cannot overlap.
- [ ] **Step 3: Docs.** `netsuite-sync/README.md`: what it does, settings, error codes, setup order, how to check a run, how to stop it, with placeholders for every real value. `AGENTS.md`: the Sheet contract above, the two failure keys, and `netsuite-sync/` as a second approved exception that never writes to Salesforce. `README.md` and `CLAUDE.md`: short entries.
- [ ] **Step 4: Full check.**

```sh
node tests/check.cjs
node tests/browser-flow.cjs
cd netsuite-sync && python -m unittest discover -s tests -t .
```

Expected: all pass. Open the hub locally: the new tab works, and the hub and Fee Migration look as before.
- [ ] **Step 5:** `security-audit` in diff mode, then `code-review`. Fix real findings and rerun Step 4.
- [ ] **Step 6:** Show `git status` and ask Adnan about committing to `dev`.

**Stop here.** Everything above works without Salesforce, Google or server access.

### Task 6: Go live

Waits for Anand sir's answers and the Salesforce login. Every server command is shown to Adnan and approved first.

- [x] **Step 1** (2026-12-23): Apply Anand sir's decisions on every row of the spec's "Policy" table, tests first, then the spec. Do not go live with a row unanswered.
- [ ] **Step 2:** Sheet and service account: Sheet shared by name with the viewers Anand sir confirms and the service account, outside any wider shared drive.
- [ ] **Step 3:** Certificate made on the server; Adnan checks what the existing read-only user (Anand sir's choice, 2026-12-23) can read, then creates the connected app for it.
- [ ] **Step 4:** Install the job, run it once by hand, then compare with the figures in Anand sir's email (later figures may be higher) and three institutes' Salesforce records. List every difference.
- [ ] **Step 5:** Enable the timer. Set `SHEET_ID`, delete `sample.js` and the sample mode with its tests, move the hub link to the normal tabs and cards, and change the release token everywhere.
- [ ] **Step 6:** Full check, Adnan's OK, `dev` preview with real data, his OK again, then `main`.
