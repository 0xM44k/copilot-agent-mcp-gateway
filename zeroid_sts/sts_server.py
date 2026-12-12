#!/usr/bin/env python3
"""Minimal live ZeroID STS for the CloudConnector PoC.

Issues RS256 WIMSE/OBO tokens signed by the STS key (iss =
spiffe://<trust>/cloudconnector-poc/sts). Agents authenticate with a short
client assertion signed by their registered agent key (sub = agent SPIFFE).

This is a lab STS process — not the production ZeroID appliance — but it is a
separate live token service (no local self-mint in SaaSAppW).
"""

from __future__ import annotations

import json
import logging
import os
import time
from pathlib import Path

import jwt
from cryptography.hazmat.primitives.serialization import load_pem_private_key
from cryptography.x509 import load_pem_x509_certificate
from flask import Flask, jsonify, request

ROOT = Path(__file__).resolve().parents[1]
INIT = json.loads((ROOT / "init.json").read_text())
STS_CFG = INIT.get("zeroid_sts") or {}
HOST = STS_CFG.get("host", "127.0.0.1")
PORT = int(STS_CFG.get("port", 8693))
TRUST = INIT.get("trust_domain", "yellowholeorg.com")
ISSUER = STS_CFG.get("issuer") or f"spiffe://{TRUST}/cloudconnector-poc/sts"
AUDIENCE = STS_CFG.get("audience", "mcp-gateway")
TTL = int(STS_CFG.get("token_ttl_seconds", 300))

KEY_PATH = ROOT / (STS_CFG.get("key") or "SaaSAppW/certs/zeroid_sts.key.pem")
CERT_PATH = ROOT / (STS_CFG.get("cert") or "SaaSAppW/certs/zeroid_sts.cert.pem")

_AGENT_KEYS = {}
for name, cfg in (INIT.get("agents") or {}).items():
    cert_path = ROOT / cfg["cert"]
    try:
        cert = load_pem_x509_certificate(cert_path.read_bytes())
        _AGENT_KEYS[cfg["spiffe_uri"]] = cert.public_key()
    except Exception as exc:
        logging.warning("STS: cannot load agent %s: %s", name, exc)

_STS_KEY = load_pem_private_key(KEY_PATH.read_bytes(), password=None)

app = Flask(__name__)
log = logging.getLogger("zeroid_sts")
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")


@app.get("/health")
def health():
    return jsonify({
        "status": "ok",
        "service": "zeroid-sts",
        "issuer": ISSUER,
        "port": PORT,
        "agents_loaded": len(_AGENT_KEYS),
    })


@app.post("/token")
def token():
    """Exchange agent client_assertion (+ OBO act) for an STS-signed access token."""
    body = request.get_json(silent=True) or {}
    assertion = body.get("client_assertion") or body.get("assertion") or ""
    if not assertion:
        return jsonify({"error": "client_assertion required"}), 400

    try:
        peek = jwt.decode(assertion, options={"verify_signature": False})
    except Exception:
        return jsonify({"error": "malformed client_assertion"}), 400

    agent_sub = peek.get("sub", "")
    pub = _AGENT_KEYS.get(agent_sub)
    if pub is None:
        return jsonify({"error": f"unknown agent: {agent_sub}"}), 403

    try:
        agent_claims = jwt.decode(
            assertion,
            pub,
            algorithms=["RS256"],
            options={"verify_aud": False},
        )
    except jwt.ExpiredSignatureError:
        return jsonify({"error": "client_assertion expired"}), 401
    except jwt.InvalidTokenError as exc:
        return jsonify({"error": f"invalid client_assertion: {exc}"}), 401

    act = body.get("act") or agent_claims.get("act") or {}
    if not isinstance(act, dict) or not act.get("sub"):
        return jsonify({"error": "act.sub (OBO user) required"}), 400

    now = int(time.time())
    correlation_id = os.urandom(6).hex()
    access_claims = {
        "sub": agent_sub,
        "iss": ISSUER,
        "aud": body.get("audience") or AUDIENCE,
        "trust_level": "first_party",
        "act": {
            "sub": act.get("sub"),
            "groups": act.get("groups") or [],
        },
        "iat": now,
        "exp": now + TTL,
        "jti": correlation_id,
        "sts": "zeroid-sts-poc",
    }
    token = jwt.encode(access_claims, _STS_KEY, algorithm="RS256")
    log.info("issued token jti=%s sub=%s act=%s", correlation_id, agent_sub, act.get("sub"))
    return jsonify({
        "access_token": token,
        "token_type": "Bearer",
        "expires_in": TTL,
        "issuer": ISSUER,
        "correlation_id": correlation_id,
    })


def main():
    app.run(host=HOST, port=PORT, threaded=True)


if __name__ == "__main__":
    main()
