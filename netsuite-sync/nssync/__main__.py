"""One run: python -m nssync --config /path/to/config.ini

Prints counts or an error code, never a record, a query or a token."""
import argparse
import configparser
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone

from . import JobError
from .rules import build, stamp
from .salesforce import Client
from .sheet import Sheet

NEEDED = {'salesforce': ('my_domain_url', 'audience', 'client_id', 'username', 'key_file'), 'sheet': ('spreadsheet_id', 'key_file')}


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):   # a redirect would carry the token to another address
        return None


_opener = urllib.request.build_opener(_NoRedirect)


def http(method, url, headers, body):
    request = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with _opener.open(request, timeout=60) as answer:
            return answer.status, answer.read()
    except urllib.error.HTTPError as e:
        with e:
            return e.code, b''


def load_settings(path):
    ini = configparser.ConfigParser(interpolation=None)
    try:
        with open(path, encoding='utf-8') as f:
            ini.read_file(f)
        settings = {section: {k: ini[section][k].strip() for k in keys} for section, keys in NEEDED.items()}
    except (OSError, KeyError, ValueError, configparser.Error):
        raise JobError('settings') from None
    if not all(v for section in settings.values() for v in section.values()):
        raise JobError('settings')
    settings['salesforce']['my_domain_url'] = settings['salesforce']['my_domain_url'].rstrip('/')
    if not settings['salesforce']['my_domain_url'].startswith('https://'):
        raise JobError('settings')
    return settings


def _guard(step):
    """(result, error code): anything unforeseen becomes 'unexpected', because its text could quote a record."""
    try:
        return step(), None
    except JobError as e:
        return None, e.code
    except Exception as e:
        print('unexpected error:', type(e).__name__, file=sys.stderr)
        return None, 'unexpected'


def run(settings, http, now):
    sheet = Sheet(settings, http)

    def update():
        tables = build(*Client(settings, http).read_all(), now)
        sheet.replace(tables)
        return tables

    tables, code = _guard(update)
    if not code:
        print('ok:', ', '.join(f'{tab} {len(rows) - 1}' for tab, rows in tables.items()))
        return 0
    print('failed:', code, file=sys.stderr)
    _, second = _guard(lambda: sheet.failed(stamp(now), code))
    if second:
        print('the failed attempt could not be noted in the Sheet:', second, file=sys.stderr)
    return 1


def main(argv=None):
    parser = argparse.ArgumentParser(prog='nssync', description='Copy the NetSuite sync status from Salesforce to the status Sheet.')
    parser.add_argument('--config', required=True)
    args = parser.parse_args(argv)
    settings, code = _guard(lambda: load_settings(args.config))
    if code:
        print('failed:', code, file=sys.stderr)
        return 1
    return run(settings, http, datetime.now(timezone.utc))


if __name__ == '__main__':
    sys.exit(main())
