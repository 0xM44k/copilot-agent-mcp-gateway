"""Integration tests for mcp_db_service.py and mcp_api_service.py.

Connects to the REAL cloud_connector_db running in the BEnd_DB_Svcs Docker
container (127.0.0.1:3309).  No mocking — every assertion reflects live data.

Pre-requisite:
    docker compose -f compose/docker-compose-db-service.yml up -d

Run:
    pytest mcp_services/test_mcp_services.py -v
"""

import os
import sys

# Point both services at the real BEnd_DB_Svcs container before any imports.
os.environ["DB_HOST"] = "127.0.0.1"
os.environ["DB_PORT"] = "3309"
os.environ["DB_USER"] = "clouduser"
os.environ["DB_PASS"] = "cloudpass"
os.environ["DB_NAME"] = "cloud_connector_db"

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))


# ─────────────────────────────────────────────────────────────────────────────
# Fixtures
# ─────────────────────────────────────────────────────────────────────────────

@pytest.fixture(scope="function")
def db_client():
    import mcp_db_service as svc
    svc.app.config["TESTING"] = True
    with svc.app.test_client() as c:
        yield c


@pytest.fixture(scope="function")
def api_client():
    import mcp_api_service as svc
    svc.app.config["TESTING"] = True
    with svc.app.test_client() as c:
        yield c, svc


# ─────────────────────────────────────────────────────────────────────────────
# DB Service — Health
# ─────────────────────────────────────────────────────────────────────────────

class TestDbHealth:
    def test_health_ok(self, db_client):
        r = db_client.get("/health")
        assert r.status_code == 200
        body = r.get_json()
        assert body["status"] == "ok"
        assert body["service"] == "mcp-db"


# ─────────────────────────────────────────────────────────────────────────────
# UC3 — Qualified Suppliers
# init.sql seeds CC-API-001 with 3 suppliers:
#   CloudParts Inc (primary, rating 3.5, price 99.00)
#   TechParts Ltd  (rating 4.8, price 87.50)
#   NetSys Global  (rating 3.8, price 105.00)
# ─────────────────────────────────────────────────────────────────────────────

class TestUc3QualifiedSuppliers:
    def test_returns_three_suppliers(self, db_client):
        r = db_client.get("/uc3/qualified-suppliers/CC-API-001")
        assert r.status_code == 200
        body = r.get_json()
        assert body["ok"] is True
        assert len(body["data"]["suppliers"]) == 3

    def test_primary_supplier_first(self, db_client):
        r = db_client.get("/uc3/qualified-suppliers/CC-API-001")
        suppliers = r.get_json()["data"]["suppliers"]
        assert suppliers[0]["supplier_name"] == "CloudParts Inc"
        assert suppliers[0]["is_primary"] == 1

    def test_non_primary_ordered_by_rating(self, db_client):
        r = db_client.get("/uc3/qualified-suppliers/CC-API-001")
        suppliers = r.get_json()["data"]["suppliers"]
        names = [s["supplier_name"] for s in suppliers]
        # TechParts Ltd (4.8) before NetSys Global (3.8)
        assert names.index("TechParts Ltd") < names.index("NetSys Global")

    def test_not_found_returns_404(self, db_client):
        r = db_client.get("/uc3/qualified-suppliers/DOES-NOT-EXIST")
        assert r.status_code == 404
        assert r.get_json()["ok"] is False


# ─────────────────────────────────────────────────────────────────────────────
# UC3 — Where Used
# CC-API-001 appears in 3 products, all with risk_score=1 → safety_critical=True
# total annual volume: 1200 + 2400 + 1800 = 5400
# ─────────────────────────────────────────────────────────────────────────────

class TestUc3WhereUsed:
    def test_high_risk_three_products(self, db_client):
        r = db_client.get("/uc3/where-used/CC-API-001")
        assert r.status_code == 200
        data = r.get_json()["data"]
        assert data["product_count"] == 3
        assert data["risk_level"] == "HIGH"
        assert data["safety_critical"] is True

    def test_all_three_products_present(self, db_client):
        r = db_client.get("/uc3/where-used/CC-API-001")
        names = {p["product_name"] for p in r.get_json()["data"]["affected_products"]}
        assert names == {"CC-Data-Platform", "CC-Gateway-Stack", "CC-Messaging-Suite"}

    def test_total_annual_units(self, db_client):
        r = db_client.get("/uc3/where-used/CC-API-001")
        assert r.get_json()["data"]["total_annual_units"] == 5400

    def test_not_found_returns_404(self, db_client):
        r = db_client.get("/uc3/where-used/DOES-NOT-EXIST")
        assert r.status_code == 404


# ─────────────────────────────────────────────────────────────────────────────
# UC4 — Inventory
# CC-API-001: stock_on_hand=45, stock_on_order=0, reorder_point=20
# CC-DB-001:  stock_on_hand=8,  stock_on_order=20, reorder_point=15
# ─────────────────────────────────────────────────────────────────────────────

