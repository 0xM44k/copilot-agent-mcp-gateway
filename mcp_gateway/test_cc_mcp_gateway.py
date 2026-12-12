"""Integration tests for cc_mcp_gateway.py — CC MCP Gateway FSM overrides.

Exercises S1 (SPIFFE/WIMSE JWT validation), S7 (tool-to-service routing), and
S9 (JSON-RPC 1.0 forwarding) without requiring mcp-store-db, BEnd_DB_Svcs, or
the MCP Server to be running.

MariaDB is mocked so the FSMEngine enters READY state. S9 HTTP calls are mocked
per-test to return a fake JSON-RPC 1.0 success response.

JWTs are signed with the real agent private keys loaded from init.json so that
S1 RS256 signature verification passes end-to-end.

Run:
    pytest mcp_gateway/test_cc_mcp_gateway.py -v
"""

import importlib
import json
import os
import sys
import time
from unittest.mock import MagicMock, patch

import jwt as _pyjwt
import pytest
from cryptography.hazmat.primitives.serialization import load_pem_private_key

# ── path setup ────────────────────────────────────────────────────────────────

GATEWAY_DIR  = os.path.dirname(os.path.abspath(__file__))
PROJECT_ROOT = os.path.dirname(GATEWAY_DIR)
sys.path.insert(0, PROJECT_ROOT)
sys.path.insert(0, GATEWAY_DIR)

# ── Load init.json and agent private keys ─────────────────────────────────────

_init_path = os.path.join(PROJECT_ROOT, "init.json")
if not os.path.exists(_init_path):
    _init_path = os.path.join(PROJECT_ROOT, "init.json.example")
with open(_init_path) as _fj:
    _INIT = json.load(_fj)

_PRIVATE_KEYS: dict = {}
for _agent_name, _cfg in _INIT["agents"].items():
    _key_path = os.path.join(PROJECT_ROOT, _cfg["key"])
    try:
        with open(_key_path, "rb") as _f:
            _PRIVATE_KEYS[_cfg["spiffe_uri"]] = load_pem_private_key(_f.read(), password=None)
    except Exception as exc:
        print(f"WARNING: could not load key for {_cfg['spiffe_uri']}: {exc}")

# ── JWT helpers ───────────────────────────────────────────────────────────────

AGENT_SUB   = _INIT["agents"]["supplier-change-agent"]["spiffe_uri"]
AUTO_SUB    = _INIT["agents"]["cc-autonomous-agent"]["spiffe_uri"]
COPILOT_AGENT_SUB = _INIT["agents"]["saasappw-agent"]["spiffe_uri"]
BAD_SUB     = "https://evil.com/not-a-spiffe-uri"
UNKNOWN_SUB = f"spiffe://{_INIT['trust_domain']}/cloudconnector-poc/agent/unknown-agent"
OBO_ACT     = {"sub": "james.rose@yellowholeorg.com", "groups": ["cc-api", "cc-db"]}
AGENT_ISS   = f"spiffe://{_INIT['trust_domain']}/cloudconnector-poc/sts"
GATEWAY_AUD = "mcp-gateway"


def _jwt(sub, act=None, trust_level="first_party", iss=AGENT_ISS, aud=GATEWAY_AUD):
    """Build a real RS256-signed JWT using the agent private key from init.json.

    For unrecognised subs (BAD_SUB, UNKNOWN_SUB) no key is available, so the
    token is structurally valid but unsigned — S1 rejects these before reaching
    signature verification (wrong SPIFFE prefix or not in allowlist).
    """
    now = int(time.time())
    claims = {
        "sub": sub,
        "iss": iss,
        "aud": aud,
        "trust_level": trust_level,
        "iat": now,
        "exp": now + 300,
    }
    if act:
        claims["act"] = act
    key = _PRIVATE_KEYS.get(sub)
    if key:
        return _pyjwt.encode(claims, key, algorithm="RS256")
    # Fallback for bad/unknown subs — S1 rejects on SPIFFE check before sig verify
    import base64
    hdr = base64.urlsafe_b64encode(b'{"alg":"RS256","typ":"JWT"}').rstrip(b"=").decode()
    payload = base64.urlsafe_b64encode(json.dumps(claims).encode()).rstrip(b"=").decode()
    return f"{hdr}.{payload}.unsigned"


