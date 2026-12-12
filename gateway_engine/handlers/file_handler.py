"""CC Gateway Engine — File Handler.

Handles FILE: prefix messages by proxying operations to the
File Storage container (list, upload, read, delete, info).
"""

import json
import logging
import time
import urllib.error

from helpers import log_gateway_request

from .base_handler import BaseHandler

logger = logging.getLogger(__name__)


class FileHandler(BaseHandler):
    """Proxy file operations through the gateway."""

    def handle(self, prefix, req_body, message, ep, payload, gw_start, remote_addr):
        """Proxy file operations to the File Storage container."""
        file_user, _ = self.extract_user(payload)
        cmd = req_body.strip().lower() if req_body else 'list'
        base_url = ep['url']

        def _flow(elapsed, status=200):
            return {'ingress': {'prefix': 'FILE', 'message': message},
                    'gateway': {'resolved_service': ep['label'], 'resolved_url': base_url,
                                'authenticated_as': file_user},
                    'egress': {'status': status, 'time_ms': elapsed}}

        try:
            if cmd == 'list':
                url = base_url + '/api/list'
                method = 'GET'
                body_data = None
            elif cmd.startswith('upload '):
                parts = req_body.strip().split(None, 2)
                fname = parts[1] if len(parts) > 1 else f'file_{int(time.time())}.txt'
                content = parts[2] if len(parts) > 2 else ''
                url = base_url + '/api/upload'
                method = 'POST'
                body_data = {'filename': fname, 'content': content}
            elif cmd.startswith(('read ', 'download ', 'get ')):
                fname = req_body.strip().split(None, 1)[1] if ' ' in req_body else ''
                url = base_url + '/api/read/' + fname
                method = 'GET'
                body_data = None
            elif cmd.startswith(('delete ', 'rm ')):
                fname = req_body.strip().split(None, 1)[1] if ' ' in req_body else ''
                url = base_url + '/api/delete/' + fname
                method = 'POST'
                body_data = None
            elif cmd in ('info', 'status'):
                url = base_url + '/api/info'
                method = 'GET'
                body_data = None
            else:
                elapsed = int((time.time() - gw_start) * 1000)
                return {'ok': False, 'status': 400, 'time_ms': elapsed,
                        'body': f'Unknown FILE command: {cmd}. Available: list, upload <name> <content>, read <name>, delete <name>, info'}

            headers = {'Content-Type': 'application/json',
                       'Host': self.host_header(base_url)}
            data = json.dumps(body_data).encode() if body_data else None
            import urllib.request
            req = urllib.request.Request(url, data=data, headers=headers, method=method)
            resp = urllib.request.urlopen(req, timeout=10)
            elapsed = int((time.time() - gw_start) * 1000)
            resp_body = json.loads(resp.read().decode())
            log_gateway_request(file_user, 'FILE', cmd, 'ok', remote_addr)
            return {'ok': True, 'user': file_user, 'status': resp.status,
                    'time_ms': elapsed, 'flow': _flow(elapsed, resp.status),
                    'body': resp_body}
        except urllib.error.HTTPError as e:
            elapsed = int((time.time() - gw_start) * 1000)
            try:
                err_body = json.loads(e.read().decode())
            except Exception:
                err_body = str(e)
            log_gateway_request(file_user, 'FILE', cmd, 'error', remote_addr)
            return {'ok': False, 'user': file_user, 'status': e.code,
                    'time_ms': elapsed, 'flow': _flow(elapsed, e.code),
                    'body': err_body}
        except Exception as e:
            elapsed = int((time.time() - gw_start) * 1000)
            log_gateway_request(file_user, 'FILE', req_body, 'error', remote_addr)
            return {'ok': False, 'status': 0, 'time_ms': elapsed, 'body': str(e)}