class TestUc4Inventory:
    def test_cc_api_001_stock_levels(self, db_client):
        r = db_client.get("/uc4/inventory/CC-API-001")
        assert r.status_code == 200
        data = r.get_json()["data"]
        assert data["part_number"] == "CC-API-001"
        assert data["stock_on_hand"] == 45
        assert data["stock_on_order"] == 0
        assert data["reorder_point"] == 20
        assert data["needs_reorder"] is False   # (45 + 0) > 20

    def test_cc_db_001_with_stock_on_order(self, db_client):
        r = db_client.get("/uc4/inventory/CC-DB-001")
        assert r.status_code == 200
        data = r.get_json()["data"]
        assert data["stock_on_hand"] == 8
        assert data["stock_on_order"] == 20
        assert data["needs_reorder"] is False   # (8 + 20) > 15

    def test_not_found_returns_404(self, db_client):
        r = db_client.get("/uc4/inventory/DOES-NOT-EXIST")
        assert r.status_code == 404


# ─────────────────────────────────────────────────────────────────────────────
# UC4 — Dependencies
# ─────────────────────────────────────────────────────────────────────────────

class TestUc4Dependencies:
    def test_cc_api_001_three_products(self, db_client):
        r = db_client.get("/uc4/dependencies/CC-API-001")
        assert r.status_code == 200
        data = r.get_json()["data"]
        assert data["product_count"] == 3
        assert data["total_annual_units"] == 5400
        assert len(data["products"]) == 3

    def test_not_found_returns_404(self, db_client):
        r = db_client.get("/uc4/dependencies/NOPE")
        assert r.status_code == 404


# ─────────────────────────────────────────────────────────────────────────────
# API Service — Health
# ─────────────────────────────────────────────────────────────────────────────

class TestApiHealth:
    def test_health_ok(self, api_client):
        client, _ = api_client
        r = client.get("/health")
        assert r.status_code == 200
        body = r.get_json()
        assert body["status"] == "ok"
        assert body["service"] == "mcp-api"


# ─────────────────────────────────────────────────────────────────────────────
# UC3 — Get Part
# ─────────────────────────────────────────────────────────────────────────────

class TestUc3GetPart:
    def test_part_with_primary_supplier(self, api_client):
        client, _ = api_client
        r = client.get("/uc3/part/CC-API-001")
        assert r.status_code == 200
        data = r.get_json()["data"]
        assert data["part_number"] == "CC-API-001"
        assert data["primary_supplier"]["supplier_name"] == "CloudParts Inc"
        assert data["primary_supplier"]["unit_price"] == 99.0

    def test_not_found_returns_404(self, api_client):
        client, _ = api_client
        r = client.get("/uc3/part/DOES-NOT-EXIST")
        assert r.status_code == 404


# ─────────────────────────────────────────────────────────────────────────────
# UC3 — Change Supplier  (mutating — restores state at end)
# CloudParts Inc → TechParts Ltd → CloudParts Inc
# ─────────────────────────────────────────────────────────────────────────────

class TestUc3ChangeSupplier:
    def test_change_cloudparts_to_techparts(self, api_client):
        client, _ = api_client
        r = client.post("/uc3/change-supplier/CC-API-001", json={
            "new_supplier_name": "TechParts Ltd",
            "decision_type":     "human",
            "decision_by":       "james.rose@yellowholeorg.com",
            "risk_level":        "HIGH",
            "product_count":     3,
            "cost_delta_pct":    -11.6,
            "notes":             "Integration test",
        })
        assert r.status_code == 200
        data = r.get_json()["data"]
        assert data["old_supplier"] == "CloudParts Inc"
        assert data["new_supplier"] == "TechParts Ltd"
        assert data["audit_id"] > 0

    def test_primary_supplier_updated_in_db(self, api_client):
        client, _ = api_client
        r = client.get("/uc3/part/CC-API-001")
        assert r.get_json()["data"]["primary_supplier"]["supplier_name"] == "TechParts Ltd"

    def test_reject_same_supplier_again(self, api_client):
        client, _ = api_client
        r = client.post("/uc3/change-supplier/CC-API-001", json={
            "new_supplier_name": "TechParts Ltd",
            "decision_type":     "human",
            "decision_by":       "james.rose@yellowholeorg.com",
            "risk_level":        "HIGH",
        })
        assert r.status_code == 400
        assert r.get_json()["ok"] is False

    def test_reject_supplier_not_linked_to_part(self, api_client):
        client, _ = api_client
        r = client.post("/uc3/change-supplier/CC-API-001", json={
            "new_supplier_name": "NoSuchSupplier Ltd",
            "decision_type":     "human",
            "decision_by":       "james.rose@yellowholeorg.com",
            "risk_level":        "HIGH",
        })
        assert r.status_code == 404

    def test_reject_invalid_decision_type(self, api_client):
        client, _ = api_client
        r = client.post("/uc3/change-supplier/CC-API-001", json={
            "new_supplier_name": "CloudParts Inc",
            "decision_type":     "magic",
            "decision_by":       "james.rose@yellowholeorg.com",
            "risk_level":        "HIGH",
        })
        assert r.status_code == 400

    def test_refuse_automated_write_when_db_severity_not_low(self, api_client):
        """Adapter recomputes severity from DB; MED/HIGH cannot use decision_type=automated."""
        client, _ = api_client
        # After prior tests primary is TechParts; attempt automated change back would
        # still be refused if live severity is not LOW (CC-API-001 is multi-product).
        r = client.post("/uc3/change-supplier/CC-API-001", json={
            "new_supplier_name": "CloudParts Inc",
            "decision_type":     "automated",
            "decision_by":       "agent@test",
            "risk_level":        "LOW",  # client claim ignored
        })
        assert r.status_code == 403
        body = r.get_json()
        assert body.get("ok") is False
        assert "human" in (body.get("error") or "").lower() or "risk_level" in (body.get("error") or "").lower()

    def test_restore_cloudparts_as_primary(self, api_client):
        client, _ = api_client
        r = client.post("/uc3/change-supplier/CC-API-001", json={
            "new_supplier_name": "CloudParts Inc",
            "decision_type":     "human",
            "decision_by":       "test-restore@yellowholeorg.com",
            "risk_level":        "HIGH",
            "notes":             "Restore after integration test",
        })
        assert r.status_code == 200
        assert r.get_json()["data"]["new_supplier"] == "CloudParts Inc"


