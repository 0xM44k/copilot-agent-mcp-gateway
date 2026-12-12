"""SupplierChangeCoPilot — Gateway Proxy Service.

Forwards requests from the host dashboard to the containerized
CC Gateway Engine running behind Nginx LB on port 9090.
"""

import json
import urllib.request
import urllib.error

from flask import request, jsonify

from config import GATEWAY_ENGINE_URL


def proxy_to_gateway(app, method, path, body=None):
    """Forward a request to the CC Gateway Engine container(s).

    Args:
        app: Flask app instance (for response_class).
        method: HTTP method (GET, POST, etc.).
        path: URL path on the gateway engine.
        body: Optional dict to JSON-encode as request body.

    Returns:
        Flask Response object.
    """
    url = GATEWAY_ENGINE_URL + path
    headers = {'Content-Type': 'application/json'}
    auth = request.headers.get('Authorization')
    if auth:
        headers['Authorization'] = auth
    headers['X-Forwarded-For'] = request.remote_addr
    data = json.dumps(body).encode() if body else None
    try:
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        resp = urllib.request.urlopen(req, timeout=15)
        return app.response_class(resp.read(), status=resp.status,
                                   mimetype='application/json')
    except urllib.error.HTTPError as e:
        return app.response_class(e.read(), status=e.code,
                                   mimetype='application/json')
    except Exception as e:
        return jsonify({'ok': False, 'error': f'Gateway engine unreachable: {e}'}), 502