def _bearer(sub, act=None):
    return {"Authorization": f"Bearer {_jwt(sub, act)}"}


def _mcp_ok(data=None):
    """Fake JSON-RPC 1.0 success response from MCP Server."""
    mock = MagicMock()
    mock.status_code = 200
    mock.json.return_value = {
        "result": {"ok": True, "data": data or {}},
        "error": None,
        "id": 1,
    }
    return mock


# ── fixtures ──────────────────────────────────────────────────────────────────

@pytest.fixture(scope="session")
def gw():
    """Import cc_mcp_gateway with MariaDB mocked so FSMEngine enters READY state.

    connect_mariadb is patched to return a MagicMock (truthy) before the module
    is loaded.  PostgreSQL has no config section → returns 'ZEROID_API' string
    (truthy) immediately.  Both conditions satisfied → engine_state = 'READY'.
    """
    mock_conn = MagicMock()
    mock_conn.cursor.return_value.fetchone.return_value = None
    with patch("mcp_gateway.mcp_fsm_engine.connect_mariadb", return_value=mock_conn):
        import cc_mcp_gateway as _gw
        importlib.reload(_gw)
        yield _gw


@pytest.fixture(scope="function")
def client(gw):
    gw.app.config["TESTING"] = True
    with gw.app.test_client() as c:
        yield c


# ── TestHealth ────────────────────────────────────────────────────────────────

class TestHealth:
    def test_ok_when_ready(self, client):
        r = client.get("/health")
        assert r.status_code == 200
        body = r.get_json()
        assert body["status"] == "ok"
        assert body["engine_state"] == "READY"

    def test_servers_lists_mcp_server(self, client):
        r = client.get("/health")
        body = r.get_json()
        assert "mcp-server" in body["servers"]

    def test_fsm_states_present(self, client):
        r = client.get("/health")
        body = r.get_json()
        assert "fsm_states" in body


# ── TestToolsDiscover ─────────────────────────────────────────────────────────

class TestToolsDiscover:
    def test_returns_all_tools_including_assess(self, client):
        r = client.post("/mcp/cc", json={"method": "tools/list", "id": 1})
        assert r.status_code == 200
        tools = r.get_json()["result"]["tools"]
        names = {t["name"] for t in tools}
        assert names == {
            "get_part", "change_supplier", "get_qualified_suppliers",
            "get_where_used", "get_inventory", "get_dependencies",
            "get_supplier_options", "reorder",
            "assess_supplier_change_risk", "assess_reorder_risk",
        }

    def test_assess_tools_are_read_only_schemas(self, client):
        r = client.post("/mcp/cc", json={"method": "tools/list", "id": 1})
        by_name = {t["name"]: t for t in r.get_json()["result"]["tools"]}
        for name in ("assess_supplier_change_risk", "assess_reorder_risk"):
            assert name in by_name
            schema = by_name[name]["inputSchema"]
            assert "part_number" in (schema.get("properties") or {})

    def test_each_tool_has_input_schema(self, client):
        r = client.post("/mcp/cc", json={"method": "tools/list", "id": 1})
        for tool in r.get_json()["result"]["tools"]:
            assert "inputSchema" in tool

    def test_unknown_method_returns_404(self, client):
        r = client.post("/mcp/cc", json={"method": "tools/call", "id": 1})
        assert r.status_code == 404


# ── TestS1Security ────────────────────────────────────────────────────────────

