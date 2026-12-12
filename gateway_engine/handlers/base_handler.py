"""CC Gateway Engine — Base Handler.

Shared utilities for all prefix handlers: host header rewriting,
user extraction, and HTTP request helpers.
"""

import json
import logging
import time
import urllib.request
import urllib.error

from helpers import SSOHelper

logger = logging.getLogger(__name__)


class BaseHandler:
    """Common methods shared across all gateway handlers."""

    @staticmethod
    def host_header(url):
        """Extract host:port from URL for the Host header.

        Backend Flask/Werkzeug services reject requests where the Host header
        contains a Docker hostname (e.g. BEnd_API_Svcs:8393) because it's not
        in their trusted hosts. We rewrite to localhost:port.
        """
        from urllib.parse import urlparse
        parsed = urlparse(url)
        port = parsed.port or 80
        return f'localhost:{port}'

    @staticmethod
    def extract_user(payload):
        """Extract and validate SSO user from payload token.

        Returns:
            (user_email, sso_user_dict_or_None)
        """
        incoming_token = payload.get('token', '') if payload else ''
        user_email = 'anonymous'
        sso_user = None
        if incoming_token:
            raw_token = incoming_token[7:] if incoming_token.startswith('Bearer ') else incoming_token
            sso_user = SSOHelper.validate_sso_token(raw_token)
            if sso_user:
                user_email = sso_user.get('email', sso_user.get('uid', '?'))
        return user_email, sso_user

    @staticmethod
    def http_request(url, method='GET', body_data=None, headers=None, timeout=10):
        """Execute an HTTP request and return (status, body_dict_or_str, elapsed_ms).

        Raises urllib.error.HTTPError on HTTP errors (caller handles).
        """
        if headers is None:
            headers = {}
        data = json.dumps(body_data).encode() if body_data else None
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        start = time.time()
        resp = urllib.request.urlopen(req, timeout=timeout)
        elapsed = int((time.time() - start) * 1000)
        resp_body = resp.read().decode()
        try:
            resp_json = json.loads(resp_body)
        except json.JSONDecodeError:
            resp_json = resp_body
        return resp.status, resp_json, elapsed
