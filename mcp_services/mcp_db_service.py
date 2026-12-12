"""MCP DB Service — port 8200.

Thin Flask adapter that queries MariaDB (cloud_connector_db) directly.
Called by MCP Server (:8100) for read-only DB operations.

UC3 (Supplier Change):
  GET /uc3/qualified-suppliers/<part_number>  — ranked alternatives + certification
  GET /uc3/where-used/<part_number>           — per-product risk breakdown

UC4 (Parts Reorder):
  GET /uc4/inventory/<part_number>            — stock levels, reorder point
  GET /uc4/dependencies/<part_number>         — BOM product usage

GET /health
"""

import os
import logging
from decimal import Decimal
from datetime import datetime

import pymysql
import pymysql.cursors
from flask import Flask, jsonify, request

app = Flask(__name__)
logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(name)s] %(message)s")
log = logging.getLogger("mcp.db")

# ── DB config ─────────────────────────────────────────────────────────────────

DB_CFG = {
    "host":     os.environ.get("DB_HOST", "localhost"),
    "port":     int(os.environ.get("DB_PORT", "3306")),
    "user":     os.environ.get("DB_USER", "clouduser"),
    "password": os.environ.get("DB_PASS", "cloudpass"),
    "database": os.environ.get("DB_NAME", "cloud_connector_db"),
    "cursorclass": pymysql.cursors.DictCursor,
}


def _conn():
    return pymysql.connect(**DB_CFG)


def _serial(v):
    if isinstance(v, Decimal):
        return float(v)
    if isinstance(v, datetime):
        return v.isoformat()
    return v


def _clean(row):
    return {k: _serial(v) for k, v in row.items()}


def ok(data):
    return jsonify({"ok": True, "data": data})


def err(msg, code=400):
    return jsonify({"ok": False, "error": msg}), code


# ── UC3 endpoints ──────────────────────────────────────────────────────────────

@app.get("/uc3/qualified-suppliers/<part_number>")
def uc3_qualified_suppliers(part_number):
    """Return qualified alternative suppliers for a part, ranked by quality_rating."""
    try:
        with _conn() as db, db.cursor() as cur:
            cur.execute(
                "SELECT id FROM parts_inventory WHERE part_number=%s", (part_number,)
            )
            row = cur.fetchone()
            if not row:
                return err(f"part not found: {part_number}", 404)
            part_id = row["id"]

            cur.execute(
                """
                SELECT
                    s.name            AS supplier_name,
                    s.country,
                    s.rating          AS supplier_rating,
                    s.lead_time_days  AS supplier_lead_days,
                    ps.unit_price,
                    ps.lead_time_days,
                    ps.min_order_qty,
                    ps.is_primary,
                    ps.is_qualified,
                    ps.certification_status
                FROM part_suppliers ps
                JOIN suppliers s ON ps.supplier_id = s.id
                WHERE ps.part_id=%s AND ps.is_qualified=1
                ORDER BY ps.is_primary DESC, s.rating DESC
                """,
                (part_id,),
            )
            rows = [_clean(r) for r in cur.fetchall()]
    except Exception as exc:
        log.exception("uc3_qualified_suppliers error")
        return err(str(exc), 500)

    return ok({"part_number": part_number, "suppliers": rows})


