#!/usr/bin/env python3
"""
AWS Service (BEnd_AWS_Svcs)
Flask REST API wrapping boto3 for S3, EC2, IAM, and STS operations.
Authenticated via JWT (same svc account pattern as BEnd_API_Svcs).
"""

from flask import Flask, request, jsonify, send_file
from flask_cors import CORS
import os
import sys
import logging
import configparser
import tempfile
from datetime import datetime, timedelta

import jwt
import boto3
from botocore.exceptions import ClientError, NoCredentialsError

# ── Config ───────────────────────────────────────────────────────────
JWT_SECRET = os.getenv('JWT_SECRET', 'cloud-connector-secret-key-2024')
AWS_CREDS_FILE = os.getenv('AWS_CREDENTIALS_FILE', '/app/credentials')
AWS_DEFAULT_REGION = os.getenv('AWS_DEFAULT_REGION', 'us-east-1')
DEFAULT_BUCKET = os.getenv('DEFAULT_BUCKET', 'agsstagingbucket')
PORT = int(os.getenv('PORT', 9486))

# ── Logging ──────────────────────────────────────────────────────────
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# ── Flask App ────────────────────────────────────────────────────────
app = Flask(__name__)
CORS(app)


# ── JWT Auth ─────────────────────────────────────────────────────────
def validate_jwt_token(token):
    try:
        return jwt.decode(token, JWT_SECRET, algorithms=['HS256'])
    except (jwt.ExpiredSignatureError, jwt.InvalidTokenError):
        return None


def require_auth(f):
    """Decorator to require JWT authentication."""
    def decorated_function(*args, **kwargs):
        auth_header = request.headers.get('Authorization')
        if not auth_header or not auth_header.startswith('Bearer '):
            return jsonify({'error': 'Authentication required'}), 401
        token = auth_header.split(' ')[1]
        payload = validate_jwt_token(token)
        if not payload:
            return jsonify({'error': 'Invalid or expired token'}), 401
        request.user_email = payload.get('email', '')
        return f(*args, **kwargs)
    decorated_function.__name__ = f.__name__
    return decorated_function


# ── AWS Session Factory ──────────────────────────────────────────────
_aws_session = None


def get_aws_session():
    """Create or return cached boto3 Session from credentials file."""
    global _aws_session
    if _aws_session:
        return _aws_session

    cfg = configparser.ConfigParser()
    cfg.read(AWS_CREDS_FILE)
    profile = 'default'
    ak = cfg.get(profile, 'aws_access_key_id', fallback=None)
    sk = cfg.get(profile, 'aws_secret_access_key', fallback=None)
    st = cfg.get(profile, 'aws_session_token', fallback=None)
    region = cfg.get(profile, 'region', fallback=AWS_DEFAULT_REGION)

    _aws_session = boto3.Session(
        aws_access_key_id=ak,
        aws_secret_access_key=sk,
        aws_session_token=st,
        region_name=region,
    )
    return _aws_session


def s3_client():
    return get_aws_session().client('s3')


def ec2_client(region=None):
    sess = get_aws_session()
    if region and region != sess.region_name:
        return boto3.Session(
            aws_access_key_id=sess.get_credentials().access_key,
            aws_secret_access_key=sess.get_credentials().secret_key,
            aws_session_token=sess.get_credentials().token,
            region_name=region,
        ).client('ec2')
    return sess.client('ec2')


def iam_client():
    return get_aws_session().client('iam')


def sts_client():
    return get_aws_session().client('sts')


# ── Login (svc account) ─────────────────────────────────────────────
SVC_ACCOUNTS = {
    'svcacct_pos@cc.com': 'SvcAcct2024!',
    'svcacct_aws@cc.com': 'SvcAcct2024!',
}


@app.route('/api/login', methods=['POST'])
def login():
    """Authenticate svc account and return JWT."""
    data = request.get_json(silent=True) or {}
    email = data.get('email', '')
    password = data.get('password', '')

    if not email or not password:
        return jsonify({'error': 'Email and password required'}), 400

    if SVC_ACCOUNTS.get(email) != password:
        return jsonify({'error': 'Invalid credentials'}), 401

    token = jwt.encode({
        'email': email,
        'service': 'BEnd_AWS_Svcs',
        'exp': datetime.utcnow() + timedelta(hours=24),
    }, JWT_SECRET, algorithm='HS256')

    return jsonify({'success': True, 'token': token})


