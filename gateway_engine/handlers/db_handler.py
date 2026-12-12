"""CC Gateway Engine — DB Handler.

Handles DB: prefix messages by executing SQL queries against the
MariaDB container via pymysql.
"""

import logging
import socket
import time

import pymysql

from config import DB_HOST, DB_PORT, DB_USER, DB_PASSWORD, DB_NAME
from helpers import log_gateway_request

from .base_handler import BaseHandler

logger = logging.getLogger(__name__)


class DBHandler(BaseHandler):
    """Execute SQL queries through the gateway."""

    def check_health(self, timeout=3):
        """Check MariaDB with an authenticated ping.

        A raw TCP connect is closed before login, and MariaDB logs that as
        an aborted unauthenticated connection.
        """
        try:
            conn = pymysql.connect(
                host=DB_HOST, port=int(DB_PORT), user=DB_USER,
                password=DB_PASSWORD, database=DB_NAME,
                connect_timeout=timeout)
            try:
                with conn.cursor() as cur:
                    cur.execute('SELECT 1')
                    cur.fetchone()
            finally:
                conn.close()
            return True
        except Exception:
            return False

    def handle(self, prefix, req_body, message, ep, payload, gw_start, remote_addr):
        """Execute SQL query via pymysql to DB container."""
        query = req_body.strip() if req_body else 'SELECT 1'
        db_user, sso_user = self.extract_user(payload)
        if sso_user:
            logger.info("[GW] AD user %s -> DB:%s", db_user, query[:80])
        try:
            conn = pymysql.connect(
                host=DB_HOST, port=DB_PORT, user=DB_USER,
                password=DB_PASSWORD, database=DB_NAME,
                connect_timeout=5, cursorclass=pymysql.cursors.DictCursor)
            with conn:
                with conn.cursor() as cur:
                    cur.execute(query)
                    rows = cur.fetchall()
            elapsed = int((time.time() - gw_start) * 1000)
            log_gateway_request(db_user, prefix, query, 'ok', remote_addr)
            return {
                'ok': True, 'user': db_user,
                'flow': {
                    'ingress': {'prefix': prefix, 'message': message},
                    'gateway': {'resolved_service': ep['label'],
                                'resolved_url': f'{DB_HOST}:{DB_PORT}',
                                'authenticated_as': db_user},
                    'egress': {'status': 200, 'time_ms': elapsed},
                },
                'status': 200, 'time_ms': elapsed,
                'body': {'query': query, 'rows': rows, 'row_count': len(rows)},
            }
        except Exception as e:
            elapsed = int((time.time() - gw_start) * 1000)
            log_gateway_request(db_user, prefix, query, 'error', remote_addr)
            return {
                'ok': False, 'user': db_user,
                'flow': {
                    'ingress': {'prefix': prefix, 'message': message},
                    'gateway': {'resolved_service': ep['label'],
                                'resolved_url': f'{DB_HOST}:{DB_PORT}',
                                'authenticated_as': db_user},
                    'egress': {'status': 'Error', 'time_ms': elapsed},
                },
                'status': 0, 'time_ms': elapsed, 'body': str(e),
            }

    def proxy_tcp(self, ep, gw_start):
        """Proxy a TCP health check for the gateway-proxy endpoint."""
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            sock.settimeout(5)
            sock.connect((DB_HOST, DB_PORT))
            sock.close()
            elapsed = int((time.time() - gw_start) * 1000)
            return {
                'ok': True,
                'flow': {
                    'ingress': {'method': 'TCP', 'path': f':{DB_PORT}', 'service': 'db-service'},
                    'gateway': {'resolved_url': f'{DB_HOST}:{DB_PORT}', 'label': ep['label']},
                    'egress': {'status': 'TCP OK', 'time_ms': elapsed},
                },
                'status': 'TCP OK', 'time_ms': elapsed,
                'body': f'TCP connection to {ep["label"]} on {DB_HOST}:{DB_PORT} succeeded.',
            }
        except Exception as e:
            elapsed = int((time.time() - gw_start) * 1000)
            return {
                'ok': False,
                'flow': {
                    'ingress': {'method': 'TCP', 'path': f':{DB_PORT}', 'service': 'db-service'},
                    'gateway': {'resolved_url': f'{DB_HOST}:{DB_PORT}', 'label': ep['label']},
                    'egress': {'status': 'Error', 'time_ms': elapsed},
                },
                'status': 0, 'time_ms': elapsed, 'body': str(e),
            }
