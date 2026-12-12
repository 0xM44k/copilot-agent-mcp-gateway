"""CC override: S9_FORWARD — JSON-RPC 1.0 reverse proxy to MCP Server.

Overrides the ZeroID default (which POSTs to /tools/<tool_name>) and instead
wraps the call in a JSON-RPC 1.0 envelope and POSTs to the MCP Server's
/rpc endpoint:

    POST http://localhost:8100/rpc
    {
        "method": "tools/call",
        "params": ["mcp-db"|"mcp-api", {"tool": "<tool_name>", <...args>}],
        "id": <rpc_id>
    }

Response from MCP Server:
    {"result": {...}, "error": null, "id": <rpc_id>}
    {"result": null,  "error": {"code": N, "message": "..."}, "id": <rpc_id>}

Both fields always present (JSON-RPC 1.0 — no "jsonrpc" version field).
"""

import json
import logging
import threading
import time
from collections import deque
from datetime import datetime, timezone

import requests
from mcp_gateway.modules.s09_reverse_proxy import ReverseProxyState

log = logging.getLogger("cc.s09")

_AUDIT_LOCK: threading.Lock = threading.Lock()
_AUDIT_RING: deque          = deque(maxlen=500)
_CALL_COUNTS: dict          = {}
_rpc_counter                = 0
_rpc_lock: threading.Lock   = threading.Lock()


def _next_rpc_id() -> int:
    global _rpc_counter
    with _rpc_lock:
        _rpc_counter += 1
        return _rpc_counter


def get_audit_log() -> list:
    with _AUDIT_LOCK:
        return list(_AUDIT_RING)


def get_call_counts() -> dict:
    with _AUDIT_LOCK:
        return dict(_CALL_COUNTS)


class CcReverseProxyState(ReverseProxyState):
    STATE_NAME = "S9_FORWARD"
    ROLE = "CC Reverse Proxy (JSON-RPC 1.0)"

    def execute(self, ctx, state_config):
        tool_name   = getattr(ctx, "tool_name", "")
        server_url  = getattr(ctx, "s7_server_url", "")
        mcp_service = getattr(ctx, "cc_mcp_service", "mcp-db")
        timeout     = state_config.get("timeout_s", 15) if state_config else 15

        # Build the JSON-RPC 1.0 params[1] from the original request body
        raw_body = {}
        if ctx.request:
            raw_body = ctx.request.get_json(force=True, silent=True) or {}
        tool_args = raw_body.get("params", {})
        if not isinstance(tool_args, dict):
            tool_args = {}
        tool_args["tool"] = tool_name

        rpc_id = _next_rpc_id()
        envelope = {
            "method": "tools/call",
            "params": [mcp_service, tool_args],
            "id":     rpc_id,
        }

        rpc_url = f"{server_url}/rpc"
        t0 = time.time()
        try:
            resp = requests.post(rpc_url, json=envelope, timeout=timeout)
            elapsed_ms = int((time.time() - t0) * 1000)
            ctx.s9_mcp_status  = resp.status_code
            ctx.s9_elapsed_ms  = elapsed_ms

            rpc_body = resp.json()
            if rpc_body.get("error"):
                ctx.s9_mcp_response = rpc_body
                ctx.error           = rpc_body["error"].get("message", "rpc error")
                ctx.error_code      = resp.status_code or 500
                result              = "CONTINUE"   # let S10-S12 run; caller sees error in response
            else:
                ctx.s9_mcp_response = rpc_body.get("result", {})
                result              = "CONTINUE"

        except requests.exceptions.ConnectionError as exc:
            elapsed_ms = int((time.time() - t0) * 1000)
            ctx.s9_mcp_status  = 502
            ctx.s9_elapsed_ms  = elapsed_ms
            ctx.s9_mcp_response = {}
            ctx.error           = f"MCP Server unreachable: {exc}"
            ctx.error_code      = 502
            result              = "CONTINUE"

        except requests.exceptions.Timeout:
            elapsed_ms = int((time.time() - t0) * 1000)
            ctx.s9_mcp_status  = 504
            ctx.s9_elapsed_ms  = elapsed_ms
            ctx.s9_mcp_response = {}
            ctx.error           = "MCP Server timeout"
            ctx.error_code      = 504
            result              = "CONTINUE"

        # Audit
        claims   = getattr(ctx, "s1_jwt_claims", {})
        agent_id = claims.get("sub", "unknown")
        obo_user = (claims.get("act") or {}).get("sub", "")

        log.info(
            "S9: tool=%s  service=%s  rpc_id=%d  status=%d  elapsed=%dms  agent=%s  obo=%s",
            tool_name, mcp_service, rpc_id,
            ctx.s9_mcp_status, ctx.s9_elapsed_ms,
            agent_id, obo_user,
        )

        entry = {
            "ts":       datetime.now(timezone.utc).isoformat(),
            "tool":     tool_name,
            "service":  mcp_service,
            "rpc_id":   rpc_id,
            "status":   ctx.s9_mcp_status,
            "ms":       ctx.s9_elapsed_ms,
            "agent":    agent_id,
            "obo_user": obo_user,
        }
        with _AUDIT_LOCK:
            _AUDIT_RING.appendleft(entry)
            _CALL_COUNTS[tool_name] = _CALL_COUNTS.get(tool_name, 0) + 1

        return result
