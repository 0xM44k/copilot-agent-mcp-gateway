"""State S9_FORWARD: Reverse Proxy.

Dispatches each tool call to the correct MCP REST endpoint using the
tool_routes table from FSM_CONFIG.  Every inbound gateway call is a POST
(the protocol is tool-name-addressed), but the downstream call uses the
HTTP method and path template declared in tool_routes.

Path params (e.g. {part_id}) are substituted from the inbound JSON body.
Remaining body fields are forwarded as the downstream request body (POST)
or query params (GET).
"""
import re
import logging
import requests as _req
from .base_state import BaseState

log = logging.getLogger("fsm.s09")


class ReverseProxyState(BaseState):
    STATE_NAME = "S9_FORWARD"
    ROLE = "Reverse Proxy"

    def execute(self, ctx, state_config):
        timeout = state_config.get("timeout_s", 10)
        ca_cert = self.config.get("tls", {}).get("ca_cert", "")
        verify = ca_cert if ca_cert else False
        token = ctx.s8_exchanged_token or ctx.s1_raw_token

        if not ctx.s7_server_url:
            ctx.s9_mcp_response = {"error": "No server URL"}
            ctx.s9_mcp_status = 502
            return "CONTINUE"

        params = {}
        if ctx.request:
            body = ctx.request.get_json(force=True, silent=True) or {}
            # Body may be {"params": {...}} (agent protocol) or flat — unwrap if wrapped.
            params = body.get("params", body) if isinstance(body.get("params"), dict) else body

        headers = {
            "Authorization":  f"Bearer {token}",
            "X-Agent-ID":     ctx.s2_agent_id or "",
            "X-Agent-Sub":    ctx.s2_agent_wimse_uri or "",
            "X-Trust-Level":  ctx.s2_trust_level or "",
            "X-Request-ID":   ctx.request_id or "",
        }

        try:
            routes = self.config.get("tool_routes", {})
            route = routes.get(ctx.tool_name)

            if route:
                resp = self._dispatch_route(route, ctx.s7_server_url, params, headers, verify, timeout)
            else:
                # Generic fallback for non-routed tools (ZeroID framework tools)
                resp = _req.post(
                    f"{ctx.s7_server_url}/tools/{ctx.tool_name}",
                    json={"params": params},
                    headers=headers, verify=verify, timeout=timeout,
                )

            ctx.s9_mcp_response = resp.json()
            ctx.s9_mcp_status = resp.status_code

        except _req.exceptions.Timeout:
            ctx.s9_mcp_response = {"error": f"Timeout ({timeout}s)"}
            ctx.s9_mcp_status = 504
        except Exception as e:
            ctx.s9_mcp_response = {"error": str(e)}
            ctx.s9_mcp_status = 502

        ctx.s9_elapsed_ms = ctx.elapsed_ms()
        return "CONTINUE"

    def _dispatch_route(self, route, base_url, params, headers, verify, timeout):
        """Build the downstream URL and call MCP REST with the correct HTTP method."""
        method = route["method"].upper()
        path_template = route["path"]

        # Substitute path params; track which keys were consumed
        path_param_keys = set(re.findall(r"\{(\w+)\}", path_template))
        path = path_template
        for key in path_param_keys:
            path = path.replace(f"{{{key}}}", str(params.get(key, "")))
        url = f"{base_url}{path}"

        # Remaining params go into query string (GET) or body (POST/PUT)
        body_params = {k: v for k, v in params.items() if k not in path_param_keys}

        if method == "GET":
            return _req.get(url, params=body_params or None,
                            headers=headers, verify=verify, timeout=timeout)
        elif method == "POST":
            return _req.post(url, json=body_params,
                             headers=headers, verify=verify, timeout=timeout)
        elif method == "PUT":
            return _req.put(url, json=body_params,
                            headers=headers, verify=verify, timeout=timeout)
        elif method == "DELETE":
            return _req.delete(url, headers=headers, verify=verify, timeout=timeout)
        else:
            return _req.request(method, url, json=body_params,
                                headers=headers, verify=verify, timeout=timeout)
