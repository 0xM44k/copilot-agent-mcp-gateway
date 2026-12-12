#!/usr/bin/env python3
"""
REST Service
REST API service for data operations
"""

from flask import Flask, request, jsonify, render_template, send_from_directory, redirect
from flask_cors import CORS
import os
import logging
from datetime import datetime
import sys
import jwt
import hashlib
import bcrypt
from datetime import timedelta

# Add database path to sys.path
sys.path.append('/app/database/scripts')
from db_connection import db_connection, audit_logger

# JWT Secret (should match cloud-connector)
JWT_SECRET = os.getenv('JWT_SECRET', 'cloud-connector-secret-key-2024')

def validate_jwt_token(token: str) -> dict:
    """Validate JWT token"""
    try:
        payload = jwt.decode(token, JWT_SECRET, algorithms=['HS256'])
        return payload
    except jwt.ExpiredSignatureError:
        return None
    except jwt.InvalidTokenError:
        return None

def require_auth(f):
    """Decorator to require authentication"""
    def decorated_function(*args, **kwargs):
        auth_header = request.headers.get('Authorization')
        if not auth_header or not auth_header.startswith('Bearer '):
            return jsonify({'error': 'Authentication required'}), 401
        
        token = auth_header.split(' ')[1]
        payload = validate_jwt_token(token)
        if not payload:
            return jsonify({'error': 'Invalid or expired token'}), 401
        
        request.user_id = payload.get('user_id')
        request.user_email = payload.get('email')
        return f(*args, **kwargs)
    decorated_function.__name__ = f.__name__
    return decorated_function

# Configure logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

app = Flask(__name__)
CORS(app)

# Werkzeug 3.1+ regex rejects Host headers with underscores/uppercase
# (e.g. Docker container names like BEnd_API_Svcs). Normalize the Host
# header to lowercase without underscores so it passes validation.
# Trusted hosts list is read from TRUSTED_HOSTS env var (deployment.json).
_trusted = os.getenv('TRUSTED_HOSTS', '')
if _trusted:
    app.config['TRUSTED_HOSTS'] = [h.strip().lower().replace('_', '-')
                                   for h in _trusted.split(',') if h.strip()]


class _HostNormalizeMiddleware:
    """WSGI middleware: lowercase and replace underscores in Host header."""
    def __init__(self, wsgi_app):
        self._app = wsgi_app

    def __call__(self, environ, start_response):
        host = environ.get('HTTP_HOST', '')
        if host:
            environ['HTTP_HOST'] = host.lower().replace('_', '-')
        return self._app(environ, start_response)


app.wsgi_app = _HostNormalizeMiddleware(app.wsgi_app)

