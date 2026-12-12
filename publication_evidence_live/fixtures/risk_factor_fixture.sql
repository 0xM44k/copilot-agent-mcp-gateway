-- Factor-isolation fixtures for proposed business-risk demo rules.
-- Label: SYNTHETIC. Base PDF §7 shape is always 1 product + 3 qualified suppliers
-- (would be LOW by counts alone). Each part varies ONE business factor.
--
-- RISK-COST-MED   : alt unit price +20%  → proposed MEDIUM
-- RISK-COST-HIGH  : alt unit price +50%  → proposed HIGH
-- RISK-LEAD-MED   : alt lead +10 days    → proposed MEDIUM
-- RISK-LEAD-HIGH  : alt lead +25 days    → proposed HIGH
-- RISK-DEMAND-MED : high annual demand + low stock vs lead → proposed MEDIUM
-- RISK-BASE-LOW   : cheaper/faster alt, demand unset        → LOW (control)

INSERT IGNORE INTO suppliers (name, country, rating, lead_time_days, is_active) VALUES
('RISK Primary GmbH', 'Germany', 4.5, 14, 1),
('RISK CostMed AG', 'Germany', 4.4, 14, 1),
('RISK CostHigh AG', 'Germany', 4.3, 14, 1),
('RISK LeadMed AG', 'Germany', 4.4, 24, 1),
('RISK LeadHigh AG', 'Germany', 4.2, 39, 1),
('RISK DemandAlt AG', 'Germany', 4.5, 14, 1),
('RISK CheapFast AG', 'Germany', 4.6, 10, 1),
('RISK Extra QS Ltd', 'Austria', 4.1, 14, 1);

INSERT IGNORE INTO products (product_name) VALUES
('RISK Product Solo'),
('RISK Product Demand');

INSERT IGNORE INTO parts_inventory (part_number, name, description, category, quantity, min_quantity, unit_price, location, status) VALUES
('RISK-COST-MED', 'Risk Cost Medium', '§7-LOW base; +20% unit price → MED', 'RiskFactor', 100, 10, 10.00, 'RISK-BIN', 'In Stock'),
('RISK-COST-HIGH', 'Risk Cost High', '§7-LOW base; +50% unit price → HIGH', 'RiskFactor', 100, 10, 10.00, 'RISK-BIN', 'In Stock'),
('RISK-LEAD-MED', 'Risk Lead Medium', '§7-LOW base; +10d lead → MED', 'RiskFactor', 100, 10, 10.00, 'RISK-BIN', 'In Stock'),
('RISK-LEAD-HIGH', 'Risk Lead High', '§7-LOW base; +25d lead → HIGH', 'RiskFactor', 100, 10, 10.00, 'RISK-BIN', 'In Stock'),
('RISK-DEMAND-MED', 'Risk Demand Medium', '§7-LOW base; coverage < lead → MED', 'RiskFactor', 50, 5, 10.00, 'RISK-BIN', 'In Stock'),
('RISK-BASE-LOW', 'Risk Base Low', '§7-LOW control; cheaper/faster alt', 'RiskFactor', 100, 10, 10.00, 'RISK-BIN', 'In Stock');

-- Each part: primary + target alt + third QS (keeps qs_count=3)
-- RISK-COST-MED
INSERT IGNORE INTO part_suppliers (part_id, supplier_id, unit_price, lead_time_days, min_order_qty, is_primary, is_qualified, certification_status)
SELECT p.id, s.id, 10.00, 14, 10, 1, 1, 'Qualified' FROM parts_inventory p, suppliers s
WHERE p.part_number='RISK-COST-MED' AND s.name='RISK Primary GmbH';
INSERT IGNORE INTO part_suppliers (part_id, supplier_id, unit_price, lead_time_days, min_order_qty, is_primary, is_qualified, certification_status)
SELECT p.id, s.id, 12.00, 14, 10, 0, 1, 'Qualified' FROM parts_inventory p, suppliers s
WHERE p.part_number='RISK-COST-MED' AND s.name='RISK CostMed AG';
INSERT IGNORE INTO part_suppliers (part_id, supplier_id, unit_price, lead_time_days, min_order_qty, is_primary, is_qualified, certification_status)
SELECT p.id, s.id, 10.50, 14, 10, 0, 1, 'Qualified' FROM parts_inventory p, suppliers s
WHERE p.part_number='RISK-COST-MED' AND s.name='RISK Extra QS Ltd';

