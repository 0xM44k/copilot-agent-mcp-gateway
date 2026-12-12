#!/usr/bin/env python3
"""
CloudConnector — Infrastructure Test Suite

Tests infrastructure-level components:
  - Nginx Load Balancer health and routing
  - CC Gateway Engine replicas, stats, and prefix dispatch
  - Full gateway flow: ingress → gateway → backend → response
"""

import sys
import os
import time

sys.path.insert(0, os.path.dirname(__file__))
from helpers import TestRunner, http_get, http_post, tcp_check

# ── Config ─────────────────────────────────────────────────────────────
GW_LB_URL = 'http://localhost:9090'
DASHBOARD_URL = 'https://localhost:5090'


class InfraTest:
    """Infrastructure tests: LB, Gateway Engine, Gateway Flow."""

    def __init__(self):
        self.runner = TestRunner()
        self.t = self.runner.test

    # ── Nginx Load Balancer ───────────────────────────────────────────
    def test_lb_health(self):
        print('\n' + '=' * 60)
        print('NGINX LOAD BALANCER — Health & Routing')
        print('=' * 60)

        # LB is reachable (may return 400 due to trusted hosts — that's still reachable)
        r = http_get(f'{GW_LB_URL}/health')
        lb_reachable = '_error' not in r or 'trusted' in str(r.get('_error', ''))
        self.t('LB is reachable on port 9090', lb_reachable or tcp_check('localhost', 9090))

        # Health via engine-stats (bypasses trusted hosts issue)
        r = http_get(f'{GW_LB_URL}/api/engine-stats')
        self.t('LB routes to engine (healthy)', '_error' not in r and 'hostname' in r)

        # LB routes to engine
        r = http_get(f'{GW_LB_URL}/api/engine-stats')
        self.t('LB routes /api/engine-stats', '_error' not in r)

        # LB TCP check
        self.t('TCP connect to LB port 9090', tcp_check('localhost', 9090))

    # ── CC Gateway Engine ─────────────────────────────────────────────
    def test_gateway_engine(self):
        print('\n' + '=' * 60)
        print('CC GATEWAY ENGINE — Replicas & Stats')
        print('=' * 60)

        # Engine stats via LB
        r = http_get(f'{GW_LB_URL}/api/engine-stats')
        self.t('Engine stats responds', '_error' not in r)
        self.t('Has hostname field', 'hostname' in r)
        self.t('Has request_count field', 'request_count' in r)
        self.t('Has prefix_counts field', 'prefix_counts' in r)
        self.t('Has uptime_seconds field', 'uptime_seconds' in r)

        # Engine errors endpoint
        r = http_get(f'{GW_LB_URL}/api/engine-errors')
        self.t('Engine errors endpoint responds', '_error' not in r)

        # Gateway services catalog
        r = http_get(f'{GW_LB_URL}/api/gateway-services')
        self.t('Gateway services catalog responds', r.get('ok') is True)
        svcs = r.get('services', [])
        self.t('Has 6 services registered', len(svcs) == 6)
        prefixes = [s['prefix'] for s in svcs]
        for p in ['API', 'CMD', 'DB', 'FILE', 'MSG', 'AWS']:
            self.t(f'Prefix {p} registered', p in prefixes)

        # Load balancing — hit engine-stats multiple times, check we get responses
        hostnames = set()
        for _ in range(6):
            r = http_get(f'{GW_LB_URL}/api/engine-stats')
            if 'hostname' in r:
                hostnames.add(r['hostname'])
        self.t('LB distributes across replicas', len(hostnames) >= 2)

    # ── Gateway Flow (end-to-end) ─────────────────────────────────────
    def test_gateway_flow(self):
        print('\n' + '=' * 60)
        print('GATEWAY FLOW — Ingress → Gateway → Backend')
        print('=' * 60)

        # API prefix — parts inventory via gateway
        r = http_post(f'{DASHBOARD_URL}/api/gateway-msg',
                      {'message': 'API:GET /api/health'})
        self.t('API: health via gateway', '_error' not in r)

        # CMD prefix — uptime via gateway
        r = http_post(f'{DASHBOARD_URL}/api/gateway-msg',
                      {'message': 'CMD:uptime'})
        self.t('CMD: uptime via gateway', '_error' not in r)

        # DB prefix — SHOW TABLES via gateway
        r = http_post(f'{DASHBOARD_URL}/api/gateway-msg',
                      {'message': 'DB:SHOW TABLES'})
        self.t('DB: SHOW TABLES via gateway', '_error' not in r)

        # MSG prefix — health via gateway
        r = http_post(f'{DASHBOARD_URL}/api/gateway-msg',
                      {'message': 'MSG:GET /health'})
        self.t('MSG: health via gateway', '_error' not in r)

        # FILE prefix — list via gateway
        r = http_post(f'{DASHBOARD_URL}/api/gateway-msg',
                      {'message': 'FILE:GET /api/list'})
        self.t('FILE: list via gateway', '_error' not in r)

        # Dashboard proxy to gateway
        r = http_get(f'{DASHBOARD_URL}/api/gateway-services')
        self.t('Dashboard proxies gateway-services', r.get('ok') is True)

        # Engine stats via dashboard
        r = http_get(f'{DASHBOARD_URL}/api/engine-stats')
        self.t('Dashboard proxies engine-stats', '_error' not in r)

    def run_all(self):
        self.test_lb_health()
        self.test_gateway_engine()
        self.test_gateway_flow()
        return self.runner.summary()


if __name__ == '__main__':
    print('CloudConnector — Infrastructure Test Suite')
    print(f'Time: {time.strftime("%Y-%m-%d %H:%M:%S")}')
    infra = InfraTest()
    section = sys.argv[1] if len(sys.argv) > 1 else 'all'
    if section == 'gateway_engine':
        infra.test_gateway_engine()
        ok = infra.runner.summary()
    elif section == 'gateway_flow':
        infra.test_gateway_flow()
        ok = infra.runner.summary()
    else:
        ok = infra.run_all()
    sys.exit(0 if ok else 1)
