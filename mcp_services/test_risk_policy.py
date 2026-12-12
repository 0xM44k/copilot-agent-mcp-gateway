"""Unit tests for PDF §7 + proposed business-risk demonstration rules.

Factor-isolation tests hold counts constant (1 product, 3 QS → §7 LOW) and vary
one business input across a threshold. Stubbed/unit — separately labelled from
live gateway E2E.
"""

from risk_policy import (
    POLICY_VERSION,
    assess_supplier_change,
    automated_write_allowed,
    classify_severity,
    proposed_demo_config,
)


def test_low_one_product_three_qs():
    level, reason = classify_severity(1, 3)
    assert level == "LOW"
    assert "1 distinct" in reason


def test_medium_two_products():
    level, _ = classify_severity(2, 2)
    assert level == "MEDIUM"


def test_medium_single_qualified():
    level, _ = classify_severity(1, 1)
    assert level == "MEDIUM"


def test_high_three_products():
    level, _ = classify_severity(3, 2)
    assert level == "HIGH"


def test_high_zero_qualified():
    level, _ = classify_severity(1, 0)
    assert level == "HIGH"


def test_missing_evidence_not_silently_low():
    """Zero products + zero qs must not become LOW."""
    level, _ = classify_severity(0, 0)
    assert level == "HIGH"


def test_automated_only_low():
    assert automated_write_allowed("LOW") is True
    assert automated_write_allowed("MEDIUM") is False
    assert automated_write_allowed("HIGH") is False


def test_automated_write_refusal_matrix():
    for level, allowed in (("LOW", True), ("MEDIUM", False), ("HIGH", False), ("", False)):
        assert automated_write_allowed(level) is allowed


def _base(**over):
    kw = dict(
        product_count=1,
        qualified_supplier_count=3,
        current_unit_price=10.0,
        proposed_unit_price=10.0,
        current_lead_time_days=14,
        proposed_lead_time_days=14,
        annual_part_demand_units=0,
        stock_on_hand=200,
        proposed_qualified=True,
        proposed_available=True,
        compare_proposed=True,
    )
    kw.update(over)
    return assess_supplier_change(**kw)


def test_control_cheaper_faster_remains_low():
    r = _base(proposed_unit_price=9.5, proposed_lead_time_days=10)
    assert r["severity"] == "LOW"
    assert r["policy_version"] == POLICY_VERSION
    assert r["automated_write_allowed"] is True
    assert any(g["field"] == "shipping_cost_or_delivery_charges" for g in r["acknowledged_schema_gaps"])


def test_cost_increase_crosses_medium_boundary():
    cfg = proposed_demo_config()
    # Just below medium threshold
    below = cfg["unit_price_increase_pct_medium"] - 0.1
    r_low = _base(proposed_unit_price=10.0 * (1 + below / 100.0))
    assert r_low["severity"] == "LOW", r_low["risk_reason"]
    # At/above medium
    r_med = _base(proposed_unit_price=12.0)  # +20%
    assert r_med["severity"] == "MEDIUM"
    assert r_med["calculations"]["unit_price_increase_pct"] == 20.0
    factor = next(f for f in r_med["contributing_factors"] if f["id"] == "unit_price_delta")
    assert factor["severity"] == "MEDIUM"
    assert factor["policy"] == "PROPOSED_DEMONSTRATION"


def test_cost_increase_crosses_high_boundary():
    r = _base(proposed_unit_price=15.0)  # +50%
    assert r["severity"] == "HIGH"
    assert r["calculations"]["unit_price_increase_pct"] == 50.0


def test_lead_increase_crosses_medium_boundary():
    r = _base(proposed_lead_time_days=24)  # +10
    assert r["severity"] == "MEDIUM"
    assert r["calculations"]["lead_time_increase_days"] == 10
    factor = next(f for f in r["contributing_factors"] if f["id"] == "lead_time_delta")
    assert factor["severity"] == "MEDIUM"


def test_lead_increase_crosses_high_boundary():
    r = _base(proposed_lead_time_days=39)  # +25
    assert r["severity"] == "HIGH"
    assert r["calculations"]["lead_time_increase_days"] == 25


def test_demand_coverage_crosses_medium_holding_cost_lead():
    # 3650 annual → 10/day; stock 50 → 5 days < lead 14; price/lead unchanged
    r = _base(annual_part_demand_units=3650, stock_on_hand=50, proposed_unit_price=10.0)
    assert r["severity"] == "MEDIUM"
    factor = next(f for f in r["contributing_factors"] if f["id"] == "demand_coverage")
    assert factor["severity"] == "MEDIUM"
    assert r["calculations"]["coverage_days"] < 14


def test_shipping_unavailable_not_treated_as_zero_and_not_forced_high():
    r = _base()
    gaps = r["acknowledged_schema_gaps"]
    assert any(g["field"] == "shipping_cost_or_delivery_charges" for g in gaps)
    assert r["calculations"].get("unit_procurement_cost_includes_shipping") is False
    assert r["calculations"].get("total_landed_cost_status") == "UNAVAILABLE"
    assert r["severity"] == "LOW"


def test_missing_unit_price_refuses_silent_low():
    r = _base(proposed_unit_price=None)
    assert r["severity"] == "MEDIUM"
    assert r["data_validity"] == "INCOMPLETE"


def test_unqualified_proposed_is_invalid_high():
    r = _base(proposed_qualified=False)
    assert r["severity"] == "HIGH"
    assert r["data_validity"] == "INVALID"
    assert r["automated_write_allowed"] is False


def test_compare_proposed_false_skips_cost_lead_without_elevation():
    r = assess_supplier_change(
        product_count=1,
        qualified_supplier_count=3,
        compare_proposed=False,
        annual_part_demand_units=0,
        stock_on_hand=200,
    )
    assert r["severity"] == "LOW"


def test_pdf7_still_dominates_when_counts_high():
    r = _base(product_count=3, proposed_unit_price=9.0)
    assert r["severity"] == "HIGH"
    pdf = next(f for f in r["contributing_factors"] if f["id"] == "pdf7_counts")
    assert pdf["severity"] == "HIGH"
    assert pdf["policy"] == "PDF_SECTION_7"


def test_proposed_rules_labelled_not_sir_approved():
    cfg = proposed_demo_config()
    assert "PROPOSED_DEMONSTRATION" in cfg["status"]
    assert "business-owner" in cfg["status"]
