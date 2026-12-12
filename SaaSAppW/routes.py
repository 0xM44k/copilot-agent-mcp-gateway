"""CopilotAgent — Route definitions (Flask Blueprint).

Provides:
    /app/pos              — Main POS application page
    /api/pos/verify       — Verify SSO token grants all 5 services
    /api/pos/catalog      — Parts catalog via gateway API prefix
    /api/pos/dashboard    — POS dashboard stats
    /api/pos/kc-login     — Redirect to Keycloak authorization endpoint (OIDC)
    /api/pos/kc-callback  — Keycloak OIDC callback (exchange code for token)
    /api/pos/kc-direct-login — Direct Access Grant (password grant via Keycloak)
    /api/saml/login       — Redirect to Keycloak SAML SSO endpoint
    /api/saml/acs         — SAML Assertion Consumer Service (receives POST)
    /api/saml/slo         — SAML Single Logout
    /api/saml/metadata    — SP metadata XML
"""

import json
import base64
import urllib.parse

from flask import Blueprint, render_template, jsonify, request, redirect, Response

from utils.helpers import SSOHelper, derive_services_from_groups
from services.ad_service import ADService
from services.keycloak_service import KeycloakService
from services.saml_service import SAMLService
from services.proxy_service import proxy_to_gateway

blueprint = Blueprint(
    'copilot_agent', __name__,
    template_folder='templates',
    url_prefix='',
)

REQUIRED_SERVICES    = ['API', 'CMD', 'DB', 'FILE', 'MSG']
UC3_REQUIRED_SERVICES = ['API', 'DB']   # UC3 needs API (get_part, change_supplier) and DB (qualified_suppliers, where_used)

ad_svc = ADService()
kc_svc = KeycloakService()
saml_svc = SAMLService()


def _build_callback_url(req):
    """Build the OIDC callback URL from the current request context."""
    url = req.host_url.rstrip('/') + '/api/pos/kc-callback'
    if req.headers.get('X-Forwarded-Proto') == 'https' or req.is_secure:
        url = url.replace('http://', 'https://')
    return url


@blueprint.route('/app/pos')
def pos_app():
    """Serve the CopilotAgent POS application page."""
    return render_template('saasappw.html')


@blueprint.route('/api/pos/verify', methods=['POST'])
def pos_verify():
    """Verify AD SSO token grants access to ALL 5 backend services."""
    user, err = SSOHelper.require_sso_all(request, REQUIRED_SERVICES)
    if err:
        return err
    return jsonify({
        'ok': True,
        'user': {
            'uid': user.get('uid'),
            'email': user.get('email'),
            'display_name': user.get('display_name'),
            'department': user.get('department'),
            'title': user.get('title'),
            'groups': user.get('groups', []),
        },
        'services': user.get('_services', []),
    })


@blueprint.route('/api/pos/kc-login')
def pos_kc_login():
    """Redirect to Keycloak authorization endpoint (OIDC code flow)."""
    callback_url = _build_callback_url(request)
    auth_url = kc_svc.get_auth_redirect_url(callback_url)
    return redirect(auth_url)


@blueprint.route('/api/pos/kc-direct-login', methods=['POST'])
def pos_kc_direct_login():
    """Authenticate via Keycloak Direct Access Grant (password grant).

    Same credentials as AD login, but authenticated through Keycloak → AD/LDAP.
    No browser redirect — returns JSON response like AD login.
    """
    data = request.get_json(silent=True) or {}
    uid = data.get('uid', '').strip()
    password = data.get('password', '')

    if not uid or not password:
        return jsonify({'ok': False, 'error': 'User ID and password are required'}), 400

    # Local auth bypass — username.local users skip KC entirely
    _local_auth = _INIT.get("local_auth", {})
    _local_users = _local_auth.get("users", {})
    if uid in _local_users:
        _u = _local_users[uid]
        if _u.get("password") != password:
            return jsonify({'ok': False, 'error': 'Invalid credentials'}), 401
        _now = int(time.time())
        _ttl = int(_local_auth.get("jwt_ttl_hours", 24)) * 3600
        _secret = _local_auth.get("jwt_secret", "cc-local-secret-2026")
        _local_token = _jwt.encode(
            {"iss": "local-auth", "sub": uid, "local": True, "iat": _now, "exp": _now + _ttl},
            _secret, algorithm="HS256",
        )
        _groups = _u.get("groups", [])
        _services = sorted(derive_services_from_groups(_groups))
        _user_data = {
            'uid': uid,
            'email': _u.get("email", uid),
            'display_name': uid,
            'groups': _groups,
            'services': _services,
            'domain': 'local',
            'department': '',
            'title': '',
            'auth_method': 'local',
        }
        _sso = kc_svc.generate_sso_token(_user_data)
        return jsonify({
            'ok': True,
            'token': _sso,
            'user': _user_data,
            'services': _services,
            'auth_method': 'local',
            'oidc': {
                'access_token': _local_token,
                'id_token': '',
                'refresh_token': '',
                'token_type': 'Bearer',
                'expires_in': _ttl,
                'scope': '',
                'session_state': '',
            },
        })

    result = kc_svc.direct_login(uid, password, ad_service=ad_svc)
    if not result.get('ok'):
        try:
            import keycloak_realm_state as realm_state
            if realm_state.heal_if_needed():
                result = kc_svc.direct_login(uid, password, ad_service=ad_svc)
        except Exception:
            pass
    if not result.get('ok'):
        return jsonify(result), 401

    return jsonify(result)


@blueprint.route('/api/pos/kc-callback')
def pos_kc_callback():
    """Handle Keycloak OIDC callback — exchange code, resolve user, redirect to app."""
    code = request.args.get('code')
    error = request.args.get('error')

    if error:
        return redirect(f'/app/pos?kc_error={urllib.parse.quote(error)}')
    if not code:
        return redirect('/app/pos?kc_error=no_code')

    callback_url = _build_callback_url(request)
    result = kc_svc.handle_callback(code, callback_url, ad_service=ad_svc)

    if not result.get('ok'):
        err_msg = result.get('error', 'Unknown error')
        return redirect(f'/app/pos?kc_error={urllib.parse.quote(err_msg[:200])}')

    # Pass auth data to frontend via URL fragment (stays client-side, not logged)
    kc_b64 = base64.urlsafe_b64encode(
        json.dumps(result).encode()
    ).decode().rstrip('=')
    return redirect(f'/app/pos#kc_auth={kc_b64}')


