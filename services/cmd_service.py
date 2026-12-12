"""SupplierChangeCoPilot — Command Execution Service.

Manages the command catalog for BEnd_CmdLine_Svcs and proxies
shell command execution to containers via docker exec.

Class:
    CmdService — Command catalog and container execution.
"""

import json
import os
import time

from config import CMD_CATALOG_FILE
from utils.helpers import log_gateway_request


class CmdService:
    """Command catalog and docker exec proxy service.

    Args:
        docker_service: DockerService instance (provides run_docker).
    """

    def __init__(self, docker_service):
        self._docker = docker_service

    def get_catalog(self):
        """Return the command catalog from cmd_catalog.json.

        Returns:
            dict with 'ok' and 'commands' or 'error' keys.
        """
        if not os.path.exists(CMD_CATALOG_FILE):
            return {'ok': False, 'error': 'cmd_catalog.json not found'}
        with open(CMD_CATALOG_FILE) as f:
            catalog = json.load(f)
        return {'ok': True, 'commands': catalog}

    def execute(self, container, command, args, remote_addr=''):
        """Execute a command inside a container via docker exec.

        Args:
            container: Container name (default: BEnd_CmdLine_Svcs).
            command: Command to execute.
            args: Additional arguments.
            remote_addr: Client IP for audit logging.

        Returns:
            dict with execution result.
        """
        if not command:
            return {'ok': False, 'error': 'No command specified'}

        full_cmd = command
        if args:
            full_cmd = command + ' ' + args

        start = time.time()
        ok, output = self._docker.run_docker(
            'exec', container, 'sh', '-c', full_cmd, timeout=30)
        elapsed = int((time.time() - start) * 1000)

        prefix = 'CMD' if container == 'BEnd_CmdLine_Svcs' \
            else 'DB' if container == 'BEnd_DB_Svcs' else 'API'
        log_gateway_request('admin', prefix, full_cmd,
                            'ok' if ok else 'fail', remote_addr)

        return {
            'ok': ok,
            'output': output,
            'command': full_cmd,
            'container': container,
            'time_ms': elapsed,
        }