@app.get("/uc3/where-used/<part_number>")
def uc3_where_used(part_number):
    """Return per-product impact breakdown for a part supplier change."""
    try:
        with _conn() as db, db.cursor() as cur:
            cur.execute(
                "SELECT id FROM parts_inventory WHERE part_number=%s", (part_number,)
            )
            row = cur.fetchone()
            if not row:
                return err(f"part not found: {part_number}", 404)
            part_id = row["id"]

            cur.execute(
                """
                SELECT
                    pr.product_name,
                    pp.qty_per_product,
                    pp.annual_volume,
                    pp.lead_time_impact,
                    pp.quality_impact,
                    pp.certification_impact,
                    pp.availability_impact,
                    pp.cost_delta_pct,
                    pp.risk_score
                FROM product_parts pp
                JOIN products pr ON pp.product_id = pr.id
                WHERE pp.part_id=%s
                ORDER BY pp.risk_score DESC, pr.product_name
                """,
                (part_id,),
            )
            products = [_clean(r) for r in cur.fetchall()]

    except Exception as exc:
        log.exception("uc3_where_used error")
        return err(str(exc), 500)

    product_count = len(products)
    high_lead  = sum(1 for p in products if p.get("lead_time_impact") == "High")
    high_qual  = sum(1 for p in products if p.get("quality_impact") == "High")
    high_cert  = sum(1 for p in products if p.get("certification_impact") == "High")
    high_avail = sum(1 for p in products if p.get("availability_impact") == "High")
    avg_cost   = round(
        sum(p.get("cost_delta_pct") or 0 for p in products) / product_count, 2
    ) if product_count else 0.0
    total_annual = sum(p.get("annual_volume") or 0 for p in products)

    safety_critical = any(p.get("risk_score", 0) == 1 for p in products)

    # Authoritative severity uses PDF §7 product_count + qualified supplier count
    # (see assess_supplier_change_risk). where-used still returns product facts;
    # risk_level here is informational and may be superseded by assess.
    try:
        with _conn() as db, db.cursor() as cur:
            cur.execute(
                "SELECT id FROM parts_inventory WHERE part_number=%s", (part_number,)
            )
            prow = cur.fetchone()
            qs_count = 0
            if prow:
                cur.execute(
                    "SELECT COUNT(*) AS c FROM part_suppliers "
                    "WHERE part_id=%s AND is_qualified=1",
                    (prow["id"],),
                )
                qs_count = int((cur.fetchone() or {}).get("c") or 0)
    except Exception:
        qs_count = 0

    from risk_policy import classify_severity
    risk_level, risk_reason = classify_severity(product_count, qs_count)
    if safety_critical and risk_level != "HIGH":
        risk_level, risk_reason = "HIGH", risk_reason + "; safety_critical=true"

    return ok({
        "part_number":       part_number,
        "product_count":     product_count,
        "qualified_supplier_count": qs_count,
        "risk_level":        risk_level,
        "risk_reason":       risk_reason,
        "risk_authority":    "mcp-db/risk_policy (via gateway tool path)",
        "safety_critical":   safety_critical,
        "total_annual_units": total_annual,
        "avg_cost_delta_pct": avg_cost,
        "high_impact_counts": {
            "lead_time":     high_lead,
            "quality":       high_qual,
            "certification": high_cert,
            "availability":  high_avail,
        },
        "affected_products": products,
    })


# ── UC4 endpoints ──────────────────────────────────────────────────────────────

@app.get("/uc4/inventory/<part_number>")
def uc4_inventory(part_number):
    """Return current stock levels and reorder status for a part."""
    try:
        with _conn() as db, db.cursor() as cur:
            cur.execute(
                """
                SELECT
                    pi.part_number, pi.name AS part_name, inv.unit_of_measure,
                    inv.stock_on_hand, inv.stock_on_order,
                    inv.reorder_point, inv.max_stock, inv.last_updated
                FROM pr_inventory inv
                JOIN parts_inventory pi ON inv.part_id = pi.id
                WHERE pi.part_number=%s
                """,
                (part_number,),
            )
            row = cur.fetchone()
            if not row:
                return err(f"inventory not found: {part_number}", 404)
            data = _clean(row)
            data["needs_reorder"] = (
                data["stock_on_hand"] + data["stock_on_order"]
            ) <= data["reorder_point"]
    except Exception as exc:
        log.exception("uc4_inventory error")
        return err(str(exc), 500)

    return ok(data)


@app.get("/uc4/dependencies/<part_number>")
def uc4_dependencies(part_number):
    """Return product BOM dependency map — which products consume this part."""
    try:
        with _conn() as db, db.cursor() as cur:
            cur.execute(
                "SELECT id FROM parts_inventory WHERE part_number=%s", (part_number,)
            )
            row = cur.fetchone()
            if not row:
                return err(f"part not found: {part_number}", 404)
            part_id = row["id"]

            cur.execute(
                """
                SELECT
                    pr.product_name,
                    pp.qty_per_product,
                    pp.annual_volume,
                    pp.risk_score
                FROM product_parts pp
                JOIN products pr ON pp.product_id = pr.id
                WHERE pp.part_id=%s
                ORDER BY pr.product_name
                """,
                (part_id,),
            )
            products = [_clean(r) for r in cur.fetchall()]
    except Exception as exc:
        log.exception("uc4_dependencies error")
        return err(str(exc), 500)

    total_annual = sum(p.get("annual_volume") or 0 for p in products)
    return ok({
        "part_number":       part_number,
        "product_count":     len(products),
        "total_annual_units": total_annual,
        "products":          products,
    })