@blueprint.route('/api/pos/catalog', methods=['POST'])
def pos_catalog():
    """Fetch parts catalog via gateway API prefix (SSO-gated)."""
    user, err = SSOHelper.require_sso_all(request, REQUIRED_SERVICES)
    if err:
        return err
    from flask import current_app
    return proxy_to_gateway(current_app, 'POST', '/api/gateway-msg',
                            {'message': 'API:GET /api/parts'})


@blueprint.route('/api/pos/dashboard', methods=['POST'])
def pos_dashboard_stats():
    """POS dashboard overview — calls multiple services for stats."""
    user, err = SSOHelper.require_sso_all(request, REQUIRED_SERVICES)
    if err:
        return err
    return jsonify({
        'ok': True,
        'user': user.get('display_name', user.get('uid')),
        'services': user.get('_services', []),
        'message': 'POS Dashboard ready — all 5 services accessible',
    })


# ── SAML 2.0 Endpoints ─────────────────────────────────────────────

@blueprint.route('/api/saml/login')
def saml_login():
    """Redirect to Keycloak SAML SSO endpoint (SP-initiated SSO)."""
    redirect_url, request_id = saml_svc.build_authn_request_url()
    return redirect(redirect_url)


@blueprint.route('/api/pos/saml-direct-login', methods=['POST'])
def pos_saml_direct_login():
    """Authenticate via SAML SP-initiated SSO (server-side, no redirect).

    Same credentials as AD login, but authenticated through Keycloak SAML → AD/LDAP.
    Performs the full SAML flow server-side and returns JSON like AD/OIDC login.
    """
    data = request.get_json(silent=True) or {}
    uid = data.get('uid', '').strip()
    password = data.get('password', '')

    if not uid or not password:
        return jsonify({'ok': False, 'error': 'User ID and password are required'}), 400

    result = saml_svc.direct_login(uid, password)
    if not result.get('ok'):
        try:
            import keycloak_realm_state as realm_state
            if realm_state.heal_if_needed():
                result = saml_svc.direct_login(uid, password)
        except Exception:
            pass
    if not result.get('ok'):
        return jsonify(result), 401

    return jsonify(result)


@blueprint.route('/api/saml/acs', methods=['POST'])
def saml_acs():
    """SAML Assertion Consumer Service — receives SAML Response from IdP.

    Keycloak POSTs the signed SAML Response here after authentication.
    We parse the assertion, extract attributes, map groups → services,
    and redirect to the app with auth data.
    """
    saml_response_b64 = request.form.get('SAMLResponse', '')
    if not saml_response_b64:
        return redirect('/app/pos?saml_error=no_response')

    result = saml_svc.parse_saml_response(saml_response_b64)

    if not result.get('ok'):
        err_msg = result.get('error', 'Unknown SAML error')
        return redirect(f'/app/pos?saml_error={urllib.parse.quote(err_msg[:200])}')

    # Pass auth data to frontend via URL fragment (stays client-side)
    saml_b64 = base64.urlsafe_b64encode(
        json.dumps(result).encode()
    ).decode().rstrip('=')
    return redirect(f'/app/pos#saml_auth={saml_b64}')


@blueprint.route('/api/saml/slo', methods=['GET', 'POST'])
def saml_slo():
    """SAML Single Logout — handles both SP-initiated and IdP-initiated."""
    # IdP-initiated: Keycloak POSTs LogoutRequest here
    # SP-initiated: we redirect to IdP SLO URL (handled by JS)
    return redirect('/app/pos?saml_logout=true')


@blueprint.route('/api/saml/metadata')
def saml_metadata():
    """Return SP metadata XML for Keycloak to consume."""
    xml = saml_svc.get_sp_metadata_xml()
    return Response(xml, mimetype='application/xml')


# ── UC3: Supplier Change Copilot ───────────────────────────────────────────────

import time
import uuid
import json as _json
import os as _os
import requests as _requests
import jwt as _jwt
import pymysql
import pymysql.cursors
from cryptography.hazmat.primitives.serialization import load_pem_private_key

_PROJECT_ROOT    = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
_INIT            = _json.load(open(_os.path.join(_PROJECT_ROOT, "init.json")))
_MCP_GW_BASE     = _INIT["mcp_gateway"]["base_url"]
_COPILOT_AGENT_SPIFFE = _INIT["agents"]["saasappw-agent"]["spiffe_uri"]
_AGENT_KEY_PATH  = _os.path.join(_PROJECT_ROOT, _INIT["agents"]["saasappw-agent"]["key"])

_hitl_sessions: dict = {}

with open(_AGENT_KEY_PATH, "rb") as _f:
    _AGENT_PRIVATE_KEY = load_pem_private_key(_f.read(), password=None)


def _build_wimse_jwt(user_email: str, user_groups: list) -> str:
    """Obtain a WIMSE/OBO token from the live ZeroID STS (Architecture STS node).

    Falls back to local mint only if zeroid_sts.enabled is false (dev offline).
    """
    now = int(time.time())
    trust_domain = _INIT.get("trust_domain", "yellowholeorg.com")
    sts_cfg = _INIT.get("zeroid_sts") or {}
    iss = sts_cfg.get("issuer") or f"spiffe://{trust_domain}/cloudconnector-poc/sts"
    aud = sts_cfg.get("audience") or "mcp-gateway"
    act = {"sub": user_email, "groups": user_groups}

    if sts_cfg.get("enabled", True):
        assertion = _jwt.encode(
            {
                "sub": _COPILOT_AGENT_SPIFFE,
                "iss": _COPILOT_AGENT_SPIFFE,
                "aud": iss,
                "iat": now,
                "exp": now + 60,
                "act": act,
            },
            _AGENT_PRIVATE_KEY,
            algorithm="RS256",
        )
        token_url = sts_cfg.get("token_url") or "http://127.0.0.1:8693/token"
        try:
            resp = _requests.post(
                token_url,
                json={"client_assertion": assertion, "act": act, "audience": aud},
                timeout=10,
            )
            body = resp.json() if resp.content else {}
        except Exception as exc:
            raise RuntimeError(f"STS unreachable at {token_url}: {exc}") from exc
        if resp.status_code >= 400 or not body.get("access_token"):
            raise RuntimeError(
                f"STS token exchange failed HTTP {resp.status_code}: "
                f"{body.get('error') or resp.text[:200]}"
            )
        return body["access_token"]

    # Offline fallback (explicitly disabled STS)
    return _jwt.encode(
        {
            "sub": _COPILOT_AGENT_SPIFFE,
            "iss": iss,
            "aud": aud,
            "trust_level": "first_party",
            "act": act,
            "iat": now,
            "exp": now + 300,
        },
        _AGENT_PRIVATE_KEY,
        algorithm="RS256",
    )


