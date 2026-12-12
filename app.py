#!/usr/bin/env python3
"""SupplierChangeCoPilot — Route definitions.

All business logic is delegated to service classes in the services/ package.
Shared utilities (DB connections, SSO validation, audit logging) live in utils/.
Configuration constants live in config.py.

Modules:
    config.py                    — Constants, endpoints, catalogs
    utils/helpers.py             — DBHelper, SSOHelper, log_gateway_request
    utils/pid_manager.py         — PID lock management
    services/docker_service.py   — Docker container & compose management
    services/cmd_service.py      — Command catalog & docker exec proxy
    services/bend_api_service.py — BEnd REST API catalog & proxy
    services/proxy_service.py    — Gateway engine proxy (API/CMD/DB/FILE/MSG)
    services/orders_service.py   — Parts ordering (SSO-gated)
    services/ad_service.py       — Active Directory / LDAP integration
"""

import json
import os
import socket
import ssl
import sys
import threading
import signal
import urllib.request
import urllib.error

from flask import Flask, render_template, jsonify, request, Response

import config
from config import (SVC_REST_API, SVC_CMDLINE, SVC_MSG_QUEUE, SVC_FILE_STORAGE,
                    MACHINE_IP, DB_HOST, DB_PORT, DB_INTERNAL_PORT,
                    DB_CONTAINER, DB_DOCKER_HOST)
from utils.helpers import SSOHelper, read_json_file, write_json_file
from services.docker_service import DockerService
from services.orders_service import OrdersService
from services.bend_api_service import BEndApiService
from services.cmd_service import CmdService
from services.ad_service import ADService
from services.proxy_service import proxy_to_gateway
from services.keycloak_service import KeycloakService
from services.test_service import TestService

sys.path.insert(0, os.path.join(config.APP_DIR, "scripts"))
import keycloak_realm_state as realm_state
from SaaSAppW import blueprint as copilot_agent_bp

app = Flask(__name__)
app.register_blueprint(copilot_agent_bp)

# ── Service instances (singletons) ────────────────────────────────────
docker_svc = DockerService()
orders_svc = OrdersService()
bend_api_svc = BEndApiService()
cmd_svc = CmdService(docker_svc)
ad_svc = ADService()
kc_svc = KeycloakService()
test_svc = TestService(config.APP_DIR)


@app.after_request
def add_security_and_cache_headers(response):
    """Apply baseline security headers and disable caching for dynamic responses."""
    response.headers['Cache-Control'] = 'no-cache, no-store, must-revalidate'
    response.headers['Pragma'] = 'no-cache'
    response.headers['Expires'] = '0'
    response.headers.setdefault('X-Content-Type-Options', 'nosniff')
    response.headers.setdefault('X-Frame-Options', 'SAMEORIGIN')
    response.headers.setdefault('Referrer-Policy', 'strict-origin-when-cross-origin')
    response.headers.setdefault(
        'Permissions-Policy',
        'camera=(), microphone=(), geolocation=(), interest-cohort=()',
    )
    return response


# ── Dashboard ─────────────────────────────────────────────────────────

@app.route('/')
def dashboard():
    return render_template('dashboard.html')


# ── Docker Container API ──────────────────────────────────────────────

@app.route('/api/containers')
def api_containers():
    containers, error = docker_svc.get_all_containers()
    info = docker_svc.get_docker_info()
    return jsonify({
        'containers': containers,
        'error': error,
        'docker_info': info,
        'projects': {k: {'name': v['name'], 'description': v['description']}
                     for k, v in config.COMPOSE_PROJECTS.items()},
    })


@app.route('/api/container/<action>/<container_id>', methods=['POST'])
def api_container_action(action, container_id):
    if action not in ('start', 'stop', 'restart', 'pause', 'unpause', 'remove'):
        return jsonify({'ok': False, 'error': f'Invalid action: {action}'}), 400
    return jsonify(docker_svc.container_action(action, container_id))


@app.route('/api/container/logs/<container_id>')
def api_container_logs(container_id):
    lines = request.args.get('lines', '50')
    return jsonify(docker_svc.container_logs(container_id, lines))


@app.route('/api/docker-logs')
def api_docker_logs():
    """Fetch Docker container logs (latest on top, with optional filter)."""
    result = docker_svc.get_filtered_logs(
        request.args.get('container', ''),
        request.args.get('lines', '100'),
        request.args.get('filter', 'all'))
    return jsonify(result), 400 if not result.get('ok') and 'required' in result.get('error', '') else 200


