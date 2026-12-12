"""MCP Server — port 8100.

JSON-RPC 1.0 router between MCP Gateway (:8090) and MCP Services.

Request envelope (JSON-RPC 1.0 — no "jsonrpc" version field):
    {"method": "tools/call", "params": ["mcp-db"|"mcp-api", {<tool_args>}], "id": <int>}

Response envelope:
    {"result": {...}, "error": null,         "id": <int>}   — success
    {"result": null,  "error": {<err_obj>},  "id": <int>}   — failure

params[0]  = service name ("mcp-db" | "mcp-api")
params[1]  = tool arguments dict — must include "tool" key (the sub-operation)

Tool routing (mcp-db → :8200, mcp-api → :8201):

  mcp-db tools:
    get_qualified_suppliers       → GET /uc3/qualified-suppliers/<part_number>
    get_where_used                → GET /uc3/where-used/<part_number>
    assess_supplier_change_risk   → GET /uc3/assess-risk/<part_number>
    get_inventory                 → GET /uc4/inventory/<part_number>
    get_dependencies              → GET /uc4/dependencies/<part_number>
    assess_reorder_risk           → GET /uc4/assess-risk/<part_number>

  mcp-api tools:
    get_part                  → GET /uc3/part/<part_number>
    change_supplier           → POST /uc3/change-supplier/<part_number>
    get_supplier_options      → GET /uc4/supplier-options/<part_number>
    reorder                   → POST /uc4/reorder/<part_number>

GET /health
"""

import os
import logging

import requests
from flask import Flask, request, jsonify

app = Flask(__name__)
logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(name)s] %(message)s")
log = logging.getLogger("mcp.server")

# ── service base URLs ─────────────────────────────────────────────────────────

_MCP_DB_URL  = os.environ.get("MCP_DB_URL",  "http://localhost:8202")
_MCP_API_URL = os.environ.get("MCP_API_URL", "http://localhost:8201")

# ── tool dispatch tables ──────────────────────────────────────────────────────

def _db_dispatch(tool: str, args: dict) -> tuple[dict, int]:
    """Route a mcp-db tool call to the DB service."""
    part = args.get("part_number", "")

    if tool == "get_qualified_suppliers":
        if not part:
            return {"error": "part_number required"}, 400
        r = requests.get(f"{_MCP_DB_URL}/uc3/qualified-suppliers/{part}", timeout=10)

    elif tool == "get_where_used":
        if not part:
            return {"error": "part_number required"}, 400
        r = requests.get(f"{_MCP_DB_URL}/uc3/where-used/{part}", timeout=10)

    elif tool == "get_inventory":
        if not part:
            return {"error": "part_number required"}, 400
        r = requests.get(f"{_MCP_DB_URL}/uc4/inventory/{part}", timeout=10)

    elif tool == "get_dependencies":
        if not part:
            return {"error": "part_number required"}, 400
        r = requests.get(f"{_MCP_DB_URL}/uc4/dependencies/{part}", timeout=10)

    elif tool == "assess_supplier_change_risk":
        if not part:
            return {"error": "part_number required"}, 400
        params = {}
        proposed = (args.get("new_supplier_name") or args.get("new_supplier") or "").strip()
        if proposed:
            params["new_supplier_name"] = proposed
        r = requests.get(
            f"{_MCP_DB_URL}/uc3/assess-risk/{part}", params=params or None, timeout=10
        )

    elif tool == "assess_reorder_risk":
        if not part:
            return {"error": "part_number required"}, 400
        params = {}
        proposed = (args.get("new_supplier_name") or args.get("new_supplier") or "").strip()
        if proposed:
            params["new_supplier_name"] = proposed
        r = requests.get(
            f"{_MCP_DB_URL}/uc4/assess-risk/{part}", params=params or None, timeout=10
        )

    else:
        return {"error": f"unknown mcp-db tool: {tool}"}, 400

    return r.json(), r.status_code


