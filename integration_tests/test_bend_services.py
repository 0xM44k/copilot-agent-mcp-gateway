#!/usr/bin/env python3
"""
CloudConnector — Backend Services Test Suite

Tests all 5 backend services directly via their host ports:
  - REST API Service   (9393) — health, users, parts inventory, login
  - CmdLine Service    (9083) — health, command execution
  - DB Service MariaDB (3308) — TCP connect, SQL queries via gateway
  - MSG Queue Service  (9085) — health, send, peek, receive, purge
  - File Storage       (9088) — health, upload, list, read, delete
"""

import json
import socket
import ssl
import sys
import time
import urllib.request
import urllib.error

# ── Config ─────────────────────────────────────────────────────────────
API_URL = 'http://localhost:9393'
CMD_URL = 'http://localhost:9083'
DB_HOST = 'localhost'
DB_PORT = 3308
MSG_URL = 'http://localhost:9085'
FILE_URL = 'http://localhost:9088'
GW_URL = 'https://localhost:5090/api/gateway-msg'

ctx = ssl.create_default_context()
ctx.check_hostname = False
ctx.verify_mode = ssl.CERT_NONE

PASS = '\033[92mPASS\033[0m'
FAIL = '\033[91mFAIL\033[0m'
passed = 0
failed = 0


def test(name, condition):
    global passed, failed
    if condition:
        passed += 1
        print(f'  [PASS] {name}')
    else:
        failed += 1
        print(f'  [FAIL] {name}')


def http_get(url, timeout=5):
    try:
        req = urllib.request.Request(url)
        resp = urllib.request.urlopen(req, timeout=timeout, context=ctx if url.startswith('https') else None)
        return json.loads(resp.read().decode())
    except Exception as e:
        return {'_error': str(e)}


def http_post(url, data, timeout=10):
    try:
        body = json.dumps(data).encode()
        req = urllib.request.Request(url, data=body, headers={'Content-Type': 'application/json'})
        resp = urllib.request.urlopen(req, timeout=timeout, context=ctx if url.startswith('https') else None)
        return json.loads(resp.read().decode())
    except urllib.error.HTTPError as e:
        try:
            return json.loads(e.read().decode())
        except Exception:
            return {'_error': str(e), '_code': e.code}
    except Exception as e:
        return {'_error': str(e)}


def tcp_check(host, port, timeout=3):
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.settimeout(timeout)
        s.connect((host, port))
        s.close()
        return True
    except Exception:
        return False


# ═══════════════════════════════════════════════════════════════════════
# 1. REST API SERVICE
# ═══════════════════════════════════════════════════════════════════════
def http_get_auth(url, token, timeout=5):
    try:
        req = urllib.request.Request(url, headers={'Authorization': f'Bearer {token}'})
        resp = urllib.request.urlopen(req, timeout=timeout, context=ctx if url.startswith('https') else None)
        return json.loads(resp.read().decode())
    except urllib.error.HTTPError as e:
        try:
            return json.loads(e.read().decode())
        except Exception:
            return {'_error': str(e), '_code': e.code}
    except Exception as e:
        return {'_error': str(e)}


def test_rest_api():
    print('\n' + '=' * 60)
    print('REST API SERVICE — Direct (localhost:9393)')
    print('=' * 60)

    # Health
    r = http_get(f'{API_URL}/health')
    test('Health endpoint responds', r.get('status') == 'healthy')
    test('Service name correct', r.get('service') == 'rest-service')

    # Login with known service account
    r = http_post(f'{API_URL}/api/login', {'email': 'svcacct_pos@cc.com', 'password': 'SvcAcct2024!'})
    token = r.get('token', '')
    test('Service account login succeeds', bool(token))

    # Login with bad credentials
    r = http_post(f'{API_URL}/api/login', {'email': 'bad@bad.com', 'password': 'wrong'})
    test('Bad login rejected', 'token' not in r or not r.get('token'))

    # Authenticated endpoints (require JWT)
    # User list
    r = http_get_auth(f'{API_URL}/api/users', token)
    test('Users endpoint returns list', isinstance(r, list) and len(r) > 0)
    if isinstance(r, list) and len(r) > 0:
        test('User has email field', 'email' in r[0])

    # Parts inventory
    r = http_get_auth(f'{API_URL}/api/parts', token)
    test('Parts inventory returns list', isinstance(r, list))
    if isinstance(r, list) and len(r) > 0:
        test('Part has name field', 'name' in r[0] or 'part_name' in r[0])

    # Parts summary
    r = http_get_auth(f'{API_URL}/api/parts/summary', token)
    test('Parts summary responds', '_error' not in r)

    # Service catalog
    r = http_get_auth(f'{API_URL}/api/services', token)
    test('Service catalog responds', '_error' not in r)


