"""CC MCP Gateway — FSMEngine-based entry point on port 8090.

Inherits the full ZeroID 12-state FSM security pipeline. Overrides:

  S1_VALIDATE  → CcSecurityEnforcerState   (SPIFFE/WIMSE JWT validation)
  S7_DISCOVER  → CcServiceDiscoveryState   (routes to MCP Server :8100; records mcp-service)
  S9_FORWARD   → CcReverseProxyState       (wraps call in JSON-RPC 1.0 envelope)

All other states (S2-S6, S8, S10-S12, H1-H5) use ZeroID defaults.
Config is loaded from cc_gateway_config.json in this directory.

Endpoints:
  POST /tools/<tool_name>  {"params": {...}}   Authorization: Bearer <wimse_jwt>
  POST /process            {"tool": "...", "params": {...}}
  POST /mcp/<platform>     (JSON-RPC tools/list discovery)
  GET  /health
  GET  /metrics
  GET  /audit
"""

import json
import os
import sys
import logging
from flask import Flask, request, jsonify

# ── paths ──────────────────────────────────────────────────────────────────────

SCRIPT_DIR  = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(SCRIPT_DIR, "cc_gateway_config.json")

PROJECT_ROOT = os.path.dirname(SCRIPT_DIR)
sys.path.insert(0, PROJECT_ROOT)
sys.path.insert(0, SCRIPT_DIR)

# ── ZeroID framework imports ───────────────────────────────────────────────────

from mcp_gateway.mcp_fsm_engine import FSMEngine
from mcp_gateway.modules         import ALL_STATE_CLASSES

# ── CC state overrides ─────────────────────────────────────────────────────────

from cc_s01_security_enforcer import CcSecurityEnforcerState
from cc_s07_service_discovery import CcServiceDiscoveryState
from cc_s09_reverse_proxy     import CcReverseProxyState, get_audit_log, get_call_counts

# ── logging ────────────────────────────────────────────────────────────────────

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(name)s] %(message)s")
log = logging.getLogger("cc.gateway")

# ── FSM setup ──────────────────────────────────────────────────────────────────

_CC_OVERRIDES = {
    "S1_VALIDATE": CcSecurityEnforcerState,
    "S7_DISCOVER": CcServiceDiscoveryState,
    "S9_FORWARD":  CcReverseProxyState,
}


def _build_fsm() -> FSMEngine:
    fsm   = FSMEngine(CONFIG_PATH)
    cfg   = fsm.config
    store = fsm.mariadb_conn

    # ZeroID defaults first
    for state_name, StateClass in ALL_STATE_CLASSES.items():
        instance = StateClass(cfg, store=store)
        fsm.register(state_name, instance.execute)

    # CC overrides — last registration wins
    for state_name, StateClass in _CC_OVERRIDES.items():
        instance = StateClass(cfg, store=store)
        fsm.register(state_name, instance.execute)
        log.info("CC override registered: %s → %s", state_name, StateClass.__name__)

    fsm.start_housekeeping()
    log.info("FSM ready — engine_state=%s", fsm.engine_state)
    return fsm


_fsm = _build_fsm()

# ── Flask app ──────────────────────────────────────────────────────────────────

app = Flask(__name__)


class _RequestAdapter:
    """Adapts a Flask request to the FSMContext.request interface."""

    def __init__(self, flask_req):
        self._req = flask_req

    def get_json(self, **kw):
        return self._req.get_json(**kw)

    @property
    def headers(self):
        return self._req.headers


def _dispatch(tool_name: str) -> tuple[dict, int]:
    """Run the full FSM pipeline for one tool call."""
    adapted = _RequestAdapter(request)
    ctx     = _fsm.process(adapted, tool_name)

    if ctx.error:
        return (
            {"error": ctx.error, "tool": tool_name},
            ctx.error_code or 500,
        )

    return (
        {
            "tool":     tool_name,
            "server":   ctx.s7_server_id,
            "service":  getattr(ctx, "cc_mcp_service", ""),
            "response": ctx.s9_mcp_response,
        },
        ctx.s9_mcp_status or 200,
    )


# ── tool schema (for tools/list discovery) ─────────────────────────────────────

