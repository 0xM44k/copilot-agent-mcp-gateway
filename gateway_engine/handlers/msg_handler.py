"""CC Gateway Engine — MSG Handler.

Handles MSG: prefix messages by proxying operations to the
Message Queue container (send, receive, peek, ack, purge, etc.).
"""

import json
import logging
import time
import urllib.request
import urllib.error

from helpers import log_gateway_request

from .base_handler import BaseHandler

logger = logging.getLogger(__name__)


class MsgHandler(BaseHandler):
    """Proxy message queue operations through the gateway."""

    def handle(self, prefix, req_body, message, ep, payload, gw_start, remote_addr):
        """Proxy message queue operations to the MSG Queue container."""
        msg_user, _ = self.extract_user(payload)
        cmd = req_body.strip() if req_body else 'status'
        cmd_lower = cmd.lower()
        base_url = ep['url']

        def _flow(elapsed, status=200):
            return {'ingress': {'prefix': 'MSG', 'message': message},
                    'gateway': {'resolved_service': ep['label'], 'resolved_url': base_url,
                                'authenticated_as': msg_user},
                    'egress': {'status': status, 'time_ms': elapsed}}

        try:
            if cmd_lower in ('status', 'info'):
                url = base_url + '/api/status'
                method = 'GET'
                body_data = None

            elif cmd_lower.startswith('send '):
                rest = cmd[5:].strip()
                queue_name = 'inbound'
                if ':' in rest.split('|')[0] and not rest.startswith('http'):
                    queue_part, _, rest = rest.partition(':')
                    queue_name = queue_part.strip() or 'inbound'
                if '|' in rest:
                    subject, _, body_text = rest.partition('|')
                else:
                    subject = rest
                    body_text = ''
                priority = 'normal'
                for p in ('urgent', 'high', 'low'):
                    if f'[{p}]' in subject.lower():
                        priority = p
                        subject = subject.replace(f'[{p}]', '').replace(f'[{p.upper()}]', '').strip()
                url = base_url + '/api/send'
                method = 'POST'
                body_data = {'queue': queue_name, 'subject': subject.strip(),
                             'body': body_text.strip(), 'priority': priority,
                             'sender': msg_user}

            elif cmd_lower.startswith(('receive', 'get', 'peek')):
                parts = cmd.split()
                queue_name = parts[1] if len(parts) > 1 and not parts[1].isdigit() else 'inbound'
                limit = int(parts[-1]) if len(parts) > 1 and parts[-1].isdigit() else 10
                peek = 'true' if cmd_lower.startswith('peek') else 'false'
                url = base_url + f'/api/receive?queue={queue_name}&limit={limit}&peek={peek}'
                method = 'GET'
                body_data = None

            elif cmd_lower.startswith(('process ', 'ack ')):
                msg_id = cmd.split()[-1] if len(cmd.split()) > 1 else '0'
                url = base_url + '/api/ack'
                method = 'POST'
                body_data = {'id': int(msg_id)}

            elif cmd_lower.startswith('purge'):
                queue_name = cmd.split()[1] if len(cmd.split()) > 1 else 'inbound'
                url = base_url + '/api/purge'
                method = 'POST'
                body_data = {'queue': queue_name}

            elif cmd_lower == 'depth':
                url = base_url + '/api/depth'
                method = 'GET'
                body_data = None

            elif cmd_lower == 'archive':
                url = base_url + '/api/archive'
                method = 'GET'
                body_data = None

            else:
                elapsed = int((time.time() - gw_start) * 1000)
                return {'ok': False, 'status': 400, 'time_ms': elapsed,
                        'body': f'Unknown MSG command: {cmd}. Available: status, send [queue:]<subject> | <body>, receive [queue] [limit], peek [queue], ack <id>, purge [queue], depth, archive'}

            headers = {'Content-Type': 'application/json',
                       'Host': self.host_header(base_url)}
            data = json.dumps(body_data).encode() if body_data else None
            req = urllib.request.Request(url, data=data, headers=headers, method=method)
            resp = urllib.request.urlopen(req, timeout=10)
            elapsed = int((time.time() - gw_start) * 1000)
            resp_body = json.loads(resp.read().decode())
            log_gateway_request(msg_user, 'MSG', cmd, 'ok', remote_addr)
            return {'ok': True, 'user': msg_user, 'status': resp.status,
                    'time_ms': elapsed, 'flow': _flow(elapsed, resp.status),
                    'body': resp_body}
        except urllib.error.HTTPError as e:
            elapsed = int((time.time() - gw_start) * 1000)
            try:
                err_body = json.loads(e.read().decode())
            except Exception:
                err_body = str(e)
            log_gateway_request(msg_user, 'MSG', cmd, 'error', remote_addr)
            return {'ok': False, 'user': msg_user, 'status': e.code,
                    'time_ms': elapsed, 'flow': _flow(elapsed, e.code),
                    'body': err_body}
        except Exception as e:
            elapsed = int((time.time() - gw_start) * 1000)
            log_gateway_request(msg_user, 'MSG', req_body, 'error', remote_addr)
            return {'ok': False, 'status': 0, 'time_ms': elapsed, 'body': str(e)}
