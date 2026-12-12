"""Integration tests for mcp_server.py — JSON-RPC 1.0 router.

Starts real mcp_db_service (:7210) and mcp_api_service (:7211) subprocesses
backed by the live BEnd_DB_Svcs MariaDB container.  No mocking whatsoever.

Pre-requisites (handled automatically by conftest.py at project root):
    docker compose -f compose/docker-compose-db-service.yml up -d

Run:
    pytest mcp_server/test_mcp_server.py -v
"""

import os
import sys
import subprocess
import time

import pymysql
import pymysql.cursors
import pytest
import requests as _requests

# ── ports chosen to avoid conflicts with running services ─────────────────────
MCP_DB_PORT  = 7210   # :8200 taken by shared_chroma_db
MCP_API_PORT = 7211

SERVICES_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "mcp_services")

DB_ENV = {
    **os.environ,
    "DB_HOST": "127.0.0.1",
    "DB_PORT": "3309",
    "DB_USER": "clouduser",
    "DB_PASS": "cloudpass",
    "DB_NAME": "cloud_connector_db",
}

DB_CONN = dict(
    host="127.0.0.1", port=3309,
    user="clouduser", password="cloudpass",
    database="cloud_connector_db",
    cursorclass=pymysql.cursors.DictCursor,
)


def _wait_for(url: str, retries: int = 30, delay: float = 1.0) -> bool:
    for _ in range(retries):
        try:
            r = _requests.get(url, timeout=2)
            if r.status_code == 200:
                return True
        except Exception:
            pass
        time.sleep(delay)
    return False


# ─────────────────────────────────────────────────────────────────────────────
# Session fixtures
# ─────────────────────────────────────────────────────────────────────────────