def _gw_call(tool: str, params: dict, jwt: str) -> dict:
    resp = _requests.post(
        f"{_MCP_GW_BASE}/tools/{tool}",
        json={"params": params},
        headers={"Authorization": f"Bearer {jwt}"},
        timeout=15,
    )
    try:
        body = resp.json()
    except Exception:
        body = {}
    if resp.status_code >= 400 or (isinstance(body, dict) and body.get("error")):
        err = body.get("error") if isinstance(body, dict) else ""
        if isinstance(err, dict):
            err = err.get("message") or str(err)
        raise RuntimeError(str(err or resp.text[:400] or f"gateway HTTP {resp.status_code}"))
    return body


_HITL_FILE = _os.path.join(_PROJECT_ROOT, "runtime", "status", "hitl-sessions.json")


def _hitl_ttl_seconds() -> float:
    """HITL session lifetime. Override with CC_HITL_TTL_SECONDS for short expiry tests."""
    try:
        return float(_os.environ.get("CC_HITL_TTL_SECONDS") or (6 * 3600))
    except (TypeError, ValueError):
        return float(6 * 3600)


def _load_hitl() -> None:
    """Restore approval sessions so a dashboard restart does not drop them.

    Expired sessions are loaded so execute can return HTTP 410 (TTL checked at decision).
    """
    try:
        with open(_HITL_FILE) as handle:
            saved = _json.load(handle)
    except Exception:
        return
    for bucket, store in (("uc3", _hitl_sessions), ("uc4", _hitl_sessions_uc4)):
        for key, session in (saved.get(bucket) or {}).items():
            store[key] = session


def _save_hitl() -> None:
    try:
        _os.makedirs(_os.path.dirname(_HITL_FILE), exist_ok=True)
        with open(_HITL_FILE, "w") as handle:
            _json.dump({"uc3": _hitl_sessions, "uc4": _hitl_sessions_uc4}, handle)
    except Exception:
        pass


def _advisory_risk_hint(where_used: list, qualified_suppliers: list) -> tuple[str, str]:
    """Local advisory hint only — NOT authoritative. Prefer gateway assess tools."""
    wu_count = len(where_used)
    qs_count = len(qualified_suppliers)
    reason = f"(advisory) {wu_count} products, {qs_count} qualified supplier(s)"
    if wu_count > 2 or qs_count == 0:
        return "HIGH", reason
    if wu_count == 2 or qs_count == 1:
        return "MEDIUM", reason
    return "LOW", reason


def _require_initiating_user(user: dict, session: dict) -> tuple[str | None, object | None]:
    """Bind approve/reject/cancel to the authenticated initiating user.

    Empty caller or empty owner is a hard reject (not a pass-through).
    """
    caller = (user.get("email") or "").strip().lower()
    owner = (session.get("user_email") or "").strip().lower()
    if not caller:
        return None, (jsonify({
            "ok": False,
            "error": "authenticated user email required for HITL decision",
        }), 401)
    if not owner:
        return None, (jsonify({
            "ok": False,
            "error": "HITL session missing initiating user — refuse decision",
        }), 403)
    if caller != owner:
        return None, (jsonify({
            "ok": False,
            "error": "only the initiating user may approve, reject, or cancel this session",
            "initiating_user": owner,
            "requesting_user": caller,
        }), 403)
    return caller, None


def _hitl_ttl_ok(session: dict, ttl_s: float | None = None) -> bool:
    limit = _hitl_ttl_seconds() if ttl_s is None else float(ttl_s)
    try:
        return (time.time() - float(session.get("ts") or 0)) < limit
    except (TypeError, ValueError):
        return False


def _llm_react_step(steps: list, *, goal: str, stage: str) -> dict | None:
    """Call the real LLM for the next ReAct thought; append evidence to steps.

    Returns the llm evidence dict, or None if llm.enabled is false.
    Raises on provider failure when enabled (no silent stub).
    """
    from SaaSAppW.llm_client import LLMError, llm_enabled, react_thought

    if not llm_enabled(_INIT):
        return None
    observations = [
        s.get("text", "") for s in steps
        if s.get("type") in ("observation", "thought", "action", "hitl")
    ]
    try:
        evidence = react_thought(_INIT, goal=goal, observations=observations, stage=stage)
    except LLMError as exc:
        steps.append({
            "type": "llm_error",
            "text": f"LLM inference failed: {exc}",
        })
        raise
    steps.append({
        "type": "thought",
        "source": "llm",
        "provider": evidence.get("provider"),
        "model": evidence.get("model"),
        "correlation_id": evidence.get("correlation_id"),
        "latency_ms": evidence.get("latency_ms"),
        "text": evidence.get("text") or "",
    })
    return {
        "provider": evidence.get("provider"),
        "model": evidence.get("model"),
        "correlation_id": evidence.get("correlation_id"),
        "latency_ms": evidence.get("latency_ms"),
        "prompt_chars": evidence.get("prompt_chars"),
        "response_chars": evidence.get("response_chars"),
        "usage": evidence.get("usage") or {},
        "text_excerpt": (evidence.get("text") or "")[:240],
    }


def _cc_db_conn():
    """Open a connection to cloud_connector_db using init.json config."""
    cfg = _INIT["cloud_connector_db"]
    return pymysql.connect(
        host=cfg["host"], port=int(cfg["port"]),
        user=cfg["user"], password=cfg["password"],
        database=cfg["database"],
        cursorclass=pymysql.cursors.DictCursor,
    )


def _serial_row(row):
    from decimal import Decimal
    from datetime import datetime, date
    return {
        k: (float(v) if isinstance(v, Decimal)
            else v.isoformat() if isinstance(v, (datetime, date))
            else v)
        for k, v in row.items()
    }


@blueprint.route('/api/uc3/parts', methods=['GET'])
def uc3_parts():
    """Return all parts from parts_inventory for the UC3 part-number dropdown."""
    user, err = SSOHelper.require_sso(request)
    if err:
        return err
    try:
        conn = _cc_db_conn()
        with conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT part_number, name, category, quantity, unit_price, "
                    "status, location, min_quantity FROM parts_inventory ORDER BY part_number"
                )
                rows = [_serial_row(r) for r in cur.fetchall()]
        return jsonify({'ok': True, 'rows': rows})
    except Exception as exc:
        return jsonify({'ok': False, 'error': str(exc)}), 502


