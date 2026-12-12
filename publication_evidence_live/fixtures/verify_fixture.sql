-- VERIFY fixture for publication evidence (aligned to Evolution Architecture PDF §7).
-- Label: SYNTHETIC. Does NOT claim to reproduce historical CC-API-001 timings.
-- Uses distinct VERIFY-* identifiers so lab UC3-* demo rows are not required for mutation tests.
-- Risk policy (SaaSAppW/routes.py:_evaluate_risk == PDF §7):
--   HIGH   if product_count > 2 OR qualified_suppliers == 0
--   MEDIUM if product_count == 2 OR qualified_suppliers == 1
--   LOW    otherwise
-- Fixture mapping:
--   VERIFY-LOW-01  → 1 product, 3 qualified suppliers → LOW
--   VERIFY-MED-01  → 2 products, 2 qualified suppliers → MEDIUM
--   VERIFY-HIGH-01 → 3 products, 2 qualified suppliers → HIGH (canonical §7 demo)

INSERT IGNORE INTO suppliers (name, country, rating, lead_time_days, is_active) VALUES
('VERIFY Primary GmbH', 'Germany', 4.5, 10, 1),
('VERIFY Alt One AG', 'Germany', 4.7, 7, 1),
('VERIFY Alt Two Ltd', 'Austria', 4.2, 14, 1),
('VERIFY OnlyPrimary Inc', 'Germany', 4.0, 12, 1);

INSERT IGNORE INTO parts_inventory (part_number, name, description, category, quantity, min_quantity, unit_price, location, status) VALUES
('VERIFY-LOW-01', 'Verify Low Risk Bracket', 'Synthetic LOW-risk part (1 product, 3 qualified suppliers)', 'Verify', 100, 10, 12.50, 'VERIFY-BIN', 'In Stock'),
('VERIFY-MED-01', 'Verify Medium Risk Hose', 'Synthetic MEDIUM-risk part (2 products, 2 qualified suppliers)', 'Verify', 40, 5, 34.00, 'VERIFY-BIN', 'In Stock'),
('VERIFY-HIGH-01', 'Verify High Risk Bolt', 'Synthetic HIGH-risk part (3 products, 2 qualified suppliers) — PDF §7 canonical', 'Verify', 200, 20, 2.10, 'VERIFY-BIN', 'In Stock'),
('VERIFY-ALREADY-01', 'Verify Already Primary Part', 'Synthetic for already-primary refusal', 'Verify', 50, 5, 9.99, 'VERIFY-BIN', 'In Stock');

INSERT IGNORE INTO products (product_name) VALUES
('VERIFY Product A'),('VERIFY Product B'),('VERIFY Product C'),
('VERIFY Product D'),('VERIFY Product E'),('VERIFY Product F');

-- Wire suppliers (ids resolved by name)
INSERT IGNORE INTO part_suppliers (part_id, supplier_id, unit_price, lead_time_days, min_order_qty, is_primary, is_qualified, certification_status)
SELECT p.id, s.id, 12.50, 10, 10, 1, 1, 'Qualified'
FROM parts_inventory p, suppliers s WHERE p.part_number='VERIFY-LOW-01' AND s.name='VERIFY Primary GmbH';
INSERT IGNORE INTO part_suppliers (part_id, supplier_id, unit_price, lead_time_days, min_order_qty, is_primary, is_qualified, certification_status)
SELECT p.id, s.id, 11.80, 7, 10, 0, 1, 'Qualified'
FROM parts_inventory p, suppliers s WHERE p.part_number='VERIFY-LOW-01' AND s.name='VERIFY Alt One AG';
INSERT IGNORE INTO part_suppliers (part_id, supplier_id, unit_price, lead_time_days, min_order_qty, is_primary, is_qualified, certification_status)
SELECT p.id, s.id, 13.10, 14, 10, 0, 1, 'Qualified'
FROM parts_inventory p, suppliers s WHERE p.part_number='VERIFY-LOW-01' AND s.name='VERIFY Alt Two Ltd';

