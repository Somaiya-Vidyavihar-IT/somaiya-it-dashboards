"""Made-up records only."""
import unittest
from datetime import datetime, timedelta, timezone

from nssync.rules import HEADERS, build

IST = timezone(timedelta(hours=5, minutes=30))
NOW = datetime(2026, 12, 17, 15, 30, tzinfo=IST)


def inst(id_, name):
    return {'Id': id_, 'Name': name}


def daily(institute, status, date, created, account='B1', account_name='Bank One', code='RA-00001'):
    return {'Institute__c': institute, 'Status__c': status, 'Transaction_Date__c': date, 'CreatedDate': created,
            'Remittance_Account__c': account, 'Remittance_Account__r': {'Name': code, 'Bank_Name__c': account_name} if account else None}


def demand(institute, status, category, created, voucher):
    return {'Institute__c': institute, 'Status__c': status, 'Category__c': category, 'Voucher_Date__c': voucher,
            'CreatedDate': created}


def row(result, tab, institute):
    head, *rows = result[tab]
    return dict(zip(head, next(r for r in rows if r[head.index('Institute')] == institute)))


class RulesTest(unittest.TestCase):
    def test_every_institute_in_both_tabs(self):
        r = build([inst('1', 'Inst A')], [], [], NOW)
        self.assertEqual(row(r, 'Daily', 'Inst A')['Records'], '0')
        self.assertEqual(row(r, 'Demand', 'Inst A')['Records'], '0')

    def test_headers_and_text_cells(self):
        r = build([inst('1', 'Inst A')], [daily('1', 'FAILED', None, '2026-12-17T05:00:00.000+0000')], [], NOW)
        self.assertEqual(list(r), ['Info', 'Daily', 'Demand', 'Failures'])
        for tab, rows in r.items():
            self.assertEqual(rows[0], HEADERS[tab])
            for line in rows:
                self.assertEqual(len(line), len(HEADERS[tab]))
                self.assertTrue(all(isinstance(c, str) for c in line))

    def test_faculty_and_fll_only_with_records(self):
        a = [inst('1', 'Faculty of X'), inst('2', 'FLL'), inst('3', 'Faculty of Y')]
        r = build(a, [daily('3', 'SUCCESS', '2026-12-16', '2026-12-17T05:00:00.000+0000')], [], NOW)
        for tab in ('Daily', 'Demand'):
            self.assertEqual([x[0] for x in r[tab][1:]], ['Faculty of Y'])

    def test_daily_key_is_institute_date_and_bank_account(self):
        bad, ok = '2026-12-17T05:00:00.000+0000', '2026-12-17T06:00:00.000+0000'
        for ok_date, account, want in (('2026-12-16', 'B1', '0'), ('2026-12-15', 'B1', '1'), ('2026-12-16', 'B2', '1'),
                                       ('2026-12-16', None, '1')):
            r = build([inst('1', 'Inst A')],
                      [daily('1', 'FAILED', '2026-12-16', bad), daily('1', 'SUCCESS', ok_date, ok, account)], [], NOW)
            self.assertEqual(row(r, 'Daily', 'Inst A')['Pending'], want)

    def test_two_accounts_failing_on_one_date_are_two_failures(self):
        t = '2026-12-17T05:00:00.000+0000'
        # same name on purpose: the account's Id tells them apart, not its name
        r = build([inst('1', 'Inst A')], [daily('1', 'FAILED', '2026-12-16', t, 'B1', 'Bank'),
                                         daily('1', 'FAILED', '2026-12-16', t, 'B2', 'Bank')], [], NOW)
        self.assertEqual(row(r, 'Daily', 'Inst A')['Pending'], '2')
        self.assertEqual(len(r['Failures'][1:]), 2)

    def test_failure_shows_the_bank_account_without_its_full_number(self):
        t = '2026-12-17T05:00:00.000+0000'
        for name, want in (('Bank One Fees', 'Bank One Fees (RA-00001)'), ('Bank One 001234567890', 'Bank One ••••7890 (RA-00001)'), (None, 'RA-00001'),
                           ('Bank One 0012 3456-7890', 'Bank One ••••7890 (RA-00001)'), ('Bank 2026', 'Bank 2026 (RA-00001)')):
            r = build([inst('1', 'Inst A')], [daily('1', 'FAILED', '2026-12-16', t, 'B1', name)], [], NOW)
            self.assertEqual(r['Failures'][1][3], want)
        r = build([inst('1', 'Inst A')], [daily('1', 'FAILED', '2026-12-16', t, None)],
                  [demand('1', 'FAILED', 'Domestic', t, '2026-12-16')], NOW)
        self.assertEqual([x[3] for x in r['Failures'][1:]], ['', ''])

    def test_later_success_same_key_clears_and_earlier_does_not(self):
        ok, bad = '2026-12-17T06:00:00.000+0000', '2026-12-17T05:00:00.000+0000'
        for s, f, want in ((ok, bad, '0'), (bad, ok, '1'), (ok, ok, '1')):
            r = build([inst('1', 'Inst A')],
                      [daily('1', 'SUCCESS', '2026-12-16', s), daily('1', 'FAILURE', '2026-12-16', f)], [], NOW)
            self.assertEqual(row(r, 'Daily', 'Inst A')['Pending'], want)

    def test_attempts_count_only_after_last_success(self):
        r = build([inst('1', 'Inst A')], [
            daily('1', 'FAILED', '2026-12-16', '2026-12-16T05:00:00.000+0000'),
            daily('1', 'SUCCESS', '2026-12-16', '2026-12-16T06:00:00.000+0000'),
            daily('1', 'FAILED', '2026-12-16', '2026-12-17T05:00:00.000+0000'),
            daily('1', '', '2026-12-16', '2026-12-17T06:00:00.000+0000')], [], NOW)
        self.assertEqual(r['Failures'][1], ['Daily', 'Inst A', '2026-12-16', 'Bank One (RA-00001)', '', '2026-12-17 11:30', '2'])

    def test_demand_key_is_institute_voucher_date_and_category(self):
        bad, ok = '2026-12-15T05:00:00.000+0000', '2026-12-16T05:00:00.000+0000'
        for cat, voucher, want in (('Domestic', '2026-12-15', '0'), ('Domestic', '2026-12-16', '1'),
                                   ('All categories', '2026-12-15', '1')):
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

    def test_now_in_utc_gives_the_ist_day(self):
        r = build([inst('1', 'Inst A')], [], [], datetime(2026, 12, 16, 19, 0, tzinfo=timezone.utc))
        self.assertEqual(r['Info'][1][0], '2026-12-17 00:30')
        self.assertEqual(row(r, 'Daily', 'Inst A')['Counts date'], '2026-12-17')

    def test_same_name_kept_apart(self):
        r = build([inst('001AAAA1', 'Inst A'), inst('001BBBB2', 'Inst A')],
                  [daily('001BBBB2', 'FAILED', '2026-12-16', '2026-12-17T05:00:00.000+0000')], [], NOW)
        self.assertEqual([x[0] for x in r['Daily'][1:]], ['Inst A (001AAAA1)', 'Inst A (001BBBB2)'])
        self.assertEqual([x[1] for x in r['Failures'][1:]], ['Inst A (001BBBB2)'])

    def test_blank_dates(self):
        r = build([inst('1', 'Inst A')], [
            daily('1', 'SUCCESS', '2026-12-10', '2026-12-11T05:00:00.000+0000'),
            daily('1', 'SUCCESS', None, '2026-12-12T05:00:00.000+0000'),
            daily('1', 'FAILED', None, '2026-12-17T05:00:00.000+0000')], [], NOW)
        d = row(r, 'Daily', 'Inst A')
        self.assertEqual((d['Synced up to'], d['Pending']), ('2026-12-10', '1'))
        self.assertEqual(r['Failures'][1][2], '')

    def test_categories_are_successful_distinct_sorted(self):
        t = '2026-12-16T05:00:00.000+0000'
        r = build([inst('1', 'Inst A')], [], [
            demand('1', 'SUCCESS', 'International', t, '2026-12-16'), demand('1', 'SUCCESS', 'Domestic', t, '2026-12-16'),
            demand('1', 'SUCCESS', 'Domestic', t, '2026-12-15'), demand('1', 'SUCCESS', None, t, '2026-12-15'),
            demand('1', 'FAILED', 'NRI', t, '2026-12-16')], NOW)
        self.assertEqual(row(r, 'Demand', 'Inst A')['Categories'], 'Domestic, International')

    def test_failures_newest_date_first_within_institute(self):
        t = '2026-12-17T05:00:00.000+0000'
        r = build([inst('2', 'Inst B'), inst('1', 'Inst A')], [
            daily('2', 'FAILED', '2026-12-16', t), daily('1', 'FAILED', '2026-12-10', t),
            daily('1', 'FAILED', '2026-12-12', t)], [], NOW)
        self.assertEqual([x[1:3] for x in r['Failures'][1:]],
                         [['Inst A', '2026-12-12'], ['Inst A', '2026-12-10'], ['Inst B', '2026-12-16']])

    def test_info(self):
        r = build([inst('1', 'Inst A')],
                  [daily('9', 'SUCCESS', '2026-12-16', '2026-12-17T05:00:00.000+0000')], [], NOW)
        self.assertEqual(r['Info'][1], ['2026-12-17 15:30', '2026-12-17 15:30', 'ok', '1', '1'])


if __name__ == '__main__':
    unittest.main()
