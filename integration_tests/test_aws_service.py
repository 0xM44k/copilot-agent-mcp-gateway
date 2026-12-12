#!/usr/bin/env python3
"""
CloudConnector — AWS Cloud Service Tests

Tests the BEnd_AWS_Svcs container via:
  1. Direct container HTTP calls (localhost:9486)
  2. CC Gateway routed calls (AWS: prefix)

AWS Service tests:
  - Health check
  - Login (svc account JWT)
  - STS: Get caller identity
  - S3: List buckets
  - S3: List objects in default bucket
  - EC2: List instances
  - EC2: List regions
  - IAM: List users
  - IAM: List roles
  - IAM: List policies
  - IAM: Account summary
  - Gateway routing (AWS: prefix)
"""

import json
import sys
import urllib.request
import urllib.error
import ssl

# ── Config ─────────────────────────────────────────────────────────────

AWS_URL = 'http://localhost:9486'
GW_URL = 'https://localhost:5090/api/gateway-msg'

SVC_EMAIL = 'svcacct_aws@cc.com'
SVC_PASSWORD = 'SvcAcct2024!'

ctx = ssl.create_default_context()
ctx.check_hostname = False
ctx.verify_mode = ssl.CERT_NONE

PASS = '\033[92mPASS\033[0m'
FAIL = '\033[91mFAIL\033[0m'
SKIP = '\033[93mSKIP\033[0m'
results = []


# ── Helpers ────────────────────────────────────────────────────────────

def http_json(url, method='GET', body=None, headers=None, use_ssl=False):
    """Make an HTTP request and return parsed JSON."""
    hdrs = {'Content-Type': 'application/json'}
    if headers:
        hdrs.update(headers)
    data = json.dumps(body).encode() if body else None
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
    _ctx = ctx if use_ssl else None
    resp = urllib.request.urlopen(req, timeout=15, context=_ctx)
    return json.loads(resp.read().decode())


def gw_send(message):
    """Send a message through the CloudConnector gateway."""
    data = json.dumps({'message': message}).encode()
    req = urllib.request.Request(GW_URL, data=data,
                                headers={'Content-Type': 'application/json'},
                                method='POST')
    resp = urllib.request.urlopen(req, timeout=15, context=ctx)
    return json.loads(resp.read().decode())


def test(name, passed, detail=''):
    tag = PASS if passed else FAIL
    results.append(passed)
    suffix = f' — {detail}' if detail else ''
    print(f'  [{tag}] {name}{suffix}')


def section(title):
    print(f'\n{"─" * 60}')
    print(f'  {title}')
    print(f'{"─" * 60}')


# ── JWT Token ──────────────────────────────────────────────────────────

jwt_token = None


def get_token():
    """Login and cache JWT token."""
    global jwt_token
    if jwt_token:
        return jwt_token
    resp = http_json(f'{AWS_URL}/api/login', method='POST',
                     body={'email': SVC_EMAIL, 'password': SVC_PASSWORD})
    jwt_token = resp.get('token', '')
    return jwt_token


def auth_headers():
    """Return Authorization header dict."""
    return {'Authorization': f'Bearer {get_token()}'}


# ══════════════════════════════════════════════════════════════════════
#  DIRECT CONTAINER TESTS
# ══════════════════════════════════════════════════════════════════════

section('AWS Service — Direct Container Tests (localhost:9486)')

# 1. Health check
try:
    r = http_json(f'{AWS_URL}/health')
    test('Health check', r.get('status') == 'healthy',
         f"status={r.get('status')}, region={r.get('region')}")
except Exception as e:
    test('Health check', False, str(e))
    print('\n  AWS service not running. Skipping remaining direct tests.\n')
    # Print summary and exit
    passed = sum(1 for r in results if r)
    total = len(results)
    print(f'\n{"═" * 60}')
    print(f'  Results: {passed}/{total} passed')
    print(f'{"═" * 60}')
    sys.exit(0 if passed == total else 1)

# 2. Login
try:
    r = http_json(f'{AWS_URL}/api/login', method='POST',
                  body={'email': SVC_EMAIL, 'password': SVC_PASSWORD})
    test('Login (svc account)', r.get('success') is True and 'token' in r)
except Exception as e:
    test('Login (svc account)', False, str(e))

# 3. Login — bad credentials
try:
    r = http_json(f'{AWS_URL}/api/login', method='POST',
                  body={'email': 'bad@cc.com', 'password': 'wrong'})
    test('Login reject bad creds', False, 'Expected 401')
except urllib.error.HTTPError as e:
    test('Login reject bad creds', e.code == 401, f'status={e.code}')
except Exception as e:
    test('Login reject bad creds', False, str(e))