class TestS1Security:
    def test_no_token_returns_401(self, client):
        r = client.post(
            "/tools/get_part",
            json={"params": {"part_number": "CC-API-001"}},
        )
        assert r.status_code == 401

    def test_non_spiffe_sub_returns_403(self, client):
        r = client.post(
            "/tools/get_part",
            json={"params": {"part_number": "CC-API-001"}},
            headers=_bearer(BAD_SUB),
        )
        assert r.status_code == 403

    def test_unknown_agent_returns_403(self, client):
        r = client.post(
            "/tools/get_part",
            json={"params": {"part_number": "CC-API-001"}},
            headers=_bearer(UNKNOWN_SUB),
        )
        assert r.status_code == 403

    def test_supplier_change_agent_passes_s1(self, client):
        with patch("cc_s09_reverse_proxy.requests.post", return_value=_mcp_ok()):
            r = client.post(
                "/tools/get_part",
                json={"params": {"part_number": "CC-API-001"}},
                headers=_bearer(AGENT_SUB, act=OBO_ACT),
            )
        assert r.status_code not in (401, 403)

    def test_autonomous_agent_passes_s1(self, client):
        with patch("cc_s09_reverse_proxy.requests.post", return_value=_mcp_ok()):
            r = client.post(
                "/tools/get_inventory",
                json={"params": {"part_number": "CC-API-001"}},
                headers=_bearer(AUTO_SUB),
            )
        assert r.status_code not in (401, 403)

    def test_obo_agent_with_act_passes_s1(self, client):
        act = {"sub": "james.rose@yellowholeorg.com", "groups": ["cc-db"]}
        with patch("cc_s09_reverse_proxy.requests.post", return_value=_mcp_ok()):
            r = client.post(
                "/tools/get_qualified_suppliers",
                json={"params": {"part_number": "CC-API-001"}},
                headers=_bearer(AGENT_SUB, act=act),
            )
        assert r.status_code not in (401, 403)


# ── TestS7Routing ─────────────────────────────────────────────────────────────

class TestS7Routing:
    def _call(self, client, tool):
        with patch("cc_s09_reverse_proxy.requests.post", return_value=_mcp_ok()):
            return client.post(
                f"/tools/{tool}",
                json={"params": {"part_number": "CC-API-001"}},
                headers=_bearer(AGENT_SUB, act=OBO_ACT),
            )

    def test_get_part_routed_to_mcp_api(self, client):
        r = self._call(client, "get_part")
        assert r.get_json()["service"] == "mcp-api"

    def test_change_supplier_routed_to_mcp_api(self, client):
        r = self._call(client, "change_supplier")
        assert r.get_json()["service"] == "mcp-api"

    def test_reorder_routed_to_mcp_api(self, client):
        r = self._call(client, "reorder")
        assert r.get_json()["service"] == "mcp-api"

    def test_get_supplier_options_routed_to_mcp_api(self, client):
        r = self._call(client, "get_supplier_options")
        assert r.get_json()["service"] == "mcp-api"

    def test_get_qualified_suppliers_routed_to_mcp_db(self, client):
        r = self._call(client, "get_qualified_suppliers")
        assert r.get_json()["service"] == "mcp-db"

    def test_get_where_used_routed_to_mcp_db(self, client):
        r = self._call(client, "get_where_used")
        assert r.get_json()["service"] == "mcp-db"

    def test_get_inventory_routed_to_mcp_db(self, client):
        r = self._call(client, "get_inventory")
        assert r.get_json()["service"] == "mcp-db"

    def test_get_dependencies_routed_to_mcp_db(self, client):
        r = self._call(client, "get_dependencies")
        assert r.get_json()["service"] == "mcp-db"


# ── TestS9Proxy ───────────────────────────────────────────────────────────────