def _gather_supplier_change_evidence(cur, part_number: str, proposed_supplier: str | None):
    """Load DB fields used by risk_policy.assess_supplier_change. No invented values."""
    cur.execute(
        "SELECT id, part_number, quantity FROM parts_inventory WHERE part_number=%s",
        (part_number,),
    )
    part = cur.fetchone()
    if not part:
        return None
    part_id = part["id"]

    cur.execute(
        "SELECT COUNT(DISTINCT pr.id) AS c FROM product_parts pp "
        "JOIN products pr ON pp.product_id=pr.id WHERE pp.part_id=%s",
        (part_id,),
    )
    product_count = int((cur.fetchone() or {}).get("c") or 0)

    cur.execute(
        "SELECT COUNT(*) AS c FROM part_suppliers "
        "WHERE part_id=%s AND is_qualified=1",
        (part_id,),
    )
    qs_count = int((cur.fetchone() or {}).get("c") or 0)

    cur.execute(
        """
        SELECT s.name AS supplier_name, ps.unit_price, ps.lead_time_days,
               ps.is_primary, ps.is_qualified, ps.certification_status
        FROM part_suppliers ps
        JOIN suppliers s ON s.id = ps.supplier_id
        WHERE ps.part_id=%s AND ps.is_primary=1
        LIMIT 1
        """,
        (part_id,),
    )
    primary = cur.fetchone()

    proposed = None
    proposed_available = None
    if proposed_supplier:
        cur.execute(
            """
            SELECT s.name AS supplier_name, ps.unit_price, ps.lead_time_days,
                   ps.is_primary, ps.is_qualified, ps.certification_status,
                   s.is_active
            FROM part_suppliers ps
            JOIN suppliers s ON s.id = ps.supplier_id
            WHERE ps.part_id=%s AND s.name=%s
            LIMIT 1
            """,
            (part_id, proposed_supplier),
        )
        proposed = cur.fetchone()
        proposed_available = proposed is not None and bool(
            (proposed or {}).get("is_active", True)
        )

    # Demand: sum(qty_per_product * annual_volume). 0 means unset, not invented demand.
    cur.execute(
        """
        SELECT COALESCE(SUM(pp.qty_per_product * COALESCE(pp.annual_volume, 0)), 0) AS annual_units,
               COUNT(*) AS link_count,
               SUM(CASE WHEN COALESCE(pp.annual_volume, 0) > 0 THEN 1 ELSE 0 END) AS links_with_volume
        FROM product_parts pp
        WHERE pp.part_id=%s
        """,
        (part_id,),
    )
    dem = cur.fetchone() or {}
    annual_units = int(dem.get("annual_units") or 0)

    cur.execute(
        "SELECT stock_on_hand, stock_on_order FROM pr_inventory WHERE part_id=%s LIMIT 1",
        (part_id,),
    )
    inv = cur.fetchone()

    return {
        "part_number": part_number,
        "part_id": part_id,
        "product_count": product_count,
        "qualified_supplier_count": qs_count,
        "primary": primary,
        "proposed": proposed,
        "proposed_supplier_name": proposed_supplier,
        "proposed_available": proposed_available,
        "annual_part_demand_units": annual_units,
        "demand_links_with_volume": int(dem.get("links_with_volume") or 0),
        "stock_on_hand": None if not inv else int(inv.get("stock_on_hand") or 0),
        "inventory_row_present": inv is not None,
        "parts_inventory_quantity": int(part.get("quantity") or 0),
    }


