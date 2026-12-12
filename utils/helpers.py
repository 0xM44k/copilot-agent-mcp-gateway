"""SupplierChangeCoPilot — Shared Utilities.

Provides database connection helpers, SSO/token validation, group-to-service
mapping, config file I/O, and audit logging used across all service modules.

Classes:
    DBHelper        — Centralized MariaDB connection factory.
    SSOTokenHelper  — SSO token generation and validation.
    SSOHelper       — AD SSO token validation, gateway service JWT caching.

Functions:
    derive_services_from_groups() — Map AD group names to CC service prefixes.
    read_json_file()              — Read a JSON config file with error handling.
    write_json_file()             — Write a JSON config file with error handling.
    log_gateway_request()         — Audit-log gateway activity to MariaDB.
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


# ── Service Constants ─────────────────────────────────────────────────

ALL_SERVICES = ['API', 'CMD', 'DB', 'FILE', 'MSG']
ADMIN_GROUPS = {'Administrators', 'Domain Admins', 'Enterprise Admins'}


# ── Group-to-Service Mapper ──────────────────────────────────────────

def derive_services_from_groups(groups):
    """Map AD group names to CloudConnector service prefixes.

    Supports both exact match (SVC_API_Users) and substring match.
    Admin groups grant all 5 services.

    Args:
        groups: List of AD group name strings.

    Returns:
        set of service prefix strings (e.g. {'API', 'CMD', 'DB'}).
    """
    svcs = set()
    for g in groups:
        gu = g.upper()
        if 'ADMIN' in gu:
            return set(ALL_SERVICES)
        for svc in ALL_SERVICES:
            if svc in gu:
                svcs.add(svc)
    return svcs


# ── Config File I/O ──────────────────────────────────────────────────

def read_json_file(filepath):
    """Read a JSON config file.

    Returns:
        dict: {'ok': True, 'config': data} or {'ok': False, 'error': msg}
    """
    try:
        with open(filepath) as f:
            return {'ok': True, 'config': json.load(f)}
    except FileNotFoundError:
        return {'ok': False, 'error': f'File not found: {filepath}'}
    except json.JSONDecodeError as e:
        return {'ok': False, 'error': f'Invalid JSON: {e}'}
    except Exception as e:
        return {'ok': False, 'error': str(e)}


def write_json_file(filepath, data):
    """Write a JSON config file.

    Returns:
        dict: {'ok': True} or {'ok': False, 'error': msg}
    """
    try:
        with open(filepath, 'w') as f:
            json.dump(data, f, indent=2)
        return {'ok': True}
    except Exception as e:
        return {'ok': False, 'error': str(e)}


# ── SSO Token Helper ─────────────────────────────────────────────────

class SSOTokenHelper:
    """SSO token generation and validation (HMAC-SHA256 based)."""

    @staticmethod
    def generate(user_data, secret=None):
        """Generate SSO token: base64url(json).sha256(json+secret)[:16].

        Args:
            user_data: dict of user information to encode.
            secret: Signing secret (defaults to config SSO_SECRET).

        Returns:
            Token string.
        """
        if secret is None:
            secret = SSO_SECRET
        token_json = json.dumps(user_data, sort_keys=True)
        token_b64 = base64.urlsafe_b64encode(token_json.encode()).decode()
        sig = hashlib.sha256((token_json + secret).encode()).hexdigest()[:16]
        return f'{token_b64}.{sig}'

    @staticmethod
    def validate(token_str, secret=None):
        """Validate and decode SSO token.

        Args:
            token_str: Raw token string (may include 'Bearer ' prefix).
            secret: Signing secret (defaults to config SSO_SECRET).

        Returns:
            dict with user info if valid, None if invalid.
        """
        if secret is None:
            secret = SSO_SECRET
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
                (token_json + secret).encode()).hexdigest()[:16]
            if sig != expected_sig:
                return None
            return json.loads(token_json)
        except Exception:
            return None


class DBHelper:
    """Centralized MariaDB connection factory.

    Uses config values (env-var driven) instead of hardcoded credentials.
    """

    TIMEOUT = 5

    @classmethod
    def get_connection(cls, dict_cursor=False):
        """Return a pymysql connection to the CloudConnector MariaDB.

        Args:
            dict_cursor: If True, use DictCursor for dict-style row access.

        Returns:
            pymysql.Connection
        """
        kwargs = dict(
            host=DB_HOST, port=DB_PORT, user=DB_USER,
            password=DB_PASSWORD, database=DB_NAME,
            connect_timeout=cls.TIMEOUT,
        )
        if dict_cursor:
            kwargs['cursorclass'] = pymysql.cursors.DictCursor
        return pymysql.connect(**kwargs)


class SSOHelper:
    """AD SSO token validation and gateway service JWT management.

    The SSO token is a custom HMAC-SHA256 based token issued on AD login.
    The gateway service token is a cached JWT for the REST API backend,
    used as a trusted proxy when AD-authenticated users access API/CMD.
    """

    _gw_service_token = {'token': None, 'expires': 0}

    @staticmethod
    def validate_sso_token(token_str):
        """Validate an AD SSO token and return the payload if valid.

        Delegates to SSOTokenHelper.validate().
        """
        return SSOTokenHelper.validate(token_str)

    @classmethod
    def get_gateway_service_token(cls):
        """Get a cached JWT for the REST API backend (gateway trusted proxy).

        Tries two hardcoded service accounts and caches the token for 24h.

        Returns:
            JWT string or None if authentication fails.
        """
        now = time.time()
        if cls._gw_service_token['token'] and now < cls._gw_service_token['expires'] - 300:
            return cls._gw_service_token['token']

        api_url = GATEWAY_ENDPOINTS['rest-service']['url']
        for acct in GW_SERVICE_ACCOUNTS:
            try:
                req = urllib.request.Request(
                    f'{api_url}/api/login',
                    data=json.dumps(acct).encode(),
                    headers={'Content-Type': 'application/json'},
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

    @staticmethod
    def require_sso(request_obj, allowed_services=None):
        """Validate SSO token from request header/body.

        Args:
            request_obj: Flask request object.
            allowed_services: List of required service prefixes (e.g. ['API']).

        Returns:
            (user_dict, None) on success, or (None, error_tuple) on failure.
            error_tuple is (json_response, status_code).
        """
        from flask import jsonify

        token = request_obj.headers.get('Authorization', '') or ''
        if not token:
            body = request_obj.get_json(silent=True) or {}
            token = body.get('token', '')
        raw = token[7:] if token.startswith('Bearer ') else token
        user = SSOHelper.validate_sso_token(raw)
        if not user:
            return None, (jsonify({'ok': False, 'error': 'Invalid or missing SSO token'}), 401)
        if allowed_services:
            user_svcs = derive_services_from_groups(user.get('groups', []))
            if not user_svcs.intersection(set(allowed_services)):
                return None, (jsonify({
                    'ok': False,
                    'error': 'Access denied — requires ' + ', '.join(allowed_services),
                }), 403)
        return user, None

    @staticmethod
    def require_sso_all(request_obj, required_services):
        """Validate SSO token and require ALL listed services.

        Unlike require_sso() which uses any-of (intersection), this checks
        the user has every service in required_services.

        Returns:
            (user_dict, None) on success, or (None, error_tuple) on failure.
        """
        from flask import jsonify

        token = request_obj.headers.get('Authorization', '') or ''
        if not token:
            body = request_obj.get_json(silent=True) or {}
            token = body.get('token', '')
        raw = token[7:] if token.startswith('Bearer ') else token
        user = SSOHelper.validate_sso_token(raw)
        if not user:
            return None, (jsonify({'ok': False, 'error': 'Invalid or missing SSO token'}), 401)

        user_svcs = derive_services_from_groups(user.get('groups', []))

        required = set(required_services)
        missing = required - user_svcs
        if missing:
            return None, (jsonify({
                'ok': False,
                'error': 'Access denied — missing services: ' + ', '.join(sorted(missing)),
                'missing': sorted(missing),
                'granted': sorted(user_svcs),
            }), 403)

        user['_services'] = sorted(user_svcs)
        return user, None


def log_gateway_request(user_email, prefix, request_body, status,
                        remote_addr=''):
    """Log a gateway request to the audit_logs table (best-effort).

    Args:
        user_email: Authenticated user's email/identifier.
        prefix: Gateway prefix (API, CMD, DB, FILE, MSG).
        request_body: Request content (truncated to 500 chars).
        status: 'ok' or 'error'/'fail'/'denied'.
        remote_addr: Client IP address.
    """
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
        pass  # best-effort logging