# ─────────────────────────────────────────────────────────────────────────────
# UC4 — Supplier Options
# ─────────────────────────────────────────────────────────────────────────────

class TestUc4SupplierOptions:
    def test_cc_api_001_two_qualified_suppliers(self, api_client):
        # NetSys Global has certification_status='Pending' so is excluded
        client, _ = api_client
        r = client.get("/uc4/supplier-options/CC-API-001")
        assert r.status_code == 200
        data = r.get_json()["data"]
        assert len(data["suppliers"]) == 2
        assert data["suppliers"][0]["supplier_name"] == "CloudParts Inc"

    def test_not_found_returns_404(self, api_client):
        client, _ = api_client
        r = client.get("/uc4/supplier-options/NOPE")
        assert r.status_code == 404


# ─────────────────────────────────────────────────────────────────────────────
# UC4 — Reorder  (mutating — resets stock_on_order after test)
# TechParts Ltd min_order_qty=5, unit_price=87.50
# ─────────────────────────────────────────────────────────────────────────────

class TestUc4Reorder:
    def test_place_reorder_50_units(self, api_client):
        client, _ = api_client
        r = client.post("/uc4/reorder/CC-API-001", json={
            "supplier_name":  "TechParts Ltd",
            "order_qty":      50,
            "requested_by":   "james.rose@yellowholeorg.com",
            "po_reference":   "PO-INT-TEST-001",
        })
        assert r.status_code == 200
        data = r.get_json()["data"]
        assert data["reorder_id"] > 0
        assert data["order_qty"] == 50
        assert data["unit_price"] == 87.5
        assert abs(data["total_cost"] - 4375.0) < 0.01
        assert data["status"] == "pending"

    def test_stock_on_order_incremented(self, db_client):
        r = db_client.get("/uc4/inventory/CC-API-001")
        data = r.get_json()["data"]
        assert data["stock_on_order"] == 50

    def test_reject_order_qty_zero(self, api_client):
        client, _ = api_client
        r = client.post("/uc4/reorder/CC-API-001", json={
            "supplier_name": "TechParts Ltd",
            "order_qty":     0,
            "requested_by":  "james.rose@yellowholeorg.com",
        })
        assert r.status_code == 400

    def test_reject_below_minimum_order_qty(self, api_client):
        # CloudParts Inc min_order_qty=10; ordering 3 should fail
        client, _ = api_client
        r = client.post("/uc4/reorder/CC-API-001", json={
            "supplier_name": "CloudParts Inc",
            "order_qty":     3,
            "requested_by":  "james.rose@yellowholeorg.com",
        })
        assert r.status_code == 400
        assert "minimum" in r.get_json()["error"].lower()

    def test_reject_unknown_supplier(self, api_client):
        client, _ = api_client
        r = client.post("/uc4/reorder/CC-API-001", json={
            "supplier_name": "Ghost Supplier Co",
            "order_qty":     10,
            "requested_by":  "james.rose@yellowholeorg.com",
        })
        assert r.status_code == 404

    def test_restore_stock_on_order(self, api_client):
        _, svc = api_client
        with svc._conn() as db, db.cursor() as cur:
            cur.execute(
                "UPDATE pr_inventory SET stock_on_order=0 WHERE part_number='CC-API-001'"
            )
            db.commit()
        # Verify restored
        with svc._conn() as db, db.cursor() as cur:
            cur.execute(
                "SELECT stock_on_order FROM pr_inventory WHERE part_number='CC-API-001'"
            )
            row = cur.fetchone()
        assert row["stock_on_order"] == 0
