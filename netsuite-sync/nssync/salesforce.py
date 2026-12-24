"""Read-only Salesforce access: one certificate login and three fixed SELECT statements. Nothing else is ever sent."""
import json
import time
import urllib.parse
from pathlib import Path

from . import JobError
from .google_jwt import sign

INSTITUTES = "SELECT Id, Name FROM Account WHERE Parent.Name = 'Somaiya Vidyavihar University' ORDER BY Name"
DAILY = ('SELECT Institute__c, Status__c, Transaction_Date__c, Remittance_Account__c, Remittance_Account__r.Name, '
         'Remittance_Account__r.Bank_Name__c, CreatedDate FROM Daily_Transaction_Sync__c')
DEMAND = 'SELECT Institute__c, Status__c, Category__c, Voucher_Date__c, CreatedDate FROM Demand_Sync__c'
DATA = '/services/data/'
VERSION = 'v62.0'


class Client:
    def __init__(self, settings, http):
        self._s, self._http, self._token = settings['salesforce'], http, None

    def _call(self, method, url, headers, body=None):
        try:
            return self._http(method, url, headers, body)
        except OSError:
            raise JobError('salesforce-network') from None

    def _login(self):
        s = self._s
        claim = sign({'iss': s['client_id'], 'sub': s['username'], 'aud': s['audience'], 'exp': int(time.time()) + 180},
                     Path(s['key_file']).read_bytes())
        form = urllib.parse.urlencode({'grant_type': 'urn:ietf:params:oauth:grant-type:jwt-bearer', 'assertion': claim})
        status, body = self._call('POST', s['my_domain_url'] + '/services/oauth2/token',
                                  {'Content-Type': 'application/x-www-form-urlencoded'}, form.encode())
        try:
            answer = json.loads(body) if status == 200 else {}
        except ValueError:
            answer = {}
        # the token is used only at the address in the settings, never where an answer points to
        if not answer.get('access_token') or answer.get('instance_url') != s['my_domain_url']:
            raise JobError('salesforce-login')
        self._token = answer['access_token']

    def _select(self, soql):
        """All records of one query. An answer that is not complete is an error: partial figures would look like real ones."""
        path, records = f'{DATA}{VERSION}/query?q={urllib.parse.quote(soql)}', []
        while True:
            status, body = self._call('GET', self._s['my_domain_url'] + path, {'Authorization': 'Bearer ' + self._token})
            if status != 200:
                raise JobError(f'salesforce-http-{status}')
            try:
                page = json.loads(body)
                records += page['records']
                if page['done']:
                    if len(records) != page['totalSize']:
                        raise JobError('salesforce-incomplete')
                    return records
                path = page['nextRecordsUrl']
                if not (page['records'] and path.startswith(DATA)):
                    raise JobError('salesforce-incomplete')
            except (ValueError, KeyError, TypeError, AttributeError):
                raise JobError('salesforce-incomplete') from None

    def read_all(self):
        self._login()
        institutes = self._select(INSTITUTES)
        if not institutes:   # the user lost its access: an empty Sheet would hide that
            raise JobError('no-institutes')
        daily, demand = self._select(DAILY), self._select(DEMAND)
        if not (daily and demand):   # production has both: none at all means the user may no longer see them
            raise JobError('no-records')
        return institutes, daily, demand
