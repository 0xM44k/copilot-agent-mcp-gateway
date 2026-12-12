"""SupplierChangeCoPilot — Docker Container & Compose Service.

Manages Docker container lifecycle (start/stop/restart), inspection,
log retrieval, compose project orchestration, Dockerfile listing,
schema access, service health checks, LB status, and gateway services.

Class:
    DockerService — All Docker CLI and compose operations.
"""

import datetime
import glob as glob_mod
import json
import os
import re
import subprocess
import time
import urllib.request
import urllib.error

from config import (
    APP_DIR, LOG_DIR, COMPOSE_PROJECTS, CONTAINER_INFO, COMPOSE_DIR,
    DOCKERFILES_DIR, SCHEMA_DIR, MACHINE_IP,
    SVC_REST_API, SVC_CMDLINE, SVC_MSG_QUEUE, SVC_FILE_STORAGE, SVC_AWS,
    DB_HOST, DB_PORT, DB_INTERNAL_PORT, DB_CONTAINER, DB_DOCKER_HOST,
    DB_USER, DB_PASSWORD, DB_NAME,
)


def _db_reachable(host, port, timeout=3):
    """Authenticated MariaDB ping.

    Opening the port and closing it without a login makes MariaDB log
    'Aborted connection ... unauthenticated'.
    """
    import pymysql
    conn = pymysql.connect(
        host=host, port=int(port), user=DB_USER, password=DB_PASSWORD,
        database=DB_NAME, connect_timeout=timeout)
    try:
        with conn.cursor() as cur:
            cur.execute('SELECT 1')
            cur.fetchone()
    finally:
        conn.close()