def _api_dispatch(tool: str, args: dict) -> tuple[dict, int]:
    """Route a mcp-api tool call to the API service."""
    part = args.get("part_number", "")

    if tool == "get_part":
        if not part:
            return {"error": "part_number required"}, 400
        r = requests.get(f"{_MCP_API_URL}/uc3/part/{part}", timeout=10)

    elif tool == "change_supplier":
        if not part:
            return {"error": "part_number required"}, 400
        payload = {k: v for k, v in args.items() if k != "part_number"}
        r = requests.post(
            f"{_MCP_API_URL}/uc3/change-supplier/{part}",
            json=payload,
            timeout=10,
        )

    elif tool == "get_supplier_options":
        if not part:
            return {"error": "part_number required"}, 400
        r = requests.get(f"{_MCP_API_URL}/uc4/supplier-options/{part}", timeout=10)

    elif tool == "reorder":
        if not part:
            return {"error": "part_number required"}, 400
        payload = {k: v for k, v in args.items() if k != "part_number"}
        r = requests.post(
            f"{_MCP_API_URL}/uc4/reorder/{part}",
            json=payload,
            timeout=10,
        )

    else:
        return {"error": f"unknown mcp-api tool: {tool}"}, 400

    return r.json(), r.status_code


# ── JSON-RPC helpers ──────────────────────────────────────────────────────────

def _rpc_ok(result, rpc_id):
    return jsonify({"result": result, "error": None, "id": rpc_id})


def _rpc_err(message, rpc_id, code=-32000):
    return jsonify({"result": None, "error": {"code": code, "message": message}, "id": rpc_id})


# ── routes ────────────────────────────────────────────────────────────────────

@app.post("/rpc")
def rpc():
    body = request.get_json(force=True, silent=True) or {}
    rpc_id = body.get("id", 0)
    method = body.get("method", "")
    params = body.get("params", [])

    if method != "tools/call":
        return _rpc_err(f"method not supported: {method}", rpc_id, code=-32601), 404

    if not isinstance(params, list) or len(params) < 2:
        return _rpc_err("params must be [service_name, tool_args]", rpc_id, code=-32602), 400

    service = params[0]
    args    = params[1] if isinstance(params[1], dict) else {}
    tool    = args.get("tool", "")

    if not tool:
        return _rpc_err("tool name missing from params[1]", rpc_id, code=-32602), 400

    log.info("RPC id=%s service=%s tool=%s", rpc_id, service, tool)

    try:
        if service == "mcp-db":
            result, status = _db_dispatch(tool, args)
        elif service == "mcp-api":
            result, status = _api_dispatch(tool, args)
        else:
            return _rpc_err(f"unknown service: {service}", rpc_id, code=-32601), 404

        if status >= 400:
            return _rpc_err(
                result.get("error", str(result)),
                rpc_id,
            ), status

        return _rpc_ok(result, rpc_id)

    except requests.exceptions.ConnectionError as exc:
        log.error("Service unreachable: %s", exc)
        return _rpc_err(f"{service} unreachable", rpc_id), 502
    except requests.exceptions.Timeout:
        log.error("Service timeout: service=%s tool=%s", service, tool)
        return _rpc_err(f"{service} timeout", rpc_id), 504
    except Exception as exc:
        log.exception("RPC dispatch error")
        return _rpc_err(str(exc), rpc_id), 500


@app.get("/health")
def health():
    services = {}
    for name, url in [("mcp-db", _MCP_DB_URL), ("mcp-api", _MCP_API_URL)]:
        try:
            r = requests.get(f"{url}/health", timeout=3)
            services[name] = r.json().get("status", "unknown")
        except Exception:
            services[name] = "unreachable"
    overall = "ok" if all(v == "ok" for v in services.values()) else "degraded"
    return jsonify({"status": overall, "service": "mcp-server", "port": 8100, "services": services})


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 8100))
    log.info("MCP Server starting on port %d", port)
    app.run(host="0.0.0.0", port=port, debug=False)