# ── Health ───────────────────────────────────────────────────────────
@app.route('/health')
def health():
    """Health check — verifies boto3 can create a session."""
    try:
        sess = get_aws_session()
        region = sess.region_name
        return jsonify({'status': 'healthy', 'service': 'BEnd_AWS_Svcs', 'region': region})
    except Exception as e:
        return jsonify({'status': 'unhealthy', 'error': str(e)}), 500


# ══════════════════════════════════════════════════════════════════════
#  STS
# ══════════════════════════════════════════════════════════════════════

@app.route('/api/aws/sts/identity')
@require_auth
def aws_sts_identity():
    """Get caller identity — account, ARN, user ID."""
    try:
        ident = sts_client().get_caller_identity()
        return jsonify({
            'ok': True,
            'account': ident.get('Account'),
            'arn': ident.get('Arn'),
            'user_id': ident.get('UserId'),
            'region': get_aws_session().region_name,
        })
    except Exception as e:
        return jsonify({'ok': False, 'error': str(e)}), 500


# ══════════════════════════════════════════════════════════════════════
#  S3
# ══════════════════════════════════════════════════════════════════════

@app.route('/api/aws/s3/buckets')
@require_auth
def aws_s3_buckets():
    """List all S3 buckets."""
    try:
        resp = s3_client().list_buckets()
        buckets = [{'name': b['Name'], 'created': b['CreationDate'].isoformat()}
                   for b in resp.get('Buckets', [])]
        return jsonify({'ok': True, 'buckets': buckets, 'count': len(buckets)})
    except Exception as e:
        return jsonify({'ok': False, 'error': str(e)}), 500


@app.route('/api/aws/s3/objects')
@require_auth
def aws_s3_objects():
    """List objects in a bucket under prefix."""
    bucket = request.args.get('bucket', DEFAULT_BUCKET)
    prefix = request.args.get('prefix', '')
    max_keys = min(int(request.args.get('max_keys', 200)), 1000)
    try:
        paginator = s3_client().get_paginator('list_objects_v2')
        objects = []
        for page in paginator.paginate(Bucket=bucket, Prefix=prefix,
                                       PaginationConfig={'MaxItems': max_keys}):
            for obj in page.get('Contents', []):
                objects.append({
                    'key': obj['Key'],
                    'size': obj.get('Size', 0),
                    'last_modified': obj['LastModified'].isoformat() if hasattr(obj.get('LastModified', ''), 'isoformat') else str(obj.get('LastModified', '')),
                })
        return jsonify({'ok': True, 'objects': objects, 'bucket': bucket,
                        'prefix': prefix, 'count': len(objects)})
    except Exception as e:
        return jsonify({'ok': False, 'error': str(e)}), 500


@app.route('/api/aws/s3/download')
@require_auth
def aws_s3_download():
    """Download a file from S3."""
    bucket = request.args.get('bucket', DEFAULT_BUCKET)
    key = request.args.get('key', '')
    if not key or '..' in key:
        return jsonify({'ok': False, 'error': 'Invalid key'}), 400
    try:
        with tempfile.NamedTemporaryFile(delete=False, suffix='_' + os.path.basename(key)) as tmp:
            s3_client().download_file(bucket, key, tmp.name)
            tmp_path = tmp.name
        filename = os.path.basename(key) or 'download'
        return send_file(tmp_path, as_attachment=True, download_name=filename)
    except Exception as e:
        return jsonify({'ok': False, 'error': str(e)}), 500


@app.route('/api/aws/s3/upload', methods=['POST'])
@require_auth
def aws_s3_upload():
    """Upload a file to S3. Accepts multipart form data."""
    bucket = request.form.get('bucket', DEFAULT_BUCKET)
    key = request.form.get('key', '')
    file = request.files.get('file')
    if not file or not key:
        return jsonify({'ok': False, 'error': 'file and key required'}), 400
    try:
        s3_client().upload_fileobj(file, bucket, key)
        return jsonify({'ok': True, 'bucket': bucket, 'key': key})
    except Exception as e:
        return jsonify({'ok': False, 'error': str(e)}), 500


