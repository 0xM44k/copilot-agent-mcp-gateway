"""State S8_EXCHANGE: Token Exchange.

Exchanges agent JWT for a gateway JWT via ZeroID token exchange (RFC 8693).
Caches exchanged tokens in MariaDB mcp_s8_token_cache to avoid redundant exchanges.
Falls back to api_key grant if exchange fails.
"""
import json, base64, hashlib, time, logging, requests as _req
from .base_state import BaseState
log = logging.getLogger("fsm.s08")

class TokenExchangeState(BaseState):
    STATE_NAME = "S8_EXCHANGE"
    ROLE = "Token Exchange"

    def execute(self, ctx, state_config):
        if not state_config.get("scope_attenuation", True):
            ctx.s8_exchanged_token = ctx.s1_raw_token
            ctx.s8_token_type = "passthrough"
            return "CONTINUE"
        gw_key = self.config.get("gateway", {}).get("api_key", "")
        if not gw_key:
            ctx.s8_exchanged_token = ctx.s1_raw_token
            ctx.s8_token_type = "passthrough"
            return "CONTINUE"

        # Check cache first
        cache_key = self._cache_key(ctx.s2_agent_id, ctx.s7_server_id)
        cached = self._read_cache(cache_key)
        if cached:
            ctx.s8_exchanged_token = cached
            ctx.s8_token_type = "cached"
            return "CONTINUE"

        # Exchange with ZeroID
        token = self._exchange_with_zeroid(ctx, gw_key, state_config)
        ctx.s8_exchanged_token = token
        ctx.s8_token_type = "exchanged" if ctx.s8_scope_attenuated else "fallback"

        # Cache the token
        if token:
            self._write_cache(cache_key, ctx, token)

        return "CONTINUE"

    def _cache_key(self, agent_id, server_id):
        return hashlib.md5(f"{agent_id}:{server_id}".encode()).hexdigest()[:16]

    def _read_cache(self, cache_key):
        """Read cached token from MariaDB if not expired."""
        if not self.store or self.store == "STUB_MARIADB":
            return None
        try:
            cur = self.store.cursor()
            cur.execute("SELECT token FROM mcp_s8_token_cache WHERE cache_key=%s AND expires_at > %s",
                        (cache_key, time.time()))
            row = cur.fetchone()
            cur.close()
            if row:
                return row[0]
        except Exception as e:
            self.log.warning(f"Cache read failed: {e}")
        return None

    def _write_cache(self, cache_key, ctx, token):
        """Write exchanged token to MariaDB mcp_s8_token_cache."""
        if not self.store or self.store == "STUB_MARIADB":
            return
        try:
            # Decode token to get expiry
            payload = json.loads(base64.b64decode(token.split(".")[1] + "==="))
            expires_at = payload.get("exp", time.time() + 3600)

            cur = self.store.cursor()
            cur.execute("""INSERT INTO mcp_s8_token_cache
                (cache_key, agent_id, agent_wimse_uri, identity_type, trust_level,
                 server_id, token, token_type, scope_requested,
                 scope_attenuated, delegation_depth, expires_at)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                ON DUPLICATE KEY UPDATE token=%s, expires_at=%s, scope_attenuated=%s,
                delegation_depth=%s, created_at=CURRENT_TIMESTAMP""",
                (cache_key, ctx.s2_agent_id, ctx.s2_agent_wimse_uri,
                 ctx.s2_identity_type, ctx.s2_trust_level,
                 ctx.s7_server_id, token, ctx.s8_token_type,
                 ctx.s7_requested_scope or "tools:read",
                 1 if ctx.s8_scope_attenuated else 0,
                 ctx.s8_exchanged_depth if hasattr(ctx, 's8_exchanged_depth') else 0,
                 expires_at,
                 token, expires_at,
                 1 if ctx.s8_scope_attenuated else 0,
                 ctx.s8_exchanged_depth if hasattr(ctx, 's8_exchanged_depth') else 0))
            self.store.commit()
            cur.close()
        except Exception as e:
            self.log.warning(f"Cache write failed: {e}")

    def _exchange_with_zeroid(self, ctx, gw_key, state_config):
        scope = ctx.s7_requested_scope or "tools:read"
        zeroid = self.config.get("zeroid", {})
        try:
            r = _req.post(zeroid.get("token_url", ""),
                headers={"Content-Type": "application/json"},
                json={"grant_type": "urn:ietf:params:oauth:grant-type:token-exchange",
                      "subject_token": ctx.s1_raw_token,
                      "subject_token_type": "urn:ietf:params:oauth:token-type:access_token",
                      "actor_token": gw_key, "scope": scope}, timeout=5)
            if r.status_code == 200 and "access_token" in r.json():
                token = r.json()["access_token"]
                ctx.s8_scope_attenuated = True
                payload = json.loads(base64.b64decode(token.split(".")[1] + "==="))
                ctx.s8_exchanged_depth = payload.get("delegation_depth", 0)
                return token
        except Exception as e:
            self.log.warning(f"[{ctx.request_id}] Exchange failed: {e}")
        return self._get_gateway_token(gw_key)

    def _get_gateway_token(self, api_key):
        zeroid = self.config.get("zeroid", {})
        try:
            r = _req.post(zeroid.get("token_url", ""),
                headers={"Content-Type": "application/json"},
                json={"grant_type": "api_key", "api_key": api_key, "scope": "tools:read tools:write tools:execute"}, timeout=5)
            return r.json().get("access_token", "")
        except Exception:
            return ""