INSERT IGNORE INTO part_suppliers (part_id, supplier_id, unit_price, lead_time_days, min_order_qty, is_primary, is_qualified, certification_status)
SELECT p.id, s.id, 34.00, 21, 5, 1, 1, 'Qualified'
FROM parts_inventory p, suppliers s WHERE p.part_number='VERIFY-MED-01' AND s.name='VERIFY Primary GmbH';
INSERT IGNORE INTO part_suppliers (part_id, supplier_id, unit_price, lead_time_days, min_order_qty, is_primary, is_qualified, certification_status)
SELECT p.id, s.id, 36.50, 14, 5, 0, 1, 'Qualified'
FROM parts_inventory p, suppliers s WHERE p.part_number='VERIFY-MED-01' AND s.name='VERIFY Alt One AG';

INSERT IGNORE INTO part_suppliers (part_id, supplier_id, unit_price, lead_time_days, min_order_qty, is_primary, is_qualified, certification_status)
SELECT p.id, s.id, 2.10, 14, 100, 1, 1, 'Qualified'
FROM parts_inventory p, suppliers s WHERE p.part_number='VERIFY-HIGH-01' AND s.name='VERIFY Primary GmbH';
INSERT IGNORE INTO part_suppliers (part_id, supplier_id, unit_price, lead_time_days, min_order_qty, is_primary, is_qualified, certification_status)
SELECT p.id, s.id, 2.40, 10, 100, 0, 1, 'Qualified'
FROM parts_inventory p, suppliers s WHERE p.part_number='VERIFY-HIGH-01' AND s.name='VERIFY Alt One AG';

INSERT IGNORE INTO part_suppliers (part_id, supplier_id, unit_price, lead_time_days, min_order_qty, is_primary, is_qualified, certification_status)
SELECT p.id, s.id, 9.99, 12, 10, 1, 1, 'Qualified'
FROM parts_inventory p, suppliers s WHERE p.part_number='VERIFY-ALREADY-01' AND s.name='VERIFY OnlyPrimary Inc';
INSERT IGNORE INTO part_suppliers (part_id, supplier_id, unit_price, lead_time_days, min_order_qty, is_primary, is_qualified, certification_status)
SELECT p.id, s.id, 9.50, 8, 10, 0, 1, 'Qualified'
FROM parts_inventory p, suppliers s WHERE p.part_number='VERIFY-ALREADY-01' AND s.name='VERIFY Alt One AG';

-- product links for risk (PDF §7 thresholds)
INSERT IGNORE INTO product_parts (product_id, part_id, qty_per_product)
SELECT pr.id, p.id, 1 FROM products pr, parts_inventory p
WHERE p.part_number='VERIFY-LOW-01' AND pr.product_name IN ('VERIFY Product A');

INSERT IGNORE INTO product_parts (product_id, part_id, qty_per_product)
SELECT pr.id, p.id, 1 FROM products pr, parts_inventory p
WHERE p.part_number='VERIFY-MED-01' AND pr.product_name IN ('VERIFY Product A','VERIFY Product B');

INSERT IGNORE INTO product_parts (product_id, part_id, qty_per_product)
SELECT pr.id, p.id, 1 FROM products pr, parts_inventory p
WHERE p.part_number='VERIFY-HIGH-01' AND pr.product_name IN ('VERIFY Product A','VERIFY Product B','VERIFY Product C');

INSERT IGNORE INTO product_parts (product_id, part_id, qty_per_product)
SELECT pr.id, p.id, 1 FROM products pr, parts_inventory p
WHERE p.part_number='VERIFY-ALREADY-01' AND pr.product_name IN ('VERIFY Product A');

-- UC4 inventory rows (get_inventory / reorder against isolated verify DB)
INSERT IGNORE INTO pr_inventory
    (part_id, part_number, stock_on_hand, stock_on_order, reorder_point, max_stock, unit_of_measure)
SELECT p.id, p.part_number, 5, 0, 20, 200, 'EA'
FROM parts_inventory p WHERE p.part_number='VERIFY-LOW-01';
INSERT IGNORE INTO pr_inventory
    (part_id, part_number, stock_on_hand, stock_on_order, reorder_point, max_stock, unit_of_measure)
SELECT p.id, p.part_number, 8, 0, 15, 100, 'EA'
FROM parts_inventory p WHERE p.part_number='VERIFY-MED-01';
INSERT IGNORE INTO pr_inventory
    (part_id, part_number, stock_on_hand, stock_on_order, reorder_point, max_stock, unit_of_measure)
SELECT p.id, p.part_number, 3, 0, 25, 300, 'EA'
FROM parts_inventory p WHERE p.part_number='VERIFY-HIGH-01';