class RESTService:
    """REST API service implementation"""
    
    def __init__(self, db):
        self.db = db
    
    def get_users(self, page=1, per_page=10, search=''):
        """Get users with pagination and search"""
        offset = (page - 1) * per_page
        
        # Build search condition
        search_condition = ""
        search_params = []
        if search:
            search_condition = "AND (u.username LIKE %s OR u.email LIKE %s OR u.first_name LIKE %s OR u.last_name LIKE %s)"
            search_term = f"%{search}%"
            search_params = [search_term, search_term, search_term, search_term]
        
        query = f"""
        SELECT u.id, u.username, u.email, u.first_name, u.last_name, 
               u.domain, u.is_active, u.created_at,
               GROUP_CONCAT(g.group_name) as groups
        FROM users u
        LEFT JOIN user_groups ug ON u.id = ug.user_id
        LEFT JOIN groups g ON ug.group_id = g.id
        WHERE u.is_active = TRUE {search_condition}
        GROUP BY u.id
        ORDER BY u.created_at DESC
        LIMIT %s OFFSET %s
        """
        params = search_params + [per_page, offset]
        return self.db.execute_query(query, params)
    
    def get_users_count(self, search=''):
        """Get total count of users with search"""
        search_condition = ""
        search_params = []
        if search:
            search_condition = "AND (username LIKE %s OR email LIKE %s OR first_name LIKE %s OR last_name LIKE %s)"
            search_term = f"%{search}%"
            search_params = [search_term, search_term, search_term, search_term]
        
        query = f"SELECT COUNT(*) as count FROM users WHERE is_active = TRUE {search_condition}"
        result = self.db.execute_query(query, search_params)
        return result[0]['count'] if result else 0
    
    def get_user_by_id(self, user_id):
        """Get user by ID"""
        query = """
        SELECT u.*, GROUP_CONCAT(g.group_name) as groups,
               GROUP_CONCAT(p.permission_name) as permissions
        FROM users u
        LEFT JOIN user_groups ug ON u.id = ug.user_id
        LEFT JOIN groups g ON ug.group_id = g.id
        LEFT JOIN group_permissions gp ON g.id = gp.group_id
        LEFT JOIN permissions p ON gp.permission_id = p.id
        WHERE u.id = %s AND u.is_active = TRUE
        GROUP BY u.id
        """
        result = self.db.execute_query(query, (user_id,))
        return result[0] if result else None
    
    def get_user_by_email(self, email):
        """Get user by email"""
        query = """
        SELECT u.*, GROUP_CONCAT(g.group_name) as groups,
               GROUP_CONCAT(p.permission_name) as permissions
        FROM users u
        LEFT JOIN user_groups ug ON u.id = ug.user_id
        LEFT JOIN groups g ON ug.group_id = g.id
        LEFT JOIN group_permissions gp ON g.id = gp.group_id
        LEFT JOIN permissions p ON gp.permission_id = p.id
        WHERE u.email = %s AND u.is_active = TRUE
        GROUP BY u.id
        """
        result = self.db.execute_query(query, (email,))
        return result[0] if result else None
    
    def get_services(self, page=1, per_page=10, search=''):
        """Get services with pagination and search"""
        offset = (page - 1) * per_page
        
        # Build search condition
        search_condition = ""
        search_params = []
        if search:
            search_condition = "AND (service_name LIKE %s OR service_type LIKE %s OR description LIKE %s)"
            search_term = f"%{search}%"
            search_params = [search_term, search_term, search_term]
        
        query = f"""
        SELECT * FROM services 
        WHERE is_active = TRUE {search_condition}
        ORDER BY service_name
        LIMIT %s OFFSET %s
        """
        params = search_params + [per_page, offset]
        return self.db.execute_query(query, params)
    
    def get_services_count(self, search=''):
        """Get total count of services with search"""
        search_condition = ""
        search_params = []
        if search:
            search_condition = "AND (service_name LIKE %s OR service_type LIKE %s OR description LIKE %s)"
            search_term = f"%{search}%"
            search_params = [search_term, search_term, search_term]
        
        query = f"SELECT COUNT(*) as count FROM services WHERE is_active = TRUE {search_condition}"
        result = self.db.execute_query(query, search_params)
        return result[0]['count'] if result else 0
    
    def create_service(self, service_data):
        """Create new service"""
        query = """
        INSERT INTO services (service_name, service_type, endpoint, port, protocol, description)
        VALUES (%s, %s, %s, %s, %s, %s)
        """
        try:
            self.db.execute_update(query, (
                service_data['service_name'],
                service_data['service_type'],
                service_data.get('endpoint', ''),
                service_data.get('port', None),
                service_data.get('protocol', 'HTTP'),
                service_data.get('description', '')
            ))
            return True
        except Exception as e:
            logger.error(f"Error creating service: {e}")
            return False
    
    def get_service_by_name(self, service_name):
        """Get service by name"""
        query = "SELECT * FROM services WHERE service_name = %s AND is_active = TRUE"
        result = self.db.execute_query(query, (service_name,))
        return result[0] if result else None
    
    def get_service_by_id(self, service_id):
        """Get service by ID"""
        query = "SELECT * FROM services WHERE id = %s AND is_active = TRUE"
        result = self.db.execute_query(query, (service_id,))
        return result[0] if result else None
    
    def update_service(self, service_id, service_data):
        """Update service"""
        query = """
        UPDATE services 
        SET service_name = %s, service_type = %s, endpoint = %s, port = %s, protocol = %s, description = %s
        WHERE id = %s
        """
        try:
            self.db.execute_update(query, (
                service_data['service_name'],
                service_data['service_type'],
                service_data.get('endpoint', ''),
                service_data.get('port', None),
                service_data.get('protocol', 'HTTP'),
                service_data.get('description', ''),
                service_id
            ))
            return True
        except Exception as e:
            logger.error(f"Error updating service: {e}")
            return False
    
    def delete_service(self, service_id):
        """Delete service (soft delete)"""
        query = "UPDATE services SET is_active = FALSE WHERE id = %s"
        try:
            self.db.execute_update(query, (service_id,))
            return True
        except Exception as e:
            logger.error(f"Error deleting service: {e}")
            return False
    
    def delete_user(self, user_id):
        """Delete user (soft delete)"""
        query = "UPDATE users SET is_active = FALSE WHERE id = %s"
        try:
            self.db.execute_update(query, (user_id,))
            return True
        except Exception as e:
            logger.error(f"Error deleting user: {e}")
            return False
    
    def get_audit_logs(self, limit=100):
        """Get audit logs"""
        query = """
        SELECT al.*, u.email, u.username
        FROM audit_logs al
        LEFT JOIN users u ON al.user_id = u.id
        ORDER BY al.created_at DESC
        LIMIT %s
        """
        return self.db.execute_query(query, (limit,))
    
    def create_user(self, user_data):
        """Create new user"""
        query = """
        INSERT INTO users (username, email, first_name, last_name, domain)
        VALUES (%s, %s, %s, %s, %s)
        """
        try:
            self.db.execute_update(query, (
                user_data['username'],
                user_data['email'],
                user_data.get('first_name', ''),
                user_data.get('last_name', ''),
                user_data.get('domain', 'blackholeorg.com')
            ))
            return True
        except Exception as e:
            logger.error(f"Error creating user: {e}")
            return False

    def register_user(self, user_data):
        """Register a new user with password"""
        password = user_data.get('password', '')
        if not password:
            return False, 'Password is required'
        password_hash = bcrypt.hashpw(password.encode(), bcrypt.gensalt()).decode()
        query = """
        INSERT INTO users (username, email, password_hash, first_name, last_name, domain)
        VALUES (%s, %s, %s, %s, %s, %s)
        """
        try:
            self.db.execute_update(query, (
                user_data['username'],
                user_data['email'],
                password_hash,
                user_data.get('first_name', ''),
                user_data.get('last_name', ''),
                user_data.get('domain', 'blackholeorg.com')
            ))
            return True, 'User registered successfully'
        except Exception as e:
            logger.error(f"Error registering user: {e}")
            return False, str(e)

    def authenticate_user(self, email, password):
        """Authenticate user by email and password, return user data or None"""
        query = "SELECT * FROM users WHERE email = %s AND is_active = TRUE"
        result = self.db.execute_query(query, (email,))
        if not result:
            return None
        user = result[0]
        stored_hash = user.get('password_hash')
        if not stored_hash:
            return None
        if bcrypt.checkpw(password.encode(), stored_hash.encode()):
            return user
        return None

    def set_user_services(self, user_id, services):
        """Set which services (API, CMD, DB) a user can access"""
        # Remove existing service groups for this user
        self.db.execute_update(
            "DELETE ug FROM user_groups ug JOIN groups g ON ug.group_id = g.id WHERE ug.user_id = %s AND g.group_name LIKE 'svc_%%'",
            (user_id,))
        # Add new service groups
        for svc in services:
            group_name = 'svc_' + svc
            group = self.db.execute_query("SELECT id FROM groups WHERE group_name = %s", (group_name,))
            if group:
                self.db.execute_update("INSERT IGNORE INTO user_groups (user_id, group_id) VALUES (%s, %s)", (user_id, group[0]['id']))

    def get_user_services(self, user_id):
        """Get list of services a user can access (e.g. ['API', 'CMD', 'DB'])"""
        query = """
        SELECT g.group_name FROM user_groups ug
        JOIN groups g ON ug.group_id = g.id
        WHERE ug.user_id = %s AND g.group_name LIKE 'svc_%%'
        """
        rows = self.db.execute_query(query, (user_id,))
        return [r['group_name'].replace('svc_', '') for r in rows]
    
    def update_user(self, user_id, user_data):
        """Update user"""
        query = """
        UPDATE users 
        SET username = %s, email = %s, first_name = %s, last_name = %s, domain = %s
        WHERE id = %s
        """
        try:
            self.db.execute_update(query, (
                user_data['username'],
                user_data['email'],
                user_data.get('first_name', ''),
                user_data.get('last_name', ''),
                user_data.get('domain', 'blackholeorg.com'),
                user_id
            ))
            return True
        except Exception as e:
            logger.error(f"Error updating user: {e}")
            return False

