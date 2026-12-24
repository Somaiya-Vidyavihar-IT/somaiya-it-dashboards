# NetSuite Sync dashboard: design

Date: 2026-12-17 · Status: approved 2026-12-17, policy decided by Anand sir 2026-12-23

## Intent

SVU fee data goes from Salesforce to Oracle NetSuite in two syncs: Daily Transactions and Demand. Anand sir asked
(email, 2026-12-16) for a read-only page, "SVU → NetSuite Sync Status", that shows for each SVU institute whether its
data is getting there, and which failures still need attention.

Size: medium. One new hub page, one small scheduled job, and a certificate login for an existing read-only Salesforce user.

## Goals

- See at a glance which institutes are up to date, behind, failing or not started, in each sync.
- Click a red status to see which dates failed.
- Make it obvious when the figures themselves are old.

## Non-goals

- Starting, retrying or correcting a sync. That stays in Salesforce.
- Student-level data, amounts, NetSuite request or response text.
- History or trends. The page shows the current position.

## Anti-goals (a failure even if it works)

- Green or "0 failures" when a failure exists or could not be read.
- Old figures that look current.
- A Salesforce key, or anything read from Salesforce, in this public repository.

## Who decides

- **Anand sir:** all policy, meaning the rules, what is shown and who can see it. See "Policy" below.
- **Adnan:** the technical side. The page lives on the hub, and the job runs on the AWS server for internal applications
  and dashboards.

## Approaches

1. **Hub page reading a private Google Sheet, filled by a scheduled job (picked).** Same pattern as Fee Migration. Works
   off campus and needs no Salesforce login per viewer. The figures are as old as the last read.
2. **Lightning component inside Salesforce.** Live, with no copy. Needs a production deployment, and every viewer needs a
   Salesforce login with access to the sync records.
3. **Hub page reading Salesforce directly from the browser.** Live, but adds a second sign-in to the hub and still needs
   Salesforce access per viewer.

For the job's location, the campus monitoring VM and Google Apps Script were also considered. The AWS server was picked
because it exists for this purpose and the Salesforce key stays on a machine IT controls.

## How it fits together

```
Salesforce production ──SELECT only, every 30 min──> job on the AWS server ──> private Google Sheet ──> hub page
```

### The job

- Python, in a new folder `netsuite-sync/` in this repository, with its unit tests run by the existing workflow.
- Runs every 30 minutes from a systemd timer, under its own Linux user with its own folder and settings file. It shares
  nothing with Fee Migration. Runs never overlap.
- Logs in to Salesforce with a certificate (JWT), calls the REST query API and follows every result page, so results over
  2,000 rows are complete. It can send only its fixed `SELECT` statements.
- Writes to the Sheet with its own Google service account, which can edit only this Sheet.
- Replaces all figures in one request, only after every query has succeeded. If a read fails, the previous figures stay
  and the failed attempt is recorded, so the page can say so.
- Logs counts and error codes only, never record contents.
- Deployed by hand with commands approved at the time. A public repository must not deploy through a runner on this
  server.

### Salesforce data read

From **Salesforce production** (Adnan, 2026-12-17: Anand sir meant production only). UAT is never shown on this page.

| Object | Fields |
|---|---|
| `Account` (parent is Somaiya Vidyavihar University) | Id, Name |
| `Daily_Transaction_Sync__c` | Institute, Status, Transaction Date, Remittance Account (Id, Name and Bank Name), CreatedDate |
| `Demand_Sync__c` | Institute, Status, Category, Voucher Date, CreatedDate |

### The Sheet

| Tab | One row per | Columns |
|---|---|---|
| Info | the latest run | Data as of, Last attempt, Last result, Institutes, Records outside SVU |
| Daily | institute | Institute, Records, Successful, Synced up to, Last sent, Counts date, Sent ok, Sent failed, Pending |
| Demand | institute | Institute, Records, Successful, Categories, Last sent, Counts date, Sent ok, Sent failed, Pending |
| Failures | pending failure | Sync, Institute, Date, Bank account, Category, Last failed, Failed attempts |

The Sheet is shared by name with the viewers Anand sir confirms and the job's service account. It must not sit in a shared drive or
folder that a wider group can read.

### The page

`site/netsuite-sync/index.html`, route `#netsuite-sync`, tab label "NetSuite Sync", built like Fee Migration: shared
Google sign-in, columns matched by name, all text escaped, refresh every 30 seconds while visible.