class DockerService:
    """Docker container and compose management service."""

    def run_docker(self, *args, timeout=30):
        """Run a docker CLI command and return (success, output)."""
        try:
            result = subprocess.run(
                ['docker'] + list(args),
                capture_output=True, text=True, timeout=timeout)
            if result.returncode == 0:
                return True, result.stdout.strip()
            return False, result.stderr.strip()
        except subprocess.TimeoutExpired:
            return False, 'Command timed out'
        except FileNotFoundError:
            return False, 'Docker not found'
        except Exception as e:
            return False, str(e)

    def run_compose(self, project_key, action, service=None, timeout=120):
        """Run docker compose command for a project."""
        project = COMPOSE_PROJECTS.get(project_key)
        if not project:
            return False, f'Unknown project: {project_key}'

        compose_dir = project['path']
        compose_file = project['file']

        if not os.path.exists(os.path.join(compose_dir, compose_file)):
            return False, f'Compose file not found: {compose_dir}/{compose_file}'

        cmd = ['docker', 'compose', '-f', compose_file]
        if action == 'up':
            cmd += ['up', '-d']
        elif action == 'down':
            cmd += ['down']
        elif action == 'stop':
            cmd += ['stop']
        elif action == 'start':
            cmd += ['start']
        elif action == 'restart':
            cmd += ['restart']
        elif action == 'ps':
            cmd += ['ps', '--format', 'json']
        else:
            return False, f'Unknown action: {action}'

        if service:
            cmd.append(service)

        try:
            result = subprocess.run(
                cmd, capture_output=True, text=True,
                timeout=timeout, cwd=compose_dir)
            if result.returncode == 0:
                return True, result.stdout.strip()
            return False, result.stderr.strip()
        except subprocess.TimeoutExpired:
            return False, 'Command timed out'
        except Exception as e:
            return False, str(e)

    def get_all_containers(self):
        """Get all Docker containers with status info.

        Returns:
            (containers_list, error_string)
        """
        fmt = '{{.ID}}\t{{.Names}}\t{{.Image}}\t{{.Status}}\t{{.State}}\t{{.Ports}}\t{{.CreatedAt}}'
        ok, output = self.run_docker('ps', '-a', '--format', fmt)
        if not ok:
            return [], output

        containers = []
        for line in output.split('\n'):
            if not line.strip():
                continue
            parts = line.split('\t')
            if len(parts) < 7:
                continue
            cid, name, image, status, state, ports, created = parts
            info = CONTAINER_INFO.get(name, {})
            containers.append({
                'id': cid[:12],
                'name': name,
                'image': image,
                'status': status,
                'state': state,
                'ports': ports,
                'created': created,
                'service': info.get('service', name),
                'expected_port': info.get('port'),
                'icon': info.get('icon', 'default'),
                'is_cloud_connector': name in CONTAINER_INFO,
            })

        containers.sort(key=lambda c: (not c['is_cloud_connector'], c['name']))
        return containers, None

    def get_container_health_log(self):
        """Get health status and failure reasons for all CC containers.

        Returns:
            dict with 'ok', 'containers' list (name, state, health, exit_code, error, started_at, finished_at).
        """
        cc_names = list(CONTAINER_INFO.keys())
        # Also include gateway replicas
        ok, ps_out = self.run_docker('ps', '-a', '--format', '{{.Names}}')
        if ok:
            for name in ps_out.strip().split('\n'):
                if 'cc-gateway' in name.lower() and 'engine' in name.lower():
                    cc_names.append(name.strip())

        results = []
        for name in cc_names:
            fmt = (
                '{{.State.Status}}\t{{.State.Health.Status}}\t{{.State.ExitCode}}\t'
                '{{.State.Error}}\t{{.State.StartedAt}}\t{{.State.FinishedAt}}\t'
                '{{.State.OOMKilled}}'
            )
            ok, output = self.run_docker('inspect', '--format', fmt, name)
            if ok and output.strip():
                parts = output.strip().split('\t')
                if len(parts) >= 7:
                    state, health, exit_code, error, started, finished, oom = parts
                    # Get last health check log if unhealthy
                    health_log = ''
                    if health in ('unhealthy', 'starting'):
                        hfmt = '{{range .State.Health.Log}}{{.Output}}{{end}}'
                        h_ok, h_out = self.run_docker('inspect', '--format', hfmt, name)
                        if h_ok:
                            health_log = h_out.strip()[-500:]  # last 500 chars
                    results.append({
                        'name': name,
                        'state': state,
                        'health': health if health else 'N/A',
                        'exit_code': int(exit_code) if exit_code.isdigit() else 0,
                        'error': error if error else '',
                        'started_at': started,
                        'finished_at': finished,
                        'oom_killed': oom == 'true',
                        'health_log': health_log,
                        'is_down': state != 'running',
                        'service': CONTAINER_INFO.get(name, {}).get('service', name),
                    })
            else:
                results.append({
                    'name': name,
                    'state': 'not found',
                    'health': 'N/A',
                    'exit_code': -1,
                    'error': 'Container not found',
                    'started_at': '',
                    'finished_at': '',
                    'oom_killed': False,
                    'health_log': '',
                    'is_down': True,
                    'service': CONTAINER_INFO.get(name, {}).get('service', name),
                })

        results.sort(key=lambda c: (not c['is_down'], c['name']))
        down_count = sum(1 for c in results if c['is_down'])
        return {'ok': True, 'containers': results, 'down_count': down_count, 'total': len(results)}

    def get_docker_info(self):
        """Get Docker daemon info (version, running/stopped/paused counts, images, system details)."""
        fmt = (
            '{{.ServerVersion}}\t{{.ContainersRunning}}\t{{.ContainersStopped}}\t{{.Images}}\t'
            '{{.NCPU}}\t{{.MemTotal}}\t{{.OperatingSystem}}\t{{.Architecture}}\t'
            '{{.KernelVersion}}\t{{.Driver}}\t{{.ContainersPaused}}\t{{.Containers}}\t'
            '{{.ServerVersion}}'
        )
        ok, output = self.run_docker('info', '--format', fmt)
        if not ok:
            return {'error': output}
        parts = output.split('\t')
        if len(parts) >= 4:
            result = {
                'version': parts[0],
                'running': int(parts[1]),
                'containers_running': int(parts[1]),
                'stopped': int(parts[2]),
                'containers_stopped': int(parts[2]),
                'images': int(parts[3]),
            }
            if len(parts) >= 12:
                result.update({
                    'ncpu': parts[4],
                    'mem_total': int(parts[5]) if parts[5].isdigit() else 0,
                    'os': parts[6],
                    'arch': parts[7],
                    'kernel_version': parts[8],
                    'storage_driver': parts[9],
                    'containers_paused': int(parts[10]) if parts[10].isdigit() else 0,
                    'containers': int(parts[11]) if parts[11].isdigit() else 0,
                    'api_version': parts[12] if len(parts) > 12 else '',
                })
            return result
        return {'error': 'Unexpected format'}

    def container_action(self, action, container_id):
        """Perform a container action (start/stop/restart/pause/unpause/remove).

        Returns:
            dict with 'ok' and 'output' keys.
        """
        if action == 'remove':
            ok, output = self.run_docker('rm', '-f', container_id)
        else:
            ok, output = self.run_docker(action, container_id)
        return {'ok': ok, 'output': output}

    def container_logs(self, container_id, lines='50'):
        """Get container logs (tail N lines).

        Returns:
            dict with 'ok' and 'logs' keys.
        """
        ok, output = self.run_docker('logs', '--tail', lines, container_id)
        return {'ok': ok, 'logs': output}

    def container_inspect(self, container_id):
        """Inspect container details (filtered, no secrets).

        Returns:
            dict with 'ok' and 'inspect' or 'error' keys.
        """
        ok, output = self.run_docker('inspect', container_id)
        if ok:
            try:
                data = json.loads(output)
                if data:
                    c = data[0]
                    return {'ok': True, 'inspect': {
                        'id': c.get('Id', '')[:12],
                        'name': c.get('Name', '').lstrip('/'),
                        'image': c.get('Config', {}).get('Image', ''),
                        'state': c.get('State', {}),
                        'network': list(c.get('NetworkSettings', {}).get('Networks', {}).keys()),
                        'env': [e for e in c.get('Config', {}).get('Env', [])
                                if not any(s in e.upper() for s in ['PASSWORD', 'SECRET', 'TOKEN'])],
                        'mounts': [{'source': m.get('Source', ''), 'dest': m.get('Destination', ''),
                                    'mode': m.get('Mode', '')}
                                   for m in c.get('Mounts', [])],
                        'ports': c.get('NetworkSettings', {}).get('Ports', {}),
                        'health': c.get('State', {}).get('Health', {}).get('Status', 'N/A'),
                    }}
            except json.JSONDecodeError:
                pass
        return {'ok': False, 'error': output}

    def container_diff(self, container_id):
        """Get filesystem changes inside a container (docker diff).

        Returns:
            dict with 'ok', 'changes', 'count' or 'error' keys.
        """
        ok, output = self.run_docker('diff', container_id)
        if ok:
            changes = []
            for line in output.strip().split('\n'):
                if not line:
                    continue
                kind = line[0]
                path = line[2:] if len(line) > 2 else line
                changes.append({'kind': kind, 'path': path})
            return {'ok': True, 'changes': changes, 'count': len(changes)}
        return {'ok': False, 'error': output}

    def compose_action(self, project_key, action, timeout=180):
        """Run a compose action (up/down/stop/start/restart).

        Returns:
            dict with 'ok' and 'output' keys.
        """
        ok, output = self.run_compose(project_key, action, timeout=timeout)
        return {'ok': ok, 'output': output}

    def compose_yaml(self, project_key):
        """Return docker-compose.yml content for a project.

        Returns:
            dict with 'ok', 'content', 'path', 'name' or 'error' keys.
        """
        project = COMPOSE_PROJECTS.get(project_key)
        if not project:
            return {'ok': False, 'error': 'Unknown project'}
        fpath = os.path.join(project['path'], project['file'])
        if not os.path.exists(fpath):
            return {'ok': False, 'error': 'File not found'}
        with open(fpath) as f:
            content = f.read()
        return {'ok': True, 'content': content, 'path': fpath, 'name': project['name']}

    def get_network_info(self):
        """Get container network details (IPs, networks, ports) for all running containers."""
        fmt = '{{.ID}}\t{{.Names}}\t{{.State}}\t{{.Ports}}'
        ok, output = self.run_docker('ps', '-a', '--format', fmt)
        if not ok:
            return {'ok': False, 'error': output}

        containers = []
        for line in output.split('\n'):
            if not line.strip():
                continue
            parts = line.split('\t')
            if len(parts) < 4:
                continue
            cid, name, state, ports = parts
            # Get network details via inspect
            net_ok, net_out = self.run_docker(
                'inspect', '--format',
                '{{range $k,$v := .NetworkSettings.Networks}}{{$k}}\t{{$v.IPAddress}}{{end}}',
                cid[:12])
            network = '—'
            ip = '—'
            if net_ok and net_out.strip():
                net_parts = net_out.strip().split('\t')
                if len(net_parts) >= 2:
                    network = net_parts[0]
                    ip = net_parts[1]
            containers.append({
                'name': name,
                'state': state,
                'ports': ports,
                'network': network,
                'ip': ip,
            })
        containers.sort(key=lambda c: c['name'])
        return {'ok': True, 'containers': containers}

    def list_dockerfiles(self):
        """List all Dockerfiles in the project.

        Returns:
            dict with 'ok' and 'dockerfiles' keys.
        """
        dockerfiles = []
        for fname in sorted(os.listdir(DOCKERFILES_DIR)):
            if fname.startswith('Dockerfile'):
                fpath = os.path.join(DOCKERFILES_DIR, fname)
                with open(fpath) as f:
                    content = f.read()
                dockerfiles.append({'name': fname, 'path': f'dockerfiles/{fname}', 'content': content})
        return {'ok': True, 'dockerfiles': dockerfiles}

    def get_schema(self):
        """Return the init.sql schema content.

        Returns:
            dict with 'ok' and 'content' or 'error' keys.
        """
        schema_path = os.path.join(SCHEMA_DIR, 'init.sql')
        if not os.path.exists(schema_path):
            return {'ok': False, 'error': 'Schema not found'}
        with open(schema_path) as f:
            return {'ok': True, 'content': f.read()}

    def test_services(self):
        """Test all known backend services by hitting health endpoints or TCP.

        Returns:
            dict with 'results' list.
        """
        services = [
            {'name': SVC_REST_API['label'],         'host': MACHINE_IP, 'port': SVC_REST_API['host_port'],    'path': '/health'},
            {'name': SVC_CMDLINE['label'],          'host': MACHINE_IP, 'port': SVC_CMDLINE['host_port'],     'path': '/health'},
            {'name': 'BEnd DB Service (MariaDB)',   'host': DB_HOST,    'port': DB_PORT,                      'path': None},
            {'name': SVC_MSG_QUEUE['label'],        'host': MACHINE_IP, 'port': SVC_MSG_QUEUE['host_port'],   'path': '/health'},
            {'name': SVC_FILE_STORAGE['label'],     'host': MACHINE_IP, 'port': SVC_FILE_STORAGE['host_port'],'path': '/health'},
            {'name': SVC_AWS['label'],              'host': MACHINE_IP, 'port': SVC_AWS['host_port'],          'path': '/health'},
        ]

        results = []
        for svc in services:
            result = {'name': svc['name'], 'port': svc['port']}

            if svc['path'] is None:
                start = time.time()
                try:
                    _db_reachable(svc['host'], svc['port'])
                    result['status'] = 'up'
                    result['code'] = 'OK'
                    result['time_ms'] = int((time.time() - start) * 1000)
                except Exception as e:
                    result['status'] = 'down'
                    result['code'] = str(e)
                    result['time_ms'] = 0
            else:
                url = f"http://{svc['host']}:{svc['port']}{svc['path']}"
                start = time.time()
                try:
                    req = urllib.request.Request(url, method='GET')
                    resp = urllib.request.urlopen(req, timeout=5)
                    elapsed = int((time.time() - start) * 1000)
                    result['status'] = 'up'
                    result['code'] = resp.status
                    result['time_ms'] = elapsed
                    result['body'] = resp.read().decode()[:200]
                except urllib.error.HTTPError as e:
                    elapsed = int((time.time() - start) * 1000)
                    result['status'] = 'error'
                    result['code'] = e.code
                    result['time_ms'] = elapsed
                except Exception as e:
                    elapsed = int((time.time() - start) * 1000)
                    result['status'] = 'down'
                    result['code'] = str(e)[:80]
                    result['time_ms'] = elapsed

            results.append(result)

        return {'results': results}

    # ── Extracted from app.py fat routes ──────────────────────────────

    def _read_host_log(self, path, lines=100, filter_type='all'):
        """Tail a log file written by a host process (not a container)."""
        try:
            n = int(lines)
        except (TypeError, ValueError):
            n = 100
        if not os.path.isfile(path):
            return {'ok': False, 'error': f'Log file not found: {path}'}
        try:
            with open(path, 'r', errors='replace') as fh:
                log_lines = fh.read().splitlines()
        except OSError as exc:
            return {'ok': False, 'error': str(exc)}
        filter_patterns = {
            'error': re.compile(r'ERROR|WARN|FATAL|CRIT|exception|fail', re.I),
            'info': re.compile(r'\bINFO\b', re.I),
        }
        if filter_type in filter_patterns:
            pat = filter_patterns[filter_type]
            log_lines = [line for line in log_lines if pat.search(line)]
        log_lines = log_lines[-n:]
        log_lines.reverse()
        return {'ok': True, 'lines': log_lines}

    def get_filtered_logs(self, container, lines=100, filter_type='all'):
        """Fetch Docker container logs with optional filter.

        Args:
            container: Container name.
            lines: Number of tail lines.
            filter_type: 'all', 'error', or 'info'.

        Returns:
            dict with 'ok' and 'lines' keys.
        """
        if not container:
            return {'ok': False, 'error': 'container parameter required'}
        if not re.match(r'^[\w.\-]+$', container):
            return {'ok': False, 'error': 'Invalid container name'}
        host_logs = {
            'SaaSAppW': os.path.join(LOG_DIR, 'dashboard.log'),
            'CopilotAgent': os.path.join(LOG_DIR, 'dashboard.log'),
            'mcp-gateway': os.path.join(LOG_DIR, 'mcp-gateway.log'),
            'mcp-server': os.path.join(LOG_DIR, 'mcp-server.log'),
            'mcp-db': os.path.join(LOG_DIR, 'mcp-db.log'),
            'mcp-api': os.path.join(LOG_DIR, 'mcp-api.log'),
        }
        if container in host_logs:
            return self._read_host_log(host_logs[container], lines, filter_type)
        try:
            result = subprocess.run(
                ['docker', 'logs', '--tail', str(lines), container],
                capture_output=True, text=True, timeout=10,
            )
            if result.returncode != 0:
                err = (result.stderr or result.stdout or 'docker logs failed').strip()
                return {'ok': False, 'error': err}
            raw = (result.stdout + result.stderr).strip()
            if not raw:
                return {'ok': True, 'lines': []}
            log_lines = raw.split('\n')
            filter_patterns = {
                'error': re.compile(r'ERROR|WARN|FATAL|CRIT|exception|fail', re.I),
                'info': re.compile(r'\bINFO\b', re.I),
            }
            if filter_type in filter_patterns:
                pat = filter_patterns[filter_type]
                log_lines = [l for l in log_lines if pat.search(l)]
            log_lines.reverse()
            return {'ok': True, 'lines': log_lines}
        except Exception as e:
            return {'ok': False, 'error': str(e)}

    def list_log_archives(self, container=''):
        """List live log files kept in the project logs directory.

        Args:
            container: Optional name to filter, matched against the file name.

        Returns:
            dict with 'ok' and 'archives' keys.
        """
        if not os.path.isdir(LOG_DIR):
            return {'ok': True, 'archives': []}
        archives = []
        files = sorted(glob_mod.glob(os.path.join(LOG_DIR, '*.log')), reverse=True)
        for path in files:
            name = os.path.basename(path)
            stem = name[:-4] if name.endswith('.log') else name
            if container and container not in (stem, name):
                continue
            stat = os.stat(path)
            size_kb = stat.st_size / 1024
            size_str = f'{size_kb:.1f} KB' if size_kb < 1024 else f'{size_kb/1024:.1f} MB'
            mtime = datetime.datetime.fromtimestamp(stat.st_mtime).strftime('%Y-%m-%d %H:%M')
            archives.append({'container': stem, 'name': name, 'size': size_str, 'date': mtime})
        return {'ok': True, 'archives': archives}

    def get_lb_status(self, gw_port):
        """Fetch and parse Nginx LB stub_status.

        Args:
            gw_port: Gateway LB port number.

        Returns:
            dict with parsed status or error.
        """
        url = f'http://127.0.0.1:{gw_port}/lb-status'
        try:
            resp = urllib.request.urlopen(urllib.request.Request(url), timeout=3)
            raw = resp.read().decode()
            if raw.strip().startswith('<') or 'Active connections' not in raw:
                return {'ok': False,
                        'error': 'LB container not running (stub_status unavailable)',
                        'hint': 'Start the gateway: docker compose -f compose/docker-compose-gateway.yml up -d'}
            lines = raw.strip().split('\n')
            info = {'raw': raw}
            for line in lines:
                if 'Active connections' in line:
                    info['active_connections'] = int(line.split(':')[1].strip())
                parts = line.strip().split()
                if len(parts) == 3 and parts[0].isdigit():
                    info['accepted'] = int(parts[0])
                    info['handled'] = int(parts[1])
                    info['total_requests'] = int(parts[2])
                if 'Reading' in line:
                    segs = line.split()
                    for i, s in enumerate(segs):
                        if s == 'Reading:':
                            info['reading'] = int(segs[i + 1])
                        elif s == 'Writing:':
                            info['writing'] = int(segs[i + 1])
                        elif s == 'Waiting:':
                            info['waiting'] = int(segs[i + 1])
            return {'ok': True, **info}
        except (urllib.error.HTTPError, urllib.error.URLError) as e:
            return {'ok': False,
                    'error': f'LB container unreachable: {e}',
                    'hint': 'Start the gateway: docker compose -f compose/docker-compose-gateway.yml up -d'}
        except Exception as e:
            return {'ok': False, 'error': str(e)}

    def get_gateway_services(self):
        """Return service catalog with live health status.

        Returns:
            dict with 'ok', 'services', and 'prefixes' keys.
        """
        svc_defs = [
            (SVC_REST_API, '/health'),
            (SVC_CMDLINE, '/health'),
            ({'container_name': DB_CONTAINER, 'host': DB_HOST,
              'host_port': DB_PORT, 'internal_port': DB_INTERNAL_PORT,
              'docker_host': DB_DOCKER_HOST,
              'label': 'DB Service (MariaDB)', 'prefix': 'DB'}, None),
            (SVC_MSG_QUEUE, '/health'),
            (SVC_FILE_STORAGE, '/health'),
            (SVC_AWS, '/health'),
        ]
        services = []
        for svc, health_path in svc_defs:
            host = svc.get('host', MACHINE_IP)
            port = svc['host_port']
            alive = False
            if health_path:
                try:
                    resp = urllib.request.urlopen(
                        f"http://{host}:{port}{health_path}", timeout=3)
                    alive = resp.status == 200
                except Exception:
                    alive = False
            else:
                try:
                    _db_reachable(host, port)
                    alive = True
                except Exception:
                    alive = False
            services.append({
                'id': svc.get('docker_host', svc['container_name']).lower().replace('_', '-'),
                'label': svc['label'],
                'prefix': svc['prefix'],
                'container': svc['container_name'],
                'host_port': port,
                'internal_port': svc['internal_port'],
                'is_http': health_path is not None,
                'running': alive,
                'url': f"http://{svc.get('docker_host', svc['container_name'])}:{svc['internal_port']}",
            })
        prefixes = {s['prefix']: s['id'] for s in services}
        return {'ok': True, 'services': services, 'prefixes': prefixes}
