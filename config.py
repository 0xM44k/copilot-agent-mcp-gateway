"""SupplierChangeCoPilot — Central Configuration.

All application constants, service endpoint definitions, catalog data,
and path configuration. Everything is driven from deployment.json — change
that file to redeploy on a different machine. Environment variables override
deployment.json values when set.
"""

import json
import os

# ── Paths ──────────────────────────────────────────────────────────────
APP_DIR = os.path.dirname(os.path.abspath(__file__))
RUNTIME_DIR = os.path.join(APP_DIR, 'runtime')
LOG_DIR = os.path.join(RUNTIME_DIR, 'logs')
PID_DIR = os.path.join(RUNTIME_DIR, 'pids')
STATUS_DIR = os.path.join(RUNTIME_DIR, 'status')
COMPOSE_DIR = os.path.join(APP_DIR, 'compose')
DOCKERFILES_DIR = os.path.join(APP_DIR, 'dockerfiles')
SCHEMA_DIR = os.path.join(APP_DIR, 'schema')
DEPLOYMENT_FILE = os.path.join(APP_DIR, 'deployment.json')

# ── Load deployment config ─────────────────────────────────────────────
def _load_deployment():
    """Load deployment.json. Returns empty dict on failure."""
    try:
        with open(DEPLOYMENT_FILE) as f:
            return json.load(f)
    except Exception:
        return {}

_deploy = _load_deployment()
_dashboard = _deploy.get('dashboard', {})
_db = _deploy.get('database', {})
_svcs = _deploy.get('services', {})
_gw = _deploy.get('gateway', {})
_secrets = _deploy.get('secrets', {})
_net = _deploy.get('network', {})

# ── Machine IP (single place to set the host IP for all services) ────
MACHINE_IP = os.environ.get('CC_MACHINE_IP', _deploy.get('machine_ip', '127.0.0.1'))

# ── Dashboard ──────────────────────────────────────────────────────────
DASHBOARD_HOST = os.environ.get('CC_DASHBOARD_HOST', _dashboard.get('host', '0.0.0.0'))
DASHBOARD_PORT = int(os.environ.get('CC_DASHBOARD_PORT', _dashboard.get('port', 5090)))
DASHBOARD_PROTOCOL = _dashboard.get('protocol', 'https')

# ── Docker Network ────────────────────────────────────────────────────
DOCKER_NETWORK = _net.get('name', 'cc-services-net')

# ── Database (host-side connection via port-mapped port) ──────────────
DB_HOST = os.environ.get('CC_DB_HOST', MACHINE_IP)
DB_PORT = int(os.environ.get('CC_DB_PORT', _db.get('host_port', 3308)))
DB_INTERNAL_PORT = _db.get('internal_port', 3306)
DB_USER = os.environ.get('CC_DB_USER', 'root')
DB_PASSWORD = os.environ.get('CC_DB_PASSWORD', _db.get('root_password', 'password'))
DB_APP_USER = _db.get('app_user', 'clouduser')
DB_APP_PASSWORD = _db.get('app_password', 'cloudpass')
DB_NAME = os.environ.get('CC_DB_NAME', _db.get('name', 'cloud_connector_db'))
DB_CONTAINER = _db.get('container_name', 'BEnd_DB_Svcs')
DB_DOCKER_HOST = _db.get('docker_host', 'BEnd_DB_Svcs')

# ── Service Definitions (from deployment.json) ────────────────────────
def _svc(key, defaults):
    s = _svcs.get(key, {})
    return {
        'container_name': s.get('container_name', defaults['container']),
        'host': MACHINE_IP,
        'host_port': s.get('host_port', defaults['host_port']),
        'internal_port': s.get('internal_port', defaults['internal_port']),
        'docker_host': s.get('docker_host', defaults['container']),
        'label': s.get('label', defaults['label']),
        'prefix': s.get('prefix', defaults['prefix']),
    }

SVC_REST_API = _svc('rest_api', {'container': 'BEnd_API_Svcs', 'host_port': 8393, 'internal_port': 8393, 'label': 'REST API Service', 'prefix': 'API'})
SVC_CMDLINE = _svc('cmdline', {'container': 'BEnd_CmdLine_Svcs', 'host_port': 8083, 'internal_port': 8081, 'label': 'CmdLine Service', 'prefix': 'CMD'})
SVC_MSG_QUEUE = _svc('msg_queue', {'container': 'BEnd_Msg_Svcs', 'host_port': 8085, 'internal_port': 8085, 'label': 'Message Queue Service', 'prefix': 'MSG'})
SVC_FILE_STORAGE = _svc('file_storage', {'container': 'BEnd_File_Svcs', 'host_port': 8088, 'internal_port': 8087, 'label': 'File Storage Service', 'prefix': 'FILE'})
SVC_AWS = _svc('aws', {'container': 'BEnd_AWS_Svcs', 'host_port': 9486, 'internal_port': 9486, 'label': 'AWS Cloud Service', 'prefix': 'AWS'})

