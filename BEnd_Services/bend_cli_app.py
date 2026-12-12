#!/usr/bin/env python3
"""
CLI Service
Command Line Interface service for system administration
"""

from flask import Flask, request, jsonify, render_template, send_from_directory
from flask_cors import CORS
import subprocess
import os
import logging
from datetime import datetime
import sys
import json
import jwt
import hashlib

# Add database path to sys.path
sys.path.append('/app/database/scripts')
try:
    from db_connection import db_connection, audit_logger  # type: ignore
except ImportError:
    # Fallback if db_connection is not available (shouldn't happen in production)
    db_connection = None
    audit_logger = None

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

# Werkzeug 3.1+ regex rejects Host headers with underscores/uppercase.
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

class CLIService:
    """CLI service implementation"""
    
    def __init__(self, db):
        self.db = db
        self.allowed_commands = [
            # Basic system commands
            'ls', 'pwd', 'whoami', 'date', 'uptime', 'ps', 'df', 'free',
            'cat', 'head', 'tail', 'grep', 'find', 'which', 'env', 'echo',
            'cd', 'mkdir', 'rmdir', 'touch', 'cp', 'mv', 'rm','ln', 'file', 'stat',
            'uname', 'hostname', 'id', 'groups', 'last', 'w', 'who',
            
            # Network commands
            'ping', 'curl', 'wget', 'netstat', 'ss', 'lsof', 'ip', 'ifconfig',
            'route', 'arp', 'traceroute', 'nslookup', 'dig', 'telnet', 'nc',
            'iptables', 'ufw', 'firewall-cmd', 'nmcli', 'iwconfig', 'iwlist',
            
            # Docker commands
            'docker', 'docker-compose', 'docker ps', 'docker images', 'docker logs',
            'docker stats', 'docker network', 'docker volume', 'docker system',
            'docker info', 'docker version', 'docker inspect', 'docker top',
            'docker exec', 'docker attach', 'docker port', 'docker diff',
            
            # MariaDB/MySQL commands
            'mysql', 'mariadb', 'mysqldump', 'mysqladmin', 'mysqlcheck',
            'mysql_secure_installation', 'mysql_upgrade', 'mysql_install_db',
            
            # Process and system monitoring
            'top', 'htop', 'iotop', 'nethogs', 'iftop', 'tcpdump', 'wireshark',
            'strace', 'ltrace', 'lsof', 'fuser', 'kill', 'killall', 'pkill',
            'nice', 'renice', 'nohup', 'screen', 'tmux', 'jobs', 'bg', 'fg',
            
            # File system and disk commands
            'du', 'ncdu', 'tree', 'rsync', 'tar', 'gzip', 'zip', 'unzip',
            'chmod', 'chown', 'chgrp', 'umask', 'lsattr', 'chattr',
            
            # Script execution commands
            'bash', 'sh', './', 'sudo', 'su', 'exec',
            
            # Archive and compression commands
            'bzip2', 'bunzip2', 'xz', 'unxz', '7z', 'rar', 'unrar',
            
            # Additional network tools
            'ipconfig', 'ifconfig', 'iwconfig', 'iwlist', 'nmcli', 'nmtui',
            
            # Text editors
            'nano', 'vim', 'vi', 'emacs', 'gedit',
            
            # Pre-built command shortcuts
            'system_info', 'network_info', 'docker_status', 'process_info',
            'disk_usage', 'memory_info', 'network_test', 'file_search',
            'log_files', 'environment', 'quick_ls', 'system_health',
            'container_analysis', 'full_system_diagnostic',
            'fdisk', 'parted', 'mkfs', 'fsck', 'mount', 'umount', 'blkid',
            
            # Text processing and utilities
            'awk', 'sed', 'cut', 'sort', 'uniq', 'wc', 'tr', 'base64',
            'md5sum', 'sha1sum', 'sha256sum', 'crc32', 'xxd', 'hexdump',
            'diff', 'patch', 'vim', 'nano', 'less', 'more', 'man', 'info',
            
            # System information and debugging
            'dmesg', 'journalctl', 'systemctl', 'service', 'initctl',
            'lscpu', 'lsmem', 'lsblk', 'lsusb', 'lspci', 'dmidecode',
            'sar', 'iostat', 'vmstat', 'mpstat', 'pidstat', 'free',
            'swapon', 'swapoff', 'sysctl', 'ulimit', 'getconf'
        ]
        self.blocked_commands = [
            # Dangerous system commands
            'del', 'format', 'dd', 'shred', 'wipe',
            'shutdown', 'reboot', 'halt', 'poweroff', 'init', 'systemctl stop',
            'sudo', 'su', 'passwd', 'useradd', 'userdel', 'usermod',
            'groupadd', 'groupdel', 'groupmod', 'visudo', 'crontab -e',
            
            # Network security risks
            'iptables -F', 'iptables -X', 'ufw --force', 'firewall-cmd --reload',
            
            # Docker dangerous commands
            'docker rm -f', 'docker rmi -f', 'docker system prune -f',
            'docker volume rm', 'docker network rm', 'docker kill',
            
            # Database dangerous commands
            'mysql -e "DROP', 'mysql -e "DELETE', 'mysql -e "TRUNCATE',
            'mysqldump --all-databases', 'mysqladmin drop',
            
            # File system dangerous commands
            'mkfs.ext4', 'mkfs.xfs', 'fsck -f', 'badblocks', 'e2fsck -f',
            'tune2fs', 'resize2fs', 'xfs_repair', 'xfs_admin'
        ]
    
    def is_command_allowed(self, command):
        """Check if command is allowed with enhanced validation"""
        if not command or not command.strip():
            return False
            
        cmd_parts = command.strip().split()
        if not cmd_parts:
            return False
            
        cmd = cmd_parts[0].lower()
        full_command = command.strip().lower()
        
        # Check if command is explicitly blocked
        for blocked in self.blocked_commands:
            if blocked.lower() in full_command:
                return False
        
        # Check if base command is allowed
        if cmd not in self.allowed_commands:
            # Special case for cd command
            if cmd == 'cd':
                return True
            return False
        
        # Special handling for Docker commands
        if cmd == 'docker':
            return self._is_docker_command_allowed(full_command)
        
        # Special handling for MariaDB/MySQL commands
        if cmd in ['mysql', 'mariadb']:
            return self._is_mysql_command_allowed(full_command)
        
        # Special handling for network commands
        if cmd in ['iptables', 'ufw', 'firewall-cmd']:
            return self._is_network_command_allowed(full_command)
        
        # Special handling for file system commands
        if cmd in ['chmod', 'chown', 'chgrp', 'mount', 'umount']:
            return self._is_filesystem_command_allowed(full_command)
        
        return True
    
    def _is_docker_command_allowed(self, command):
        """Check if Docker command is allowed"""
        dangerous_patterns = [
            'rm -f', 'rmi -f', 'system prune -f', 'volume rm', 'network rm',
            'kill', 'stop', 'restart', 'pause', 'unpause', 'create -f',
            'run --privileged', 'exec --privileged', 'build --no-cache'
        ]
        
        for pattern in dangerous_patterns:
            if pattern in command:
                return False
        
        return True
    
    def _is_mysql_command_allowed(self, command):
        """Check if MySQL/MariaDB command is allowed"""
        dangerous_patterns = [
            'drop database', 'drop table', 'delete from', 'truncate table',
            'alter table drop', 'create user', 'grant all', 'revoke all',
            'flush privileges', 'reset master', 'reset slave'
        ]
        
        for pattern in dangerous_patterns:
            if pattern in command:
                return False
        
        return True
    
    def _is_network_command_allowed(self, command):
        """Check if network command is allowed"""
        dangerous_patterns = [
            'iptables -f', 'iptables -x', 'ufw --force', 'firewall-cmd --reload',
            'iptables -d', 'iptables -i', 'iptables -o', 'ufw delete'
        ]
        
        for pattern in dangerous_patterns:
            if pattern in command:
                return False
        
        return True
    
    def _is_filesystem_command_allowed(self, command):
        """Check if filesystem command is allowed"""
        dangerous_patterns = [
            'chmod 777', 'chmod 000', 'chown root', 'chgrp root',
            'mount -o remount', 'umount -f', 'umount -l'
        ]
        
        for pattern in dangerous_patterns:
            if pattern in command:
                return False
        
        return True
    
    def execute_command(self, command, user_id=None, working_dir=None):
        """Execute command safely with enhanced features"""
        try:
            # Set up environment
            env = os.environ.copy()
            env['PATH'] = '/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin'
            
            # Default to actual project directory (dynamically detected)
            default_project_dir = '/app'
            # Try to detect the actual project directory
            if os.path.exists('/app'):
                default_project_dir = '/app'
            
            # Handle working directory - restrict to project directory and subdirectories
            if working_dir and os.path.exists(working_dir):
                # Ensure working directory is within project directory
                if not working_dir.startswith('/app'):
                    cwd = default_project_dir
                else:
                    cwd = working_dir
            else:
                cwd = default_project_dir
            
            # CRITICAL: Handle cd command FIRST - before any other checks
            # This prevents "cd ldap" from being detected as an LDAP script
            if command.strip().startswith('cd '):
                return self._handle_cd_command(command, user_id, working_dir)
            
            # Check if it's a pre-built command (before script validation)
            prebuilt_commands = self.get_prebuilt_commands()
            if command.strip() in prebuilt_commands:
                # Execute the pre-built command directly without recursion
                actual_command = prebuilt_commands[command.strip()]
                # Execute command with timeout and enhanced options
                result = subprocess.run(
                    actual_command,
                    shell=True,
                    capture_output=True,
                    text=True,
                    timeout=300,  # 5 minutes for pre-built commands that may run scripts
                    cwd=cwd,
                    env=env,
                    executable='/bin/bash'
                )
                
                # Log command execution
                if user_id:
                    audit_logger.log_action(
                        user_id,
                        'CLI_COMMAND',
                        f'prebuilt: {command} -> {actual_command}',
                        request.remote_addr if request else '127.0.0.1',
                        request.headers.get('User-Agent') if request else 'CLI-Service',
                        result.returncode == 0,
                        result.stderr if result.returncode != 0 else None
                    )
                
                return {
                    'success': result.returncode == 0,
                    'output': result.stdout,
                    'error': result.stderr,
                    'return_code': result.returncode,
                    'working_dir': cwd
                }
            
            # Special handling for script execution (AFTER cd check to avoid conflicts)
            # Only trigger if command explicitly looks like a script (starts with ./ or ends with .sh)
            command_lower = command.strip().lower()
            if command.strip().startswith('./') or command_lower.endswith('.sh'):
                return self._handle_script_execution(command, user_id, cwd, env)
            
            # Now check if the actual command is allowed
            if not self.is_command_allowed(command):
                return {
                    'success': False,
                    'error': f'Command not allowed: {command.split()[0]}',
                    'output': ''
                }
            
            # Special handling for Docker commands
            if command.strip().startswith('docker '):
                return self._handle_docker_command(command, user_id, cwd, env)
            
            # Execute command with timeout and enhanced options
            # FIXED: Longer timeout for commands that may execute scripts
            timeout_duration = 60  # Default 1 minute
            command_lower = command.strip().lower()
            
            # Detect if command might run a script and increase timeout
            if any(keyword in command_lower for keyword in ['cli_runner', 'master_runner', '.sh', './']):
                timeout_duration = 600  # 10 minutes for script execution
            
            result = subprocess.run(
                command,
                shell=True,
                capture_output=True,
                text=True,
                timeout=timeout_duration,
                cwd=cwd,
                env=env,
                executable='/bin/bash'
            )
            
            # Log command execution
            if user_id:
                audit_logger.log_action(
                    user_id,
                    'CLI_COMMAND',
                    command,
                    request.remote_addr if request else '127.0.0.1',
                    request.headers.get('User-Agent') if request else 'CLI-Service',
                    result.returncode == 0,
                    result.stderr if result.returncode != 0 else None
                )
            
            error_text = result.stderr or ''
            if result.returncode != 0 and ('Read-only file system' in error_text or 'read-only' in error_text.lower()):
                error_text = (error_text.rstrip() + "\nUse 'cd playground', 'cd temp', 'cd data', or a writable host dir (Desktop, Downloads, etc.) to create or remove files.").strip()
            
            return {
                'success': result.returncode == 0,
                'output': result.stdout,
                'error': error_text,
                'return_code': result.returncode,
                'working_dir': cwd
            }
            
        except subprocess.TimeoutExpired:
            # FIXED: Show actual timeout duration instead of hardcoded 60 seconds
            timeout_minutes = timeout_duration // 60
            return {
                'success': False,
                'error': f'Command timed out after {timeout_minutes} minutes',
                'output': ''
            }
        except Exception as e:
            return {
                'success': False,
                'error': str(e),
                'output': ''
            }
    
    def _handle_script_execution(self, command, user_id, cwd, env):
        """Handle script execution specially"""
        try:
            # Extract script path and arguments from command
            command_parts = command.strip().split()
            script_path = command_parts[0]
            script_args = command_parts[1:] if len(command_parts) > 1 else []
            
            if script_path.startswith('./'):
                script_path = script_path[2:]  # Remove ./
            
            # Special handling: If script needs to run in Scripts container (ldapsearch, etc.)
            # FIXED: cli_runner.sh should run locally (not in Scripts container) because it doesn't need special tools
            # Only LDAP scripts need the Scripts container (for ldapsearch tool)
            # script_path_lower = script_path.lower()
            
            # Check if it's explicitly a script file (ends with .sh or starts with ./)
            # COMMENTED OUT: Unused since needs_container is always False
            # is_script_file = (script_path_lower.endswith('.sh') or 
            #                  script_path.startswith('./') or
            #                  '/' in script_path_lower)
            
            # FIXED: ldap-utils is now installed in CmdLine container, so ldap_collector.sh can run locally
            # cli_runner.sh, master_runner.sh, and ldap_collector.sh all run locally in CmdLine container
            needs_container = False  # No scripts need to run in Scripts container anymore
            
            if needs_container:
                # FIXED: Only LDAP collector runs in Scripts container (needs ldapsearch tool)
                # cli_runner.sh, master_runner.sh, and data_search.sh run locally
                container_name = 'backendsvc_Scripts'
                
                # LDAP collector script path
                container_script_path = '/app/scripts/ldap/ldap_collector.sh'
                # Add default 'test' argument for LDAP scripts if none provided
                if not script_args:
                    script_args = ['test']
                
                # Build docker exec command (remove -it for non-interactive execution)
                # Change to script directory first to ensure SCRIPT_DIR resolves correctly
                # This ensures both LOG_DIR ($SCRIPT_DIR/logs) and DATA_DIR ($SCRIPT_DIR/output) resolve correctly
                # Output files will be written to: scripts/ldap/output/ (on host via mounted volume)
                # Log files will be written to: scripts/ldap/logs/ (on host via mounted volume)
                script_dir = '/app/scripts/ldap'
                docker_command = f'docker exec {container_name} bash -c "cd {script_dir} && bash {container_script_path}'
                if script_args:
                    docker_command += ' ' + ' '.join(f'"{arg}"' for arg in script_args if arg)
                docker_command += '"'
                
                # Longer timeout for LDAP collector (may take time to query LDAP)
                timeout_duration = 600  # 10 minutes
                
                # Execute via docker exec
                try:
                    result = subprocess.run(
                        docker_command,
                        shell=True,
                        capture_output=True,
                        text=True,
                        timeout=timeout_duration,
                        cwd=cwd,
                        env=env,
                        executable='/bin/bash'
                    )
                    
                    # Log script execution
                    if user_id:
                        audit_logger.log_action(
                            user_id,
                            'CLI_COMMAND',
                            f'script (container): {command} -> {container_script_path}',
                            request.remote_addr if request else '127.0.0.1',
                            request.headers.get('User-Agent') if request else 'CLI-Service',
                            result.returncode == 0,
                            result.stderr if result.returncode != 0 else None
                        )
                    
                    # Combine stdout and stderr for better output display
                    combined_output = result.stdout
                    if result.stderr:
                        combined_output += '\n' + result.stderr
                    
                    return {
                        'success': result.returncode == 0,
                        'output': combined_output,
                        'error': result.stderr if result.returncode != 0 else '',
                        'return_code': result.returncode,
                        'working_dir': cwd
                    }
                except subprocess.TimeoutExpired:
                    # FIXED: Show actual timeout duration
                    timeout_minutes = timeout_duration // 60
                    return {
                        'success': False,
                        'error': f'Script execution timed out after {timeout_minutes} minutes: {command}',
                        'output': '',
                        'return_code': 124,
                        'working_dir': cwd
                    }
                except Exception as e:
                    error_msg = f'Script execution error: {str(e)}'
                    # Provide helpful error message
                    if 'Cannot connect to the Docker daemon' in str(e) or 'No such container' in str(e):
                        error_msg += '. Please ensure the Scripts container (backendsvc_Scripts) is running.'
                    return {
                        'success': False,
                        'error': error_msg,
                        'output': '',
                        'return_code': 1,
                        'working_dir': cwd
                    }
            
            # Resolve full path - check multiple locations
            full_script_path = None
            search_paths = [
                os.path.join(cwd, script_path),  # Current directory
                os.path.join('/app/scripts', script_path),  # Scripts directory
                os.path.join('/app/scripts/data-collection', script_path),  # Data collection scripts
                os.path.join('/app/scripts/runners', script_path),  # Runner scripts
                os.path.join('/app/scripts/cli', script_path),  # CLI scripts
                os.path.join('/app/scripts/container', script_path),  # Container scripts
                os.path.join('/app/scripts/system', script_path),  # System scripts
                os.path.join('/app/scripts/utils', script_path),  # Utility scripts
                os.path.join('/app/scripts/ldap', script_path),  # LDAP scripts
                script_path if os.path.isabs(script_path) else None  # Absolute path
            ]
            
            # Find the first existing script
            for path in search_paths:
                if path and os.path.exists(path):
                    full_script_path = path
                    break
            
            # Check if script exists
            if not full_script_path:
                return {
                    'success': False,
                    'error': f'Script not found: {script_path}. Searched in: {cwd}, /app/scripts, /app/scripts/data-collection, /app/scripts/runners, /app/scripts/cli, /app/scripts/container, /app/scripts/system, /app/scripts/utils, /app/scripts/ldap',
                    'output': '',
                    'return_code': 1,
                    'working_dir': cwd
                }
            
            # Check if it's executable, if not make it executable
            if not os.access(full_script_path, os.X_OK):
                try:
                    os.chmod(full_script_path, 0o755)
                except PermissionError:
                    return {
                        'success': False,
                        'error': f'Cannot make script executable: {full_script_path}',
                        'output': '',
                        'return_code': 1,
                        'working_dir': cwd
                    }
            
            # FIXED: ldap-utils is now installed in CmdLine container, so ldap_collector.sh runs locally
            # Check if it's an LDAP collector script file and add default test argument if needed
            if (full_script_path.endswith('.sh') and 
                'ldap_collector' in full_script_path.lower() and 
                not script_args and
                os.path.isfile(full_script_path)):
                script_args = ['test']  # Default to test mode for LDAP scripts
            
            # Build command with arguments - change to script directory first for proper path resolution
            script_dir = os.path.dirname(full_script_path)
            script_name = os.path.basename(full_script_path)
            script_command = f'cd {script_dir} && bash {script_name}'
            if script_args:
                script_command += ' ' + ' '.join(script_args)
            
            # FIXED: Longer timeout for interactive scripts like cli_runner.sh
            timeout_duration = 300  # Default 5 minutes for regular scripts
            script_name = os.path.basename(full_script_path).lower()
            
            if 'cli_runner' in script_name:
                timeout_duration = 600  # 10 minutes for cli_runner.sh (interactive menu)
            elif 'master_runner' in script_name:
                timeout_duration = 600  # 10 minutes for master_runner.sh (may run multiple scripts)
            elif 'ldap_collector' in script_name:
                timeout_duration = 600  # 10 minutes for LDAP collector (may take time to query LDAP)
            
            result = subprocess.run(
                script_command,
                shell=True,
                capture_output=True,
                text=True,
                timeout=timeout_duration,
                cwd=cwd,
                env=env,
                executable='/bin/bash'
            )
            
            # Log script execution
            if user_id:
                audit_logger.log_action(
                    user_id,
                    'CLI_COMMAND',
                    f'script: {command} -> {full_script_path}',
                    request.remote_addr if request else '127.0.0.1',
                    request.headers.get('User-Agent') if request else 'CLI-Service',
                    result.returncode == 0,
                    result.stderr if result.returncode != 0 else None
                )
            
            return {
                'success': result.returncode == 0,
                'output': result.stdout,
                'error': result.stderr,
                'return_code': result.returncode,
                'working_dir': cwd
            }
            
        except subprocess.TimeoutExpired:
            # FIXED: Show actual timeout duration instead of hardcoded 5 minutes
            timeout_minutes = timeout_duration // 60
            return {
                'success': False,
                'error': f'Script execution timed out after {timeout_minutes} minutes: {command}',
                'output': '',
                'return_code': 124,
                'working_dir': cwd
            }
        except Exception as e:
            return {
                'success': False,
                'error': f'Script execution error: {str(e)}',
                'output': '',
                'return_code': 1,
                'working_dir': cwd
            }
    
    def _handle_cd_command(self, command, user_id, working_dir=None):
        """Handle cd command specially"""
        try:
            import shlex
            # Use shlex to properly parse command with quotes
            parts = shlex.split(command.strip())
            if len(parts) == 1:
                # cd without arguments - go to home
                new_dir = os.path.expanduser('~')
            else:
                new_dir = parts[1]
            
            # Handle common directory shortcuts
            directory_shortcuts = {
                'Downloads': '/app/Downloads',
                'Documents': '/app/Documents',
                'Desktop': '/app/Desktop',
                'Projects': '/app/Projects',
                'scripts': '/app/scripts',
                'logs': '/app/logs',
                'temp': '/app/temp',
                'playground': '/app/playground',
                'home': '/app',
                'app': '/app',
                'cc': '/app/Projects',
                'cc_new_bs-scpt': '/app/project-root',
                'cc_new_bs_scpt': '/app/project-root',
                'current': '/app/Projects',
                'project': '/app/project-root',
                'project-root': '/app/project-root'
            }
            
            # Check if it's a shortcut
            if new_dir in directory_shortcuts:
                new_dir = directory_shortcuts[new_dir]
            
            # Default project directory (repo root when mounted, else /app)
            default_project_dir = '/app/project-root' if os.path.exists('/app/project-root') else '/app'
            
            # Resolve path - handle relative paths properly
            if not os.path.isabs(new_dir):
                # If it's a relative path, resolve it relative to current working directory
                current_dir = working_dir if working_dir and os.path.exists(working_dir) else default_project_dir
                new_dir = os.path.join(current_dir, new_dir)
                new_dir = os.path.abspath(new_dir)
            
            # Restrict to /app directory and subdirectories only
            if not new_dir.startswith('/app'):
                error_msg = f"cd: Access denied. Directory must be within /app: {new_dir}"
                if user_id:
                    audit_logger.log_action(
                        user_id,
                        'CLI_COMMAND',
                        f'cd {command} (denied)',
                        request.remote_addr if request else '127.0.0.1',
                        request.headers.get('User-Agent') if request else 'CLI-Service',
                        False,
                        error_msg
                    )
                return {
                    'success': False,
                    'output': '',
                    'error': error_msg,
                    'return_code': 1,
                    'working_dir': working_dir
                }
            
            # Check if directory exists and is accessible
            if os.path.exists(new_dir) and os.path.isdir(new_dir):
                # Log the directory change
                if user_id:
                    audit_logger.log_action(
                        user_id,
                        'CLI_COMMAND',
                        f'cd to {new_dir}',
                        request.remote_addr if request else '127.0.0.1',
                        request.headers.get('User-Agent') if request else 'CLI-Service',
                        True
                    )
                
                return {
                    'success': True,
                    'output': f'Changed directory to: {new_dir}',
                    'error': '',
                    'return_code': 0,
                    'working_dir': new_dir
                }
            else:
                error_msg = f"cd: No such file or directory: {new_dir}"
                if user_id:
                    audit_logger.log_action(
                        user_id,
                        'CLI_COMMAND',
                        f'cd {command}',
                        request.remote_addr if request else '127.0.0.1',
                        request.headers.get('User-Agent') if request else 'CLI-Service',
                        False,
                        error_msg
                    )
                return {
                    'success': False,
                    'output': '',
                    'error': error_msg,
                    'return_code': 1,
                    'working_dir': working_dir
                }
        except Exception as e:
            return {
                'success': False,
                'error': str(e),
                'output': '',
                'return_code': 1,
                'working_dir': working_dir
            }
    
    def _handle_docker_command(self, command, user_id, cwd, env):
        """Handle Docker commands with proper error handling and fallbacks"""
        try:
            # For Docker commands that require daemon access, provide helpful error messages
            docker_commands_requiring_daemon = [
                'docker ps', 'docker images', 'docker logs', 'docker stats', 
                'docker network', 'docker volume', 'docker system', 'docker info',
                'docker inspect', 'docker top', 'docker exec', 'docker attach',
                'docker port', 'docker diff', 'docker run', 'docker start',
                'docker stop', 'docker restart', 'docker kill', 'docker rm',
                'docker rmi', 'docker build', 'docker pull', 'docker push'
            ]
            
            # Check if command requires daemon access
            requires_daemon = any(cmd in command for cmd in docker_commands_requiring_daemon)
            
            if requires_daemon:
                # Try to execute the command first
                result = subprocess.run(
                    command,
                    shell=True,
                    capture_output=True,
                    text=True,
                    timeout=30,
                    cwd=cwd,
                    env=env,
                    executable='/bin/bash'
                )
                
                # If it fails due to daemon access, provide helpful information
                if result.returncode != 0 and 'Cannot connect to the Docker daemon' in result.stderr:
                    # Provide alternative information using host Docker
                    return self._get_docker_info_from_host(command)
                else:
                    # Log command execution
                    if user_id:
                        audit_logger.log_action(
                            user_id,
                            'CLI_COMMAND',
                            command,
                            request.remote_addr if request else '127.0.0.1',
                            request.headers.get('User-Agent') if request else 'CLI-Service',
                            result.returncode == 0,
                            result.stderr if result.returncode != 0 else None
                        )
                    
                    return {
                        'success': result.returncode == 0,
                        'output': result.stdout,
                        'error': result.stderr,
                        'return_code': result.returncode,
                        'working_dir': cwd
                    }
            else:
                # For commands that don't require daemon access (like docker --version)
                result = subprocess.run(
                    command,
                    shell=True,
                    capture_output=True,
                    text=True,
                    timeout=30,
                    cwd=cwd,
                    env=env,
                    executable='/bin/bash'
                )
                
                # Log command execution
                if user_id:
                    audit_logger.log_action(
                        user_id,
                        'CLI_COMMAND',
                        command,
                        request.remote_addr if request else '127.0.0.1',
                        request.headers.get('User-Agent') if request else 'CLI-Service',
                        result.returncode == 0,
                        result.stderr if result.returncode != 0 else None
                    )
                
                return {
                    'success': result.returncode == 0,
                    'output': result.stdout,
                    'error': result.stderr,
                    'return_code': result.returncode,
                    'working_dir': cwd
                }
                
        except subprocess.TimeoutExpired:
            return {
                'success': False,
                'error': 'Docker command timed out (30 seconds)',
                'output': ''
            }
        except Exception as e:
            return {
                'success': False,
                'error': f'Docker command error: {str(e)}',
                'output': ''
            }
    
    def _get_docker_info_from_host(self, original_command):
        """Get Docker information from host system when container doesn't have daemon access"""
        try:
            # Map Docker commands to host system equivalents
            command_mapping = {
                'docker ps': 'docker ps --format "table {{.Names}}\\t{{.Status}}\\t{{.Ports}}"',
                'docker images': 'docker images --format "table {{.Repository}}\\t{{.Tag}}\\t{{.Size}}"',
                'docker system df': 'docker system df',
                'docker network ls': 'docker network ls',
                'docker volume ls': 'docker volume ls',
                'docker info': 'docker info',
                'docker version': 'docker version'
            }
            
            # Find matching command
            host_command = None
            for pattern, host_cmd in command_mapping.items():
                if pattern in original_command:
                    host_command = host_cmd
                    break
            
            if host_command:
                # Execute on host system
                result = subprocess.run(
                    host_command,
                    shell=True,
                    capture_output=True,
                    text=True,
                    timeout=30,
                    executable='/bin/bash'
                )
                
                if result.returncode == 0:
                    output = f"=== Docker Information (from host system) ===\n{result.stdout}\n"
                    output += f"Note: This information is retrieved from the host Docker daemon.\n"
                    output += f"Container Docker daemon is not accessible from within the CLI service container.\n"
                    return {
                        'success': True,
                        'output': output,
                        'error': '',
                        'return_code': 0,
                        'working_dir': '/tmp'
                    }
                else:
                    return {
                        'success': False,
                        'error': f'Host Docker command failed: {result.stderr}',
                        'output': '',
                        'return_code': result.returncode
                    }
            else:
                return {
                    'success': False,
                    'error': f'Docker command "{original_command}" requires daemon access. Available commands: docker ps, docker images, docker system df, docker network ls, docker volume ls, docker info, docker version',
                    'output': '',
                    'return_code': 1
                }
                
        except Exception as e:
            return {
                'success': False,
                'error': f'Error accessing host Docker: {str(e)}',
                'output': '',
                'return_code': 1
            }
    
    def get_system_info(self):
        """Get system information"""
        info = {}
        
        # Get basic system info with fallback commands
        commands = {
            'hostname': 'hostname',
            'uptime': 'uptime',
            'memory': 'free -h',
            'disk': 'df -h',
            'processes': 'ps aux | head -10'
        }
        
        # Fallback commands for Docker containers
        fallback_commands = {
            'uptime': 'cat /proc/uptime',
            'memory': 'cat /proc/meminfo | head -5',
            'processes': 'ps -ef | head -10'
        }
        
        # Additional fallback for processes
        process_fallbacks = ['ps -ef | head -10', 'ps | head -10', 'ps -A | head -10']
        
        for key, cmd in commands.items():
            result = self.execute_command(cmd)
            if result['success']:
                info[key] = result['output']
            else:
                # Try fallback command
                fallback_cmd = fallback_commands.get(key)
                if fallback_cmd:
                    fallback_result = self.execute_command(fallback_cmd)
                    if fallback_result['success']:
                        info[key] = fallback_result['output']
                    elif key == 'processes':
                        # Try multiple process fallbacks
                        for process_cmd in process_fallbacks:
                            process_result = self.execute_command(process_cmd)
                            if process_result['success']:
                                info[key] = process_result['output']
                                break
                        else:
                            info[key] = 'Not available'
                    else:
                        info[key] = 'Not available'
                else:
                    info[key] = 'Not available'
        
        return info
    
    def get_allowed_commands(self):
        """Get list of allowed commands"""
        return {
            'allowed': self.allowed_commands,
            'blocked': self.blocked_commands,
            'total_allowed': len(self.allowed_commands)
        }
    
    def get_command_categories(self):
        """Get command categories"""
        categories = {
            'System Commands': [
                'ls', 'pwd', 'whoami', 'date', 'uptime', 'ps', 'df', 'free',
                'uname', 'hostname', 'id', 'groups', 'last', 'w', 'who'
            ],
            'File Operations': [
                'cat', 'head', 'tail', 'grep', 'find', 'which', 'file', 'stat',
                'mkdir', 'touch', 'cp', 'mv', 'ln', 'rm', 'rmdir'
            ],
            'Network Commands': [
                'ping', 'netstat', 'ss', 'curl', 'wget', 'ifconfig', 'ip',
                'traceroute', 'nslookup', 'dig', 'telnet', 'nc'
            ],
            'Docker Commands': [
                'docker', 'docker-compose', 'docker ps', 'docker images',
                'docker logs', 'docker exec', 'docker run', 'docker stop'
            ],
            'Database Commands': [
                'mysql', 'mariadb', 'mysqladmin', 'mysqldump', 'mysqlshow'
            ],
            'Process Management': [
                'ps', 'top', 'htop', 'kill', 'killall', 'pkill', 'pgrep',
                'nohup', 'bg', 'fg', 'jobs'
            ],
            'Text Processing': [
                'grep', 'awk', 'sed', 'cut', 'sort', 'uniq', 'wc', 'tr',
                'head', 'tail', 'less', 'more', 'cat'
            ],
            'Archive Commands': [
                'tar', 'zip', 'unzip', 'gzip', 'gunzip', 'bzip2', 'bunzip2'
            ],
            'Environment': [
                'env', 'echo', 'export', 'unset', 'printenv', 'set'
            ],
            'Directory Navigation': [
                'cd', 'pwd', 'ls', 'dir', 'pushd', 'popd', 'dirs'
            ],
            'Pre-built Commands': [
                'system_info', 'network_info', 'docker_status', 'process_info',
                'disk_usage', 'memory_info', 'network_test', 'file_search',
                'log_files', 'environment', 'quick_ls', 'system_health',
                'container_analysis', 'full_system_diagnostic'
            ]
        }
        
        return {
            'categories': categories,
            'total_categories': len(categories),
            'total_commands': sum(len(commands) for commands in categories.values())
        }
    
    def get_prebuilt_commands(self):
        """Get pre-built command shortcuts"""
        return {
            'system_info': 'uname -a && uptime && free -h && df -h',
            'network_info': 'ifconfig && netstat -tuln && route -n',
            'docker_status': 'docker ps -a && docker images && docker system df',
            'process_info': 'ps aux | head -20 && top -bn1 | head -20',
            'disk_usage': 'df -h && du -sh /* 2>/dev/null | head -10',
            'memory_info': 'free -h && cat /proc/meminfo | head -10',
            'network_test': 'ping -c 3 8.8.8.8 && nslookup google.com',
            'file_search': 'find /app -type f -name "*.py" | head -10',
            'log_files': 'find /var/log -type f -name "*.log" 2>/dev/null | head -10',
            'environment': 'env | grep -E "(PATH|HOME|USER|SHELL)" | sort',
            'quick_ls': 'ls -la /app && ls -la /tmp',
            'system_health': 'ps aux | wc -l && df -h | grep -E "(/|/app)" && free -h',
            # Medium complexity pre-built command
            'container_analysis': 'docker --version && docker ps --format "table {{.Names}}\\t{{.Status}}\\t{{.Ports}}" && docker images --format "table {{.Repository}}\\t{{.Tag}}\\t{{.Size}}" && docker system df && docker network ls && docker volume ls',
            # Hard complexity pre-built command  
            'full_system_diagnostic': 'uname -a && uptime && free -h && df -h && ps aux --sort=-%cpu | head -10 && ip addr show && netstat -tuln | head -20 && docker ps -a --format "table {{.Names}}\\t{{.Status}}\\t{{.Image}}\\t{{.Ports}}" && docker images --format "table {{.Repository}}\\t{{.Tag}}\\t{{.Size}}" && docker system df && docker network ls && docker volume ls && env | grep -E "(DOCKER|DB_|PORT|DEBUG)" | sort && find /var/log -name "*.log" -type f 2>/dev/null | head -10 && du -sh /app/* 2>/dev/null | sort -hr | head -10 && ping -c 2 8.8.8.8 && nslookup google.com',
            # Script commands from Ubuntu container (if available)
            'data_search_generate': 'docker exec backendsvc_Scripts /app/scripts/data-collection/data_search.sh generate 2>/dev/null || echo "Scripts container not available"',
            'data_search_list': 'docker exec backendsvc_Scripts /app/scripts/data-collection/data_search.sh list 2>/dev/null || echo "Scripts container not available"',
            'data_search_analyze': 'docker exec backendsvc_Scripts /app/scripts/data-collection/data_search.sh analyze 2>/dev/null || echo "Scripts container not available"',
            'data_search_cleanup': 'docker exec backendsvc_Scripts /app/scripts/data-collection/data_search.sh cleanup 2>/dev/null || echo "Scripts container not available"',
            'system_monitor': 'docker exec backendsvc_Scripts /app/scripts/container/system_monitor.sh monitor 2>/dev/null || echo "Scripts container not available"',
            'system_report': 'docker exec backendsvc_Scripts /app/scripts/container/system_monitor.sh report 2>/dev/null || echo "Scripts container not available"',
            'data_processor': 'docker exec backendsvc_Scripts /app/scripts/data-collection/data_processor.sh process 2>/dev/null || echo "Scripts container not available"',
            'data_processor_cleanup': 'docker exec backendsvc_Scripts /app/scripts/data-collection/data_processor.sh cleanup 2>/dev/null || echo "Scripts container not available"',
            'master_runner_all': 'docker exec backendsvc_Scripts /app/scripts/container/master_runner.sh all 2>/dev/null || echo "Scripts container not available"',
            'master_runner_status': 'docker exec backendsvc_Scripts /app/scripts/container/master_runner.sh status 2>/dev/null || echo "Scripts container not available"',
            'master_runner_cleanup': 'docker exec backendsvc_Scripts /app/scripts/container/master_runner.sh cleanup 2>/dev/null || echo "Scripts container not available"',
            'master_runner.sh': 'docker exec -it backendsvc_Scripts /app/scripts/container/master_runner.sh 2>/dev/null || echo "Scripts container not available"',
            'data_search.sh': 'docker exec -it backendsvc_Scripts /app/scripts/data-collection/data_search.sh 2>/dev/null || echo "Scripts container not available"',
            # Interactive data search options
            'data_search_1': 'docker exec backendsvc_Scripts /app/scripts/data-collection/data_search.sh generate 2>/dev/null || echo "Scripts container not available"',
            'data_search_2': 'docker exec backendsvc_Scripts /app/scripts/data-collection/data_search.sh search "test" "*.txt" 2>/dev/null || echo "Scripts container not available"',
            'data_search_3': 'docker exec backendsvc_Scripts /app/scripts/data-collection/data_search.sh extract-emails 2>/dev/null || echo "Scripts container not available"',
            'data_search_4': 'docker exec backendsvc_Scripts /app/scripts/data-collection/data_search.sh analyze-logs 2>/dev/null || echo "Scripts container not available"',
            'data_search_5': 'docker exec backendsvc_Scripts /app/scripts/data-collection/data_search.sh validate 2>/dev/null || echo "Scripts container not available"',
            'data_search_6': 'docker exec backendsvc_Scripts /app/scripts/data-collection/data_search.sh stats 2>/dev/null || echo "Scripts container not available"',
            'data_search_7': 'docker exec backendsvc_Scripts /app/scripts/data-collection/data_search.sh list 2>/dev/null || echo "Scripts container not available"',
            'data_search_8': 'docker exec backendsvc_Scripts /app/scripts/data-collection/data_search.sh all 2>/dev/null || echo "Scripts container not available"',
            # Interactive master runner options
            'master_runner_1': 'docker exec backendsvc_Scripts /app/scripts/container/master_runner.sh all 2>/dev/null || echo "Scripts container not available"',
            'master_runner_2': 'docker exec backendsvc_Scripts /app/scripts/container/master_runner.sh search 2>/dev/null || echo "Scripts container not available"',
            'master_runner_3': 'docker exec backendsvc_Scripts /app/scripts/container/master_runner.sh monitor 2>/dev/null || echo "Scripts container not available"',
            'master_runner_4': 'docker exec backendsvc_Scripts /app/scripts/container/master_runner.sh process 2>/dev/null || echo "Scripts container not available"',
            'master_runner_5': 'docker exec backendsvc_Scripts /app/scripts/container/master_runner.sh status 2>/dev/null || echo "Scripts container not available"',
            'master_runner_6': 'docker exec backendsvc_Scripts /app/scripts/container/master_runner.sh data 2>/dev/null || echo "Scripts container not available"',
            'master_runner_7': 'docker exec backendsvc_Scripts /app/scripts/container/master_runner.sh logs 2>/dev/null || echo "Scripts container not available"',
            'master_runner_8': 'docker exec backendsvc_Scripts /app/scripts/container/master_runner.sh cleanup 2>/dev/null || echo "Scripts container not available"',
            # CLI runner script (runs locally in CmdLine container)
            'cli_runner.sh': 'cd /app/scripts/runners && bash cli_runner.sh',
            'cli_runner': 'cd /app/scripts/runners && bash cli_runner.sh',
            # LDAP collector script (runs locally in CmdLine container - ldap-utils is installed)
            # FIXED: Removed 'ldap' pre-built command to avoid conflict with "cd ldap"
            'ldap_collector.sh': 'cd /app/scripts/ldap && bash ldap_collector.sh test',
            'ldap_collector': 'cd /app/scripts/ldap && bash ldap_collector.sh test'
        }
    
    def get_docker_info(self):
        """Get Docker system information"""
        docker_commands = [
            'docker version',
            'docker info',
            'docker system df',
            'docker network ls',
            'docker volume ls'
        ]
        
        info = {}
        for cmd in docker_commands:
            result = self.execute_command(cmd)
            cmd_name = cmd.replace('docker ', '').replace(' ', '_')
            info[cmd_name] = result['output'] if result['success'] else f"Error: {result['error']}"
        
        return info
    
    def get_mariadb_info(self):
        """Get MariaDB/MySQL information"""
        # Try to connect to MariaDB and get basic info
        try:
            # Get MariaDB version
            version_result = self.execute_command('mysql --version')
            
            # Try to connect to local MariaDB (if accessible)
            connection_test = self.execute_command('mysql -h localhost -u root -e "SELECT VERSION();" 2>/dev/null || echo "Connection failed"')
            
            return {
                'version': version_result['output'] if version_result['success'] else 'Not available',
                'connection_test': connection_test['output'] if connection_test['success'] else 'Connection failed',
                'status': 'Available' if version_result['success'] else 'Not available'
            }
        except Exception as e:
            return {
                'version': 'Not available',
                'connection_test': 'Connection failed',
                'status': f'Error: {str(e)}'
            }
    
    def get_network_info(self):
        """Get network information"""
        network_commands = [
            'ip addr show',
            'ip route show',
            'netstat -tuln',
            'ss -tuln',
            'arp -a'
        ]
        
        info = {}
        for cmd in network_commands:
            result = self.execute_command(cmd)
            cmd_name = cmd.replace(' ', '_').replace('-', '_')
            info[cmd_name] = result['output'] if result['success'] else f"Error: {result['error']}"
        
        return info

