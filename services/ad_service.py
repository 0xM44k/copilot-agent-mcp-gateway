"""SupplierChangeCoPilot — Active Directory / LDAP Service.

Handles AD connection, user synchronization to MariaDB, background
sync scheduling, SSO token-based authentication, and user directory
queries.

Class:
    ADService — All LDAP/AD operations and background sync.
"""

import json
import os
import threading
import time

from ldap3 import Server, Connection, ALL, NONE, NTLM, SIMPLE, SUBTREE, MODIFY_ADD, MODIFY_DELETE

from config import AD_CONFIG_FILE, AD_USER_ATTRIBUTES
from utils.helpers import DBHelper, SSOTokenHelper, derive_services_from_groups


class ADService:
    """Active Directory / LDAP integration service.

    Manages connection to AD via LDAP, periodic user sync to MariaDB,
    SSO token issuance on login, and user directory queries.
    """

    def __init__(self):
        self._sync_thread = None
        self._sync_stop = threading.Event()

    # ── Config persistence ────────────────────────────────────────────

    @staticmethod
    def load_config():
        """Load AD config from .ad_config.json."""
        if os.path.exists(AD_CONFIG_FILE):
            with open(AD_CONFIG_FILE) as f:
                return json.load(f)
        return {}

    @staticmethod
    def save_config(cfg):
        """Save AD config to .ad_config.json."""
        with open(AD_CONFIG_FILE, 'w') as f:
            json.dump(cfg, f, indent=2)

    # ── LDAP connection ───────────────────────────────────────────────

    @staticmethod
    def connect(cfg):
        """Attempt LDAP connection using config.

        Tries NTLM first, then SIMPLE with multiple user formats.

        Args:
            cfg: AD config dict with server, domain, username, password, etc.

        Returns:
            (Connection, None) on success, (None, error_string) on failure.
        """
        server_url = ('ldaps' if cfg.get('use_ssl') else 'ldap') + \
                     f"://{cfg['server']}:{cfg.get('port', 389)}"
        server = Server(server_url, get_info=NONE, connect_timeout=5)
        domain = cfg['domain']
        username = cfg['username']
        password = cfg['password']

        user_formats = [
            f"{domain}\\{username}",
            f"{username}@{domain}",
            f"CN={username},CN=Users,{cfg['base_dn']}",
        ]

        last_error = 'no response from the directory server'
        try:
            conn = Connection(server, user=user_formats[0], password=password,
                              authentication=NTLM, auto_bind=True,
                              receive_timeout=5)
            return conn, None
        except Exception as e:
            last_error = str(e)

        for uf in user_formats:
            try:
                conn = Connection(server, user=uf, password=password,
                                  authentication=SIMPLE, auto_bind=True,
                                  receive_timeout=5)
                return conn, None
            except Exception as e:
                last_error = str(e)
                continue

        return None, 'All authentication methods failed. Check credentials/server. (' + last_error + ')'

    # ── User fetching & sync ──────────────────────────────────────────

    @staticmethod
    def fetch_users(conn, base_dn):
        """Search AD and return list of user dicts.

        Args:
            conn: Active ldap3 Connection.
            base_dn: AD base distinguished name.

        Returns:
            List of user dicts with AD_USER_ATTRIBUTES.
        """
        conn.search(
            search_base=base_dn,
            search_filter='(&(objectClass=user)(objectCategory=person))',
            search_scope=SUBTREE,
            attributes=AD_USER_ATTRIBUTES,
        )
        users = []
        for entry in conn.entries:
            u = {}
            for attr in AD_USER_ATTRIBUTES:
                val = getattr(entry, attr, None)
                if val is None:
                    continue
                if isinstance(val.value, list):
                    u[attr] = [str(v) for v in val.value if v]
                elif val.value is not None:
                    s = str(val.value).strip()
                    if s and s not in ('[]', 'None'):
                        if attr == 'memberOf':
                            u[attr] = [s]
                        else:
                            u[attr] = s
            if u:
                users.append(u)
        return users

    @staticmethod
    def sync_to_mariadb(users, cfg):
        """Upsert AD users into ad_users table in MariaDB.

        Args:
            users: List of user dicts from fetch_users().
            cfg: AD config dict (needs 'domain').

        Returns:
            None on success, error string on failure.
        """
        conn = DBHelper.get_connection(dict_cursor=True)
        try:
            with conn:
                with conn.cursor() as cur:
                    cur.execute("""
                        CREATE TABLE IF NOT EXISTS ad_users (
                            id INT AUTO_INCREMENT PRIMARY KEY,
                            sam_account_name VARCHAR(255) UNIQUE,
                            display_name VARCHAR(255),
                            given_name VARCHAR(128),
                            surname VARCHAR(128),
                            email VARCHAR(255),
                            upn VARCHAR(255),
                            department VARCHAR(255),
                            title VARCHAR(255),
                            company VARCHAR(255),
                            description TEXT,
                            distinguished_name TEXT,
                            member_of TEXT,
                            account_control INT DEFAULT 0,
                            ad_when_created VARCHAR(64),
                            ad_when_changed VARCHAR(64),
                            ad_domain VARCHAR(255),
                            synced_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                            is_active BOOLEAN DEFAULT TRUE,
                            INDEX idx_email (email),
                            INDEX idx_department (department)
                        )
                    """)

                    cur.execute("UPDATE ad_users SET is_active = FALSE WHERE ad_domain = %s",
                                (cfg.get('domain', ''),))

                    for u in users:
                        sam = u.get('sAMAccountName', '')
                        if not sam:
                            continue
                        member_of = json.dumps(u.get('memberOf', []))
                        cur.execute("""
                            INSERT INTO ad_users
                                (sam_account_name, display_name, given_name, surname, email,
                                 upn, department, title, company, description,
                                 distinguished_name, member_of, account_control,
                                 ad_when_created, ad_when_changed, ad_domain, synced_at, is_active)
                            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,NOW(),TRUE)
                            ON DUPLICATE KEY UPDATE
                                display_name=VALUES(display_name), given_name=VALUES(given_name),
                                surname=VALUES(surname), email=VALUES(email), upn=VALUES(upn),
                                department=VALUES(department), title=VALUES(title),
                                company=VALUES(company), description=VALUES(description),
                                distinguished_name=VALUES(distinguished_name),
                                member_of=VALUES(member_of), account_control=VALUES(account_control),
                                ad_when_created=VALUES(ad_when_created),
                                ad_when_changed=VALUES(ad_when_changed),
                                ad_domain=VALUES(ad_domain), synced_at=NOW(), is_active=TRUE
                        """, (
                            sam, u.get('displayName', ''), u.get('givenName', ''),
                            u.get('sn', ''), u.get('mail', ''), u.get('userPrincipalName', ''),
                            u.get('department', ''), u.get('title', ''), u.get('company', ''),
                            u.get('description', ''), u.get('distinguishedName', ''),
                            member_of, int(u.get('userAccountControl', 0) or 0),
                            u.get('whenCreated', ''), u.get('whenChanged', ''),
                            cfg.get('domain', ''),
                        ))
                    conn.commit()
        except Exception as e:
            return str(e)
        return None

    # ── Background sync ───────────────────────────────────────────────

    def _background_sync(self):
        """Background thread main loop: periodically pull AD users and sync."""
        while not self._sync_stop.is_set():
            cfg = self.load_config()
            if cfg.get('server') and cfg.get('enabled'):
                try:
                    conn, err = self.connect(cfg)
                    if conn and not err:
                        users = self.fetch_users(conn, cfg['base_dn'])
                        self.sync_to_mariadb(users, cfg)
                        cfg['last_sync'] = time.strftime('%Y-%m-%d %H:%M:%S')
                        cfg['last_sync_count'] = len(users)
                        cfg['last_sync_error'] = None
                        self.save_config(cfg)
                        try:
                            conn.unbind()
                        except Exception:
                            pass
                    else:
                        cfg['last_sync_error'] = err
                        self.save_config(cfg)
                except Exception as e:
                    cfg['last_sync_error'] = str(e)
                    self.save_config(cfg)
            interval = int(cfg.get('sync_interval', 300))
            self._sync_stop.wait(interval)

    def start_sync(self):
        """Start the background AD sync thread (daemon)."""
        if self._sync_thread and self._sync_thread.is_alive():
            return
        self._sync_stop.clear()
        self._sync_thread = threading.Thread(target=self._background_sync, daemon=True)
        self._sync_thread.start()

    def stop_sync(self):
        """Stop the background AD sync thread."""
        self._sync_stop.set()

    def start_sync_if_enabled(self):
        """Start background sync if AD is enabled in config."""
        cfg = self.load_config()
        if cfg.get('enabled') and cfg.get('server'):
            self.start_sync()

    # ── API-level methods (called by routes) ──────────────────────────

    def get_config(self):
        """Get AD config (password stripped).

        Returns:
            dict with 'ok' and 'config' keys.
        """
        cfg = self.load_config()
        cfg.pop('password', None)
        return {'ok': True, 'config': cfg}

    def save_config_from_request(self, data):
        """Save AD config from request data.

        Args:
            data: Dict with config keys to update.

        Returns:
            dict with 'ok' key.
        """
        cfg = self.load_config()
        for k in ('server', 'port', 'domain', 'username', 'password', 'base_dn',
                   'use_ssl', 'sync_interval', 'enabled'):
            if k in data:
                cfg[k] = data[k]
        cfg.setdefault('port', 389)
        cfg.setdefault('sync_interval', 300)
        self.save_config(cfg)
        if cfg.get('enabled'):
            self.start_sync()
        else:
            self.stop_sync()
        notes = self.propagate_ad_host(cfg)
        return {'ok': True, 'server': cfg.get('server'), 'propagated': notes}

    def propagate_ad_host(self, cfg):
        """Write the AD host into every file and the live Keycloak LDAP URL.

        The federation provider stays enabled or disabled exactly as it is.
        A Keycloak outage is reported and does not undo the saved config.
        """
        server = str(cfg.get('server') or '').strip()
        notes = []
        if not server:
            return notes
        try:
            port = int(cfg.get('port') or 389)
        except (TypeError, ValueError):
            port = 389
        use_ssl = bool(cfg.get('use_ssl'))
        ldap_url = ('ldaps' if use_ssl else 'ldap') + f'://{server}:{port}'
        root = os.path.dirname(AD_CONFIG_FILE)

        def _load(path):
            with open(path) as handle:
                return json.load(handle)

        def _store(path, data):
            tmp = path + '.tmp'
            with open(tmp, 'w') as handle:
                json.dump(data, handle, indent=2)
                handle.write('\n')
            os.replace(tmp, path)

        deployment_path = os.path.join(root, 'deployment.json')
        try:
            deployment = _load(deployment_path)
            for provider in deployment.get('identity_providers') or []:
                provider['server'] = server
                provider['port'] = port
                provider['use_ssl'] = use_ssl
            _store(deployment_path, deployment)
            notes.append('deployment.json')
        except Exception as exc:
            notes.append(f'deployment.json: {exc}')

        init_path = os.path.join(root, 'init.json')
        try:
            init_doc = _load(init_path)
            ad_block = init_doc.setdefault('active_directory', {})
            ad_block['server'] = server
            ad_block['port'] = port
            ad_block['use_ssl'] = use_ssl
            _store(init_path, init_doc)
            notes.append('init.json')
        except Exception as exc:
            notes.append(f'init.json: {exc}')

        realm_path = os.path.join(root, 'keycloak', 'realm-state', 'realm-state.json')
        realm_name = 'yellowhole'
        admin_user = 'admin'
        admin_password = ''
        try:
            deployment = _load(deployment_path)
            kc = deployment.get('keycloak') or {}
            realm_name = kc.get('realm') or realm_name
            admin_user = kc.get('admin_user') or admin_user
            admin_password = kc.get('admin_password') or ''
        except Exception:
            pass
        try:
            state = _load(realm_path)
            for bundle in state.get('user_storage') or []:
                targets = [bundle]
                provider = bundle.get('provider') if isinstance(bundle, dict) else None
                if isinstance(provider, dict):
                    targets.append(provider)
                for target in targets:
                    config = target.get('config') or {}
                    if 'connectionUrl' in config:
                        config['connectionUrl'] = [ldap_url]
            _store(realm_path, state)
            notes.append('realm-state.json')
        except Exception as exc:
            notes.append(f'realm-state.json: {exc}')

        try:
            import requests
            session = requests.Session()
            session.verify = False
            token = session.post(
                'https://127.0.0.1:8543/realms/master/protocol/openid-connect/token',
                data={
                    'grant_type': 'password',
                    'client_id': 'admin-cli',
                    'username': admin_user,
                    'password': admin_password,
                },
                timeout=8,
            )
            token.raise_for_status()
            session.headers['Authorization'] = 'Bearer ' + token.json()['access_token']
            components = session.get(
                f'https://127.0.0.1:8543/admin/realms/{realm_name}/components',
                timeout=8,
            )
            components.raise_for_status()
            updated = 0
            for component in components.json() or []:
                config = component.get('config') or {}
                if 'connectionUrl' not in config:
                    continue
                config['connectionUrl'] = [ldap_url]
                component['config'] = config
                put = session.put(
                    f"https://127.0.0.1:8543/admin/realms/{realm_name}/components/{component['id']}",
                    json=component,
                    timeout=8,
                )
                put.raise_for_status()
                updated += 1
            notes.append(f'keycloak ({updated})')
        except Exception as exc:
            notes.append(f'keycloak: {exc}')
        return notes

    def test_connection(self, data):
        """Test AD connection with provided config.

        Args:
            data: Dict with connection parameters.

        Returns:
            dict with 'ok' and 'message' or 'error' keys.
        """
        cfg = self.load_config()
        for k in ('server', 'port', 'domain', 'username', 'password', 'base_dn', 'use_ssl'):
            if k in data:
                cfg[k] = data[k]
        required = ('server', 'domain', 'username', 'password', 'base_dn')
        missing = [k for k in required if not cfg.get(k)]
        if missing:
            return {'ok': False, 'error': f'Missing: {", ".join(missing)}'}
        conn, err = self.connect(cfg)
        if err:
            return {'ok': False, 'error': err}
        try:
            conn.unbind()
        except Exception:
            pass
        return {'ok': True, 'message': 'Connected successfully'}

    def sync_now(self):
        """Trigger an immediate AD sync.

        Returns:
            dict with 'ok' and 'synced' count or 'error'.
        """
        cfg = self.load_config()
        if not cfg.get('server'):
            return {'ok': False, 'error': 'AD not configured'}
        conn, err = self.connect(cfg)
        if err:
            return {'ok': False, 'error': err}
        try:
            users = self.fetch_users(conn, cfg['base_dn'])
            db_err = self.sync_to_mariadb(users, cfg)
            conn.unbind()
        except Exception as e:
            return {'ok': False, 'error': str(e)}
        if db_err:
            return {'ok': False, 'error': f'DB sync error: {db_err}',
                    'ad_users_found': len(users)}
        cfg['last_sync'] = time.strftime('%Y-%m-%d %H:%M:%S')
        cfg['last_sync_count'] = len(users)
        cfg['last_sync_error'] = None
        self.save_config(cfg)
        return {'ok': True, 'synced': len(users)}

    def get_users(self, search='', department=''):
        """Return AD users from MariaDB (the synced cache).

        Args:
            search: Search term for name/email/department/title.
            department: Filter by exact department.

        Returns:
            dict with 'ok', 'users', 'total', 'departments'.
        """
        try:
            conn = DBHelper.get_connection(dict_cursor=True)
            with conn:
                with conn.cursor() as cur:
                    cur.execute("SHOW TABLES LIKE 'ad_users'")
                    if not cur.fetchone():
                        return {'ok': True, 'users': [], 'total': 0,
                                'message': 'No AD sync performed yet'}
                    q = "SELECT * FROM ad_users WHERE is_active = TRUE"
                    params = []
                    if search:
                        q += (" AND (sam_account_name LIKE %s OR display_name LIKE %s"
                              " OR email LIKE %s OR department LIKE %s OR title LIKE %s)")
                        pat = f'%{search}%'
                        params.extend([pat] * 5)
                    if department:
                        q += " AND department = %s"
                        params.append(department)
                    q += " ORDER BY sam_account_name"
                    cur.execute(q, params)
                    rows = cur.fetchall()
                    for r in rows:
                        if r.get('member_of'):
                            try:
                                r['member_of'] = json.loads(r['member_of'])
                            except Exception:
                                pass
                        if r.get('synced_at'):
                            r['synced_at'] = str(r['synced_at'])
                    cur.execute(
                        "SELECT DISTINCT department FROM ad_users "
                        "WHERE is_active = TRUE AND department != '' ORDER BY department")
                    depts = [row['department'] for row in cur.fetchall()]
            return {'ok': True, 'users': rows, 'total': len(rows), 'departments': depts}
        except Exception as e:
            return {'ok': False, 'error': str(e), 'users': [], 'total': 0}

    def login(self, uid, password):
        """Authenticate user against AD via LDAP bind, issue SSO token.

        Args:
            uid: sAMAccountName.
            password: User password.

        Returns:
            dict with 'ok', 'user', 'services', 'token' or 'error'.
        """
        cfg = self.load_config()
        if not cfg.get('server'):
            return {'ok': False, 'error': 'AD not configured'}
        domain = cfg['domain']
        base_dn = cfg['base_dn']

        server_url = ('ldaps' if cfg.get('use_ssl') else 'ldap') + \
                     f"://{cfg['server']}:{cfg.get('port', 389)}"
        server = Server(server_url, get_info=NONE, connect_timeout=5)
        user_dn_formats = [
            f"{domain}\\{uid}",
            f"{uid}@{domain}",
        ]
        conn = None
        last_error = 'no response from the directory server'
        for uf in user_dn_formats:
            try:
                conn = Connection(server, user=uf, password=password,
                                  authentication=SIMPLE, auto_bind=True,
                                  receive_timeout=5)
                break
            except Exception as e:
                last_error = str(e)
                continue
        if not conn:
            try:
                conn = Connection(server, user=user_dn_formats[0], password=password,
                                  authentication=NTLM, auto_bind=True,
                                  receive_timeout=5)
            except Exception as e:
                return {'ok': False, 'error': 'AD login failed. Check credentials/server. (' + str(e or last_error) + ')'}

        conn.search(
            search_base=base_dn,
            search_filter=f'(&(objectClass=user)(sAMAccountName={uid}))',
            search_scope=SUBTREE,
            attributes=AD_USER_ATTRIBUTES,
        )
        user_info = {}
        groups = []
        if conn.entries:
            entry = conn.entries[0]
            for attr in AD_USER_ATTRIBUTES:
                val = getattr(entry, attr, None)
                if val and val.value:
                    if isinstance(val.value, list):
                        user_info[attr] = [str(v) for v in val.value]
                    else:
                        user_info[attr] = str(val.value)
            mo = user_info.get('memberOf', [])
            if isinstance(mo, str):
                mo = [mo]
            for g in mo:
                if g.startswith('CN='):
                    groups.append(g.split(',')[0][3:])
        try:
            conn.unbind()
        except Exception:
            pass

        allowed_groups = cfg.get('allowed_groups', [])
        if allowed_groups:
            has_access = any(g in allowed_groups for g in groups)
            if not has_access:
                return {'ok': False,
                        'error': 'Access denied — your AD groups do not grant access',
                        'user_groups': groups, 'required_groups': allowed_groups}

        token_data = {
            'uid': uid,
            'email': user_info.get('mail', user_info.get('userPrincipalName', '')),
            'display_name': user_info.get('displayName', uid),
            'department': user_info.get('department', ''),
            'title': user_info.get('title', ''),
            'groups': groups,
            'domain': domain,
            'issued_at': time.strftime('%Y-%m-%dT%H:%M:%SZ'),
        }
        sso_token = SSOTokenHelper.generate(token_data)

        services = sorted(derive_services_from_groups(groups))
        if not services and groups:
            services = ['API']

        # Record the AD login in login_attempts table
        try:
            conn_db = DBHelper.get_connection()
            with conn_db.cursor() as cur:
                cur.execute(
                    "INSERT INTO login_attempts (email, ip_address, user_agent, success, attempted_at) "
                    "VALUES (%s, %s, %s, %s, NOW())",
                    (token_data.get('email', uid), 'AD-SSO', 'CloudConnector-SaaSAppZ', True))
            conn_db.commit()
            conn_db.close()
        except Exception:
            pass  # best-effort logging

        return {
            'ok': True,
            'user': token_data,
            'services': services,
            'token': sso_token,
        }

    def add_user_to_group(self, username, group_cn):
        """Add an AD user to a group by CN.

        Args:
            username: sAMAccountName of the user.
            group_cn: Common name of the group (e.g. 'SVC_FILE_Users').

        Returns:
            dict with 'ok' and 'message' or 'error'.
        """
        cfg = self.load_config()
        if not cfg.get('server'):
            return {'ok': False, 'error': 'AD not configured'}
        conn, err = self.connect(cfg)
        if err:
            return {'ok': False, 'error': err}
        base_dn = cfg['base_dn']

        # Find the user DN
        conn.search(base_dn, f'(&(objectClass=user)(sAMAccountName={username}))',
                     search_scope=SUBTREE, attributes=['distinguishedName'])
        if not conn.entries:
            conn.unbind()
            return {'ok': False, 'error': f'User {username} not found'}
        user_dn = str(conn.entries[0].distinguishedName)

        # Find or create the group
        conn.search(base_dn, f'(cn={group_cn})',
                     search_scope=SUBTREE, attributes=['distinguishedName'])
        if conn.entries:
            group_dn = str(conn.entries[0].distinguishedName)
        else:
            # Create the group under CN=Users
            group_dn = f'CN={group_cn},CN=Users,{base_dn}'
            conn.add(group_dn, ['top', 'group'], {'cn': group_cn, 'sAMAccountName': group_cn})
            desc = conn.result.get('description', '')
            if desc != 'success':
                # Group may already exist — try using the DN directly
                if 'ENTRY_EXISTS' not in str(conn.result.get('message', '')):
                    err_msg = conn.result.get('message', str(conn.result))
                    conn.unbind()
                    return {'ok': False, 'error': f'Failed to create group: {err_msg}'}

        # Add user to group
        conn.modify(group_dn, {'member': [(MODIFY_ADD, [user_dn])]})
        result = conn.result
        conn.unbind()

        if result.get('description') == 'success':
            return {'ok': True, 'message': f'{username} added to {group_cn}'}
        elif 'ENTRY_EXISTS' in str(result.get('message', '')) or \
             result.get('result', 0) == 68:
            return {'ok': True, 'message': f'{username} already in {group_cn}'}
        else:
            return {'ok': False, 'error': result.get('message', str(result))}

    def remove_user_from_group(self, username, group_cn):
        """Remove an AD user from a group by CN."""
        cfg = self.load_config()
        if not cfg.get('server'):
            return {'ok': False, 'error': 'AD not configured'}
        conn, err = self.connect(cfg)
        if err:
            return {'ok': False, 'error': err}
        base_dn = cfg['base_dn']

        conn.search(base_dn, f'(&(objectClass=user)(sAMAccountName={username}))',
                     search_scope=SUBTREE, attributes=['distinguishedName'])
        if not conn.entries:
            conn.unbind()
            return {'ok': False, 'error': f'User {username} not found'}
        user_dn = str(conn.entries[0].distinguishedName)

        conn.search(base_dn, f'(cn={group_cn})',
                     search_scope=SUBTREE, attributes=['distinguishedName'])
        if not conn.entries:
            conn.unbind()
            return {'ok': False, 'error': f'Group {group_cn} not found'}
        group_dn = str(conn.entries[0].distinguishedName)

        conn.modify(group_dn, {'member': [(MODIFY_DELETE, [user_dn])]})
        result = conn.result
        conn.unbind()

        if result.get('description') == 'success':
            return {'ok': True, 'message': f'{username} removed from {group_cn}'}
        else:
            return {'ok': False, 'error': result.get('message', str(result))}

    def export_users(self):
        """Export AD users as JSON.

        Returns:
            (json_string, mimetype, headers) tuple for download,
            or dict with 'error' on failure.
        """
        try:
            conn = DBHelper.get_connection(dict_cursor=True)
            with conn:
                with conn.cursor() as cur:
                    cur.execute("SHOW TABLES LIKE 'ad_users'")
                    if not cur.fetchone():
                        return '[]', 'application/json', {}
                    cur.execute(
                        "SELECT * FROM ad_users WHERE is_active = TRUE ORDER BY sam_account_name")
                    rows = cur.fetchall()
                    for r in rows:
                        if r.get('member_of'):
                            try:
                                r['member_of'] = json.loads(r['member_of'])
                            except Exception:
                                pass
                        if r.get('synced_at'):
                            r['synced_at'] = str(r['synced_at'])
            return (
                json.dumps(rows, indent=2, default=str),
                'application/json',
                {'Content-Disposition': 'attachment; filename=ad_users_export.json'},
            )
        except Exception as e:
            return {'error': str(e)}