@blueprint.route('/api/uc3/gather', methods=['POST'])
def uc3_gather():
    """ReAct loop: gather part data OBO validated user, evaluate risk, auto-proceed on LOW or queue HITL."""
    user, err = SSOHelper.require_sso(request)
    if err:
        return err

    user_email  = user.get('email', 'unknown@yellowholeorg.com')
    user_groups = user.get('groups', [])

    data         = request.get_json(silent=True) or {}
    part_number  = data.get('part_number', '').strip()
    new_supplier = data.get('new_supplier', '').strip()

    if not part_number or not new_supplier:
        return jsonify({'ok': False, 'error': 'part_number and new_supplier required'}), 400

    jwt   = _build_wimse_jwt(user_email, user_groups)
    steps = []

    # ── ReAct loop ────────────────────────────────────────────────────
    # Step A — initial LLM planning (structured tool proposal). Non-authoritative.
    # Distinct from later post-assess explanation. Fixed tool sequence still executes
    # even if planning fails (deterministic safety).
    steps.append({'type': 'thought',
                  'text': f'Goal: change supplier for part {part_number} → {new_supplier}. '
                          f'Acting OBO {user_email}. Requesting structured tool plan.'})
    llm_plan = None
    try:
        llm_plan = _llm_react_step(
            steps,
            goal=(
                f'Propose a short ordered tool plan (names only) to change supplier '
                f'{part_number} → {new_supplier}. Do not grant permission or set severity. '
                f'Tools may include get_part, get_qualified_suppliers, get_where_used, '
                f'assess_supplier_change_risk, change_supplier.'
            ),
            stage='uc3_plan',
        )
    except Exception as exc:
        steps.append({
            'type': 'llm_error',
            'stage': 'uc3_plan',
            'text': f'LLM planning failed (non-blocking; using fixed tool sequence): {exc}',
        })
        llm_plan = {
            'ok': False,
            'error': str(exc),
            'influence': 'none — fixed tool sequence continues; LLM does not authorize',
        }
    steps.append({
        'type': 'thought',
        'source': 'deterministic_plan',
        'text': (
            'Executing fixed tool sequence: get_part → get_qualified_suppliers → '
            'get_where_used → assess_supplier_change_risk → '
            '(change_supplier if LOW else HITL). LLM plan is advisory only.'
        ),
    })

    # Action 1 — get_part
    steps.append({'type': 'action', 'tool': 'get_part',
                  'params': {'part_number': part_number}})
    try:
        part_resp = _gw_call('get_part', {'part_number': part_number}, jwt)
    except Exception as exc:
        return jsonify({'ok': False, 'error': str(exc), 'steps': steps}), 502
    part_data = part_resp.get('response', {}).get('data', {})
    if isinstance(part_data, dict):
        # normalise field names to what the HTML template expects
        part_data.setdefault('name', part_data.get('part_name', ''))
        part_data.setdefault('unit_price', part_data.get('list_price', ''))
    part_name = part_data.get('name', part_number) if isinstance(part_data, dict) else part_number
    steps.append({'type': 'observation', 'tool': 'get_part',
                  'text': f'Part found: {part_name}'})

    # Action 2 — get_qualified_suppliers
    steps.append({'type': 'thought',
                  'text': 'Checking qualified alternative suppliers for this part.'})
    steps.append({'type': 'action', 'tool': 'get_qualified_suppliers',
                  'params': {'part_number': part_number}})
    try:
        qs_resp = _gw_call('get_qualified_suppliers', {'part_number': part_number}, jwt)
    except Exception as exc:
        return jsonify({'ok': False, 'error': str(exc), 'steps': steps}), 502
    qs_data = qs_resp.get('response', {}).get('data', {})
    qualified_suppliers = qs_data.get('suppliers', []) if isinstance(qs_data, dict) else []
    steps.append({'type': 'observation', 'tool': 'get_qualified_suppliers',
                  'text': f'{len(qualified_suppliers)} qualified supplier(s) found'})

    primary_name = ''
    for supplier in qualified_suppliers:
        if isinstance(supplier, dict) and supplier.get('is_primary') in (1, True, '1'):
            primary_name = supplier.get('supplier_name') or supplier.get('name') or ''
            break
    if primary_name and primary_name == new_supplier:
        return jsonify({
            'ok': False,
            'error': f'{new_supplier} is already the primary supplier. Choose a different supplier, then Gather & Assess again.',
            'steps': steps,
        }), 400

    # Action 3 — get_where_used
    steps.append({'type': 'thought',
                  'text': 'Assessing blast radius — checking products that use this part.'})
    steps.append({'type': 'action', 'tool': 'get_where_used',
                  'params': {'part_number': part_number}})
    try:
        wu_resp = _gw_call('get_where_used', {'part_number': part_number}, jwt)
    except Exception as exc:
        return jsonify({'ok': False, 'error': str(exc), 'steps': steps}), 502
    wu_data    = wu_resp.get('response', {}).get('data', {})
    where_used = wu_data.get('affected_products', []) if isinstance(wu_data, dict) else []
    steps.append({'type': 'observation', 'tool': 'get_where_used',
                  'text': f'{len(where_used)} product(s) affected by this change'})

    # Authoritative severity (gateway → mcp-db risk_policy) with proposed supplier
    # so cost/lead/demand factors are evaluated. Runs before post-assess explanation LLM.
    assess_params = {'part_number': part_number, 'new_supplier_name': new_supplier}
    steps.append({'type': 'action', 'tool': 'assess_supplier_change_risk',
                  'params': assess_params})
    try:
        assess_resp = _gw_call('assess_supplier_change_risk', assess_params, jwt)
    except Exception as exc:
        return jsonify({'ok': False, 'error': f'assess_supplier_change_risk failed: {exc}',
                        'steps': steps}), 502
    assess = assess_resp.get('response', {}).get('data', {})
    if not isinstance(assess, dict) or not assess.get('risk_level'):
        return jsonify({
            'ok': False,
            'error': 'authoritative risk assessment missing — refuse to treat as LOW',
            'steps': steps,
            'assess_raw': assess_resp,
        }), 502
    risk_level = str(assess.get('risk_level') or assess.get('severity') or '').upper()
    risk_reason = assess.get('risk_reason') or ''
    product_count = int(assess.get('product_count') or 0)
    qs_count = int(assess.get('qualified_supplier_count') or 0)
    if assess.get('data_validity') == 'INVALID':
        return jsonify({
            'ok': False,
            'error': f'assessment data_validity=INVALID — refuse ({risk_reason})',
            'steps': steps,
            'assess': assess,
        }), 403

    session_id    = str(uuid.uuid4())
    change_result = None
    auto_proceed  = False

    if risk_level == 'LOW':
        steps.append({'type': 'thought',
                      'text': 'LOW risk — proceeding automatically without human approval.'})
        steps.append({'type': 'action', 'tool': 'change_supplier',
                      'params': {'part_number': part_number, 'new_supplier_name': new_supplier,
                                 'decision_type': 'automated'}})
        try:
            cr = _gw_call('change_supplier', {
                'part_number':       part_number,
                'new_supplier_name': new_supplier,
                'decision_type':     'automated',
                'decision_by':       user_email,
                'decision_ref':      session_id,
                'risk_level':        risk_level,
                'product_count':     product_count,
            }, jwt)
            change_result = cr.get('response', {}).get('data', cr.get('response', cr))
            auto_proceed  = True
        except Exception as exc:
            return jsonify({'ok': False, 'error': f'change_supplier failed: {exc}',
                            'steps': steps}), 502
        steps.append({'type': 'observation', 'tool': 'change_supplier',
                      'text': 'Supplier updated successfully (automated)'})
    else:
        steps.append({'type': 'hitl',
                      'risk_level': risk_level,
                      'text': f'{risk_level} risk — human approval required before executing change.'})
        _hitl_sessions[session_id] = {
            'part_number':  part_number,
            'new_supplier': new_supplier,
            'user_email':   user_email,
            'user_groups':  user_groups,
            'risk_level':   risk_level,
            'risk_reason':  risk_reason,
            'product_count': product_count,
            'qualified_supplier_count': qs_count,
            'assessment_snapshot': {
                'severity': risk_level,
                'policy_version': assess.get('policy_version'),
                'calculations': assess.get('calculations'),
                'contributing_factors': assess.get('contributing_factors'),
                'missing_inputs': assess.get('missing_inputs'),
                'data_validity': assess.get('data_validity'),
            },
            'status':       'pending',
            'ts':           time.time(),
        }
        _save_hitl()

    # LLM explanation AFTER assess/write (Architecture §9). Separate from planning.
    # Never authorizes; non-blocking.
    llm_evidence = None
    try:
        llm_evidence = _llm_react_step(
            steps,
            goal=(
                f'Concise explanation of supplier change for {part_number} → {new_supplier} '
                f'(authoritative risk={risk_level}; OBO {user_email}). '
                f'Do not override severity or grant permission.'
            ),
            stage='uc3_post_assess',
        )
    except Exception as exc:
        steps.append({
            'type': 'llm_error',
            'text': f'LLM inference failed (non-blocking): {exc}',
        })
        llm_evidence = {
            'ok': False,
            'error': str(exc),
            'provider': (_INIT.get('llm') or {}).get('provider'),
            'model': (_INIT.get('llm') or {}).get('model'),
            'influence': 'none — LLM failed; gateway assess remains authoritative',
        }

    llm_hint = None
    if llm_evidence and isinstance(llm_evidence.get('text_excerpt'), str):
        excerpt = llm_evidence['text_excerpt'].upper()
        for label in ('HIGH', 'MEDIUM', 'LOW'):
            if label in excerpt:
                llm_hint = label
                break
    steps.append({
        'type': 'thought',
        'source': 'gateway_policy',
        'tool': 'assess_supplier_change_risk',
        'text': (
            f'Authoritative risk (gateway→mcp-db/risk_policy): {risk_reason}. '
            f'Risk level = {risk_level}. '
            f'LLM advice is non-authoritative'
            + (f' (LLM excerpt suggested {llm_hint})' if llm_hint else '')
            + '.'
        ),
        'product_count': product_count,
        'qualified_supplier_count': qs_count,
        'llm_suggested_risk': llm_hint,
        'policy_overrides_llm': bool(llm_hint and llm_hint != risk_level),
    })

    return jsonify({
        'ok':                  True,
        'session_id':          session_id,
        'part':                part_data,
        'qualified_suppliers': qualified_suppliers,
        'where_used':          where_used,
        'risk_level':          risk_level,
        'risk_reason':         risk_reason,
        'risk_authority':      assess.get('risk_authority', 'mcp-db/risk_policy'),
        'assess':              assess,
        'auto_proceed':        auto_proceed,
        'change_result':       change_result,
        'llm_plan':            llm_plan,
        'llm':                 llm_evidence,
        'steps':               steps,
    })