```
SVU → NETSUITE SYNC STATUS              Data as of 17-Dec-26 15:30 IST · Refresh
DAILY TRANSACTIONS                                              [Status ▾]
Started: 2 / 3 | Pending failures: 2 | Sent today: 9 ok, 1 failed
Institute      Status                  Synced up to  Last sent         Sent today
Institute A    ● Up to date            16-Dec-26     17-Dec-26 11:05   4 ok
Institute B    ● Failure pending (2) ▸ 12-Dec-26     17-Dec-26 10:40   1 ok / 1 failed
Institute C    ● Not started           -             -                 -

DEMAND SYNC
Institute | Status | Categories | Last sent | Sent today
```

(Figures above are made up.)

- Columns, order, status names, colours, status order and date formats follow the email. Columns sort; each table has a
  status filter; on a phone the tables stay readable.
- The page works out the day-based statuses (Up to date, Lagging, Behind) itself, using today's date in IST.
- Clicking "Failure pending" opens the failed dates, with the bank account for Daily or the category for Demand, the time of the last failure and
  the number of failed attempts.
- Refresh reloads the Sheet. It does not make Salesforce run again, and the page says so.
- If "Data as of" is over 90 minutes old, or the last attempt failed, a warning appears above the tables. If the counts
  are from an earlier day, "Sent today" reads "Not read yet today", not "-".
- If the Sheet cannot be read or a column is missing, the page shows the error, not empty tables.

## Rules

From the email: every SVU institute is listed in both tables; "Faculty of …" and "FLL" only if they have sync records;
only `SUCCESS` is success; any other status is a failure; times are converted from UTC to IST.

The failure rules, as in the email plus the bank account he agreed to on 2026-12-23:

- Daily failure key: institute + transaction date + bank account.
- Demand failure key: institute + voucher date + category.

## Policy: Anand sir decides

All policy decisions (rules, what is shown, who can see it) are Anand sir's (Adnan, 2026-12-17). He approved the
proposals by email on 2026-12-23 ("Please proceed with this approach"), with one change: use an existing read-only user.

| Decided | Why |
|---|---|
| The page is on the hub, with figures updated every 30 minutes | Proposed by Adnan |
| Viewers: the five people on his email of 2026-12-16 | Proposed by Adnan |
| The bank account is part of the Daily failure key and is shown beside the failed date | The sync posts one entry per bank account per date, so a success for one account hides another's failure |
| Demand shows "Failures are not recorded in Salesforce" for now | The UAT code saves a Demand record only on success, and production holds no failed one, so "Pending failures: 0" would mislead |
| Clicking "Failure pending" lists the failed dates | Asked for by Adnan |
| The job uses an existing read-only production user as it is, not a new one | Anand sir's choice, confirmed to Adnan by phone on 2026-12-23 after hearing that this user can see all records |

Technical choices that follow:

- The bank account is matched by its Id. Its bank name and Salesforce code are shown, `Bank One (RA-00001)`: the record's
  own name is only an automatic number. The account number is never read. Any number of six or more digits in the bank
  name is cut to the last four.
- A later success without a bank account does not clear a failure that has one. A failure is never hidden by a guess.
- The Demand note shows while no failed Demand record exists. If Ken42 changes the sync to save failures, they are counted
  as soon as one appears. Before that, ask Anand sir whether to drop the voucher date from the Demand key: it is the day
  of sending, so a retry that succeeds the next day would never clear the failure.

Checked in production on 2026-12-17 (Adnan, counts only): every failed Daily record has a bank account; no failed Daily
record has a NetSuite number, so marking "already in NetSuite" was dropped.

## Open points

1. **Access of the existing user: decided.** Checked in production on 2026-12-23: it can read all fields the job needs and
   cannot create, edit or delete records, but it can view all data. Anand sir accepted that. Whoever holds the job's
   private key can read all of it, so the key stays on the server, readable only by the job's own user.
2. **Connected app** for the certificate, created by Adnan, a production admin. Adnan's own login is never used by the job.
3. **Field names in production.** Status, bank account and NetSuite number are confirmed. The rest are checked with the
   first read.

## Checks

- Synthetic fixtures for: each status rule and its order, the 3/4 and 30/31 day limits, IST midnight, both
  failure keys, more than 2,000 rows, a failed query keeping old figures, stale data, missing columns, hostile text.
- `node tests/check.cjs`, `node tests/browser-flow.cjs` and the job's unit tests.
- Desktop and phone width, compared with the email section by section.
- Security review of the change before it goes live (new credential, fee-related data).
- Live, once production access exists: totals against the figures in Anand sir's email, and a few institutes against their Salesforce records.

## Order of work

1. The page and the job, built and tested with made-up data, on the `dev` preview. Needs nothing from others.
2. Sheet, service account and Salesforce login.
3. The job on the server, live comparison with Salesforce, then publication on `main`.

## Left to the builder

File layout inside `netsuite-sync/`, wording of small labels, and dialog layout, within the hub's existing look.