@app.route('/api/docker-logs/archives')
def api_docker_logs_archives():
    """List Docker log archives (all containers or filtered by container)."""
    return jsonify(docker_svc.list_log_archives(request.args.get('container', '')))


@app.route('/api/container/inspect/<container_id>')
def api_container_inspect(container_id):
    return jsonify(docker_svc.container_inspect(container_id))


@app.route('/api/container/diff/<container_id>')
def api_container_diff(container_id):
    return jsonify(docker_svc.container_diff(container_id))


# ── Docker Compose API ────────────────────────────────────────────────

@app.route('/api/compose/<project_key>/<action>', methods=['POST'])
def api_compose_action(project_key, action):
    if action not in ('up', 'down', 'stop', 'start', 'restart'):
        return jsonify({'ok': False, 'error': f'Invalid action: {action}'}), 400
    return jsonify(docker_svc.compose_action(project_key, action))


@app.route('/api/docker-info')
def api_docker_info():
    return jsonify(docker_svc.get_docker_info())


@app.route('/api/compose/<project_key>/yaml')
def api_compose_yaml(project_key):
    result = docker_svc.compose_yaml(project_key)
    status = 404 if not result.get('ok') else 200
    return jsonify(result), status


@app.route('/api/network-info')
def api_network_info():
    return jsonify(docker_svc.get_network_info())


# ── Load Balancer Config ─────────────────────────────────────────────

@app.route('/api/lb-config')
def api_lb_config():
    """Return the current Nginx LB config file contents."""
    nginx_conf = os.path.join(config.APP_DIR, 'gateway_engine', 'nginx.conf')
    try:
        with open(nginx_conf) as f:
            content = f.read()
        return jsonify({'ok': True, 'config': content, 'path': nginx_conf})
    except FileNotFoundError:
        return jsonify({'ok': False, 'error': 'nginx.conf not found'}), 404


@app.route('/api/lb-status')
def api_lb_status():
    """Fetch Nginx stub_status from the LB container."""
    return jsonify(docker_svc.get_lb_status(config.GW_PORT))


# ── Dockerfiles & Schema ─────────────────────────────────────────────

@app.route('/api/dockerfiles')
def api_dockerfiles():
    return jsonify(docker_svc.list_dockerfiles())


@app.route('/api/schema')
def api_schema():
    return jsonify(docker_svc.get_schema())


# ── Container Health Log ──────────────────────────────────────────────

@app.route('/api/container-health-log')
def api_container_health_log():
    return jsonify(docker_svc.get_container_health_log())


# ── Service Health Testing ────────────────────────────────────────────

@app.route('/api/test-services')
def api_test_services():
    return jsonify(docker_svc.test_services())


# ── Command Catalog & Docker Exec Proxy ───────────────────────────────

@app.route('/api/cmd-catalog')
def api_cmd_catalog():
    return jsonify(cmd_svc.get_catalog())


@app.route('/api/cmd-exec', methods=['POST'])
def api_cmd_exec():
    payload = request.get_json()
    return jsonify(cmd_svc.execute(
        container=payload.get('container', 'BEnd_CmdLine_Svcs'),
        command=payload.get('command', ''),
        args=payload.get('args', ''),
        remote_addr=request.remote_addr,
    ))


# ── BEnd API Catalog & Proxy ─────────────────────────────────────────

@app.route('/api/bend-catalog')
def api_bend_catalog():
    return jsonify(bend_api_svc.get_catalog())


@app.route('/api/bend-proxy', methods=['POST'])
def api_bend_proxy():
    payload = request.get_json()
    return jsonify(bend_api_svc.proxy_request(
        method=payload.get('method', 'GET'),
        path=payload.get('path', '/'),
        body=payload.get('body'),
        token=payload.get('token', ''),
        remote_addr=request.remote_addr,
    ))


# ── Gateway Engine Proxy ─────────────────────────────────────────────
# All gateway routing is delegated to the containerized CC Gateway Engine
# running behind an Nginx load balancer on port 9090.
# Proxy logic lives in services/proxy_service.py.


