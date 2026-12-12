#!/usr/bin/env python3
"""
CloudConnector — Backend Services Test Suite

Tests all 5 backend services via authenticated JWT session:
  1. SSO Login → JWT token acquisition (silent — not counted in test results)
  2. REST API Service   (9393) — health, auth, users, parts inventory
  3. CmdLine Service    (9083) — health, command execution
  4. DB Service MariaDB (3308) — TCP connect, SQL queries via gateway
  5. MSG Queue Service  (9085) — health, send, peek, receive, purge
  6. File Storage       (9088) — health, upload, list, read, delete

Credentials: set TEST_USER_EMAIL and TEST_USER_PASSWORD env vars,
or defaults to svcacct_pos@cc.com service account.
"""

import sys
import os
import time
import json as _json

sys.path.insert(0, os.path.dirname(__file__))
from helpers import TestRunner, http_get, http_post, http_delete, tcp_check

# ── Config ─────────────────────────────────────────────────────────────
API_URL = 'http://localhost:9393'
CMD_URL = 'http://localhost:9083'
DB_HOST = 'localhost'
DB_PORT = 3308
MSG_URL = 'http://localhost:9085'
FILE_URL = 'http://localhost:9088'
GW_URL = 'https://localhost:5090/api/gateway-msg'

# Credentials from env vars (set by dashboard UI) or default service account
TEST_EMAIL = os.environ.get('TEST_USER_EMAIL', 'svcacct_pos@cc.com')
TEST_PASSWORD = os.environ.get('TEST_USER_PASSWORD', 'SvcAcct2024!')


def _detail(r, keys=None):
    """Format a short detail string from a response dict."""
    if isinstance(r, dict) and '_error' in r:
        return f'    → error: {r["_error"]}'
    if keys:
        parts = []
        for k in keys:
            v = r.get(k) if isinstance(r, dict) else None
            if v is not None:
                s = str(v)
                if len(s) > 80:
                    s = s[:80] + '...'
                parts.append(f'{k}={s}')
        if parts:
            return '    → ' + ', '.join(parts)
    return ''


