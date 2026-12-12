"""Stubbed action routines for all 12 FSM nodes.

Each stub returns CONTINUE and logs a pass-through message.
Replace with real implementations by calling fsm.register(node_name, fn).
"""
import logging

log = logging.getLogger("fsm.stubs")


def stub_s1_validate(ctx, config):
    """S1: Security Enforcer — STUB"""
    log.debug(f"[{ctx.request_id}] S1_VALIDATE: stub pass-through")
    return "CONTINUE"


def stub_s2_identify(ctx, config):
    """S2: Identity Broker (identify) — STUB"""
    log.debug(f"[{ctx.request_id}] S2_IDENTIFY: stub pass-through")
    return "CONTINUE"


def stub_s3_rate_check(ctx, config):
    """S3: Rate Limiter — STUB"""
    log.debug(f"[{ctx.request_id}] S3_RATE_CHECK: stub pass-through")
    return "CONTINUE"


def stub_s4_budget_check(ctx, config):
    """S4: Budget Enforcer — STUB"""
    log.debug(f"[{ctx.request_id}] S4_BUDGET_CHECK: stub pass-through")
    return "CONTINUE"


def stub_s5_circuit_check(ctx, config):
    """S5: Circuit Breaker — STUB"""
    log.debug(f"[{ctx.request_id}] S5_CIRCUIT_CHECK: stub pass-through")
    return "CONTINUE"


def stub_s6_anomaly_scan(ctx, config):
    """S6: Anomaly Detector — STUB"""
    log.debug(f"[{ctx.request_id}] S6_ANOMALY_SCAN: stub pass-through")
    return "CONTINUE"


def stub_s7_discover(ctx, config):
    """S7: Service Discovery + Tool Router — STUB"""
    log.debug(f"[{ctx.request_id}] S7_DISCOVER: stub pass-through")
    return "CONTINUE"


def stub_s8_exchange(ctx, config):
    """S8: Token Exchange — STUB"""
    log.debug(f"[{ctx.request_id}] S8_EXCHANGE: stub pass-through")
    return "CONTINUE"


def stub_s9_forward(ctx, config):
    """S9: Reverse Proxy — STUB"""
    log.debug(f"[{ctx.request_id}] S9_FORWARD: stub pass-through")
    ctx.s9_mcp_response = {"status": "stub", "message": "FSM stub — no MCP server called"}
    ctx.s9_mcp_status = 200
    return "CONTINUE"


def stub_s10_meter(ctx, config):
    """S10: Billing Meter — STUB"""
    log.debug(f"[{ctx.request_id}] S10_METER: stub pass-through")
    return "CONTINUE"


def stub_s11_log(ctx, config):
    """S11: Audit Logger — STUB"""
    log.debug(f"[{ctx.request_id}] S11_LOG: stub pass-through")
    return "CONTINUE"


def stub_s12_comply(ctx, config):
    """S12: Compliance Reporter — STUB"""
    log.debug(f"[{ctx.request_id}] S12_COMPLY: stub pass-through")
    return "CONTINUE"


# ================================================================
# THREAD 2: HOUSEKEEPING STUBS
# Signature: fn(store, config) -> "CONTINUE"
# store = MariaDB connection handle
# ================================================================


def stub_h1_sync_agents(store, config):
    """H1: Agent Sync — pull new/changed agents from ZeroID into MariaDB. STUB"""
    log.debug("H1_SYNC_AGENTS: stub pass-through")
    return "CONTINUE"


def stub_h2_sync_tokens(store, config):
    """H2: Token Refresh — refresh expiring cached tokens. STUB"""
    log.debug("H2_SYNC_TOKENS: stub pass-through")
    return "CONTINUE"


def stub_h3_heartbeat(store, config):
    """H3: Server Heartbeat — ping MCP servers, update health in MariaDB. STUB"""
    log.debug("H3_HEARTBEAT: stub pass-through")
    return "CONTINUE"


def stub_h4_cleanup(store, config):
    """H4: Data Cleanup — purge expired tokens, old audit entries. STUB"""
    log.debug("H4_CLEANUP: stub pass-through")
    return "CONTINUE"


def stub_h5_config_check(store, config):
    """H5: Config Reload — check and reload gateway_config.json. STUB"""
    log.debug("H5_CONFIG_CHECK: stub pass-through")
    return "CONTINUE"


# ================================================================
# ALL STUBS — both threads
# ================================================================

ALL_STUBS = {
    # Thread 1: Request processing
    "S1_VALIDATE": stub_s1_validate,
    "S2_IDENTIFY": stub_s2_identify,
    "S3_RATE_CHECK": stub_s3_rate_check,
    "S4_BUDGET_CHECK": stub_s4_budget_check,
    "S5_CIRCUIT_CHECK": stub_s5_circuit_check,
    "S6_ANOMALY_SCAN": stub_s6_anomaly_scan,
    "S7_DISCOVER": stub_s7_discover,
    "S8_EXCHANGE": stub_s8_exchange,
    "S9_FORWARD": stub_s9_forward,
    "S10_METER": stub_s10_meter,
    "S11_LOG": stub_s11_log,
    "S12_COMPLY": stub_s12_comply,
    # Thread 2: Housekeeping
    "H1_SYNC_AGENTS": stub_h1_sync_agents,
    "H2_SYNC_TOKENS": stub_h2_sync_tokens,
    "H3_HEARTBEAT": stub_h3_heartbeat,
    "H4_CLEANUP": stub_h4_cleanup,
    "H5_CONFIG_CHECK": stub_h5_config_check,
}
