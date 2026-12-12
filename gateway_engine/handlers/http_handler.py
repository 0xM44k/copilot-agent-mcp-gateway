"""CC Gateway Engine — HTTP Handler.

Handles API: and CMD: prefix messages by proxying HTTP requests
to the REST API and CmdLine backend containers.
"""

import json
import logging
import time
import urllib.request
import urllib.error

from helpers import SSOHelper, log_gateway_request

from .base_handler import BaseHandler

logger = logging.getLogger(__name__)


class HTTPHandler(BaseHandler):
    """HTTP proxy for API and CMD services."""

    def handle(self, prefix, req_body, message, ep, payload, gw_start, remote_addr):
        """HTTP proxy for API and CMD services."""
        method = 'GET'
        path = '/'
        body_data = None

        if prefix == 'CMD' and req_body and not req_body.startswith('/'):
            cmd_endpoints = {
                'system-info': '/api/system-info',
                'network-info': '/api/network-info',
                'docker-info': '/api/docker-info',
                'mariadb-info': '/api/mariadb-info',
            }
            if req_body.strip() in cmd_endpoints:
                method = 'GET'
                path = cmd_endpoints[req_body.strip()]
            else:
                method = 'POST'
                path = '/api/execute'
                body_data = {'command': req_body.strip()}
        else:
            parts = req_body.split(None, 1) if req_body else []
            if parts and parts[0].upper() in ('GET', 'POST', 'PUT', 'DELETE'):
                method = parts[0].upper()
                rest = parts[1] if len(parts) > 1 else '/'
            else:
                rest = req_body or '/'

            if rest and '{' in rest:
                path_part, _, json_part = rest.partition('{')
                path = path_part.strip() or '/'
                try:
                    body_data = json.loads('{' + json_part)
                except json.JSONDecodeError:
                    path = rest
            else:
                path = rest or '/'

        if not path.startswith('/'):
            path = '/' + path

        # URL-encode spaces and special chars in query string
        from urllib.parse import quote, urlsplit, urlunsplit
        parts = urlsplit(path)
        encoded_path = quote(parts.path, safe='/:@!$&\'()*+,;=-._~')
        encoded_query = quote(parts.query, safe='=&+%') if parts.query else ''
        path = urlunsplit(('', '', encoded_path, encoded_query, ''))

        url = ep['url'] + path
        headers = {'Content-Type': 'application/json',
                   'Host': self.host_header(ep['url'])}

        incoming_token = payload.get('token', '') if payload else ''
        sso_user = None
        user_email = 'anonymous'

        if incoming_token:
            raw_token = incoming_token[7:] if incoming_token.startswith('Bearer ') else incoming_token
            sso_user = SSOHelper.validate_sso_token(raw_token)
            if sso_user:
                user_email = sso_user.get('email', sso_user.get('uid', '?'))
                if not sso_user.get('email') and not sso_user.get('uid'):
                    log_gateway_request('invalid-sso', prefix, req_body, 'denied', remote_addr)
                    return {'ok': False, 'error': 'SSO token is valid but missing user identity (email/uid)',
                            'status': 403}
                logger.info("[GW] AD user %s -> %s:%s", user_email, prefix, req_body[:80])
                if prefix in ('API', 'CMD', 'AWS'):
                    svc_token = SSOHelper.get_gateway_service_token()
                    if svc_token:
                        headers['Authorization'] = 'Bearer ' + svc_token
                else:
                    headers['Authorization'] = 'Bearer ' + raw_token
            else:
                user_email = 'jwt-user'
                headers['Authorization'] = 'Bearer ' + raw_token

        data = json.dumps(body_data).encode() if body_data and method in ('POST', 'PUT', 'PATCH') else None

        start = time.time()
        try:
            req = urllib.request.Request(url, data=data, headers=headers, method=method)
            resp = urllib.request.urlopen(req, timeout=10)
            elapsed = int((time.time() - start) * 1000)
            resp_body = resp.read().decode()
            try:
                resp_json = json.loads(resp_body)
            except json.JSONDecodeError:
                resp_json = None
            log_gateway_request(user_email, prefix, req_body, 'ok', remote_addr)
            return {
                'ok': True, 'user': user_email,
                'flow': {
                    'ingress': {'prefix': prefix, 'message': message},
                    'gateway': {'resolved_service': ep['label'], 'resolved_url': url, 'method': method,
                                'authenticated_as': user_email},
                    'egress': {'status': resp.status, 'time_ms': elapsed},
                },
                'status': resp.status, 'time_ms': elapsed,
                'response_headers': dict(resp.headers),
                'body': resp_json if resp_json is not None else resp_body,
            }
        except urllib.error.HTTPError as e:
            elapsed = int((time.time() - start) * 1000)
            resp_body = e.read().decode() if e.fp else ''
            try:
                resp_json = json.loads(resp_body)
            except Exception:
                resp_json = None
            log_gateway_request(user_email, prefix, req_body, 'error', remote_addr)
            return {
                'ok': False, 'user': user_email,
                'flow': {
                    'ingress': {'prefix': prefix, 'message': message},
                    'gateway': {'resolved_service': ep['label'], 'resolved_url': url, 'method': method,
                                'authenticated_as': user_email},
                    'egress': {'status': e.code, 'time_ms': elapsed},
                },
                'status': e.code, 'time_ms': elapsed,
                'response_headers': dict(e.headers) if e.headers else {},
                'body': resp_json if resp_json is not None else resp_body,
            }
        except Exception as e:
            elapsed = int((time.time() - start) * 1000)
            log_gateway_request(user_email, prefix, req_body, 'error', remote_addr)
            return {
                'ok': False, 'user': user_email,
                'flow': {
                    'ingress': {'prefix': prefix, 'message': message},
                    'gateway': {'resolved_service': ep['label'], 'resolved_url': url, 'method': method,
                                'authenticated_as': user_email},
                    'egress': {'status': 'Error', 'time_ms': elapsed},
                },
                'status': 0, 'time_ms': elapsed, 'body': str(e),
            }
