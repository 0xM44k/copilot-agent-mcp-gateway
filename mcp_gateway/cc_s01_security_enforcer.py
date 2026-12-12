"""CC override: S1_VALIDATE — SPIFFE/WIMSE token validation.

Inherits from ZeroID SecurityEnforcerState. Validates:
  - Token is present in Authorization header
  - RS256 signature verified against the registered agent public key
  - JWT 'sub' is a SPIFFE URI within the trust domain defined in init.json
  - Issuer is present and in the configured allow-list
  - Audience matches gateway_audience when configured
  - If 'act' claim is present (OBO delegation), user groups authorize the tool
  - Expiry via PyJWT decode

All agent identities, cert paths, and trust domain are loaded from init.json
at the project root — no hardcoded values in this file.
"""

import json as _json
import logging
import jwt as _jwt
from cryptography.x509 import load_pem_x509_certificate
from mcp_gateway.modules.s01_security_enforcer import SecurityEnforcerState
import os as _os

log = logging.getLogger("cc.s01")

# ── Load config from init.json ─────────────────────────────────────────────────

_PROJECT_ROOT = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
_INIT_PATH    = _os.path.join(_PROJECT_ROOT, "init.json")
_GW_CFG_PATH  = _os.path.join(_PROJECT_ROOT, "mcp_gateway", "cc_gateway_config.json")

with open(_INIT_PATH) as _fj:
    _INIT = _json.load(_fj)

with open(_GW_CFG_PATH) as _fg:
    _GW_CFG = _json.load(_fg)

_TRUST_DOMAIN  = _INIT["trust_domain"]
_SPIFFE_PREFIX = f"spiffe://{_TRUST_DOMAIN}/"

_ALLOWED_AGENTS = {
    cfg["spiffe_uri"]
    for cfg in _INIT["agents"].values()
}

_AGENT_CERTS = {
    cfg["spiffe_uri"]: _os.path.join(_PROJECT_ROOT, cfg["cert"])
    for cfg in _INIT["agents"].values()
}

# Agent-minted WIMSE tokens use the PoC STS issuer; Keycloak issuer remains for OIDC.
_AGENT_STS_ISSUER = f"spiffe://{_TRUST_DOMAIN}/cloudconnector-poc/sts"
_ALLOWED_ISSUERS = {
    _AGENT_STS_ISSUER,
    (_INIT.get("keycloak") or {}).get("issuer", ""),
    (_GW_CFG.get("zeroid") or {}).get("issuer", ""),
    "https://zeroid-sts.yellowholeorg.com",
}
_ALLOWED_ISSUERS = {i for i in _ALLOWED_ISSUERS if i}

_GATEWAY_AUDIENCE = (
    (_GW_CFG.get("gateway") or {}).get("audience")
    or next(
        (
            s.get("gateway_audience")
            for s in (_GW_CFG.get("request_states") or [])
            if s.get("name") == "S1_VALIDATE"
        ),
        "",
    )
    or "mcp-gateway"
)

# Tool → required OBO group aliases (any one match authorizes).
# Accepts PoC cc-* groups, service short names, and AD SVC_*_Users names.
_TOOL_GROUP_ALIASES = {
    "get_part": {"cc-api", "API", "SVC_API_Users"},
    "change_supplier": {"cc-api", "API", "SVC_API_Users"},
    "get_supplier_options": {"cc-api", "API", "SVC_API_Users"},
    "reorder": {"cc-api", "API", "SVC_API_Users"},
    "get_qualified_suppliers": {"cc-db", "DB", "SVC_DB_Users"},
    "get_where_used": {"cc-db", "DB", "SVC_DB_Users"},
    "assess_supplier_change_risk": {"cc-db", "DB", "SVC_DB_Users"},
    "get_inventory": {"cc-db", "DB", "SVC_DB_Users"},
    "get_dependencies": {"cc-db", "DB", "SVC_DB_Users"},
    "assess_reorder_risk": {"cc-db", "DB", "SVC_DB_Users"},
}

