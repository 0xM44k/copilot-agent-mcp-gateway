"""CC override: S7_DISCOVER — routes CC tools to the MCP Server.

All UC3 and UC4 tool calls are routed to the single MCP Server endpoint
(:8100/rpc). S7 also records which MCP Service owns the tool (mcp-db or
mcp-api) so that S9 can build the correct JSON-RPC 1.0 params[0].

Tool-to-service mapping is read from config key 'tool_routes'.
"""

import logging
from mcp_gateway.modules.s07_service_discovery import ServiceDiscoveryState

log = logging.getLogger("cc.s07")


class CcServiceDiscoveryState(ServiceDiscoveryState):
    STATE_NAME = "S7_DISCOVER"
    ROLE = "CC Service Discovery"

    def execute(self, ctx, state_config):
        result = super().execute(ctx, state_config)
        if result != "CONTINUE":
            log.warning("S7: REJECT  tool=%s  error=%s", ctx.tool_name, ctx.error)
            return result

        # Record which MCP service owns this tool for S9 (JSON-RPC params[0])
        tool_routes = self.config.get("tool_routes", {})
        mcp_service = tool_routes.get(ctx.tool_name, "mcp-db")
        ctx.cc_mcp_service = mcp_service

        log.debug(
            "S7: tool=%s → mcp_service=%s  server=%s  url=%s",
            ctx.tool_name, mcp_service, ctx.s7_server_id, ctx.s7_server_url,
        )
        return "CONTINUE"
