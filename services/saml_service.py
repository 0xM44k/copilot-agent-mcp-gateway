"""SAML 2.0 Service Provider Integration.

Handles SAML authentication flow with Keycloak as IdP.
Keycloak federates to Windows AD via LDAP, so users authenticate
with their AD credentials through Keycloak's SAML login page.

Flow:
    1. SP generates AuthnRequest → redirect to Keycloak SAML SSO URL
    2. Keycloak authenticates user (via AD/LDAP federation)
    3. Keycloak POSTs SAML Response to SP ACS endpoint
    4. SP validates assertion, extracts attributes, maps groups → services
"""

import os
import json
import base64
import time
from pathlib import Path
from urllib.parse import urlencode
from xml.etree import ElementTree as ET

from utils.helpers import SSOTokenHelper, derive_services_from_groups

SAML_NS = {
    'samlp': 'urn:oasis:names:tc:SAML:2.0:protocol',
    'saml': 'urn:oasis:names:tc:SAML:2.0:assertion',
    'ds': 'http://www.w3.org/2000/09/xmldsig#',
}

# Register namespaces for clean XML output
for prefix, uri in SAML_NS.items():
    ET.register_namespace(prefix, uri)


class SAMLService:
    """Manages SAML 2.0 SP operations for CloudConnector."""

    # Group-to-service mapping delegated to derive_services_from_groups()

    def __init__(self, config_path=None):
        if config_path is None:
            config_path = os.path.join(
                os.path.dirname(__file__), '..', 'saml', 'saml_config.json'
            )
        self.config_path = os.path.abspath(config_path)
        self.config = self._load_config()
        # Load IdP certificate
        self.idp_cert = self._load_idp_cert()

    def _load_config(self):
        try:
            with open(self.config_path) as f:
                return json.load(f)
        except Exception:
            return {}

    def _load_idp_cert(self):
        cert_file = self.config.get('idp', {}).get('certificate_file', 'idp_certificate.pem')
        cert_path = os.path.join(os.path.dirname(self.config_path), cert_file)
        try:
            with open(cert_path) as f:
                return f.read().strip()
        except Exception:
            return ''

    # ── SP Properties ──

    @property
    def sp_entity_id(self):
        return self.config.get('sp', {}).get('entity_id', 'cloudconnector-saml-sp')

    @property
    def sp_acs_url(self):
        return self.config.get('sp', {}).get('acs_url', 'https://localhost:5090/api/saml/acs')

    @property
    def sp_slo_url(self):
        return self.config.get('sp', {}).get('slo_url', 'https://localhost:5090/api/saml/slo')

    @property
    def idp_sso_url(self):
        return self.config.get('idp', {}).get('sso_url',
            'https://localhost:8543/realms/yellowhole/protocol/saml')

    @property
    def idp_slo_url(self):
        return self.config.get('idp', {}).get('slo_url',
            'https://localhost:8543/realms/yellowhole/protocol/saml')

    @property
    def idp_entity_id(self):
        return self.config.get('idp', {}).get('entity_id',
            'https://localhost:8543/realms/yellowhole')

    # ── AuthnRequest ──

    def build_authn_request_url(self):
        """Build SAML AuthnRequest and return redirect URL to IdP.

        Uses HTTP-Redirect binding (GET with deflated/base64 SAMLRequest param).
        """
        import zlib

        request_id = f'_cc_{int(time.time()*1000)}'
        issue_instant = time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())

        authn_xml = (
            f'<samlp:AuthnRequest xmlns:samlp="urn:oasis:names:tc:SAML:2.0:protocol"'
            f' xmlns:saml="urn:oasis:names:tc:SAML:2.0:assertion"'
            f' ID="{request_id}"'
            f' Version="2.0"'
            f' IssueInstant="{issue_instant}"'
            f' Destination="{self.idp_sso_url}"'
            f' AssertionConsumerServiceURL="{self.sp_acs_url}"'
            f' ProtocolBinding="urn:oasis:names:tc:SAML:2.0:bindings:HTTP-POST">'
            f'<saml:Issuer>{self.sp_entity_id}</saml:Issuer>'
            f'<samlp:NameIDPolicy Format="urn:oasis:names:tc:SAML:1.1:nameid-format:unspecified" AllowCreate="true"/>'
            f'</samlp:AuthnRequest>'
        )

        # Deflate + base64 encode for HTTP-Redirect binding
        deflated = zlib.compress(authn_xml.encode('utf-8'))[2:-4]  # raw deflate
        saml_request_b64 = base64.b64encode(deflated).decode('utf-8')

        params = urlencode({'SAMLRequest': saml_request_b64})
        return f'{self.idp_sso_url}?{params}', request_id

    # ── Response Parsing ──

    def parse_saml_response(self, saml_response_b64):
        """Parse and extract data from a SAML Response (POST binding).

        Args:
            saml_response_b64: Base64-encoded SAML Response from IdP POST.

        Returns:
            dict with ok, user data, raw_xml, assertion details — or error.
        """
        try:
            # Restore base64 padding if needed
            padded = saml_response_b64 + '=' * (4 - len(saml_response_b64) % 4) if len(saml_response_b64) % 4 else saml_response_b64
            raw_xml = base64.b64decode(padded).decode('utf-8')
        except Exception as e:
            return {'ok': False, 'error': f'Failed to decode SAML Response: {e}'}

        try:
            root = ET.fromstring(raw_xml)
        except ET.ParseError as e:
            return {'ok': False, 'error': f'Invalid XML: {e}'}

        # Check status
        status_code_el = root.find('.//samlp:Status/samlp:StatusCode', SAML_NS)
        if status_code_el is not None:
            status = status_code_el.get('Value', '')
            if 'Success' not in status:
                return {'ok': False, 'error': f'SAML status: {status}', 'raw_xml': raw_xml}

        # Extract assertion
        assertion = root.find('.//saml:Assertion', SAML_NS)
        if assertion is None:
            return {'ok': False, 'error': 'No assertion found in SAML Response', 'raw_xml': raw_xml}

        # Issuer
        issuer_el = assertion.find('saml:Issuer', SAML_NS)
        issuer = issuer_el.text if issuer_el is not None else ''

        # Subject / NameID
        name_id_el = assertion.find('.//saml:Subject/saml:NameID', SAML_NS)
        name_id = name_id_el.text if name_id_el is not None else ''
        name_id_format = name_id_el.get('Format', '') if name_id_el is not None else ''

        # SessionIndex
        authn_stmt = assertion.find('saml:AuthnStatement', SAML_NS)
        session_index = authn_stmt.get('SessionIndex', '') if authn_stmt is not None else ''
        authn_instant = authn_stmt.get('AuthnInstant', '') if authn_stmt is not None else ''

        # Conditions
        conditions = assertion.find('saml:Conditions', SAML_NS)
        not_before = conditions.get('NotBefore', '') if conditions is not None else ''
        not_on_or_after = conditions.get('NotOnOrAfter', '') if conditions is not None else ''
        audience_el = assertion.find('.//saml:Conditions/saml:AudienceRestriction/saml:Audience', SAML_NS)
        audience = audience_el.text if audience_el is not None else ''

        # Attributes — some IdPs emit multiple Attribute elements with the same Name
        # (e.g., Keycloak group mapper), so we merge them
        attributes = {}
        for attr_el in assertion.findall('.//saml:AttributeStatement/saml:Attribute', SAML_NS):
            attr_name = attr_el.get('Name', '')
            values = [v.text for v in attr_el.findall('saml:AttributeValue', SAML_NS) if v.text]
            if attr_name in attributes:
                existing = attributes[attr_name]
                if isinstance(existing, list):
                    existing.extend(values)
                else:
                    attributes[attr_name] = [existing] + values
            elif len(values) == 1:
                attributes[attr_name] = values[0]
            elif values:
                attributes[attr_name] = values

        # Extract user info from attributes
        username = attributes.get('username', name_id) or name_id
        email = attributes.get('email', '') or f'{username}@yellowhole.com'
        display_name = attributes.get('displayName', '') or username
        groups = attributes.get('groups', [])
        if isinstance(groups, str):
            groups = [groups]

        # Map groups to services
        services = sorted(derive_services_from_groups(groups))

        user_data = {
            'uid': username,
            'email': email,
            'display_name': display_name,
            'groups': groups,
            'services': services,
            'domain': 'yellowhole.com',
            'auth_method': 'saml',
        }

        # Generate SSO token
        sso_token = SSOTokenHelper.generate(user_data)

        return {
            'ok': True,
            'token': sso_token,
            'user': user_data,
            'services': services,
            'auth_method': 'saml',
            'saml': {
                'issuer': issuer,
                'name_id': name_id,
                'name_id_format': name_id_format,
                'session_index': session_index,
                'authn_instant': authn_instant,
                'not_before': not_before,
                'not_on_or_after': not_on_or_after,
                'audience': audience,
                'attributes': attributes,
                'raw_xml': raw_xml,
            },
        }

    # ── Direct SAML Login (server-side, no browser redirect) ──

    def direct_login(self, username, password):
        """Perform SAML SP-initiated SSO server-side.

        Simulates the browser flow: build AuthnRequest → GET Keycloak login page
        → POST credentials → capture SAMLResponse → parse assertion.
        Returns same dict as parse_saml_response() on success.
        """
        import re
        import requests
        from urllib3.exceptions import InsecureRequestWarning
        import urllib3
        urllib3.disable_warnings(InsecureRequestWarning)

        try:
            redirect_url, request_id = self.build_authn_request_url()

            session = requests.Session()
            session.verify = False

            # Step 1: Follow AuthnRequest redirect to Keycloak login page
            resp = session.get(redirect_url, allow_redirects=True, timeout=10)
            if resp.status_code != 200:
                return {'ok': False, 'error': f'Keycloak returned HTTP {resp.status_code}'}

            # Step 2: Extract form action URL from login page
            match = re.search(r'action="([^"]*)"', resp.text)
            if not match:
                return {'ok': False, 'error': 'Could not find login form on Keycloak page'}
            form_action = match.group(1).replace('&amp;', '&')

            # Step 3: POST credentials to Keycloak login form
            login_resp = session.post(
                form_action,
                data={'username': username, 'password': password},
                allow_redirects=False,
                timeout=10,
            )

            # Step 4: Keycloak returns HTML with SAMLResponse auto-submit form
            # (HTTP 200 with a form containing SAMLResponse, not a redirect)
            html = login_resp.text
            saml_match = re.search(r'name="SAMLResponse"\s+value="([^"]*)"', html)

            if not saml_match:
                # Check if it's a login error (re-rendered form with error)
                if 'kc-feedback' in html or 'login-actions' in html:
                    return {'ok': False, 'error': 'Invalid AD credentials'}
                return {'ok': False, 'error': 'No SAMLResponse received from Keycloak'}

            saml_response_b64 = saml_match.group(1)

            # Step 5: Parse the SAML Response (same as ACS endpoint)
            return self.parse_saml_response(saml_response_b64)

        except requests.exceptions.ConnectionError:
            return {'ok': False, 'error': 'Cannot connect to Keycloak SAML endpoint'}
        except requests.exceptions.Timeout:
            return {'ok': False, 'error': 'Keycloak SAML request timed out'}
        except Exception as e:
            return {'ok': False, 'error': f'SAML login error: {e}'}

    # ── SP Metadata ──

    def get_sp_metadata_xml(self):
        """Generate SP metadata XML for import into Keycloak."""
        return (
            f'<?xml version="1.0" encoding="UTF-8"?>'
            f'<md:EntityDescriptor xmlns:md="urn:oasis:names:tc:SAML:2.0:metadata"'
            f' entityID="{self.sp_entity_id}">'
            f'<md:SPSSODescriptor'
            f' AuthnRequestsSigned="false"'
            f' WantAssertionsSigned="true"'
            f' protocolSupportEnumeration="urn:oasis:names:tc:SAML:2.0:protocol">'
            f'<md:NameIDFormat>urn:oasis:names:tc:SAML:1.1:nameid-format:unspecified</md:NameIDFormat>'
            f'<md:AssertionConsumerService'
            f' Binding="urn:oasis:names:tc:SAML:2.0:bindings:HTTP-POST"'
            f' Location="{self.sp_acs_url}" index="0" isDefault="true"/>'
            f'<md:SingleLogoutService'
            f' Binding="urn:oasis:names:tc:SAML:2.0:bindings:HTTP-POST"'
            f' Location="{self.sp_slo_url}"/>'
            f'</md:SPSSODescriptor>'
            f'</md:EntityDescriptor>'
        )

    # ── Logout ──

    def build_logout_url(self, name_id='', session_index=''):
        """Build SAML LogoutRequest redirect URL."""
        import zlib

        request_id = f'_cc_slo_{int(time.time()*1000)}'
        issue_instant = time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())

        logout_xml = (
            f'<samlp:LogoutRequest xmlns:samlp="urn:oasis:names:tc:SAML:2.0:protocol"'
            f' xmlns:saml="urn:oasis:names:tc:SAML:2.0:assertion"'
            f' ID="{request_id}"'
            f' Version="2.0"'
            f' IssueInstant="{issue_instant}"'
            f' Destination="{self.idp_slo_url}">'
            f'<saml:Issuer>{self.sp_entity_id}</saml:Issuer>'
            f'<saml:NameID>{name_id}</saml:NameID>'
            f'<samlp:SessionIndex>{session_index}</samlp:SessionIndex>'
            f'</samlp:LogoutRequest>'
        )

        deflated = zlib.compress(logout_xml.encode('utf-8'))[2:-4]
        saml_request_b64 = base64.b64encode(deflated).decode('utf-8')
        params = urlencode({'SAMLRequest': saml_request_b64})
        return f'{self.idp_slo_url}?{params}'