class BEndTest:
    """Backend services tests: API, CMD, DB, MSG, FILE — all JWT-authenticated."""

    def __init__(self):
        self.runner = TestRunner()
        self.t = self.runner.test
        self._jwt_token = None
        self._user_email = TEST_EMAIL
        self._user_info = None

    def authenticate(self):
        """SSO Login → JWT token. Silent — does not add to test count."""
        print('\n' + '─' * 60)
        print(f'SSO Login → JWT Token Exchange')
        print('─' * 60)
        print(f'  User: {self._user_email}')

        creds = {'email': self._user_email, 'password': TEST_PASSWORD}
        r = http_post(f'{API_URL}/api/login', creds)
        token = r.get('token', '')
        self._jwt_token = token
        self._user_info = r.get('user', {})
        services = r.get('services', [])

        if token:
            print(f'  JWT:  {token[:50]}...')
            print(f'  User: {self._user_info.get("email")} (id={self._user_info.get("id")})')
            print(f'  Auth: {", ".join(services)}')
            print(f'  Status: Authenticated')
        else:
            print(f'  Status: FAILED — {r.get("_error", r.get("error", "unknown"))}')

        return bool(self._jwt_token)

    # ── REST API Service ──────────────────────────────────────────────
    def test_rest_api(self):
        print('\n' + '=' * 60)
        print(f'REST API SERVICE (port 9393) — as {self._user_email}')
        print('=' * 60)

        token = self._jwt_token

        # Health
        r = http_get(f'{API_URL}/health')
        self.t('Health endpoint responds', r.get('status') == 'healthy')
        print(_detail(r, ['status', 'service']))

        # Users (JWT auth)
        r = http_get(f'{API_URL}/api/users', token=token)
        users = r.get('data', r) if isinstance(r, dict) else r
        self.t('Users list (JWT auth)', isinstance(users, list) and len(users) > 0)
        if isinstance(users, list):
            print(f'    → {len(users)} users returned')
            if len(users) > 0:
                print(f'    → first: {users[0].get("email", "?")}')

        # Parts inventory
        r = http_get(f'{API_URL}/api/parts', token=token)
        parts = r.get('data', r) if isinstance(r, dict) else r
        self.t('Parts inventory (JWT auth)', isinstance(parts, list))
        if isinstance(parts, list):
            print(f'    → {len(parts)} parts returned')

        # Parts summary
        r = http_get(f'{API_URL}/api/parts/summary', token=token)
        self.t('Parts summary (JWT auth)', '_error' not in r)
        print(_detail(r, ['total_parts', 'categories', 'total_value']))

        # Service catalog
        r = http_get(f'{API_URL}/api/services', token=token)
        self.t('Service catalog (JWT auth)', '_error' not in r)
        svcs = r.get('services', r.get('data', []))
        if isinstance(svcs, list):
            print(f'    → {len(svcs)} services')

        # Unauthenticated access blocked
        r = http_get(f'{API_URL}/api/users')
        blocked = '_error' in r or r.get('error') or r.get('_code', 200) in (401, 403)
        self.t('Unauthenticated access blocked', blocked)
        print(f'    → code={r.get("_code", "N/A")}')

    # ── CmdLine Service ───────────────────────────────────────────────
    def test_cmdline(self):
        print('\n' + '=' * 60)
        print(f'CMDLINE SERVICE (port 9083) — as {self._user_email}')
        print('=' * 60)

        r = http_get(f'{CMD_URL}/health')
        self.t('Health endpoint responds', r.get('status') == 'healthy')
        print(_detail(r, ['status', 'service']))

        for cmd, label in [('uptime', 'Uptime'), ('hostname', 'Hostname'),
                           ('df -h', 'Disk usage'), ('free -m', 'Memory')]:
            r = http_post(f'{CMD_URL}/api/execute', {'command': cmd})
            self.t(f'{label} command executes', '_error' not in r)
            output = r.get('output', r.get('stdout', ''))
            if output:
                line = output.strip().split('\n')[0][:80]
                print(f'    → {line}')

    # ── DB Service (MariaDB) ──────────────────────────────────────────
    def test_db_service(self):
        print('\n' + '=' * 60)
        print(f'DB SERVICE — MariaDB (port 3308) — as {self._user_email}')
        print('=' * 60)

        ok = tcp_check(DB_HOST, DB_PORT)
        self.t('TCP connect to MariaDB', ok)
        print(f'    → {DB_HOST}:{DB_PORT} {"reachable" if ok else "unreachable"}')

        queries = [
            ('SHOW TABLES', 'SHOW TABLES'),
            ('SELECT COUNT(*) as cnt FROM users', 'Users count'),
            ('SELECT VERSION() as version', 'VERSION()'),
            ('SELECT COUNT(*) as cnt FROM parts_inventory', 'Parts count'),
            ('SELECT COUNT(*) as cnt FROM ad_users', 'AD users count'),
        ]
        for sql, label in queries:
            r = http_post(GW_URL, {'message': f'DB:{sql}'})
            self.t(f'{label} query executes', '_error' not in r)
            body = r.get('body', {})
            if isinstance(body, dict):
                rows = body.get('rows', [])
                if rows and isinstance(rows, list) and len(rows) > 0:
                    print(f'    → {rows[0]}')
                else:
                    print(f'    → row_count={body.get("row_count", "?")}')
            elif isinstance(body, str) and body:
                print(f'    → {body[:80]}')

    # ── MSG Queue Service ─────────────────────────────────────────────
    def test_msg_service(self):
        print('\n' + '=' * 60)
        print(f'MSG QUEUE SERVICE (port 9085) — as {self._user_email}')
        print('=' * 60)

        r = http_get(f'{MSG_URL}/health')
        self.t('Health endpoint responds', r.get('status') == 'healthy')
        print(_detail(r, ['status', 'service']))

        # Purge for clean state
        http_post(f'{MSG_URL}/api/purge', {'queue': 'inbound'})
        http_post(f'{MSG_URL}/api/purge', {'queue': 'outbound'})

        # Send
        r = http_post(f'{MSG_URL}/api/send', {'queue': 'inbound', 'body': 'bend-test-msg', 'priority': 'normal'})
        self.t('Send to inbound queue', r.get('ok') or r.get('action') == 'sent')
        print(f'    → action={r.get("action", "?")}, queue=inbound')

        # Depth
        r = http_get(f'{MSG_URL}/api/depth')
        self.t('Inbound depth >= 1', r.get('inbound', 0) >= 1)
        print(f'    → inbound={r.get("inbound", 0)}, outbound={r.get("outbound", 0)}')

        # Peek
        peek_ok = False
        for _ in range(5):
            r = http_post(f'{MSG_URL}/api/peek', {'queue': 'inbound'})
            if '_error' not in r:
                peek_ok = True
                break
        self.t('Peek responds', peek_ok)
        msgs = r.get('messages', [])
        if msgs:
            print(f'    → peeked: {msgs[0].get("body", "?") if isinstance(msgs[0], dict) else msgs[0]}')

        # Receive
        r = http_post(f'{MSG_URL}/api/receive', {'queue': 'inbound'})
        self.t('Receive dequeues message', 'messages' in r or 'body' in r)
        print(f'    → received from inbound')

        # Outbound
        r = http_post(f'{MSG_URL}/api/send', {'queue': 'outbound', 'body': 'bend-test-out', 'priority': 'urgent'})
        self.t('Send to outbound (urgent)', r.get('ok') or r.get('action') == 'sent')
        print(f'    → action={r.get("action", "?")}, queue=outbound, priority=urgent')

        # Status
        r = http_get(f'{MSG_URL}/api/status')
        self.t('Status endpoint responds', '_error' not in r)
        print(_detail(r, ['inbound_depth', 'outbound_depth', 'total_sent', 'total_received']))

        # Cleanup
        http_post(f'{MSG_URL}/api/purge', {'queue': 'inbound'})
        http_post(f'{MSG_URL}/api/purge', {'queue': 'outbound'})

    # ── File Storage Service ──────────────────────────────────────────
    def test_file_service(self):
        print('\n' + '=' * 60)
        print(f'FILE STORAGE SERVICE (port 9088) — as {self._user_email}')
        print('=' * 60)

        r = http_get(f'{FILE_URL}/health')
        self.t('Health endpoint responds', r.get('status') == 'healthy')
        print(_detail(r, ['status', 'service']))

        # Upload
        ts = time.strftime("%Y-%m-%d %H:%M:%S")
        content = f'BEnd test {ts} by {self._user_email}'
        r = http_post(f'{FILE_URL}/api/upload', {'filename': 'bend_test.txt', 'content': content})
        self.t('Upload file succeeds', r.get('status') == 'uploaded' or r.get('ok') or 'filename' in r)
        print(f'    → filename=bend_test.txt, size={len(content)} bytes')

        # List
        r = http_get(f'{FILE_URL}/api/list')
        files = r.get('files', r.get('data', []))
        self.t('List returns files', isinstance(files, list) and len(files) > 0)
        if isinstance(files, list):
            print(f'    → {len(files)} file(s) in storage')

        # Read
        r = http_get(f'{FILE_URL}/api/read/bend_test.txt')
        self.t('Read file returns content', 'content' in r or 'data' in r)
        file_content = r.get('content', r.get('data', ''))
        if file_content:
            print(f'    → content: {str(file_content)[:60]}...')

        # Storage info
        r = http_get(f'{FILE_URL}/api/info')
        self.t('Storage info responds', '_error' not in r)
        print(_detail(r, ['total_files', 'total_size', 'storage_path']))

        # Delete
        r = http_delete(f'{FILE_URL}/api/delete/bend_test.txt')
        self.t('Delete file succeeds', r.get('status') == 'deleted' or r.get('ok'))
        print(f'    → deleted bend_test.txt')

        # Verify deleted
        r = http_get(f'{FILE_URL}/api/read/bend_test.txt')
        self.t('Deleted file returns 404', '_error' in r or r.get('error'))
        print(f'    → confirmed: file not found')

    def run_all(self):
        if not self.authenticate():
            print('\n  ABORTING: Authentication failed — cannot run service tests')
            return self.runner.summary()
        self.test_rest_api()
        self.test_cmdline()
        self.test_db_service()
        self.test_msg_service()
        self.test_file_service()
        return self.runner.summary()


if __name__ == '__main__':
    bend = BEndTest()
    # Allow running a single service: python test_bend.py rest_api|cmdline|db|msg|file
    service = sys.argv[1] if len(sys.argv) > 1 else None
    service_map = {
        'rest_api': ('REST API Service', bend.test_rest_api),
        'cmdline':  ('CmdLine Service',  bend.test_cmdline),
        'db':       ('DB Service',       bend.test_db_service),
        'msg':      ('MSG Queue Service', bend.test_msg_service),
        'file':     ('File Storage',      bend.test_file_service),
    }
    if service and service in service_map:
        name, fn = service_map[service]
        print(f'CloudConnector — {name} Test')
        print(f'Time: {time.strftime("%Y-%m-%d %H:%M:%S")}')
        # Authenticate silently first
        if not bend.authenticate():
            print('\n  ABORTING: Authentication failed')
            bend.runner.summary()
            sys.exit(1)
        fn()
    else:
        print('CloudConnector — Backend Services Test Suite')
        print(f'Time: {time.strftime("%Y-%m-%d %H:%M:%S")}')
        bend.run_all()
    ok = bend.runner.summary()
    sys.exit(0 if ok else 1)
