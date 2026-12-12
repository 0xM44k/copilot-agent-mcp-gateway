#!/usr/bin/env python3
"""
Database Connection Module for Cloud Connector
Handles MariaDB connections and database operations
"""

import pymysql
import os
import logging
from contextlib import contextmanager
from typing import Optional, Dict, List, Any
import json
from datetime import datetime, timedelta
import bcrypt

# Configure logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

class DatabaseConnection:
    """MariaDB database connection handler"""
    
    def __init__(self):
        self.host = os.getenv('DB_HOST', 'mariadb')
        self.port = int(os.getenv('DB_PORT', '3306'))
        self.user = os.getenv('DB_USER', 'clouduser')
        self.password = os.getenv('DB_PASSWORD', 'cloudpass')
        self.database = os.getenv('DB_NAME', 'cloud_connector_db')
        self.charset = 'utf8mb4'
        
    @contextmanager
    def get_connection(self):
        """Context manager for database connections"""
        connection = None
        try:
            connection = pymysql.connect(
                host=self.host,
                port=self.port,
                user=self.user,
                password=self.password,
                database=self.database,
                charset=self.charset,
                autocommit=True,
                cursorclass=pymysql.cursors.DictCursor
            )
            yield connection
        except Exception as e:
            logger.error(f"Database connection error: {e}")
            if connection:
                connection.rollback()
            raise
        finally:
            if connection:
                connection.close()
    
    def execute_query(self, query: str, params: tuple = None) -> List[Dict]:
        """Execute a SELECT query and return results"""
        with self.get_connection() as conn:
            with conn.cursor() as cursor:
                cursor.execute(query, params)
                return cursor.fetchall()
    
    def execute_update(self, query: str, params: tuple = None) -> int:
        """Execute an INSERT/UPDATE/DELETE query and return affected rows"""
        with self.get_connection() as conn:
            with conn.cursor() as cursor:
                cursor.execute(query, params)
                return cursor.rowcount

