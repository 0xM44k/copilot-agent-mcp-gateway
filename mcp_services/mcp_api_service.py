"""MCP API Service — port 8201.

Thin Flask adapter that performs mutation operations against cloud_connector_db.
Called by MCP Server (:8100) for write-path UC3 and UC4 operations.

UC3 (Supplier Change):
  GET  /uc3/part/<part_number>                   — part details + current primary supplier
  POST /uc3/change-supplier/<part_number>         — swap primary supplier; write audit log

UC4 (Parts Reorder):
  GET  /uc4/supplier-options/<part_number>        — qualified suppliers ranked for ordering
  POST /uc4/reorder/<part_number>                 — place reorder; write pr_reorder_log + update inventory

GET /health
"""

import os
import logging
from decimal import Decimal
from datetime import datetime

import pymysql
import pymysql.cursors
from flask import Flask, request, jsonify

app = Flask(__name__)
logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(name)s] %(message)s")
log = logging.getLogger("mcp.api")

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

@app.get("/uc3/part/<part_number>")
def uc3_get_part(part_number):
    """Return part details plus the current primary supplier."""
    try:
        with _conn() as db, db.cursor() as cur:
            cur.execute(
                """
                SELECT
                    pi.id          AS part_id,
                    pi.part_number,
                    pi.name        AS part_name,
                    pi.description,
                    pi.category,
                    pi.unit_price  AS list_price,
                    pi.quantity    AS stock_quantity,
                    pi.min_quantity AS minimum_stock,
                    pi.status
                FROM parts_inventory pi
                WHERE pi.part_number=%s
                """,
                (part_number,),
            )
            part = cur.fetchone()
            if not part:
                return err(f"part not found: {part_number}", 404)
            part = _clean(part)
            part_id = part["part_id"]

            cur.execute(
                """
                SELECT
                    s.name           AS supplier_name,
                    s.country,
                    s.rating         AS supplier_rating,
                    s.lead_time_days AS supplier_lead_days,
                    ps.unit_price,
                    ps.lead_time_days,
                    ps.min_order_qty,
                    ps.certification_status
                FROM part_suppliers ps
                JOIN suppliers s ON ps.supplier_id = s.id
                WHERE ps.part_id=%s AND ps.is_primary=1
                LIMIT 1
                """,
                (part_id,),
            )
            primary = cur.fetchone()
            part["primary_supplier"] = _clean(primary) if primary else None

    except Exception as exc:
        log.exception("uc3_get_part error")
        return err(str(exc), 500)

    return ok(part)


