"""SupplierChangeCoPilot — Message Queue Service.

Proxies message queue operations (send, receive, peek, ack, purge,
status, depth, archive) to the BEnd_Msg_Svcs container via HTTP.

Class:
    MsgService — Message queue proxy operations.
"""

import json
import logging
import time
import urllib.request
import urllib.error

from config import GATEWAY_ENDPOINTS
from utils.helpers import log_gateway_request

logger = logging.getLogger(__name__)


class MsgService:
    """Message queue proxy service.

    Routes requests to the BEnd_Msg_Svcs container's REST API.
    """

    def __init__(self):
        ep = GATEWAY_ENDPOINTS.get('msg-service', {})
        self._base_url = ep['url']

    def _request(self, method, path, body=None, timeout=10):
        """Send HTTP request to MSG container.

        Args:
            method: HTTP method.
            path: URL path (e.g. /api/status).
            body: Request body dict (for POST).
            timeout: Request timeout seconds.

        Returns:
            (status_code, response_dict)
        """
        url = self._base_url + path
        headers = {'Content-Type': 'application/json'}
        data = json.dumps(body).encode() if body else None
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        resp = urllib.request.urlopen(req, timeout=timeout)
        return resp.status, json.loads(resp.read().decode())

    def status(self):
        """Return queue status (depths, message counts).

        Returns:
            dict with queue info.
        """
        _, data = self._request('GET', '/api/status')
        return data

    def depth(self):
        """Return queue depths (lightweight).

        Returns:
            dict with inbound/outbound depths.
        """
        _, data = self._request('GET', '/api/depth')
        return data

    def send(self, queue, subject, body='', priority='normal', sender='anonymous'):
        """Send a message to a queue.

        Args:
            queue: Queue name (inbound or outbound).
            subject: Message subject.
            body: Message body.
            priority: low/normal/high/urgent.
            sender: Sender identifier.

        Returns:
            dict with sent message details.
        """
        _, data = self._request('POST', '/api/send', {
            'queue': queue,
            'subject': subject,
            'body': body,
            'priority': priority,
            'sender': sender,
        })
        return data

    def receive(self, queue='inbound', limit=1, peek=False):
        """Receive (dequeue) or peek messages from a queue.

        Args:
            queue: Queue name.
            limit: Max messages to retrieve.
            peek: If True, don't remove from queue.

        Returns:
            dict with messages list.
        """
        path = f'/api/receive?queue={queue}&limit={limit}&peek={"true" if peek else "false"}'
        _, data = self._request('GET', path)
        return data

    def ack(self, message_id):
        """Acknowledge a message by ID.

        Args:
            message_id: Message ID to acknowledge.

        Returns:
            dict with ack result.
        """
        _, data = self._request('POST', '/api/ack', {'id': int(message_id)})
        return data

    def purge(self, queue='inbound'):
        """Purge all messages from a queue.

        Args:
            queue: Queue name to purge.

        Returns:
            dict with purge result.
        """
        _, data = self._request('POST', '/api/purge', {'queue': queue})
        return data

    def archive(self, limit=50):
        """Return acknowledged message archive.

        Args:
            limit: Max entries to return.

        Returns:
            dict with archive entries.
        """
        _, data = self._request('GET', f'/api/archive?limit={limit}')
        return data

    def health(self):
        """Check container health.

        Returns:
            dict with health status.
        """
        _, data = self._request('GET', '/health')
        return data
