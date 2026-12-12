-- CloudConnector PoC — Real Industrial Parts Seed Data
-- Replaces fake CC-GW-001/CC-API-001 inventory with 10 real industrial parts
-- Adapted from ReAct_HITL_TCAW_Project/MCP_Services/docker/sql/uc3.sql
--
-- Tables populated:
--   parts_inventory      (10 parts)
--   suppliers            (25 qualified suppliers)
--   part_suppliers       (25 supplier-part links)
--   products             (9 end products)
--   product_parts        (25 where-used rows, drives risk scoring)
--   pr_inventory         (10 inventory records for UC4)
--   supplier_change_audit (4 historical decisions)
--
-- Run against cloud_connector_db (port 3309) via seed_uc3_industrial.py

SET FOREIGN_KEY_CHECKS = 0;

-- ── Clear existing UC3/UC4 data (preserve auth/user/group tables) ─────────────
DELETE FROM supplier_change_audit;
DELETE FROM pr_reorder_log;
DELETE FROM product_parts;
DELETE FROM products;
DELETE FROM part_suppliers;
DELETE FROM parts_inventory;
DELETE FROM suppliers;
DELETE FROM pr_inventory;

SET FOREIGN_KEY_CHECKS = 1;

ALTER TABLE parts_inventory       AUTO_INCREMENT = 1;
ALTER TABLE suppliers             AUTO_INCREMENT = 1;
ALTER TABLE part_suppliers        AUTO_INCREMENT = 1;
ALTER TABLE products              AUTO_INCREMENT = 1;
ALTER TABLE product_parts         AUTO_INCREMENT = 1;
ALTER TABLE pr_inventory          AUTO_INCREMENT = 1;
ALTER TABLE supplier_change_audit AUTO_INCREMENT = 1;


-- ── Parts Inventory ───────────────────────────────────────────────────────────
-- part_number  = TCAW part_id  (user-facing — UC3-HYDBOLT-10 etc.)
-- name         = TCAW description (human-readable label)
-- description  = TCAW specifications (technical detail)
-- status mapping: Active→'In Stock', Engineering→'Low Stock'

INSERT INTO parts_inventory
    (id, part_number, name, description, category,
     unit_price, quantity, min_quantity, status, location, supplier)
VALUES
(1, 'UC3-HYDBOLT-10',
    'Hydraulic Bolt M12x40 Grade 10.9 Zinc-Plated',
    'Material: 42CrMo4 steel, Grade 10.9, Zinc-plated (8um min), Tensile: 1040 MPa, Proof load: 830 MPa, Thread: M12x1.75, Length: 40mm',
    'Hydraulics', 2.85, 850, 500, 'In Stock', 'WH-A-01', 'FastenerCo GmbH'),

(2, 'UC3-SEALRING-85',
    'O-Ring Seal 85mm ID NBR70 400bar',
    'Material: NBR (Acrylonitrile Butadiene), Shore A 70, ID: 85mm, CS: 5.34mm, Pressure: 400 bar max, Temp: -30C to +100C',
    'Hydraulics', 1.92, 1200, 200, 'In Stock', 'WH-A-02', 'SealTech Europe'),

(3, 'UC3-HYD-HOSE',
    'Hydraulic Hose DN16 420bar 2-Metre Assembly',
    'Bore: 16mm, WP: 420 bar, BP: 1680 bar, Length: 2000mm +/-10mm, Fittings: JIC 37-deg both ends, Cover: abrasion-resistant synthetic rubber',
    'Hydraulics', 34.50, 120, 20, 'In Stock', 'WH-A-03', 'HydraFlex Industrial'),

(4, 'UC3-SERVO-ENC',
    'Absolute Encoder 4096-pos SSI Output IP67',
    'Type: Absolute single-turn, Resolution: 4096 positions (12-bit), Interface: SSI (Gray code), Supply: 10-30VDC, Protection: IP67, Shaft: 10mm solid',
    'Electronics', 78.50, 95, 10, 'In Stock', 'WH-B-01', 'OptoTech Systems'),