@blueprint.route('/api/uc3/suppliers', methods=['GET'])
def uc3_suppliers():
    """Return qualified suppliers for a given part number (for dropdown population)."""
    user, err = SSOHelper.require_sso(request)
    if err:
        return err
    part_number = request.args.get('part_number', '').strip()
    if not part_number:
        return jsonify({'ok': False, 'error': 'part_number required'}), 400
    jwt = _build_wimse_jwt(user.get('email', 'unknown@yellowholeorg.com'), user.get('groups', []))
    try:
        resp = _gw_call('get_qualified_suppliers', {'part_number': part_number}, jwt)
        qs_data = resp.get('response', {}).get('data', {})
        suppliers = qs_data.get('suppliers', []) if isinstance(qs_data, dict) else []
        return jsonify({'ok': True, 'suppliers': suppliers})
    except Exception as exc:
        return jsonify({'ok': False, 'error': str(exc)}), 502


@blueprint.route('/api/uc3/execute', methods=['POST'])
def uc3_execute():
    """Execute, reject, or cancel a HITL-queued supplier change (initiating user only)."""
    user, err = SSOHelper.require_sso(request)
    if err:
        return err

    data       = request.get_json(silent=True) or {}
    session_id = data.get('session_id', '')
    decision   = data.get('decision', '')

    if not session_id or decision not in ('approve', 'reject', 'cancel'):
        return jsonify({'ok': False, 'error': 'session_id and decision (approve|reject|cancel) required'}), 400

    session = _hitl_sessions.get(session_id)
    if not session:
        return jsonify({'ok': False, 'error': 'session not found or already resolved'}), 404

    if session.get('status') in ('consumed', 'rejected', 'cancelled'):
        return jsonify({'ok': False, 'error': f"session already {session.get('status')}"}), 409

    if not _hitl_ttl_ok(session):
        _hitl_sessions.pop(session_id, None)
        _save_hitl()
        return jsonify({'ok': False, 'error': 'HITL session expired'}), 410

    _, bind_err = _require_initiating_user(user, session)
    if bind_err:
        return bind_err

    # Reject argument redirection — only the stored proposal may execute
    for key, label in (
        ('part_number', 'part_number'),
        ('new_supplier', 'new_supplier'),
    ):
        if key in data and data.get(key) not in (None, '', session.get(key)):
            return jsonify({
                'ok': False,
                'error': f'argument tamper refused: {label} must match stored proposal',
                'stored': session.get(key),
                'submitted': data.get(key),
            }), 400

    if decision in ('reject', 'cancel'):
        session['status'] = 'cancelled' if decision == 'cancel' else 'rejected'
        _hitl_sessions.pop(session_id, None)
        _save_hitl()
        reason = 'cancelled' if decision == 'cancel' else 'rejected'
        return jsonify({'ok': True, 'change_result': None, 'reason': reason})

    # Re-check authoritative severity + business evidence before write
    jwt = _build_wimse_jwt(session['user_email'], session['user_groups'])
    try:
        assess_resp = _gw_call(
            'assess_supplier_change_risk',
            {
                'part_number': session['part_number'],
                'new_supplier_name': session['new_supplier'],
            },
            jwt,
        )
        assess = assess_resp.get('response', {}).get('data', {})
        fresh_risk = str(
            (assess or {}).get('risk_level') or (assess or {}).get('severity') or ''
        ).upper()
        if not fresh_risk:
            return jsonify({
                'ok': False,
                'error': 'pre-execute risk recheck failed — missing severity',
            }), 502
        if (assess or {}).get('data_validity') == 'INVALID':
            return jsonify({
                'ok': False,
                'error': 'pre-execute recheck data_validity=INVALID — refuse write',
                'assess': assess,
            }), 403

        snap = session.get('assessment_snapshot') or {}
        prior_risk = str(session.get('risk_level') or '').upper()
        rank = {'LOW': 1, 'MEDIUM': 2, 'HIGH': 3}
        material_change = False
        prior_calc = (snap.get('calculations') or {})
        fresh_calc = (assess or {}).get('calculations') or {}
        for key in (
            'unit_price_increase_pct',
            'lead_time_increase_days',
            'annual_part_demand_units',
            'coverage_days',
            'proposed_unit_price',
            'proposed_lead_time_days',
        ):
            if key in prior_calc or key in fresh_calc:
                if prior_calc.get(key) != fresh_calc.get(key):
                    material_change = True
                    break
        if rank.get(fresh_risk, 0) > rank.get(prior_risk, 0):
            material_change = True
        if material_change and fresh_risk != 'LOW':
            # Renew approval: keep session pending with refreshed snapshot
            session['risk_level'] = fresh_risk
            session['risk_reason'] = (assess or {}).get('risk_reason') or session.get('risk_reason')
            session['product_count'] = int((assess or {}).get('product_count') or 0)
            session['assessment_snapshot'] = {
                'severity': fresh_risk,
                'policy_version': (assess or {}).get('policy_version'),
                'calculations': fresh_calc,
                'contributing_factors': (assess or {}).get('contributing_factors'),
                'missing_inputs': (assess or {}).get('missing_inputs'),
                'data_validity': (assess or {}).get('data_validity'),
            }
            _save_hitl()
            return jsonify({
                'ok': False,
                'error': 'material evidence changed — renewed approval required',
                'requires_reapproval': True,
                'prior_risk': prior_risk,
                'fresh_risk': fresh_risk,
                'assess': assess,
            }), 409

        session['risk_level'] = fresh_risk
        session['product_count'] = int((assess or {}).get('product_count') or 0)
    except Exception as exc:
        return jsonify({'ok': False, 'error': f'pre-execute risk recheck failed: {exc}'}), 502

    # Consume session before write to reduce double-execute window
    session['status'] = 'consumed'
    _hitl_sessions.pop(session_id, None)
    _save_hitl()

    try:
        cr = _gw_call('change_supplier', {
            'part_number':       session['part_number'],
            'new_supplier_name': session['new_supplier'],
            'decision_type':     'human',
            'decision_by':       session['user_email'],
            'decision_ref':      session_id,
            'risk_level':        session['risk_level'],
            'product_count':     session.get('product_count', 0),
        }, jwt)
        change_data = cr.get('response', {}).get('data', cr.get('response', cr))
        return jsonify({'ok': True, 'change_result': change_data, 'reason': 'approved',
                        'assess': assess})
    except Exception as exc:
        return jsonify({'ok': False, 'error': str(exc), 'session_consumed': True}), 502


