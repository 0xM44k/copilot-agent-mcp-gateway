"""State S6_ANOMALY_SCAN: Anomaly Detector.

Rule-based anomaly detection. Scores each request and rejects if above threshold.
Logs anomalies to mcp_s6_anomaly_log. Can trigger CAE signal to ZeroID.

Rules:
  1. Unverified agent attempting write tool
  2. Deep delegation chain (depth > max_safe_depth)
  3. Scope mismatch (requesting scope not in agent's allowed scopes)
  4. Rapid tool switching (different tool every request)

Config:
  - mode: rule_based (default) or llm_based (future)
  - threshold: anomaly score threshold for rejection (default 0.7)
  - max_safe_depth: max delegation depth before flagging (default 3)
  - send_cae_signal: whether to push CAE signal on anomaly (default false)

MariaDB table: mcp_s6_anomaly_log
"""
import time
import logging

from .base_state import BaseState

log = logging.getLogger("fsm.s06")


class AnomalyDetectorState(BaseState):
    """State S6_ANOMALY_SCAN — Anomaly Detector."""

    STATE_NAME = "S6_ANOMALY_SCAN"
    ROLE = "Anomaly Detector"

    def __init__(self, config, store=None):
        super().__init__(config, store)
        self._agent_history = {}  # agent_id -> [last_N_tools]

    def execute(self, ctx, state_config):
        """Scan for anomalies. Reject with 403 if score >= threshold."""
        agent_id = ctx.s2_agent_id
        if not agent_id:
            return "CONTINUE"

        mode = state_config.get("mode", "rule_based")
        if mode == "rule_based":
            return self._rule_based_scan(ctx, state_config)

        return "CONTINUE"

    def _rule_based_scan(self, ctx, state_config):
        """Run all rules, accumulate score, reject if above threshold."""
        flags = []
        score = 0.0

        # Rule 1: Unverified agent attempting write
        s = self._check_unverified_write(ctx)
        if s > 0:
            flags.append("unverified_write_attempt")
            score += s

        # Rule 2: Deep delegation
        s = self._check_deep_delegation(ctx, state_config)
        if s > 0:
            flags.append("deep_delegation")
            score += s

        # Rule 3: Scope mismatch
        s = self._check_scope_mismatch(ctx)
        if s > 0:
            flags.append("scope_mismatch")
            score += s

        # Rule 4: Rapid tool switching
        s = self._check_rapid_tool_switch(ctx)
        if s > 0:
            flags.append("rapid_tool_switch")
            score += s

        ctx.s6_anomaly_score = score
        ctx.s6_anomaly_flags = flags

        threshold = state_config.get("threshold", 0.7)
        if score >= threshold:
            ctx.s6_anomaly_blocked = True
            ctx.error = f"Anomaly detected: {', '.join(flags)} (score={score:.2f})"
            ctx.error_code = 403
            self.log.warning(f"[{ctx.request_id}] Anomaly: {flags} score={score:.2f} agent={ctx.s2_agent_id}")

            # Log to MariaDB
            self._log_anomaly(ctx, flags, score, "REJECTED")

            # Optionally send CAE signal
            if state_config.get("send_cae_signal", False):
                self._ingest_cae_signal(ctx, flags, score)

            return "REJECT"

        # Log if score > 0 but under threshold
        if score > 0:
            self._log_anomaly(ctx, flags, score, "FLAGGED")

        return "CONTINUE"

    def _check_unverified_write(self, ctx):
        """Rule 1: Unverified agent attempting write tool. Score: 0.8."""
        if ctx.s2_trust_level == "unverified" and ctx.tool_name:
            # Check tool type from context or config
            tool_schemas = self.config.get("tool_schemas", [])
            for ts in tool_schemas:
                if ts.get("name") == ctx.tool_name and ts.get("type") == "write":
                    return 0.8
        return 0.0

    def _check_deep_delegation(self, ctx, state_config):
        """Rule 2: Delegation depth exceeds safe limit. Score: 0.5."""
        max_safe = state_config.get("max_safe_depth", 3)
        if ctx.s2_delegation_depth > max_safe:
            return 0.5
        return 0.0

    def _check_scope_mismatch(self, ctx):
        """Rule 3: Tool requires scope agent doesn't have. Score: 0.6."""
        if not ctx.s2_scopes or not ctx.tool_name:
            return 0.0
        tool_schemas = self.config.get("tool_schemas", [])
        for ts in tool_schemas:
            if ts.get("name") == ctx.tool_name:
                tool_type = ts.get("type", "read")
                required = f"tools:{tool_type}"
                if required not in ctx.s2_scopes:
                    return 0.6
        return 0.0

    def _check_rapid_tool_switch(self, ctx):
        """Rule 4: Agent calling different tools rapidly. Score: 0.3."""
        agent_id = ctx.s2_agent_id
        if agent_id not in self._agent_history:
            self._agent_history[agent_id] = []
        history = self._agent_history[agent_id]
        history.append(ctx.tool_name)
        if len(history) > 10:
            history.pop(0)
        # If last 5 calls are all different tools — suspicious
        if len(history) >= 5 and len(set(history[-5:])) == 5:
            return 0.3
        return 0.0

    def _calculate_score(self, flags, individual_scores):
        """Aggregate anomaly score from individual rule scores."""
        return sum(individual_scores)

    def _log_anomaly(self, ctx, flags, score, action):
        """Log anomaly to MariaDB mcp_s6_anomaly_log."""
        if not self.store or self.store == "STUB_MARIADB":
            return
        try:
            cur = self.store.cursor()
            cur.execute(
                """INSERT INTO mcp_s6_anomaly_log
                   (request_id, agent_id, agent_wimse_uri, identity_type, trust_level,
                    tool_name, server_id, anomaly_score, anomaly_flags, action_taken)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                (ctx.request_id, ctx.s2_agent_id, ctx.s2_agent_wimse_uri,
                 ctx.s2_identity_type, ctx.s2_trust_level,
                 ctx.tool_name, ctx.s7_server_id if hasattr(ctx, 's7_server_id') else None,
                 score, ",".join(flags), action))
            self.store.commit()
            cur.close()
        except Exception as e:
            self.log.warning(f"Anomaly log failed: {e}")

    def _ingest_cae_signal(self, ctx, flags, score):
        """Push CAE signal to ZeroID for auto-revocation."""
        import requests as _req
        try:
            zeroid_url = self.config.get("zeroid", {}).get("base_url", "")
            _req.post(f"{zeroid_url}/api/v1/signals",
                headers={"Content-Type": "application/json",
                         "X-Account-ID": self.config.get("zeroid", {}).get("account_id", "siemens"),
                         "X-Project-ID": self.config.get("zeroid", {}).get("project_id", "agentic-poc")},
                json={"identity_id": ctx.s2_agent_id,
                      "signal_type": "anomalous_behavior",
                      "severity": "high" if score >= 1.0 else "medium",
                      "source": "mcp-gateway-fsm",
                      "payload": {"flags": flags, "score": score, "tool": ctx.tool_name}},
                timeout=5)
        except Exception as e:
            self.log.warning(f"CAE signal failed: {e}")
