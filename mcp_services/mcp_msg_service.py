"""MCP MSG Service — port 8205.

Thin Flask adapter that proxies message queue operations to BEnd_Msg_Svcs (:8085).
Called by MCP Server (:8100) for message queue tool operations.

Tools:
  POST /tool/send_message     — publish a message to a queue (inbound/outbound)
  POST /tool/receive_message  — consume messages from a queue
  POST /tool/ack_message      — acknowledge (delete) a processed message
  POST /tool/queue_status     — queue depth and archive count

GET /health
"""

import os
import logging

import requests
from flask import Flask, request, jsonify

app = Flask(__name__)
logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(name)s] %(message)s")
log = logging.getLogger("mcp.msg")

BEND_MSG_URL = os.environ.get("BEND_MSG_URL", "http://localhost:8085")


def ok(data):
    return jsonify({"ok": True, "data": data})


def err(msg, code=400):
    return jsonify({"ok": False, "error": msg}), code


def _get(path):
    resp = requests.get(f"{BEND_MSG_URL}{path}", timeout=15)
    resp.raise_for_status()
    return resp.json()


def _post(path, body):
    resp = requests.post(f"{BEND_MSG_URL}{path}", json=body, timeout=15)
    resp.raise_for_status()
    return resp.json()


@app.post("/tool/send_message")
def send_message():
    """Publish a message to a BEnd message queue.

    Body (JSON):
        queue    str  — 'inbound' or 'outbound'
        subject  str  — message subject
        body     str  — message body text
        priority str  — 'low' | 'normal' | 'high' (optional, default 'normal')
        sender   str  — sender identity (optional)
    """
    body = request.get_json(force=True, silent=True) or {}
    queue   = body.get("queue", "").strip()
    subject = body.get("subject", "").strip()
    if not queue:
        return err("queue is required")
    if not subject:
        return err("subject is required")

    payload = {
        "queue":    queue,
        "subject":  subject,
        "body":     body.get("body", ""),
        "priority": body.get("priority", "normal"),
        "sender":   body.get("sender", "mcp-msg-service"),
    }

    try:
        result = _post("/api/send", payload)
    except requests.exceptions.ConnectionError:
        return err(f"bend_msg unreachable at {BEND_MSG_URL}", 502)
    except Exception as exc:
        log.exception("send_message error")
        return err(str(exc), 500)
    return ok(result)


@app.post("/tool/receive_message")
def receive_message():
    """Consume messages from a BEnd message queue.

    Body (JSON):
        queue  str   — 'inbound' or 'outbound'
        limit  int   — max messages to return (optional, default 1)
        peek   bool  — if true, do not remove messages (optional, default false)
    """
    body = request.get_json(force=True, silent=True) or {}
    queue = body.get("queue", "").strip()
    if not queue:
        return err("queue is required")

    payload = {
        "queue": queue,
        "limit": int(body.get("limit", 1)),
        "peek":  bool(body.get("peek", False)),
    }

    try:
        result = _post("/api/receive", payload)
    except requests.exceptions.ConnectionError:
        return err(f"bend_msg unreachable at {BEND_MSG_URL}", 502)
    except Exception as exc:
        log.exception("receive_message error")
        return err(str(exc), 500)
    return ok(result)


@app.post("/tool/ack_message")
def ack_message():
    """Acknowledge (permanently delete) a processed message.

    Body (JSON):
        id  int  — message ID returned by receive_message
    """
    body = request.get_json(force=True, silent=True) or {}
    msg_id = body.get("id")
    if msg_id is None:
        return err("id is required")

    try:
        result = _post("/api/ack", {"id": msg_id})
    except requests.exceptions.ConnectionError:
        return err(f"bend_msg unreachable at {BEND_MSG_URL}", 502)
    except Exception as exc:
        log.exception("ack_message error")
        return err(str(exc), 500)
    return ok(result)


@app.post("/tool/queue_status")
def queue_status():
    """Return queue depth and archive count for both queues."""
    try:
        result = _get("/api/depth")
    except requests.exceptions.ConnectionError:
        return err(f"bend_msg unreachable at {BEND_MSG_URL}", 502)
    except Exception as exc:
        log.exception("queue_status error")
        return err(str(exc), 500)
    return ok(result)


@app.get("/health")
def health():
    try:
        resp = requests.get(f"{BEND_MSG_URL}/health", timeout=5)
        bend_ok = resp.status_code == 200
    except Exception:
        bend_ok = False
    return jsonify({"status": "ok" if bend_ok else "degraded", "service": "mcp-msg", "port": 8205})


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 8205))
    log.info("MCP MSG Service starting on port %d", port)
    app.run(host="0.0.0.0", port=port, debug=False)