cli_service = CLIService(db_connection)

@app.route('/')
def index():
    """CLI service index"""
    return render_template('index.html')

@app.route('/css/<path:filename>')
def css_files(filename):
    """Serve CSS files"""
    return send_from_directory('static/css', filename)

@app.route('/js/<path:filename>')
def js_files(filename):
    """Serve JS files"""
    return send_from_directory('static/js', filename)

@app.route('/api/execute', methods=['POST'])
@require_auth
def execute_command():
    """Execute command with enhanced features"""
    try:
        data = request.get_json()
        command = data.get('command')
        user_id = data.get('user_id')
        working_dir = data.get('working_dir')
        
        if not command:
            return jsonify({'error': 'Command is required'}), 400
        
        # Execute command
        result = cli_service.execute_command(command, user_id, working_dir)
        
        return jsonify(result)
        
    except Exception as e:
        logger.error(f"Error executing command: {e}")
        return jsonify({'error': 'Internal server error'}), 500

@app.route('/api/system-info')
@require_auth
def get_system_info():
    """Get system information"""
    try:
        info = cli_service.get_system_info()
        return jsonify({
            'success': True,
            'data': info
        })
    except Exception as e:
        logger.error(f"Error getting system info: {e}")
        return jsonify({'error': 'Internal server error'}), 500