_AUTONOMOUS_AGENTS = {
    (_INIT.get("agents") or {}).get("cc-autonomous-agent", {}).get("spiffe_uri", ""),
}
_AUTONOMOUS_AGENTS = {a for a in _AUTONOMOUS_AGENTS if a}

# ── Load public keys from agent certs ─────────────────────────────────────────

_PUBLIC_KEYS: dict = {}
for _spiffe, _cert_path in _AGENT_CERTS.items():
    try:
        with open(_cert_path, "rb") as _f:
            _cert = load_pem_x509_certificate(_f.read())
            _PUBLIC_KEYS[_spiffe] = _cert.public_key()
        log.info("S1: loaded public key for %s", _spiffe)
    except Exception as exc:
        log.warning("S1: could not load key for %s: %s", _spiffe, exc)

# Live STS signing key (tokens issued by zeroid_sts use iss=STS and STS signature)
_STS_PUBLIC_KEY = None
_STS_CERT = (_INIT.get("zeroid_sts") or {}).get("cert") or "SaaSAppW/certs/zeroid_sts.cert.pem"
try:
    with open(_os.path.join(_PROJECT_ROOT, _STS_CERT), "rb") as _sf:
        _STS_PUBLIC_KEY = load_pem_x509_certificate(_sf.read()).public_key()
    log.info("S1: loaded ZeroID STS public key from %s", _STS_CERT)
except Exception as exc:
    log.warning("S1: STS public key not loaded (%s) — agent-key verify only", exc)


