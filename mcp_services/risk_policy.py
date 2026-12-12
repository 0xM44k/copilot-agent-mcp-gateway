"""Authoritative business-severity policy for supplier change / reorder.

Layers
------
1. **PDF §7 (documented)** — distinct product/dependency count + qualified
   supplier options (primary included). This is the Sir-documented count rule.

2. **Proposed demonstration rules (NOT Sir-approved weights)** — cost,
   delivery lead-time, and near-term demand coverage derived from real DB
   fields. Thresholds are configurable and labelled PROPOSED_DEMONSTRATION;
   they require business-owner confirmation before publication as approved
   policy.

3. **Data validity** — missing/unavailable/inconsistent evidence never
   silently classifies as LOW. Shipping/freight and required-delivery-date
   are not inventable from the current schema; they are recorded as
   UNAVAILABLE and apply an evidence-completeness floor.

S6 anomaly detection and S12 compliance reporting are intentionally separate
and must not be used as business severity.
LLM text never authorizes an operation.
"""

from __future__ import annotations

from copy import deepcopy
from typing import Any

POLICY_VERSION = "poc-business-risk-v2"

# ── Configurable proposed demonstration thresholds ────────────────────────────
# Status: PROPOSED_DEMONSTRATION — not Sir-approved business policy.
PROPOSED_DEMO_THRESHOLDS: dict[str, Any] = {
    "status": "PROPOSED_DEMONSTRATION — requires business-owner confirmation",
    "currency": "EUR",  # fixture/demo unit prices treated as EUR
    "price_unit": "per_each",
    "demand_horizon_days": 90,
    # Unit-price increase of proposed vs current primary (% of current).
    "unit_price_increase_pct_medium": 15.0,
    "unit_price_increase_pct_high": 40.0,
    # Absolute lead-time increase (days) proposed − current.
    "lead_time_increase_days_medium": 7,
    "lead_time_increase_days_high": 21,
    # If stock covers fewer days than the proposed supplier lead time → MEDIUM.
    "coverage_shorter_than_lead_medium": True,
    # Missing unit_price evidence floor (shipping schema-gap does NOT use this).
    "incomplete_unit_price_evidence_floor": "MEDIUM",
    # Missing lead_time evidence floor.
    "incomplete_lead_time_evidence_floor": "MEDIUM",
    # Stock missing while positive demand is known.
    "incomplete_stock_with_demand_floor": "MEDIUM",
}


_SEVERITY_RANK = {"LOW": 1, "MEDIUM": 2, "HIGH": 3}


def _max_severity(*levels: str) -> str:
    best = "LOW"
    for level in levels:
        key = (level or "").upper()
        if _SEVERITY_RANK.get(key, 0) > _SEVERITY_RANK.get(best, 0):
            best = key
    return best


def classify_severity(product_or_dep_count: int, qualified_options: int) -> tuple[str, str]:
    """PDF §7 count-only classifier (backward compatible).

    HIGH   if count > 2 OR qualified_options == 0
    MEDIUM if count == 2 OR qualified_options == 1
    LOW    otherwise
    """
    n = int(product_or_dep_count or 0)
    q = int(qualified_options or 0)
    reason = (
        f"{n} distinct product(s)/dependent(s), "
        f"{q} qualified supplier option(s) (primary included)"
    )
    if n > 2 or q == 0:
        return "HIGH", reason
    if n == 2 or q == 1:
        return "MEDIUM", reason
    return "LOW", reason


def automated_write_allowed(risk_level: str) -> bool:
    return (risk_level or "").upper() == "LOW"


def proposed_demo_config() -> dict[str, Any]:
    return deepcopy(PROPOSED_DEMO_THRESHOLDS)