@app.route('/api/get-working-dir')
@require_auth
def get_working_dir():
    """Get current working directory"""
    try:
        # Return the project directory
        working_dir = '/app'
        return jsonify({
            'success': True,
            'working_dir': working_dir
        })
    except Exception as e:
        logger.error(f"Error getting working directory: {e}")
        return jsonify({'error': 'Internal server error'}), 500

@app.route('/api/commands')
@require_auth
def get_commands():
    """Get allowed commands"""
    try:
        commands = cli_service.get_allowed_commands()
        return jsonify({
            'success': True,
            'data': commands
        })
    except Exception as e:
        logger.error(f"Error getting commands: {e}")
        return jsonify({'error': 'Internal server error'}), 500

@app.route('/api/command-categories')
@require_auth
def get_command_categories():
    """Get command categories"""
    try:
        categories = cli_service.get_command_categories()
        return jsonify({
            'success': True,
            'data': categories
        })
    except Exception as e:
        logger.error(f"Error getting command categories: {e}")
        return jsonify({'error': 'Internal server error'}), 500

@app.route('/api/list-directory', methods=['POST'])
@require_auth
def list_directory():
    """List directory contents for tab completion"""
    try:
        data = request.get_json()
        path = data.get('path', '/app')
        prefix = data.get('prefix', '')
        
        # Restrict to /app directory only
        if not path.startswith('/app'):
            return jsonify({
                'success': False,
                'error': 'Access denied. Directory must be within /app'
            }), 403
        
        if not os.path.exists(path) or not os.path.isdir(path):
            return jsonify({
                'success': False,
                'error': 'Directory not found'
            }), 404
        
        # List directory contents
        try:
            items = os.listdir(path)
            matches = []
            
            for item in items:
                item_path = os.path.join(path, item)
                # Check if it matches prefix
                if not prefix or item.startswith(prefix):
                    if os.path.isdir(item_path):
                        matches.append(item + '/')
                    else:
                        matches.append(item)
            
            matches.sort()
            
            return jsonify({
                'success': True,
                'matches': matches
            })
        except PermissionError:
            return jsonify({
                'success': False,
                'error': 'Permission denied'
            }), 403
        except Exception as e:
            return jsonify({
                'success': False,
                'error': str(e)
            }), 500
            
    except Exception as e:
        logger.error(f"Error listing directory: {e}")
        return jsonify({'error': 'Internal server error'}), 500

