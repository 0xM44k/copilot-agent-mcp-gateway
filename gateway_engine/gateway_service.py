"""CC Gateway Engine — Gateway Service (Dispatcher).

Routes prefixed messages (API:, CMD:, DB:, FILE:, MSG:) to their
respective handler modules. Each handler is a self-contained class
in the handlers/ package.

Stateless — all audit logs go to shared MariaDB.
"""

import json
import logging
import time
import urllib.request

from config import GATEWAY_ENDPOINTS, GATEWAY_PREFIX_MAP
from helpers import DBHelper, SSOHelper, derive_allowed_prefixes, log_gateway_request

from handlers import DBHandler, FileHandler, MsgHandler, HTTPHandler

logger = logging.getLogger(__name__)

# Handler singletons
_db_handler = DBHandler()
_file_handler = FileHandler()
_msg_handler = MsgHandler()
_http_handler = HTTPHandler()

# Map service keys to handlers
_HANDLER_MAP = {
    'db-service': _db_handler,
    'file-service': _file_handler,
    'msg-service': _msg_handler,
}


class GatewayService:
    """CloudConnector gateway message router (containerized).

    Thin dispatcher — all handler logic lives in handlers/ package.
    """

    def _check_health(self, url, timeout=3):
        """Check if a backend HTTP service is healthy."""
        try:
            host_header = _http_handler.host_header(url)
            req = urllib.request.Request(url + '/health', method='GET',
                                        headers={'Host': host_header})
            resp = urllib.request.urlopen(req, timeout=timeout)
            return resp.status == 200
        except Exception:
            return False

    def get_services(self):
        """Return gateway service catalog with live health status."""
        services = []
        for key, ep in GATEWAY_ENDPOINTS.items():
            if key == 'db-service':
                running = _db_handler.check_health()
            else:
                running = self._check_health(ep['url'])
            services.append({
                'id': key,
                'label': ep['label'],
                'container': ep['container'],
                'url': ep['url'],
                'prefix': ep['prefix'],
                'running': running,
                'is_http': key != 'db-service',
            })
        return {'ok': True, 'services': services, 'prefixes': GATEWAY_PREFIX_MAP}

    def route_message(self, payload, remote_addr=''):
        """Route a prefixed message to the appropriate handler."""
        message = (payload.get('message') or '').strip()

        if not message or ':' not in message:
            return {'ok': False,
                    'error': 'Invalid message format. Use PREFIX:request (e.g. API:/health, CMD:ls /app, DB:SELECT 1)',
                    'available_prefixes': list(GATEWAY_PREFIX_MAP.keys())}

        prefix, _, req_body = message.partition(':')
        prefix = prefix.strip().upper()
        req_body = req_body.strip()

        service_key = GATEWAY_PREFIX_MAP.get(prefix)
        if not service_key:
            return {'ok': False, 'error': f'Unknown prefix: {prefix}',
                    'available_prefixes': list(GATEWAY_PREFIX_MAP.keys())}

        ep = GATEWAY_ENDPOINTS[service_key]
        gw_start = time.time()

        # ── Authorization check: SSO users must have the svc_* group ────
        incoming_token = (payload.get('token') or '') if payload else ''
        if incoming_token:
            raw_token = incoming_token[7:] if incoming_token.startswith('Bearer ') else incoming_token
            sso_user = SSOHelper.validate_sso_token(raw_token)
            if sso_user:
                allowed = derive_allowed_prefixes(sso_user)
                if prefix not in allowed:
                    user_email = sso_user.get('email', sso_user.get('uid', '?'))
                    user_groups = sso_user.get('groups', [])
                    elapsed = int((time.time() - gw_start) * 1000)
                    log_gateway_request(user_email, prefix, req_body, 'authz-denied', remote_addr)
                    logger.warning("[GW:AUTHZ] Denied %s → %s (groups: %s, allowed: %s)",
                                   user_email, prefix, user_groups, allowed)
                    return {
                        'ok': False,
                        'error': f'Authorization denied: your AD groups do not grant access to {ep["label"]} ({prefix})',
                        'status': 403,
                        'user': user_email,
                        'user_groups': user_groups,
                        'allowed_services': sorted(allowed),
                        'requested_service': prefix,
                        'flow': {
                            'ingress': {'prefix': prefix, 'message': message},
                            'gateway': {'resolved_service': ep['label'],
                                        'authz': 'DENIED',
                                        'reason': f'User groups {user_groups} do not include svc_{prefix}'},
                            'egress': {'status': 403, 'time_ms': elapsed},
                        },
                        'time_ms': elapsed,
                    }

        handler = _HANDLER_MAP.get(service_key, _http_handler)
        return handler.handle(prefix, req_body, message, ep, payload, gw_start, remote_addr)

    def get_logs(self, prefix, limit=50):
        """Return gateway activity logs for a specific service prefix."""
        prefix = prefix.upper()
        if prefix not in ('API', 'CMD', 'DB', 'FILE', 'MSG', 'AWS'):
            return {'ok': False, 'error': f'Invalid prefix: {prefix}. Use API, CMD, DB, FILE, or MSG.'}
        try:
            conn = DBHelper.get_connection(dict_cursor=True)
            with conn:
                with conn.cursor() as cur:
                    cur.execute(
                        "SELECT action, resource, ip_address, success, created_at "
                        "FROM audit_logs WHERE action LIKE %s "
                        "ORDER BY id DESC LIMIT %s",
                        (f'[GW:{prefix}]%', limit))
                    rows = cur.fetchall()
            for r in rows:
                parts = r['action'].split('] ', 1)
                r['user'] = parts[1] if len(parts) > 1 else ''
                r['request'] = r.pop('resource', '')
                r['status'] = 'ok' if r['success'] else 'fail'
                r['created_at'] = str(r['created_at'])
                del r['action']
                del r['success']
            return {'ok': True, 'prefix': prefix, 'count': len(rows), 'logs': rows}
        except Exception as e:
            return {'ok': False, 'error': str(e)}

    def proxy_request(self, service, method, path, body, custom_headers):
        """Proxy a request to a backend service."""
        ep = GATEWAY_ENDPOINTS.get(service)
        if not ep:
            return {'ok': False, 'error': f'Unknown service: {service}',
                    'available': list(GATEWAY_ENDPOINTS.keys())}

        gw_start = time.time()

        if service == 'db-service':
            return _db_handler.proxy_tcp(ep, gw_start)

        url = ep['url'] + path
        headers = {'Content-Type': 'application/json',
                   'Host': _http_handler.host_header(ep['url'])}
        headers.update(custom_headers or {})

        try:
            data = None
            if body and method in ('POST', 'PUT', 'PATCH'):
                data = json.dumps(body).encode()

            start = time.time()
            req = urllib.request.Request(url, data=data, headers=headers, method=method)
            resp = urllib.request.urlopen(req, timeout=10)
            elapsed = int((time.time() - start) * 1000)
            resp_body = resp.read().decode()
            try:
                resp_json = json.loads(resp_body)
            except json.JSONDecodeError:
                resp_json = None
            return {
                'ok': True,
                'flow': {
                    'ingress': {'method': method, 'path': path, 'service': service},
                    'gateway': {'resolved_url': url, 'label': ep['label']},
                    'egress': {'status': resp.status, 'time_ms': elapsed},
                },
                'status': resp.status, 'time_ms': elapsed,
                'response_headers': dict(resp.headers),
                'body': resp_json if resp_json is not None else resp_body,
            }
        except urllib.error.HTTPError as e:
            elapsed = int((time.time() - gw_start) * 1000)
            resp_body = e.read().decode() if e.fp else ''
            try:
                resp_json = json.loads(resp_body)
            except Exception:
                resp_json = None
            return {
                'ok': False,
                'flow': {
                    'ingress': {'method': method, 'path': path, 'service': service},
                    'gateway': {'resolved_url': url, 'label': ep['label']},
                    'egress': {'status': e.code, 'time_ms': elapsed},
                },
                'status': e.code, 'time_ms': elapsed,
                'response_headers': dict(e.headers) if e.headers else {},
                'body': resp_json if resp_json is not None else resp_body,
            }
        except Exception as e:
            elapsed = int((time.time() - gw_start) * 1000)
            return {
                'ok': False,
                'flow': {
                    'ingress': {'method': method, 'path': path, 'service': service},
                    'gateway': {'resolved_url': url, 'label': ep['label']},
                    'egress': {'status': 'Error', 'time_ms': elapsed},
                },
                'status': 0, 'time_ms': elapsed, 'body': str(e),
            }
