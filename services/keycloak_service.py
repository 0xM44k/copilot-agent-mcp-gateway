"""Keycloak OIDC Integration Service.

Handles OpenID Connect authorization code flow with Keycloak IdP.
Keycloak federates to the Windows AD server via LDAP User Federation,
so users authenticate with their AD credentials through Keycloak's login page.

Configuration:
    KC_BASE_URL:     Keycloak server URL (default: https://localhost:8543)
    KC_REALM:        Keycloak realm name (default: yellowhole)
    KC_CLIENT_ID:    OIDC client ID (default: cloudconnector-dashboard)
    KC_CLIENT_SECRET: OIDC client secret (default: cc-dashboard-secret)
"""

import os
import json
import base64
import urllib.parse

import requests

from utils.helpers import SSOTokenHelper, derive_services_from_groups, ALL_SERVICES


class KeycloakService:
    """Manages Keycloak OIDC operations for the CloudConnector dashboard."""

    # Group-to-service mapping delegated to derive_services_from_groups()

    def __init__(self):
        self.base_url = os.environ.get('KC_BASE_URL', 'https://localhost:8543')
        self.realm = os.environ.get('KC_REALM', 'yellowhole')
        self.client_id = os.environ.get('KC_CLIENT_ID', 'cloudconnector-dashboard')
        self.client_secret = os.environ.get('KC_CLIENT_SECRET', 'cc-dashboard-secret')
        # SSO token generation delegated to SSOTokenHelper

    # ── OIDC Endpoints ──────────────────────────────────────────────

    @property
    def auth_url(self):
        """Keycloak authorization endpoint."""
        return f'{self.base_url}/realms/{self.realm}/protocol/openid-connect/auth'

    @property
    def token_url(self):
        """Keycloak token endpoint."""
        return f'{self.base_url}/realms/{self.realm}/protocol/openid-connect/token'

    @property
    def userinfo_url(self):
        """Keycloak userinfo endpoint."""
        return f'{self.base_url}/realms/{self.realm}/protocol/openid-connect/userinfo'

    @property
    def logout_url(self):
        """Keycloak logout endpoint."""
        return f'{self.base_url}/realms/{self.realm}/protocol/openid-connect/logout'

    @property
    def discovery_url(self):
        """OIDC discovery endpoint."""
        return f'{self.base_url}/realms/{self.realm}/.well-known/openid-configuration'

    # ── OIDC Discovery ──────────────────────────────────────────────

    def fetch_discovery(self, deployment_file=None):
        """Fetch OIDC well-known configuration from Keycloak.

        Args:
            deployment_file: Path to deployment.json (optional, overrides self config).

        Returns:
            dict with 'ok', 'discovery', 'client', 'base_url' keys.
        """
        import ssl
        import urllib.request as _ur
        import json as _json
        try:
            if deployment_file:
                with open(deployment_file) as f:
                    deploy = _json.load(f)
                kc = deploy.get('keycloak', {})
                realm = kc.get('realm', self.realm)
                port = kc.get('host_port', 8543)
                proto = 'https' if kc.get('tls_enabled', True) else 'http'
                base = f'{proto}://localhost:{port}'
                client_id = kc.get('client_id', self.client_id)
                client_secret = kc.get('client_secret', self.client_secret)
            else:
                realm = self.realm
                base = self.base_url
                client_id = self.client_id
                client_secret = self.client_secret
            disc_url = f'{base}/realms/{realm}/.well-known/openid-configuration'
            ctx = ssl._create_unverified_context()
            req = _ur.Request(disc_url)
            with _ur.urlopen(req, context=ctx, timeout=10) as resp:
                discovery = _json.loads(resp.read().decode())
            return {
                'ok': True,
                'discovery': discovery,
                'client': {'client_id': client_id, 'client_secret': client_secret, 'realm': realm},
                'base_url': base,
            }
        except Exception as e:
            return {'ok': False, 'error': str(e)}

    # ── Authorization Code Flow ─────────────────────────────────────

    def get_auth_redirect_url(self, callback_url):
        """Build the Keycloak authorization URL for the code flow.

        Args:
            callback_url: The redirect_uri where Keycloak sends the auth code.

        Returns:
            Full authorization URL to redirect the user to.
        """
        params = urllib.parse.urlencode({
            'client_id': self.client_id,
            'response_type': 'code',
            'scope': 'openid profile email',
            'redirect_uri': callback_url,
        })
        return f'{self.auth_url}?{params}'

    def exchange_code(self, code, callback_url):
        """Exchange an authorization code for tokens.

        Args:
            code: The authorization code from Keycloak callback.
            callback_url: Must match the redirect_uri used in the auth request.

        Returns:
            dict with token response or error.
        """
        try:
            resp = requests.post(self.token_url, data={
                'grant_type': 'authorization_code',
                'client_id': self.client_id,
                'client_secret': self.client_secret,
                'code': code,
                'redirect_uri': callback_url,
            }, verify=False, timeout=10)

            if resp.status_code != 200:
                return {'ok': False, 'error': f'Token exchange failed: {resp.text[:200]}'}

            return {'ok': True, 'tokens': resp.json()}

        except Exception as e:
            return {'ok': False, 'error': str(e)}

    # ── Token Decoding ──────────────────────────────────────────────

    @staticmethod
    def decode_jwt_payload(token):
        """Decode JWT payload without signature verification.

        Args:
            token: JWT access token string.

        Returns:
            dict of JWT payload claims.
        """
        parts = token.split('.')
        if len(parts) < 2:
            return {}
        payload_b64 = parts[1]
        # Restore padding
        payload_b64 += '=' * (4 - len(payload_b64) % 4)
        return json.loads(base64.b64decode(payload_b64))

    def get_userinfo(self, access_token):
        """Fetch user info from Keycloak userinfo endpoint.

        Args:
            access_token: Valid Keycloak access token.

        Returns:
            dict with user info or empty dict on failure.
        """
        try:
            resp = requests.get(self.userinfo_url, headers={
                'Authorization': f'Bearer {access_token}',
            }, verify=False, timeout=10)
            if resp.status_code == 200:
                return resp.json()
        except Exception:
            pass
        return {}

    # ── User & Service Resolution ───────────────────────────────────

    def resolve_user(self, access_token, ad_service=None):
        """Extract user info, groups, and services from a Keycloak access token.

        Args:
            access_token: Keycloak JWT access token.
            ad_service: Optional ADService instance for group fallback lookup.

        Returns:
            dict with user info, groups, and mapped services.
        """
        payload = self.decode_jwt_payload(access_token)

        username = payload.get('preferred_username', '')
        email = payload.get('email', '') or f'{username}@yellowhole.com'
        display_name = payload.get('name', '') or username
        groups = payload.get('groups', [])

        # Try userinfo endpoint if groups not in JWT
        if not groups:
            ui = self.get_userinfo(access_token)
            groups = ui.get('groups', [])

        # Fallback: look up groups from AD directly
        if not groups and ad_service:
            try:
                ad_result = ad_service.get_user_groups(username)
                if ad_result.get('ok'):
                    groups = ad_result.get('groups', [])
            except Exception:
                pass

        # Map groups to services
        services = self.map_groups_to_services(groups)

        return {
            'uid': username,
            'email': email,
            'display_name': display_name,
            'groups': groups,
            'services': services,
            'domain': 'yellowhole.com',
            'department': payload.get('department', ''),
            'title': payload.get('title', ''),
            'auth_method': 'keycloak',
        }

    @staticmethod
    def map_groups_to_services(groups):
        """Map AD group names to CloudConnector service names.

        Delegates to the shared derive_services_from_groups() utility.

        Args:
            groups: List of AD group names.

        Returns:
            Sorted list of service names (API, CMD, DB, FILE, MSG).
        """
        return sorted(derive_services_from_groups(groups))

    # ── SSO Token Generation ────────────────────────────────────────

    @staticmethod
    def generate_sso_token(user_data):
        """Generate an SSO token in the same format as AD login.

        Delegates to the shared SSOTokenHelper.generate() utility.

        Args:
            user_data: dict with uid, email, display_name, groups, etc.

        Returns:
            SSO token string (base64url payload + signature).
        """
        return SSOTokenHelper.generate(user_data)

    # ── Direct Access Grant (Password Grant) ──────────────────────────

    def direct_login(self, username, password, ad_service=None):
        """Authenticate user via Keycloak Direct Access Grant (password grant).

        No browser redirect needed — credentials are sent directly to Keycloak's
        token endpoint. Keycloak authenticates against AD via LDAP.

        Args:
            username: AD username (sAMAccountName).
            password: AD password.
            ad_service: Optional ADService for group fallback.

        Returns:
            dict with ok, token, user, services, auth_method, oidc — or error.
        """
        try:
            resp = requests.post(self.token_url, data={
                'grant_type': 'password',
                'client_id': self.client_id,
                'client_secret': self.client_secret,
                'username': username,
                'password': password,
                'scope': 'openid profile email',
            }, verify=False, timeout=10)

            if resp.status_code != 200:
                body = resp.json() if resp.headers.get('content-type', '').startswith('application/json') else {}
                err_desc = body.get('error_description', resp.text[:200])
                return {'ok': False, 'error': f'Keycloak auth failed: {err_desc}'}

            tokens = resp.json()
        except Exception as e:
            return {'ok': False, 'error': str(e)}

        access_token = tokens.get('access_token', '')
        if not access_token:
            return {'ok': False, 'error': 'No access token in response'}

        # Resolve user info and services
        user_data = self.resolve_user(access_token, ad_service)

        # Generate SSO token for downstream use
        sso_token = self.generate_sso_token(user_data)

        return {
            'ok': True,
            'token': sso_token,
            'user': user_data,
            'services': user_data['services'],
            'auth_method': 'keycloak',
            'oidc': {
                'access_token': tokens.get('access_token', ''),
                'id_token': tokens.get('id_token', ''),
                'refresh_token': tokens.get('refresh_token', ''),
                'token_type': tokens.get('token_type', ''),
                'expires_in': tokens.get('expires_in', 0),
                'scope': tokens.get('scope', ''),
                'session_state': tokens.get('session_state', ''),
            },
        }

    # ── Full Code Flow Handler ──────────────────────────────────────

    def handle_callback(self, code, callback_url, ad_service=None):
        """Complete OIDC callback: exchange code, resolve user, generate SSO token.

        Args:
            code: Authorization code from Keycloak.
            callback_url: Redirect URI used in the original auth request.
            ad_service: Optional ADService for group fallback.

        Returns:
            dict with ok, token, user, services, auth_method — or error.
        """
        # Exchange code for tokens
        result = self.exchange_code(code, callback_url)
        if not result['ok']:
            return result

        access_token = result['tokens'].get('access_token', '')
        if not access_token:
            return {'ok': False, 'error': 'No access token in response'}

        # Resolve user info and services
        user_data = self.resolve_user(access_token, ad_service)

        # Generate SSO token for downstream use
        sso_token = self.generate_sso_token(user_data)

        # Include raw OIDC tokens for display purposes
        tokens = result['tokens']
        return {
            'ok': True,
            'token': sso_token,
            'user': user_data,
            'services': user_data['services'],
            'auth_method': 'keycloak',
            'oidc': {
                'access_token': tokens.get('access_token', ''),
                'id_token': tokens.get('id_token', ''),
                'refresh_token': tokens.get('refresh_token', ''),
                'token_type': tokens.get('token_type', ''),
                'expires_in': tokens.get('expires_in', 0),
                'scope': tokens.get('scope', ''),
                'session_state': tokens.get('session_state', ''),
            },
        }