# ── UC4 Parts Reorder ─────────────────────────────────────────────────────────

_hitl_sessions_uc4 = {}


def _advisory_risk_hint_uc4(dependencies: list, supplier_options: list):
    """Local advisory hint only — NOT authoritative."""
    dep_count = len(dependencies)
    opt_count = len(supplier_options)
    reason = f'(advisory) {dep_count} dependents, {opt_count} supplier option(s)'
    if dep_count > 2 or opt_count == 0:
        return 'HIGH', reason
    if dep_count == 2 or opt_count == 1:
        return 'MEDIUM', reason
    return 'LOW', reason


@blueprint.route('/api/uc4/gather', methods=['POST'])
def uc4_gather():
    """ReAct loop: gather inventory + deps + supplier options, evaluate risk, auto-reorder on LOW."""
    user, err = SSOHelper.require_sso(request)
    if err:
        return err

    user_email  = user.get('email', 'unknown@yellowholeorg.com')
    user_groups = user.get('groups', [])

    data        = request.get_json(silent=True) or {}
    part_number = data.get('part_number', '').strip()
    quantity    = int(data.get('quantity', 1))

    if not part_number or quantity < 1:
        return jsonify({'ok': False, 'error': 'part_number and quantity (>=1) required'}), 400

    jwt   = _build_wimse_jwt(user_email, user_groups)
    steps = []

    steps.append({'type': 'thought',
                  'text': f'Goal: reorder {quantity} unit(s) of {part_number}. '
                          f'Acting OBO {user_email}. Starting inventory analysis.'})

    # Action 1 — get_inventory
    steps.append({'type': 'action', 'tool': 'get_inventory',
                  'params': {'part_number': part_number}})
    try:
        inv_resp = _gw_call('get_inventory', {'part_number': part_number}, jwt)
    except Exception as exc:
        return jsonify({'ok': False, 'error': str(exc), 'steps': steps}), 502
    inv_data  = inv_resp.get('response', {}).get('data', {})
    inv_name  = inv_data.get('part_name', part_number) if isinstance(inv_data, dict) else part_number
    inv_qty   = inv_data.get('stock_on_hand', '?') if isinstance(inv_data, dict) else '?'
    steps.append({'type': 'observation', 'tool': 'get_inventory',
                  'text': f'Part: {inv_name}. Current stock: {inv_qty}'})

    # Action 2 — get_dependencies
    steps.append({'type': 'thought',
                  'text': 'Checking downstream dependencies to assess supply-chain impact.'})
    steps.append({'type': 'action', 'tool': 'get_dependencies',
                  'params': {'part_number': part_number}})
    try:
        dep_resp = _gw_call('get_dependencies', {'part_number': part_number}, jwt)
    except Exception as exc:
        return jsonify({'ok': False, 'error': str(exc), 'steps': steps}), 502
    dep_data     = dep_resp.get('response', {}).get('data', {})
    dependencies = dep_data.get('products', []) if isinstance(dep_data, dict) else []
    steps.append({'type': 'observation', 'tool': 'get_dependencies',
                  'text': f'{len(dependencies)} downstream dependencies found'})

    # Action 3 — get_supplier_options
    steps.append({'type': 'thought',
                  'text': 'Fetching available supplier options for pricing and lead time.'})
    steps.append({'type': 'action', 'tool': 'get_supplier_options',
                  'params': {'part_number': part_number}})
    try:
        so_resp = _gw_call('get_supplier_options', {'part_number': part_number}, jwt)
    except Exception as exc:
        return jsonify({'ok': False, 'error': str(exc), 'steps': steps}), 502
    so_data          = so_resp.get('response', {}).get('data', {})
    supplier_options = so_data.get('suppliers', []) if isinstance(so_data, dict) else []
    steps.append({'type': 'observation', 'tool': 'get_supplier_options',
                  'text': f'{len(supplier_options)} supplier option(s) available'})

    # Authoritative UC4 severity FIRST (gateway → mcp-db risk_policy).
    # Must run before slow LLM so the WIMSE agent JWT does not expire mid-call.
    steps.append({'type': 'action', 'tool': 'assess_reorder_risk',
                  'params': {'part_number': part_number}})
    try:
        assess_resp = _gw_call('assess_reorder_risk', {'part_number': part_number}, jwt)
    except Exception as exc:
        return jsonify({'ok': False, 'error': f'assess_reorder_risk failed: {exc}',
                        'steps': steps}), 502
    assess = assess_resp.get('response', {}).get('data', {})
    if not isinstance(assess, dict) or not assess.get('risk_level'):
        return jsonify({
            'ok': False,
            'error': 'authoritative reorder risk assessment missing — refuse to treat as LOW',
            'steps': steps,
        }), 502
    risk_level = str(assess.get('risk_level')).upper()
    risk_reason = assess.get('risk_reason') or ''

    session_id   = str(uuid.uuid4())
    reorder_result = None
    auto_proceed   = False

    # Pick top-ranked supplier for auto-reorder / HITL session
    chosen = supplier_options[0] if supplier_options else {}
    chosen_supplier = chosen.get('supplier_name', '') if isinstance(chosen, dict) else ''
    try:
        supplier_min = int(chosen.get('min_order_qty') or 0) if isinstance(chosen, dict) else 0
    except (TypeError, ValueError):
        supplier_min = 0
    if supplier_min and quantity < supplier_min:
        quantity = supplier_min

    if risk_level == 'LOW':
        steps.append({'type': 'thought',
                      'text': f'LOW risk — placing reorder automatically via {chosen_supplier}.'})
        steps.append({'type': 'action', 'tool': 'reorder',
                      'params': {'part_number': part_number, 'order_qty': quantity,
                                 'supplier_name': chosen_supplier}})
        try:
            reorder_result = _reorder_or_raise({
                'part_number': part_number,
                'chosen_supplier': chosen_supplier,
                'quantity': quantity,
                'user_email': user_email,
            }, jwt)
            auto_proceed   = True
        except Exception as exc:
            minimum = _minimum_order_qty(str(exc))
            if not minimum or quantity >= minimum:
                return jsonify({'ok': False, 'error': f'reorder failed: {exc}', 'steps': steps}), 502
            quantity = minimum
            try:
                reorder_result = _reorder_or_raise({
                    'part_number': part_number,
                    'chosen_supplier': chosen_supplier,
                    'quantity': quantity,
                    'user_email': user_email,
                }, jwt)
                auto_proceed = True
            except Exception as retry_exc:
                return jsonify({'ok': False, 'error': f'reorder failed: {retry_exc}', 'steps': steps}), 502
        steps.append({'type': 'observation', 'tool': 'reorder',
                      'text': 'Reorder placed successfully (automated)'})
    else:
        steps.append({'type': 'hitl',
                      'risk_level': risk_level,
                      'text': f'{risk_level} risk — human approval required before placing order.'})
        _hitl_sessions_uc4[session_id] = {
            'part_number':    part_number,
            'chosen_supplier': chosen_supplier,
            'quantity':    quantity,
            'min_order_qty': supplier_min,
            'user_email':  user_email,
            'user_groups': user_groups,
            'risk_level':  risk_level,
            'risk_reason': risk_reason,
            'status':      'pending',
            'ts':          time.time(),
        }
        _save_hitl()

    # LLM advisory AFTER assess/write (Architecture §9). Never authorizes; non-blocking.
    llm_evidence = None
    try:
        llm_evidence = _llm_react_step(
            steps,
            goal=(
                f'explain reorder of {quantity} unit(s) of {part_number} '
                f'(authoritative risk={risk_level}; OBO {user_email})'
            ),
            stage='uc4_post_assess',
        )
    except Exception as exc:
        steps.append({
            'type': 'llm_error',
            'text': f'LLM inference failed (non-blocking): {exc}',
        })
        llm_evidence = {
            'ok': False,
            'error': str(exc),
            'provider': (_INIT.get('llm') or {}).get('provider'),
            'model': (_INIT.get('llm') or {}).get('model'),
            'influence': 'none — LLM failed; gateway assess remains authoritative',
        }

    llm_hint = None
    if llm_evidence and isinstance(llm_evidence.get('text_excerpt'), str):
        excerpt = llm_evidence['text_excerpt'].upper()
        for label in ('HIGH', 'MEDIUM', 'LOW'):
            if label in excerpt:
                llm_hint = label
                break
    steps.append({
        'type': 'thought',
        'source': 'gateway_policy',
        'tool': 'assess_reorder_risk',
        'text': (
            f'Authoritative risk (gateway→mcp-db/risk_policy): {risk_reason}. '
            f'Risk level = {risk_level}. '
            f'LLM advice is non-authoritative'
            + (f' (LLM excerpt suggested {llm_hint})' if llm_hint else '')
            + '.'
        ),
        'llm_suggested_risk': llm_hint,
        'policy_overrides_llm': bool(llm_hint and llm_hint != risk_level),
    })

    return jsonify({
        'ok':              True,
        'session_id':      session_id,
        'inventory':       inv_data,
        'dependencies':    dependencies,
        'supplier_options': supplier_options,
        'risk_level':      risk_level,
        'risk_reason':     risk_reason,
        'risk_authority':  assess.get('risk_authority', 'mcp-db/risk_policy'),
        'assess':          assess,
        'auto_proceed':    auto_proceed,
        'reorder_result':  reorder_result,
        'llm':             llm_evidence,
        'steps':           steps,
    })