def _assessment_from_evidence(evidence: dict, use_case: str) -> dict:
    from risk_policy import assess_supplier_change, POLICY_VERSION

    primary = evidence.get("primary") or {}
    proposed = evidence.get("proposed")
    proposed_name = evidence.get("proposed_supplier_name")

    kwargs = {
        "product_count": evidence["product_count"],
        "qualified_supplier_count": evidence["qualified_supplier_count"],
        "current_unit_price": (
            float(primary["unit_price"]) if primary.get("unit_price") is not None else None
        ),
        "current_lead_time_days": (
            int(primary["lead_time_days"])
            if primary.get("lead_time_days") is not None
            else None
        ),
        "current_qualified": (
            bool(primary.get("is_qualified")) if primary else None
        ),
        "shipping_cost_status": "UNAVAILABLE",
        "required_delivery_date_status": "UNAVAILABLE",
        "annual_part_demand_units": evidence.get("annual_part_demand_units"),
        "stock_on_hand": evidence.get("stock_on_hand"),
    }

    if proposed_name:
        kwargs["compare_proposed"] = True
        if proposed is None:
            kwargs["proposed_available"] = False
            kwargs["proposed_qualified"] = False
            kwargs["proposed_unit_price"] = None
            kwargs["proposed_lead_time_days"] = None
        else:
            kwargs["proposed_available"] = bool(evidence.get("proposed_available"))
            kwargs["proposed_qualified"] = bool(proposed.get("is_qualified"))
            kwargs["proposed_unit_price"] = (
                float(proposed["unit_price"])
                if proposed.get("unit_price") is not None
                else None
            )
            kwargs["proposed_lead_time_days"] = (
                int(proposed["lead_time_days"])
                if proposed.get("lead_time_days") is not None
                else None
            )
    else:
        # No proposed supplier: PDF §7 (+ demand if known); skip cost/lead compare.
        kwargs["compare_proposed"] = False
        kwargs["proposed_available"] = None
        kwargs["proposed_qualified"] = None
        kwargs["proposed_unit_price"] = None
        kwargs["proposed_lead_time_days"] = None

    result = assess_supplier_change(**kwargs)
    result.update({
        "part_number": evidence["part_number"],
        "use_case": use_case,
        "product_count": evidence["product_count"],
        "qualified_supplier_count": evidence["qualified_supplier_count"],
        "qualified_count_includes_primary": True,
        "dependency_count": evidence["product_count"],
        "supplier_option_count": evidence["qualified_supplier_count"],
        "proposed_supplier": proposed_name,
        "evidence_sources": {
            "product_count": "COUNT(DISTINCT products via product_parts)",
            "qualified_supplier_count": "COUNT(part_suppliers.is_qualified=1)",
            "unit_price": "part_suppliers.unit_price",
            "lead_time_days": "part_suppliers.lead_time_days",
            "annual_part_demand_units": "SUM(product_parts.qty_per_product * annual_volume)",
            "stock_on_hand": "pr_inventory.stock_on_hand",
            "shipping_cost": "UNAVAILABLE (no schema column)",
            "required_delivery_date": "UNAVAILABLE (no schema column)",
        },
        "policy_version": POLICY_VERSION,
    })
    # Keep risk_level alias consistent
    result["risk_level"] = result["severity"]
    return result


@app.get("/uc3/assess-risk/<part_number>")
def uc3_assess_risk(part_number):
    """Authoritative UC3 severity via gateway → MCP → this adapter (no write).

    Query: new_supplier / new_supplier_name — optional; enables cost/lead compare.
    """
    proposed = (
        (request.args.get("new_supplier_name") or request.args.get("new_supplier") or "")
        .strip()
        or None
    )
    try:
        with _conn() as db, db.cursor() as cur:
            evidence = _gather_supplier_change_evidence(cur, part_number, proposed)
            if not evidence:
                return err(f"part not found: {part_number}", 404)
            assessment = _assessment_from_evidence(evidence, "UC3")
    except Exception as exc:
        log.exception("uc3_assess_risk error")
        return err(str(exc), 500)

    return ok(assessment)


@app.get("/uc4/assess-risk/<part_number>")
def uc4_assess_risk(part_number):
    """Authoritative UC4 severity (dependency blast radius + business factors)."""
    proposed = (
        (request.args.get("new_supplier_name") or request.args.get("new_supplier") or "")
        .strip()
        or None
    )
    try:
        with _conn() as db, db.cursor() as cur:
            evidence = _gather_supplier_change_evidence(cur, part_number, proposed)
            if not evidence:
                return err(f"part not found: {part_number}", 404)
            assessment = _assessment_from_evidence(evidence, "UC4")
    except Exception as exc:
        log.exception("uc4_assess_risk error")
        return err(str(exc), 500)

    return ok(assessment)


# ── health ────────────────────────────────────────────────────────────────────

@app.get("/health")
def health():
    try:
        with _conn() as db, db.cursor() as cur:
            cur.execute("SELECT 1")
        db_ok = True
    except Exception:
        db_ok = False
    return jsonify({"status": "ok" if db_ok else "degraded", "service": "mcp-db", "port": int(os.environ.get("PORT", 8200))})


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 8200))
    log.info("MCP DB Service starting on port %d", port)
    app.run(host="0.0.0.0", port=port, debug=False)
