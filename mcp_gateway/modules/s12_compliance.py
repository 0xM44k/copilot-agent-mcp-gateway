"""State S12_COMPLY: Compliance Reporter.

Categorizes each request and aggregates daily compliance data
into MariaDB mcp_s12_compliance table.
"""
import time
import logging
from .base_state import BaseState
log = logging.getLogger("fsm.s12")

class ComplianceReporterState(BaseState):
    STATE_NAME = "S12_COMPLY"
    ROLE = "Compliance Reporter"

    def execute(self, ctx, state_config):
        # Categorize the request
        if ctx.s7_tool_type == "write":
            ctx.s12_report_category = "data_mutation"
        elif ctx.s2_delegation_depth > 0:
            ctx.s12_report_category = "delegated_access"
        elif ctx.s2_trust_level == "unverified":
            ctx.s12_report_category = "unverified_access"
        else:
            ctx.s12_report_category = "standard"
        ctx.s12_tagged = True

        # Persist daily aggregation to MariaDB
        self._write_compliance(ctx)
        return "CONTINUE"

    def _write_compliance(self, ctx):
        """Upsert daily compliance record per agent/server/category."""
        if not self.store or self.store == "STUB_MARIADB":
            return
        try:
            report_date = time.strftime("%Y-%m-%d")
            cur = self.store.cursor()
            cur.execute("""INSERT INTO mcp_s12_compliance
                (report_date, agent_id, agent_wimse_uri, identity_type, trust_level,
                 server_id, category, total_requests, total_tokens, total_cost,
                 anomalies, rejections)
                VALUES (%s, %s, %s, %s, %s, %s, %s, 1, %s, %s, %s, %s)
                ON DUPLICATE KEY UPDATE
                total_requests = total_requests + 1,
                total_tokens = total_tokens + %s,
                total_cost = total_cost + %s,
                anomalies = anomalies + %s,
                rejections = rejections + %s""",
                (report_date, ctx.s2_agent_id, ctx.s2_agent_wimse_uri,
                 ctx.s2_identity_type, ctx.s2_trust_level,
                 ctx.s7_server_id, ctx.s12_report_category,
                 ctx.s10_llm_tokens_input or 0, ctx.s10_cost_usd or 0,
                 1 if (ctx.s6_anomaly_score or 0) >= 0.5 else 0,
                 1 if ctx.error else 0,
                 ctx.s10_llm_tokens_input or 0, ctx.s10_cost_usd or 0,
                 1 if (ctx.s6_anomaly_score or 0) >= 0.5 else 0,
                 1 if ctx.error else 0))
            self.store.commit()
            cur.close()
        except Exception as e:
            self.log.warning(f"Compliance write failed: {e}")
