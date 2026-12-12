"""Shared test utilities for CloudConnector test suites."""

import json
import socket
import ssl
import sys
import urllib.request
import urllib.error

# ── SSL context for HTTPS calls ───────────────────────────────────────
ctx = ssl.create_default_context()
ctx.check_hostname = False
ctx.verify_mode = ssl.CERT_NONE

PASS = '\033[92mPASS\033[0m'
FAIL = '\033[91mFAIL\033[0m'


class TestRunner:
    """Simple test runner with pass/fail counting and formatted output."""

    def __init__(self):
        self.passed = 0
        self.failed = 0

    def test(self, name, condition):
        if condition:
            self.passed += 1
            print(f'  [PASS] {name}')
        else:
            self.failed += 1
            print(f'  [FAIL] {name}')

    @property
    def total(self):
        return self.passed + self.failed

    def summary(self):
        print(f'\n{"=" * 60}')
        print(f'Results: {self.passed}/{self.total} passed')
        if self.failed:
            print(f'  {self.failed} test(s) FAILED')
        else:
            print('  All tests passed!')
        print('=' * 60)
        return self.failed == 0


def http_get(url, timeout=5, token=None):
    """HTTP GET, returns parsed JSON or dict with _error key."""
    try:
        headers = {}
        if token:
            headers['Authorization'] = f'Bearer {token}'
        req = urllib.request.Request(url, headers=headers)
        _ctx = ctx if url.startswith('https') else None
        resp = urllib.request.urlopen(req, timeout=timeout, context=_ctx)
        return json.loads(resp.read().decode())
    except urllib.error.HTTPError as e:
        try:
            return json.loads(e.read().decode())
        except Exception:
            return {'_error': str(e), '_code': e.code}
    except Exception as e:
        return {'_error': str(e)}


def http_post(url, data, timeout=10, token=None):
    """HTTP POST JSON, returns parsed JSON or dict with _error key."""
    try:
        body = json.dumps(data).encode()
        headers = {'Content-Type': 'application/json'}
        if token:
            headers['Authorization'] = f'Bearer {token}'
        req = urllib.request.Request(url, data=body, headers=headers)
        _ctx = ctx if url.startswith('https') else None
        resp = urllib.request.urlopen(req, timeout=timeout, context=_ctx)
        return json.loads(resp.read().decode())
    except urllib.error.HTTPError as e:
        try:
            return json.loads(e.read().decode())
        except Exception:
            return {'_error': str(e), '_code': e.code}
    except Exception as e:
        return {'_error': str(e)}


def http_delete(url, timeout=5):
    """HTTP DELETE, returns parsed JSON or dict with _error key."""
    try:
        req = urllib.request.Request(url, method='DELETE')
        resp = urllib.request.urlopen(req, timeout=timeout)
        return json.loads(resp.read().decode())
    except Exception as e:
        return {'_error': str(e)}


def tcp_check(host, port, timeout=3):
    """TCP connectivity check. Returns True if connection succeeds."""
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.settimeout(timeout)
        s.connect((host, port))
        s.close()
        return True
    except Exception:
        return False