(5, 'UC3-PROX-SENS',
    'Proximity Sensor M18 Inductive 8mm PNP-NO',
    'Type: Inductive, Housing: M18x1 brass nickel-plated, Range: 8mm flush, Output: PNP N.O., Supply: 10-30VDC, Protection: IP68, Cable: 2m PVC',
    'Electronics', 18.90, 320, 50, 'In Stock', 'WH-B-02', 'SensorDynamics AG'),

(6, 'UC3-POWER-MOD',
    'Power Supply 24VDC 20A DIN-Rail Mount',
    'Input: 100-240VAC 50/60Hz, Output: 24VDC 20A (480W), Mounting: DIN-rail TS35, Protection: OVP/OCP/SCP, Efficiency: 94%, MTBF: 500000h',
    'Electronics', 89.00, 75, 10, 'In Stock', 'WH-B-03', 'PowerLine GmbH'),

(7, 'UC3-BRACKET-HP',
    'High-Pressure Mounting Bracket 7075-T6 L-Profile',
    'Material: Al 7075-T6, Profile: L 80x60x8mm, Length: 200mm, Surface: Hard anodised 25um, Holes: 4x M10 clearance per DWG, Load rating: 12kN',
    'Structural', 14.20, 400, 100, 'In Stock', 'WH-C-01', 'MetalFab Solutions'),

(8, 'UC3-COUPLING-SS',
    'Bellows Coupling 30mm Bore SS316 Zero-Backlash',
    'Type: Bellows, Bore: 30mm both sides, Material: SS316L bellows + Al 7075 hubs, Torque: 40Nm, Speed: 10000rpm, Misalignment: 0.5mm parallel, 1deg angular',
    'Mechanical', 22.40, 240, 20, 'In Stock', 'WH-C-02', 'DriveLink AG'),

(9, 'UC3-BALLSCREW',
    'Ball Screw 25mm Dia 5mm Lead 1500mm C5 Preloaded',
    'Diameter: 25mm, Lead: 5mm, Travel: 1500mm, Grade: C5 (ISO 3408), Preload: 3%, Nut: single, Seal: lip seals both ends, Surface: hard chrome',
    'Mechanical', 285.00, 18, 5, 'Low Stock', 'WH-C-03', 'PrecisionMotion KG'),

(10, 'UC3-PNEU-VALVE',
    'Solenoid Valve 5/2 G1/4 24VDC Spring Return',
    'Type: 5/2-way spool, Port: G1/4, Actuation: 24VDC solenoid / spring return, Flow: 1200 l/min, Pressure: 2-10 bar, Response: 18ms',
    'Pneumatics', 42.00, 280, 25, 'In Stock', 'WH-D-01', 'AirControl Systems');


-- ── Suppliers (25) ───────────────────────────────────────────────────────────
-- rating derived from TCAW quality_rating (0-1 scale) × 5

INSERT INTO suppliers
    (id, name, country, rating, lead_time_days, is_active)
VALUES
( 1, 'FastenerCo GmbH',          'Germany',     4.7, 14, 1),
( 2, 'BoltWorks International',  'USA',          4.6, 21, 1),
( 3, 'SteelGrade Fasteners',     'USA',          4.9,  7, 1),
( 4, 'SealTech Europe',          'France',       4.6, 18, 1),
( 5, 'ElastoMer Seals',          'UK',           4.4, 25, 1),
( 6, 'PrecisionParts Europe',    'Netherlands',  4.8, 10, 1),
( 7, 'HydraFlex Industrial',     'USA',          4.7, 21, 1),
( 8, 'Parker Hannifin',          'USA',          4.9, 14, 1),
( 9, 'OptoTech Systems',         'Germany',      4.8, 35, 1),
(10, 'Heidenhain GmbH',          'Germany',      5.0, 28, 1),
(11, 'Baumer Electric',          'Switzerland',  4.5, 42, 1),
(12, 'SensorDynamics AG',        'Switzerland',  4.6, 10, 1),
(13, 'IFM Electronic',           'Germany',      4.9,  5, 1),
(14, 'PowerLine GmbH',           'Germany',      4.7,  7, 1),
(15, 'Mean Well',                'Taiwan',       4.8, 14, 1),
(16, 'MetalFab Solutions',       'UK',           4.5, 12, 1),
(17, 'AluPrecision Werk',        'Germany',      4.7,  8, 1),
(18, 'DriveLink AG',             'Switzerland',  4.6,  8, 1),
(19, 'R+W Coupling Technology',  'Germany',      4.9,  5, 1),
(20, 'Ruland Manufacturing',     'USA',          4.4, 14, 1),
(21, 'PrecisionMotion KG',       'Germany',      4.8, 45, 1),
(22, 'THK Europe',               'Japan',        5.0, 30, 1),
(23, 'AirControl Systems',       'UK',           4.6,  5, 1),
(24, 'Festo SE',                 'Germany',      4.9,  3, 1),
(25, 'SMC Pneumatics',           'Japan',        4.7,  7, 1);