@app.route('/api/gateway-svc-account')
def api_gateway_svc_account():
    """Return the gateway service account info and its JWT token."""
    acct = config.GW_SERVICE_ACCOUNTS[0] if config.GW_SERVICE_ACCOUNTS else None
    if not acct:
        return jsonify({'ok': False, 'error': 'No service account configured'})
    try:
        url = config.BEND_API_BASE + '/api/login'
        data = json.dumps({'email': acct['email'], 'password': acct['password']}).encode()
        req = urllib.request.Request(url, data=data,
                                     headers={'Content-Type': 'application/json'},
                                     method='POST')
        resp = urllib.request.urlopen(req, timeout=5)
        result = json.loads(resp.read().decode())
        if result.get('success') and result.get('token'):
            return jsonify({'ok': True, 'service_account': acct['email'],
                            'token': result['token']})
        return jsonify({'ok': False, 'service_account': acct['email'],
                        'error': result.get('error', 'Login failed')})
    except Exception as e:
        return jsonify({'ok': False, 'service_account': acct.get('email', ''),
                        'error': str(e)})


@app.route('/api/gateway-services')
def api_gateway_services():
    """Return service catalog with host ports from deployment config + live health."""
    return jsonify(docker_svc.get_gateway_services())


@app.route('/api/gateway-msg', methods=['POST'])
def api_gateway_msg():
    return proxy_to_gateway(app, 'POST', '/api/gateway-msg', request.get_json())


@app.route('/api/gateway-logs/<prefix>')
def api_gateway_logs(prefix):
    limit = request.args.get('limit', 50, type=int)
    return proxy_to_gateway(app, 'GET', f'/api/gateway-logs/{prefix}?limit={limit}')


# ── Parts Ordering API (SSO-gated) ───────────────────────────────────

@app.route('/api/orders', methods=['GET'])
def api_orders_list():
    user, err = SSOHelper.require_sso(request, ['API'])
    if err:
        return err
    return jsonify(orders_svc.list_orders(user, remote_addr=request.remote_addr))


@app.route('/api/orders', methods=['POST'])
def api_orders_create():
    user, err = SSOHelper.require_sso(request, ['API'])
    if err:
        return err
    payload = request.get_json()
    return jsonify(orders_svc.create_order(
        user,
        items=payload.get('items', []),
        notes=payload.get('notes', ''),
        remote_addr=request.remote_addr,
    ))


@app.route('/api/orders/<int:order_id>')
def api_order_detail(order_id):
    user, err = SSOHelper.require_sso(request, ['API'])
    if err:
        return err
    return jsonify(orders_svc.get_order_detail(order_id, user))


@app.route('/api/orders/<int:order_id>/status', methods=['PUT'])
def api_order_update_status(order_id):
    user, err = SSOHelper.require_sso(request, ['API'])
    if err:
        return err
    payload = request.get_json()
    return jsonify(orders_svc.update_status(order_id, user, payload.get('status', '')))


# ── Gateway Proxy (direct service proxy) ─────────────────────────────

@app.route('/api/gateway-proxy', methods=['POST'])
def api_gateway_proxy():
    return proxy_to_gateway(app, 'POST', '/api/gateway-proxy', request.get_json())


@app.route('/api/engine-stats')
def api_engine_stats():
    return proxy_to_gateway(app, 'GET', '/api/engine-stats')


@app.route('/api/engine-errors')
def api_engine_errors():
    return proxy_to_gateway(app, 'GET', '/api/engine-errors')


# ── AD / LDAP Endpoints ──────────────────────────────────────────────

@app.route('/api/ad-config', methods=['GET', 'POST'])
def api_ad_config():
    if request.method == 'GET':
        return jsonify(ad_svc.get_config())
    return jsonify(ad_svc.save_config_from_request(request.get_json() or {}))


@app.route('/api/ad-connect-test', methods=['POST'])
def api_ad_connect_test():
    return jsonify(ad_svc.test_connection(request.get_json() or {}))


@app.route('/api/ad-ping')
def api_ad_ping():
    """TCP-level reachability check for the configured AD server."""
    cfg = ad_svc.load_config()
    server = cfg.get('server')
    port = int(cfg.get('port', 389))
    if not server:
        return jsonify({'ok': False, 'alive': False, 'error': 'AD not configured'})
    try:
        sock = socket.create_connection((server, port), timeout=3)
        sock.close()
        return jsonify({'ok': True, 'alive': True, 'server': server, 'port': port})
    except Exception as e:
        return jsonify({'ok': True, 'alive': False, 'server': server, 'port': port,
                        'error': str(e)})


