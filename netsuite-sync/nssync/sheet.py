"""Writes the status Sheet: all figures at once, or only the note that an attempt failed."""
import json
import time
import urllib.parse
from pathlib import Path

from . import JobError
from .google_jwt import sign

API = 'https://sheets.googleapis.com/v4/spreadsheets/'
TOKEN_URL = 'https://oauth2.googleapis.com/token'
SCOPE = 'https://www.googleapis.com/auth/spreadsheets'


class Sheet:
    def __init__(self, settings, http):
        self._s, self._http, self._token = settings['sheet'], http, None

    def _send(self, method, url, headers, body):
        try:
            return self._http(method, url, headers, body)
        except OSError:
            raise JobError('sheet-network') from None

    def _login(self):
        key = json.loads(Path(self._s['key_file']).read_text(encoding='utf-8'))
        now = int(time.time())
        claim = sign({'iss': key['client_email'], 'scope': SCOPE, 'aud': TOKEN_URL, 'iat': now, 'exp': now + 3600},
                     key['private_key'].encode())
        form = urllib.parse.urlencode({'grant_type': 'urn:ietf:params:oauth:grant-type:jwt-bearer', 'assertion': claim})
        status, body = self._send('POST', TOKEN_URL, {'Content-Type': 'application/x-www-form-urlencoded'}, form.encode())
        try:
            self._token = json.loads(body)['access_token'] if status == 200 else None
        except (ValueError, KeyError, TypeError):
            self._token = None
        if not self._token:
            raise JobError('sheet-login')

    def _call(self, method, path, body=None):
        if not self._token:
            self._login()
        headers = {'Authorization': 'Bearer ' + self._token}
        if body is not None:
            headers['Content-Type'] = 'application/json'
            body = json.dumps(body).encode()
        status, answer = self._send(method, API + self._s['spreadsheet_id'] + path, headers, body)
        if status != 200:
            raise JobError(f'sheet-http-{status}')
        return json.loads(answer)

    def _tab_ids(self, names):
        meta = self._call('GET', '?fields=sheets.properties(sheetId,title)')
        ids = {s['properties']['title']: s['properties']['sheetId'] for s in meta.get('sheets', [])}
        missing = [n for n in names if n not in ids]
        if missing:
            made = self._call('POST', ':batchUpdate', {'requests': [{'addSheet': {'properties': {'title': n}}} for n in missing]})
            ids.update((r['addSheet']['properties']['title'], r['addSheet']['properties']['sheetId']) for r in made['replies'])
        return ids

    def replace(self, tables):
        """All tabs in one request: Google applies all of it or nothing. Cells are written as text, so none can be a formula;
        cells outside the new rows are emptied."""
        ids, requests = self._tab_ids(tables), []
        for tab, rows in tables.items():
            requests.append({'updateSheetProperties': {
                'properties': {'sheetId': ids[tab], 'gridProperties': {'rowCount': max(len(rows), 2)}}, 'fields': 'gridProperties.rowCount'}})
            requests.append({'updateCells': {
                'range': {'sheetId': ids[tab]}, 'fields': 'userEnteredValue',
                'rows': [{'values': [{'userEnteredValue': {'stringValue': c}} for c in r]} for r in rows]}})
        self._call('POST', ':batchUpdate', {'requests': requests})

    def failed(self, when, code):
        """Last attempt and Last result only: the figures and their "Data as of" stay."""
        self._call('PUT', '/values/Info!B2:C2?valueInputOption=RAW', {'values': [[when, code]]})