-- ── Part–Supplier Links ───────────────────────────────────────────────────────
-- is_primary=1 → current active supplier (matches parts_inventory.supplier)
-- is_qualified=1 for Qualified rows, 0 for Pending

INSERT INTO part_suppliers
    (part_id, supplier_id, unit_price, lead_time_days, min_order_qty,
     is_primary, is_qualified, certification_status)
VALUES
-- UC3-HYDBOLT-10 (part 1)
(1,  1, 2.85,  14,  500, 1, 1, 'Qualified'),   -- FastenerCo GmbH      (primary)
(1,  2, 2.60,  21, 1000, 0, 1, 'Qualified'),   -- BoltWorks International
(1,  3, 3.10,   7,  250, 0, 1, 'Qualified'),   -- SteelGrade Fasteners

-- UC3-SEALRING-85 (part 2)
(2,  4, 1.92,  18,  200, 1, 1, 'Qualified'),   -- SealTech Europe      (primary)
(2,  5, 1.75,  25,  500, 0, 1, 'Qualified'),   -- ElastoMer Seals
(2,  6, 2.10,  10,  100, 0, 1, 'Qualified'),   -- PrecisionParts Europe

-- UC3-HYD-HOSE (part 3)
(3,  7, 34.50, 21,   20, 1, 1, 'Qualified'),   -- HydraFlex Industrial (primary)
(3,  8, 38.90, 14,   10, 0, 1, 'Qualified'),   -- Parker Hannifin

-- UC3-SERVO-ENC (part 4)
(4,  9, 78.50, 35,   10, 1, 1, 'Qualified'),   -- OptoTech Systems     (primary)
(4, 10, 92.00, 28,    5, 0, 1, 'Qualified'),   -- Heidenhain GmbH
(4, 11, 71.00, 42,   25, 0, 0, 'Pending'),     -- Baumer Electric      (pending)

-- UC3-PROX-SENS (part 5)
(5, 12, 18.90, 10,   50, 1, 1, 'Qualified'),   -- SensorDynamics AG    (primary)
(5, 13, 21.50,  5,   25, 0, 1, 'Qualified'),   -- IFM Electronic

-- UC3-POWER-MOD (part 6)
(6, 14, 89.00,  7,   10, 1, 1, 'Qualified'),   -- PowerLine GmbH       (primary)
(6, 15, 79.50, 14,   20, 0, 1, 'Qualified'),   -- Mean Well

-- UC3-BRACKET-HP (part 7)
(7, 16, 14.20, 12,  100, 1, 1, 'Qualified'),   -- MetalFab Solutions   (primary)
(7, 17, 15.80,  8,   50, 0, 1, 'Qualified'),   -- AluPrecision Werk

-- UC3-COUPLING-SS (part 8)
(8, 18, 22.40,  8,   20, 1, 1, 'Qualified'),   -- DriveLink AG         (primary)
(8, 19, 26.00,  5,   10, 0, 1, 'Qualified'),   -- R+W Coupling Technology
(8, 20, 19.80, 14,   50, 0, 1, 'Qualified'),   -- Ruland Manufacturing

-- UC3-BALLSCREW (part 9)
(9, 21, 285.00, 45,   2, 1, 1, 'Qualified'),   -- PrecisionMotion KG   (primary)
(9, 22, 310.00, 30,   1, 0, 1, 'Qualified'),   -- THK Europe

-- UC3-PNEU-VALVE (part 10)
(10, 23, 42.00,  5,  25, 1, 1, 'Qualified'),   -- AirControl Systems   (primary)
(10, 24, 48.50,  3,  10, 0, 1, 'Qualified'),   -- Festo SE
(10, 25, 39.00,  7,  50, 0, 1, 'Qualified');   -- SMC Pneumatics