# ═══════════════════════════════════════════════════════════════════════
# 2. CMDLINE SERVICE
# ═══════════════════════════════════════════════════════════════════════
def test_cmdline():
    print('\n' + '=' * 60)
    print('CMDLINE SERVICE — Direct (localhost:9083)')
    print('=' * 60)

    # Health
    r = http_get(f'{CMD_URL}/health')
    test('Health endpoint responds', r.get('status') == 'healthy')

    # Execute uptime
    r = http_post(f'{CMD_URL}/api/execute', {'command': 'uptime'})
    test('Uptime command executes', 'output' in r or 'stdout' in r or 'result' in r or '_error' not in r)

    # Execute hostname
    r = http_post(f'{CMD_URL}/api/execute', {'command': 'hostname'})
    test('Hostname command executes', '_error' not in r)

    # Execute df
    r = http_post(f'{CMD_URL}/api/execute', {'command': 'df -h'})
    test('Disk usage command executes', '_error' not in r)

    # Execute free
    r = http_post(f'{CMD_URL}/api/execute', {'command': 'free -m'})
    test('Memory command executes', '_error' not in r)


# ═══════════════════════════════════════════════════════════════════════
# 3. DB SERVICE (MariaDB)
# ═══════════════════════════════════════════════════════════════════════
def test_db_service():
    print('\n' + '=' * 60)
    print('DB SERVICE (MariaDB) — TCP (localhost:3308)')
    print('=' * 60)

    # TCP connectivity
    test('TCP connect to MariaDB', tcp_check(DB_HOST, DB_PORT))

    # SQL via gateway — SHOW TABLES
    r = http_post(GW_URL, {'message': 'DB:SHOW TABLES'})
    test('SHOW TABLES via gateway', 'rows' in r or 'result' in r or 'data' in r or '_error' not in r)

    # SQL via gateway — parts count
    r = http_post(GW_URL, {'message': 'DB:SELECT COUNT(*) as cnt FROM parts_inventory'})
    has_data = False
    if 'rows' in r and isinstance(r['rows'], list) and len(r['rows']) > 0:
        has_data = True
    elif 'result' in r:
        has_data = True
    test('Parts count query returns data', has_data)

    # SQL via gateway — users table
    r = http_post(GW_URL, {'message': 'DB:SELECT COUNT(*) as cnt FROM users'})
    test('Users count query executes', '_error' not in r)

    # SQL via gateway — version
    r = http_post(GW_URL, {'message': 'DB:SELECT VERSION() as version'})
    test('VERSION() query executes', '_error' not in r)