def _minimum_order_qty(message: str):
    """Pull the supplier minimum out of an mcp-api rejection."""
    import re
    match = re.search(r"minimum order quantity\s+(\d+)", message or "")
    return int(match.group(1)) if match else None


def _reorder_or_raise(session: dict, jwt: str) -> dict:
    rr = _gw_call('reorder', {
        'part_number':  session['part_number'],
        'supplier_name': session['chosen_supplier'],
        'order_qty':    session['quantity'],
        'requested_by': session['user_email'],
    }, jwt)
    return rr.get('response', {}).get('data', rr.get('response', rr))


@blueprint.route('/api/uc4/execute', methods=['POST'])
def uc4_execute():
    """Execute, reject, or cancel a HITL-queued reorder (initiating user only)."""
    user, err = SSOHelper.require_sso(request)
    if err:
        return err

    data       = request.get_json(silent=True) or {}
    session_id = data.get('session_id', '')
    decision   = data.get('decision', '')

    if not session_id or decision not in ('approve', 'reject', 'cancel'):
        return jsonify({'ok': False, 'error': 'session_id and decision (approve|reject|cancel) required'}), 400

    session = _hitl_sessions_uc4.get(session_id)
    if not session:
        return jsonify({'ok': False, 'error': 'session not found or already resolved'}), 404

    if session.get('status') in ('consumed', 'rejected', 'cancelled'):
        return jsonify({'ok': False, 'error': f"session already {session.get('status')}"}), 409

    if not _hitl_ttl_ok(session):
        _hitl_sessions_uc4.pop(session_id, None)
        _save_hitl()
        return jsonify({'ok': False, 'error': 'HITL session expired'}), 410

    _, bind_err = _require_initiating_user(user, session)
    if bind_err:
        return bind_err

    # Do not overwrite initiating identity with a different authenticated user.
    # Quantity may only rise to supplier MOQ — never redirect part/supplier.
    if data.get('part_number') not in (None, '', session.get('part_number')):
        return jsonify({'ok': False, 'error': 'argument tamper refused: part_number'}), 400
    if data.get('chosen_supplier') not in (None, '', session.get('chosen_supplier')):
        return jsonify({'ok': False, 'error': 'argument tamper refused: chosen_supplier'}), 400

    if decision in ('reject', 'cancel'):
        session['status'] = 'cancelled' if decision == 'cancel' else 'rejected'
        _hitl_sessions_uc4.pop(session_id, None)
        _save_hitl()
        reason = 'cancelled' if decision == 'cancel' else 'rejected'
        return jsonify({'ok': True, 'reorder_result': None, 'reason': reason})

    raised_to = None
    try:
        supplier_min = int(session.get('min_order_qty') or 0)
    except (TypeError, ValueError):
        supplier_min = 0
    # Ignore client quantity redirects except allowing MOQ raise already stored
    if supplier_min and int(session['quantity']) < supplier_min:
        session['quantity'] = supplier_min
        raised_to = supplier_min

    session['status'] = 'consumed'
    _hitl_sessions_uc4.pop(session_id, None)
    _save_hitl()

    jwt = _build_wimse_jwt(session['user_email'], session['user_groups'])
    try:
        reorder_data = _reorder_or_raise(session, jwt)
    except Exception as exc:
        minimum = _minimum_order_qty(str(exc))
        if not minimum or int(session['quantity']) >= minimum:
            return jsonify({'ok': False, 'error': str(exc), 'session_consumed': True}), 502
        session['quantity'] = minimum
        raised_to = minimum
        try:
            reorder_data = _reorder_or_raise(session, jwt)
        except Exception as retry_exc:
            return jsonify({'ok': False, 'error': str(retry_exc), 'session_consumed': True}), 502
    payload = {'ok': True, 'reorder_result': reorder_data, 'reason': 'approved'}
    if raised_to:
        payload['order_note'] = (
            f"Quantity raised to {raised_to} to meet the supplier minimum order."
        )
    return jsonify(payload)