-- ── Products (9 end products) ─────────────────────────────────────────────────

INSERT INTO products (id, product_name) VALUES
(1, 'Hydraulic Power Pack 3000 Series'),
(2, 'Industrial Press 10-Tonne'),
(3, 'Slewing Crane 360-Degree Hydraulic'),
(4, 'Servo Drive 5kW Closed-Loop'),
(5, 'CNC 4-Axis Controller Unit'),
(6, 'Robotic Arm 6-DOF Assembly'),
(7, 'Conveyor Belt Drive Module'),
(8, 'Package Sorting Line Station'),
(9, 'Automated Paint Booth Station A');


-- ── Product–Parts (25 where-used rows, drives risk scoring) ──────────────────
-- risk_score: 0=Low, 1=High  (safety-critical or high-impact)

INSERT INTO product_parts
    (product_id, part_id, qty_per_product, annual_volume,
     lead_time_impact, quality_impact, certification_impact, availability_impact,
     cost_delta_pct, risk_score)
VALUES
-- UC3-HYDBOLT-10 (part 1): 3 products — HIGH risk (safety-critical)
(1, 1, 16, 3200, 'Medium', 'High',   'High',   'Low',    -8.50, 1),  -- HYD-PUMP-3000
(2, 1,  8, 1600, 'Medium', 'High',   'High',   'Medium', -8.50, 1),  -- IND-PRESS-10T
(3, 1,  6,  900, 'High',   'High',   'High',   'High',   -8.50, 1),  -- CRANE-SLW-360

-- UC3-SEALRING-85 (part 2): 1 product — LOW risk
(1, 2,  4,  800, 'Low',    'Low',    'None',   'None',   -3.20, 0),  -- HYD-PUMP-3000

-- UC3-HYD-HOSE (part 3): 3 products — HIGH risk (safety-critical)
(1, 3,  6, 1200, 'Medium', 'High',   'High',   'Medium', 12.70, 1),  -- HYD-PUMP-3000
(2, 3,  4,  800, 'Medium', 'High',   'High',   'Low',    12.70, 1),  -- IND-PRESS-10T
(3, 3,  8,  600, 'High',   'High',   'High',   'High',   12.70, 1),  -- CRANE-SLW-360

-- UC3-SERVO-ENC (part 4): 3 products — HIGH risk (certified, motion-critical)
(4, 4,  1,  480, 'High',   'High',   'High',   'Medium', 17.20, 1),  -- SRV-DRIVE-5KW
(5, 4,  4, 1920, 'High',   'High',   'High',   'High',   17.20, 1),  -- CNC-AXIS-4X
(6, 4,  6,  360, 'Medium', 'High',   'High',   'Medium', 17.20, 1),  -- ROBOT-ARM-6DOF

-- UC3-PROX-SENS (part 5): 2 products — LOW risk (standard sensor)
(7, 5,  4, 1200, 'None',   'Low',    'None',   'None',   13.80, 0),  -- CONV-BELT-MOD
(8, 5,  8, 2400, 'None',   'Low',    'None',   'None',   13.80, 0),  -- PKG-SORT-LINE

-- UC3-POWER-MOD (part 6): 3 products — LOW risk (standard PSU)
(5, 6,  1,  480, 'None',   'None',   'None',   'None',  -10.70, 0),  -- CNC-AXIS-4X
(6, 6,  1,   60, 'None',   'None',   'None',   'None',  -10.70, 0),  -- ROBOT-ARM-6DOF
(8, 6,  2,  600, 'None',   'None',   'None',   'None',  -10.70, 0),  -- PKG-SORT-LINE

-- UC3-BRACKET-HP (part 7): 2 products — LOW risk (structural)
(1, 7,  2,  400, 'Low',    'Low',    'None',   'None',   11.30, 0),  -- HYD-PUMP-3000
(2, 7,  4,  800, 'Low',    'Medium', 'None',   'Low',    11.30, 0),  -- IND-PRESS-10T

-- UC3-COUPLING-SS (part 8): 2 products — LOW risk (mechanical)
(4, 8,  1,  480, 'Low',    'Low',    'None',   'None',   16.10, 0),  -- SRV-DRIVE-5KW
(7, 8,  2,  600, 'None',   'None',   'None',   'None',  -11.60, 0),  -- CONV-BELT-MOD

