-- Align an already-populated cloud_connector_db with the UC3/UC4 tables.
-- init.sql seeds these with fixed part ids 1-10. This database already uses
-- those ids for the CC-* catalog, so every link is resolved by part_number
-- and supplier name instead of a hardcoded id.

CREATE TABLE IF NOT EXISTS suppliers (
    id INT AUTO_INCREMENT PRIMARY KEY,
    name VARCHAR(255) NOT NULL UNIQUE,
    contact_email VARCHAR(255),
    country VARCHAR(100),
    rating DECIMAL(3,1) DEFAULT 0.0,
    lead_time_days INT DEFAULT 14,
    is_active BOOLEAN DEFAULT TRUE,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS part_suppliers (
    id INT AUTO_INCREMENT PRIMARY KEY,
    part_id INT NOT NULL,
    supplier_id INT NOT NULL,
    unit_price DECIMAL(10,2) NOT NULL,
    lead_time_days INT DEFAULT 14,
    min_order_qty INT DEFAULT 1,
    is_primary BOOLEAN DEFAULT FALSE,
    is_qualified BOOLEAN DEFAULT TRUE,
    certification_status ENUM('Qualified','Pending','Expired') DEFAULT 'Qualified',
    FOREIGN KEY (part_id) REFERENCES parts_inventory(id) ON DELETE CASCADE,
    FOREIGN KEY (supplier_id) REFERENCES suppliers(id) ON DELETE CASCADE,
    UNIQUE KEY uq_part_supplier (part_id, supplier_id)
);

CREATE TABLE IF NOT EXISTS products (
    id INT AUTO_INCREMENT PRIMARY KEY,
    product_name VARCHAR(255) NOT NULL UNIQUE,
    description TEXT,
    is_active BOOLEAN DEFAULT TRUE,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS product_parts (
    id INT AUTO_INCREMENT PRIMARY KEY,
    product_id INT NOT NULL,
    part_id INT NOT NULL,
    qty_per_product INT DEFAULT 1,
    annual_volume INT DEFAULT 0,
    lead_time_impact ENUM('None','Low','Medium','High') DEFAULT 'None',
    quality_impact ENUM('None','Low','Medium','High') DEFAULT 'None',
    certification_impact ENUM('None','Low','Medium','High') DEFAULT 'None',
    availability_impact ENUM('None','Low','Medium','High') DEFAULT 'None',
    cost_delta_pct DECIMAL(5,2) DEFAULT 0.00,
    risk_score TINYINT DEFAULT 0,
    FOREIGN KEY (product_id) REFERENCES products(id) ON DELETE CASCADE,
    FOREIGN KEY (part_id) REFERENCES parts_inventory(id) ON DELETE CASCADE,
    UNIQUE KEY uq_product_part (product_id, part_id)
);

CREATE TABLE IF NOT EXISTS supplier_change_audit (
    id INT AUTO_INCREMENT PRIMARY KEY,
    part_id INT NOT NULL,
    part_number VARCHAR(64) NOT NULL,
    old_supplier VARCHAR(255) NOT NULL,
    new_supplier VARCHAR(255) NOT NULL,
    decision_type ENUM('automated','human') DEFAULT 'human',
    decision_by VARCHAR(255),
    decision_ref VARCHAR(64),
    risk_level ENUM('LOW','MEDIUM','HIGH') DEFAULT 'LOW',
    product_count INT DEFAULT 0,
    cost_delta_pct DECIMAL(5,2) DEFAULT 0.00,
    notes TEXT,
    decided_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    INDEX idx_part_number (part_number),
    INDEX idx_decided_at (decided_at)
);

CREATE TABLE IF NOT EXISTS pr_inventory (
    id INT AUTO_INCREMENT PRIMARY KEY,
    part_id INT NOT NULL UNIQUE,
    part_number VARCHAR(64) NOT NULL,
    stock_on_hand INT DEFAULT 0,
    stock_on_order INT DEFAULT 0,
    reorder_point INT DEFAULT 10,
    max_stock INT DEFAULT 100,
    unit_of_measure VARCHAR(8) DEFAULT 'EA',
    last_updated DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    FOREIGN KEY (part_id) REFERENCES parts_inventory(id) ON DELETE CASCADE,
    INDEX idx_pr_part_number (part_number)
);

CREATE TABLE IF NOT EXISTS pr_reorder_log (
    id INT AUTO_INCREMENT PRIMARY KEY,
    part_id INT NOT NULL,
    part_number VARCHAR(64) NOT NULL,
    supplier_name VARCHAR(255) NOT NULL,
    order_qty INT NOT NULL,
    unit_price DECIMAL(10,2) NOT NULL,
    total_cost DECIMAL(12,2) GENERATED ALWAYS AS (order_qty * unit_price) STORED,
    lead_time_days INT DEFAULT 14,
    requested_by VARCHAR(255),
    status ENUM('Pending','Confirmed','Shipped','Received','Cancelled') DEFAULT 'Pending',
    po_reference VARCHAR(64),
    ordered_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    expected_at DATETIME,
    INDEX idx_pr_reorder_part (part_number),
    INDEX idx_pr_reorder_status (status)
);

INSERT IGNORE INTO suppliers (name, country, rating, lead_time_days, is_active) VALUES
('FastenerCo GmbH',          'Germany',     4.7, 14, 1),
('BoltWorks International',  'USA',         4.6, 21, 1),
('SteelGrade Fasteners',     'USA',         4.9,  7, 1),
('SealTech Europe',          'France',      4.6, 18, 1),
('ElastoMer Seals',          'UK',          4.4, 25, 1),
('PrecisionParts Europe',    'Netherlands', 4.8, 10, 1),
('HydraFlex Industrial',     'USA',         4.7, 21, 1),
('Parker Hannifin',          'USA',         4.9, 14, 1),
('OptoTech Systems',         'Germany',     4.8, 35, 1),
('Heidenhain GmbH',          'Germany',     5.0, 28, 1),
('Baumer Electric',          'Switzerland', 4.5, 42, 1),
('SensorDynamics AG',        'Switzerland', 4.6, 10, 1),
('IFM Electronic',           'Germany',     4.9,  5, 1),
('PowerLine GmbH',           'Germany',     4.7,  7, 1),
('Mean Well',                'Taiwan',      4.8, 14, 1),
('MetalFab Solutions',       'UK',          4.5, 12, 1),
('AluPrecision Werk',        'Germany',     4.7,  8, 1),
('DriveLink AG',             'Switzerland', 4.6,  8, 1),
('R+W Coupling Technology',  'Germany',     4.9,  5, 1),
('Ruland Manufacturing',     'USA',         4.4, 14, 1),
('PrecisionMotion KG',       'Germany',     4.8, 45, 1),
('THK Europe',               'Japan',       5.0, 30, 1),
('AirControl Systems',       'UK',          4.6,  5, 1),
('Festo SE',                 'Germany',     4.9,  3, 1),
('SMC Pneumatics',           'Japan',       4.7,  7, 1),
('CloudParts Inc',           'USA',         4.5, 10, 1),
('DataStore Ltd',            'UK',          4.3, 12, 1),
('MsgTech Corp',             'USA',         4.4,  8, 1);

INSERT IGNORE INTO parts_inventory
    (part_number, name, description, category, unit_price, quantity, min_quantity, status, location, supplier)
VALUES
('UC3-HYDBOLT-10',  'Hydraulic Bolt M12x40 Grade 10.9 Zinc-Plated',
 'Material: 42CrMo4 steel, Grade 10.9, Zinc-plated', 'Hydraulics', 2.85, 850, 500, 'In Stock', 'WH-A-01', 'FastenerCo GmbH'),
('UC3-SEALRING-85', 'O-Ring Seal 85mm ID NBR70 400bar',
 'NBR Shore A 70, ID 85mm, 400 bar', 'Hydraulics', 1.92, 1200, 200, 'In Stock', 'WH-A-02', 'SealTech Europe'),
('UC3-HYD-HOSE',    'Hydraulic Hose DN16 420bar 2-Metre Assembly',
 'Bore 16mm, WP 420 bar', 'Hydraulics', 34.50, 120, 20, 'In Stock', 'WH-A-03', 'HydraFlex Industrial'),
('UC3-SERVO-ENC',   'Absolute Encoder 4096-pos SSI Output IP67',
 'Absolute single-turn, SSI, IP67', 'Electronics', 78.50, 95, 10, 'In Stock', 'WH-B-01', 'OptoTech Systems'),
('UC3-PROX-SENS',   'Proximity Sensor M18 Inductive 8mm PNP-NO',
 'Inductive M18, 8mm flush, PNP N.O.', 'Electronics', 18.90, 320, 50, 'In Stock', 'WH-B-02', 'SensorDynamics AG'),
('UC3-POWER-MOD',   'Power Supply 24VDC 20A DIN-Rail Mount',
 '24VDC 20A DIN-rail', 'Electronics', 89.00, 75, 10, 'In Stock', 'WH-B-03', 'PowerLine GmbH'),
('UC3-BRACKET-HP',  'High-Pressure Mounting Bracket 7075-T6 L-Profile',
 'Al 7075-T6 L-profile', 'Structural', 14.20, 400, 100, 'In Stock', 'WH-C-01', 'MetalFab Solutions'),
('UC3-COUPLING-SS', 'Bellows Coupling 30mm Bore SS316 Zero-Backlash',
 'Bellows coupling, 30mm, SS316L', 'Mechanical', 22.40, 240, 20, 'In Stock', 'WH-C-02', 'DriveLink AG'),
('UC3-BALLSCREW',   'Ball Screw 25mm Dia 5mm Lead 1500mm C5 Preloaded',
 '25mm x 5mm, C5, 1500mm', 'Mechanical', 285.00, 18, 5, 'Low Stock', 'WH-C-03', 'PrecisionMotion KG'),
('UC3-PNEU-VALVE',  'Solenoid Valve 5/2 G1/4 24VDC Spring Return',
 '5/2-way, G1/4, 24VDC', 'Pneumatics', 42.00, 280, 25, 'In Stock', 'WH-D-01', 'AirControl Systems');

-- part_number, supplier name, price, lead, moq, is_primary, is_qualified, cert
INSERT IGNORE INTO part_suppliers
    (part_id, supplier_id, unit_price, lead_time_days, min_order_qty, is_primary, is_qualified, certification_status)
SELECT p.id, s.id, v.unit_price, v.lead_time_days, v.min_order_qty, v.is_primary, v.is_qualified, v.certification_status
FROM (
    SELECT 'UC3-HYDBOLT-10' AS part_number, 'FastenerCo GmbH' AS supplier_name, 2.85 AS unit_price, 14 AS lead_time_days, 500 AS min_order_qty, 1 AS is_primary, 1 AS is_qualified, 'Qualified' AS certification_status
    UNION ALL SELECT 'UC3-HYDBOLT-10', 'BoltWorks International', 2.60, 21, 1000, 0, 1, 'Qualified'
    UNION ALL SELECT 'UC3-HYDBOLT-10', 'SteelGrade Fasteners', 3.10, 7, 250, 0, 1, 'Qualified'
    UNION ALL SELECT 'UC3-SEALRING-85', 'SealTech Europe', 1.92, 18, 200, 1, 1, 'Qualified'
    UNION ALL SELECT 'UC3-SEALRING-85', 'ElastoMer Seals', 1.75, 25, 500, 0, 1, 'Qualified'
    UNION ALL SELECT 'UC3-SEALRING-85', 'PrecisionParts Europe', 2.10, 10, 100, 0, 1, 'Qualified'
    UNION ALL SELECT 'UC3-HYD-HOSE', 'HydraFlex Industrial', 34.50, 21, 20, 1, 1, 'Qualified'
    UNION ALL SELECT 'UC3-HYD-HOSE', 'Parker Hannifin', 38.90, 14, 10, 0, 1, 'Qualified'
    UNION ALL SELECT 'UC3-SERVO-ENC', 'OptoTech Systems', 78.50, 35, 10, 1, 1, 'Qualified'
    UNION ALL SELECT 'UC3-SERVO-ENC', 'Heidenhain GmbH', 92.00, 28, 5, 0, 1, 'Qualified'
    UNION ALL SELECT 'UC3-SERVO-ENC', 'Baumer Electric', 71.00, 42, 25, 0, 0, 'Pending'
    UNION ALL SELECT 'UC3-PROX-SENS', 'SensorDynamics AG', 18.90, 10, 50, 1, 1, 'Qualified'
    UNION ALL SELECT 'UC3-PROX-SENS', 'IFM Electronic', 21.50, 5, 25, 0, 1, 'Qualified'
    UNION ALL SELECT 'UC3-POWER-MOD', 'PowerLine GmbH', 89.00, 7, 10, 1, 1, 'Qualified'
    UNION ALL SELECT 'UC3-POWER-MOD', 'Mean Well', 79.50, 14, 20, 0, 1, 'Qualified'
    UNION ALL SELECT 'UC3-BRACKET-HP', 'MetalFab Solutions', 14.20, 12, 100, 1, 1, 'Qualified'
    UNION ALL SELECT 'UC3-BRACKET-HP', 'AluPrecision Werk', 15.80, 8, 50, 0, 1, 'Qualified'
    UNION ALL SELECT 'UC3-COUPLING-SS', 'DriveLink AG', 22.40, 8, 20, 1, 1, 'Qualified'
    UNION ALL SELECT 'UC3-COUPLING-SS', 'R+W Coupling Technology', 26.00, 5, 10, 0, 1, 'Qualified'
    UNION ALL SELECT 'UC3-COUPLING-SS', 'Ruland Manufacturing', 19.80, 14, 50, 0, 1, 'Qualified'
    UNION ALL SELECT 'UC3-BALLSCREW', 'PrecisionMotion KG', 285.00, 45, 2, 1, 1, 'Qualified'
    UNION ALL SELECT 'UC3-BALLSCREW', 'THK Europe', 310.00, 30, 1, 0, 1, 'Qualified'
    UNION ALL SELECT 'UC3-PNEU-VALVE', 'AirControl Systems', 42.00, 5, 25, 1, 1, 'Qualified'
    UNION ALL SELECT 'UC3-PNEU-VALVE', 'Festo SE', 48.50, 3, 10, 0, 1, 'Qualified'
    UNION ALL SELECT 'UC3-PNEU-VALVE', 'SMC Pneumatics', 39.00, 7, 50, 0, 1, 'Qualified'
    UNION ALL SELECT 'CC-GW-001', 'CloudParts Inc', 249.99, 10, 1, 1, 1, 'Qualified'
    UNION ALL SELECT 'CC-GW-001', 'DataStore Ltd', 229.00, 12, 1, 0, 1, 'Qualified'
    UNION ALL SELECT 'CC-DB-001', 'DataStore Ltd', 189.50, 12, 1, 1, 1, 'Qualified'
    UNION ALL SELECT 'CC-DB-001', 'CloudParts Inc', 199.00, 10, 1, 0, 1, 'Qualified'
    UNION ALL SELECT 'CC-API-001', 'CloudParts Inc', 99.00, 10, 1, 1, 1, 'Qualified'
    UNION ALL SELECT 'CC-API-001', 'MsgTech Corp', 109.00, 8, 1, 0, 1, 'Qualified'
    UNION ALL SELECT 'CC-MSG-001', 'MsgTech Corp', 75.00, 8, 1, 1, 1, 'Qualified'
    UNION ALL SELECT 'CC-MSG-001', 'CloudParts Inc', 82.00, 10, 1, 0, 1, 'Qualified'
    UNION ALL SELECT 'CC-FILE-001', 'DataStore Ltd', 320.00, 12, 1, 1, 1, 'Qualified'
    UNION ALL SELECT 'CC-FILE-001', 'MsgTech Corp', 299.00, 8, 1, 0, 1, 'Qualified'
    UNION ALL SELECT 'CC-CLI-001', 'CloudParts Inc', 55.00, 10, 1, 1, 1, 'Qualified'
    UNION ALL SELECT 'CC-CLI-001', 'DataStore Ltd', 61.00, 12, 1, 0, 1, 'Qualified'
) v
JOIN parts_inventory p ON p.part_number = v.part_number
JOIN suppliers s ON s.name = v.supplier_name;

INSERT IGNORE INTO products (product_name) VALUES
('Hydraulic Power Pack 3000 Series'),
('Industrial Press 10-Tonne'),
('Slewing Crane 360-Degree Hydraulic'),
('Servo Drive 5kW Closed-Loop'),
('CNC 4-Axis Controller Unit'),
('Robotic Arm 6-DOF Assembly'),
('Conveyor Belt Drive Module'),
('Package Sorting Line Station'),
('Automated Paint Booth Station A'),
('Cloud Connector Platform');

INSERT IGNORE INTO product_parts
    (product_id, part_id, qty_per_product, annual_volume,
     lead_time_impact, quality_impact, certification_impact, availability_impact,
     cost_delta_pct, risk_score)
SELECT pr.id, p.id, v.qty_per_product, v.annual_volume,
       v.lead_time_impact, v.quality_impact, v.certification_impact, v.availability_impact,
       v.cost_delta_pct, v.risk_score
FROM (
    SELECT 'Hydraulic Power Pack 3000 Series' AS product_name, 'UC3-HYDBOLT-10' AS part_number, 16 AS qty_per_product, 3200 AS annual_volume, 'Medium' AS lead_time_impact, 'High' AS quality_impact, 'High' AS certification_impact, 'Low' AS availability_impact, -8.50 AS cost_delta_pct, 1 AS risk_score
    UNION ALL SELECT 'Industrial Press 10-Tonne', 'UC3-HYDBOLT-10', 8, 1600, 'Medium', 'High', 'High', 'Medium', -8.50, 1
    UNION ALL SELECT 'Slewing Crane 360-Degree Hydraulic', 'UC3-HYDBOLT-10', 6, 900, 'High', 'High', 'High', 'High', -8.50, 1
    UNION ALL SELECT 'Hydraulic Power Pack 3000 Series', 'UC3-SEALRING-85', 4, 800, 'Low', 'Low', 'None', 'None', -3.20, 0
    UNION ALL SELECT 'Hydraulic Power Pack 3000 Series', 'UC3-HYD-HOSE', 6, 1200, 'Medium', 'High', 'High', 'Medium', 12.70, 1
    UNION ALL SELECT 'Industrial Press 10-Tonne', 'UC3-HYD-HOSE', 4, 800, 'Medium', 'High', 'High', 'Low', 12.70, 1
    UNION ALL SELECT 'Slewing Crane 360-Degree Hydraulic', 'UC3-HYD-HOSE', 8, 600, 'High', 'High', 'High', 'High', 12.70, 1
    UNION ALL SELECT 'Servo Drive 5kW Closed-Loop', 'UC3-SERVO-ENC', 1, 480, 'High', 'High', 'High', 'Medium', 17.20, 1
    UNION ALL SELECT 'CNC 4-Axis Controller Unit', 'UC3-SERVO-ENC', 4, 1920, 'High', 'High', 'High', 'High', 17.20, 1
    UNION ALL SELECT 'Robotic Arm 6-DOF Assembly', 'UC3-SERVO-ENC', 6, 360, 'Medium', 'High', 'High', 'Medium', 17.20, 1
    UNION ALL SELECT 'Conveyor Belt Drive Module', 'UC3-PROX-SENS', 4, 1200, 'None', 'Low', 'None', 'None', 13.80, 0
    UNION ALL SELECT 'Package Sorting Line Station', 'UC3-PROX-SENS', 8, 2400, 'None', 'Low', 'None', 'None', 13.80, 0
    UNION ALL SELECT 'CNC 4-Axis Controller Unit', 'UC3-POWER-MOD', 1, 480, 'None', 'None', 'None', 'None', -10.70, 0
    UNION ALL SELECT 'Robotic Arm 6-DOF Assembly', 'UC3-POWER-MOD', 1, 60, 'None', 'None', 'None', 'None', -10.70, 0
    UNION ALL SELECT 'Package Sorting Line Station', 'UC3-POWER-MOD', 2, 600, 'None', 'None', 'None', 'None', -10.70, 0
    UNION ALL SELECT 'Hydraulic Power Pack 3000 Series', 'UC3-BRACKET-HP', 2, 400, 'Low', 'Low', 'None', 'None', 11.30, 0
    UNION ALL SELECT 'Industrial Press 10-Tonne', 'UC3-BRACKET-HP', 4, 800, 'Low', 'Medium', 'None', 'Low', 11.30, 0
    UNION ALL SELECT 'Servo Drive 5kW Closed-Loop', 'UC3-COUPLING-SS', 1, 480, 'Low', 'Low', 'None', 'None', 16.10, 0
    UNION ALL SELECT 'Conveyor Belt Drive Module', 'UC3-COUPLING-SS', 2, 600, 'None', 'None', 'None', 'None', -11.60, 0
    UNION ALL SELECT 'CNC 4-Axis Controller Unit', 'UC3-BALLSCREW', 4, 1920, 'High', 'High', 'High', 'High', 8.80, 1
    UNION ALL SELECT 'Robotic Arm 6-DOF Assembly', 'UC3-BALLSCREW', 3, 180, 'High', 'High', 'Medium', 'Medium', 8.80, 1
    UNION ALL SELECT 'Package Sorting Line Station', 'UC3-PNEU-VALVE', 12, 3600, 'None', 'Low', 'None', 'None', 15.50, 0
    UNION ALL SELECT 'Conveyor Belt Drive Module', 'UC3-PNEU-VALVE', 4, 1200, 'None', 'None', 'None', 'None', -7.10, 0
    UNION ALL SELECT 'Automated Paint Booth Station A', 'UC3-PNEU-VALVE', 6, 360, 'Low', 'Low', 'None', 'None', 15.50, 0
    UNION ALL SELECT 'Cloud Connector Platform', 'CC-GW-001', 1, 40, 'Low', 'Low', 'None', 'None', 0.00, 0
    UNION ALL SELECT 'Cloud Connector Platform', 'CC-DB-001', 1, 40, 'Low', 'Low', 'None', 'None', 0.00, 0
    UNION ALL SELECT 'Cloud Connector Platform', 'CC-API-001', 1, 40, 'Low', 'Low', 'None', 'None', 0.00, 0
    UNION ALL SELECT 'Cloud Connector Platform', 'CC-MSG-001', 1, 40, 'None', 'None', 'None', 'None', 0.00, 0
    UNION ALL SELECT 'Cloud Connector Platform', 'CC-FILE-001', 1, 20, 'None', 'None', 'None', 'None', 0.00, 0
    UNION ALL SELECT 'Cloud Connector Platform', 'CC-CLI-001', 1, 20, 'None', 'None', 'None', 'None', 0.00, 0
) v
JOIN products pr ON pr.product_name = v.product_name
JOIN parts_inventory p ON p.part_number = v.part_number;

INSERT IGNORE INTO pr_inventory
    (part_id, part_number, stock_on_hand, stock_on_order, reorder_point, max_stock, unit_of_measure)
SELECT p.id, p.part_number, p.quantity, 0, p.min_quantity,
       GREATEST(p.quantity * 2, p.min_quantity * 4, 10), 'EA'
FROM parts_inventory p
WHERE NOT EXISTS (SELECT 1 FROM pr_inventory inv WHERE inv.part_id = p.id);