@app.route('/api/prebuilt-commands')
@require_auth
def get_prebuilt_commands():
    """Get pre-built command shortcuts"""
    try:
        commands = cli_service.get_prebuilt_commands()
        return jsonify({
            'success': True,
            'data': commands
        })
    except Exception as e:
        logger.error(f"Error getting prebuilt commands: {e}")
        return jsonify({'error': 'Internal server error'}), 500

@app.route('/api/database-query', methods=['POST'])
@require_auth
def database_query():
    """Execute database query (read-only)"""
    try:
        data = request.get_json()
        query = data.get('query')
        user_id = data.get('user_id')
        
        if not query:
            return jsonify({'error': 'Query is required'}), 400
        
        # Only allow SELECT queries
        if not query.strip().upper().startswith('SELECT'):
            return jsonify({'error': 'Only SELECT queries are allowed'}), 400
        
        # Execute query
        result = db_connection.execute_query(query)
        
        # Log database query
        if user_id:
            audit_logger.log_action(
                user_id,
                'DB_QUERY',
                query[:100],  # Log first 100 chars
                request.remote_addr,
                request.headers.get('User-Agent'),
                True
            )
        
        return jsonify({
            'success': True,
            'data': result,
            'count': len(result)
        })
        
    except Exception as e:
        logger.error(f"Error executing database query: {e}")
        return jsonify({'error': 'Internal server error'}), 500