rest_service = RESTService(db_connection)

# ── Parts Inventory CRUD ────────────────────────────────────────────

@app.route('/api/parts', methods=['GET'])
@require_auth
def list_parts():
    """List parts with optional search and category filter"""
    try:
        search = request.args.get('search', '')
        category = request.args.get('category', '')
        status = request.args.get('status', '')
        page = int(request.args.get('page', 1))
        per_page = int(request.args.get('per_page', 50))
        offset = (page - 1) * per_page

        where_clauses = []
        params = []
        if search:
            where_clauses.append("(part_number LIKE %s OR name LIKE %s OR description LIKE %s)")
            params.extend([f'%{search}%'] * 3)
        if category:
            where_clauses.append("category = %s")
            params.append(category)
        if status:
            where_clauses.append("status = %s")
            params.append(status)

        where_sql = (' WHERE ' + ' AND '.join(where_clauses)) if where_clauses else ''

        count_row = db_connection.execute_query(f"SELECT COUNT(*) as total FROM parts_inventory{where_sql}", tuple(params))
        total = count_row[0]['total'] if count_row else 0

        rows = db_connection.execute_query(
            f"SELECT * FROM parts_inventory{where_sql} ORDER BY part_number LIMIT %s OFFSET %s",
            tuple(params + [per_page, offset])
        )

        categories = db_connection.execute_query("SELECT DISTINCT category FROM parts_inventory ORDER BY category")
        cat_list = [r['category'] for r in categories] if categories else []

        return jsonify({
            'success': True,
            'data': rows or [],
            'categories': cat_list,
            'pagination': {'page': page, 'per_page': per_page, 'total': total}
        })
    except Exception as e:
        logger.error(f"Error listing parts: {e}")
        return jsonify({'error': str(e)}), 500


