#!/usr/bin/env python3
"""Bootstrap local .env, compose/.env, and init.json with auto-detected host IP.

Detects the machine's primary IPv4 address, populates TRUSTED_HOSTS, generates
fresh random JWT/SSO secrets, and creates missing local config files from
repository templates.

Usage:
    python3 scripts/setup_env.py           # Create any missing config files
    python3 scripts/setup_env.py --force   # Overwrite existing compose/.env
"""

import argparse
import secrets
import shutil
import socket
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


def detect_lan_ip() -> str:
    """Return the primary non-loopback IPv4 address, or 127.0.0.1."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"


def build_compose_env(lan_ip: str) -> str:
    trusted = ["localhost", "127.0.0.1"]
    if lan_ip not in trusted:
        trusted.append(lan_ip)
    trusted.extend([
        "BEnd_API_Svcs",
        "BEnd_CmdLine_Svcs",
        "BEnd_DB_Svcs",
        "BEnd_Msg_Svcs",
        "BEnd_File_Svcs",
        "BEnd_AWS_Svcs",
        "CC_Gateway_LB",
        "cc-gateway-engine",
    ])
    trusted_hosts = ",".join(trusted)
    jwt_secret = secrets.token_hex(32)
    sso_secret = secrets.token_hex(32)

    return f"""# Shared Docker network
CC_NETWORK_NAME=cc-services-net

# MariaDB Database Service
DB_CONTAINER_NAME=BEnd_DB_Svcs
DB_HOST_PORT=3309
DB_INTERNAL_PORT=3306
DB_ROOT_PASSWORD=password
DB_NAME=cloud_connector_db
DB_APP_USER=clouduser
DB_APP_PASSWORD=cloudpass
DB_DOCKER_HOST=BEnd_DB_Svcs

# REST API Service
API_CONTAINER_NAME=BEnd_API_Svcs
API_HOST_PORT=9393
API_INTERNAL_PORT=8393
API_DOCKER_HOST=BEnd_API_Svcs

# CmdLine Service
CLI_CONTAINER_NAME=BEnd_CmdLine_Svcs
CLI_HOST_PORT=9083
CLI_INTERNAL_PORT=8081
CLI_DOCKER_HOST=BEnd_CmdLine_Svcs

# Message Queue Service
MSG_CONTAINER_NAME=BEnd_Msg_Svcs
MSG_HOST_PORT=9085
MSG_INTERNAL_PORT=8085
MSG_DOCKER_HOST=BEnd_Msg_Svcs

# File Storage Service
FILE_CONTAINER_NAME=BEnd_File_Svcs
FILE_HOST_PORT=9088
FILE_INTERNAL_PORT=8087
FILE_DOCKER_HOST=BEnd_File_Svcs

# AWS Cloud Service (optional — supply your own credentials in aws_s3/credentials)
AWS_CONTAINER_NAME=BEnd_AWS_Svcs
AWS_HOST_PORT=9486
AWS_INTERNAL_PORT=9486
AWS_DOCKER_HOST=BEnd_AWS_Svcs
AWS_DEFAULT_REGION=us-east-1
DEFAULT_BUCKET=cc-poc-bucket
AWS_CREDENTIALS_PATH=../aws_s3/credentials

# Security & Trusted Hosts (auto-detected host IP + Docker service names)
TRUSTED_HOSTS={trusted_hosts}
JWT_SECRET={jwt_secret}

# CloudConnector Gateway Cluster
GW_CONTAINER_NAME=CC_Gateway_LB
GW_HOST_PORT=9090
GW_INTERNAL_PORT=9090
GW_REPLICAS=2
GW_LB_IMAGE=nginx:alpine
GW_SSO_SECRET={sso_secret}
"""


def main() -> int:
    parser = argparse.ArgumentParser(description="Bootstrap local environment files with auto-detected host IP.")
    parser.add_argument("--force", action="store_true", help="Overwrite existing compose/.env.")
    args = parser.parse_args()

    lan_ip = detect_lan_ip()
    print(f"Detected host IP: {lan_ip}")

    compose_env = REPO_ROOT / "compose" / ".env"
    if not compose_env.exists() or args.force:
        compose_env.parent.mkdir(parents=True, exist_ok=True)
        compose_env.write_text(build_compose_env(lan_ip), encoding="utf-8")
        print(f"  [ok]   Wrote {compose_env.relative_to(REPO_ROOT)} (TRUSTED_HOSTS includes {lan_ip})")
    else:
        print(f"  [skip] {compose_env.relative_to(REPO_ROOT)} already exists")

    root_env = REPO_ROOT / ".env"
    env_example = REPO_ROOT / "env.publication.example"
    if not root_env.exists() and env_example.exists():
        shutil.copy2(env_example, root_env)
        print("  [ok]   Created .env from env.publication.example")

    init_json = REPO_ROOT / "init.json"
    init_example = REPO_ROOT / "init.json.example"
    if not init_json.exists() and init_example.exists():
        shutil.copy2(init_example, init_json)
        print("  [ok]   Created init.json from init.json.example")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