# ── AWS-specific config ──────────────────────────────────────────────
_aws_cfg = _svcs.get('aws', {})
AWS_DEFAULT_REGION = _aws_cfg.get('default_region', 'us-east-1')
AWS_DEFAULT_BUCKET = _aws_cfg.get('default_bucket', 'agsstagingbucket')
AWS_CREDENTIALS_PATH = os.path.join(APP_DIR, _aws_cfg.get('credentials_path', 'aws_s3/credentials'))

# ── Gateway ────────────────────────────────────────────────────────────
GW_HOST = os.environ.get('CC_GW_HOST', MACHINE_IP)
GW_PORT = int(os.environ.get('CC_GW_PORT', _gw.get('host_port', 9090)))
GW_INTERNAL_PORT = _gw.get('internal_port', 9090)
GW_REPLICAS = _gw.get('replicas', 2)
GW_CONTAINER = _gw.get('container_name', 'CC_Gateway_LB')
GW_LB_IMAGE = _gw.get('lb_image', 'nginx:alpine')
GATEWAY_ENGINE_URL = os.environ.get('GATEWAY_ENGINE_URL', f'http://{GW_HOST}:{GW_PORT}')

# ── Secrets ────────────────────────────────────────────────────────────
SSO_SECRET = os.environ.get('CC_SSO_SECRET', _secrets.get('sso_secret', 'cc-ad-sso-secret'))
JWT_SECRET = os.environ.get('CC_JWT_SECRET', _secrets.get('jwt_secret', 'cloud-connector-secret-key-2024'))

GW_SERVICE_ACCOUNTS = []
for i, acct in enumerate(_secrets.get('service_accounts', [])):
    GW_SERVICE_ACCOUNTS.append({
        'email': os.environ.get(f'CC_SVC_EMAIL_{i+1}', acct.get('email', '')),
        'password': os.environ.get(f'CC_SVC_PASS_{i+1}', acct.get('password', '')),
    })
if not GW_SERVICE_ACCOUNTS:
    GW_SERVICE_ACCOUNTS = [
        {'email': os.environ.get('CC_SVC_EMAIL_1', 'svcacct_pos@cc.com'),
         'password': os.environ.get('CC_SVC_PASS_1', 'SvcAcct2024!')},
        {'email': os.environ.get('CC_SVC_EMAIL_2', 'admin0781@yellowholeorg.com'),
         'password': os.environ.get('CC_SVC_PASS_2', 'AdminPass2024!')},
    ]

# ── Docker Compose Projects ───────────────────────────────────────────
COMPOSE_PROJECTS = {
    'bend-api': {
        'name': 'BEnd API Service',
        'path': COMPOSE_DIR,
        'file': 'docker-compose-rest.yml',
        'description': f'REST API Service (connects to {DB_CONTAINER})',
    },
    'bend-cmdline': {
        'name': 'BEnd CmdLine Service',
        'path': COMPOSE_DIR,
        'file': 'docker-compose-cli.yml',
        'description': 'Command Line Service for executing commands inside containers',
    },
    'bend-dbsvc': {
        'name': 'BEnd DB Service',
        'path': COMPOSE_DIR,
        'file': 'docker-compose-db-service.yml',
        'description': 'MariaDB database engine (start first — creates shared network)',
    },
    'bend-msg': {
        'name': 'BEnd Msg Queue Service',
        'path': COMPOSE_DIR,
        'file': 'docker-compose-msg.yml',
        'description': 'Message queue with inbound/outbound FIFO queues',
    },
    'bend-file': {
        'name': 'BEnd File Storage Service',
        'path': COMPOSE_DIR,
        'file': 'docker-compose-file.yml',
        'description': 'File storage service for document upload/download',
    },
    'bend-aws': {
        'name': 'BEnd AWS Cloud Service',
        'path': COMPOSE_DIR,
        'file': 'docker-compose-aws.yml',
        'description': 'AWS Cloud Service (S3, EC2, IAM via boto3)',
    },
    'cc-gateway': {
        'name': 'CC Gateway Engine',
        'path': COMPOSE_DIR,
        'file': 'docker-compose-gateway.yml',
        'description': 'Gateway routing engine with Nginx reverse proxy (scalable replicas)',
    },
}

# ── Container Display Info (built from deployment.json) ──────────────
CONTAINER_INFO = {
    SVC_REST_API['container_name']:    {'service': SVC_REST_API['label'],    'port': SVC_REST_API['host_port'],    'icon': 'api'},
    SVC_CMDLINE['container_name']:     {'service': SVC_CMDLINE['label'],     'port': SVC_CMDLINE['host_port'],     'icon': 'cli'},
    DB_CONTAINER:                      {'service': f'BEnd DB Service (MariaDB)', 'port': DB_PORT,                  'icon': 'db'},
    SVC_MSG_QUEUE['container_name']:   {'service': SVC_MSG_QUEUE['label'],   'port': SVC_MSG_QUEUE['host_port'],   'icon': 'msg'},
    SVC_FILE_STORAGE['container_name']:{'service': SVC_FILE_STORAGE['label'],'port': SVC_FILE_STORAGE['host_port'],'icon': 'file'},
    SVC_AWS['container_name']:         {'service': SVC_AWS['label'],         'port': SVC_AWS['host_port'],         'icon': 'aws'},
    GW_CONTAINER:                      {'service': _gw.get('label', 'CC Gateway Engine (LB)'), 'port': GW_PORT,   'icon': 'gateway'},
}