@app.post("/uc3/change-supplier/<part_number>")
def uc3_change_supplier(part_number):
    """Swap the primary supplier for a part and write an audit record.

    Body (JSON):
        new_supplier_name  str   — name of the new primary supplier
        decision_type      str   — 'automated' | 'human'
        decision_by        str   — user or agent identity (e.g. james.rose@yellowholeorg.com)
        decision_ref       str   — OBO token jti or correlation ID (optional)
        risk_level         str   — 'LOW' | 'MEDIUM' | 'HIGH'
        product_count      int   — number of affected products
        cost_delta_pct     float — cost change percentage (negative = saving)
        notes              str   — free-text rationale (optional)
    """
    body = request.get_json(force=True, silent=True) or {}
    new_supplier_name = body.get("new_supplier_name", "").strip()
    decision_type     = body.get("decision_type", "human")
    decision_by       = body.get("decision_by", "")
    decision_ref      = body.get("decision_ref", "")
    claimed_risk      = (body.get("risk_level") or "").strip().upper()
    cost_delta_pct    = body.get("cost_delta_pct", 0.0)
    notes             = body.get("notes", "")

    if not new_supplier_name:
        return err("new_supplier_name is required")
    if decision_type not in ("automated", "human"):
        return err("decision_type must be 'automated' or 'human'")

    try:
        from risk_policy import assess_supplier_change, automated_write_allowed

        with _conn() as db, db.cursor() as cur:
            # Resolve part
            cur.execute(
                "SELECT id, part_number FROM parts_inventory WHERE part_number=%s",
                (part_number,),
            )
            part = cur.fetchone()
            if not part:
                return err(f"part not found: {part_number}", 404)
            part_id = part["id"]

            # Resolve current primary supplier
            cur.execute(
                """
                SELECT ps.id AS ps_id, s.name AS supplier_name,
                       ps.unit_price, ps.lead_time_days, ps.is_qualified
                FROM part_suppliers ps
                JOIN suppliers s ON ps.supplier_id = s.id
                WHERE ps.part_id=%s AND ps.is_primary=1
                LIMIT 1
                """,
                (part_id,),
            )
            current = cur.fetchone()
            old_supplier = current["supplier_name"] if current else "unknown"

            # Resolve new supplier (must exist in suppliers + part_suppliers)
            cur.execute(
                """
                SELECT ps.id AS ps_id, s.id AS supplier_id, s.name AS supplier_name,
                       ps.unit_price, ps.lead_time_days, ps.is_qualified, s.is_active
                FROM part_suppliers ps
                JOIN suppliers s ON ps.supplier_id = s.id
                WHERE ps.part_id=%s AND s.name=%s
                LIMIT 1
                """,
                (part_id, new_supplier_name),
            )
            new_row = cur.fetchone()
            if not new_row:
                return err(
                    f"supplier '{new_supplier_name}' is not linked to part {part_number}", 404
                )

            if old_supplier == new_supplier_name:
                return err(f"supplier '{new_supplier_name}' is already the primary supplier")

            if not new_row.get("is_qualified"):
                return err(
                    f"supplier '{new_supplier_name}' is not qualified for {part_number}",
                    403,
                )

            # Authoritative multi-factor severity from live DB (ignore client claims)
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
                "SELECT COALESCE(SUM(pp.qty_per_product * COALESCE(pp.annual_volume, 0)), 0) AS annual_units "
                "FROM product_parts pp WHERE pp.part_id=%s",
                (part_id,),
            )
            annual_units = int((cur.fetchone() or {}).get("annual_units") or 0)
            cur.execute(
                "SELECT stock_on_hand FROM pr_inventory WHERE part_id=%s LIMIT 1",
                (part_id,),
            )
            inv = cur.fetchone()
            stock = None if not inv else int(inv.get("stock_on_hand") or 0)

            assessment = assess_supplier_change(
                product_count=product_count,
                qualified_supplier_count=qs_count,
                current_unit_price=(
                    float(current["unit_price"])
                    if current and current.get("unit_price") is not None
                    else None
                ),
                proposed_unit_price=(
                    float(new_row["unit_price"])
                    if new_row.get("unit_price") is not None
                    else None
                ),
                current_lead_time_days=(
                    int(current["lead_time_days"])
                    if current and current.get("lead_time_days") is not None
                    else None
                ),
                proposed_lead_time_days=(
                    int(new_row["lead_time_days"])
                    if new_row.get("lead_time_days") is not None
                    else None
                ),
                current_qualified=bool(current.get("is_qualified")) if current else None,
                proposed_qualified=bool(new_row.get("is_qualified")),
                proposed_available=bool(new_row.get("is_active", True)),
                annual_part_demand_units=annual_units,
                stock_on_hand=stock,
                compare_proposed=True,
            )
            risk_level = assessment["severity"]
            risk_reason = assessment["risk_reason"]
            computed_cost_delta = (
                assessment.get("calculations") or {}
            ).get("unit_price_increase_pct")
            if computed_cost_delta is not None:
                cost_delta_pct = computed_cost_delta

            if assessment.get("data_validity") == "INVALID":
                return err(
                    f"data_validity=INVALID — refuse write ({risk_reason})",
                    403,
                )

            if claimed_risk and claimed_risk != risk_level:
                notes = (
                    (notes + "; " if notes else "")
                    + f"client_claimed_risk={claimed_risk} overridden_by_adapter={risk_level}"
                )

            if not automated_write_allowed(risk_level) and decision_type == "automated":
                return err(
                    f"risk_level={risk_level} requires human decision_type "
                    f"(reason={risk_reason})",
                    403,
                )

            # Single DB transaction: demote/promote + audit. Exception → rollback.
            cur.execute(
                "UPDATE part_suppliers SET is_primary=0 WHERE part_id=%s AND is_primary=1",
                (part_id,),
            )
            cur.execute(
                "UPDATE part_suppliers SET is_primary=1 WHERE id=%s",
                (new_row["ps_id"],),
            )

            note_extra = (
                f"policy={assessment.get('policy_version')}; "
                f"factors={risk_reason}"
            )
            notes = (notes + "; " if notes else "") + note_extra

            cur.execute(
                """
                INSERT INTO supplier_change_audit
                    (part_id, part_number, old_supplier, new_supplier,
                     decision_type, decision_by, decision_ref,
                     risk_level, product_count, cost_delta_pct, notes)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                """,
                (
                    part_id, part_number, old_supplier, new_supplier_name,
                    decision_type, decision_by, decision_ref,
                    risk_level, product_count, cost_delta_pct, notes,
                ),
            )
            audit_id = cur.lastrowid
            db.commit()

    except Exception as exc:
        log.exception("uc3_change_supplier error")
        return err(str(exc), 500)

    return ok({
        "part_number":    part_number,
        "old_supplier":   old_supplier,
        "new_supplier":   new_supplier_name,
        "audit_id":       audit_id,
        "risk_level":     risk_level,
        "product_count":  product_count,
        "qualified_supplier_count": qs_count,
        "risk_reason":    risk_reason,
        "risk_authority": "mcp-api/risk_policy (DB recompute)",
        "assessment":     {
            "policy_version": assessment.get("policy_version"),
            "contributing_factors": assessment.get("contributing_factors"),
            "calculations": assessment.get("calculations"),
            "missing_inputs": assessment.get("missing_inputs"),
            "data_validity": assessment.get("data_validity"),
        },
        "decision_type":  decision_type,
        "decision_by":    decision_by,
        "cost_delta_pct": cost_delta_pct,
    })

