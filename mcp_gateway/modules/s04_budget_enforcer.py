"""State S4_BUDGET_CHECK: Budget Enforcer.

Per-agent token spending caps with model auto-downgrade.
Configurable via state_config:
  - max_tokens_per_agent: total token budget (default)
  - downgrade_threshold: % at which to downgrade model (e.g. 0.8)
  - downgrade_model: model to switch to near limit
  - by_trust_level: different budgets per trust level
  - by_agent: per-agent budget overrides
  - reset_interval_hours: auto-reset budget (0 = never)

MariaDB table: mcp_s4_budget_state
  - Per agent: tokens_used, cost_usd, requests, budget_max, model_downgrades

Uses from S2: ctx.s2_agent_id, ctx.s2_agent_wimse_uri, ctx.s2_identity_type,
              ctx.s2_trust_level
"""
import time
import logging

from .base_state import BaseState

log = logging.getLogger("fsm.s04")


class BudgetEnforcerState(BaseState):
    """State S4_BUDGET_CHECK — Budget Enforcer.

    Checks agent token budget before allowing request.
    Auto-downgrades LLM model when approaching budget limit.
    Budget resets on configurable interval.
    """

    STATE_NAME = "S4_BUDGET_CHECK"
    ROLE = "Budget Enforcer"

    def __init__(self, config, store=None):
        super().__init__(config, store)
        self._mem_usage = {}

    def execute(self, ctx, state_config):
        """Check budget for this agent. Reject with 402 if exceeded."""
        agent_id = ctx.s2_agent_id
        if not agent_id:
            return "CONTINUE"

        budget_max = self._resolve_budget(ctx, state_config)
        ctx.s4_budget_max = budget_max

        usage = self._get_usage(agent_id, budget_max)

        # Check reset interval
        reset_hours = state_config.get("reset_interval_hours", 0)
        if reset_hours > 0:
            self._check_reset(agent_id, usage, reset_hours)

        ctx.s4_budget_used = usage["tokens_used"]
        ctx.s4_budget_remaining = max(0, budget_max - usage["tokens_used"])

        # Over budget
        if usage["tokens_used"] >= budget_max:
            ctx.error = f"Budget exceeded: {agent_id} used {usage['tokens_used']}/{budget_max} tokens"
            ctx.error_code = 402
            ctx.s4_budget_remaining = 0
            self.log.warning(f"[{ctx.request_id}] Budget exceeded: {agent_id}")
            return "REJECT"

        # Near budget — auto-downgrade
        if self._should_downgrade_model(ctx, usage, budget_max, state_config):
            ctx.s4_model_downgraded = True
            ctx.s4_model_original = state_config.get("default_model", "sonnet")
            ctx.s4_model_used = state_config.get("downgrade_model", "haiku")
            self.log.info(f"[{ctx.request_id}] Model downgraded: {agent_id} "
                          f"({ctx.s4_model_original} -> {ctx.s4_model_used})")

        return "CONTINUE"

    def _resolve_budget(self, ctx, state_config):
        """Resolve budget: per-agent > per-trust > default."""
        by_agent = state_config.get("by_agent", {})
        if ctx.s2_agent_id in by_agent:
            return by_agent[ctx.s2_agent_id]

        by_trust = state_config.get("by_trust_level", {})
        if ctx.s2_trust_level in by_trust:
            return by_trust[ctx.s2_trust_level]

        return state_config.get("max_tokens_per_agent", 100000)

    def _get_usage(self, agent_id, budget_max):
        """Get usage from MariaDB or memory."""
        usage = self._get_usage_from_store(agent_id)
        if usage:
            return usage

        if agent_id not in self._mem_usage:
            self._mem_usage[agent_id] = {
                "tokens_used": 0, "cost_usd": 0.0,
                "requests": 0, "budget_max": budget_max,
                "last_reset": time.time(),
            }
        return self._mem_usage[agent_id]

    def _get_usage_from_store(self, agent_id):
        """Read from MariaDB mcp_s4_budget_state."""
        if not self.store or self.store == "STUB_MARIADB":
            return None
        try:
            cur = self.store.cursor()
            cur.execute(
                "SELECT tokens_used, cost_usd, requests, budget_max "
                "FROM mcp_s4_budget_state WHERE agent_id = %s", (agent_id,))
            row = cur.fetchone()
            cur.close()
            if row:
                return {"tokens_used": row[0], "cost_usd": row[1],
                        "requests": row[2], "budget_max": row[3],
                        "last_reset": time.time()}
        except Exception as e:
            self.log.warning(f"Budget read failed: {e}")
        return None

    def _should_downgrade_model(self, ctx, usage, budget_max, state_config):
        """Check if model should be downgraded based on budget usage."""
        if budget_max <= 0:
            return False
        threshold = state_config.get("downgrade_threshold", 0.8)
        return usage["tokens_used"] / budget_max > threshold

    def _check_reset(self, agent_id, usage, reset_hours):
        """Reset budget if interval has elapsed."""
        elapsed_hours = (time.time() - usage.get("last_reset", time.time())) / 3600
        if elapsed_hours >= reset_hours:
            usage["tokens_used"] = 0
            usage["cost_usd"] = 0.0
            usage["requests"] = 0
            usage["last_reset"] = time.time()
            self.log.info(f"Budget reset for {agent_id} (interval={reset_hours}h)")

    def record_usage(self, agent_id, tokens, cost, ctx):
        """Record usage after request (called by S10 Billing Meter)."""
        if not self.store or self.store == "STUB_MARIADB":
            if agent_id in self._mem_usage:
                self._mem_usage[agent_id]["tokens_used"] += tokens
                self._mem_usage[agent_id]["cost_usd"] += cost
                self._mem_usage[agent_id]["requests"] += 1
            return
        try:
            cur = self.store.cursor()
            cur.execute(
                """INSERT INTO mcp_s4_budget_state
                   (agent_id, agent_wimse_uri, identity_type, trust_level,
                    tokens_used, cost_usd, requests, budget_max)
                   VALUES (%s, %s, %s, %s, %s, %s, 1, %s)
                   ON DUPLICATE KEY UPDATE
                    tokens_used=tokens_used+%s, cost_usd=cost_usd+%s,
                    requests=requests+1, updated_at=NOW()""",
                (agent_id, ctx.s2_agent_wimse_uri, ctx.s2_identity_type, ctx.s2_trust_level,
                 tokens, cost, ctx.s4_budget_max, tokens, cost))
            self.store.commit()
            cur.close()
        except Exception as e:
            self.log.warning(f"Budget record failed: {e}")

    def _check_budget(self, agent_id):
        """Introspection: get current budget state."""
        return self._get_usage_from_store(agent_id) or self._mem_usage.get(agent_id)
