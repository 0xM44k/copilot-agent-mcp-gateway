"""CC Gateway Engine — Flask Microservice.

Containerized reverse proxy gateway that routes prefixed messages
(API:, CMD:, DB:, FILE:, MSG:) to backend services on cc-services-net.

Runs under gunicorn with multiple workers. Stateless — scales as
a replica set behind an Nginx load balancer.
"""

import collections
import os
import time
import socket
import threading

from flask import Flask, jsonify, request

from gateway_service import GatewayService
from helpers import SSOHelper

app = Flask(__name__)
gateway_svc = GatewayService()

# ── Per-replica stats (thread-safe) ──────────────────────────────────
_stats_lock = threading.Lock()
_stats = {
    'start_time': time.time(),
    'request_count': 0,
    'prefix_counts': {'API': 0, 'CMD': 0, 'DB': 0, 'FILE': 0, 'MSG': 0},
    'errors': 0,
    'last_request': None,
}
_recent_errors = collections.deque(maxlen=50)
_hostname = socket.gethostname()
_pid = os.getpid()


def _track_request(prefix=None, error=False, error_detail=None):
    with _stats_lock:
        _stats['request_count'] += 1
        _stats['last_request'] = time.time()
        if prefix and prefix in _stats['prefix_counts']:
            _stats['prefix_counts'][prefix] += 1
        if error:
            _stats['errors'] += 1
            _recent_errors.append(error_detail or {})


# ── Health ────────────────────────────────────────────────────────────

@app.route('/health')
def health():
    uptime = int(time.time() - _stats['start_time'])
    return jsonify({
        'status': 'healthy',
        'service': 'CC_Gateway_Engine',
        'hostname': _hostname,
        'pid': _pid,
        'uptime_seconds': uptime,
        'request_count': _stats['request_count'],
    })


# ── Engine Stats (for the dashboard log page) ────────────────────────

@app.route('/api/engine-stats')
def engine_stats():
    now = time.time()
    uptime = int(now - _stats['start_time'])
    with _stats_lock:
        recent = list(_recent_errors)[-10:]  # last 10 for stats overview
    return jsonify({
        'ok': True,
        'hostname': _hostname,
        'pid': _pid,
        'uptime_seconds': uptime,
        'uptime_human': f'{uptime // 3600}h {(uptime % 3600) // 60}m {uptime % 60}s',
        'request_count': _stats['request_count'],
        'prefix_counts': dict(_stats['prefix_counts']),
        'errors': _stats['errors'],
        'recent_errors': recent,
        'last_request': _stats['last_request'],
        'last_request_ago': f'{int(now - _stats["last_request"])}s ago' if _stats['last_request'] else 'never',
    })


@app.route('/api/engine-errors')
def engine_errors():
    """Return full recent errors log (up to 50 entries)."""
    with _stats_lock:
        errors = list(_recent_errors)
    return jsonify({
        'ok': True,
        'hostname': _hostname,
        'error_count': _stats['errors'],
        'recent_count': len(errors),
        'errors': errors,
    })


# ── Gateway Endpoints ────────────────────────────────────────────────

@app.route('/api/gateway-svc-account')
def api_gateway_svc_account():
    """Return the gateway service account info and its JWT token."""
    from config import GW_SERVICE_ACCOUNTS
    token = SSOHelper.get_gateway_service_token()
    acct_email = GW_SERVICE_ACCOUNTS[0]['email'] if GW_SERVICE_ACCOUNTS else 'unknown'
    return jsonify({
        'ok': bool(token),
        'service_account': acct_email,
        'token': token or '',
    })


@app.route('/api/gateway-services')
def api_gateway_services():
    _track_request()
    return jsonify(gateway_svc.get_services())


@app.route('/api/gateway-msg', methods=['POST'])
def api_gateway_msg():
    payload = request.get_json() or {}
    remote_addr = request.headers.get('X-Forwarded-For', request.remote_addr)
    result = gateway_svc.route_message(payload, remote_addr=remote_addr)

    # Track per-prefix stats
    message = (payload.get('message') or '').strip()
    prefix = message.partition(':')[0].strip().upper() if ':' in message else None
    is_error = not result.get('ok')
    error_detail = None
    if is_error:
        # Capture error detail for the recent errors log
        err_body = result.get('body', '')
        if isinstance(err_body, dict):
            err_body = err_body.get('error', '') or err_body.get('message', '') or str(err_body)
        error_detail = {
            'timestamp': time.strftime('%Y-%m-%d %H:%M:%S UTC', time.gmtime()),
            'prefix': prefix or '?',
            'message': message[:120],
            'status': result.get('status', 0),
            'error': str(err_body)[:200],
            'remote_addr': remote_addr,
            'hostname': _hostname,
        }
    _track_request(prefix=prefix, error=is_error, error_detail=error_detail)

    # Tag response with replica info
    result['_engine'] = {'hostname': _hostname, 'pid': _pid}
    return jsonify(result)


@app.route('/api/gateway-logs/<prefix>')
def api_gateway_logs(prefix):
    _track_request()
    limit = request.args.get('limit', 50, type=int)
    return jsonify(gateway_svc.get_logs(prefix, limit))


@app.route('/api/gateway-proxy', methods=['POST'])
def api_gateway_proxy():
    _track_request()
    payload = request.get_json() or {}
    return jsonify(gateway_svc.proxy_request(
        service=payload.get('service', ''),
        method=payload.get('method', 'GET').upper(),
        path=payload.get('path', '/'),
        body=payload.get('body'),
        custom_headers=payload.get('headers', {}),
    ))


# ── Main (dev only — production uses gunicorn) ───────────────────────

if __name__ == '__main__':
    port = int(os.environ.get('PORT', 9090))
    app.run(debug=False, host='0.0.0.0', port=port)