@app.route('/api/logs')
@require_auth
def get_logs():
    """Get recent audit logs"""
    try:
        limit = request.args.get('limit', 50, type=int)
        query = """
        SELECT al.*, u.email, u.username
        FROM audit_logs al
        LEFT JOIN users u ON al.user_id = u.id
        WHERE al.action LIKE '%CLI%' OR al.action LIKE '%DB_QUERY%'
        ORDER BY al.created_at DESC
        LIMIT %s
        """
        logs = db_connection.execute_query(query, (limit,))
        
        return jsonify({
            'success': True,
            'data': logs,
            'count': len(logs)
        })
        
    except Exception as e:
        logger.error(f"Error getting logs: {e}")
        return jsonify({'error': 'Internal server error'}), 500

@app.route('/api/docker-info')
@require_auth
def get_docker_info():
    """Get Docker system information"""
    try:
        info = cli_service.get_docker_info()
        return jsonify({
            'success': True,
            'data': info
        })
    except Exception as e:
        logger.error(f"Error getting Docker info: {e}")
        return jsonify({'error': 'Internal server error'}), 500

@app.route('/api/mariadb-info')
@require_auth
def get_mariadb_info():
    """Get MariaDB/MySQL information"""
    try:
        info = cli_service.get_mariadb_info()
        return jsonify({
            'success': True,
            'data': info
        })
    except Exception as e:
        logger.error(f"Error getting MariaDB info: {e}")
        return jsonify({'error': 'Internal server error'}), 500

