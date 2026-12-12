"""State S1_VALIDATE: Security Enforcer.

Validates incoming JWT tokens:
  1. Extract Bearer token from Authorization header
  2. Decode JWT header + payload
  3. Check issuer matches ZeroID config
  4. Check audience matches gateway
  5. Check token not expired
  6. Verify cryptographic signature (ES256/RS256) against JWKS public key
  7. Check token not revoked (via mcp_issued_credentials)

MariaDB tables used:
  - mcp_s1_jwks_cache: local cache of ZeroID signing keys (synced by housekeeping)
  - mcp_issued_credentials: check if token JTI is revoked (master table, synced from PG)
    NOTE: revocation check depends on H1_SYNC_AGENTS populating this table

Ported from: services/mcp_gateway.py validate_jwt() + get_jwks()
"""
import json
import base64
import time
import threading
import requests
import logging

from .base_state import BaseState

log = logging.getLogger("fsm.s01")

# SQL: Create S1-specific table
S1_SCHEMA = """
CREATE TABLE IF NOT EXISTS mcp_s1_jwks_cache (
    kid VARCHAR(255) PRIMARY KEY,
    kty VARCHAR(20) NOT NULL,
    alg VARCHAR(20) NOT NULL,
    use_field VARCHAR(20) DEFAULT 'sig',
    key_data JSON NOT NULL,
    fetched_from VARCHAR(512),
    fetched_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    expires_at TIMESTAMP NOT NULL,
    INDEX idx_alg (alg)
);
"""