def assess_supplier_change(
    *,
    product_count: int,
    qualified_supplier_count: int,
    current_unit_price: float | None = None,
    proposed_unit_price: float | None = None,
    current_lead_time_days: int | None = None,
    proposed_lead_time_days: int | None = None,
    current_qualified: bool | None = None,
    proposed_qualified: bool | None = None,
    proposed_available: bool | None = None,
    shipping_cost_current: float | None = None,
    shipping_cost_proposed: float | None = None,
    shipping_cost_status: str = "UNAVAILABLE",
    required_delivery_date_status: str = "UNAVAILABLE",
    stock_on_hand: int | None = None,
    annual_part_demand_units: int | None = None,
    demand_evidence_complete: bool | None = None,
    compare_proposed: bool = True,
    thresholds: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Structured multi-factor severity assessment.

    All monetary values are in the configured currency (default EUR).
    Demand horizon defaults to 90 days for coverage (annual_demand/365*horizon).
    Shipping and required-delivery-date are never invented as zero.

    When compare_proposed is False (no proposed supplier supplied), only PDF §7
    counts and demand/stock coverage (if demand known) are evaluated — cost and
    lead-time deltas are skipped without elevating for missing proposed prices.
    """
    cfg = {**PROPOSED_DEMO_THRESHOLDS, **(thresholds or {})}
    factors: list[dict[str, Any]] = []
    missing: list[dict[str, Any]] = []
    calcs: dict[str, Any] = {
        "currency": cfg["currency"],
        "price_unit": cfg["price_unit"],
        "demand_horizon_days": cfg["demand_horizon_days"],
        "compare_proposed": bool(compare_proposed),
    }

    # ── PDF §7 count layer (documented) ───────────────────────────────────────
    pdf7_level, pdf7_reason = classify_severity(product_count, qualified_supplier_count)
    factors.append({
        "id": "pdf7_counts",
        "policy": "PDF_SECTION_7",
        "severity": pdf7_level,
        "reason": pdf7_reason,
        "inputs": {
            "product_count": int(product_count or 0),
            "qualified_supplier_count": int(qualified_supplier_count or 0),
        },
    })

    # ── Qualification / availability of proposed supplier ─────────────────────
    validity = "OK"
    if compare_proposed and proposed_available is False:
        validity = "INVALID"
        factors.append({
            "id": "proposed_supplier_availability",
            "policy": "DATA_VALIDITY",
            "severity": "HIGH",
            "reason": "proposed supplier is not linked/available for this part",
        })
    if compare_proposed and proposed_qualified is False:
        validity = "INVALID"
        factors.append({
            "id": "proposed_supplier_qualification",
            "policy": "DATA_VALIDITY",
            "severity": "HIGH",
            "reason": "proposed supplier is not qualified for this part",
        })
    if current_qualified is False:
        # Unusual but safe: current primary not qualified — elevate visibility.
        factors.append({
            "id": "current_supplier_qualification",
            "policy": "DATA_VALIDITY",
            "severity": "MEDIUM",
            "reason": "current primary is marked not qualified",
        })

    schema_gaps: list[dict[str, Any]] = []
    elevating_missing: list[dict[str, Any]] = []

    # ── Cost (unit price; shipping never invented as zero) ────────────────────
    cost_level = "LOW"
    if shipping_cost_status.upper() != "AVAILABLE":
        schema_gaps.append({
            "field": "shipping_cost_or_delivery_charges",
            "status": shipping_cost_status or "UNAVAILABLE",
            "severity_impact": "none",
            "note": (
                "No freight/shipping column in schema; NOT treated as zero. "
                "Unit-price proxy used; total landed cost not claimed."
            ),
        })
        calcs["total_landed_cost_status"] = "UNAVAILABLE"
        calcs["unit_procurement_cost_includes_shipping"] = False
    else:
        calcs["shipping_cost_current"] = shipping_cost_current
        calcs["shipping_cost_proposed"] = shipping_cost_proposed
        calcs["total_landed_cost_status"] = "AVAILABLE"
        calcs["unit_procurement_cost_includes_shipping"] = True

    if not compare_proposed:
        factors.append({
            "id": "unit_price_delta",
            "policy": "PROPOSED_DEMONSTRATION",
            "severity": "LOW",
            "reason": "proposed supplier not supplied — cost delta not evaluated",
        })
    elif current_unit_price is None or proposed_unit_price is None:
        elevating_missing.append({
            "field": "unit_price",
            "status": "MISSING",
            "note": "current or proposed unit_price unavailable from part_suppliers",
        })
        floor = str(cfg.get("incomplete_unit_price_evidence_floor") or "MEDIUM").upper()
        cost_level = _max_severity(cost_level, floor)
        factors.append({
            "id": "unit_price_delta",
            "policy": "PROPOSED_DEMONSTRATION",
            "severity": floor,
            "reason": "unit price evidence incomplete — refuse silent LOW",
        })
    else:
        cur_p = float(current_unit_price)
        prop_p = float(proposed_unit_price)
        if cur_p <= 0:
            elevating_missing.append({
                "field": "current_unit_price",
                "status": "INVALID",
                "note": f"non-positive current unit price {cur_p}",
            })
            cost_level = "HIGH"
            factors.append({
                "id": "unit_price_delta",
                "policy": "DATA_VALIDITY",
                "severity": "HIGH",
                "reason": "current unit price non-positive — inconsistent evidence",
            })
        else:
            pct = ((prop_p - cur_p) / cur_p) * 100.0
            calcs["current_unit_price"] = cur_p
            calcs["proposed_unit_price"] = prop_p
            calcs["unit_price_delta_abs"] = round(prop_p - cur_p, 4)
            calcs["unit_price_increase_pct"] = round(pct, 4)
            calcs["unit_procurement_cost_proxy_current"] = cur_p
            calcs["unit_procurement_cost_proxy_proposed"] = prop_p
            if pct >= float(cfg["unit_price_increase_pct_high"]):
                cost_level = "HIGH"
            elif pct >= float(cfg["unit_price_increase_pct_medium"]):
                cost_level = "MEDIUM"
            factors.append({
                "id": "unit_price_delta",
                "policy": "PROPOSED_DEMONSTRATION",
                "severity": cost_level,
                "reason": (
                    f"unit price change {pct:+.2f}% "
                    f"(thresholds MED>={cfg['unit_price_increase_pct_medium']}%, "
                    f"HIGH>={cfg['unit_price_increase_pct_high']}%)"
                ),
                "inputs": {
                    "current_unit_price": cur_p,
                    "proposed_unit_price": prop_p,
                    "unit_price_increase_pct": round(pct, 4),
                },
            })

    # ── Delivery lead time (required date = schema gap, not invented) ─────────
    delivery_level = "LOW"
    if required_delivery_date_status.upper() != "AVAILABLE":
        schema_gaps.append({
            "field": "required_delivery_date",
            "status": required_delivery_date_status or "UNAVAILABLE",
            "severity_impact": "none",
            "note": (
                "No required-delivery-date field in schema; lateness vs commitment "
                "not computed. Lead-time delta still evaluated from part_suppliers."
            ),
        })

    if not compare_proposed:
        factors.append({
            "id": "lead_time_delta",
            "policy": "PROPOSED_DEMONSTRATION",
            "severity": "LOW",
            "reason": "proposed supplier not supplied — lead-time delta not evaluated",
        })
    elif current_lead_time_days is None or proposed_lead_time_days is None:
        elevating_missing.append({
            "field": "lead_time_days",
            "status": "MISSING",
            "note": "current or proposed lead_time_days unavailable",
        })
        floor = str(cfg.get("incomplete_lead_time_evidence_floor") or "MEDIUM").upper()
        delivery_level = floor
        factors.append({
            "id": "lead_time_delta",
            "policy": "PROPOSED_DEMONSTRATION",
            "severity": floor,
            "reason": "lead-time evidence incomplete — refuse silent LOW",
        })
    else:
        cur_l = int(current_lead_time_days)
        prop_l = int(proposed_lead_time_days)
        delta_l = prop_l - cur_l
        calcs["current_lead_time_days"] = cur_l
        calcs["proposed_lead_time_days"] = prop_l
        calcs["lead_time_increase_days"] = delta_l
        if delta_l >= int(cfg["lead_time_increase_days_high"]):
            delivery_level = "HIGH"
        elif delta_l >= int(cfg["lead_time_increase_days_medium"]):
            delivery_level = "MEDIUM"
        factors.append({
            "id": "lead_time_delta",
            "policy": "PROPOSED_DEMONSTRATION",
            "severity": delivery_level,
            "reason": (
                f"lead time change {delta_l:+d} days "
                f"(thresholds MED>={cfg['lead_time_increase_days_medium']}, "
                f"HIGH>={cfg['lead_time_increase_days_high']})"
            ),
            "inputs": {
                "current_lead_time_days": cur_l,
                "proposed_lead_time_days": prop_l,
            },
        })

    # ── Demand / coverage over horizon ────────────────────────────────────────
    # annual_part_demand = sum(qty_per_product * annual_volume). A DB sum of 0
    # means volume was not populated — coverage rule is NOT applied and is
    # recorded as unset (not treated as proven zero demand for elevation).
    demand_level = "LOW"
    horizon = int(cfg["demand_horizon_days"])
    if annual_part_demand_units is None:
        elevating_missing.append({
            "field": "annual_part_demand_units",
            "status": "MISSING",
            "note": "adapter could not compute demand from product_parts",
        })
        demand_level = "MEDIUM"
        factors.append({
            "id": "demand_coverage",
            "policy": "PROPOSED_DEMONSTRATION",
            "severity": "MEDIUM",
            "reason": "demand evidence missing — refuse silent LOW",
        })
    elif int(annual_part_demand_units) <= 0:
        schema_gaps.append({
            "field": "annual_volume",
            "status": "UNSET_OR_ZERO",
            "severity_impact": "none",
            "note": (
                "product_parts.annual_volume sum is 0 — demand coverage rule not "
                "applied (not invented as proven zero demand)."
            ),
        })
        calcs["annual_part_demand_units"] = 0
        calcs["demand_coverage_applied"] = False
        factors.append({
            "id": "demand_coverage",
            "policy": "PROPOSED_DEMONSTRATION",
            "severity": "LOW",
            "reason": "annual_volume unset/zero — coverage rule not applied",
        })
    else:
        annual = int(annual_part_demand_units)
        daily = annual / 365.0
        horizon_need = daily * horizon
        calcs["annual_part_demand_units"] = annual
        calcs["daily_demand_units"] = round(daily, 6)
        calcs["horizon_demand_units"] = round(horizon_need, 4)
        calcs["demand_coverage_applied"] = True
        if stock_on_hand is None:
            elevating_missing.append({
                "field": "stock_on_hand",
                "status": "MISSING",
                "note": "pr_inventory.stock_on_hand unavailable for coverage",
            })
            floor = str(cfg.get("incomplete_stock_with_demand_floor") or "MEDIUM").upper()
            demand_level = floor
            factors.append({
                "id": "demand_coverage",
                "policy": "PROPOSED_DEMONSTRATION",
                "severity": floor,
                "reason": "stock_on_hand missing while demand known — refuse silent LOW",
            })
        else:
            stock = int(stock_on_hand)
            coverage_days = (stock / daily) if daily > 0 else None
            calcs["stock_on_hand"] = stock
            calcs["coverage_days"] = (
                round(coverage_days, 4) if coverage_days is not None else None
            )
            prop_lead = (
                int(proposed_lead_time_days)
                if proposed_lead_time_days is not None
                else None
            )
            if (
                cfg.get("coverage_shorter_than_lead_medium")
                and coverage_days is not None
                and prop_lead is not None
                and coverage_days < prop_lead
            ):
                demand_level = "MEDIUM"
                factors.append({
                    "id": "demand_coverage",
                    "policy": "PROPOSED_DEMONSTRATION",
                    "severity": "MEDIUM",
                    "reason": (
                        f"stock covers {coverage_days:.1f} days < proposed lead "
                        f"{prop_lead} days (horizon={horizon}d)"
                    ),
                    "inputs": {
                        "stock_on_hand": stock,
                        "coverage_days": round(coverage_days, 4),
                        "proposed_lead_time_days": prop_lead,
                    },
                })
            else:
                factors.append({
                    "id": "demand_coverage",
                    "policy": "PROPOSED_DEMONSTRATION",
                    "severity": "LOW",
                    "reason": (
                        f"stock covers {coverage_days:.1f} days "
                        f"(proposed lead={prop_lead}; horizon={horizon}d)"
                        if coverage_days is not None
                        else "coverage not computed"
                    ),
                    "inputs": {
                        "stock_on_hand": stock,
                        "coverage_days": (
                            round(coverage_days, 4) if coverage_days is not None else None
                        ),
                        "proposed_lead_time_days": prop_lead,
                    },
                })

    missing = elevating_missing + schema_gaps

    # ── Aggregate ─────────────────────────────────────────────────────────────
    factor_levels = [f.get("severity", "LOW") for f in factors]
    severity = _max_severity(*factor_levels)
    if validity == "INVALID":
        severity = "HIGH"

    if elevating_missing and severity == "LOW":
        severity = "MEDIUM"
        factors.append({
            "id": "missing_input_safety_net",
            "policy": "DATA_VALIDITY",
            "severity": "MEDIUM",
            "reason": "elevating missing inputs present — refuse silent LOW",
        })

    reason_parts = [f"{f['id']}={f['severity']}" for f in factors if f.get("severity") != "LOW"]
    if not reason_parts:
        reason_parts = ["all_factors=LOW"]

    return {
        "severity": severity,
        "risk_level": severity,  # alias for existing callers
        "risk_reason": "; ".join(reason_parts),
        "contributing_factors": factors,
        "calculations": calcs,
        "missing_inputs": missing,
        "elevating_missing_inputs": elevating_missing,
        "acknowledged_schema_gaps": schema_gaps,
        "policy_version": POLICY_VERSION,
        "policy_layers": {
            "pdf_section_7": "DOCUMENTED",
            "cost_delivery_demand": cfg.get("status"),
        },
        "proposed_demo_thresholds": {
            k: cfg[k]
            for k in (
                "unit_price_increase_pct_medium",
                "unit_price_increase_pct_high",
                "lead_time_increase_days_medium",
                "lead_time_increase_days_high",
                "demand_horizon_days",
                "incomplete_unit_price_evidence_floor",
                "incomplete_lead_time_evidence_floor",
                "incomplete_stock_with_demand_floor",
                "currency",
            )
            if k in cfg
        },
        "data_validity": validity if validity == "INVALID" else (
            "INCOMPLETE" if elevating_missing else "OK"
        ),
        "automated_write_allowed": automated_write_allowed(severity),
        "risk_authority": "mcp-db/risk_policy",
        "s6_anomaly_not_used": True,
        "s12_compliance_not_used": True,
        "llm_not_authoritative": True,
    }
