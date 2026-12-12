-- Cloud Connector Database Schema
-- MariaDB Database for Authentication and Authorization

CREATE DATABASE IF NOT EXISTS cloud_connector_db;
USE cloud_connector_db;

-- Users table (synced from Active Directory)
CREATE TABLE IF NOT EXISTS users (
    id INT AUTO_INCREMENT PRIMARY KEY,
    username VARCHAR(255) NOT NULL UNIQUE,
    email VARCHAR(255) NOT NULL UNIQUE,
    password_hash VARCHAR(255),
    first_name VARCHAR(100),
    last_name VARCHAR(100),
    domain VARCHAR(100) DEFAULT 'blackholeorg.com',
    mfa_secret VARCHAR(255),
    is_active BOOLEAN DEFAULT TRUE,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP
);

-- Groups/Roles table
CREATE TABLE IF NOT EXISTS groups (
    id INT AUTO_INCREMENT PRIMARY KEY,
    group_name VARCHAR(255) NOT NULL UNIQUE,
    description TEXT,
    is_active BOOLEAN DEFAULT TRUE,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- User-Group relationships
CREATE TABLE IF NOT EXISTS user_groups (
    id INT AUTO_INCREMENT PRIMARY KEY,
    user_id INT NOT NULL,
    group_id INT NOT NULL,
    assigned_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
    FOREIGN KEY (group_id) REFERENCES groups(id) ON DELETE CASCADE,
    UNIQUE KEY unique_user_group (user_id, group_id)
);

-- Services table
CREATE TABLE IF NOT EXISTS services (
    id INT AUTO_INCREMENT PRIMARY KEY,
    service_name VARCHAR(255) NOT NULL UNIQUE,
    service_type ENUM('REST', 'CLI', 'DATABASE', 'WEB') NOT NULL,
    endpoint VARCHAR(500),
    port INT,
    protocol ENUM('HTTP', 'HTTPS', 'TCP', 'UDP') DEFAULT 'HTTP',
    is_active BOOLEAN DEFAULT TRUE,
    description TEXT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- Permissions table
CREATE TABLE IF NOT EXISTS permissions (
    id INT AUTO_INCREMENT PRIMARY KEY,
    permission_name VARCHAR(255) NOT NULL UNIQUE,
    description TEXT,
    resource_type ENUM('SERVICE', 'ENDPOINT', 'DATA', 'ADMIN') NOT NULL,
    resource_path VARCHAR(500),
    is_active BOOLEAN DEFAULT TRUE,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- Group-Permission relationships
CREATE TABLE IF NOT EXISTS group_permissions (
    id INT AUTO_INCREMENT PRIMARY KEY,
    group_id INT NOT NULL,
    permission_id INT NOT NULL,
    granted_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (group_id) REFERENCES groups(id) ON DELETE CASCADE,
    FOREIGN KEY (permission_id) REFERENCES permissions(id) ON DELETE CASCADE,
    UNIQUE KEY unique_group_permission (group_id, permission_id)
);

-- SSO Tokens table
CREATE TABLE IF NOT EXISTS sso_tokens (
    id INT AUTO_INCREMENT PRIMARY KEY,
    user_id INT NOT NULL,
    token_hash VARCHAR(255) NOT NULL UNIQUE,
    token_type ENUM('OIDC', 'SAML', 'JWT') DEFAULT 'JWT',
    expires_at TIMESTAMP NOT NULL,
    is_active BOOLEAN DEFAULT TRUE,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
);

-- Audit Log table
CREATE TABLE IF NOT EXISTS audit_logs (
    id INT AUTO_INCREMENT PRIMARY KEY,
    user_id INT,
    action VARCHAR(255) NOT NULL,
    resource VARCHAR(500),
    ip_address VARCHAR(45),
    user_agent TEXT,
    success BOOLEAN DEFAULT TRUE,
    error_message TEXT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE SET NULL
);

-- Login Attempts table for security tracking
CREATE TABLE IF NOT EXISTS login_attempts (
    id INT AUTO_INCREMENT PRIMARY KEY,
    email VARCHAR(255) NOT NULL,
    ip_address VARCHAR(45) NOT NULL,
    user_agent TEXT,
    success BOOLEAN DEFAULT FALSE,
    failure_reason VARCHAR(255),
    attempted_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    user_id INT,
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE SET NULL,
    INDEX idx_login_attempts_email (email),
    INDEX idx_login_attempts_ip (ip_address),
    INDEX idx_login_attempts_attempted_at (attempted_at)
);

-- System Configuration table
CREATE TABLE IF NOT EXISTS system_config (
    id INT AUTO_INCREMENT PRIMARY KEY,
    config_key VARCHAR(255) NOT NULL UNIQUE,
    config_value TEXT,
    description TEXT,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP
);

-- Insert default data (using INSERT IGNORE to prevent duplicate key errors)
INSERT IGNORE INTO groups (group_name, description) VALUES
('admin', 'System administrators with full access'),
('users', 'Regular users with basic access'),
('developers', 'Developers with service access'),
('readonly', 'Read-only access users'),
('svc_API', 'Access to REST API service'),
('svc_CMD', 'Access to Command Line service'),
('svc_DB', 'Access to Database service'),
('svc_FILE', 'Access to File Storage service'),
('svc_MSG', 'Access to Message Queue service');

INSERT IGNORE INTO services (service_name, service_type, endpoint, port, protocol, description) VALUES
('rest_service', 'REST', 'http://rest-service:8010', 8010, 'HTTP', 'REST API service'),
('cli_service', 'CLI', 'http://cli-service:8030', 8030, 'HTTP', 'Command line interface service'),
('db_service', 'DATABASE', 'http://db-service:8011', 8011, 'HTTP', 'Database service'),
('web_dashboard', 'WEB', 'http://cloud-connector:5050', 5050, 'HTTP', 'Main web dashboard');

INSERT IGNORE INTO permissions (permission_name, description, resource_type, resource_path) VALUES
('access_rest_service', 'Access to REST API service', 'SERVICE', '/api/rest'),
('access_cli_service', 'Access to CLI service', 'SERVICE', '/api/cli'),
('access_db_service', 'Access to database service', 'SERVICE', '/api/db'),
('access_dashboard', 'Access to web dashboard', 'SERVICE', '/dashboard'),
('access_adfs_idp', 'Access to ADFS/IDP service', 'SERVICE', '/api/adfs'),
('access_load_balancer', 'Access to Load Balancer service', 'SERVICE', '/api/loadbalancer'),
('admin_access', 'Full administrative access', 'ADMIN', '/admin'),
('read_data', 'Read data permissions', 'DATA', '/data/read'),
('write_data', 'Write data permissions', 'DATA', '/data/write');

-- Assign permissions to groups (using INSERT IGNORE to prevent duplicate key errors)
INSERT IGNORE INTO group_permissions (group_id, permission_id) VALUES
(1, 1), (1, 2), (1, 3), (1, 4), (1, 5), (1, 6), (1, 7), (1, 8), (1, 9), -- admin group gets all permissions
(2, 1), (2, 4), (2, 6), -- users group gets basic permissions
(3, 1), (3, 2), (3, 3), (3, 4), (3, 6), (3, 7), (3, 8), (3, 9), -- developers group gets service access
(4, 4), (4, 6); -- readonly group gets read-only permissions
-- ── blackholeorg.com users ─────────────────────────────────────────────
-- Password hashes: AdminPass2024! / UserPass2024!
INSERT IGNORE INTO users (username, email, password_hash, first_name, last_name, domain) VALUES
('bh_admin',       'admin0781@blackholeorg.com',       '$2b$12$KKJyqsO/uMUN9CTrwStIBufT4R0wJCjlJIFpFEKjwZSNnsGiMWIoG', 'Admin',   'User',    'blackholeorg.com'),
('james.rose',     'james.rose@blackholeorg.com',      '$2b$12$.ssPuP0OxuycKAOehigNuOQPSI5vaV9amWDUgy85ruomOTs.m9/Hi',  'James',   'Rose',    'blackholeorg.com'),
('clyde.hull',     'clyde.hull@blackholeorg.com',      '$2b$12$.ssPuP0OxuycKAOehigNuOQPSI5vaV9amWDUgy85ruomOTs.m9/Hi',  'Clyde',   'Hull',    'blackholeorg.com'),
('sally.howard',   'sally.howard@blackholeorg.com',    '$2b$12$.ssPuP0OxuycKAOehigNuOQPSI5vaV9amWDUgy85ruomOTs.m9/Hi',  'Sally',   'Howard',  'blackholeorg.com'),
('michael.chen',   'michael.chen@blackholeorg.com',    '$2b$12$.ssPuP0OxuycKAOehigNuOQPSI5vaV9amWDUgy85ruomOTs.m9/Hi',  'Michael', 'Chen',    'blackholeorg.com'),
('sarah.johnson',  'sarah.johnson@blackholeorg.com',   '$2b$12$.ssPuP0OxuycKAOehigNuOQPSI5vaV9amWDUgy85ruomOTs.m9/Hi',  'Sarah',   'Johnson', 'blackholeorg.com');

-- ── yellowholeorg.com users (SaaSAppX / SaaSAppY data store) ──────────
-- REST API user accounts for multi-tenant PoC demo.
-- Gateway Engine authenticates as svcacct_pos@cc.com (service account).
INSERT IGNORE INTO users (username, email, password_hash, first_name, last_name, domain) VALUES
('svcacct_pos',    'svcacct_pos@cc.com',    '$2b$12$3o.ct5xvcgWRf3Tm0lbh7elBKPNGFDWTLqlAe/JzFz37.Hshk6yZO', 'SvcAcct', 'PoS_Gateway', 'cc.com'),
('alice',          'alice@yellowholeorg.com',          '$2b$12$4SehJmzDucuM/cNEuXOAKeIova6PEFViBrSQnL1YJN8zSHdmJpwvW', 'Alice',   'Wong',    'yellowholeorg.com'),
('admin0781',      'admin0781@yellowholeorg.com',      '$2b$12$GizjKE9u1SOfKontiwRQeOcJZE8bfVjL9lhfbS8EJGQTQ6JFstCt.', 'Admin',   'User',    'yellowholeorg.com'),
('bob',            'bob@yellowholeorg.com',            '$2b$12$0Qn/CBcQPXqGCfjVU5WrXeImoqFH4N0EGLKH6nm71GN1XHOK2JSZi', 'Bob',     'Smith',   'yellowholeorg.com'),
('carol',          'carol@yellowholeorg.com',          '$2b$12$5/rS2fh7BK6a/0CkSccGcu2NvCtLe5xkGuuK.zT2yeCiikPoKtyfe', 'Carol',   'Davis',   'yellowholeorg.com'),
('hfazil',         'hfazil@yellowholeorg.com',         '$2b$12$eOde19MdW3L.V80LqdZSCuH5lsLHFVOja4h82zIg7fZzWsb.plpNS', 'Hfazil',  'M',       'yellowholeorg.com'),
('hfazil2',        'hfazil2@yellowholeorg.com',        '$2b$12$eOde19MdW3L.V80LqdZSCuH5lsLHFVOja4h82zIg7fZzWsb.plpNS', 'Hfazil',  'M2',      'yellowholeorg.com'),
('jamesrose',      'jamesrose@yellowholeorg.com',      '$2b$12$wVygYoGp/UufVNfTf/vlPuXElzriGIeRLdIN8.k7g/BnLc.Nxul.S', 'James',   'Rose',    'yellowholeorg.com'),
('clyde.hill',     'clyde.hill@yellowholeorg.com',     '$2b$12$EM7enojnBEhq0q2YhxH/5uXyFuP/vP0o4o.uZdfd9Hz6VU3ytq.ki', 'Clyde',   'Hill',    'yellowholeorg.com'),
('testuser_gw',    'testuser_gw@yellowholeorg.com',    '$2b$12$Mt/VN.1LvJuIunUDl8nMkO7CWhXeB7MAa/oK29tUVY.G/OL39GnaS', 'Test',    'GWUser',  'yellowholeorg.com'),
('api_only_user',  'api_only_user@yellowholeorg.com',  '$2b$12$P9DB4tYkdRMH9Z8zLsWozOrGPvPe4c4YFcKIBxO63ZMtyqP9i4C.O', 'API',     'Only',    'yellowholeorg.com');

-- ── User-group assignments (using email lookups — no hardcoded IDs) ────
-- blackholeorg users
INSERT IGNORE INTO user_groups (user_id, group_id)
  SELECT u.id, g.id FROM users u, groups g WHERE u.email='admin0781@blackholeorg.com' AND g.group_name='admin';
INSERT IGNORE INTO user_groups (user_id, group_id)
  SELECT u.id, g.id FROM users u, groups g WHERE u.email='james.rose@blackholeorg.com' AND g.group_name='users';
INSERT IGNORE INTO user_groups (user_id, group_id)
  SELECT u.id, g.id FROM users u, groups g WHERE u.email='clyde.hull@blackholeorg.com' AND g.group_name='users';
INSERT IGNORE INTO user_groups (user_id, group_id)
  SELECT u.id, g.id FROM users u, groups g WHERE u.email='sally.howard@blackholeorg.com' AND g.group_name='developers';
INSERT IGNORE INTO user_groups (user_id, group_id)
  SELECT u.id, g.id FROM users u, groups g WHERE u.email='michael.chen@blackholeorg.com' AND g.group_name='developers';
INSERT IGNORE INTO user_groups (user_id, group_id)
  SELECT u.id, g.id FROM users u, groups g WHERE u.email='sarah.johnson@blackholeorg.com' AND g.group_name='admin';

-- yellowholeorg users — svcacct_pos (gateway service account, full access)
INSERT IGNORE INTO user_groups (user_id, group_id)
  SELECT u.id, g.id FROM users u, groups g WHERE u.email='svcacct_pos@cc.com' AND g.group_name IN ('admin','svc_API','svc_CMD','svc_DB','svc_FILE','svc_MSG');
-- alice (legacy service account, full access)
INSERT IGNORE INTO user_groups (user_id, group_id)
  SELECT u.id, g.id FROM users u, groups g WHERE u.email='alice@yellowholeorg.com' AND g.group_name IN ('admin','svc_API','svc_CMD','svc_DB');
-- admin0781@yellowholeorg
INSERT IGNORE INTO user_groups (user_id, group_id)
  SELECT u.id, g.id FROM users u, groups g WHERE u.email='admin0781@yellowholeorg.com' AND g.group_name IN ('admin','svc_API','svc_CMD','svc_DB');
-- bob: API, CMD
INSERT IGNORE INTO user_groups (user_id, group_id)
  SELECT u.id, g.id FROM users u, groups g WHERE u.email='bob@yellowholeorg.com' AND g.group_name IN ('svc_API','svc_CMD');
-- carol: API only
INSERT IGNORE INTO user_groups (user_id, group_id)
  SELECT u.id, g.id FROM users u, groups g WHERE u.email='carol@yellowholeorg.com' AND g.group_name='svc_API';
-- hfazil: API, CMD, DB
INSERT IGNORE INTO user_groups (user_id, group_id)
  SELECT u.id, g.id FROM users u, groups g WHERE u.email='hfazil@yellowholeorg.com' AND g.group_name IN ('svc_API','svc_CMD','svc_DB');
-- hfazil2: API, CMD, DB
INSERT IGNORE INTO user_groups (user_id, group_id)
  SELECT u.id, g.id FROM users u, groups g WHERE u.email='hfazil2@yellowholeorg.com' AND g.group_name IN ('svc_API','svc_CMD','svc_DB');
-- jamesrose: API, CMD
INSERT IGNORE INTO user_groups (user_id, group_id)
  SELECT u.id, g.id FROM users u, groups g WHERE u.email='jamesrose@yellowholeorg.com' AND g.group_name IN ('svc_API','svc_CMD');
-- clyde.hill: API, DB
INSERT IGNORE INTO user_groups (user_id, group_id)
  SELECT u.id, g.id FROM users u, groups g WHERE u.email='clyde.hill@yellowholeorg.com' AND g.group_name IN ('svc_API','svc_DB');
-- testuser_gw: API
INSERT IGNORE INTO user_groups (user_id, group_id)
  SELECT u.id, g.id FROM users u, groups g WHERE u.email='testuser_gw@yellowholeorg.com' AND g.group_name='svc_API';
-- api_only_user: API
INSERT IGNORE INTO user_groups (user_id, group_id)
  SELECT u.id, g.id FROM users u, groups g WHERE u.email='api_only_user@yellowholeorg.com' AND g.group_name='svc_API';

-- System configuration (using INSERT IGNORE to prevent duplicate key errors)
INSERT IGNORE INTO system_config (config_key, config_value, description) VALUES
('sso_token_expiry', '3600', 'SSO token expiry time in seconds'),
('max_login_attempts', '5', 'Maximum login attempts before lockout'),
('session_timeout', '1800', 'Session timeout in seconds'),
('enable_mfa', 'true', 'Enable multi-factor authentication'),
('adfs_endpoint', 'http://adfs-idp:8000', 'ADFS/IDP service endpoint'),
('load_balancer_endpoint', 'http://load-balancer:8080', 'Load balancer endpoint');

-- Parts Inventory table (used by REST API service)
CREATE TABLE IF NOT EXISTS parts_inventory (
    id INT AUTO_INCREMENT PRIMARY KEY,
    part_number VARCHAR(100) NOT NULL UNIQUE,
    name VARCHAR(255) NOT NULL,
    description TEXT,
    category VARCHAR(100) DEFAULT 'General',
    quantity INT DEFAULT 0,
    min_quantity INT DEFAULT 5,
    unit_price DECIMAL(10,2) DEFAULT 0.00,
    location VARCHAR(255),
    supplier VARCHAR(255),
    status ENUM('In Stock', 'Low Stock', 'Out of Stock', 'Discontinued') DEFAULT 'In Stock',
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    INDEX idx_parts_category (category),
    INDEX idx_parts_status (status),
    INDEX idx_parts_part_number (part_number)
);

-- Real industrial parts (10 parts — adapted from TCAW uc3.sql)
INSERT IGNORE INTO parts_inventory
    (id, part_number, name, description, category,
     unit_price, quantity, min_quantity, status, location, supplier)
VALUES
(1,  'UC3-HYDBOLT-10',   'Hydraulic Bolt M12x40 Grade 10.9 Zinc-Plated',
     'Material: 42CrMo4 steel, Grade 10.9, Zinc-plated (8um min), Tensile: 1040 MPa, Proof load: 830 MPa, Thread: M12x1.75, Length: 40mm',
     'Hydraulics', 2.85, 850, 500, 'In Stock', 'WH-A-01', 'FastenerCo GmbH'),
(2,  'UC3-SEALRING-85',  'O-Ring Seal 85mm ID NBR70 400bar',
     'Material: NBR (Acrylonitrile Butadiene), Shore A 70, ID: 85mm, CS: 5.34mm, Pressure: 400 bar max, Temp: -30C to +100C',
     'Hydraulics', 1.92, 1200, 200, 'In Stock', 'WH-A-02', 'SealTech Europe'),
(3,  'UC3-HYD-HOSE',     'Hydraulic Hose DN16 420bar 2-Metre Assembly',
     'Bore: 16mm, WP: 420 bar, BP: 1680 bar, Length: 2000mm +/-10mm, Fittings: JIC 37-deg both ends, Cover: abrasion-resistant synthetic rubber',
     'Hydraulics', 34.50, 120, 20, 'In Stock', 'WH-A-03', 'HydraFlex Industrial'),
(4,  'UC3-SERVO-ENC',    'Absolute Encoder 4096-pos SSI Output IP67',
     'Type: Absolute single-turn, Resolution: 4096 positions (12-bit), Interface: SSI (Gray code), Supply: 10-30VDC, Protection: IP67, Shaft: 10mm solid',
     'Electronics', 78.50, 95, 10, 'In Stock', 'WH-B-01', 'OptoTech Systems'),
(5,  'UC3-PROX-SENS',    'Proximity Sensor M18 Inductive 8mm PNP-NO',
     'Type: Inductive, Housing: M18x1 brass nickel-plated, Range: 8mm flush, Output: PNP N.O., Supply: 10-30VDC, Protection: IP68, Cable: 2m PVC',
     'Electronics', 18.90, 320, 50, 'In Stock', 'WH-B-02', 'SensorDynamics AG'),
(6,  'UC3-POWER-MOD',    'Power Supply 24VDC 20A DIN-Rail Mount',
     'Input: 100-240VAC 50/60Hz, Output: 24VDC 20A (480W), Mounting: DIN-rail TS35, Protection: OVP/OCP/SCP, Efficiency: 94%, MTBF: 500000h',
     'Electronics', 89.00, 75, 10, 'In Stock', 'WH-B-03', 'PowerLine GmbH'),
(7,  'UC3-BRACKET-HP',   'High-Pressure Mounting Bracket 7075-T6 L-Profile',
     'Material: Al 7075-T6, Profile: L 80x60x8mm, Length: 200mm, Surface: Hard anodised 25um, Holes: 4x M10 clearance per DWG, Load rating: 12kN',
     'Structural', 14.20, 400, 100, 'In Stock', 'WH-C-01', 'MetalFab Solutions'),
(8,  'UC3-COUPLING-SS',  'Bellows Coupling 30mm Bore SS316 Zero-Backlash',
     'Type: Bellows, Bore: 30mm both sides, Material: SS316L bellows + Al 7075 hubs, Torque: 40Nm, Speed: 10000rpm, Misalignment: 0.5mm parallel, 1deg angular',
     'Mechanical', 22.40, 240, 20, 'In Stock', 'WH-C-02', 'DriveLink AG'),
(9,  'UC3-BALLSCREW',    'Ball Screw 25mm Dia 5mm Lead 1500mm C5 Preloaded',
     'Diameter: 25mm, Lead: 5mm, Travel: 1500mm, Grade: C5 (ISO 3408), Preload: 3%, Nut: single, Seal: lip seals both ends, Surface: hard chrome',
     'Mechanical', 285.00, 18, 5, 'Low Stock', 'WH-C-03', 'PrecisionMotion KG'),
(10, 'UC3-PNEU-VALVE',   'Solenoid Valve 5/2 G1/4 24VDC Spring Return',
     'Type: 5/2-way spool, Port: G1/4, Actuation: 24VDC solenoid / spring return, Flow: 1200 l/min, Pressure: 2-10 bar, Response: 18ms',
     'Pneumatics', 42.00, 280, 25, 'In Stock', 'WH-D-01', 'AirControl Systems');

-- Parts Orders table (used by Parts Ordering in SaaSAppZ)
CREATE TABLE IF NOT EXISTS parts_orders (
    id INT AUTO_INCREMENT PRIMARY KEY,
    order_number VARCHAR(100) NOT NULL UNIQUE,
    user_email VARCHAR(255) NOT NULL,
    user_domain VARCHAR(100) DEFAULT '',
    total_amount DECIMAL(10,2) DEFAULT 0.00,
    status ENUM('pending', 'confirmed', 'shipped', 'delivered', 'cancelled') DEFAULT 'pending',
    notes TEXT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    INDEX idx_orders_user_email (user_email),
    INDEX idx_orders_status (status),
    INDEX idx_orders_created_at (created_at)
);

-- Order Line Items table
CREATE TABLE IF NOT EXISTS order_items (
    id INT AUTO_INCREMENT PRIMARY KEY,
    order_id INT NOT NULL,
    part_id INT NOT NULL,
    part_number VARCHAR(100) NOT NULL,
    part_name VARCHAR(255) NOT NULL,
    quantity INT DEFAULT 1,
    unit_price DECIMAL(10,2) DEFAULT 0.00,
    line_total DECIMAL(10,2) DEFAULT 0.00,
    FOREIGN KEY (order_id) REFERENCES parts_orders(id) ON DELETE CASCADE,
    FOREIGN KEY (part_id) REFERENCES parts_inventory(id) ON DELETE CASCADE
);

-- Create indexes for performance (using IF NOT EXISTS to prevent duplicate key errors)
CREATE INDEX IF NOT EXISTS idx_users_email ON users(email);
CREATE INDEX IF NOT EXISTS idx_users_username ON users(username);
CREATE INDEX IF NOT EXISTS idx_sso_tokens_user_id ON sso_tokens(user_id);
CREATE INDEX IF NOT EXISTS idx_sso_tokens_expires_at ON sso_tokens(expires_at);
CREATE INDEX IF NOT EXISTS idx_audit_logs_user_id ON audit_logs(user_id);
CREATE INDEX IF NOT EXISTS idx_audit_logs_created_at ON audit_logs(created_at);
CREATE INDEX IF NOT EXISTS idx_user_groups_user_id ON user_groups(user_id);
CREATE INDEX IF NOT EXISTS idx_group_permissions_group_id ON group_permissions(group_id);
CREATE INDEX IF NOT EXISTS idx_login_attempts_user_id ON login_attempts(user_id);

-- ── supplier_change_usecase tables ────────────────────────────────────────────
-- Used by supplier_change_agent ReAct loop (HITL):
--   Step 1: get_part (mcp-api)
--   Step 2: get_qualified_suppliers + get_where_used (mcp-db)
--   Step 3: risk classification — HIGH if product_count > 2 or cost_delta > 15%
--   Step 4: HITL gate — james.rose@yellowholeorg.com approves/rejects
--   Step 5: change_supplier (mcp-api PUT)

-- Suppliers master list
CREATE TABLE IF NOT EXISTS suppliers (
    id INT AUTO_INCREMENT PRIMARY KEY,
    name VARCHAR(255) NOT NULL UNIQUE,
    contact_email VARCHAR(255),
    country VARCHAR(100),
    rating DECIMAL(3,1) DEFAULT 0.0,   -- 1.0 to 5.0
    lead_time_days INT DEFAULT 14,
    is_active BOOLEAN DEFAULT TRUE,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- Part-to-supplier mapping (many-to-many); is_primary marks the current active supplier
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

-- Products assembled from parts
CREATE TABLE IF NOT EXISTS products (
    id INT AUTO_INCREMENT PRIMARY KEY,
    product_name VARCHAR(255) NOT NULL UNIQUE,
    description TEXT,
    is_active BOOLEAN DEFAULT TRUE,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- Where-used: which products depend on which parts (and how many per unit)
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
    risk_score TINYINT DEFAULT 0 COMMENT '0=Low 1=High (safety-critical)',
    FOREIGN KEY (product_id) REFERENCES products(id) ON DELETE CASCADE,
    FOREIGN KEY (part_id) REFERENCES parts_inventory(id) ON DELETE CASCADE,
    UNIQUE KEY uq_product_part (product_id, part_id)
);

-- ── Seed: suppliers (25 real industrial manufacturers) ───────────────────────
INSERT IGNORE INTO suppliers (id, name, country, rating, lead_time_days, is_active) VALUES
( 1, 'FastenerCo GmbH',          'Germany',     4.7, 14, 1),
( 2, 'BoltWorks International',  'USA',         4.6, 21, 1),
( 3, 'SteelGrade Fasteners',     'USA',         4.9,  7, 1),
( 4, 'SealTech Europe',          'France',      4.6, 18, 1),
( 5, 'ElastoMer Seals',          'UK',          4.4, 25, 1),
( 6, 'PrecisionParts Europe',    'Netherlands', 4.8, 10, 1),
( 7, 'HydraFlex Industrial',     'USA',         4.7, 21, 1),
( 8, 'Parker Hannifin',          'USA',         4.9, 14, 1),
( 9, 'OptoTech Systems',         'Germany',     4.8, 35, 1),
(10, 'Heidenhain GmbH',          'Germany',     5.0, 28, 1),
(11, 'Baumer Electric',          'Switzerland', 4.5, 42, 1),
(12, 'SensorDynamics AG',        'Switzerland', 4.6, 10, 1),
(13, 'IFM Electronic',           'Germany',     4.9,  5, 1),
(14, 'PowerLine GmbH',           'Germany',     4.7,  7, 1),
(15, 'Mean Well',                'Taiwan',      4.8, 14, 1),
(16, 'MetalFab Solutions',       'UK',          4.5, 12, 1),
(17, 'AluPrecision Werk',        'Germany',     4.7,  8, 1),
(18, 'DriveLink AG',             'Switzerland', 4.6,  8, 1),
(19, 'R+W Coupling Technology',  'Germany',     4.9,  5, 1),
(20, 'Ruland Manufacturing',     'USA',         4.4, 14, 1),
(21, 'PrecisionMotion KG',       'Germany',     4.8, 45, 1),
(22, 'THK Europe',               'Japan',       5.0, 30, 1),
(23, 'AirControl Systems',       'UK',          4.6,  5, 1),
(24, 'Festo SE',                 'Germany',     4.9,  3, 1),
(25, 'SMC Pneumatics',           'Japan',       4.7,  7, 1);

-- ── Seed: part_suppliers (25 supplier-part links) ────────────────────────────
-- is_primary=1 marks the current active supplier for each part
-- Baumer Electric (id=11) is Pending — not yet qualified
INSERT IGNORE INTO part_suppliers
    (part_id, supplier_id, unit_price, lead_time_days, min_order_qty,
     is_primary, is_qualified, certification_status)
VALUES
-- UC3-HYDBOLT-10 (part 1): 3 suppliers — HIGH risk (safety-critical in 3 products)
(1,  1,   2.85, 14,  500, 1, 1, 'Qualified'),   -- FastenerCo GmbH (primary)
(1,  2,   2.60, 21, 1000, 0, 1, 'Qualified'),   -- BoltWorks International
(1,  3,   3.10,  7,  250, 0, 1, 'Qualified'),   -- SteelGrade Fasteners
-- UC3-SEALRING-85 (part 2): 3 suppliers — LOW risk (1 product, non-critical)
(2,  4,   1.92, 18,  200, 1, 1, 'Qualified'),   -- SealTech Europe (primary)
(2,  5,   1.75, 25,  500, 0, 1, 'Qualified'),   -- ElastoMer Seals
(2,  6,   2.10, 10,  100, 0, 1, 'Qualified'),   -- PrecisionParts Europe
-- UC3-HYD-HOSE (part 3): 2 suppliers — HIGH risk (safety-critical in 3 products)
(3,  7,  34.50, 21,   20, 1, 1, 'Qualified'),   -- HydraFlex Industrial (primary)
(3,  8,  38.90, 14,   10, 0, 1, 'Qualified'),   -- Parker Hannifin
-- UC3-SERVO-ENC (part 4): 3 suppliers — HIGH risk (certified motion-critical)
(4,  9,  78.50, 35,   10, 1, 1, 'Qualified'),   -- OptoTech Systems (primary)
(4, 10,  92.00, 28,    5, 0, 1, 'Qualified'),   -- Heidenhain GmbH
(4, 11,  71.00, 42,   25, 0, 0, 'Pending'),     -- Baumer Electric (not yet qualified)
-- UC3-PROX-SENS (part 5): 2 suppliers — LOW risk (standard sensor)
(5, 12,  18.90, 10,   50, 1, 1, 'Qualified'),   -- SensorDynamics AG (primary)
(5, 13,  21.50,  5,   25, 0, 1, 'Qualified'),   -- IFM Electronic
-- UC3-POWER-MOD (part 6): 2 suppliers — LOW risk (standard PSU)
(6, 14,  89.00,  7,   10, 1, 1, 'Qualified'),   -- PowerLine GmbH (primary)
(6, 15,  79.50, 14,   20, 0, 1, 'Qualified'),   -- Mean Well
-- UC3-BRACKET-HP (part 7): 2 suppliers — LOW risk (structural)
(7, 16,  14.20, 12,  100, 1, 1, 'Qualified'),   -- MetalFab Solutions (primary)
(7, 17,  15.80,  8,   50, 0, 1, 'Qualified'),   -- AluPrecision Werk
-- UC3-COUPLING-SS (part 8): 3 suppliers — LOW risk (mechanical)
(8, 18,  22.40,  8,   20, 1, 1, 'Qualified'),   -- DriveLink AG (primary)
(8, 19,  26.00,  5,   10, 0, 1, 'Qualified'),   -- R+W Coupling Technology
(8, 20,  19.80, 14,   50, 0, 1, 'Qualified'),   -- Ruland Manufacturing
-- UC3-BALLSCREW (part 9): 2 suppliers — HIGH risk (precision, safety-critical)
(9, 21, 285.00, 45,    2, 1, 1, 'Qualified'),   -- PrecisionMotion KG (primary)
(9, 22, 310.00, 30,    1, 0, 1, 'Qualified'),   -- THK Europe
-- UC3-PNEU-VALVE (part 10): 3 suppliers — LOW risk (standard pneumatic)
(10, 23, 42.00,  5,   25, 1, 1, 'Qualified'),   -- AirControl Systems (primary)
(10, 24, 48.50,  3,   10, 0, 1, 'Qualified'),   -- Festo SE
(10, 25, 39.00,  7,   50, 0, 1, 'Qualified');   -- SMC Pneumatics

-- ── Seed: products (9 industrial end products) ───────────────────────────────
INSERT IGNORE INTO products (id, product_name) VALUES
(1, 'Hydraulic Power Pack 3000 Series'),
(2, 'Industrial Press 10-Tonne'),
(3, 'Slewing Crane 360-Degree Hydraulic'),
(4, 'Servo Drive 5kW Closed-Loop'),
(5, 'CNC 4-Axis Controller Unit'),
(6, 'Robotic Arm 6-DOF Assembly'),
(7, 'Conveyor Belt Drive Module'),
(8, 'Package Sorting Line Station'),
(9, 'Automated Paint Booth Station A');

-- ── Seed: product_parts (25 where-used rows, drives risk scoring) ─────────────
-- risk_score=1: safety-critical / certified motion parts → triggers HIGH risk in mcp_db_service
INSERT IGNORE INTO product_parts
    (product_id, part_id, qty_per_product, annual_volume,
     lead_time_impact, quality_impact, certification_impact, availability_impact,
     cost_delta_pct, risk_score)
VALUES
-- UC3-HYDBOLT-10 (part 1): 3 products — HIGH (safety-critical)
(1, 1, 16, 3200, 'Medium', 'High',   'High',   'Low',    -8.50, 1),
(2, 1,  8, 1600, 'Medium', 'High',   'High',   'Medium', -8.50, 1),
(3, 1,  6,  900, 'High',   'High',   'High',   'High',   -8.50, 1),
-- UC3-SEALRING-85 (part 2): 1 product — LOW
(1, 2,  4,  800, 'Low',    'Low',    'None',   'None',   -3.20, 0),
-- UC3-HYD-HOSE (part 3): 3 products — HIGH (safety-critical)
(1, 3,  6, 1200, 'Medium', 'High',   'High',   'Medium', 12.70, 1),
(2, 3,  4,  800, 'Medium', 'High',   'High',   'Low',    12.70, 1),
(3, 3,  8,  600, 'High',   'High',   'High',   'High',   12.70, 1),
-- UC3-SERVO-ENC (part 4): 3 products — HIGH (certified motion-critical)
(4, 4,  1,  480, 'High',   'High',   'High',   'Medium', 17.20, 1),
(5, 4,  4, 1920, 'High',   'High',   'High',   'High',   17.20, 1),
(6, 4,  6,  360, 'Medium', 'High',   'High',   'Medium', 17.20, 1),
-- UC3-PROX-SENS (part 5): 2 products — LOW (standard sensor)
(7, 5,  4, 1200, 'None',   'Low',    'None',   'None',   13.80, 0),
(8, 5,  8, 2400, 'None',   'Low',    'None',   'None',   13.80, 0),
-- UC3-POWER-MOD (part 6): 3 products — LOW (standard PSU)
(5, 6,  1,  480, 'None',   'None',   'None',   'None',  -10.70, 0),
(6, 6,  1,   60, 'None',   'None',   'None',   'None',  -10.70, 0),
(8, 6,  2,  600, 'None',   'None',   'None',   'None',  -10.70, 0),
-- UC3-BRACKET-HP (part 7): 2 products — LOW (structural)
(1, 7,  2,  400, 'Low',    'Low',    'None',   'None',   11.30, 0),
(2, 7,  4,  800, 'Low',    'Medium', 'None',   'Low',    11.30, 0),
-- UC3-COUPLING-SS (part 8): 2 products — LOW (mechanical)
(4, 8,  1,  480, 'Low',    'Low',    'None',   'None',   16.10, 0),
(7, 8,  2,  600, 'None',   'None',   'None',   'None',  -11.60, 0),
-- UC3-BALLSCREW (part 9): 2 products — HIGH (precision, safety-critical)
(5, 9,  4, 1920, 'High',   'High',   'High',   'High',    8.80, 1),
(6, 9,  3,  180, 'High',   'High',   'Medium', 'Medium',  8.80, 1),
-- UC3-PNEU-VALVE (part 10): 3 products — LOW (standard pneumatic)
(8, 10, 12, 3600, 'None',  'Low',    'None',   'None',   15.50, 0),
(7, 10,  4, 1200, 'None',  'None',   'None',   'None',   -7.10, 0),
(9, 10,  6,  360, 'Low',   'Low',    'None',   'None',   15.50, 0);

-- ── UC3 / UC4 schema enrichment (no-ops on fresh DB — columns already in CREATE TABLE) ──
ALTER TABLE part_suppliers
    ADD COLUMN IF NOT EXISTS min_order_qty INT DEFAULT 1,
    ADD COLUMN IF NOT EXISTS certification_status ENUM('Qualified','Pending','Expired') DEFAULT 'Qualified';

ALTER TABLE product_parts
    ADD COLUMN IF NOT EXISTS annual_volume INT DEFAULT 0,
    ADD COLUMN IF NOT EXISTS lead_time_impact ENUM('None','Low','Medium','High') DEFAULT 'None',
    ADD COLUMN IF NOT EXISTS quality_impact ENUM('None','Low','Medium','High') DEFAULT 'None',
    ADD COLUMN IF NOT EXISTS certification_impact ENUM('None','Low','Medium','High') DEFAULT 'None',
    ADD COLUMN IF NOT EXISTS availability_impact ENUM('None','Low','Medium','High') DEFAULT 'None',
    ADD COLUMN IF NOT EXISTS cost_delta_pct DECIMAL(5,2) DEFAULT 0.00,
    ADD COLUMN IF NOT EXISTS risk_score TINYINT DEFAULT 0 COMMENT '0=Low 1=High';

-- ── UC3: supplier change audit log ────────────────────────────────────────────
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

-- ── UC4: inventory stock levels per part ──────────────────────────────────────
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
    INDEX idx_part_number (part_number)
);

-- ── UC4: purchase order / reorder log ─────────────────────────────────────────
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
    INDEX idx_part_number (part_number),
    INDEX idx_status (status)
);

-- ── Seed: pr_inventory (UC4 stock levels for all 10 parts) ───────────────────
INSERT IGNORE INTO pr_inventory
    (part_id, part_number, stock_on_hand, stock_on_order, reorder_point, max_stock, unit_of_measure)
VALUES
(1,  'UC3-HYDBOLT-10',   850,   0,  500, 2000, 'EA'),
(2,  'UC3-SEALRING-85', 1200,   0,  200, 3000, 'EA'),
(3,  'UC3-HYD-HOSE',     120,   0,   20,  300, 'M'),
(4,  'UC3-SERVO-ENC',     95,   0,   10,  200, 'EA'),
(5,  'UC3-PROX-SENS',    320,   0,   50,  600, 'EA'),
(6,  'UC3-POWER-MOD',     75,   0,   10,  150, 'EA'),
(7,  'UC3-BRACKET-HP',   400,   0,  100,  800, 'EA'),
(8,  'UC3-COUPLING-SS',  240,   0,   20,  500, 'EA'),
(9,  'UC3-BALLSCREW',     18,   0,    5,   50, 'EA'),
(10, 'UC3-PNEU-VALVE',   280,   0,   25,  600, 'EA');

-- ── Seed: supplier_change_audit (4 historical HITL decisions) ────────────────
INSERT IGNORE INTO supplier_change_audit
    (part_id, part_number, old_supplier, new_supplier,
     decision_type, decision_by, decision_ref, risk_level,
     product_count, cost_delta_pct, notes, decided_at)
VALUES
(2, 'UC3-SEALRING-85',
    'RubberSeal AG', 'SealTech Europe',
    'automated', 'system', 'AUTO-2025-0215-001', 'LOW', 1, -3.20,
    'Risk LOW: single non-critical product, 800 units/yr. Cost saving 3.2%. Automated approval.',
    '2025-02-15 09:14:00'),
(4, 'UC3-SERVO-ENC',
    'EncoderWorks Ltd', 'OptoTech Systems',
    'human', 'k.tanaka', 'HITL-2025-0322-003', 'HIGH', 3, 17.20,
    'Risk HIGH: motion-critical in CNC and servo drives. Certification re-qualification required. Approved by k.tanaka after test report review.',
    '2025-03-22 16:30:00'),
(10, 'UC3-PNEU-VALVE',
    'ValveTech NL', 'AirControl Systems',
    'automated', 'system', 'AUTO-2025-0410-012', 'LOW', 3, 15.50,
    'Risk LOW: standard pneumatic valve, 3 products affected but none safety-critical. Lead time improvement.',
    '2025-04-10 11:05:00'),
(1, 'UC3-HYDBOLT-10',
    'BoltWorks International', 'FastenerCo GmbH',
    'human', 'm.schmidt', 'HITL-2025-0428-008', 'HIGH', 3, -8.50,
    'Risk HIGH: safety-critical hydraulic bolt in 3 products incl. slewing crane. Approved by m.schmidt with QA sign-off.',
    '2025-04-28 14:20:00');