-- RISK-COST-HIGH
INSERT IGNORE INTO part_suppliers (part_id, supplier_id, unit_price, lead_time_days, min_order_qty, is_primary, is_qualified, certification_status)
SELECT p.id, s.id, 10.00, 14, 10, 1, 1, 'Qualified' FROM parts_inventory p, suppliers s
WHERE p.part_number='RISK-COST-HIGH' AND s.name='RISK Primary GmbH';
INSERT IGNORE INTO part_suppliers (part_id, supplier_id, unit_price, lead_time_days, min_order_qty, is_primary, is_qualified, certification_status)
SELECT p.id, s.id, 15.00, 14, 10, 0, 1, 'Qualified' FROM parts_inventory p, suppliers s
WHERE p.part_number='RISK-COST-HIGH' AND s.name='RISK CostHigh AG';
INSERT IGNORE INTO part_suppliers (part_id, supplier_id, unit_price, lead_time_days, min_order_qty, is_primary, is_qualified, certification_status)
SELECT p.id, s.id, 10.50, 14, 10, 0, 1, 'Qualified' FROM parts_inventory p, suppliers s
WHERE p.part_number='RISK-COST-HIGH' AND s.name='RISK Extra QS Ltd';

-- RISK-LEAD-MED
INSERT IGNORE INTO part_suppliers (part_id, supplier_id, unit_price, lead_time_days, min_order_qty, is_primary, is_qualified, certification_status)
SELECT p.id, s.id, 10.00, 14, 10, 1, 1, 'Qualified' FROM parts_inventory p, suppliers s
WHERE p.part_number='RISK-LEAD-MED' AND s.name='RISK Primary GmbH';
INSERT IGNORE INTO part_suppliers (part_id, supplier_id, unit_price, lead_time_days, min_order_qty, is_primary, is_qualified, certification_status)
SELECT p.id, s.id, 10.00, 24, 10, 0, 1, 'Qualified' FROM parts_inventory p, suppliers s
WHERE p.part_number='RISK-LEAD-MED' AND s.name='RISK LeadMed AG';
INSERT IGNORE INTO part_suppliers (part_id, supplier_id, unit_price, lead_time_days, min_order_qty, is_primary, is_qualified, certification_status)
SELECT p.id, s.id, 10.20, 14, 10, 0, 1, 'Qualified' FROM parts_inventory p, suppliers s
WHERE p.part_number='RISK-LEAD-MED' AND s.name='RISK Extra QS Ltd';

-- RISK-LEAD-HIGH
INSERT IGNORE INTO part_suppliers (part_id, supplier_id, unit_price, lead_time_days, min_order_qty, is_primary, is_qualified, certification_status)
SELECT p.id, s.id, 10.00, 14, 10, 1, 1, 'Qualified' FROM parts_inventory p, suppliers s
WHERE p.part_number='RISK-LEAD-HIGH' AND s.name='RISK Primary GmbH';
INSERT IGNORE INTO part_suppliers (part_id, supplier_id, unit_price, lead_time_days, min_order_qty, is_primary, is_qualified, certification_status)
SELECT p.id, s.id, 10.00, 39, 10, 0, 1, 'Qualified' FROM parts_inventory p, suppliers s
WHERE p.part_number='RISK-LEAD-HIGH' AND s.name='RISK LeadHigh AG';
INSERT IGNORE INTO part_suppliers (part_id, supplier_id, unit_price, lead_time_days, min_order_qty, is_primary, is_qualified, certification_status)
SELECT p.id, s.id, 10.20, 14, 10, 0, 1, 'Qualified' FROM parts_inventory p, suppliers s
WHERE p.part_number='RISK-LEAD-HIGH' AND s.name='RISK Extra QS Ltd';

