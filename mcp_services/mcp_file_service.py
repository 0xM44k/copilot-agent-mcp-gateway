"""MCP File Service — port 8204.

Thin Flask adapter that proxies file storage operations to BEnd_File_Svcs (:8087).
Called by MCP Server (:8100) for file tool operations.

Tools:
  POST /tool/list_files    — list files in storage
  POST /tool/upload_file   — upload a file (filename + content)
  POST /tool/read_file     — read a file by name
  POST /tool/delete_file   — delete a file by name
  POST /tool/storage_info  — storage capacity and stats

GET /health
"""

import os
import logging

import requests
from flask import Flask, request, jsonify

app = Flask(__name__)
logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(name)s] %(message)s")
log = logging.getLogger("mcp.file")

BEND_FILE_URL = os.environ.get("BEND_FILE_URL", "http://localhost:8087")


def ok(data):
    return jsonify({"ok": True, "data": data})


def err(msg, code=400):
    return jsonify({"ok": False, "error": msg}), code


def _get(path):
    resp = requests.get(f"{BEND_FILE_URL}{path}", timeout=15)
    resp.raise_for_status()
    return resp.json()


def _post(path, body):
    resp = requests.post(f"{BEND_FILE_URL}{path}", json=body, timeout=30)
    resp.raise_for_status()
    return resp.json()


def _delete(path):
    resp = requests.delete(f"{BEND_FILE_URL}{path}", timeout=15)
    resp.raise_for_status()
    return resp.json()


@app.post("/tool/list_files")
def list_files():
    """List all files in the BEnd file storage."""
    try:
        result = _get("/api/list")
    except requests.exceptions.ConnectionError:
        return err(f"bend_file unreachable at {BEND_FILE_URL}", 502)
    except Exception as exc:
        log.exception("list_files error")
        return err(str(exc), 500)
    return ok(result)


@app.post("/tool/upload_file")
def upload_file():
    """Upload a file to BEnd file storage.

    Body (JSON):
        filename  str  — target filename
        content   str  — file content (text)
    """
    body = request.get_json(force=True, silent=True) or {}
    filename = body.get("filename", "").strip()
    content  = body.get("content", "")
    if not filename:
        return err("filename is required")

    try:
        result = _post("/api/upload", {"filename": filename, "content": content})
    except requests.exceptions.ConnectionError:
        return err(f"bend_file unreachable at {BEND_FILE_URL}", 502)
    except Exception as exc:
        log.exception("upload_file error")
        return err(str(exc), 500)
    return ok(result)


@app.post("/tool/read_file")
def read_file():
    """Read a file from BEnd file storage.

    Body (JSON):
        filename  str  — file to read
    """
    body = request.get_json(force=True, silent=True) or {}
    filename = body.get("filename", "").strip()
    if not filename:
        return err("filename is required")

    try:
        result = _get(f"/api/read/{filename}")
    except requests.exceptions.ConnectionError:
        return err(f"bend_file unreachable at {BEND_FILE_URL}", 502)
    except requests.exceptions.HTTPError as exc:
        if exc.response is not None and exc.response.status_code == 404:
            return err(f"file not found: {filename}", 404)
        return err(str(exc), 502)
    except Exception as exc:
        log.exception("read_file error")
        return err(str(exc), 500)
    return ok(result)


@app.post("/tool/delete_file")
def delete_file():
    """Delete a file from BEnd file storage.

    Body (JSON):
        filename  str  — file to delete
    """
    body = request.get_json(force=True, silent=True) or {}
    filename = body.get("filename", "").strip()
    if not filename:
        return err("filename is required")

    try:
        result = _delete(f"/api/delete/{filename}")
    except requests.exceptions.ConnectionError:
        return err(f"bend_file unreachable at {BEND_FILE_URL}", 502)
    except requests.exceptions.HTTPError as exc:
        if exc.response is not None and exc.response.status_code == 404:
            return err(f"file not found: {filename}", 404)
        return err(str(exc), 502)
    except Exception as exc:
        log.exception("delete_file error")
        return err(str(exc), 500)
    return ok(result)


@app.post("/tool/storage_info")
def storage_info():
    """Return storage capacity and file count stats."""
    try:
        result = _get("/api/info")
    except requests.exceptions.ConnectionError:
        return err(f"bend_file unreachable at {BEND_FILE_URL}", 502)
    except Exception as exc:
        log.exception("storage_info error")
        return err(str(exc), 500)
    return ok(result)


@app.get("/health")
def health():
    try:
        resp = requests.get(f"{BEND_FILE_URL}/health", timeout=5)
        bend_ok = resp.status_code == 200
    except Exception:
        bend_ok = False
    return jsonify({"status": "ok" if bend_ok else "degraded", "service": "mcp-file", "port": 8204})


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 8204))
    log.info("MCP File Service starting on port %d", port)
    app.run(host="0.0.0.0", port=port, debug=False)
