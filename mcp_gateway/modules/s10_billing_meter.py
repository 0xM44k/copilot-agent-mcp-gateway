"""State S10_METER: Billing Meter."""
import logging
from .base_state import BaseState
log = logging.getLogger("fsm.s10")

MODEL_COSTS = {"claude-opus-4-6": {"input": 15.0, "output": 75.0},
               "claude-sonnet-4-6": {"input": 3.0, "output": 15.0},
               "claude-haiku-4-5": {"input": 0.80, "output": 4.0},
               "default": {"input": 1.0, "output": 5.0}}

class BillingMeterState(BaseState):
    STATE_NAME = "S10_METER"
    ROLE = "Billing Meter"

    def __init__(self, config, store=None):
        super().__init__(config, store)
        self._totals = {}

    def execute(self, ctx, state_config):
        resp = ctx.s9_mcp_response or {}
        ctx.s10_llm_tokens_input = resp.get("llm_tokens", 0)
        ctx.s10_model_used = ctx.s4_model_used or resp.get("model", "default")
        costs = MODEL_COSTS.get(ctx.s10_model_used, MODEL_COSTS["default"])
        ctx.s10_cost_usd = (ctx.s10_llm_tokens_input * costs["input"]) / 1_000_000
        agent = ctx.s2_agent_id or "unknown"
        if agent not in self._totals:
            self._totals[agent] = {"input": 0, "cost": 0.0, "requests": 0}
        self._totals[agent]["input"] += ctx.s10_llm_tokens_input
        self._totals[agent]["cost"] += ctx.s10_cost_usd
        self._totals[agent]["requests"] += 1
        self._save_billing(ctx)
        return "CONTINUE"

    def _save_billing(self, ctx):
        if not self.store or self.store == "STUB_MARIADB":
            return
        try:
            cur = self.store.cursor()
            cur.execute("""INSERT INTO mcp_s10_billing
                (request_id, agent_id, agent_wimse_uri, identity_type, trust_level,
                 tool_name, server_id, model_used, llm_tokens_input, cost_usd)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                (ctx.request_id, ctx.s2_agent_id, ctx.s2_agent_wimse_uri,
                 ctx.s2_identity_type, ctx.s2_trust_level,
                 ctx.tool_name, ctx.s7_server_id, ctx.s10_model_used,
                 ctx.s10_llm_tokens_input, ctx.s10_cost_usd))
            self.store.commit()
            cur.close()
        except Exception as e:
            self.log.warning(f"Billing save failed: {e}")

    def get_totals(self):
        return dict(self._totals)