-- RISK-DEMAND-MED (same price/lead as primary; demand+stock drive MED)
INSERT IGNORE INTO part_suppliers (part_id, supplier_id, unit_price, lead_time_days, min_order_qty, is_primary, is_qualified, certification_status)
SELECT p.id, s.id, 10.00, 14, 10, 1, 1, 'Qualified' FROM parts_inventory p, suppliers s
WHERE p.part_number='RISK-DEMAND-MED' AND s.name='RISK Primary GmbH';
INSERT IGNORE INTO part_suppliers (part_id, supplier_id, unit_price, lead_time_days, min_order_qty, is_primary, is_qualified, certification_status)
SELECT p.id, s.id, 10.00, 14, 10, 0, 1, 'Qualified' FROM parts_inventory p, suppliers s
WHERE p.part_number='RISK-DEMAND-MED' AND s.name='RISK DemandAlt AG';
INSERT IGNORE INTO part_suppliers (part_id, supplier_id, unit_price, lead_time_days, min_order_qty, is_primary, is_qualified, certification_status)
SELECT p.id, s.id, 10.10, 14, 10, 0, 1, 'Qualified' FROM parts_inventory p, suppliers s
WHERE p.part_number='RISK-DEMAND-MED' AND s.name='RISK Extra QS Ltd';

-- RISK-BASE-LOW
INSERT IGNORE INTO part_suppliers (part_id, supplier_id, unit_price, lead_time_days, min_order_qty, is_primary, is_qualified, certification_status)
SELECT p.id, s.id, 10.00, 14, 10, 1, 1, 'Qualified' FROM parts_inventory p, suppliers s
WHERE p.part_number='RISK-BASE-LOW' AND s.name='RISK Primary GmbH';
INSERT IGNORE INTO part_suppliers (part_id, supplier_id, unit_price, lead_time_days, min_order_qty, is_primary, is_qualified, certification_status)
SELECT p.id, s.id, 9.50, 10, 10, 0, 1, 'Qualified' FROM parts_inventory p, suppliers s
WHERE p.part_number='RISK-BASE-LOW' AND s.name='RISK CheapFast AG';
INSERT IGNORE INTO part_suppliers (part_id, supplier_id, unit_price, lead_time_days, min_order_qty, is_primary, is_qualified, certification_status)
SELECT p.id, s.id, 10.20, 14, 10, 0, 1, 'Qualified' FROM parts_inventory p, suppliers s
WHERE p.part_number='RISK-BASE-LOW' AND s.name='RISK Extra QS Ltd';

-- One product each (PDF §7 LOW when qs=3)
INSERT IGNORE INTO product_parts (product_id, part_id, qty_per_product, annual_volume)
SELECT pr.id, p.id, 1, 0 FROM products pr, parts_inventory p
WHERE pr.product_name='RISK Product Solo' AND p.part_number IN
('RISK-COST-MED','RISK-COST-HIGH','RISK-LEAD-MED','RISK-LEAD-HIGH','RISK-BASE-LOW');

-- Demand fixture: qty=1, annual_volume=3650 → 10 units/day; stock 50 → 5 days < lead 14
INSERT IGNORE INTO product_parts (product_id, part_id, qty_per_product, annual_volume)
SELECT pr.id, p.id, 1, 3650 FROM products pr, parts_inventory p
WHERE pr.product_name='RISK Product Demand' AND p.part_number='RISK-DEMAND-MED';

INSERT IGNORE INTO pr_inventory
    (part_id, part_number, stock_on_hand, stock_on_order, reorder_point, max_stock, unit_of_measure)
SELECT p.id, p.part_number, 200, 0, 20, 500, 'EA'
FROM parts_inventory p WHERE p.part_number IN
('RISK-COST-MED','RISK-COST-HIGH','RISK-LEAD-MED','RISK-LEAD-HIGH','RISK-BASE-LOW');

INSERT IGNORE INTO pr_inventory
    (part_id, part_number, stock_on_hand, stock_on_order, reorder_point, max_stock, unit_of_measure)
SELECT p.id, p.part_number, 50, 0, 20, 500, 'EA'
FROM parts_inventory p WHERE p.part_number='RISK-DEMAND-MED';
