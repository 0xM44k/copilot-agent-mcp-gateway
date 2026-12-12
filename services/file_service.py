"""SupplierChangeCoPilot — File Storage Service.

Proxies file storage operations (list, upload, read, delete, info)
to the BEnd_File_Svcs container via HTTP.

Class:
    FileService — File storage proxy operations.
"""

import json
import logging
import time
import urllib.request
import urllib.error

from config import GATEWAY_ENDPOINTS
from utils.helpers import log_gateway_request

logger = logging.getLogger(__name__)


class FileService:
    """File storage proxy service.

    Routes requests to the BEnd_File_Svcs container's REST API.
    """

    def __init__(self):
        ep = GATEWAY_ENDPOINTS.get('file-service', {})
        self._base_url = ep['url']

    def _request(self, method, path, body=None, timeout=10):
        """Send HTTP request to FILE container.

        Args:
            method: HTTP method.
            path: URL path (e.g. /api/list).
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

    def list_files(self):
        """List all files in storage.

        Returns:
            dict with files list and count.
        """
        _, data = self._request('GET', '/api/list')
        return data

    def upload(self, filename, content):
        """Upload a file.

        Args:
            filename: Name for the file.
            content: File content string.

        Returns:
            dict with upload result.
        """
        _, data = self._request('POST', '/api/upload', {
            'filename': filename,
            'content': content,
        })
        return data

    def read(self, filename):
        """Read a file's content.

        Args:
            filename: Name of file to read.

        Returns:
            dict with file content and metadata.
        """
        _, data = self._request('GET', f'/api/read/{filename}')
        return data

    def delete(self, filename):
        """Delete a file.

        Args:
            filename: Name of file to delete.

        Returns:
            dict with delete result.
        """
        _, data = self._request('POST', f'/api/delete/{filename}')
        return data

    def info(self):
        """Return storage stats (total files, total size).

        Returns:
            dict with storage info.
        """
        _, data = self._request('GET', '/api/info')
        return data

    def health(self):
        """Check container health.

        Returns:
            dict with health status.
        """
        _, data = self._request('GET', '/health')
        return data
