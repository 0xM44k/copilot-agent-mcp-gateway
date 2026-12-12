"""State S5_CIRCUIT_CHECK: Circuit Breaker.

Detects and kills infinite agent loops. Per agent, per tool.
Three states: closed (normal), open (tripped), half-open (testing recovery).

Config:
  - max_consecutive: max calls in window before tripping (default 50)
  - window_seconds: time window for counting (default 60)
  - half_open_after_s: seconds before trying half-open (default 30)
  - by_trust_level: different thresholds per trust level
  - by_agent: per-agent overrides

MariaDB table: mcp_s5_circuit_state
"""
import time
import logging

from .base_state import BaseState

log = logging.getLogger("fsm.s05")


class CircuitBreakerState(BaseState):
    """State S5_CIRCUIT_CHECK — Circuit Breaker.

    Tracks consecutive calls per agent within a time window.
    Trips circuit (REJECT 503) if threshold exceeded.
    """

    STATE_NAME = "S5_CIRCUIT_CHECK"
    ROLE = "Circuit Breaker"

    def __init__(self, config, store=None):
        super().__init__(config, store)
        self._mem_circuits = {}  # agent_id -> {count, first_call, last_call, state, trips}

    def execute(self, ctx, state_config):
        """Check circuit state. Reject with 503 if tripped."""
        agent_id = ctx.s2_agent_id
        if not agent_id:
            return "CONTINUE"

        max_calls = self._resolve_threshold(ctx, state_config)
        window = state_config.get("window_seconds", 60)
        half_open_after = state_config.get("half_open_after_s", 30)

        circuit = self._get_counter(agent_id)
        now = time.time()

        # Check if circuit is open
        if circuit["state"] == "open":
            # Check if enough time passed for half-open
            if now - circuit["last_call"] >= half_open_after:
                circuit["state"] = "half-open"
                circuit["count"] = 0
                circuit["first_call"] = now
                self.log.info(f"[{ctx.request_id}] Circuit half-open: {agent_id}")
            else:
                ctx.s5_circuit_state = "open"
                ctx.s5_tripped = True
                ctx.s5_consecutive_calls = circuit["count"]
                ctx.error = f"Circuit open: {agent_id} (tripped, cooling down)"
                ctx.error_code = 503
                return "REJECT"

        # Reset window if expired
        if now - circuit["first_call"] > window:
            circuit["count"] = 0
            circuit["first_call"] = now

        # Increment
        circuit["count"] += 1
        circuit["last_call"] = now
        ctx.s5_consecutive_calls = circuit["count"]

        # Check threshold
        if circuit["count"] > max_calls:
            self._trip_circuit(circuit)
            ctx.s5_circuit_state = "open"
            ctx.s5_tripped = True
            ctx.error = f"Circuit tripped: {agent_id} made {circuit['count']} calls in {window}s"
            ctx.error_code = 503
            self.log.warning(f"[{ctx.request_id}] Circuit tripped: {agent_id} ({circuit['count']} calls)")
            self._save_counter(agent_id, circuit, ctx)
            return "REJECT"

        # Half-open success — close circuit
        if circuit["state"] == "half-open":
            circuit["state"] = "closed"
            self.log.info(f"[{ctx.request_id}] Circuit closed: {agent_id} (recovery)")

        ctx.s5_circuit_state = circuit["state"]
        ctx.s5_tripped = False
        self._save_counter(agent_id, circuit, ctx)
        return "CONTINUE"

    def _resolve_threshold(self, ctx, state_config):
        """Resolve threshold: per-agent > per-trust > default."""
        by_agent = state_config.get("by_agent", {})
        if ctx.s2_agent_id in by_agent:
            return by_agent[ctx.s2_agent_id]

        by_trust = state_config.get("by_trust_level", {})
        if ctx.s2_trust_level in by_trust:
            return by_trust[ctx.s2_trust_level]

        return state_config.get("max_consecutive", 50)

    def _get_counter(self, agent_id):
        """Get circuit state from memory (MariaDB support later)."""
        if agent_id not in self._mem_circuits:
            self._mem_circuits[agent_id] = {
                "count": 0, "first_call": time.time(),
                "last_call": time.time(), "state": "closed", "trips": 0,
            }
        return self._mem_circuits[agent_id]

    def _increment_counter(self, circuit):
        """Increment call counter."""
        circuit["count"] += 1
        circuit["last_call"] = time.time()

    def _check_threshold(self, circuit, max_calls):
        """Check if counter exceeds threshold."""
        return circuit["count"] > max_calls

    def _reset_counter(self, circuit):
        """Reset counter for new window."""
        circuit["count"] = 0
        circuit["first_call"] = time.time()

    def _trip_circuit(self, circuit):
        """Trip the circuit to open state."""
        circuit["state"] = "open"
        circuit["trips"] += 1

    def _save_counter(self, agent_id, circuit, ctx):
        """Persist circuit state to MariaDB."""
        if not self.store or self.store == "STUB_MARIADB":
            self._mem_circuits[agent_id] = circuit
            return
        try:
            cur = self.store.cursor()
            cur.execute(
                """INSERT INTO mcp_s5_circuit_state
                   (agent_id, agent_wimse_uri, identity_type, trust_level,
                    consecutive_calls, first_call, last_call, state, trips_total)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                   ON DUPLICATE KEY UPDATE
                    consecutive_calls=%s, first_call=%s, last_call=%s,
                    state=%s, trips_total=%s, updated_at=NOW()""",
                (agent_id, ctx.s2_agent_wimse_uri, ctx.s2_identity_type, ctx.s2_trust_level,
                 circuit["count"], circuit["first_call"], circuit["last_call"],
                 circuit["state"], circuit["trips"],
                 circuit["count"], circuit["first_call"], circuit["last_call"],
                 circuit["state"], circuit["trips"]))
            self.store.commit()
            cur.close()
        except Exception as e:
            self.log.warning(f"Circuit save failed: {e}")
