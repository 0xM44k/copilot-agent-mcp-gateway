"""MCP CMD Service — port 8203.

Thin Flask adapter that proxies command execution to BEnd_CmdLine_Svcs (:8030).
Called by MCP Server (:8100) for CLI tool operations.

Tools:
  POST /tool/run_command   — execute a whitelisted shell command via bend_cli

GET /health
"""

import os
import time
import logging

import jwt
import requests
from flask import Flask, request, jsonify

app = Flask(__name__)
logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(name)s] %(message)s")
log = logging.getLogger("mcp.cmd")

BEND_CMD_URL = os.environ.get("BEND_CMD_URL", "http://localhost:8030")
JWT_SECRET   = os.environ.get("JWT_SECRET", "cloud-connector-secret-key-2024")


def _service_jwt():
    """Mint a short-lived HS256 service token accepted by bend_cli @require_auth."""
    payload = {"user_id": "mcp-cmd-service", "exp": int(time.time()) + 300}
    return jwt.encode(payload, JWT_SECRET, algorithm="HS256")


def ok(data):
    return jsonify({"ok": True, "data": data})


def err(msg, code=400):
    return jsonify({"ok": False, "error": msg}), code


def _forward(path, body):
    try:
        headers = {"Authorization": f"Bearer {_service_jwt()}"}
        resp = requests.post(f"{BEND_CMD_URL}{path}", json=body, headers=headers, timeout=30)
        resp.raise_for_status()
        return resp.json()
    except requests.exceptions.ConnectionError:
        raise RuntimeError(f"bend_cli unreachable at {BEND_CMD_URL}")
    except requests.exceptions.Timeout:
        raise RuntimeError("bend_cli request timed out")


@app.post("/tool/run_command")
def run_command():
    """Execute a whitelisted shell command.

    Body (JSON):
        command      str  — shell command string
        user_id      str  — identity of requesting user/agent (optional)
        working_dir  str  — working directory (optional)
    """
    body = request.get_json(force=True, silent=True) or {}
    command = body.get("command", "").strip()
    if not command:
        return err("command is required")

    payload = {
        "command":     command,
        "user_id":     body.get("user_id", "mcp-cmd-service"),
        "working_dir": body.get("working_dir", "/tmp"),
    }

    try:
        result = _forward("/api/execute", payload)
    except RuntimeError as exc:
        return err(str(exc), 502)
    except Exception as exc:
        log.exception("run_command error")
        return err(str(exc), 500)

    return ok(result)


@app.get("/health")
def health():
    try:
        resp = requests.get(f"{BEND_CMD_URL}/health", timeout=5)
        bend_ok = resp.status_code == 200
    except Exception:
        bend_ok = False
    return jsonify({"status": "ok" if bend_ok else "degraded", "service": "mcp-cmd", "port": 8203})


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 8203))
    log.info("MCP CMD Service starting on port %d", port)
    app.run(host="0.0.0.0", port=port, debug=False)