@app.route('/api/ad-sync', methods=['POST'])
def api_ad_sync_now():
    return jsonify(ad_svc.sync_now())


@app.route('/api/ad-add-to-group', methods=['POST'])
def api_ad_add_to_group():
    data = request.get_json() or {}
    username = data.get('username', '').strip()
    group = data.get('group', '').strip()
    if not username or not group:
        return jsonify({'ok': False, 'error': 'username and group required'})
    return jsonify(ad_svc.add_user_to_group(username, group))


@app.route('/api/ad-remove-from-group', methods=['POST'])
def api_ad_remove_from_group():
    data = request.get_json() or {}
    username = data.get('username', '').strip()
    group = data.get('group', '').strip()
    if not username or not group:
        return jsonify({'ok': False, 'error': 'username and group required'})
    return jsonify(ad_svc.remove_user_from_group(username, group))


@app.route('/api/ad-users')
def api_ad_users():
    return jsonify(ad_svc.get_users(
        search=request.args.get('search', '').strip(),
        department=request.args.get('department', '').strip(),
    ))


@app.route('/api/ad-login', methods=['POST'])
def api_ad_login():
    data = request.get_json() or {}
    return jsonify(ad_svc.login(
        uid=data.get('uid', '').strip(),
        password=data.get('password', ''),
    ))


@app.route('/api/ad-export')
def api_ad_export():
    result = ad_svc.export_users()
    if isinstance(result, dict):
        return jsonify(result), 500
    body, mimetype, headers = result
    return Response(body, mimetype=mimetype, headers=headers)


# ── Deployment Config API ─────────────────────────────────────────────

@app.route('/api/deployment-config', methods=['GET'])
def api_deployment_config_get():
    result = read_json_file(config.DEPLOYMENT_FILE)
    return jsonify(result), 200 if result['ok'] else 500


@app.route('/api/deployment-config', methods=['POST'])
def api_deployment_config_save():
    payload = request.get_json()
    if not payload or 'config' not in payload:
        return jsonify({'ok': False, 'error': 'Missing config payload'}), 400
    result = write_json_file(config.DEPLOYMENT_FILE, payload['config'])
    if result['ok']:
        result['message'] = 'Saved. Restart dashboard to apply changes.'
    return jsonify(result), 200 if result['ok'] else 500


# ── Keycloak OIDC Discovery API ──────────────────────────────────────

@app.route('/api/keycloak/oidc-discovery', methods=['GET'])
def api_kc_oidc_discovery():
    """Fetch OIDC well-known configuration from Keycloak."""
    result = kc_svc.fetch_discovery(deployment_file=config.DEPLOYMENT_FILE)
    return jsonify(result), 200 if result.get('ok') else 500


# ── SAML Config API ──────────────────────────────────────────────────

@app.route('/api/keycloak/saml-config', methods=['GET'])
def api_kc_saml_config_get():
    """Return SAML SP configuration."""
    result = read_json_file(config.SAML_CONFIG_FILE)
    return jsonify(result), 200 if result['ok'] else 404


@app.route('/api/keycloak/saml-config', methods=['POST'])
def api_kc_saml_config_save():
    """Save SAML SP configuration."""
    payload = request.get_json()
    if not payload or 'config' not in payload:
        return jsonify({'ok': False, 'error': 'Missing config payload'}), 400
    result = write_json_file(config.SAML_CONFIG_FILE, payload['config'])
    if result['ok']:
        result['message'] = 'SAML config saved.'
    return jsonify(result), 200 if result['ok'] else 500


@app.route('/api/keycloak/realm-state', methods=['GET'])
def api_kc_realm_state_get():
    """Live Keycloak settings for the config page, or the saved snapshot if Keycloak is down."""
    try:
        summary = realm_state.read_summary(prefer_live=True)
        return jsonify({'ok': True, 'summary': summary})
    except Exception as exc:
        return jsonify({'ok': False, 'error': str(exc)}), 500