class UserManager:
    """User management operations"""
    
    def __init__(self, db: DatabaseConnection):
        self.db = db
    
    def authenticate_user(self, email: str, password: str) -> Optional[Dict]:
        """Authenticate user with email and password"""
        query = """
        SELECT u.*, g.group_name, p.permission_name, p.resource_type, p.resource_path
        FROM users u
        LEFT JOIN user_groups ug ON u.id = ug.user_id
        LEFT JOIN groups g ON ug.group_id = g.id
        LEFT JOIN group_permissions gp ON g.id = gp.group_id
        LEFT JOIN permissions p ON gp.permission_id = p.id
        WHERE u.email = %s AND u.is_active = TRUE
        """
        
        results = self.db.execute_query(query, (email,))
        if not results:
            return None
        
        # Group results by user
        user_data = results[0]
        user_data['groups'] = list(set([r['group_name'] for r in results if r['group_name']]))
        user_data['permissions'] = list(set([r['permission_name'] for r in results if r['permission_name']]))
        
        # Check password if user has a password hash
        if user_data.get('password_hash'):
            try:
                # Verify password using bcrypt
                if not bcrypt.checkpw(password.encode('utf-8'), user_data['password_hash'].encode('utf-8')):
                    return None
            except Exception as e:
                logger.error(f"Password verification error: {e}")
                return None
        else:
            # User doesn't have a password hash (Azure-only user)
            logger.warning(f"User {email} has no password hash - Azure AD only")
            return None
        
        return user_data
    
    def get_user_by_token(self, token_hash: str) -> Optional[Dict]:
        """Get user by SSO token hash"""
        query = """
        SELECT u.*, g.group_name, p.permission_name, p.resource_type, p.resource_path
        FROM users u
        JOIN sso_tokens st ON u.id = st.user_id
        LEFT JOIN user_groups ug ON u.id = ug.user_id
        LEFT JOIN groups g ON ug.group_id = g.id
        LEFT JOIN group_permissions gp ON g.id = gp.group_id
        LEFT JOIN permissions p ON gp.permission_id = p.id
        WHERE st.token_hash = %s 
        AND st.is_active = TRUE 
        AND st.expires_at > NOW()
        AND u.is_active = TRUE
        """
        
        results = self.db.execute_query(query, (token_hash,))
        if not results:
            return None
        
        # Group results by user
        user_data = results[0]
        user_data['groups'] = list(set([r['group_name'] for r in results if r['group_name']]))
        user_data['permissions'] = list(set([r['permission_name'] for r in results if r['permission_name']]))
        
        return user_data
    
    def create_sso_token(self, user_id: int, token_hash: str, token_type: str = 'JWT', expiry_hours: int = 1) -> bool:
        """Create a new SSO token"""
        expires_at = datetime.now() + timedelta(hours=expiry_hours)
        
        query = """
        INSERT INTO sso_tokens (user_id, token_hash, token_type, expires_at)
        VALUES (%s, %s, %s, %s)
        """
        
        try:
            self.db.execute_update(query, (user_id, token_hash, token_type, expires_at))
            return True
        except Exception as e:
            logger.error(f"Error creating SSO token: {e}")
            return False
    
    def revoke_token(self, token_hash: str) -> bool:
        """Revoke an SSO token"""
        query = "UPDATE sso_tokens SET is_active = FALSE WHERE token_hash = %s"
        try:
            self.db.execute_update(query, (token_hash,))
            return True
        except Exception as e:
            logger.error(f"Error revoking token: {e}")
            return False
    
    def get_user_by_email(self, email: str) -> Optional[Dict]:
        """Get user by email"""
        query = """
        SELECT u.*, g.group_name, p.permission_name, p.resource_type, p.resource_path
        FROM users u
        LEFT JOIN user_groups ug ON u.id = ug.user_id
        LEFT JOIN groups g ON ug.group_id = g.id
        LEFT JOIN group_permissions gp ON g.id = gp.group_id
        LEFT JOIN permissions p ON gp.permission_id = p.id
        WHERE u.email = %s AND u.is_active = TRUE
        """
        results = self.db.execute_query(query, (email,))
        if not results:
            return None
        
        # Group results by user
        user_data = results[0].copy()
        user_data['groups'] = list(set([r['group_name'] for r in results if r['group_name']]))
        user_data['permissions'] = list(set([r['permission_name'] for r in results if r['permission_name']]))
        
        return user_data
    
    def get_user_by_id(self, user_id: int) -> Optional[Dict]:
        """Get user by ID"""
        query = """
        SELECT u.*, g.group_name, p.permission_name, p.resource_type, p.resource_path
        FROM users u
        LEFT JOIN user_groups ug ON u.id = ug.user_id
        LEFT JOIN groups g ON ug.group_id = g.id
        LEFT JOIN group_permissions gp ON g.id = gp.group_id
        LEFT JOIN permissions p ON gp.permission_id = p.id
        WHERE u.id = %s AND u.is_active = TRUE
        """
        results = self.db.execute_query(query, (user_id,))
        if not results:
            return None
        
        # Group results by user
        user_data = results[0].copy()
        user_data['groups'] = list(set([r['group_name'] for r in results if r['group_name']]))
        user_data['permissions'] = list(set([r['permission_name'] for r in results if r['permission_name']]))
        
        return user_data
    
    def create_user(self, email: str, username: str, password_hash: str = None, 
                   groups: list = None, first_name: str = None, last_name: str = None, 
                   domain: str = 'blackholeorg.com') -> int:
        """Create a new user"""
        query = """
        INSERT INTO users (email, username, password_hash, first_name, last_name, domain)
        VALUES (%s, %s, %s, %s, %s, %s)
        """
        try:
            self.db.execute_update(query, (email, username, password_hash, first_name, last_name, domain))
            
            # Get the created user ID
            user_query = "SELECT id FROM users WHERE email = %s"
            result = self.db.execute_query(user_query, (email,))
            user_id = result[0]['id'] if result else None
            
            # Add user to groups if specified
            if user_id and groups:
                for group_name in groups:
                    self.add_user_to_group(user_id, group_name)
            
            return user_id
        except Exception as e:
            logger.error(f"Error creating user: {e}")
            return None
    
    def update_last_login(self, user_id: int) -> bool:
        """Update user's last login timestamp"""
        query = "UPDATE users SET updated_at = NOW() WHERE id = %s"
        try:
            self.db.execute_update(query, (user_id,))
            return True
        except Exception as e:
            logger.error(f"Error updating last login: {e}")
            return False
    
    def record_login_attempt(self, email: str, ip_address: str, user_agent: str, 
                            success: bool, user_id: int = None, failure_reason: str = None) -> bool:
        """Record login attempt in database for security tracking"""
        query = """
        INSERT INTO login_attempts (email, ip_address, user_agent, success, user_id, failure_reason)
        VALUES (%s, %s, %s, %s, %s, %s)
        """
        try:
            self.db.execute_update(query, (email, ip_address, user_agent, success, user_id, failure_reason))
            return True
        except Exception as e:
            logger.error(f"Error recording login attempt: {e}")
            return False
    
    def get_failed_login_attempts(self, email: str = None, ip_address: str = None, 
                                  minutes: int = 15) -> int:
        """Get count of failed login attempts in the last N minutes"""
        query = """
        SELECT COUNT(*) as attempt_count
        FROM login_attempts
        WHERE success = FALSE
        AND attempted_at >= DATE_SUB(NOW(), INTERVAL %s MINUTE)
        """
        params = [minutes]
        
        if email:
            query += " AND email = %s"
            params.append(email)
        elif ip_address:
            query += " AND ip_address = %s"
            params.append(ip_address)
        
        try:
            result = self.db.execute_query(query, tuple(params))
            return result[0]['attempt_count'] if result else 0
        except Exception as e:
            logger.error(f"Error getting failed login attempts: {e}")
            return 0
    
    def auto_register_user(self, email: str, password: str, ip_address: str, 
                          user_agent: str, first_name: str = None, 
                          last_name: str = None) -> Optional[Dict]:
        """Auto-register a new user if they don't exist and domain matches"""
        # Check if user already exists
        existing_user = self.get_user_by_email(email)
        if existing_user:
            return existing_user
        
        # Only auto-register users from blackholeorg.com domain
        if '@blackholeorg.com' not in email.lower():
            logger.warning(f"Auto-registration blocked for non-blackholeorg domain: {email}")
            return None
        
        # Extract username from email
        username = email.split('@')[0]
        
        # Generate password hash
        password_hash = bcrypt.hashpw(password.encode('utf-8'), bcrypt.gensalt()).decode('utf-8')
        
        # Extract name from email if not provided
        if not first_name or not last_name:
            name_parts = username.replace('.', ' ').replace('_', ' ').split()
            first_name = name_parts[0].title() if name_parts else 'User'
            last_name = name_parts[-1].title() if len(name_parts) > 1 else ''
        
        # Create user
        user_id = self.create_user(
            email=email,
            username=username,
            password_hash=password_hash,
            groups=['users'],  # Default to users group
            first_name=first_name,
            last_name=last_name,
            domain='blackholeorg.com'
        )
        
        if user_id:
            # Record successful auto-registration
            self.record_login_attempt(email, ip_address, user_agent, True, user_id, 'Auto-registered')
            logger.info(f"Auto-registered new user: {email}")
            
            # Get the created user data
            return self.get_user_by_id(user_id)
        
        return None
    
    def add_user_to_group(self, user_id: int, group_name: str) -> bool:
        """Add user to a group"""
        # First get group ID
        group_query = "SELECT id FROM groups WHERE group_name = %s"
        group_result = self.db.execute_query(group_query, (group_name,))
        
        if not group_result:
            # Create group if it doesn't exist
            create_group_query = "INSERT INTO groups (group_name, description) VALUES (%s, %s)"
            self.db.execute_update(create_group_query, (group_name, f'Auto-created group for {group_name}'))
            group_result = self.db.execute_query(group_query, (group_name,))
        
        group_id = group_result[0]['id']
        
        # Add user to group
        query = """
        INSERT IGNORE INTO user_groups (user_id, group_id)
        VALUES (%s, %s)
        """
        try:
            self.db.execute_update(query, (user_id, group_id))
            return True
        except Exception as e:
            logger.error(f"Error adding user to group: {e}")
            return False

