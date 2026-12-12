"""CC Gateway Engine — Configuration.

All service endpoints are driven by environment variables, defaulting
to Docker container hostnames on cc-services-net.
"""

import os

# ── Backend Service Endpoints (env-var driven) ────────────────────────
GATEWAY_ENDPOINTS = {
    'rest-service': {
        'url': os.environ.get('GW_API_URL', 'http://BEnd_API_Svcs:8393'),
        'container': 'BEnd_API_Svcs',
        'label': 'REST API Service',
        'prefix': 'API',
    },
    'cli-service': {
        'url': os.environ.get('GW_CLI_URL', 'http://BEnd_CmdLine_Svcs:8081'),
        'container': 'BEnd_CmdLine_Svcs',
        'label': 'CmdLine Service',
        'prefix': 'CMD',
    },
    'db-service': {
        'url': f"http://{os.environ.get('GW_DB_HOST', 'BEnd_DB_Svcs')}:{os.environ.get('GW_DB_PORT', '3306')}",
        'container': 'BEnd_DB_Svcs',
        'label': 'DB Service (MariaDB)',
        'prefix': 'DB',
    },
    'file-service': {
        'url': os.environ.get('GW_FILE_URL', 'http://BEnd_File_Svcs:8087'),
        'container': 'BEnd_File_Svcs',
        'label': 'File Storage Service',
        'prefix': 'FILE',
    },
    'msg-service': {
        'url': os.environ.get('GW_MSG_URL', 'http://BEnd_Msg_Svcs:8085'),
        'container': 'BEnd_Msg_Svcs',
        'label': 'Message Queue Service',
        'prefix': 'MSG',
    },
    'aws-service': {
        'url': os.environ.get('GW_AWS_URL', 'http://BEnd_AWS_Svcs:9486'),
        'container': 'BEnd_AWS_Svcs',
        'label': 'AWS Cloud Service',
        'prefix': 'AWS',
    },
}

GATEWAY_PREFIX_MAP = {ep['prefix']: key for key, ep in GATEWAY_ENDPOINTS.items()}

# ── Database ──────────────────────────────────────────────────────────
DB_HOST = os.environ.get('GW_DB_HOST', 'BEnd_DB_Svcs')
DB_PORT = int(os.environ.get('GW_DB_PORT', '3306'))
DB_USER = os.environ.get('GW_DB_USER', 'root')
DB_PASSWORD = os.environ.get('GW_DB_PASSWORD', 'password')
DB_NAME = os.environ.get('GW_DB_NAME', 'cloud_connector_db')

# ── SSO ───────────────────────────────────────────────────────────────
SSO_SECRET = os.environ.get('GW_SSO_SECRET', 'cc-ad-sso-secret')

# ── Gateway Service Accounts ─────────────────────────────────────────
GW_SERVICE_ACCOUNTS = [
    {'email': os.environ.get('GW_SVC_EMAIL_1', 'svcacct_pos@cc.com'),
     'password': os.environ.get('GW_SVC_PASS_1', 'SvcAcct2024!')},
    {'email': os.environ.get('GW_SVC_EMAIL_2', 'admin0781@yellowholeorg.com'),
     'password': os.environ.get('GW_SVC_PASS_2', 'AdminPass2024!')},
]
