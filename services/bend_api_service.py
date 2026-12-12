"""SupplierChangeCoPilot — Backend API Service Proxy.

Provides the API catalog for BEnd_API_Svcs REST service and proxies
authenticated requests to the backend.

Class:
    BEndApiService — API catalog and request proxy.
"""

import json
import time
import urllib.request
import urllib.error

from config import BEND_API_CATALOG, BEND_API_BASE
from utils.helpers import SSOHelper, log_gateway_request


class BEndApiService:
    """Backend REST API service proxy.

    Provides the catalog of available API endpoints and proxies
    requests to the BEnd_API_Svcs container on port 8393.
    """

    def get_catalog(self):
        """Return the BEnd API catalog and base URL.

        Returns:
            dict with 'ok', 'base_url', and 'apis' keys.
        """
        return {'ok': True, 'base_url': BEND_API_BASE, 'apis': BEND_API_CATALOG}

    def proxy_request(self, method, path, body, token, remote_addr=''):
        """Proxy an API call to BEnd_API_Svcs and return the result.

        Args:
            method: HTTP method (GET, POST, etc.).
            path: API path (e.g. /api/users/login).
            body: Request body dict (for POST/PUT/PATCH).
            token: Auth token (JWT or empty).
            remote_addr: Client IP for audit logging.

        Returns:
            dict with proxy result.
        """
        from urllib.parse import quote, urlsplit, urlunsplit
        parts = urlsplit(path)
        enc_path = quote(parts.path, safe='/:@!$&\'()*+,;=-._~')
        enc_query = quote(parts.query, safe='=&+%') if parts.query else ''
        path = urlunsplit(('', '', enc_path, enc_query, ''))
        url = BEND_API_BASE + path
        headers = {'Content-Type': 'application/json'}
        if token:
            headers['authorization'] = token
        else:
            svc_token = SSOHelper.get_gateway_service_token()
            if svc_token:
                headers['authorization'] = f'Bearer {svc_token}'

        data = None
        if body and method in ('POST', 'PUT', 'PATCH'):
            data = json.dumps(body).encode()

        req_desc = f'{method} {path}'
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
            log_gateway_request('admin', 'API', req_desc, 'ok', remote_addr)
            return {
                'ok': True,
                'status': resp.status,
                'time_ms': elapsed,
                'body': resp_json if resp_json is not None else resp_body,
            }
        except urllib.error.HTTPError as e:
            elapsed = int((time.time() - start) * 1000)
            resp_body = e.read().decode() if e.fp else ''
            try:
                resp_json = json.loads(resp_body)
            except Exception:
                resp_json = None
            log_gateway_request('admin', 'API', req_desc, 'fail', remote_addr)
            return {
                'ok': False,
                'status': e.code,
                'time_ms': elapsed,
                'body': resp_json if resp_json is not None else resp_body,
            }
        except Exception as e:
            elapsed = int((time.time() - start) * 1000)
            log_gateway_request('admin', 'API', req_desc, 'fail', remote_addr)
            return {
                'ok': False,
                'status': 0,
                'time_ms': elapsed,
                'body': str(e),
            }
