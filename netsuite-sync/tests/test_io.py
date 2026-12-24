"""The job against a fake Salesforce and a fake Google: no network, made-up records, a throwaway key."""
import base64
import contextlib
import io
import json
import tempfile
import unittest
import urllib.parse
from datetime import datetime, timedelta, timezone
from pathlib import Path

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from nssync import JobError
from nssync.__main__ import load_settings, main, run
from nssync.google_jwt import sign
from nssync.salesforce import Client

NOW = datetime(2026, 12, 17, 15, 30, tzinfo=timezone(timedelta(hours=5, minutes=30)))
SF = 'https://fixture.my.salesforce.com'
INSTITUTES = [{'Id': '1', 'Name': 'Inst Fixture A'}]

DEMANDS = [{'Institute__c': '1', 'Status__c': 'SUCCESS', 'Category__c': 'Domestic', 'Voucher_Date__c': '2026-12-16',
            'CreatedDate': '2026-12-17T05:00:00.000+0000'}]


def daily(n, status='SUCCESS'):
    return {'Institute__c': '1', 'Status__c': status, 'Transaction_Date__c': '2026-12-16',
            'Remittance_Account__c': 'B1', 'Remittance_Account__r': {'Name': 'RA-00001', 'Bank_Name__c': 'Bank Fixture'},
            'CreatedDate': f'2026-12-17T05:{n % 60:02d}:00.000+0000'}


class Fake:
    """Answers as the two services do. `bad` maps a piece of a decoded URL to (status, body)."""

    def __init__(self, daily_records=None, institutes=INSTITUTES, demand=DEMANDS, page=2000, total=None, bad=None, instance=SF,
                 tabs=('Info', 'Daily', 'Demand', 'Failures')):
        self.data = {'Account': list(institutes), 'Daily_Transaction_Sync__c': [daily(1)] if daily_records is None else daily_records,
                     'Demand_Sync__c': list(demand)}
        self.page, self.total, self.bad, self.instance, self.tabs, self.calls = page, total, bad or {}, instance, list(tabs), []

    def _page(self, obj, start):
        rows = self.data[obj]
        end = start + self.page
        out = {'totalSize': self.total if self.total is not None and obj == 'Daily_Transaction_Sync__c' else len(rows),
               'done': end >= len(rows), 'records': rows[start:end]}
        if end < len(rows):
            out['nextRecordsUrl'] = f'/services/data/v62.0/query/{obj}-{end}'
        return out

    def __call__(self, method, url, headers, body):
        text = urllib.parse.unquote_plus(url)
        self.calls.append((method, text, headers, body))
        for piece, answer in self.bad.items():
            if piece in text:
                if isinstance(answer, Exception):
                    raise answer
                return answer
        if text == SF + '/services/oauth2/token':
            return self._json({'access_token': 'sf-token-fixture', 'instance_url': self.instance})
        if text == 'https://oauth2.googleapis.com/token':
            return self._json({'access_token': 'g-token-fixture'})
        if '/query?q=' in text:
            return self._json(self._page(text.split(' FROM ')[1].split(' ')[0], 0))
        if '/query/' in text:
            obj, start = text.rsplit('/', 1)[1].rsplit('-', 1)
            return self._json(self._page(obj, int(start)))
        if 'sheets.googleapis.com' in text and method == 'GET':
            return self._json({'sheets': [{'properties': {'title': t, 'sheetId': i + 10}} for i, t in enumerate(self.tabs)]})
        if text.endswith(':batchUpdate') and 'addSheet' in body.decode():
            names = [r['addSheet']['properties']['title'] for r in json.loads(body)['requests']]
            first = len(self.tabs) + 10
            self.tabs += names
            return self._json({'replies': [{'addSheet': {'properties': {'title': t, 'sheetId': first + i}}} for i, t in enumerate(names)]})
        return self._json({})

    @staticmethod
    def _json(value):
        return 200, json.dumps(value).encode()

    def writes(self):
        return [c for c in self.calls if 'sheets.googleapis.com' in c[1] and c[0] != 'GET']


class IoTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        cls.pem = cls.key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
        cls.dir = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.dir.cleanup)
        d = Path(cls.dir.name)
        (d / 'sf.key').write_bytes(cls.pem)
        (d / 'sheet.json').write_text(json.dumps({'client_email': 'job@fixture.example', 'private_key': cls.pem.decode()}))
        cls.ini = d / 'config.ini'
        cls.ini.write_text(f'[salesforce]\nmy_domain_url = {SF}\naudience = https://login.salesforce.com\nclient_id = cid\n'
                           f'username = job@fixture.example\nkey_file = {(d / "sf.key").as_posix()}\n'
                           f'[sheet]\nspreadsheet_id = sheet-fixture\nkey_file = {(d / "sheet.json").as_posix()}\n')
        cls.settings = load_settings(cls.ini)

    def go(self, fake):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = run(self.settings, fake, NOW)
        return code, out.getvalue()

    def test_signature_and_claims(self):
        head, claims, signature = sign({'iss': 'x'}, self.pem).split('.')
        raw = lambda s: base64.urlsafe_b64decode(s + '=' * (-len(s) % 4))
        self.key.public_key().verify(raw(signature), f'{head}.{claims}'.encode(), padding.PKCS1v15(), hashes.SHA256())
        self.assertEqual((json.loads(raw(head))['alg'], json.loads(raw(claims))), ('RS256', {'iss': 'x'}))

    def test_follows_every_page(self):
        fake = Fake([daily(i) for i in range(2500)])
        _, records, _ = Client(self.settings, fake).read_all()
        self.assertEqual(len(records), 2500)

    def test_incomplete_result_is_an_error(self):
        with self.assertRaises(JobError) as e:
            Client(self.settings, Fake(total=7)).read_all()
        self.assertEqual(e.exception.code, 'salesforce-incomplete')

    def test_no_institutes_is_an_error_and_keeps_figures(self):
        fake = Fake(institutes=[])
        self.assertEqual(self.go(fake)[0], 1)
        self.assertEqual(json.loads(fake.writes()[0][3])['values'], [['2026-12-17 15:30', 'no-institutes']])

    def test_no_sync_records_is_an_error_and_keeps_figures(self):
        # a user who may no longer see the records gets an empty answer, not an error
        for fake in (Fake(daily_records=[]), Fake(demand=[])):
            self.assertEqual(self.go(fake)[0], 1)
            (method, url, _, body), = fake.writes()
            self.assertIn('/values/Info!B2:C2', url)
            self.assertEqual(json.loads(body)['values'], [['2026-12-17 15:30', 'no-records']])

    def test_token_goes_only_to_my_domain(self):
        fake = Fake(instance='https://other.example')
        with self.assertRaises(JobError) as e:
            Client(self.settings, fake).read_all()
        self.assertEqual(e.exception.code, 'salesforce-login')
        self.assertEqual(len(fake.calls), 1)

    def test_next_page_must_be_a_salesforce_path(self):
        page = json.dumps({'totalSize': 2, 'done': False, 'records': INSTITUTES, 'nextRecordsUrl': '@other.example/x'}).encode()
        fake = Fake(bad={'FROM Account': (200, page)})
        with self.assertRaises(JobError):
            Client(self.settings, fake).read_all()
        self.assertFalse(any('other.example' in c[1] for c in fake.calls))

    def test_replace_is_one_request(self):
        fake = Fake([daily(1, '=HYPERLINK("x")')])
        self.assertEqual(self.go(fake)[0], 0)
        (method, url, _, body), = fake.writes()
        self.assertEqual((method, url), ('POST', 'https://sheets.googleapis.com/v4/spreadsheets/sheet-fixture:batchUpdate'))
        reqs = json.loads(body)['requests']
        cells = [r['updateCells'] for r in reqs if 'updateCells' in r]
        sizes = [r['updateSheetProperties']['properties'] for r in reqs if 'updateSheetProperties' in r]
        self.assertEqual([c['range'] for c in cells], [{'sheetId': n} for n in (10, 11, 12, 13)])
        self.assertTrue(all(c['fields'] == 'userEnteredValue' for c in cells))
        self.assertEqual([s['gridProperties']['rowCount'] for s in sizes], [2, 2, 2, 2])
        values = [v['userEnteredValue'] for c in cells for r in c['rows'] for v in r['values']]
        self.assertTrue(values and all(list(v) == ['stringValue'] for v in values))

    def test_formula_text_stays_text(self):
        fake = Fake(institutes=[{'Id': '1', 'Name': '=HYPERLINK("x")'}])
        self.go(fake)
        self.assertIn({'userEnteredValue': {'stringValue': '=HYPERLINK("x")'}},
                      json.loads(fake.writes()[0][3])['requests'][3]['updateCells']['rows'][1]['values'])

    def test_missing_tabs_are_created_first(self):
        fake = Fake(tabs=['Sheet1'])
        self.assertEqual(self.go(fake)[0], 0)
        self.assertEqual(len(fake.writes()), 2)
        self.assertIn('addSheet', fake.writes()[0][3].decode())

    def test_failed_read_keeps_figures(self):
        fake = Fake(bad={'FROM Demand_Sync__c': (500, b'[{"message":"x"}]')})
        self.assertEqual(self.go(fake)[0], 1)
        (method, url, _, body), = fake.writes()
        self.assertEqual(method, 'PUT')
        self.assertIn('/values/Info!B2:C2', url)
        self.assertEqual(json.loads(body)['values'], [['2026-12-17 15:30', 'salesforce-http-500']])

    def test_error_codes(self):
        for bad, code in (({'/services/oauth2/token': (400, b'{}')}, 'salesforce-login'),
                          ({'FROM Account': OSError('down')}, 'salesforce-network'),
                          ({'FROM Account': (200, b'<html>')}, 'salesforce-incomplete')):
            fake = Fake(bad=bad)
            self.assertEqual(self.go(fake)[0], 1)
            self.assertEqual(json.loads(fake.writes()[0][3])['values'][0][1], code)

    def test_unreadable_date_is_a_failed_run(self):
        fake = Fake([{**daily(1), 'CreatedDate': 'nonsense'}])
        self.assertEqual(self.go(fake)[0], 1)
        self.assertEqual(json.loads(fake.writes()[0][3])['values'][0][1], 'unexpected')

    def test_failed_write_is_reported(self):
        for bad, code in (({'sheets.googleapis.com': (403, b'{}')}, 'sheet-http-403'),
                          ({'oauth2.googleapis.com': (400, b'{}')}, 'sheet-login'),
                          ({'sheets.googleapis.com': OSError('down')}, 'sheet-network')):
            status, log = self.go(Fake(bad=bad))
            self.assertEqual(status, 1)
            self.assertIn(code, log)

    def test_log_has_no_record_content(self):
        quoted = b'[{"message":"SELECT Institute__c FROM x WHERE Inst Fixture A","errorCode":"MALFORMED_QUERY"}]'
        for fake in (Fake(), Fake(bad={'FROM Demand_Sync__c': (400, quoted)}), Fake([{**daily(1), 'CreatedDate': 'Inst Fixture A'}])):
            log = self.go(fake)[1]
            self.assertTrue(log.strip())
            for secret in ('Inst Fixture', 'Bank Fixture', 'SELECT', 'token-fixture', 'PRIVATE KEY'):
                self.assertNotIn(secret, log)

    def test_only_selects(self):
        fake = Fake([daily(i) for i in range(2500)])
        self.go(fake)
        data = [c for c in fake.calls if c[1].startswith(SF) and not c[1].endswith('/services/oauth2/token')]
        self.assertEqual(len(data), 4)
        for method, url, _, body in data:
            self.assertEqual((method, body), ('GET', None))
            self.assertTrue(url.startswith(SF + '/services/data/'))
        self.assertTrue(any('Remittance_Account__r.Name, Remittance_Account__r.Bank_Name__c' in u for _, u, _, _ in data))
        self.assertTrue(all(' q=' not in u and ('?q=SELECT ' in u or '/query/' in u) for _, u, _, _ in data))

    def test_bad_settings(self):
        bad = Path(self.dir.name) / 'bad.ini'
        for text in ('', self.ini.read_text().replace('https://fixture', 'http://fixture'),
                     self.ini.read_text().replace('client_id = cid', 'client_id =')):
            bad.write_text(text)
            with self.assertRaises(JobError) as e:
                load_settings(bad)
            self.assertEqual(e.exception.code, 'settings')
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            self.assertEqual(main(['--config', str(bad)]), 1)
        self.assertIn('settings', out.getvalue())


if __name__ == '__main__':
    unittest.main()
