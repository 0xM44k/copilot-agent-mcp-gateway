#!/usr/bin/env python3
"""
BEnd File Storage Service
Container-based file storage with upload, download, list, delete, info.
Runs as a containerised Flask service on the cc-services-net network.
Files stored in /data/file_storage inside the container (volume-mounted).
"""

import os
import logging
import time
from datetime import datetime
from flask import Flask, request, jsonify, send_from_directory
from flask_cors import CORS

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

app = Flask(__name__)
CORS(app)

# Werkzeug 3.1+ regex rejects Host headers with underscores/uppercase.
_trusted = os.getenv('TRUSTED_HOSTS', '')
if _trusted:
    app.config['TRUSTED_HOSTS'] = [h.strip().lower().replace('_', '-')
                                   for h in _trusted.split(',') if h.strip()]


class _HostNormalizeMiddleware:
    """WSGI middleware: lowercase and replace underscores in Host header."""
    def __init__(self, wsgi_app):
        self._app = wsgi_app

    def __call__(self, environ, start_response):
        host = environ.get('HTTP_HOST', '')
        if host:
            environ['HTTP_HOST'] = host.lower().replace('_', '-')
        return self._app(environ, start_response)


app.wsgi_app = _HostNormalizeMiddleware(app.wsgi_app)

STORAGE_DIR = os.getenv('FILE_STORAGE_DIR', '/data/file_storage')
os.makedirs(STORAGE_DIR, exist_ok=True)


def _file_info(name):
    fpath = os.path.join(STORAGE_DIR, name)
    stat = os.stat(fpath)
    sz = stat.st_size
    return {
        'name': name,
        'size': sz,
        'size_human': f'{sz/1024:.1f} KB' if sz < 1048576 else f'{sz/1048576:.1f} MB',
        'modified': datetime.fromtimestamp(stat.st_mtime).strftime('%Y-%m-%d %H:%M:%S'),
        'type': os.path.splitext(name)[1].lstrip('.') or 'unknown',
    }


# ── Health ─────────────────────────────────────────────────────────────

@app.route('/health')
def health():
    files = [f for f in os.listdir(STORAGE_DIR) if os.path.isfile(os.path.join(STORAGE_DIR, f))]
    return jsonify({'status': 'healthy', 'service': 'BEnd_File_Svcs',
                    'file_count': len(files), 'storage_path': STORAGE_DIR})


# ── List ───────────────────────────────────────────────────────────────

@app.route('/api/list')
def list_files():
    files = []
    for f in os.listdir(STORAGE_DIR):
        fpath = os.path.join(STORAGE_DIR, f)
        if os.path.isfile(fpath):
            files.append(_file_info(f))
    files.sort(key=lambda x: x['modified'], reverse=True)
    return jsonify({'ok': True, 'files': files, 'count': len(files),
                    'storage_path': STORAGE_DIR})


# ── Upload ─────────────────────────────────────────────────────────────

@app.route('/api/upload', methods=['POST'])
def upload_file():
    """Upload a file.
    JSON body: { "filename": "report.txt", "content": "file contents..." }
    Or multipart form: file field.
    """
    if request.is_json:
        data = request.get_json(silent=True) or {}
        fname = os.path.basename(data.get('filename', f'file_{int(time.time())}.txt'))
        content = data.get('content', '')
        fpath = os.path.join(STORAGE_DIR, fname)
        with open(fpath, 'w') as f:
            f.write(content)
    elif 'file' in request.files:
        f = request.files['file']
        fname = os.path.basename(f.filename)
        fpath = os.path.join(STORAGE_DIR, fname)
        f.save(fpath)
    else:
        return jsonify({'ok': False, 'error': 'No file data provided'}), 400

    info = _file_info(fname)
    logger.info("FILE-UPLOAD %s (%s)", fname, info['size_human'])
    return jsonify({'ok': True, 'action': 'uploaded', 'file': info})


# ── Read / Download ───────────────────────────────────────────────────

@app.route('/api/read/<path:filename>')
def read_file(filename):
    fname = os.path.basename(filename)
    fpath = os.path.join(STORAGE_DIR, fname)
    if not os.path.exists(fpath):
        return jsonify({'ok': False, 'error': f'File not found: {fname}'}), 404
    with open(fpath, 'r') as f:
        content = f.read(65536)
    info = _file_info(fname)
    return jsonify({'ok': True, 'file': info, 'content': content})


@app.route('/api/download/<path:filename>')
def download_file(filename):
    fname = os.path.basename(filename)
    return send_from_directory(STORAGE_DIR, fname, as_attachment=True)


# ── Delete ─────────────────────────────────────────────────────────────

@app.route('/api/delete/<path:filename>', methods=['DELETE', 'POST'])
def delete_file(filename):
    fname = os.path.basename(filename)
    fpath = os.path.join(STORAGE_DIR, fname)
    if not os.path.exists(fpath):
        return jsonify({'ok': False, 'error': f'File not found: {fname}'}), 404
    os.remove(fpath)
    logger.info("FILE-DELETE %s", fname)
    return jsonify({'ok': True, 'action': 'deleted', 'filename': fname})


# ── Info / Stats ──────────────────────────────────────────────────────

@app.route('/api/info')
def storage_info():
    files = [f for f in os.listdir(STORAGE_DIR) if os.path.isfile(os.path.join(STORAGE_DIR, f))]
    total_size = sum(os.path.getsize(os.path.join(STORAGE_DIR, f)) for f in files)
    return jsonify({
        'ok': True,
        'total_files': len(files),
        'total_size': total_size,
        'total_size_human': f'{total_size/1024:.1f} KB' if total_size < 1048576 else f'{total_size/1048576:.1f} MB',
        'storage_path': STORAGE_DIR,
    })


if __name__ == '__main__':
    port = int(os.getenv('PORT', 8087))
    app.run(host='0.0.0.0', port=port, debug=os.getenv('DEBUG', 'false') == 'true')