# ═══════════════════════════════════════════════════════════════════════
# 4. MSG QUEUE SERVICE
# ═══════════════════════════════════════════════════════════════════════
def test_msg_service():
    print('\n' + '=' * 60)
    print('MSG QUEUE SERVICE — Direct (localhost:9085)')
    print('=' * 60)

    # Health
    r = http_get(f'{MSG_URL}/health')
    test('Health endpoint responds', r.get('status') == 'healthy')

    # Purge first for clean state
    http_post(f'{MSG_URL}/api/purge', {'queue': 'inbound'})
    http_post(f'{MSG_URL}/api/purge', {'queue': 'outbound'})

    # Send to inbound
    r = http_post(f'{MSG_URL}/api/send', {'queue': 'inbound', 'body': 'test-bend-msg-1', 'priority': 'normal'})
    test('Send to inbound queue', r.get('status') == 'queued' or r.get('ok'))

    # Depth check
    r = http_get(f'{MSG_URL}/api/depth')
    test('Inbound depth >= 1', r.get('inbound', 0) >= 1)

    # Peek (non-destructive) — POST with queue
    r = http_post(f'{MSG_URL}/api/peek', {'queue': 'inbound'})
    test('Peek returns message', 'body' in r or 'message' in r or ('messages' in r and len(r['messages']) > 0))

    # Receive (dequeue)
    r = http_post(f'{MSG_URL}/api/receive', {'queue': 'inbound'})
    test('Receive dequeues message', 'messages' in r or 'body' in r or 'message' in r)

    # Send to outbound
    r = http_post(f'{MSG_URL}/api/send', {'queue': 'outbound', 'body': 'test-bend-msg-out', 'priority': 'urgent'})
    test('Send to outbound queue', r.get('status') == 'queued' or r.get('ok'))

    # Status
    r = http_get(f'{MSG_URL}/api/status')
    test('Status endpoint responds', '_error' not in r)

    # Cleanup
    http_post(f'{MSG_URL}/api/purge', {'queue': 'inbound'})
    http_post(f'{MSG_URL}/api/purge', {'queue': 'outbound'})


# ═══════════════════════════════════════════════════════════════════════
# 5. FILE STORAGE SERVICE
# ═══════════════════════════════════════════════════════════════════════
def test_file_service():
    print('\n' + '=' * 60)
    print('FILE STORAGE SERVICE — Direct (localhost:9088)')
    print('=' * 60)

    # Health
    r = http_get(f'{FILE_URL}/health')
    test('Health endpoint responds', r.get('status') == 'healthy')

    # Upload a test file
    test_content = f'BEnd test file created at {time.strftime("%Y-%m-%d %H:%M:%S")}'
    r = http_post(f'{FILE_URL}/api/upload', {'filename': 'bend_test.txt', 'content': test_content})
    test('Upload file succeeds', r.get('status') == 'uploaded' or r.get('ok') or 'filename' in r)

    # List files
    r = http_get(f'{FILE_URL}/api/list')
    files = r.get('files', r.get('data', []))
    test('List returns files', isinstance(files, list) and len(files) > 0)

    # Read file
    r = http_get(f'{FILE_URL}/api/read/bend_test.txt')
    test('Read file returns content', 'content' in r or 'data' in r)

    # Storage info
    r = http_get(f'{FILE_URL}/api/info')
    test('Storage info responds', '_error' not in r)

    # Delete file
    try:
        req = urllib.request.Request(f'{FILE_URL}/api/delete/bend_test.txt', method='DELETE')
        resp = urllib.request.urlopen(req, timeout=5)
        r = json.loads(resp.read().decode())
        test('Delete file succeeds', r.get('status') == 'deleted' or r.get('ok'))
    except Exception as e:
        test('Delete file succeeds', False)

    # Verify deletion
    r = http_get(f'{FILE_URL}/api/read/bend_test.txt')
    test('Deleted file returns 404', '_error' in r or r.get('error'))


# ═══════════════════════════════════════════════════════════════════════
# MAIN
# ═══════════════════════════════════════════════════════════════════════
if __name__ == '__main__':
    print('CloudConnector — Backend Services Test Suite')
    print(f'Time: {time.strftime("%Y-%m-%d %H:%M:%S")}')

    test_rest_api()
    test_cmdline()
    test_db_service()
    test_msg_service()
    test_file_service()

    total = passed + failed
    print('\n' + '=' * 60)
    print(f'Results: {passed}/{total} passed')
    if failed:
        print(f'  {failed} test(s) FAILED')
    else:
        print('  All tests passed!')
    print('=' * 60)
    sys.exit(0 if failed == 0 else 1)
