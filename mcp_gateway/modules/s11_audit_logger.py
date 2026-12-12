"""State S11_LOG: Audit Logger."""
import logging
from .base_state import BaseState
log = logging.getLogger("fsm.s11")

class AuditLoggerState(BaseState):
    STATE_NAME = "S11_LOG"
    ROLE = "Audit Logger"

    def __init__(self, config, store=None):
        super().__init__(config, store)
        self._mem_log = []

    def execute(self, ctx, state_config):
        entry = self._build_audit_entry(ctx)
        self._mem_log.append(entry)
        self._write_to_store(entry)
        ctx.s11_logged = True
        ctx.s11_audit_id = str(len(self._mem_log))
        return "CONTINUE"

    def _build_audit_entry(self, ctx):
        return {
            "request_id": ctx.request_id, "agent_id": ctx.s2_agent_id,
            "agent_wimse_uri": ctx.s2_agent_wimse_uri, "identity_type": ctx.s2_identity_type,
            "trust_level": ctx.s2_trust_level, "delegation_depth": ctx.s2_delegation_depth,
            "tool": ctx.tool_name, "tool_type": ctx.s7_tool_type,
            "server_id": ctx.s7_server_id, "routing_source": ctx.s7_routing_source,
            "mcp_status": ctx.s9_mcp_status, "elapsed_ms": ctx.elapsed_ms(),
            "llm_tokens": ctx.s10_llm_tokens_input, "cost_usd": ctx.s10_cost_usd,
            "rate_remaining": ctx.s3_rate_remaining, "circuit_state": ctx.s5_circuit_state,
            "anomaly_score": ctx.s6_anomaly_score, "error": str(ctx.error) if ctx.error else None,
        }

    def _write_to_store(self, entry):
        if not self.store or self.store == "STUB_MARIADB":
            return
        try:
            cur = self.store.cursor()
            cur.execute("""INSERT INTO mcp_s11_audit_log
                (request_id, agent_id, agent_wimse_uri, identity_type, trust_level,
                 delegation_depth, tool_name, tool_type, server_id, routing_source,
                 mcp_status, elapsed_ms, llm_tokens, cost_usd,
                 rate_remaining, circuit_state, anomaly_score, error)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                tuple(entry.get(k) for k in [
                    "request_id","agent_id","agent_wimse_uri","identity_type","trust_level",
                    "delegation_depth","tool","tool_type","server_id","routing_source",
                    "mcp_status","elapsed_ms","llm_tokens","cost_usd",
                    "rate_remaining","circuit_state","anomaly_score","error"]))
            self.store.commit()
            cur.close()
        except Exception as e:
            self.log.warning(f"Audit write failed: {e}")

    def get_recent(self, limit=100):
        return self._mem_log[-limit:]