# ── MCP Stack Log Proxy ────────────────────────────────────────────────────────

@blueprint.route('/api/mcp/logs/gateway')
def mcp_logs_gateway():
    init = _json.load(open(_os.path.join(_PROJECT_ROOT, 'init.json')))
    base = init['mcp_gateway']['base_url']
    out = {}
    for key, path in (('audit', '/audit'), ('metrics', '/metrics'), ('health', '/health')):
        try:
            resp = _requests.get(base + path, timeout=4)
            out[key] = resp.json() if resp.status_code < 400 else {'error': resp.text}
        except Exception as exc:
            out[key] = {'error': f'MCP gateway not reachable at {base}: {exc}'}
    reachable = not any(isinstance(v, dict) and 'error' in v for v in out.values())
    return jsonify({'ok': reachable, **out})


@blueprint.route('/api/mcp/logs/server')
def mcp_logs_server():
    init = _json.load(open(_os.path.join(_PROJECT_ROOT, 'init.json')))
    base = init['mcp_server']['base_url']
    try:
        health_r = _requests.get(base + '/health', timeout=4)
        health   = health_r.json() if health_r.status_code < 400 else {'error': health_r.text}
    except Exception as exc:
        health = {'error': str(exc)}
    return jsonify({'ok': True, 'health': health})


@blueprint.route('/api/mcp/logs/services')
def mcp_logs_services():
    init = _json.load(open(_os.path.join(_PROJECT_ROOT, 'init.json')))
    results = {}
    for key in ('mcp_db_service', 'mcp_api_service'):
        svc  = init[key]
        base = svc['base_url']
        label = 'DB Service' if key == 'mcp_db_service' else 'API Service'
        try:
            h = _requests.get(base + '/health', timeout=4)
            results[label] = h.json() if h.status_code < 400 else {'error': h.text}
        except Exception as exc:
            results[label] = {'error': str(exc)}
    return jsonify({'ok': True, 'services': results})


_load_hitl()