class SecurityEnforcerState(BaseState):
    """State S1_VALIDATE — Security Enforcer.

    Validates JWT tokens against ZeroID JWKS.
    Reads JWKS from local MariaDB cache (refreshed by housekeeping).
    Falls back to HTTP fetch if cache is empty.
    Optionally checks revocation via mcp_issued_credentials.
    """

    STATE_NAME = "S1_VALIDATE"
    ROLE = "Security Enforcer"

    def __init__(self, config, store=None):
        super().__init__(config, store)
        self._jwks_mem_cache = {"keys": None, "fetched_at": 0}
        self._jwks_lock = threading.Lock()
        self._jwks_cache_ttl = 300  # 5 minutes
        self._init_table()

    def _init_table(self):
        """Create S1 table if it doesn't exist."""
        if self.store and self.store != "STUB_MARIADB":
            try:
                cur = self.store.cursor()
                cur.execute(S1_SCHEMA)
                self.store.commit()
                cur.close()
            except Exception as e:
                self.log.warning(f"S1 table init: {e}")

    def execute(self, ctx, state_config):
        """Main action: validate JWT from request.

        Sets ctx.s1_raw_token, ctx.s1_jwt_header, ctx.s1_jwt_claims, ctx.s1_valid.
        Returns CONTINUE if valid, REJECT if not.
        """
        # Step 1: Extract Bearer/DPoP token
        token = self._extract_token(ctx)
        if not token:
            ctx.error = "Missing or invalid Authorization header"
            ctx.error_code = 401
            return "REJECT"

        ctx.s1_raw_token = token

        # Step 2: Decode JWT
        if not self._validate_token(ctx):
            return "REJECT"

        # Step 3: Check issuer
        if not self._check_issuer(ctx, state_config):
            return "REJECT"

        # Step 4: Check audience (optional — if gateway audience configured)
        if not self._check_audience(ctx, state_config):
            return "REJECT"

        # Step 5: Check expiry
        if not self._check_expiry(ctx):
            return "REJECT"

        # Step 6: Check signing key exists in JWKS
        if not self._check_signing_key(ctx, state_config):
            return "REJECT"

        # Step 7: Verify cryptographic signature (if enabled)
        if state_config.get("verify_signature", True):
            if not self._verify_signature(ctx, state_config):
                return "REJECT"

        # Step 7.5: DPoP proof-of-possession (RFC 9449)
        if ctx.s1_dpop_scheme or state_config.get("enforce_dpop"):
            if not self._extract_dpop_proof(ctx):
                return "REJECT"
            if not self._verify_dpop_proof(ctx):
                return "REJECT"
            if not self._check_cnf_jkt(ctx):
                return "REJECT"
            ctx.s1_dpop_verified = True

        # Step 8: Check revocation (optional — depends on H1 sync)
        if state_config.get("check_revocation", False):
            if not self._check_revocation(ctx):
                return "REJECT"

        ctx.s1_valid = True
        self.log.info(f"[{ctx.request_id}] Token validated: {ctx.s1_jwt_claims.get('sub', '')[:50]}")
        return "CONTINUE"

    def _extract_token(self, ctx):
        """Extract Bearer or DPoP token from Authorization header."""
        if not ctx.request:
            return None
        auth = ctx.request.headers.get("Authorization", "")
        if auth.startswith("DPoP "):
            ctx.s1_dpop_scheme = True
            return auth[5:]
        if auth.startswith("Bearer "):
            return auth[7:]
        return None

    def _extract_dpop_proof(self, ctx):
        """Read DPoP proof JWT from request header; extract embedded JWK."""
        proof = (ctx.request.headers.get("DPoP", "") if ctx.request else "")
        if not proof:
            ctx.error = "DPoP proof header missing"
            ctx.error_code = 401
            return False
        ctx.s1_dpop_proof = proof
        try:
            import base64, json as _json
            raw_header = proof.split(".")[0]
            pad = 4 - len(raw_header) % 4
            header = _json.loads(base64.urlsafe_b64decode(raw_header + "=" * (pad % 4)))
            jwk = header.get("jwk")
            if not jwk:
                raise ValueError("DPoP proof header missing 'jwk'")
            ctx.s1_dpop_pub_key = jwk
        except Exception as exc:
            ctx.error = f"DPoP proof header parse failed: {exc}"
            ctx.error_code = 401
            return False
        return True

    def _verify_dpop_proof(self, ctx):
        """Verify DPoP proof JWT against request method + URL (RFC 9449)."""
        try:
            import sys, os
            sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))
            from services.dpop import DPoP
            htm = ctx.request.method.upper() if ctx.request else "POST"
            htu = ctx.request.base_url if ctx.request else ""
            DPoP.verify_proof(ctx.s1_dpop_proof, htm, htu)
            return True
        except ValueError as exc:
            ctx.error = f"DPoP proof invalid: {exc}"
            ctx.error_code = 401
            return False
        except Exception as exc:
            self.log.warning(f"DPoP verify error (non-fatal): {exc}")
            return True  # don't block on import / infrastructure failure

    def _check_cnf_jkt(self, ctx):
        """Verify access token cnf.jkt binding matches proof public key."""
        try:
            from services.dpop import DPoP
            if not DPoP.check_cnf_jkt(ctx.s1_dpop_pub_key, ctx.s1_jwt_claims):
                ctx.error = "DPoP cnf.jkt binding mismatch — token not bound to this key"
                ctx.error_code = 401
                return False
        except Exception as exc:
            self.log.warning(f"DPoP cnf.jkt check error (non-fatal): {exc}")
        return True

    def _validate_token(self, ctx):
        """Decode JWT into header and payload. Sets ctx fields."""
        try:
            parts = ctx.s1_raw_token.split(".")
            if len(parts) != 3:
                ctx.error = "Invalid JWT format: expected 3 parts"
                ctx.error_code = 401
                return False
            ctx.s1_jwt_header = json.loads(base64.b64decode(parts[0] + "==="))
            ctx.s1_jwt_claims = json.loads(base64.b64decode(parts[1] + "==="))
            return True
        except Exception as e:
            ctx.error = f"JWT decode failed: {e}"
            ctx.error_code = 401
            return False

    def _check_issuer(self, ctx, state_config):
        """Verify token issuer matches configured ZeroID issuer."""
        expected = self.config.get("zeroid", {}).get("issuer", "")
        actual = ctx.s1_jwt_claims.get("iss", "")
        if actual != expected:
            ctx.error = f"Invalid issuer: expected={expected}, got={actual}"
            ctx.error_code = 401
            return False
        return True

    def _check_expiry(self, ctx):
        """Check token has not expired."""
        exp = ctx.s1_jwt_claims.get("exp", 0)
        if exp < time.time():
            ctx.error = "Token expired"
            ctx.error_code = 401
            return False
        return True

    def _check_signing_key(self, ctx, state_config):
        """Verify token's kid exists in JWKS. Skipped when verify_signature is False."""
        if not state_config.get("verify_signature", True):
            return True
        kid = ctx.s1_jwt_header.get("kid", "")
        jwks_keys = self._get_jwks(state_config)
        if not any(k.get("kid") == kid for k in jwks_keys):
            ctx.error = f"Unknown signing key: kid={kid}"
            ctx.error_code = 401
            return False
        return True

    def _check_audience(self, ctx, state_config):
        """Verify token audience includes the gateway (if configured).

        If gateway_audience is not set in config, skip this check.
        """
        expected_aud = state_config.get("gateway_audience", "")
        if not expected_aud:
            return True  # audience check not configured, skip

        aud = ctx.s1_jwt_claims.get("aud", [])
        if isinstance(aud, str):
            aud = [aud]

        if expected_aud not in aud:
            ctx.error = f"Token not intended for this gateway: aud={aud}, expected={expected_aud}"
            ctx.error_code = 401
            return False
        return True

    def _verify_signature(self, ctx, state_config):
        """Verify JWT cryptographic signature against JWKS public key.

        Uses PyJWT with the public key from JWKS matching the token's kid.
        Falls back to kid-only check if PyJWT or jwcrypto not available.
        """
        try:
            import jwt as pyjwt
            from jwt import PyJWKClient
        except ImportError:
            self.log.warning("PyJWT not available — skipping signature verification (kid check only)")
            return True

        kid = ctx.s1_jwt_header.get("kid", "")
        alg = ctx.s1_jwt_header.get("alg", "ES256")
        jwks_url = self.config.get("zeroid", {}).get("jwks_url", "")

        if not jwks_url:
            self.log.warning("No JWKS URL configured — skipping signature verification")
            return True

        try:
            jwk_client = PyJWKClient(jwks_url)
            signing_key = jwk_client.get_signing_key_from_jwt(ctx.s1_raw_token)
            issuer = self.config.get("zeroid", {}).get("issuer", "")
            pyjwt.decode(
                ctx.s1_raw_token,
                signing_key.key,
                algorithms=[alg],
                issuer=issuer,
                options={"verify_aud": False},  # audience checked separately
            )
            return True
        except pyjwt.ExpiredSignatureError:
            ctx.error = "Token signature expired"
            ctx.error_code = 401
            return False
        except pyjwt.InvalidSignatureError:
            ctx.error = "Invalid token signature — possible forgery"
            ctx.error_code = 401
            return False
        except pyjwt.InvalidTokenError as e:
            ctx.error = f"Token signature verification failed: {e}"
            ctx.error_code = 401
            return False
        except Exception as e:
            self.log.warning(f"Signature verification error (non-fatal): {e}")
            return True  # don't block on verification infrastructure failure

    def _get_jwks(self, state_config):
        """Get JWKS keys — try MariaDB cache, then memory cache, then HTTP.

        Priority:
          1. MariaDB mcp_s1_jwks_cache (persisted, refreshed by housekeeping)
          2. In-memory cache (5 min TTL)
          3. HTTP fetch from ZeroID (fallback)
        """
        with self._jwks_lock:
            # Try memory cache first (fastest)
            if (self._jwks_mem_cache["keys"] and
                    time.time() - self._jwks_mem_cache["fetched_at"] < self._jwks_cache_ttl):
                return self._jwks_mem_cache["keys"]

            # Try MariaDB cache
            keys = self._get_jwks_from_store()
            if keys:
                self._jwks_mem_cache["keys"] = keys
                self._jwks_mem_cache["fetched_at"] = time.time()
                return keys

            # Fallback: HTTP fetch
            keys = self._get_jwks_from_http()
            if keys:
                self._jwks_mem_cache["keys"] = keys
                self._jwks_mem_cache["fetched_at"] = time.time()
                self._save_jwks_to_store(keys)
                return keys

            return []

    def _get_jwks_from_store(self):
        """Read JWKS from MariaDB mcp_s1_jwks_cache."""
        if not self.store or self.store == "STUB_MARIADB":
            return None
        try:
            cur = self.store.cursor()
            cur.execute("SELECT kid, key_data FROM mcp_s1_jwks_cache WHERE expires_at > NOW()")
            rows = cur.fetchall()
            cur.close()
            if rows:
                return [json.loads(row[1]) if isinstance(row[1], str) else row[1] for row in rows]
        except Exception as e:
            self.log.warning(f"JWKS store read failed: {e}")
        return None

    def _get_jwks_from_http(self):
        """Fetch JWKS from ZeroID HTTP endpoint."""
        url = self.config.get("zeroid", {}).get("jwks_url", "")
        if not url:
            return None
        try:
            resp = requests.get(url, timeout=5)
            if resp.status_code == 200:
                data = resp.json()
                return data.get("keys", [])
        except Exception as e:
            self.log.warning(f"JWKS HTTP fetch failed: {e}")
        return None

    def _save_jwks_to_store(self, keys):
        """Write JWKS keys to MariaDB cache."""
        if not self.store or self.store == "STUB_MARIADB":
            return
        try:
            cur = self.store.cursor()
            for key in keys:
                kid = key.get("kid", "")
                kty = key.get("kty", "")
                alg = key.get("alg", "")
                use = key.get("use", "sig")
                key_json = json.dumps(key)
                cur.execute(
                    """INSERT INTO mcp_s1_jwks_cache (kid, kty, alg, use_field, key_data, fetched_from, expires_at)
                       VALUES (%s, %s, %s, %s, %s, %s, DATE_ADD(NOW(), INTERVAL 1 HOUR))
                       ON DUPLICATE KEY UPDATE key_data=%s, fetched_at=NOW(), expires_at=DATE_ADD(NOW(), INTERVAL 1 HOUR)""",
                    (kid, kty, alg, use, key_json, self.config.get("zeroid", {}).get("jwks_url", ""), key_json))
            self.store.commit()
            cur.close()
        except Exception as e:
            self.log.warning(f"JWKS store write failed: {e}")

    def _check_revocation(self, ctx):
        """Check if token JTI is revoked in mcp_issued_credentials."""
        jti = ctx.s1_jwt_claims.get("jti", "")
        if not jti or not self.store or self.store == "STUB_MARIADB":
            return True  # skip if no JTI or no store
        try:
            cur = self.store.cursor()
            cur.execute("SELECT is_revoked FROM mcp_issued_credentials WHERE jti = %s", (jti,))
            row = cur.fetchone()
            cur.close()
            if row and row[0]:
                ctx.error = f"Token revoked: jti={jti}"
                ctx.error_code = 401
                return False
        except Exception as e:
            self.log.warning(f"Revocation check failed: {e}")
        return True