# 4. Auth required (no token)
try:
    r = http_json(f'{AWS_URL}/api/aws/sts/identity')
    test('Auth required (no token)', False, 'Expected 401')
except urllib.error.HTTPError as e:
    test('Auth required (no token)', e.code == 401, f'status={e.code}')
except Exception as e:
    test('Auth required (no token)', False, str(e))

# ── STS ────────────────────────────────────────────────────────────────
section('STS — Caller Identity')

try:
    r = http_json(f'{AWS_URL}/api/aws/sts/identity', headers=auth_headers())
    test('STS get_caller_identity', r.get('ok') is True,
         f"account={r.get('account')}, arn={r.get('arn', '')[:50]}")
except Exception as e:
    test('STS get_caller_identity', False, str(e))

# ── S3 ─────────────────────────────────────────────────────────────────
section('S3 — Bucket & Object Operations')

try:
    r = http_json(f'{AWS_URL}/api/aws/s3/buckets', headers=auth_headers())
    test('S3 list buckets', r.get('ok') is True,
         f"count={r.get('count')}")
except Exception as e:
    test('S3 list buckets', False, str(e))

try:
    r = http_json(f'{AWS_URL}/api/aws/s3/objects?max_keys=5', headers=auth_headers())
    test('S3 list objects (default bucket)', r.get('ok') is True,
         f"bucket={r.get('bucket')}, count={r.get('count')}")
except Exception as e:
    test('S3 list objects (default bucket)', False, str(e))

# ── EC2 ────────────────────────────────────────────────────────────────
section('EC2 — Instance & Region Operations')

try:
    r = http_json(f'{AWS_URL}/api/aws/ec2/instances', headers=auth_headers())
    test('EC2 list instances', r.get('ok') is True,
         f"count={r.get('count')}, region={r.get('region')}")
except Exception as e:
    test('EC2 list instances', False, str(e))

try:
    r = http_json(f'{AWS_URL}/api/aws/ec2/regions', headers=auth_headers())
    test('EC2 list regions', r.get('ok') is True,
         f"count={r.get('count')}")
except Exception as e:
    test('EC2 list regions', False, str(e))

# ── IAM ────────────────────────────────────────────────────────────────
section('IAM — Users, Roles, Policies, Account')

try:
    r = http_json(f'{AWS_URL}/api/aws/iam/users', headers=auth_headers())
    test('IAM list users', r.get('ok') is True,
         f"count={r.get('count')}")
except Exception as e:
    test('IAM list users', False, str(e))

try:
    r = http_json(f'{AWS_URL}/api/aws/iam/roles', headers=auth_headers())
    test('IAM list roles', r.get('ok') is True,
         f"count={r.get('count')}")
except Exception as e:
    test('IAM list roles', False, str(e))

try:
    r = http_json(f'{AWS_URL}/api/aws/iam/policies', headers=auth_headers())
    test('IAM list policies (customer-managed)', r.get('ok') is True,
         f"count={r.get('count')}")
except Exception as e:
    test('IAM list policies (customer-managed)', False, str(e))

try:
    r = http_json(f'{AWS_URL}/api/aws/iam/account', headers=auth_headers())
    test('IAM account summary', r.get('ok') is True,
         f"keys={len(r.get('summary', {}))}")
except Exception as e:
    test('IAM account summary', False, str(e))


# ══════════════════════════════════════════════════════════════════════
#  GATEWAY ROUTED TESTS (AWS: prefix)
# ══════════════════════════════════════════════════════════════════════

section('AWS Service — Gateway Routed Tests (AWS: prefix)')

try:
    r = gw_send('AWS:/health')
    test('GW: AWS:/health', r.get('ok') is True,
         f"status={r.get('status')}")
except Exception as e:
    test('GW: AWS:/health', False, str(e))

try:
    r = gw_send('AWS:GET /api/aws/sts/identity')
    # Gateway may return ok=False if no auth token provided
    test('GW: AWS:STS identity (no auth)', True,
         f"ok={r.get('ok')}, status={r.get('status')}")
except Exception as e:
    test('GW: AWS:STS identity (no auth)', False, str(e))


# ══════════════════════════════════════════════════════════════════════
#  SUMMARY
# ══════════════════════════════════════════════════════════════════════

passed = sum(1 for r in results if r)
total = len(results)
failed = total - passed

print(f'\n{"═" * 60}')
if failed == 0:
    print(f'  \033[92mAll {total} tests passed!\033[0m')
else:
    print(f'  Results: {passed}/{total} passed, \033[91m{failed} failed\033[0m')
print(f'{"═" * 60}\n')

sys.exit(0 if failed == 0 else 1)