# ── Gateway Endpoints (host-side URLs built from deployment.json) ─────
def _ep_url(svc):
    return f'http://{svc["host"]}:{svc["host_port"]}'

GATEWAY_ENDPOINTS = {
    'rest-service':  {'url': _ep_url(SVC_REST_API),    'container': SVC_REST_API['container_name'],    'label': SVC_REST_API['label'],    'prefix': 'API'},
    'cli-service':   {'url': _ep_url(SVC_CMDLINE),     'container': SVC_CMDLINE['container_name'],     'label': SVC_CMDLINE['label'],     'prefix': 'CMD'},
    'db-service':    {'url': f'http://{DB_HOST}:{DB_PORT}', 'container': DB_CONTAINER,                 'label': 'DB Service (MariaDB)',   'prefix': 'DB'},
    'file-service':  {'url': _ep_url(SVC_FILE_STORAGE), 'container': SVC_FILE_STORAGE['container_name'],'label': SVC_FILE_STORAGE['label'],'prefix': 'FILE'},
    'msg-service':   {'url': _ep_url(SVC_MSG_QUEUE),   'container': SVC_MSG_QUEUE['container_name'],   'label': SVC_MSG_QUEUE['label'],   'prefix': 'MSG'},
    'aws-service':   {'url': _ep_url(SVC_AWS),         'container': SVC_AWS['container_name'],         'label': SVC_AWS['label'],         'prefix': 'AWS'},
}

GATEWAY_PREFIX_MAP = {ep['prefix']: key for key, ep in GATEWAY_ENDPOINTS.items()}

BEND_API_BASE = _ep_url(SVC_REST_API)

# ── Command Catalog ───────────────────────────────────────────────────
CMD_CATALOG_FILE = os.path.join(APP_DIR, 'cmd_catalog.json')

# ── BEnd API Catalog ──────────────────────────────────────────────────
BEND_API_CATALOG = [
    {
        'id': 'register',
        'name': 'Register User',
        'method': 'POST',
        'path': '/api/users/register',
        'description': 'Create a new user account',
        'auth': False,
        'body': {
            'username': {'type': 'string', 'required': True, 'example': 'john.doe'},
            'email':    {'type': 'string', 'required': True, 'example': 'john@example.com'},
            'password': {'type': 'string', 'required': True, 'example': 'SecurePass1!'},
        },
    },
    {
        'id': 'login',
        'name': 'Login',
        'method': 'POST',
        'path': '/api/users/login',
        'description': 'Authenticate and receive a JWT token',
        'auth': False,
        'body': {
            'email':    {'type': 'string', 'required': True, 'example': 'john@example.com'},
            'password': {'type': 'string', 'required': True, 'example': 'SecurePass1!'},
        },
    },
    {
        'id': 'edit',
        'name': 'Edit User',
        'method': 'POST',
        'path': '/api/users/edit',
        'description': 'Update user profile (requires JWT token)',
        'auth': True,
        'body': {
            'userID':   {'type': 'string', 'required': True, 'example': '1'},
            'username': {'type': 'string', 'required': True, 'example': 'john.updated'},
            'email':    {'type': 'string', 'required': True, 'example': 'john@example.com'},
        },
    },
    {
        'id': 'logout',
        'name': 'Logout',
        'method': 'POST',
        'path': '/api/users/logout',
        'description': 'Revoke JWT token and logout',
        'auth': True,
        'body': {},
    },
    {
        'id': 'github_oauth',
        'name': 'GitHub OAuth',
        'method': 'GET',
        'path': '/api/sessions/oauth/github/',
        'description': 'Initiate GitHub OAuth login flow',
        'auth': False,
        'body': {},
    },
]

FILE_STORAGE_DIR = os.path.join(APP_DIR, 'file_storage')
os.makedirs(FILE_STORAGE_DIR, exist_ok=True)

# ── AD / LDAP Configuration ──────────────────────────────────────────
AD_CONFIG_FILE = os.path.join(APP_DIR, '.ad_config.json')
AD_CACHE_FILE = os.path.join(APP_DIR, '.ad_users_cache.json')

# ── SAML / OIDC Configuration Files ─────────────────────────────────
SAML_CONFIG_FILE = os.path.join(APP_DIR, 'saml', 'saml_config.json')

AD_USER_ATTRIBUTES = [
    'sAMAccountName', 'cn', 'displayName', 'givenName', 'sn', 'name',
    'mail', 'userPrincipalName', 'department', 'title', 'description',
    'company', 'distinguishedName', 'userAccountControl', 'whenCreated',
    'whenChanged', 'lastLogon', 'memberOf', 'primaryGroupID',
]

# ── PID Lock ──────────────────────────────────────────────────────────
PID_FILE = os.path.join(PID_DIR, 'dashboard.pid')
