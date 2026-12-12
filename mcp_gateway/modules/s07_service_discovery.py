"""State S7_DISCOVER: Service Discovery + Tool Router."""
import time
import logging
from .base_state import BaseState

log = logging.getLogger("fsm.s07")

class ServiceDiscoveryState(BaseState):
    STATE_NAME = "S7_DISCOVER"
    ROLE = "Service Discovery"

    def __init__(self, config, store=None):
        super().__init__(config, store)
        self._registry = {}
        self._tool_map = {}
        self._init_from_config()

    def _init_from_config(self):
        servers = self.config.get("mcp_servers", {})
        for sid, s in servers.items():
            self._registry[sid] = {"url": s.get("url",""), "tools": s.get("tools",[]),
                                   "healthy": True, "last_heartbeat": time.time()}
            for tool in s.get("tools", []):
                self._tool_map[tool] = sid
        # Persist to MariaDB
        self._sync_registry_to_store()

    def execute(self, ctx, state_config):
        tool = ctx.tool_name
        if not tool:
            ctx.error = "No tool specified"
            ctx.error_code = 400
            return "REJECT"
        server_id = self._tool_map.get(tool)
        if not server_id:
            ctx.error = f"Unknown tool: {tool}"
            ctx.error_code = 404
            return "REJECT"
        server = self._registry.get(server_id)
        if not server or not server["healthy"]:
            ctx.error = f"Server unavailable: {server_id}"
            ctx.error_code = 503
            return "REJECT"
        ctx.s7_server_id = server_id
        ctx.s7_server_url = server["url"]
        ctx.s7_routing_source = "static"
        # Resolve tool type for scope
        for ts in self.config.get("tool_schemas", []):
            if ts.get("name") == tool:
                ctx.s7_tool_type = ts.get("type", "read")
                break
        ctx.s7_requested_scope = "tools:read tools:write" if ctx.s7_tool_type == "write" else "tools:read tools:execute"
        return "CONTINUE"

    def _lookup_tool(self, tool):
        return self._tool_map.get(tool)
    def _find_healthy_server(self, server_id):
        s = self._registry.get(server_id)
        return s if s and s["healthy"] else None
    def _failover(self, tool, failed_id):
        for sid, s in self._registry.items():
            if sid != failed_id and tool in s.get("tools",[]) and s["healthy"]:
                return sid
        return None
    def _resolve_tool_type(self, tool):
        for ts in self.config.get("tool_schemas", []):
            if ts.get("name") == tool:
                return ts.get("type", "read")
        return "read"
    def _determine_scope(self, tool_type):
        return "tools:read tools:write" if tool_type == "write" else "tools:read tools:execute"
    def _sync_registry_to_store(self):
        """Persist server registry and tool routing to MariaDB."""
        if not self.store or self.store == "STUB_MARIADB":
            return
        try:
            cur = self.store.cursor()
            for sid, s in self._registry.items():
                cur.execute("""INSERT INTO mcp_s7_server_registry
                    (server_id, url, status, last_heartbeat)
                    VALUES (%s, %s, 'healthy', CURRENT_TIMESTAMP)
                    ON DUPLICATE KEY UPDATE url=%s, status='healthy', last_heartbeat=CURRENT_TIMESTAMP""",
                    (sid, s["url"], s["url"]))
                for tool in s.get("tools", []):
                    tool_type = "read"
                    for ts in self.config.get("tool_schemas", []):
                        if ts.get("name") == tool:
                            tool_type = ts.get("type", "read")
                            break
                    cur.execute("""INSERT INTO mcp_s7_tool_routing
                        (tool_name, server_id, tool_type)
                        VALUES (%s, %s, %s)
                        ON DUPLICATE KEY UPDATE server_id=%s, tool_type=%s""",
                        (tool, sid, tool_type, sid, tool_type))
            self.store.commit()
            cur.close()
            self.log.info(f"S7: synced {len(self._registry)} servers, {len(self._tool_map)} tools to MariaDB")
        except Exception as e:
            self.log.warning(f"S7: registry sync failed: {e}")

    def get_registry(self):
        return dict(self._registry)