class TestS9Proxy:
    def _captured_call(self, client, tool, params=None):
        """Make a tool call and return (response, captured_post_kwargs)."""
        body_params = params or {"part_number": "CC-API-001"}
        with patch("cc_s09_reverse_proxy.requests.post", return_value=_mcp_ok()) as mock_post:
            r = client.post(
                f"/tools/{tool}",
                json={"params": body_params},
                headers=_bearer(AGENT_SUB, act=OBO_ACT),
            )
            return r, mock_post.call_args

    def test_method_is_tools_call(self, client):
        _, call = self._captured_call(client, "get_part")
        assert call[1]["json"]["method"] == "tools/call"

    def test_params0_is_mcp_api_for_get_part(self, client):
        _, call = self._captured_call(client, "get_part")
        assert call[1]["json"]["params"][0] == "mcp-api"

    def test_params0_is_mcp_db_for_get_inventory(self, client):
        _, call = self._captured_call(client, "get_inventory")
        assert call[1]["json"]["params"][0] == "mcp-db"

    def test_params1_contains_tool_name(self, client):
        _, call = self._captured_call(client, "get_qualified_suppliers")
        assert call[1]["json"]["params"][1]["tool"] == "get_qualified_suppliers"

    def test_params1_contains_caller_args(self, client):
        _, call = self._captured_call(client, "get_part", params={"part_number": "CC-COMP-007"})
        assert call[1]["json"]["params"][1]["part_number"] == "CC-COMP-007"

    def test_posts_to_mcp_server_rpc_url(self, client):
        _, call = self._captured_call(client, "get_part")
        url = call[0][0]
        assert url.endswith("/rpc")
        assert "8100" in url

    def test_response_contains_mcp_result(self, client):
        r, _ = self._captured_call(client, "get_part")
        body = r.get_json()
        assert "response" in body
        assert body["tool"] == "get_part"


# ── TestAudit ─────────────────────────────────────────────────────────────────

class TestAudit:
    def test_audit_endpoint_shape(self, client):
        with patch("cc_s09_reverse_proxy.requests.post", return_value=_mcp_ok()):
            client.post(
                "/tools/get_part",
                json={"params": {"part_number": "CC-API-001"}},
                headers=_bearer(AGENT_SUB, act=OBO_ACT),
            )
        r = client.get("/audit")
        assert r.status_code == 200
        body = r.get_json()
        assert "entries" in body
        assert "call_counts" in body
        assert "total" in body

    def test_audit_entry_has_required_fields(self, client):
        with patch("cc_s09_reverse_proxy.requests.post", return_value=_mcp_ok()):
            client.post(
                "/tools/get_where_used",
                json={"params": {"part_number": "CC-API-001"}},
                headers=_bearer(AGENT_SUB, act=OBO_ACT),
            )
        body = client.get("/audit").get_json()
        if body["entries"]:
            entry = body["entries"][0]
            for field in ("ts", "tool", "service", "rpc_id", "status", "ms", "agent"):
                assert field in entry


# ── TestMetrics ───────────────────────────────────────────────────────────────

class TestMetrics:
    def test_metrics_accessible(self, client):
        r = client.get("/metrics")
        assert r.status_code == 200

    def test_metrics_has_request_key(self, client):
        r = client.get("/metrics")
        assert "request" in r.get_json()


# ── TestProcessEndpoint ───────────────────────────────────────────────────────

class TestProcessEndpoint:
    def test_missing_tool_returns_400(self, client):
        r = client.post("/process", json={})
        assert r.status_code == 400

    def test_empty_tool_name_returns_400(self, client):
        r = client.post("/process", json={"tool": ""})
        assert r.status_code == 400

    def test_valid_call_dispatches(self, client):
        with patch("cc_s09_reverse_proxy.requests.post", return_value=_mcp_ok()):
            r = client.post(
                "/process",
                json={"tool": "get_inventory", "params": {"part_number": "CC-API-001"}},
                headers=_bearer(AGENT_SUB, act=OBO_ACT),
            )
        assert r.status_code not in (400, 401, 403)
        assert r.get_json()["tool"] == "get_inventory"
