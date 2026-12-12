"""State S3_RATE_CHECK: Rate Limiter.

Token bucket rate limiting — per agent, per trust level, per MCP server.
Configurable via state_config with hierarchical rules:
  1. Per agent override (highest priority)
  2. Per trust level
  3. Default rate

MariaDB table: mcp_s3_rate_state
  - Tracks per-agent bucket state (tokens_remaining, last_refill)
  - Persists across requests so rate limits survive FSM restarts

Uses from S2: ctx.s2_agent_id, ctx.s2_agent_wimse_uri, ctx.s2_identity_type,
              ctx.s2_trust_level
"""
import time
import logging

from .base_state import BaseState

log = logging.getLogger("fsm.s03")


class RateLimiterState(BaseState):
    """State S3_RATE_CHECK — Rate Limiter.

    Token bucket algorithm per agent. Rate limits configurable by:
      - agent_id (highest priority)
      - trust_level
      - default_rpm (fallback)

    Stores bucket state in MariaDB mcp_s3_rate_state.
    Falls back to in-memory buckets if no DB.
    """

    STATE_NAME = "S3_RATE_CHECK"
    ROLE = "Rate Limiter"

    def __init__(self, config, store=None):
        super().__init__(config, store)
        self._mem_buckets = {}  # fallback: agent_id -> {tokens, last_refill, limit}

    def execute(self, ctx, state_config):
        """Check rate limit for this agent. Reject with 429 if over limit."""
        agent_id = ctx.s2_agent_id
        if not agent_id:
            return "CONTINUE"  # no identity yet, skip

        # Resolve rate limit for this agent
        rpm = self._resolve_rate_limit(ctx, state_config)
        ctx.s3_rate_limit = rpm

        # Get or create bucket
        bucket = self._get_bucket(agent_id, rpm)

        # Refill based on elapsed time
        self._refill_bucket(bucket, rpm)

        # Check and consume
        if not self._consume_token(bucket):
            ctx.s3_rate_remaining = 0
            ctx.s3_rate_blocked = True
            ctx.error = f"Rate limited: {agent_id} ({rpm} req/min)"
            ctx.error_code = 429
            self.log.warning(f"[{ctx.request_id}] Rate limited: {agent_id} "
                             f"({rpm} rpm, trust={ctx.s2_trust_level})")
            self._save_bucket(agent_id, bucket, ctx)
            return "REJECT"

        ctx.s3_rate_remaining = int(bucket["tokens"])
        ctx.s3_rate_blocked = False

        # Persist bucket state
        self._save_bucket(agent_id, bucket, ctx)
        return "CONTINUE"

    def _resolve_rate_limit(self, ctx, state_config):
        """Resolve rate limit from config hierarchy.

        Priority: per-agent > per-trust-level > default.
        """
        # 1. Per agent override
        by_agent = state_config.get("by_agent", {})
        if ctx.s2_agent_id in by_agent:
            return by_agent[ctx.s2_agent_id]

        # 2. Per trust level
        by_trust = state_config.get("by_trust_level", {})
        if ctx.s2_trust_level in by_trust:
            return by_trust[ctx.s2_trust_level]

        # 3. Default
        return state_config.get("default_rpm", 60)

    def _get_bucket(self, agent_id, rpm):
        """Get bucket from MariaDB or memory. Create if not exists."""
        # Try MariaDB first
        bucket = self._get_bucket_from_store(agent_id)
        if bucket:
            return bucket

        # Fallback to memory
        if agent_id not in self._mem_buckets:
            self._mem_buckets[agent_id] = {
                "tokens": float(rpm),
                "last_refill": time.time(),
                "limit": rpm,
            }
        return self._mem_buckets[agent_id]

    def _get_bucket_from_store(self, agent_id):
        """Read bucket state from MariaDB mcp_s3_rate_state."""
        if not self.store or self.store == "STUB_MARIADB":
            return None
        try:
            cur = self.store.cursor()
            cur.execute(
                "SELECT tokens_remaining, last_refill, rate_limit FROM mcp_s3_rate_state "
                "WHERE agent_id = %s", (agent_id,))
            row = cur.fetchone()
            cur.close()
            if row:
                return {"tokens": row[0], "last_refill": row[1], "limit": row[2]}
        except Exception as e:
            self.log.warning(f"Rate bucket read failed: {e}")
        return None

    def _refill_bucket(self, bucket, rpm):
        """Refill tokens based on elapsed time since last refill."""
        now = time.time()
        elapsed = now - bucket["last_refill"]
        refill = elapsed * (rpm / 60.0)
        bucket["tokens"] = min(float(rpm), bucket["tokens"] + refill)
        bucket["last_refill"] = now

    def _consume_token(self, bucket):
        """Try to consume one token. Returns True if allowed, False if blocked."""
        if bucket["tokens"] < 1.0:
            return False
        bucket["tokens"] -= 1.0
        return True

    def _save_bucket(self, agent_id, bucket, ctx):
        """Persist bucket state to MariaDB mcp_s3_rate_state."""
        if not self.store or self.store == "STUB_MARIADB":
            self._mem_buckets[agent_id] = bucket
            return
        try:
            cur = self.store.cursor()
            cur.execute(
                """INSERT INTO mcp_s3_rate_state
                   (agent_id, agent_wimse_uri, identity_type, trust_level,
                    tokens_remaining, last_refill, rate_limit)
                   VALUES (%s, %s, %s, %s, %s, %s, %s)
                   ON DUPLICATE KEY UPDATE
                    tokens_remaining=%s, last_refill=%s, rate_limit=%s, updated_at=NOW()""",
                (agent_id, ctx.s2_agent_wimse_uri, ctx.s2_identity_type, ctx.s2_trust_level,
                 bucket["tokens"], bucket["last_refill"], bucket["limit"],
                 bucket["tokens"], bucket["last_refill"], bucket["limit"]))
            self.store.commit()
            cur.close()
        except Exception as e:
            self.log.warning(f"Rate bucket save failed: {e}")
            self._mem_buckets[agent_id] = bucket

    def _check_limit(self, agent_id):
        """Check current rate state for an agent (for dashboard/introspection)."""
        bucket = self._get_bucket_from_store(agent_id)
        if not bucket:
            bucket = self._mem_buckets.get(agent_id)
        return bucket
