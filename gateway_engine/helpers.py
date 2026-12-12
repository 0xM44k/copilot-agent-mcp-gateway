"""CC Gateway Engine — Shared Utilities.

Database connections, SSO token validation, and audit logging.
All config driven by environment variables via config module.
"""

import hashlib
import base64
import json
import time
import urllib.request

import pymysql

from config import (
    GATEWAY_ENDPOINTS, SSO_SECRET,
    DB_HOST, DB_PORT, DB_USER, DB_PASSWORD, DB_NAME,
    GW_SERVICE_ACCOUNTS,
)


class DBHelper:
    """MariaDB connection factory using env-var-driven config."""

    TIMEOUT = 5

    @classmethod
    def get_connection(cls, dict_cursor=False):
        kwargs = dict(
            host=DB_HOST, port=DB_PORT, user=DB_USER,
            password=DB_PASSWORD, database=DB_NAME,
            connect_timeout=cls.TIMEOUT,
        )
        if dict_cursor:
            kwargs['cursorclass'] = pymysql.cursors.DictCursor
        return pymysql.connect(**kwargs)


class SSOHelper:
    """AD SSO token validation and gateway service JWT management."""

    _gw_service_token = {'token': None, 'expires': 0}

    @staticmethod
    def validate_sso_token(token_str):
        if not token_str or '.' not in token_str:
            return None
        if token_str.startswith('Bearer '):
            token_str = token_str[7:]
        parts = token_str.rsplit('.', 1)
        if len(parts) != 2:
            return None
        token_b64, sig = parts
        try:
            token_json = base64.urlsafe_b64decode(token_b64 + '==').decode()
            expected_sig = hashlib.sha256(
                (token_json + SSO_SECRET).encode()).hexdigest()[:16]
            if sig != expected_sig:
                return None
            return json.loads(token_json)
        except Exception:
            return None

    @classmethod
    def get_gateway_service_token(cls):
        now = time.time()
        if cls._gw_service_token['token'] and now < cls._gw_service_token['expires'] - 300:
            return cls._gw_service_token['token']

        api_url = GATEWAY_ENDPOINTS['rest-service']['url']
        # Werkzeug 3.1+ rejects Host headers with Docker hostnames;
        # rewrite to localhost:port so the backend trusts the request.
        from urllib.parse import urlparse
        parsed = urlparse(api_url)
        host_hdr = f'localhost:{parsed.port or 80}'
        for acct in GW_SERVICE_ACCOUNTS:
            try:
                req = urllib.request.Request(
                    f'{api_url}/api/login',
                    data=json.dumps(acct).encode(),
                    headers={'Content-Type': 'application/json',
                             'Host': host_hdr},
                    method='POST')
                resp = urllib.request.urlopen(req, timeout=5)
                result = json.loads(resp.read().decode())
                if result.get('success') and result.get('token'):
                    cls._gw_service_token['token'] = result['token']
                    cls._gw_service_token['expires'] = now + 86400
                    return result['token']
            except Exception:
                continue
        return None


def derive_allowed_prefixes(sso_user):
    """Derive allowed service prefixes from SSO token groups.

    Returns a set of uppercase prefix strings (e.g. {'API', 'CMD', 'DB'}).
    Admin group members get access to all services.
    """
    if not sso_user or 'groups' not in sso_user:
        return set()

    groups = sso_user.get('groups', [])
    group_lower = [g.lower() for g in groups]

    # Admin group → full access
    if any('admin' in g for g in group_lower):
        return {'API', 'CMD', 'DB', 'FILE', 'MSG', 'AWS'}

    allowed = set()
    if any('api' in g for g in group_lower):
        allowed.add('API')
    if any('cmd' in g for g in group_lower):
        allowed.add('CMD')
    if any('db' in g for g in group_lower):
        allowed.add('DB')
    if any('file' in g for g in group_lower):
        allowed.add('FILE')
    if any('msg' in g for g in group_lower):
        allowed.add('MSG')
    if any('aws' in g for g in group_lower):
        allowed.add('AWS')
    return allowed


def log_gateway_request(user_email, prefix, request_body, status,
                        remote_addr=''):
    """Log a gateway request to audit_logs (best-effort)."""
    try:
        conn = DBHelper.get_connection()
        with conn:
            with conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO audit_logs (action, resource, ip_address, success) "
                    "VALUES (%s, %s, %s, %s)",
                    (f'[GW:{prefix}] {user_email}', request_body[:500],
                     remote_addr, status == 'ok'))
            conn.commit()
    except Exception:
        pass