class CcSecurityEnforcerState(SecurityEnforcerState):
    STATE_NAME = "S1_VALIDATE"
    ROLE = "CC Security Enforcer (SPIFFE/WIMSE)"

    def execute(self, ctx, state_config):
        # Extract raw token
        auth = ""
        if ctx.request:
            auth = ctx.request.headers.get("Authorization", "")
        ctx.s1_raw_token = auth.removeprefix("Bearer ").strip()

        if not ctx.s1_raw_token:
            ctx.s1_valid   = False
            ctx.error      = "missing Authorization Bearer token"
            ctx.error_code = 401
            log.warning("S1: REJECT — no token")
            return "REJECT"

        # Peek at sub without verifying signature — needed to select the right public key
        try:
            unverified = _jwt.decode(
                ctx.s1_raw_token,
                options={"verify_signature": False},
            )
        except Exception:
            ctx.s1_valid   = False
            ctx.error      = "malformed JWT"
            ctx.error_code = 401
            log.warning("S1: REJECT — malformed JWT")
            return "REJECT"

        sub = unverified.get("sub", "")

        # Structural: sub must be a SPIFFE URI in our trust domain
        if not sub.startswith(_SPIFFE_PREFIX):
            ctx.s1_valid   = False
            ctx.error      = f"invalid SPIFFE sub claim: {sub!r}"
            ctx.error_code = 403
            log.warning("S1: REJECT — bad SPIFFE URI: %s", sub)
            return "REJECT"

        # Known agent allowlist check
        if sub not in _ALLOWED_AGENTS:
            ctx.s1_valid   = False
            ctx.error      = f"agent not registered: {sub}"
            ctx.error_code = 403
            log.warning("S1: REJECT — unregistered agent: %s", sub)
            return "REJECT"

        # Issuer must be present and allow-listed (blocks forged/evil iss)
        actual_iss = unverified.get("iss", "")
        if not actual_iss:
            ctx.s1_valid   = False
            ctx.error      = "missing issuer claim"
            ctx.error_code = 401
            log.warning("S1: REJECT — missing iss for %s", sub)
            return "REJECT"
        if actual_iss not in _ALLOWED_ISSUERS:
            ctx.s1_valid   = False
            ctx.error      = f"Invalid issuer: expected one of {sorted(_ALLOWED_ISSUERS)}, got={actual_iss}"
            ctx.error_code = 401
            log.warning("S1: REJECT — bad issuer %s", actual_iss)
            return "REJECT"

        # Audience must include gateway audience
        expected_aud = state_config.get("gateway_audience") or _GATEWAY_AUDIENCE
        if expected_aud:
            aud = unverified.get("aud", [])
            if isinstance(aud, str):
                aud = [aud]
            if expected_aud not in aud:
                ctx.s1_valid   = False
                ctx.error      = f"Token not intended for this gateway: aud={aud}, expected={expected_aud}"
                ctx.error_code = 401
                log.warning("S1: REJECT — bad audience %s", aud)
                return "REJECT"

        # RS256: prefer STS key for STS issuer; fall back to agent key (legacy self-mint)
        agent_key = _PUBLIC_KEYS.get(sub)
        keys_to_try = []
        if actual_iss == _AGENT_STS_ISSUER and _STS_PUBLIC_KEY is not None:
            keys_to_try.append(("sts", _STS_PUBLIC_KEY))
        if agent_key is not None:
            keys_to_try.append(("agent", agent_key))
        if not keys_to_try:
            ctx.s1_valid   = False
            ctx.error      = f"no public key registered for agent/STS: {sub}"
            ctx.error_code = 403
            log.warning("S1: REJECT — no public key for: %s", sub)
            return "REJECT"

        claims = None
        last_exc = None
        for _src, pub_key in keys_to_try:
            try:
                claims = _jwt.decode(
                    ctx.s1_raw_token,
                    pub_key,
                    algorithms=["RS256"],
                    options={"verify_aud": False},  # audience checked above
                )
                break
            except _jwt.ExpiredSignatureError:
                ctx.s1_valid   = False
                ctx.error      = "token expired"
                ctx.error_code = 401
                log.warning("S1: REJECT — expired token for: %s", sub)
                return "REJECT"
            except _jwt.InvalidTokenError as exc:
                last_exc = exc
                continue
        if claims is None:
            ctx.s1_valid   = False
            ctx.error      = f"invalid token: {last_exc}"
            ctx.error_code = 401
            log.warning("S1: REJECT — invalid token for %s: %s", sub, last_exc)
            return "REJECT"

        ctx.s1_jwt_claims = claims

        # OBO delegation + group→tool authorization
        act = claims.get("act", {})
        obo_user = ""
        groups = []
        if act:
            obo_user = act.get("sub", "")
            groups = act.get("groups", []) or []
            if not isinstance(groups, list):
                groups = [groups]
            log.info("S1: OBO delegation  agent=%s  user=%s  groups=%s", sub, obo_user, groups)
            if not self._authorize_tool_groups(ctx.tool_name, groups):
                ctx.s1_valid = False
                ctx.error = (
                    f"unauthorized tool '{ctx.tool_name}' for groups={groups}"
                )
                ctx.error_code = 403
                log.warning("S1: REJECT — group attenuation failed tool=%s groups=%s", ctx.tool_name, groups)
                return "REJECT"
        else:
            # Autonomous agents may call without act; OBO agents must carry act for tool calls
            if sub not in _AUTONOMOUS_AGENTS:
                ctx.s1_valid = False
                ctx.error = "invalid delegation: OBO act claim required for this agent"
                ctx.error_code = 403
                log.warning("S1: REJECT — missing act for non-autonomous agent %s", sub)
                return "REJECT"
            log.info("S1: autonomous call  agent=%s", sub)

        ctx.s1_valid = True
        log.debug("S1: CONTINUE  sub=%s  obo_user=%s tool=%s", sub, obo_user, ctx.tool_name)
        return "CONTINUE"

    @staticmethod
    def _authorize_tool_groups(tool_name: str, groups: list) -> bool:
        if not tool_name:
            return True
        required = _TOOL_GROUP_ALIASES.get(tool_name)
        if not required:
            # Unknown tools are rejected later by routing; do not open a group bypass here.
            return False
        group_set = {str(g) for g in groups}
        return bool(group_set & required)