@app.route('/api/aws/s3/delete', methods=['POST'])
@require_auth
def aws_s3_delete():
    """Delete objects from S3."""
    data = request.get_json(silent=True) or {}
    bucket = data.get('bucket', DEFAULT_BUCKET)
    keys = data.get('keys', [])
    if not keys:
        return jsonify({'ok': False, 'error': 'No keys specified'}), 400
    results = []
    deleted = 0
    for key in keys:
        try:
            s3_client().delete_object(Bucket=bucket, Key=key)
            results.append({'key': key, 'ok': True})
            deleted += 1
        except Exception as e:
            results.append({'key': key, 'ok': False, 'error': str(e)})
    return jsonify({'ok': True, 'results': results, 'deleted': deleted, 'total': len(keys)})


# ══════════════════════════════════════════════════════════════════════
#  EC2
# ══════════════════════════════════════════════════════════════════════

def _fmt_instance(inst):
    """Format EC2 instance dict for JSON response."""
    name = ''
    for tag in inst.get('Tags', []):
        if tag['Key'] == 'Name':
            name = tag['Value']
    return {
        'instance_id': inst['InstanceId'],
        'name': name,
        'type': inst.get('InstanceType', ''),
        'state': inst.get('State', {}).get('Name', ''),
        'public_ip': inst.get('PublicIpAddress', ''),
        'private_ip': inst.get('PrivateIpAddress', ''),
        'az': inst.get('Placement', {}).get('AvailabilityZone', ''),
        'launch_time': inst['LaunchTime'].isoformat() if hasattr(inst.get('LaunchTime', ''), 'isoformat') else '',
        'image_id': inst.get('ImageId', ''),
        'vpc_id': inst.get('VpcId', ''),
        'subnet_id': inst.get('SubnetId', ''),
        'key_name': inst.get('KeyName', ''),
    }


@app.route('/api/aws/ec2/instances')
@require_auth
def aws_ec2_instances():
    """List all EC2 instances."""
    region = request.args.get('region')
    try:
        ec2 = ec2_client(region)
        resp = ec2.describe_instances()
        instances = []
        for res in resp.get('Reservations', []):
            for inst in res.get('Instances', []):
                instances.append(_fmt_instance(inst))
        return jsonify({'ok': True, 'instances': instances, 'count': len(instances),
                        'region': region or get_aws_session().region_name})
    except Exception as e:
        return jsonify({'ok': False, 'error': str(e)}), 500


@app.route('/api/aws/ec2/describe')
@require_auth
def aws_ec2_describe():
    """Describe a single EC2 instance."""
    instance_id = request.args.get('instance_id', '')
    region = request.args.get('region')
    if not instance_id:
        return jsonify({'ok': False, 'error': 'instance_id required'}), 400
    try:
        ec2 = ec2_client(region)
        resp = ec2.describe_instances(InstanceIds=[instance_id])
        for res in resp.get('Reservations', []):
            for inst in res.get('Instances', []):
                return jsonify({'ok': True, 'instance': _fmt_instance(inst)})
        return jsonify({'ok': False, 'error': 'Instance not found'}), 404
    except Exception as e:
        return jsonify({'ok': False, 'error': str(e)}), 500


@app.route('/api/aws/ec2/start', methods=['POST'])
@require_auth
def aws_ec2_start():
    """Start EC2 instance(s)."""
    data = request.get_json(silent=True) or {}
    ids = data.get('instance_ids', [])
    region = data.get('region')
    if not ids:
        return jsonify({'ok': False, 'error': 'instance_ids required'}), 400
    try:
        resp = ec2_client(region).start_instances(InstanceIds=ids)
        changes = [{'id': s['InstanceId'], 'prev': s['PreviousState']['Name'],
                     'current': s['CurrentState']['Name']}
                   for s in resp.get('StartingInstances', [])]
        return jsonify({'ok': True, 'changes': changes})
    except Exception as e:
        return jsonify({'ok': False, 'error': str(e)}), 500