_TOOL_SCHEMAS = [
    {
        "name": "get_part",
        "description": "Return part details and current primary supplier for a part number.",
        "inputSchema": {
            "type": "object",
            "properties": {"part_number": {"type": "string"}},
            "required": ["part_number"],
        },
    },
    {
        "name": "change_supplier",
        "description": "Swap the primary supplier for a part and write an audit record.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "part_number":      {"type": "string"},
                "new_supplier_name":{"type": "string"},
                "decision_type":    {"type": "string", "enum": ["automated", "human"]},
                "decision_by":      {"type": "string"},
                "decision_ref":     {"type": "string"},
                "risk_level":       {"type": "string", "enum": ["LOW", "MEDIUM", "HIGH"]},
                "product_count":    {"type": "integer"},
                "cost_delta_pct":   {"type": "number"},
                "notes":            {"type": "string"},
            },
            "required": ["part_number", "new_supplier_name", "decision_type",
                         "decision_by", "risk_level"],
        },
    },
    {
        "name": "get_qualified_suppliers",
        "description": "Return qualified alternative suppliers ranked by quality rating.",
        "inputSchema": {
            "type": "object",
            "properties": {"part_number": {"type": "string"}},
            "required": ["part_number"],
        },
    },
    {
        "name": "get_where_used",
        "description": "Return per-product impact breakdown and risk classification for a supplier change.",
        "inputSchema": {
            "type": "object",
            "properties": {"part_number": {"type": "string"}},
            "required": ["part_number"],
        },
    },
    {
        "name": "assess_supplier_change_risk",
        "description": "Authoritative UC3 severity from DB evidence via PDF §7 (read-only; does not mutate).",
        "inputSchema": {
            "type": "object",
            "properties": {"part_number": {"type": "string"}},
            "required": ["part_number"],
        },
    },
    {
        "name": "get_inventory",
        "description": "Return current stock levels and reorder status for a part.",
        "inputSchema": {
            "type": "object",
            "properties": {"part_number": {"type": "string"}},
            "required": ["part_number"],
        },
    },
    {
        "name": "get_dependencies",
        "description": "Return product BOM dependency map for a part.",
        "inputSchema": {
            "type": "object",
            "properties": {"part_number": {"type": "string"}},
            "required": ["part_number"],
        },
    },
    {
        "name": "assess_reorder_risk",
        "description": "Authoritative UC4 severity from dependency blast radius via PDF §7 (read-only).",
        "inputSchema": {
            "type": "object",
            "properties": {"part_number": {"type": "string"}},
            "required": ["part_number"],
        },
    },
    {
        "name": "get_supplier_options",
        "description": "Return qualified suppliers available for reorder, ranked by rating and price.",
        "inputSchema": {
            "type": "object",
            "properties": {"part_number": {"type": "string"}},
            "required": ["part_number"],
        },
    },
    {
        "name": "reorder",
        "description": "Place a parts reorder with a named supplier; updates inventory on-order.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "part_number":  {"type": "string"},
                "supplier_name":{"type": "string"},
                "order_qty":    {"type": "integer"},
                "requested_by": {"type": "string"},
                "po_reference": {"type": "string"},
            },
            "required": ["part_number", "supplier_name", "order_qty", "requested_by"],
        },
    },
]


# ── routes ────────────────────────────────────────────────────────────────────

@app.post("/mcp/<platform>")
def mcp_tools_list(platform):
    """JSON-RPC tools/list — tool discovery for CopilotAgent / AMS East."""
    body   = request.get_json(force=True, silent=True) or {}
    req_id = body.get("id", 1)
    method = body.get("method", "")
    if method != "tools/list":
        return jsonify({
            "jsonrpc": "2.0", "id": req_id,
            "error": {"code": -32601, "message": f"Method not found: {method}"},
        }), 404
    return jsonify({
        "jsonrpc": "2.0",
        "id": req_id,
        "result": {"tools": _TOOL_SCHEMAS},
    })


@app.post("/tools/<tool_name>")
def tool_endpoint(tool_name):
    resp, status = _dispatch(tool_name)
    return jsonify(resp), status


@app.post("/process")
def process():
    body = request.get_json(force=True, silent=True) or {}
    tool = body.get("tool", "")
    if not tool:
        return jsonify({"error": "tool name required"}), 400
    resp, status = _dispatch(tool)
    return jsonify(resp), status


@app.get("/health")
def health():
    cfg = _fsm.config
    return jsonify({
        "status":       "ok" if _fsm.is_ready() else "degraded",
        "engine_state": _fsm.engine_state,
        "server":       "cc-mcp-gateway",
        "port":         cfg.get("gateway", {}).get("port", 8090),
        "servers":      list(cfg.get("mcp_servers", {}).keys()),
        "fsm_states":   _fsm.get_state(),
    })


@app.get("/metrics")
def metrics():
    return jsonify(_fsm.get_metrics())


@app.get("/audit")
def audit():
    limit   = int(request.args.get("limit", 50))
    entries = get_audit_log()[:limit]
    return jsonify({
        "entries":     entries,
        "total":       len(get_audit_log()),
        "call_counts": get_call_counts(),
    })


# ── main ──────────────────────────────────────────────────────────────────────

def main():
    port = _fsm.config.get("gateway", {}).get("port", 8090)
    log.info("CC MCP Gateway starting on port %d", port)
    log.info("Config: %s", CONFIG_PATH)
    log.info("MCP servers: %s", list(_fsm.config.get("mcp_servers", {}).keys()))
    log.info("Tools registered: %s", [t["name"] for t in _TOOL_SCHEMAS])
    app.run(host="0.0.0.0", port=port, debug=False, threaded=True)


if __name__ == "__main__":
    main()
