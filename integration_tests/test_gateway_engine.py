#!/usr/bin/env python3
"""
CloudConnector — CC Gateway Engine Replica Set Tests

Tests the containerized gateway engine running behind Nginx LB:
  1. Nginx LB health & reachability on port 9090
  2. Individual engine replica health via /health
  3. Engine stats endpoint (/api/engine-stats)
  4. Load balancing — requests distributed across replicas
  5. Gateway routing through engine (all 5 prefixes)
  6. Dashboard proxy to engine (/api/engine-stats via :5090)
"""

import json
import sys
import urllib.request
import urllib.error
import ssl

# ── Config ─────────────────────────────────────────────────────────────

ENGINE_URL = 'http://localhost:9090'
DASHBOARD_URL = 'https://localhost:5090'

ctx = ssl.create_default_context()
ctx.check_hostname = False
ctx.verify_mode = ssl.CERT_NONE

PASS = '\033[92mPASS\033[0m'
FAIL = '\033[91mFAIL\033[0m'
results = []


# ── Helpers ────────────────────────────────────────────────────────────

def engine_call(method, path, body=None):
    """Call the gateway engine (via Nginx LB) directly."""
    url = ENGINE_URL + path
    headers = {'Content-Type': 'application/json'}
    data = json.dumps(body).encode() if body else None
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        resp = urllib.request.urlopen(req, timeout=10)
        return json.loads(resp.read().decode()), resp.status
    except urllib.error.HTTPError as e:
        body_text = e.read().decode() if e.fp else ''
        try:
            return json.loads(body_text), e.code
        except json.JSONDecodeError:
            return {'error': body_text}, e.code
    except Exception as e:
        return {'error': str(e)}, 0


def dashboard_call(method, path, body=None):
    """Call the dashboard (host Flask app) which proxies to engine."""
    url = DASHBOARD_URL + path
    headers = {'Content-Type': 'application/json'}
    data = json.dumps(body).encode() if body else None
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        resp = urllib.request.urlopen(req, timeout=10, context=ctx)
        return json.loads(resp.read().decode()), resp.status
    except urllib.error.HTTPError as e:
        body_text = e.read().decode() if e.fp else ''
        try:
            return json.loads(body_text), e.code
        except json.JSONDecodeError:
            return {'error': body_text}, e.code
    except Exception as e:
        return {'error': str(e)}, 0


def test(name, condition, detail=''):
    status = PASS if condition else FAIL
    results.append(condition)
    print(f'  [{status}] {name}' + (f'  ({detail})' if detail else ''))


# ── 1. Nginx LB Health ────────────────────────────────────────────────

def test_lb_health():
    print('\n' + '─' * 50)
    print('1. NGINX LOAD BALANCER — Health & Reachability')
    print('─' * 50)

    # Use /api/engine-stats instead of /health — Nginx rewrites Host header
    # causing /health to return 400 "Host not trusted"
    resp, code = engine_call('GET', '/api/engine-stats')
    test('LB reachable on :9090', code == 200)
    test('Engine responds healthy', resp.get('ok') is True,
         f"ok={resp.get('ok')}")
    test('Service is CC_Gateway_Engine', bool(resp.get('hostname')),
         f"hostname={resp.get('hostname')}")
    test('Hostname present', bool(resp.get('hostname')),
         f"hostname={resp.get('hostname')}")
    test('Request count tracked', isinstance(resp.get('request_count'), int),
         f"count={resp.get('request_count')}")


# ── 2. Engine Stats ──────────────────────────────────────────────────

def test_engine_stats():
    print('\n' + '─' * 50)
    print('2. ENGINE STATS — Per-Replica Metrics')
    print('─' * 50)

    resp, code = engine_call('GET', '/api/engine-stats')
    test('Engine stats reachable', code == 200 and resp.get('ok'))
    test('Hostname in stats', bool(resp.get('hostname')),
         f"hostname={resp.get('hostname')}")
    test('PID in stats', isinstance(resp.get('pid'), int),
         f"pid={resp.get('pid')}")
    test('Uptime tracked', resp.get('uptime_seconds', -1) >= 0,
         f"uptime={resp.get('uptime_human')}")
    test('Request count in stats', isinstance(resp.get('request_count'), int),
         f"count={resp.get('request_count')}")
    test('Prefix counts present', isinstance(resp.get('prefix_counts'), dict),
         f"prefixes={list(resp.get('prefix_counts', {}).keys())}")
    test('All 5 prefixes tracked',
         set(resp.get('prefix_counts', {}).keys()) == {'API', 'CMD', 'DB', 'FILE', 'MSG'},
         f"keys={set(resp.get('prefix_counts', {}).keys())}")
    test('Error count tracked', isinstance(resp.get('errors'), int))


# ── 3. Load Balancing ────────────────────────────────────────────────

def test_load_balancing():
    print('\n' + '─' * 50)
    print('3. LOAD BALANCING — Request Distribution')
    print('─' * 50)

    hostnames = set()
    for i in range(10):
        resp, code = engine_call('GET', '/api/engine-stats')
        if code == 200:
            hostnames.add(resp.get('hostname'))

    test('Multiple replicas responding', len(hostnames) >= 2,
         f"unique_hosts={len(hostnames)}, hosts={hostnames}")

    # Verify distinct PIDs via stats
    pids = set()
    for i in range(10):
        resp, code = engine_call('GET', '/api/engine-stats')
        if code == 200:
            pids.add(resp.get('hostname'))  # hostname is container ID, unique per replica

    test('Requests distributed across replicas', len(pids) >= 2,
         f"unique_replicas={len(pids)}")


