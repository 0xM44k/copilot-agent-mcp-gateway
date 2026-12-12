"""CloudConnector PoC — Startup Readiness Check.

Reads init.json from the project root and verifies:
  - All agent cert and key files exist and parse as valid PEM
  - All MCP HTTP services respond to GET /health
  - Both MariaDB instances accept a TCP connection
  - Keycloak JWKS URL is reachable (HTTPS, self-signed cert tolerated)
  - Active Directory LDAP port accepts a TCP connection
  - CopilotAgent TLS cert and key files exist in the project root
  - CA root cert exists at the path specified in init.json

Run from the project root:
    ~/venv/bin/python cc_init_check.py
"""

import json
import os
import socket
import sys
import urllib.request
import urllib.error
import ssl

# ── Load init.json ─────────────────────────────────────────────────────────────

_HERE     = os.path.dirname(os.path.abspath(__file__))
_INIT_PATH = os.path.join(_HERE, "init.json")

if not os.path.isfile(_INIT_PATH):
    print(f"FATAL  init.json not found at {_INIT_PATH}")
    sys.exit(1)

with open(_INIT_PATH) as f:
    cfg = json.load(f)

# ── Helpers ────────────────────────────────────────────────────────────────────

PASS = "\033[32mPASS\033[0m"
FAIL = "\033[31mFAIL\033[0m"
WARN = "\033[33mWARN\033[0m"

_results = []


def _check(label: str, ok: bool, detail: str = ""):
    tag = PASS if ok else FAIL
    msg = f"  [{tag}]  {label}"
    if detail:
        msg += f"  — {detail}"
    print(msg)
    _results.append(ok)


def _check_file(label: str, path: str) -> bool:
    if not os.path.isfile(path):
        _check(label, False, f"not found: {path}")
        return False
    _check(label, True, path)
    return True


def _check_pem_cert(label: str, path: str):
    from cryptography.x509 import load_pem_x509_certificate
    if not os.path.isfile(path):
        _check(label, False, f"not found: {path}")
        return
    try:
        with open(path, "rb") as f:
            load_pem_x509_certificate(f.read())
        _check(label, True, path)
    except Exception as exc:
        _check(label, False, f"invalid PEM cert: {exc}")


def _check_pem_key(label: str, path: str):
    from cryptography.hazmat.primitives.serialization import load_pem_private_key
    if not os.path.isfile(path):
        _check(label, False, f"not found: {path}")
        return
    try:
        with open(path, "rb") as f:
            load_pem_private_key(f.read(), password=None)
        _check(label, True, path)
    except Exception as exc:
        _check(label, False, f"invalid PEM key: {exc}")


def _check_http(label: str, url: str, timeout: int = 5):
    try:
        req = urllib.request.Request(url)
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            _check(label, resp.status < 400, f"HTTP {resp.status}  {url}")
    except urllib.error.HTTPError as exc:
        _check(label, exc.code < 500, f"HTTP {exc.code}  {url}")
    except Exception as exc:
        _check(label, False, f"{url}  —  {exc}")


def _check_https_insecure(label: str, url: str, timeout: int = 5):
    """HTTPS check that tolerates self-signed certs (PoC only)."""
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode    = ssl.CERT_NONE
    try:
        req = urllib.request.Request(url)
        with urllib.request.urlopen(req, context=ctx, timeout=timeout) as resp:
            _check(label, resp.status < 400, f"HTTP {resp.status}  {url}")
    except urllib.error.HTTPError as exc:
        _check(label, exc.code < 500, f"HTTP {exc.code}  {url}")
    except Exception as exc:
        _check(label, False, f"{url}  —  {exc}")


def _check_tcp(label: str, host: str, port: int, timeout: int = 3):
    try:
        with socket.create_connection((host, port), timeout=timeout):
            _check(label, True, f"{host}:{port}")
    except Exception as exc:
        _check(label, False, f"{host}:{port}  —  {exc}")


# ── Section 1: Agent Certs & Keys ──────────────────────────────────────────────

