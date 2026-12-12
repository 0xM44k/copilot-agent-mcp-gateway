#!/usr/bin/env python3
"""
BEnd Message Queue Service
Two FIFO queues (inbound / outbound) with send, receive, ack, status.
Runs as a containerised Flask service on the cc-services-net network.
"""

import os
import logging
import threading
import time
from collections import deque
from datetime import datetime
from flask import Flask, request, jsonify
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

# ── FIFO Queues (thread-safe) ─────────────────────────────────────────
_lock = threading.Lock()
_seq = 0

# Two named FIFO queues
QUEUES = {
    'inbound':  deque(),
    'outbound': deque(),
}
# Archive of acknowledged messages (for audit)
ARCHIVE = []


def _next_id():
    global _seq
    _seq += 1
    return _seq


# ── Health ─────────────────────────────────────────────────────────────

@app.route('/health')
def health():
    with _lock:
        ib = len(QUEUES['inbound'])
        ob = len(QUEUES['outbound'])
    return jsonify({'status': 'healthy', 'service': 'BEnd_Msg_Svcs',
                    'inbound_depth': ib, 'outbound_depth': ob})


# ── Status / Info ──────────────────────────────────────────────────────

@app.route('/api/status')
def status():
    with _lock:
        info = {}
        for qname, q in QUEUES.items():
            info[qname] = {
                'depth': len(q),
                'messages': [dict(m) for m in q],
            }
        return jsonify({
            'ok': True,
            'queues': info,
            'archived': len(ARCHIVE),
            'total_sent': _seq,
        })


# ── Send (enqueue) ────────────────────────────────────────────────────

@app.route('/api/send', methods=['POST'])
def send_message():
    """Enqueue a message.
    Body: { "queue": "inbound|outbound", "subject": "...", "body": "...",
            "priority": "low|normal|high|urgent", "sender": "..." }
    """
    data = request.get_json(silent=True) or {}
    qname = data.get('queue', 'inbound')
    if qname not in QUEUES:
        return jsonify({'ok': False, 'error': f'Unknown queue: {qname}. Use inbound or outbound'}), 400

    subject = data.get('subject', '(no subject)')
    body = data.get('body', '')
    priority = data.get('priority', 'normal')
    sender = data.get('sender', 'anonymous')

    with _lock:
        msg = {
            'id': _next_id(),
            'queue': qname,
            'sender': sender,
            'subject': subject,
            'body': body,
            'priority': priority,
            'status': 'pending',
            'created_at': datetime.utcnow().isoformat() + 'Z',
        }
        # Urgent/high go to front of deque (priority boost), else FIFO append
        if priority in ('urgent', 'high'):
            QUEUES[qname].appendleft(msg)
        else:
            QUEUES[qname].append(msg)

    logger.info("MSG-SEND queue=%s id=%s subject=%s", qname, msg['id'], subject[:60])
    return jsonify({'ok': True, 'action': 'sent', 'message': msg})


# ── Receive (dequeue / peek) ──────────────────────────────────────────

@app.route('/api/receive', methods=['GET', 'POST'])
def receive_message():
    """Dequeue next message (FIFO).
    Query params or JSON body: queue (default inbound), limit (default 1),
                                peek (true = don't remove).
    """
    if request.is_json:
        data = request.get_json(silent=True) or {}
    else:
        data = {}
    qname = data.get('queue', request.args.get('queue', 'inbound'))
    limit = int(data.get('limit', request.args.get('limit', 1)))
    peek = str(data.get('peek', request.args.get('peek', 'false'))).lower() == 'true'

    if qname not in QUEUES:
        return jsonify({'ok': False, 'error': f'Unknown queue: {qname}'}), 400

    messages = []
    with _lock:
        for _ in range(min(limit, len(QUEUES[qname]))):
            if peek:
                messages.append(dict(QUEUES[qname][len(messages)]))
            else:
                msg = QUEUES[qname].popleft()
                msg['status'] = 'processing'
                msg['received_at'] = datetime.utcnow().isoformat() + 'Z'
                messages.append(msg)

    return jsonify({'ok': True, 'queue': qname, 'count': len(messages),
                    'messages': messages})


# ── Acknowledge ────────────────────────────────────────────────────────

@app.route('/api/ack', methods=['POST'])
def ack_message():
    """Acknowledge (complete) a message by id.
    Body: { "id": 123 }
    """
    data = request.get_json(silent=True) or {}
    msg_id = int(data.get('id', 0))
    if not msg_id:
        return jsonify({'ok': False, 'error': 'Missing message id'}), 400

    with _lock:
        ARCHIVE.append({
            'id': msg_id,
            'status': 'completed',
            'acked_at': datetime.utcnow().isoformat() + 'Z',
        })
    logger.info("MSG-ACK id=%s", msg_id)
    return jsonify({'ok': True, 'action': 'acknowledged', 'message_id': msg_id})


# ── Purge ──────────────────────────────────────────────────────────────

@app.route('/api/purge', methods=['POST'])
def purge_queue():
    """Purge all messages from a queue.
    Body: { "queue": "inbound|outbound" }
    """
    data = request.get_json(silent=True) or {}
    qname = data.get('queue', 'inbound')
    if qname not in QUEUES:
        return jsonify({'ok': False, 'error': f'Unknown queue: {qname}'}), 400

    with _lock:
        count = len(QUEUES[qname])
        QUEUES[qname].clear()

    logger.info("MSG-PURGE queue=%s count=%s", qname, count)
    return jsonify({'ok': True, 'action': 'purged', 'queue': qname, 'deleted': count})


# ── Queue depth (lightweight) ─────────────────────────────────────────

@app.route('/api/depth')
def depth():
    with _lock:
        return jsonify({
            'ok': True,
            'inbound': len(QUEUES['inbound']),
            'outbound': len(QUEUES['outbound']),
        })


# ── Archive (audit trail) ─────────────────────────────────────────────

@app.route('/api/archive')
def archive():
    limit = int(request.args.get('limit', 50))
    with _lock:
        return jsonify({'ok': True, 'count': len(ARCHIVE),
                        'entries': ARCHIVE[-limit:]})


if __name__ == '__main__':
    port = int(os.getenv('PORT', 8085))
    app.run(host='0.0.0.0', port=port, debug=os.getenv('DEBUG', 'false') == 'true')