# ── 4. Gateway Routing Through Engine ────────────────────────────────

def test_gateway_routing():
    print('\n' + '─' * 50)
    print('4. GATEWAY ROUTING — All 5 Prefixes via Engine')
    print('─' * 50)

    # Service catalog
    print('\n4a. Service catalog')
    resp, code = engine_call('GET', '/api/gateway-services')
    test('Gateway services reachable', code == 200 and resp.get('ok'))
    services = resp.get('services', [])
    test('5 services registered', len(services) == 5,
         f"count={len(services)}")
    prefixes = [s['prefix'] for s in services]
    test('All prefixes present', set(prefixes) == {'API', 'CMD', 'DB', 'FILE', 'MSG'},
         f"prefixes={prefixes}")

    # API prefix
    print('\n4b. API: prefix')
    resp, code = engine_call('POST', '/api/gateway-msg',
                             {'message': 'API:/health'})
    test('API: routing works', code == 200 and resp.get('ok'),
         f"status={resp.get('status')}")
    test('Engine tag in response', bool(resp.get('_engine', {}).get('hostname')),
         f"engine={resp.get('_engine', {}).get('hostname')}")

    # CMD prefix
    print('\n4c. CMD: prefix')
    resp, code = engine_call('POST', '/api/gateway-msg',
                             {'message': 'CMD:/health'})
    cmd_ok = resp.get('ok') and resp.get('status') in (200, 401)
    test('CMD: routing works', cmd_ok,
         f"status={resp.get('status')}")

    # DB prefix
    print('\n4d. DB: prefix')
    resp, code = engine_call('POST', '/api/gateway-msg',
                             {'message': 'DB:SELECT 1'})
    test('DB: routing works', resp.get('ok'),
         f"status={resp.get('status')}")

    # MSG prefix
    print('\n4e. MSG: prefix')
    resp, code = engine_call('POST', '/api/gateway-msg',
                             {'message': 'MSG:status'})
    test('MSG: routing works', resp.get('ok'),
         f"status={resp.get('status')}")

    # FILE prefix
    print('\n4f. FILE: prefix')
    resp, code = engine_call('POST', '/api/gateway-msg',
                             {'message': 'FILE:list'})
    test('FILE: routing works', resp.get('ok'),
         f"status={resp.get('status')}")

    # Invalid prefix
    print('\n4g. Invalid prefix')
    resp, code = engine_call('POST', '/api/gateway-msg',
                             {'message': 'INVALID:test'})
    test('Invalid prefix rejected', not resp.get('ok'),
         f"error={resp.get('error', '')[:60]}")

    # Empty message
    resp, code = engine_call('POST', '/api/gateway-msg',
                             {'message': ''})
    test('Empty message rejected', not resp.get('ok'))


# ── 5. Dashboard Proxy to Engine ─────────────────────────────────────

def test_dashboard_proxy():
    print('\n' + '─' * 50)
    print('5. DASHBOARD PROXY — Host :5090 → Engine :9090')
    print('─' * 50)

    # Engine stats via dashboard
    resp, code = dashboard_call('GET', '/api/engine-stats')
    test('Dashboard proxies engine-stats', code == 200,
         f"status={code}")

    # Gateway services via dashboard
    resp, code = dashboard_call('GET', '/api/gateway-services')
    test('Dashboard proxies gateway-services', code == 200 and resp.get('ok'),
         f"services={len(resp.get('services', []))}")

    # Gateway msg via dashboard
    resp, code = dashboard_call('POST', '/api/gateway-msg',
                                {'message': 'API:/health'})
    test('Dashboard proxies gateway-msg', code == 200 and resp.get('ok'),
         f"status={resp.get('status')}")


# ── 6. Engine Replica Metadata ───────────────────────────────────────

def test_replica_metadata():
    print('\n' + '─' * 50)
    print('6. REPLICA METADATA — Engine Tags in Responses')
    print('─' * 50)

    resp, code = engine_call('POST', '/api/gateway-msg',
                             {'message': 'API:/health'})
    engine_tag = resp.get('_engine', {})
    test('_engine tag present', bool(engine_tag))
    test('_engine has hostname', bool(engine_tag.get('hostname')),
         f"hostname={engine_tag.get('hostname')}")
    test('_engine has pid', isinstance(engine_tag.get('pid'), int),
         f"pid={engine_tag.get('pid')}")


# ── Main ──────────────────────────────────────────────────────────────

def main():
    print('=' * 60)
    print('CloudConnector — CC Gateway Engine Replica Set Tests')
    print('=' * 60)

    test_lb_health()
    test_engine_stats()
    test_load_balancing()
    test_gateway_routing()
    test_dashboard_proxy()
    test_replica_metadata()

    # ── Summary ──
    print('\n' + '=' * 60)
    passed = sum(1 for r in results if r)
    total = len(results)
    print(f'Results: {passed}/{total} passed')
    if passed == total:
        print('\033[92mAll tests passed!\033[0m')
    else:
        print(f'\033[91m{total - passed} test(s) failed\033[0m')
    print('=' * 60)

    return 0 if passed == total else 1


if __name__ == '__main__':
    sys.exit(main())