@app.route('/api/parts/<int:part_id>', methods=['GET'])
@require_auth
def get_part(part_id):
    """Get a single part by ID"""
    try:
        rows = db_connection.execute_query("SELECT * FROM parts_inventory WHERE id = %s", (part_id,))
        if not rows:
            return jsonify({'error': 'Part not found'}), 404
        return jsonify({'success': True, 'data': rows[0]})
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/parts', methods=['POST'])
@require_auth
def create_part():
    """Create a new part"""
    try:
        data = request.get_json()
        required = ['part_number', 'name']
        for f in required:
            if not data.get(f):
                return jsonify({'error': f'{f} is required'}), 400

        qty = int(data.get('quantity', 0))
        min_qty = int(data.get('min_quantity', 5))
        if qty == 0:
            auto_status = 'Out of Stock'
        elif qty <= min_qty:
            auto_status = 'Low Stock'
        else:
            auto_status = 'In Stock'

        db_connection.execute_update(
            """INSERT INTO parts_inventory
               (part_number, name, description, category, quantity, min_quantity,
                unit_price, location, supplier, status)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
            (
                data['part_number'], data['name'],
                data.get('description', ''), data.get('category', 'General'),
                qty, min_qty,
                float(data.get('unit_price', 0)),
                data.get('location', ''), data.get('supplier', ''),
                data.get('status', auto_status),
            )
        )
        return jsonify({'success': True, 'message': f"Part {data['part_number']} created"}), 201
    except Exception as e:
        logger.error(f"Error creating part: {e}")
        return jsonify({'error': str(e)}), 500


@app.route('/api/parts/<int:part_id>', methods=['PUT'])
@require_auth
def update_part(part_id):
    """Update an existing part"""
    try:
        data = request.get_json()
        fields = []
        params = []
        for col in ['part_number','name','description','category','quantity',
                     'min_quantity','unit_price','location','supplier','status']:
            if col in data:
                fields.append(f"{col} = %s")
                params.append(data[col])
        if not fields:
            return jsonify({'error': 'No fields to update'}), 400
        params.append(part_id)
        db_connection.execute_update(
            f"UPDATE parts_inventory SET {', '.join(fields)} WHERE id = %s",
            tuple(params)
        )

        # Auto-update status based on quantity
        rows = db_connection.execute_query("SELECT quantity, min_quantity, status FROM parts_inventory WHERE id = %s", (part_id,))
        if rows and rows[0]['status'] != 'Discontinued':
            r = rows[0]
            if r['quantity'] == 0:
                new_status = 'Out of Stock'
            elif r['quantity'] <= r['min_quantity']:
                new_status = 'Low Stock'
            else:
                new_status = 'In Stock'
            if new_status != r['status']:
                db_connection.execute_update("UPDATE parts_inventory SET status = %s WHERE id = %s", (new_status, part_id))

        updated = db_connection.execute_query("SELECT * FROM parts_inventory WHERE id = %s", (part_id,))
        return jsonify({'success': True, 'message': 'Part updated', 'data': updated[0] if updated else None})
    except Exception as e:
        logger.error(f"Error updating part: {e}")
        return jsonify({'error': str(e)}), 500


@app.route('/api/parts/<int:part_id>', methods=['DELETE'])
@require_auth
def delete_part(part_id):
    """Delete a part"""
    try:
        rows = db_connection.execute_query("SELECT part_number FROM parts_inventory WHERE id = %s", (part_id,))
        if not rows:
            return jsonify({'error': 'Part not found'}), 404
        db_connection.execute_update("DELETE FROM parts_inventory WHERE id = %s", (part_id,))
        return jsonify({'success': True, 'message': f"Part {rows[0]['part_number']} deleted"})
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/parts/summary', methods=['GET'])
@require_auth
def parts_summary():
    """Get inventory summary stats"""
    try:
        total = db_connection.execute_query("SELECT COUNT(*) as cnt FROM parts_inventory")
        in_stock = db_connection.execute_query("SELECT COUNT(*) as cnt FROM parts_inventory WHERE status='In Stock'")
        low = db_connection.execute_query("SELECT COUNT(*) as cnt FROM parts_inventory WHERE status='Low Stock'")
        out = db_connection.execute_query("SELECT COUNT(*) as cnt FROM parts_inventory WHERE status='Out of Stock'")
        value = db_connection.execute_query("SELECT COALESCE(SUM(quantity * unit_price), 0) as total_value FROM parts_inventory")
        return jsonify({
            'success': True,
            'total_parts': total[0]['cnt'],
            'in_stock': in_stock[0]['cnt'],
            'low_stock': low[0]['cnt'],
            'out_of_stock': out[0]['cnt'],
            'total_value': float(value[0]['total_value']),
        })
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/')
def index():
    """Service index - redirect to cloud-connector"""
    # REST service should be accessed through cloud-connector, not directly
    # Redirect to cloud-connector's REST service page
    return redirect('http://localhost:5050/services/rest-service', code=302)

@app.route('/css/<path:filename>')
def css_files(filename):
    """Serve CSS files"""
    return send_from_directory('static/css', filename)

@app.route('/js/<path:filename>')
def js_files(filename):
    """Serve JS files"""
    return send_from_directory('static/js', filename)

@app.route('/api/users', methods=['GET'])
@require_auth
def get_users():
    """Get all users with pagination"""
    try:
        page = request.args.get('page', 1, type=int)
        per_page = request.args.get('per_page', 10, type=int)
        search = request.args.get('search', '', type=str)
        
        users = rest_service.get_users(page=page, per_page=per_page, search=search)
        total_count = rest_service.get_users_count(search=search)
        
        return jsonify({
            'success': True,
            'data': users,
            'pagination': {
                'page': page,
                'per_page': per_page,
                'total': total_count,
                'pages': (total_count + per_page - 1) // per_page
            }
        })
    except Exception as e:
        logger.error(f"Error getting users: {e}")
        return jsonify({'error': 'Internal server error'}), 500

@app.route('/api/users/<int:user_id>', methods=['GET'])
@require_auth
def get_user(user_id):
    """Get user by ID"""
    try:
        user = rest_service.get_user_by_id(user_id)
        if user:
            return jsonify({
                'success': True,
                'data': user
            })
        else:
            return jsonify({'error': 'User not found'}), 404
    except Exception as e:
        logger.error(f"Error getting user: {e}")
        return jsonify({'error': 'Internal server error'}), 500

@app.route('/api/users', methods=['POST'])
@require_auth
def create_user():
    """Create new user"""
    try:
        data = request.get_json()
        
        # Validate required fields
        required_fields = ['username', 'email']
        for field in required_fields:
            if field not in data:
                return jsonify({'error': f'{field} is required'}), 400
        
        success = rest_service.create_user(data)
        if success:
            # Get the created user data
            created_user = rest_service.get_user_by_email(data['email'])
            return jsonify({
                'success': True, 
                'message': 'User created successfully',
                'data': created_user
            })
        else:
            return jsonify({'error': 'Failed to create user'}), 500
            
    except Exception as e:
        logger.error(f"Error creating user: {e}")
        return jsonify({'error': 'Internal server error'}), 500

@app.route('/api/users/<int:user_id>', methods=['PUT'])
@require_auth
def update_user(user_id):
    """Update user — supports password, username, email, services updates"""
    try:
        data = request.get_json()

        # Password-only update
        if 'password' in data and len(data) == 1:
            password_hash = bcrypt.hashpw(data['password'].encode(), bcrypt.gensalt()).decode()
            rest_service.db.execute_update(
                "UPDATE users SET password_hash = %s WHERE id = %s",
                (password_hash, user_id)
            )
            return jsonify({'success': True, 'message': 'Password updated successfully'})

        # Full update requires username + email
        required_fields = ['username', 'email']
        for field in required_fields:
            if field not in data:
                return jsonify({'error': f'{field} is required'}), 400

        # Update password if included
        if 'password' in data:
            password_hash = bcrypt.hashpw(data['password'].encode(), bcrypt.gensalt()).decode()
            rest_service.db.execute_update(
                "UPDATE users SET password_hash = %s WHERE id = %s",
                (password_hash, user_id)
            )

        success = rest_service.update_user(user_id, data)
        if success:
            updated_user = rest_service.get_user_by_id(user_id)
            return jsonify({
                'success': True,
                'message': 'User updated successfully',
                'data': updated_user
            })
        else:
            return jsonify({'error': 'Failed to update user'}), 500

    except Exception as e:
        logger.error(f"Error updating user: {e}")
        return jsonify({'error': 'Internal server error'}), 500

@app.route('/api/users/<int:user_id>', methods=['DELETE'])
@require_auth
def delete_user(user_id):
    """Delete user (soft delete)"""
    try:
        success = rest_service.delete_user(user_id)
        if success:
            return jsonify({'success': True, 'message': 'User deleted successfully'})
        else:
            return jsonify({'error': 'Failed to delete user'}), 500
            
    except Exception as e:
        logger.error(f"Error deleting user: {e}")
        return jsonify({'error': 'Internal server error'}), 500

@app.route('/api/services', methods=['GET'])
@require_auth
def get_services():
    """Get all services with pagination"""
    try:
        page = request.args.get('page', 1, type=int)
        per_page = request.args.get('per_page', 10, type=int)
        search = request.args.get('search', '', type=str)
        
        services = rest_service.get_services(page=page, per_page=per_page, search=search)
        total_count = rest_service.get_services_count(search=search)
        
        return jsonify({
            'success': True,
            'data': services,
            'pagination': {
                'page': page,
                'per_page': per_page,
                'total': total_count,
                'pages': (total_count + per_page - 1) // per_page
            }
        })
    except Exception as e:
        logger.error(f"Error getting services: {e}")
        return jsonify({'error': 'Internal server error'}), 500

@app.route('/api/services', methods=['POST'])
@require_auth
def create_service():
    """Create new service"""
    try:
        data = request.get_json()
        
        # Validate required fields
        required_fields = ['service_name', 'service_type']
        for field in required_fields:
            if field not in data:
                return jsonify({'error': f'{field} is required'}), 400
        
        # Check if service already exists
        existing_service = rest_service.get_service_by_name(data['service_name'])
        if existing_service:
            return jsonify({'error': 'Service with this name already exists'}), 409
        
        success = rest_service.create_service(data)
        if success:
            # Get the created service data
            created_service = rest_service.get_service_by_name(data['service_name'])
            return jsonify({
                'success': True, 
                'message': 'Service created successfully',
                'data': created_service
            })
        else:
            return jsonify({'error': 'Failed to create service'}), 500
            
    except Exception as e:
        logger.error(f"Error creating service: {e}")
        return jsonify({'error': 'Internal server error'}), 500

@app.route('/api/services/<int:service_id>', methods=['GET'])
@require_auth
def get_service(service_id):
    """Get service by ID"""
    try:
        service = rest_service.get_service_by_id(service_id)
        if service:
            return jsonify({
                'success': True,
                'data': service
            })
        else:
            return jsonify({'error': 'Service not found'}), 404
    except Exception as e:
        logger.error(f"Error getting service: {e}")
        return jsonify({'error': 'Internal server error'}), 500

@app.route('/api/services/<int:service_id>', methods=['PUT'])
@require_auth
def update_service(service_id):
    """Update service"""
    try:
        data = request.get_json()
        
        # Validate required fields
        required_fields = ['service_name', 'service_type']
        for field in required_fields:
            if field not in data:
                return jsonify({'error': f'{field} is required'}), 400
        
        success = rest_service.update_service(service_id, data)
        if success:
            # Get updated service data
            updated_service = rest_service.get_service_by_id(service_id)
            return jsonify({
                'success': True, 
                'message': 'Service updated successfully',
                'data': updated_service
            })
        else:
            return jsonify({'error': 'Failed to update service'}), 500
            
    except Exception as e:
        logger.error(f"Error updating service: {e}")
        return jsonify({'error': 'Internal server error'}), 500

@app.route('/api/services/<int:service_id>', methods=['DELETE'])
@require_auth
def delete_service(service_id):
    """Delete service (soft delete)"""
    try:
        success = rest_service.delete_service(service_id)
        if success:
            return jsonify({'success': True, 'message': 'Service deleted successfully'})
        else:
            return jsonify({'error': 'Failed to delete service'}), 500
            
    except Exception as e:
        logger.error(f"Error deleting service: {e}")
        return jsonify({'error': 'Internal server error'}), 500

@app.route('/api/audit-logs', methods=['GET'])
@require_auth
def get_audit_logs():
    """Get audit logs"""
    try:
        limit = request.args.get('limit', 100, type=int)
        logs = rest_service.get_audit_logs(limit)
        return jsonify({
            'success': True,
            'data': logs,
            'count': len(logs)
        })
    except Exception as e:
        logger.error(f"Error getting audit logs: {e}")
        return jsonify({'error': 'Internal server error'}), 500

@app.route('/api/data', methods=['GET'])
@require_auth
def get_data():
    """Get sample data"""
    sample_data = {
        'timestamp': datetime.utcnow().isoformat(),
        'service': 'rest-service',
        'data': [
            {'id': 1, 'name': 'Sample Data 1', 'value': 'Value 1'},
            {'id': 2, 'name': 'Sample Data 2', 'value': 'Value 2'},
            {'id': 3, 'name': 'Sample Data 3', 'value': 'Value 3'}
        ]
    }
    return jsonify(sample_data)

@app.route('/api/data', methods=['POST'])
@require_auth
def create_data():
    """Create sample data"""
    try:
        data = request.get_json()
        
        # Simulate data creation
        new_data = {
            'id': int(datetime.utcnow().timestamp()),
            'name': data.get('name', 'New Data'),
            'value': data.get('value', 'New Value'),
            'created_at': datetime.utcnow().isoformat()
        }
        
        return jsonify({
            'success': True,
            'message': 'Data created successfully',
            'data': new_data
        })
        
    except Exception as e:
        logger.error(f"Error creating data: {e}")
        return jsonify({'error': 'Internal server error'}), 500

# Valid service access values
VALID_SERVICES = ['API', 'CMD', 'DB']


@app.route('/api/register', methods=['POST'])
def register():
    """Register a new user with password and service access list.

    Body: {"username":"x","email":"x","password":"x","services":["API","CMD","DB"]}
    services is optional — defaults to all services.
    """
    try:
        data = request.get_json()
        required_fields = ['username', 'email', 'password']
        for field in required_fields:
            if field not in data:
                return jsonify({'error': f'{field} is required'}), 400

        # Check if user already exists
        existing = rest_service.get_user_by_email(data['email'])
        if existing:
            return jsonify({'error': 'User with this email already exists'}), 409

        # Validate services list
        services = data.get('services', VALID_SERVICES)
        if not isinstance(services, list):
            return jsonify({'error': 'services must be a list (e.g. ["API","CMD","DB"])'}), 400
        for s in services:
            if s not in VALID_SERVICES:
                return jsonify({'error': f'Invalid service: {s}. Valid: {VALID_SERVICES}'}), 400

        success, msg = rest_service.register_user(data)
        if success:
            user = rest_service.get_user_by_email(data['email'])
            # Store services as comma-separated in the domain field (or a dedicated column if available)
            # For now, store in groups via the group system
            rest_service.set_user_services(user['id'], services)
            user = rest_service.get_user_by_email(data['email'])
            return jsonify({
                'success': True,
                'message': msg,
                'data': user,
                'services': services,
            })
        else:
            return jsonify({'error': msg}), 500
    except Exception as e:
        logger.error(f"Error registering user: {e}")
        return jsonify({'error': 'Internal server error'}), 500


@app.route('/api/login', methods=['POST'])
def login():
    """Authenticate user and return JWT token with service access.

    Body: {"email":"x","password":"x"}
    Returns: token + user info + services the user can access.
    """
    try:
        data = request.get_json()
        email = data.get('email')
        password = data.get('password')

        if not email or not password:
            return jsonify({'error': 'Email and password are required'}), 400

        user = rest_service.authenticate_user(email, password)
        if not user:
            return jsonify({'error': 'Invalid email or password'}), 401

        # Get user's allowed services
        services = rest_service.get_user_services(user['id'])

        token = jwt.encode({
            'user_id': user['id'],
            'email': user['email'],
            'username': user['username'],
            'services': services,
            'exp': datetime.utcnow() + timedelta(hours=24)
        }, JWT_SECRET, algorithm='HS256')

        return jsonify({
            'success': True,
            'token': token,
            'user': {
                'id': user['id'],
                'email': user['email'],
                'username': user['username'],
            },
            'services': services,
        })
    except Exception as e:
        logger.error(f"Error during login: {e}")
        return jsonify({'error': 'Internal server error'}), 500


@app.route('/health')
def health_check():
    """Health check endpoint"""
    return jsonify({
        'status': 'healthy',
        'timestamp': datetime.utcnow().isoformat(),
        'service': 'rest-service',
        'version': '1.0.0'
    })

if __name__ == '__main__':
    port = int(os.getenv('PORT', 8010))
    debug = os.getenv('DEBUG', 'False').lower() == 'true'
    
    logger.info(f"Starting REST service on port {port}")
    app.run(host='0.0.0.0', port=port, debug=debug)