-- UC3-BALLSCREW (part 9): 2 products — HIGH risk (precision, safety-critical)
(5, 9,  4, 1920, 'High',   'High',   'High',   'High',    8.80, 1),  -- CNC-AXIS-4X
(6, 9,  3,  180, 'High',   'High',   'Medium', 'Medium',  8.80, 1),  -- ROBOT-ARM-6DOF

-- UC3-PNEU-VALVE (part 10): 3 products — LOW risk (standard pneumatic)
(8, 10, 12, 3600, 'None',  'Low',    'None',   'None',   15.50, 0),  -- PKG-SORT-LINE
(7, 10,  4, 1200, 'None',  'None',   'None',   'None',   -7.10, 0),  -- CONV-BELT-MOD
(9, 10,  6,  360, 'Low',   'Low',    'None',   'None',   15.50, 0);  -- PAINT-BOOTH-A


-- ── PR Inventory (10 rows for UC4 reorder use case) ──────────────────────────

INSERT INTO pr_inventory
    (part_id, part_number, stock_on_hand, stock_on_order,
     reorder_point, max_stock, unit_of_measure, last_updated)
VALUES
(1,  'UC3-HYDBOLT-10',  850,    0,  500, 2000, 'EA',  NOW()),
(2,  'UC3-SEALRING-85', 1200,   0,  200, 3000, 'EA',  NOW()),
(3,  'UC3-HYD-HOSE',    120,    0,   20,  300, 'M',   NOW()),
(4,  'UC3-SERVO-ENC',    95,    0,   10,  200, 'EA',  NOW()),
(5,  'UC3-PROX-SENS',   320,    0,   50,  600, 'EA',  NOW()),
(6,  'UC3-POWER-MOD',    75,    0,   10,  150, 'EA',  NOW()),
(7,  'UC3-BRACKET-HP',  400,    0,  100,  800, 'EA',  NOW()),
(8,  'UC3-COUPLING-SS', 240,    0,   20,  500, 'EA',  NOW()),
(9,  'UC3-BALLSCREW',    18,    0,    5,   50, 'EA',  NOW()),
(10, 'UC3-PNEU-VALVE',  280,    0,   25,  600, 'EA',  NOW());


-- ── Supplier Change Audit (4 historical HITL decisions) ──────────────────────

INSERT INTO supplier_change_audit
    (part_id, part_number, old_supplier, new_supplier,
     decision_type, decision_by, decision_ref, risk_level,
     product_count, cost_delta_pct, notes, decided_at)
VALUES
(2, 'UC3-SEALRING-85',
    'RubberSeal AG', 'SealTech Europe',
    'automated', 'system', 'AUTO-2025-0215-001',
    'LOW', 1, -3.20,
    'Risk LOW: single non-critical product (HYD-PUMP-3000), 800 units/yr. Cost saving 3.2%. Automated approval.',
    '2025-02-15 09:14:00'),

(4, 'UC3-SERVO-ENC',
    'EncoderWorks Ltd', 'OptoTech Systems',
    'human', 'k.tanaka', 'HITL-2025-0322-003',
    'HIGH', 3, 17.20,
    'Risk HIGH: motion-critical in CNC and servo drives. Certification re-qualification required. Approved by k.tanaka after test report review.',
    '2025-03-22 16:30:00'),

(10, 'UC3-PNEU-VALVE',
    'ValveTech NL', 'AirControl Systems',
    'automated', 'system', 'AUTO-2025-0410-012',
    'LOW', 3, 15.50,
    'Risk LOW: standard pneumatic valve, 3 products affected but none safety-critical. Lead time improvement. Automated approval.',
    '2025-04-10 11:05:00'),

(1, 'UC3-HYDBOLT-10',
    'BoltWorks International', 'FastenerCo GmbH',
    'human', 'm.schmidt', 'HITL-2025-0428-008',
    'HIGH', 3, -8.50,
    'Risk HIGH: safety-critical hydraulic bolt in 3 products incl. slewing crane. Quality rating upgrade from 0.91 to 0.94. Approved by m.schmidt with QA/certification sign-off.',
    '2025-04-28 14:20:00');
