# nssync: NetSuite Sync status job

Reads Salesforce production (three fixed `SELECT` statements) and fills the private Google Sheet behind the hub's NetSuite Sync page. One run takes one copy; a systemd timer starts it every 30 minutes on the internal AWS server. It never writes to Salesforce and holds no student data.

The rules are in `nssync/rules.py`. They are Anand sir's: change them only on his decision. The Sheet's columns are described in the repository's `AGENTS.md`.

## Files on the server

| Path | What | Owner, mode |
|---|---|---|
| `/srv/netsuite-sync/app` | this folder's `nssync/` | root, 755 |
| `/srv/netsuite-sync/venv` | Python with `requirements.txt` | root, 755 |
| `/srv/netsuite-sync/instance` | `config.ini`, `salesforce.key`, `sheet-writer.json` | `netsuitesync`, folder 700, files 600 |

It has its own Linux user and shares nothing with Fee Migration. This repository is public, so nothing deploys to the server from it automatically: code is copied by hand.

## Setup order

1. **Sheet.** A new private Google Sheet, shared by name with the approved viewers (Viewer) and the job's service account (Editor). Keep it out of shared drives that a wider group can read.
2. **Google service account** used only for this Sheet. Its JSON key becomes `sheet-writer.json`.
3. **Certificate**, made on the server so the private key never leaves it:
   `openssl req -x509 -sha256 -nodes -days 730 -newkey rsa:2048 -keyout salesforce.key -out salesforce.crt -subj "/CN=netsuite-sync"`
4. **Salesforce production.** The existing read-only user that Anand sir chose (2026-12-23; its name goes only in `config.ini`, not in this public repository), and a connected app that uses `salesforce.crt`, scopes `api` and `refresh_token`, "Admin approved users are pre-authorized", allowed for that user only. The user reads `Account` (Id, Name, Parent), `Daily_Transaction_Sync__c` (Institute, Status, Transaction Date, Remittance Account), `Remittance_Account__c` (Name, Bank Name; never the account number) and `Demand_Sync__c` (Institute, Status, Category, Voucher Date), and must see **every** record of the two sync objects: records it cannot see are missing from the figures without an error (only a complete loss is noticed: `no-records`). New orgs may offer "External Client App" instead of "Connected App"; either works.
5. **Settings.** Copy `config.example.ini` to `instance/config.ini` and fill it in.
6. **Service.** Install the two files in `deploy/` to `/etc/systemd/system/`, then start one run by hand, compare the figures with Salesforce, and only then enable the timer.

Note the certificate's end date (730 days): after it, every run fails with `salesforce-login`.

## Running it

Always start it through the service, so two runs can never overlap:

```sh
sudo systemctl start netsuite-sync.service
journalctl -u netsuite-sync.service -n 20
sudo systemctl disable --now netsuite-sync.timer   # stop the 30-minute runs
```

A good run prints row counts only. A failed run keeps the old figures, notes the attempt in the Sheet (the page then shows a warning) and prints one of these:

| Code | Meaning |
|---|---|
| `settings` | `config.ini` is missing, incomplete or has no `https://` address |
| `salesforce-login` | certificate, Consumer Key, username or My Domain address refused |
| `salesforce-http-400` | a field or object is missing, or the user may not read it |
| `salesforce-http-<n>` | any other Salesforce error |
| `salesforce-incomplete` | the answer was cut short or could not be read |
| `no-institutes` | Salesforce returned no SVU institute: the user has probably lost access |
| `no-records` | Salesforce returned no Daily or no Demand record at all: the user can probably no longer see them |
| `sheet-login`, `sheet-http-<n>` | the service account was refused; 403 means the Sheet is not shared with it |
| `salesforce-network`, `sheet-network` | no connection |
| `unexpected` | anything else; only the kind of error is printed, because its text could quote a record |

## Tests

```sh
pip install -r requirements.txt
python -m unittest discover -s tests -t .
```

They use made-up records and a fake Salesforce and Google. They prove nothing about production.