class PermissionManager:
    """Permission management operations"""
    
    def __init__(self, db: DatabaseConnection):
        self.db = db
    
    def check_permission(self, user_id: int, permission_name: str) -> bool:
        """Check if user has specific permission"""
        query = """
        SELECT COUNT(*) as count
        FROM users u
        JOIN user_groups ug ON u.id = ug.user_id
        JOIN groups g ON ug.group_id = g.id
        JOIN group_permissions gp ON g.id = gp.group_id
        JOIN permissions p ON gp.permission_id = p.id
        WHERE u.id = %s AND p.permission_name = %s AND p.is_active = TRUE
        """
        
        result = self.db.execute_query(query, (user_id, permission_name))
        return result[0]['count'] > 0 if result else False
    
    def get_user_services(self, user_id: int) -> List[Dict]:
        """Get services user has access to"""
        query = """
        SELECT DISTINCT s.*
        FROM services s
        JOIN permissions p ON s.service_name = p.resource_path
        JOIN group_permissions gp ON p.id = gp.permission_id
        JOIN groups g ON gp.group_id = g.id
        JOIN user_groups ug ON g.id = ug.group_id
        WHERE ug.user_id = %s AND s.is_active = TRUE AND p.is_active = TRUE
        """
        
        return self.db.execute_query(query, (user_id,))
    
    def assign_permissions_to_user(self, user_id: int, permission_names: list) -> bool:
        """Assign permissions to user by adding them to appropriate groups"""
        try:
            for permission_name in permission_names:
                # Get permission details
                perm_query = "SELECT id FROM permissions WHERE permission_name = %s"
                perm_result = self.db.execute_query(perm_query, (permission_name,))
                
                if not perm_result:
                    logger.warning(f"Permission {permission_name} not found")
                    continue
                
                permission_id = perm_result[0]['id']
                
                # Get groups that have this permission
                groups_query = """
                SELECT g.id FROM groups g
                JOIN group_permissions gp ON g.id = gp.group_id
                WHERE gp.permission_id = %s
                """
                groups_result = self.db.execute_query(groups_query, (permission_id,))
                
                # Add user to groups that have this permission
                for group_row in groups_result:
                    group_id = group_row['id']
                    add_user_query = """
                    INSERT IGNORE INTO user_groups (user_id, group_id)
                    VALUES (%s, %s)
                    """
                    self.db.execute_update(add_user_query, (user_id, group_id))
            
            return True
        except Exception as e:
            logger.error(f"Error assigning permissions to user: {e}")
            return False