print("\n── Agent Identities ──────────────────────────────────────────────────────")
for agent_name, agent_cfg in cfg["agents"].items():
    cert_path = os.path.join(_HERE, agent_cfg["cert"])
    key_path  = os.path.join(_HERE, agent_cfg["key"])
    _check_pem_cert(f"{agent_name}  cert", cert_path)
    _check_pem_key (f"{agent_name}  key",  key_path)

# ── Section 2: CA Root Cert ────────────────────────────────────────────────────

print("\n── CA Root Certificate ───────────────────────────────────────────────────")
ca_path = os.path.join(_HERE, cfg["ca"]["root_cert"])
_check_pem_cert("CA root cert", ca_path)

# ── Section 3: BEnd Services ──────────────────────────────────────────────────

print("\n── BEnd Services ─────────────────────────────────────────────────────────")
for _svc_key, _svc in cfg["bend_services"].items():
    _check_http(f"{_svc['label']:<28} (port {_svc['port']})",
                _svc["base_url"] + "/health")

# ── Section 4: Copilot_PartsMgt TLS Files ────────────────────────────────────

print("\n── Copilot_PartsMgt TLS ──────────────────────────────────────────────────")
sw_cfg    = cfg["saasappw"]
tls_cert  = os.path.join(_HERE, sw_cfg["tls_cert"])
tls_key   = os.path.join(_HERE, sw_cfg["tls_key"])
_check_file("Copilot_PartsMgt TLS cert", tls_cert)
_check_file("Copilot_PartsMgt TLS key",  tls_key)
_sf_path = os.path.join(_HERE, sw_cfg.get("status_file", "runtime/status/saasappw.status"))
if os.path.isfile(_sf_path):
    with open(_sf_path) as _sf:
        _check(f"Copilot_PartsMgt   (port {sw_cfg['port']})", True, _sf.read().strip())
else:
    _check(f"Copilot_PartsMgt   (port {sw_cfg['port']})", False, "status file not found — app not started")

# ── Section 4: MCP Gateway — Server and Services ──────────────────────────────

print("\n── MCP Gateway — Server and Services ────────────────────────────────────")
_check_http("MCP Gateway    (port %d)" % cfg["mcp_gateway"]["port"],
            cfg["mcp_gateway"]["base_url"] + "/health")
_check_http("MCP Server     (port %d)" % cfg["mcp_server"]["port"],
            cfg["mcp_server"]["base_url"] + "/health")
_check_http("MCP DB Service (port %d)" % cfg["mcp_db_service"]["port"],
            cfg["mcp_db_service"]["base_url"] + "/health")
_check_http("MCP API Service(port %d)" % cfg["mcp_api_service"]["port"],
            cfg["mcp_api_service"]["base_url"] + "/health")

# ── Section 5: MCP Gateway Databases ─────────────────────────────────────────

print("\n── MCP Gateway Databases ─────────────────────────────────────────────────")
mcp_db = cfg["mcp_store_db"]
_check_tcp(
    f"MCP Store DB       (port {mcp_db['port']})",
    mcp_db["host"], mcp_db["port"],
)
cc_db = cfg["cloud_connector_db"]
_check_tcp(
    f"MCP Gateway DB     (port {cc_db['port']})",
    cc_db["host"], cc_db["port"],
)

# ── Section 6: Keycloak ───────────────────────────────────────────────────────

print("\n── Keycloak ──────────────────────────────────────────────────────────────")
kc = cfg["keycloak"]
_check_https_insecure(
    f"KC JWKS endpoint (port {kc['port']})",
    kc["jwks_url"],
)

# ── Section 7: Active Directory ───────────────────────────────────────────────

print("\n── Active Directory ──────────────────────────────────────────────────────")
ad = cfg["active_directory"]
_check_tcp(
    f"AD LDAP (port {ad['port']})",
    ad["server"], ad["port"],
)

# ── Summary ───────────────────────────────────────────────────────────────────

total   = len(_results)
passed  = sum(_results)
failed  = total - passed

print(f"\n── Summary ───────────────────────────────────────────────────────────────")
print(f"  {passed}/{total} checks passed", end="")
if failed:
    print(f"  ({failed} FAILED — fix before starting services)")
    sys.exit(1)
else:
    print("  — all are running")
    sys.exit(0)