# ── UC4 endpoints ──────────────────────────────────────────────────────────────

@app.get("/uc4/supplier-options/<part_number>")
def uc4_supplier_options(part_number):
    """Return qualified suppliers for a part, ranked for reorder selection."""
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
                    ps.certification_status
                FROM part_suppliers ps
                JOIN suppliers s ON ps.supplier_id = s.id
                WHERE ps.part_id=%s AND ps.is_qualified=1
                    AND ps.certification_status='Qualified'
                ORDER BY ps.is_primary DESC, s.rating DESC, ps.unit_price ASC
                """,
                (part_id,),
            )
            suppliers = [_clean(r) for r in cur.fetchall()]

    except Exception as exc:
        log.exception("uc4_supplier_options error")
        return err(str(exc), 500)

    return ok({"part_number": part_number, "suppliers": suppliers})


@app.post("/uc4/reorder/<part_number>")
def uc4_reorder(part_number):
    """Place a reorder for a part: write pr_reorder_log + increment stock_on_order.

    Body (JSON):
        supplier_name   str   — which supplier to order from
        order_qty       int   — units to order
        requested_by    str   — user / agent identity
        po_reference    str   — purchase order reference (optional)
        notes           str   — free-text (optional)
    """
    body = request.get_json(force=True, silent=True) or {}
    supplier_name = body.get("supplier_name", "").strip()
    order_qty     = int(body.get("order_qty", 0))
    requested_by  = body.get("requested_by", "")
    po_reference  = body.get("po_reference", "")

    if not supplier_name:
        return err("supplier_name is required")
    if order_qty <= 0:
        return err("order_qty must be a positive integer")

    try:
        with _conn() as db, db.cursor() as cur:
            # Resolve part
            cur.execute(
                "SELECT id, part_number FROM parts_inventory WHERE part_number=%s",
                (part_number,),
            )
            part = cur.fetchone()
            if not part:
                return err(f"part not found: {part_number}", 404)
            part_id = part["id"]

            # Resolve supplier link — get price + lead time from part_suppliers
            cur.execute(
                """
                SELECT ps.unit_price, ps.lead_time_days, ps.min_order_qty
                FROM part_suppliers ps
                JOIN suppliers s ON ps.supplier_id = s.id
                WHERE ps.part_id=%s AND s.name=%s
                LIMIT 1
                """,
                (part_id, supplier_name),
            )
            link = cur.fetchone()
            if not link:
                return err(
                    f"supplier '{supplier_name}' is not linked to part {part_number}", 404
                )
            if order_qty < link["min_order_qty"]:
                return err(
                    f"order_qty {order_qty} is below minimum order quantity "
                    f"{link['min_order_qty']} for {supplier_name}"
                )

            unit_price   = float(link["unit_price"])
            lead_time    = link["lead_time_days"]

            # Write reorder log
            cur.execute(
                """
                INSERT INTO pr_reorder_log
                    (part_id, part_number, supplier_name, order_qty,
                     unit_price, lead_time_days, requested_by,
                     status, po_reference)
                VALUES (%s,%s,%s,%s,%s,%s,%s,'pending',%s)
                """,
                (
                    part_id, part_number, supplier_name, order_qty,
                    unit_price, lead_time, requested_by, po_reference,
                ),
            )
            reorder_id = cur.lastrowid

            # Increment stock_on_order in pr_inventory
            cur.execute(
                """
                UPDATE pr_inventory
                SET stock_on_order = stock_on_order + %s,
                    last_updated   = NOW()
                WHERE part_id=%s
                """,
                (order_qty, part_id),
            )
            db.commit()

    except Exception as exc:
        log.exception("uc4_reorder error")
        return err(str(exc), 500)

    return ok({
        "part_number":  part_number,
        "reorder_id":   reorder_id,
        "supplier_name": supplier_name,
        "order_qty":    order_qty,
        "unit_price":   unit_price,
        "total_cost":   round(unit_price * order_qty, 2),
        "lead_time_days": lead_time,
        "status":       "pending",
        "requested_by": requested_by,
    })


# ── health ────────────────────────────────────────────────────────────────────

@app.get("/health")
def health():
    try:
        with _conn() as db, db.cursor() as cur:
            cur.execute("SELECT 1")
        db_ok = True
    except Exception:
        db_ok = False
    return jsonify({"status": "ok" if db_ok else "degraded", "service": "mcp-api", "port": 8201})


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 8201))
    log.info("MCP API Service starting on port %d", port)
    app.run(host="0.0.0.0", port=port, debug=False)