class AuditLogger:
    """Audit logging operations"""
    
    def __init__(self, db: DatabaseConnection):
        self.db = db
    
    def log_action(self, user_id: int, action: str, resource: str, 
                   ip_address: str = None, user_agent: str = None, 
                   success: bool = True, error_message: str = None):
        """Log user action for audit trail"""
        query = """
        INSERT INTO audit_logs (user_id, action, resource, ip_address, user_agent, success, error_message)
        VALUES (%s, %s, %s, %s, %s, %s, %s)
        """
        
        try:
            self.db.execute_update(query, (user_id, action, resource, ip_address, user_agent, success, error_message))
        except Exception as e:
            logger.error(f"Error logging audit action: {e}")

class SystemConfig:
    """System configuration management"""
    
    def __init__(self, db: DatabaseConnection):
        self.db = db
    
    def get_config(self, key: str) -> Optional[str]:
        """Get system configuration value"""
        query = "SELECT config_value FROM system_config WHERE config_key = %s"
        result = self.db.execute_query(query, (key,))
        return result[0]['config_value'] if result else None
    
    def set_config(self, key: str, value: str) -> bool:
        """Set system configuration value"""
        query = """
        INSERT INTO system_config (config_key, config_value) 
        VALUES (%s, %s) 
        ON DUPLICATE KEY UPDATE config_value = %s
        """
        
        try:
            self.db.execute_update(query, (key, value, value))
            return True
        except Exception as e:
            logger.error(f"Error setting config: {e}")
            return False

# Initialize database connection
db_connection = DatabaseConnection()
user_manager = UserManager(db_connection)
permission_manager = PermissionManager(db_connection)
audit_logger = AuditLogger(db_connection)
system_config = SystemConfig(db_connection)
