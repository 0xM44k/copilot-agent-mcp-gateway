"""SupplierChangeCoPilot — Test Suite Runner Service.

Manages test suite discovery, execution, and result parsing.

Class:
    TestService — Run test suites and parse results.
"""

import os
import re
import subprocess
import sys


class TestService:
    """Test suite runner for CloudConnector backend services."""

    def __init__(self, app_dir):
        self.app_dir = app_dir
        self.test_dir = os.path.join(app_dir, 'integration_tests')
        self.python = sys.executable if sys.executable else 'python3'
        self.suites = {
            'infra': {
                'name': 'Infrastructure Tests',
                'file': 'tests/test_infra.py',
                'category': 'infra',
                'description': 'Nginx LB, Gateway Engine replicas, gateway flow (ingress → backend)',
            },
            'gateway_engine': {
                'name': 'CC Gateway Engine Tests',
                'file': 'tests/test_infra.py',
                'args': ['gateway_engine'],
                'category': 'infra',
                'description': 'Engine stats, service catalog, replica load distribution',
            },
            'gateway_flow': {
                'name': 'Gateway Flow Tests',
                'file': 'tests/test_infra.py',
                'args': ['gateway_flow'],
                'category': 'infra',
                'description': 'Ingress through the gateway to API, CMD, DB, MSG, and FILE',
            },
            'bend_rest_api': {
                'name': 'REST API Service',
                'file': 'tests/test_bend.py',
                'args': ['rest_api'],
                'category': 'bend',
                'description': 'Health, login/auth, users list, parts inventory, service catalog',
            },
            'bend_cmdline': {
                'name': 'CmdLine Service',
                'file': 'tests/test_bend.py',
                'args': ['cmdline'],
                'category': 'bend',
                'description': 'Health, uptime, hostname, disk usage, memory',
            },
            'bend_db': {
                'name': 'DB Service (MariaDB)',
                'file': 'tests/test_bend.py',
                'args': ['db'],
                'category': 'bend',
                'description': 'TCP connect, SHOW TABLES, users/parts/ad_users counts, VERSION',
            },
            'bend_msg': {
                'name': 'MSG Queue Service',
                'file': 'tests/test_bend.py',
                'args': ['msg'],
                'category': 'bend',
                'description': 'Health, send, depth, peek, receive, outbound, status, purge',
            },
            'bend_file': {
                'name': 'File Storage Service',
                'file': 'tests/test_bend.py',
                'args': ['file'],
                'category': 'bend',
                'description': 'Health, upload, list, read, info, delete, verify deletion',
            },
        }

    def list_suites(self):
        """Return list of available test suites."""
        return [
            {'id': k, 'name': v['name'], 'description': v['description'],
             'category': v.get('category', 'other')}
            for k, v in self.suites.items()
        ]

    def run_suite(self, suite_id, test_email='', test_password=''):
        """Run a test suite and return parsed results.

        Args:
            suite_id: Key from self.suites dict.
            test_email: Optional test user email.
            test_password: Optional test user password.

        Returns:
            dict with ok, suite, name, output, exit_code, passed, failed, total.
        """
        suite = self.suites.get(suite_id)
        if not suite:
            return {'ok': False, 'error': f'Unknown suite: {suite_id}'}

        test_file = os.path.join(self.test_dir, suite['file'])
        if not os.path.exists(test_file):
            return {'ok': False, 'error': f'Test file not found: {suite["file"]}'}

        test_env = {**os.environ, 'PYTHONDONTWRITEBYTECODE': '1'}
        if test_email:
            test_env['TEST_USER_EMAIL'] = test_email
        if test_password:
            test_env['TEST_USER_PASSWORD'] = test_password

        try:
            cmd = [self.python, test_file] + suite.get('args', [])
            result = subprocess.run(
                cmd, capture_output=True, text=True, timeout=120,
                cwd=self.test_dir, env=test_env,
            )
            output = result.stdout + result.stderr
            passed, failed = self._parse_results(output)
            return {
                'ok': True,
                'suite': suite_id,
                'name': suite['name'],
                'output': output,
                'exit_code': result.returncode,
                'passed': passed,
                'failed': failed,
                'total': passed + failed,
            }
        except subprocess.TimeoutExpired:
            return {'ok': False, 'error': 'Test suite timed out (120s limit)'}
        except Exception as e:
            return {'ok': False, 'error': str(e)}

    @staticmethod
    def _parse_results(output):
        """Parse test output for pass/fail counts."""
        clean = re.sub(r'\033\[[0-9;]*m', '', output)
        lines = clean.split('\n')
        passed = sum(1 for l in lines if '[PASS]' in l)
        failed = sum(1 for l in lines if '[FAIL]' in l)
        for l in lines:
            m = re.search(r'Results:\s*(\d+)/(\d+)\s*passed', l)
            if m:
                passed = int(m.group(1))
                failed = int(m.group(2)) - int(m.group(1))
        return passed, failed