@pytest.fixture(scope="session")
def mcp_services():
    """Start mcp_db_service and mcp_api_service as real subprocesses."""
    db_proc = subprocess.Popen(
        [sys.executable, "-m", "flask", "--app", "mcp_db_service", "run",
         "--host", "127.0.0.1", "--port", str(MCP_DB_PORT)],
        cwd=SERVICES_DIR,
        env={**DB_ENV, "FLASK_APP": "mcp_db_service"},
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    api_proc = subprocess.Popen(
        [sys.executable, "-m", "flask", "--app", "mcp_api_service", "run",
         "--host", "127.0.0.1", "--port", str(MCP_API_PORT)],
        cwd=SERVICES_DIR,
        env={**DB_ENV, "FLASK_APP": "mcp_api_service"},
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    assert _wait_for(f"http://127.0.0.1:{MCP_DB_PORT}/health"), \
        "mcp_db_service did not start within 30s"
    assert _wait_for(f"http://127.0.0.1:{MCP_API_PORT}/health"), \
        "mcp_api_service did not start within 30s"
    yield
    db_proc.terminate()
    api_proc.terminate()
    try:
        db_proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        db_proc.kill()
    try:
        api_proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        api_proc.kill()


@pytest.fixture(scope="session")
def srv_module(mcp_services):
    """Import mcp_server and patch its URL globals to the test subprocesses."""
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import mcp_server as srv
    srv._MCP_DB_URL  = f"http://127.0.0.1:{MCP_DB_PORT}"
    srv._MCP_API_URL = f"http://127.0.0.1:{MCP_API_PORT}"
    return srv


@pytest.fixture(scope="function")
def client(srv_module):
    """Fresh Flask test client for each test."""
    srv_module.app.config["TESTING"] = True
    with srv_module.app.test_client() as c:
        yield c


def _rpc(client, service, tool, extra=None, rpc_id=1):
    params = {"tool": tool}
    if extra:
        params.update(extra)
    return client.post("/rpc", json={
        "method": "tools/call",
        "params": [service, params],
        "id": rpc_id,
    })


# ─────────────────────────────────────────────────────────────────────────────
# Health
# ─────────────────────────────────────────────────────────────────────────────

class TestHealth:
    def test_all_services_ok(self, client, srv_module):
        r = client.get("/health")
        assert r.status_code == 200
        body = r.get_json()
        assert body["status"] == "ok"
        assert body["services"]["mcp-db"] == "ok"
        assert body["services"]["mcp-api"] == "ok"

    def test_degraded_when_db_unreachable(self, client, srv_module):
        saved = srv_module._MCP_DB_URL
        srv_module._MCP_DB_URL = "http://127.0.0.1:1"  # nothing listening here
        try:
            r = client.get("/health")
            assert r.status_code == 200
            body = r.get_json()
            assert body["status"] == "degraded"
            assert body["services"]["mcp-db"] == "unreachable"
        finally:
            srv_module._MCP_DB_URL = saved


# ─────────────────────────────────────────────────────────────────────────────
# JSON-RPC envelope validation
# ─────────────────────────────────────────────────────────────────────────────

class TestRpcEnvelope:
    def test_missing_method(self, client):
        r = client.post("/rpc", json={"id": 1})
        body = r.get_json()
        assert body["error"] is not None
        assert body["result"] is None
        assert body["id"] == 1

    def test_wrong_method(self, client):
        r = client.post("/rpc", json={"method": "tools/list", "params": [], "id": 2})
        body = r.get_json()
        assert body["error"]["code"] == -32601

    def test_params_not_list(self, client):
        r = client.post("/rpc", json={"method": "tools/call", "params": {}, "id": 3})
        body = r.get_json()
        assert body["error"]["code"] == -32602

    def test_params_too_short(self, client):
        r = client.post("/rpc", json={"method": "tools/call", "params": ["mcp-db"], "id": 4})
        body = r.get_json()
        assert body["error"]["code"] == -32602

    def test_missing_tool_name(self, client):
        r = client.post("/rpc", json={
            "method": "tools/call",
            "params": ["mcp-db", {"part_number": "CC-API-001"}],
            "id": 5,
        })
        body = r.get_json()
        assert body["error"]["code"] == -32602
        assert "tool name missing" in body["error"]["message"]

    def test_unknown_service(self, client):
        r = client.post("/rpc", json={
            "method": "tools/call",
            "params": ["mcp-xyz", {"tool": "do_thing"}],
            "id": 6,
        })
        body = r.get_json()
        assert body["error"] is not None
        assert "unknown service" in body["error"]["message"]

    def test_rpc_id_preserved(self, client):
        r = client.post("/rpc", json={
            "method": "tools/call",
            "params": ["mcp-db", {"tool": "get_inventory", "part_number": "CC-API-001"}],
            "id": 999,
        })
        assert r.get_json()["id"] == 999


# ─────────────────────────────────────────────────────────────────────────────
# mcp-db tools — live data assertions
# ─────────────────────────────────────────────────────────────────────────────

class TestDbTools:
    def test_get_qualified_suppliers(self, client):
        r = _rpc(client, "mcp-db", "get_qualified_suppliers",
                 {"part_number": "CC-API-001"})
        assert r.status_code == 200
        body = r.get_json()
        assert body["error"] is None
        data = body["result"]["data"]
        assert data["part_number"] == "CC-API-001"
        assert len(data["suppliers"]) == 3
        assert data["suppliers"][0]["supplier_name"] == "CloudParts Inc"

    def test_get_where_used(self, client):
        r = _rpc(client, "mcp-db", "get_where_used",
                 {"part_number": "CC-API-001"})
        assert r.status_code == 200
        data = r.get_json()["result"]["data"]
        assert data["product_count"] == 3
        assert data["risk_level"] == "HIGH"
        assert data["safety_critical"] is True
        assert data["total_annual_units"] == 5400

    def test_get_inventory(self, client):
        r = _rpc(client, "mcp-db", "get_inventory",
                 {"part_number": "CC-API-001"})
        assert r.status_code == 200
        data = r.get_json()["result"]["data"]
        assert data["stock_on_hand"] == 45
        assert data["reorder_point"] == 20
        assert data["needs_reorder"] is False

    def test_get_dependencies(self, client):
        r = _rpc(client, "mcp-db", "get_dependencies",
                 {"part_number": "CC-API-001"})
        assert r.status_code == 200
        data = r.get_json()["result"]["data"]
        assert data["product_count"] == 3
        assert data["total_annual_units"] == 5400

    def test_unknown_db_tool(self, client):
        r = _rpc(client, "mcp-db", "mystery_tool",
                 {"part_number": "CC-API-001"})
        body = r.get_json()
        assert body["error"] is not None
        assert "unknown mcp-db tool" in body["error"]["message"]

    def test_missing_part_number_returns_error(self, client):
        r = client.post("/rpc", json={
            "method": "tools/call",
            "params": ["mcp-db", {"tool": "get_inventory"}],
            "id": 10,
        })
        body = r.get_json()
        assert body["error"] is not None

    def test_unknown_part_number_returns_404(self, client):
        r = _rpc(client, "mcp-db", "get_inventory",
                 {"part_number": "DOES-NOT-EXIST"})
        assert r.status_code == 404
        assert r.get_json()["error"] is not None

    def test_service_unreachable_returns_502(self, client, srv_module):
        saved = srv_module._MCP_DB_URL
        srv_module._MCP_DB_URL = "http://127.0.0.1:1"
        try:
            r = _rpc(client, "mcp-db", "get_inventory",
                     {"part_number": "CC-API-001"})
            assert r.status_code == 502
            assert "unreachable" in r.get_json()["error"]["message"]
        finally:
            srv_module._MCP_DB_URL = saved


# ─────────────────────────────────────────────────────────────────────────────
# mcp-api tools — live data assertions
# ─────────────────────────────────────────────────────────────────────────────

class TestApiTools:
    def test_get_part(self, client):
        r = _rpc(client, "mcp-api", "get_part",
                 {"part_number": "CC-API-001"})
        assert r.status_code == 200
        data = r.get_json()["result"]["data"]
        assert data["part_number"] == "CC-API-001"
        assert data["primary_supplier"]["supplier_name"] == "CloudParts Inc"
        assert data["primary_supplier"]["unit_price"] == 99.0

    def test_get_part_not_found(self, client):
        r = _rpc(client, "mcp-api", "get_part",
                 {"part_number": "DOES-NOT-EXIST"})
        assert r.status_code == 404
        assert r.get_json()["error"] is not None

    def test_get_supplier_options(self, client):
        r = _rpc(client, "mcp-api", "get_supplier_options",
                 {"part_number": "CC-API-001"})
        assert r.status_code == 200
        data = r.get_json()["result"]["data"]
        # NetSys Global is Pending certification — only 2 qualify
        assert len(data["suppliers"]) == 2
        assert data["suppliers"][0]["supplier_name"] == "CloudParts Inc"

    def test_unknown_api_tool(self, client):
        r = _rpc(client, "mcp-api", "delete_everything",
                 {"part_number": "CC-API-001"})
        body = r.get_json()
        assert body["error"] is not None
        assert "unknown mcp-api tool" in body["error"]["message"]


# ─────────────────────────────────────────────────────────────────────────────
# mcp-api change_supplier — mutating, state restored at end
# ─────────────────────────────────────────────────────────────────────────────

class TestChangeSupplier:
    def test_change_cloudparts_to_techparts(self, client):
        r = _rpc(client, "mcp-api", "change_supplier", {
            "part_number":      "CC-API-001",
            "new_supplier_name": "TechParts Ltd",
            "decision_type":    "human",
            "decision_by":      "james.rose@yellowholeorg.com",
            "risk_level":       "HIGH",
            "product_count":    3,
            "cost_delta_pct":   -11.6,
            "notes":            "Integration test",
        })
        assert r.status_code == 200
        data = r.get_json()["result"]["data"]
        assert data["old_supplier"] == "CloudParts Inc"
        assert data["new_supplier"] == "TechParts Ltd"
        assert data["audit_id"] > 0

    def test_primary_supplier_updated(self, client):
        r = _rpc(client, "mcp-api", "get_part", {"part_number": "CC-API-001"})
        assert r.get_json()["result"]["data"]["primary_supplier"]["supplier_name"] == "TechParts Ltd"

    def test_reject_same_supplier(self, client):
        r = _rpc(client, "mcp-api", "change_supplier", {
            "part_number":      "CC-API-001",
            "new_supplier_name": "TechParts Ltd",
            "decision_type":    "human",
            "decision_by":      "james.rose@yellowholeorg.com",
            "risk_level":       "HIGH",
        })
        assert r.status_code == 400
        assert r.get_json()["error"] is not None

    def test_reject_unknown_supplier(self, client):
        r = _rpc(client, "mcp-api", "change_supplier", {
            "part_number":      "CC-API-001",
            "new_supplier_name": "NoSuchSupplier Ltd",
            "decision_type":    "human",
            "decision_by":      "james.rose@yellowholeorg.com",
            "risk_level":       "HIGH",
        })
        assert r.status_code == 404

    def test_reject_invalid_decision_type(self, client):
        r = _rpc(client, "mcp-api", "change_supplier", {
            "part_number":      "CC-API-001",
            "new_supplier_name": "CloudParts Inc",
            "decision_type":    "magic",
            "decision_by":      "james.rose@yellowholeorg.com",
            "risk_level":       "HIGH",
        })
        assert r.status_code == 400

    def test_restore_cloudparts_as_primary(self, client):
        r = _rpc(client, "mcp-api", "change_supplier", {
            "part_number":      "CC-API-001",
            "new_supplier_name": "CloudParts Inc",
            "decision_type":    "human",
            "decision_by":      "test-restore@yellowholeorg.com",
            "risk_level":       "HIGH",
            "notes":            "Restore after integration test",
        })
        assert r.status_code == 200
        assert r.get_json()["result"]["data"]["new_supplier"] == "CloudParts Inc"


# ─────────────────────────────────────────────────────────────────────────────
# mcp-api reorder — mutating, stock_on_order reset at end
# TechParts Ltd: min_order_qty=5, unit_price=87.50
# CloudParts Inc: min_order_qty=10
# ─────────────────────────────────────────────────────────────────────────────

class TestReorder:
    def test_place_reorder_50_units(self, client):
        r = _rpc(client, "mcp-api", "reorder", {
            "part_number":  "CC-API-001",
            "supplier_name": "TechParts Ltd",
            "order_qty":    50,
            "requested_by": "james.rose@yellowholeorg.com",
            "po_reference": "PO-INT-TEST-001",
        })
        assert r.status_code == 200
        data = r.get_json()["result"]["data"]
        assert data["reorder_id"] > 0
        assert data["order_qty"] == 50
        assert data["unit_price"] == 87.5
        assert abs(data["total_cost"] - 4375.0) < 0.01
        assert data["status"] == "pending"

    def test_stock_on_order_incremented(self, client):
        r = _rpc(client, "mcp-db", "get_inventory",
                 {"part_number": "CC-API-001"})
        data = r.get_json()["result"]["data"]
        assert data["stock_on_order"] == 50

    def test_reject_order_qty_zero(self, client):
        r = _rpc(client, "mcp-api", "reorder", {
            "part_number":  "CC-API-001",
            "supplier_name": "TechParts Ltd",
            "order_qty":    0,
            "requested_by": "james.rose@yellowholeorg.com",
        })
        assert r.status_code == 400

    def test_reject_below_minimum_order_qty(self, client):
        r = _rpc(client, "mcp-api", "reorder", {
            "part_number":  "CC-API-001",
            "supplier_name": "CloudParts Inc",
            "order_qty":    3,
            "requested_by": "james.rose@yellowholeorg.com",
        })
        assert r.status_code == 400
        assert "minimum" in r.get_json()["error"]["message"].lower()

    def test_reject_unknown_supplier(self, client):
        r = _rpc(client, "mcp-api", "reorder", {
            "part_number":  "CC-API-001",
            "supplier_name": "Ghost Supplier Co",
            "order_qty":    10,
            "requested_by": "james.rose@yellowholeorg.com",
        })
        assert r.status_code == 404

    def test_restore_stock_on_order(self):
        with pymysql.connect(**DB_CONN) as db, db.cursor() as cur:
            cur.execute(
                "UPDATE pr_inventory SET stock_on_order=0 WHERE part_number='CC-API-001'"
            )
            db.commit()
        with pymysql.connect(**DB_CONN) as db, db.cursor() as cur:
            cur.execute(
                "SELECT stock_on_order FROM pr_inventory WHERE part_number='CC-API-001'"
            )
            row = cur.fetchone()
        assert row["stock_on_order"] == 0
