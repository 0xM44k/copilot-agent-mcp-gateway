"""State S2_IDENTIFY: Identity Broker.

Extracts agent identity from S1's validated JWT claims:
  1. Extract WIMSE URI (sub claim) — globally unique agent identity
  2. Extract external_id, identity_type, sub_type, trust_level
  3. Extract delegation chain (act claim, delegation_depth)
  4. Verify agent exists in MariaDB mcp_identities (synced from PG)
  5. Record invocation in mcp_s2_invocation_chains

MariaDB tables used:
  - mcp_identities: verify agent is registered (master, synced from PG by H1)
  - mcp_s2_invocation_chains: write delegation chain record per request

Ported from: services/mcp_gateway.py lines 181-190 (identity extraction)
"""
import json
import logging

from .base_state import BaseState

log = logging.getLogger("fsm.s02")


class IdentityBrokerState(BaseState):
    """State S2_IDENTIFY — Identity Broker.

    Reads JWT claims from ctx.s1_jwt_claims (set by S1).
    Sets ctx.s2_* fields used by all subsequent states.
    """

    STATE_NAME = "S2_IDENTIFY"
    ROLE = "Identity Broker"

    def execute(self, ctx, state_config):
        """Extract agent identity from JWT and verify in store.

        Sets: s2_agent_id, s2_agent_sub, s2_identity_type, s2_sub_type,
              s2_trust_level, s2_delegation_depth, s2_act_chain.
        """
        claims = ctx.s1_jwt_claims
        if not claims:
            ctx.error = "No JWT claims — S1 must run first"
            ctx.error_code = 500
            return "REJECT"

        # Step 1: Extract WIMSE URI
        if not self._extract_wimse_uri(ctx):
            return "REJECT"

        # Step 2: Extract identity classification
        self._extract_identity_type(ctx)
        self._extract_trust_level(ctx)

        # Step 3: Extract scopes
        self._extract_scopes(ctx)

        # Step 4: Extract delegation chain
        self._extract_delegation_chain(ctx)

        # Step 5: Extract agent metadata (framework, version, publisher)
        self._extract_agent_metadata(ctx)

        # Step 6: Verify agent exists in store and cross-check trust level
        if state_config.get("verify_in_store", False):
            if not self._verify_agent_in_store(ctx):
                return "REJECT"

        # Step 7: Record invocation chain
        if state_config.get("record_invocation", True):
            self._record_invocation(ctx)

        self.log.info(
            f"[{ctx.request_id}] Identity: {ctx.s2_agent_id} "
            f"({ctx.s2_identity_type}/{ctx.s2_sub_type}) "
            f"trust={ctx.s2_trust_level} depth={ctx.s2_delegation_depth}")
        return "CONTINUE"

    def _extract_wimse_uri(self, ctx):
        """Extract WIMSE URI from JWT sub claim. Set agent_id from external_id or sub."""
        claims = ctx.s1_jwt_claims
        ctx.s2_agent_sub = claims.get("sub", "")
        ctx.s2_agent_wimse_uri = ctx.s2_agent_sub  # alias

        if not ctx.s2_agent_sub:
            ctx.error = "JWT missing sub claim — no agent identity"
            ctx.error_code = 401
            return False

        # agent_id: prefer external_id (human-readable), fall back to sub
        ctx.s2_agent_id = claims.get("external_id",
                            claims.get("client_id",
                            claims.get("azp", ctx.s2_agent_sub)))

        if not ctx.s2_agent_sub.startswith("spiffe://"):
            self.log.warning(f"[{ctx.request_id}] sub is not a WIMSE URI: {ctx.s2_agent_sub[:50]}")
            # Don't reject — Keycloak tokens have UUID sub, not WIMSE

        return True

    def _extract_identity_type(self, ctx):
        """Extract identity_type and sub_type from JWT claims."""
        claims = ctx.s1_jwt_claims
        ctx.s2_identity_type = claims.get("identity_type", "unknown")
        ctx.s2_sub_type = claims.get("sub_type", "")

    def _extract_trust_level(self, ctx):
        """Extract trust_level from JWT claims."""
        claims = ctx.s1_jwt_claims
        ctx.s2_trust_level = claims.get("trust_level", "unverified")

    def _extract_scopes(self, ctx):
        """Extract scopes from JWT claims. Used by S3, S4, S7, S8."""
        claims = ctx.s1_jwt_claims
        scopes = claims.get("scopes", claims.get("scope", []))
        if isinstance(scopes, str):
            scopes = scopes.split()
        ctx.s2_scopes = scopes

    def _extract_agent_metadata(self, ctx):
        """Extract framework, version, publisher from JWT. Used by S10, S12."""
        claims = ctx.s1_jwt_claims
        ctx.s2_framework = claims.get("framework", "")
        ctx.s2_version = claims.get("version", "")
        ctx.s2_publisher = claims.get("publisher", "")

    def _extract_delegation_chain(self, ctx):
        """Extract delegation depth and act chain from JWT claims."""
        claims = ctx.s1_jwt_claims
        ctx.s2_delegation_depth = claims.get("delegation_depth", 0)

        act = claims.get("act", {})
        if act and isinstance(act, dict):
            act_sub = act.get("sub", "")
            if act_sub:
                ctx.s2_act_chain.append(act_sub)

    def _verify_agent_in_store(self, ctx):
        """Verify agent exists in MariaDB mcp_identities table.

        Returns True if found and active, False if not found or suspended.
        Skips if no store connection.
        """
        if not ctx.store or ctx.store == "STUB_MARIADB":
            return True

        try:
            cur = ctx.store.cursor()
            cur.execute(
                "SELECT status, trust_level FROM mcp_identities WHERE external_id = %s AND status = 'active'",
                (ctx.s2_agent_id,))
            row = cur.fetchone()
            cur.close()

            if not row:
                ctx.error = f"Agent not found or inactive in store: {ctx.s2_agent_id}"
                ctx.error_code = 403
                return False

            # Cross-check trust level: store is source of truth over JWT
            store_trust = row[1]
            if store_trust != ctx.s2_trust_level:
                self.log.warning(
                    f"[{ctx.request_id}] Trust level mismatch: JWT={ctx.s2_trust_level}, "
                    f"store={store_trust} — using store value (possible stale token)")
                ctx.s2_trust_level = store_trust
            ctx.s2_trust_verified = True

            return True
        except Exception as e:
            self.log.warning(f"[{ctx.request_id}] Store verify failed: {e}")
            return True  # don't block on store failure

    def _record_invocation(self, ctx):
        """Write invocation record to mcp_s2_invocation_chains.

        Records: who called, what tool, delegation chain, scope.
        """
        if not ctx.store or ctx.store == "STUB_MARIADB":
            return

        try:
            cur = ctx.store.cursor()
            cur.execute(
                """INSERT INTO mcp_s2_invocation_chains
                   (request_id, agent_id, agent_wimse_uri, identity_type, trust_level,
                    delegation_depth, act_sub, tool_name, server_id, scope_requested)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                (ctx.request_id, ctx.s2_agent_id, ctx.s2_agent_sub,
                 ctx.s2_identity_type, ctx.s2_trust_level,
                 ctx.s2_delegation_depth,
                 ctx.s2_act_chain[0] if ctx.s2_act_chain else None,
                 ctx.tool_name, None, None))
            ctx.store.commit()
            cur.close()
        except Exception as e:
            self.log.warning(f"[{ctx.request_id}] Invocation record failed: {e}")