@app.route('/api/aws/ec2/stop', methods=['POST'])
@require_auth
def aws_ec2_stop():
    """Stop EC2 instance(s)."""
    data = request.get_json(silent=True) or {}
    ids = data.get('instance_ids', [])
    region = data.get('region')
    if not ids:
        return jsonify({'ok': False, 'error': 'instance_ids required'}), 400
    try:
        resp = ec2_client(region).stop_instances(InstanceIds=ids)
        changes = [{'id': s['InstanceId'], 'prev': s['PreviousState']['Name'],
                     'current': s['CurrentState']['Name']}
                   for s in resp.get('StoppingInstances', [])]
        return jsonify({'ok': True, 'changes': changes})
    except Exception as e:
        return jsonify({'ok': False, 'error': str(e)}), 500


@app.route('/api/aws/ec2/regions')
@require_auth
def aws_ec2_regions():
    """List available EC2 regions."""
    try:
        resp = ec2_client().describe_regions()
        regions = [{'name': r['RegionName'], 'endpoint': r['Endpoint']}
                   for r in resp.get('Regions', [])]
        return jsonify({'ok': True, 'regions': regions, 'count': len(regions)})
    except Exception as e:
        return jsonify({'ok': False, 'error': str(e)}), 500


# ══════════════════════════════════════════════════════════════════════
#  IAM
# ══════════════════════════════════════════════════════════════════════

@app.route('/api/aws/iam/users')
@require_auth
def aws_iam_users():
    """List IAM users."""
    try:
        paginator = iam_client().get_paginator('list_users')
        users = []
        for page in paginator.paginate(PaginationConfig={'MaxItems': 200}):
            for u in page.get('Users', []):
                users.append({
                    'username': u['UserName'],
                    'user_id': u['UserId'],
                    'arn': u['Arn'],
                    'created': u['CreateDate'].isoformat() if hasattr(u.get('CreateDate', ''), 'isoformat') else '',
                    'password_last_used': u['PasswordLastUsed'].isoformat() if hasattr(u.get('PasswordLastUsed', ''), 'isoformat') else '',
                })
        return jsonify({'ok': True, 'users': users, 'count': len(users)})
    except Exception as e:
        return jsonify({'ok': False, 'error': str(e)}), 500


@app.route('/api/aws/iam/roles')
@require_auth
def aws_iam_roles():
    """List IAM roles."""
    try:
        paginator = iam_client().get_paginator('list_roles')
        roles = []
        for page in paginator.paginate(PaginationConfig={'MaxItems': 200}):
            for r in page.get('Roles', []):
                roles.append({
                    'role_name': r['RoleName'],
                    'role_id': r['RoleId'],
                    'arn': r['Arn'],
                    'created': r['CreateDate'].isoformat() if hasattr(r.get('CreateDate', ''), 'isoformat') else '',
                    'description': r.get('Description', ''),
                })
        return jsonify({'ok': True, 'roles': roles, 'count': len(roles)})
    except Exception as e:
        return jsonify({'ok': False, 'error': str(e)}), 500


@app.route('/api/aws/iam/policies')
@require_auth
def aws_iam_policies():
    """List attached IAM policies (customer-managed only)."""
    try:
        paginator = iam_client().get_paginator('list_policies')
        policies = []
        for page in paginator.paginate(Scope='Local', PaginationConfig={'MaxItems': 200}):
            for p in page.get('Policies', []):
                policies.append({
                    'policy_name': p['PolicyName'],
                    'policy_id': p['PolicyId'],
                    'arn': p['Arn'],
                    'created': p['CreateDate'].isoformat() if hasattr(p.get('CreateDate', ''), 'isoformat') else '',
                    'attachment_count': p.get('AttachmentCount', 0),
                    'description': p.get('Description', ''),
                })
        return jsonify({'ok': True, 'policies': policies, 'count': len(policies)})
    except Exception as e:
        return jsonify({'ok': False, 'error': str(e)}), 500


@app.route('/api/aws/iam/account')
@require_auth
def aws_iam_account():
    """Get IAM account summary."""
    try:
        resp = iam_client().get_account_summary()
        summary = resp.get('SummaryMap', {})
        return jsonify({'ok': True, 'summary': summary})
    except Exception as e:
        return jsonify({'ok': False, 'error': str(e)}), 500


# ── Main ─────────────────────────────────────────────────────────────
if __name__ == '__main__':
    logger.info(f'BEnd_AWS_Svcs starting on port {PORT}')
    app.run(host='0.0.0.0', port=PORT, debug=False)