@app.route('/api/keycloak/realm-state', methods=['POST'])
def api_kc_realm_state_save():
    """Save the config page into realm-state.json, or capture the Keycloak admin console."""
    payload = request.get_json(silent=True) or {}
    action = str(payload.get('action') or 'save').strip().lower()
    try:
        if action == 'export':
            summary = realm_state.export_live_to_file()
            message = 'Keycloak admin settings saved to keycloak/realm-state/realm-state.json.'
        elif action == 'import':
            realm_state.cmd_import()
            summary = realm_state.read_summary(prefer_live=True)
            message = 'realm-state.json loaded into Keycloak.'
        else:
            summary = realm_state.save_dashboard_config(payload.get('config') or {})
            if summary.get('imported'):
                message = 'Saved to realm-state.json and loaded into Keycloak.'
            else:
                message = 'Saved to realm-state.json. Keycloak was not updated: ' + str(summary.get('import_error') or 'unreachable')
        return jsonify({'ok': True, 'summary': summary, 'message': message})
    except Exception as exc:
        return jsonify({'ok': False, 'error': str(exc)}), 500


@app.route('/api/keycloak/saml-idp-metadata', methods=['GET'])
def api_kc_saml_idp_metadata():
    """Return the IdP metadata XML file contents."""
    meta_path = os.path.join(os.path.dirname(config.SAML_CONFIG_FILE), 'idp_metadata.xml')
    try:
        with open(meta_path) as f:
            return jsonify({'ok': True, 'xml': f.read(), 'path': meta_path})
    except FileNotFoundError:
        return jsonify({'ok': False, 'error': 'idp_metadata.xml not found'}), 404
    except Exception as e:
        return jsonify({'ok': False, 'error': str(e)}), 500


# ── Dashboard Restart API ────────────────────────────────────────────

@app.route('/api/dashboard/restart', methods=['POST'])
def api_dashboard_restart():
    """Restart the Flask dashboard process."""
    import time as _time
    def _do_restart():
        _time.sleep(1.5)
        os.kill(os.getpid(), signal.SIGTERM)
    threading.Thread(target=_do_restart, daemon=True).start()
    return jsonify({'ok': True, 'message': 'Restarting in 1.5 seconds...'})


# ── Test Bench API ────────────────────────────────────────────────────

@app.route('/api/test-suites')
def api_test_suites():
    return jsonify({'suites': test_svc.list_suites()})


@app.route('/api/run-test-suite', methods=['POST'])
def api_run_test_suite():
    payload = request.get_json() or {}
    result = test_svc.run_suite(
        payload.get('suite', ''),
        test_email=payload.get('test_email', ''),
        test_password=payload.get('test_password', ''),
    )
    if not result['ok']:
        return jsonify(result), 400
    return jsonify(result)


# ── AD Startup ────────────────────────────────────────────────────────
ad_svc.start_sync_if_enabled()


def _heal_keycloak_users():
    """Put the realm users back if a Keycloak restart wiped them."""
    try:
        realm_state.heal_if_needed()
    except Exception:
        pass


threading.Thread(target=_heal_keycloak_users, name="kc-heal", daemon=True).start()


# ── Main ──────────────────────────────────────────────────────────────

if __name__ == '__main__':
    from utils.pid_manager import acquire_pid_lock

    PORT = 5090

    if not os.environ.get('WERKZEUG_RUN_MAIN'):
        acquire_pid_lock(config.PID_FILE)

    cert_file = os.path.join(config.APP_DIR, 'cc-docker-dashboard.crt')
    key_file = os.path.join(config.APP_DIR, 'cc-docker-dashboard.key')

    # Write status file (overwritten on each startup; read by cc_init_check.py)
    if not os.environ.get('WERKZEUG_RUN_MAIN'):
        try:
            import datetime
            os.makedirs(config.STATUS_DIR, exist_ok=True)
            _stamp = datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')
            with open(os.path.join(config.STATUS_DIR, 'copilot_agent.status'), 'w') as _sf:
                _sf.write(f"CopilotAgent is up and running — {_stamp}\n")
            with open(os.path.join(config.STATUS_DIR, 'saasappw.status'), 'w') as _sf:
                _sf.write(f"SaaSAppW is up and running — {_stamp}\n")
        except Exception:
            pass

    if os.path.exists(cert_file) and os.path.exists(key_file):
        print(f"SupplierChangeCoPilot starting on https://0.0.0.0:{PORT}")
        app.run(debug=False, port=PORT, host='0.0.0.0',
                ssl_context=(cert_file, key_file))
    else:
        print(f"SupplierChangeCoPilot starting on http://0.0.0.0:{PORT} (no SSL cert)")
        app.run(debug=False, port=PORT, host='0.0.0.0')