@app.route('/api/network-info')
@require_auth
def get_network_info():
    """Get network information"""
    try:
        info = cli_service.get_network_info()
        return jsonify({
            'success': True,
            'data': info
        })
    except Exception as e:
        logger.error(f"Error getting network info: {e}")
        return jsonify({'error': 'Internal server error'}), 500

@app.route('/api/command-help/<command>')
@require_auth
def get_command_help(command):
    """Get help for a specific command"""
    try:
        # Try to get man page or help for the command
        help_commands = [
            f'man {command}',
            f'{command} --help',
            f'{command} -h',
            f'which {command}'
        ]
        
        help_info = {}
        for cmd in help_commands:
            result = cli_service.execute_command(cmd)
            if result['success']:
                help_info[cmd] = result['output']
            else:
                help_info[cmd] = f"Error: {result['error']}"
        
        return jsonify({
            'success': True,
            'data': help_info
        })
    except Exception as e:
        logger.error(f"Error getting command help: {e}")
        return jsonify({'error': 'Internal server error'}), 500

@app.route('/health')
def health_check():
    """Health check endpoint"""
    return jsonify({
        'status': 'healthy',
        'timestamp': datetime.utcnow().isoformat(),
        'service': 'cli-service',
        'version': '1.0.0'
    })

if __name__ == '__main__':
    port = int(os.getenv('PORT', 8030))
    debug = os.getenv('DEBUG', 'False').lower() == 'true'
    
    logger.info(f"Starting CLI service on port {port}")
    app.run(host='0.0.0.0', port=port, debug=debug)
