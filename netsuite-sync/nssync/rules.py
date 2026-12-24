"""Salesforce records -> rows of the status Sheet. Pure functions: no network, no files.

The rules are Anand sir's (emails of 2026-12-16 and 2026-12-23). Change them only on his decision."""
import re
from collections import Counter
from datetime import datetime, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30))   # no daylight saving, so a fixed offset is exact

# A failure is pending until a later success with the same key.
DAILY_KEY = ('Institute__c', 'Transaction_Date__c', 'Remittance_Account__c')
DEMAND_KEY = ('Institute__c', 'Voucher_Date__c', 'Category__c')

HEADERS = {
    'Info': ['Data as of', 'Last attempt', 'Last result', 'Institutes', 'Records outside SVU'],
    'Daily': ['Institute', 'Records', 'Successful', 'Synced up to', 'Last sent', 'Counts date', 'Sent ok', 'Sent failed', 'Pending'],
    'Demand': ['Institute', 'Records', 'Successful', 'Categories', 'Last sent', 'Counts date', 'Sent ok', 'Sent failed', 'Pending'],
    'Failures': ['Sync', 'Institute', 'Date', 'Bank account', 'Category', 'Last failed', 'Failed attempts'],
}


def stamp(moment):
    """A moment as the Sheet writes it: IST, to the minute."""
    return moment.astimezone(IST).strftime('%Y-%m-%d %H:%M')


def _created(record):
    return datetime.strptime(record['CreatedDate'], '%Y-%m-%dT%H:%M:%S.%f%z').astimezone(IST)


def _ok(record):
    return record.get('Status__c') == 'SUCCESS'


def _account(record):
    """Bank name and Salesforce's code for the account: "Bank One (RA-00001)". The code tells two accounts of one bank apart.
    A long number in the name is cut to its last four digits: the Sheet needs no full number."""
    account = record.get('Remittance_Account__r') or {}
    code, bank = account.get('Name') or '', account.get('Bank_Name__c') or ''
    bank = re.sub(r'\d(?:[ -]?\d){5,}', lambda m: '••••' + re.sub(r'\D', '', m[0])[-4:], bank)
    return f'{bank} ({code})' if bank and code else bank or code


def _pending(records, key_fields):
    """The failures of each key that has no later success: [[record, ...], ...], oldest first in each."""
    by_key = {}
    for r in records:
        by_key.setdefault(tuple(r.get(f) or '' for f in key_fields), []).append(r)
    out = []
    for group in by_key.values():
        last_ok = max((_created(r) for r in group if _ok(r)), default=None)
        failed = sorted((r for r in group if not _ok(r) and (last_ok is None or _created(r) >= last_ok)), key=_created)
        if failed:
            out.append(failed)
    return out


def _shown(institutes, used):
    """[(id, name)] by name: without 'Faculty of ...' and 'FLL' unless they have records. Equal names get their Id."""
    keep = [(i['Id'], (i.get('Name') or '').strip()) for i in institutes]
    keep = [(k, n) for k, n in keep if k in used or not (n.startswith('Faculty of ') or n == 'FLL')]
    count = Counter(n for _, n in keep)
    return sorted(((k, f'{n} ({k})' if count[n] > 1 else n) for k, n in keep), key=lambda x: x[1].casefold())


def _tab(sync, shown, records, key_fields, date_field, middle, today):
    """(rows, failure rows) of one sync. `middle(successful)` gives the fourth column."""
    by_institute = {}
    for r in records:
        by_institute.setdefault(r.get('Institute__c'), []).append(r)
    rows, failures = [], []
    for id_, name in shown:
        mine = by_institute.get(id_, [])
        good = [r for r in mine if _ok(r)]
        sent = [r for r in mine if _created(r).date() == today]
        ok_today = sum(1 for r in sent if _ok(r))
        pending = _pending(mine, key_fields)
        rows.append([name, str(len(mine)), str(len(good)), middle(good), stamp(max(map(_created, mine))) if mine else '',
                     today.isoformat(), str(ok_today), str(len(sent) - ok_today), str(len(pending))])
        for failed in sorted(pending, key=lambda g: g[-1].get(date_field) or '', reverse=True):
            last = failed[-1]
            failures.append([sync, name, last.get(date_field) or '', _account(last), last.get('Category__c') or '',
                             stamp(_created(last)), str(len(failed))])
    return rows, failures


def build(institutes, daily, demand, now):
    """The four tabs of the Sheet, each a list of rows with its header first. Every cell is text."""
    today = now.astimezone(IST).date()
    used = {r.get('Institute__c') for r in daily} | {r.get('Institute__c') for r in demand}
    shown = _shown(institutes, used)
    known = {i['Id'] for i in institutes}
    outside = sum(1 for r in [*daily, *demand] if r.get('Institute__c') not in known)
    d_rows, d_fail = _tab('Daily', shown, daily, DAILY_KEY, 'Transaction_Date__c',
                          lambda good: max((r.get('Transaction_Date__c') or '' for r in good), default=''), today)
    m_rows, m_fail = _tab('Demand', shown, demand, DEMAND_KEY, 'Voucher_Date__c',
                          lambda good: ', '.join(sorted({r['Category__c'] for r in good if r.get('Category__c')})), today)
    body = {'Info': [[stamp(now), stamp(now), 'ok', str(len(shown)), str(outside)]],
            'Daily': d_rows, 'Demand': m_rows, 'Failures': d_fail + m_fail}
    return {tab: [HEADERS[tab], *rows] for tab, rows in body.items()}
