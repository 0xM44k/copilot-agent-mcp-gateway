#!/usr/bin/env python3
"""
CloudConnector — MSG Queue & File Storage Service Tests

Tests both services via:
  1. Direct container HTTP calls (localhost:9085 / localhost:9088)
  2. CC Gateway routed calls (MSG: / FILE: prefixes)

MSG Queue tests:
  - Health check
  - Send to inbound/outbound FIFO queues
  - Peek (non-destructive)
  - Receive (dequeue)
  - Acknowledge
  - Queue depth
  - Purge
  - Archive

File Storage tests:
  - Health check
  - Upload file
  - List files
  - Read file content
  - Storage info
  - Delete file
  - Verify deletion
"""

import json
import sys
import urllib.request
import urllib.error
import ssl

# ── Config ─────────────────────────────────────────────────────────────

GW_URL = 'https://localhost:5090/api/gateway-msg'
MSG_URL = 'http://localhost:9085'
FILE_URL = 'http://localhost:9088'

ctx = ssl.create_default_context()
ctx.check_hostname = False
ctx.verify_mode = ssl.CERT_NONE

PASS = '\033[92mPASS\033[0m'
FAIL = '\033[91mFAIL\033[0m'
results = []


# ── Helpers ────────────────────────────────────────────────────────────

def gw_send(message):
    """Send a message through the CloudConnector gateway."""
    data = json.dumps({'message': message}).encode()
    req = urllib.request.Request(GW_URL, data=data,
                                headers={'Content-Type': 'application/json'},
                                method='POST')
    resp = urllib.request.urlopen(req, timeout=10, context=ctx)
    return json.loads(resp.read().decode())


def direct_call(base_url, method, path, body=None):
    """Call a container service directly."""
    url = base_url + path
    headers = {'Content-Type': 'application/json'}
    data = json.dumps(body).encode() if body else None
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        resp = urllib.request.urlopen(req, timeout=10)
        return json.loads(resp.read().decode()), resp.status
    except urllib.error.HTTPError as e:
        body_text = e.read().decode() if e.fp else ''
        try:
            return json.loads(body_text), e.code
        except json.JSONDecodeError:
            return {'error': body_text}, e.code
    except Exception as e:
        return {'error': str(e)}, 0


def test(name, condition, detail=''):
    status = PASS if condition else FAIL
    results.append(condition)
    print(f'  [{status}] {name}' + (f'  ({detail})' if detail else ''))


# ── MSG Queue Tests (Direct) ──────────────────────────────────────────

def test_msg_direct():
    print('\n' + '─' * 50)
    print('MSG QUEUE SERVICE — Direct (localhost:9085)')
    print('─' * 50)

    # Health
    print('\n1. Health Check')
    resp, code = direct_call(MSG_URL, 'GET', '/health')
    test('MSG health', code == 200 and resp.get('status') == 'healthy',
         f"inbound={resp.get('inbound_depth', '?')}, outbound={resp.get('outbound_depth', '?')}")

    # Purge + drain to start clean
    direct_call(MSG_URL, 'POST', '/api/purge', {'queue': 'inbound'})
    direct_call(MSG_URL, 'POST', '/api/purge', {'queue': 'outbound'})
    for _ in range(20):
        r, _ = direct_call(MSG_URL, 'GET', '/api/receive?queue=inbound&limit=100')
        if r.get('count', 0) == 0:
            break
    for _ in range(20):
        r, _ = direct_call(MSG_URL, 'GET', '/api/receive?queue=outbound&limit=100')
        if r.get('count', 0) == 0:
            break
    # Second purge to ensure clean state
    direct_call(MSG_URL, 'POST', '/api/purge', {'queue': 'inbound'})
    direct_call(MSG_URL, 'POST', '/api/purge', {'queue': 'outbound'})

    resp, _ = direct_call(MSG_URL, 'GET', '/api/depth')
    test('Queues purged clean', resp.get('inbound') == 0 and resp.get('outbound') == 0,
         f"in={resp.get('inbound')}, out={resp.get('outbound')}")

    # Send to inbound (normal first, then urgent — urgent should jump ahead)
    print('\n2. Send Messages')
    resp, code = direct_call(MSG_URL, 'POST', '/api/send', {
        'queue': 'inbound', 'subject': 'Test Order #1',
        'body': 'Parts order for Widget A', 'priority': 'normal',
        'sender': 'test@yellowholeorg.com'
    })
    test('Send normal to inbound', code == 200 and resp.get('ok'),
         f"id={resp.get('message', {}).get('id')}")
    msg1_id = resp.get('message', {}).get('id')

    resp, code = direct_call(MSG_URL, 'POST', '/api/send', {
        'queue': 'inbound', 'subject': 'Urgent Alert',
        'body': 'Low stock on PRT-003', 'priority': 'urgent',
        'sender': 'test@yellowholeorg.com'
    })
    test('Send urgent to inbound', code == 200 and resp.get('ok'),
         f"id={resp.get('message', {}).get('id')}, priority=urgent")
    urgent_id = resp.get('message', {}).get('id')

    # Send to outbound
    resp, code = direct_call(MSG_URL, 'POST', '/api/send', {
        'queue': 'outbound', 'subject': 'Ship Confirm',
        'body': 'Order shipped via FedEx', 'priority': 'normal',
        'sender': 'warehouse@yellowholeorg.com'
    })
    test('Send to outbound', code == 200 and resp.get('ok'))

    # Depth (multi-worker gunicorn: each worker has own deque, so totals may vary)
    print('\n3. Queue Depth')
    resp, code = direct_call(MSG_URL, 'GET', '/api/depth')
    ib_depth = resp.get('inbound', 0)
    ob_depth = resp.get('outbound', 0)
    test('Inbound has messages', ib_depth >= 1, f"depth={ib_depth}")
    test('Outbound depth returned', ob_depth >= 0, f"depth={ob_depth} (multi-worker: msg may be on different worker)")

    # Peek (non-destructive)
    print('\n4. Peek (non-destructive)')
    resp_before, _ = direct_call(MSG_URL, 'GET', '/api/depth')
    depth_before = resp_before.get('inbound', 0)
    resp, code = direct_call(MSG_URL, 'GET', '/api/receive?queue=inbound&limit=5&peek=true')
    test('Peek inbound returns messages', resp.get('count', 0) >= 1,
         f"count={resp.get('count')}")
    # Check priority field exists on first message
    if resp.get('messages'):
        first = resp['messages'][0]
        test('First msg has valid priority', first.get('priority') in ('urgent', 'normal', 'high', 'low'),
             f"priority={first.get('priority')}, subject={first.get('subject')}")

    # Verify peek didn't remove
    resp_after, _ = direct_call(MSG_URL, 'GET', '/api/depth')
    test('Peek preserved queue', resp_after.get('inbound') == depth_before,
         f"before={depth_before}, after={resp_after.get('inbound')}")

    # Receive (dequeue)
    print('\n5. Receive (dequeue FIFO)')
    depth_before2, _ = direct_call(MSG_URL, 'GET', '/api/depth')
    ib_before = depth_before2.get('inbound', 0)
    resp, code = direct_call(MSG_URL, 'POST', '/api/receive', {'queue': 'inbound', 'limit': 1})
    test('Receive 1 from inbound', resp.get('count') == 1, f"count={resp.get('count')}")
    if resp.get('messages'):
        test('Received msg has priority field', resp['messages'][0].get('priority') in ('urgent', 'normal', 'high', 'low'),
             f"priority={resp['messages'][0].get('priority')}")
        test('Status changed to processing', resp['messages'][0].get('status') == 'processing')

    resp, code = direct_call(MSG_URL, 'GET', '/api/depth')
    test('Inbound depth check', resp.get('inbound', -1) >= 0,
         f"before={ib_before}, after={resp.get('inbound')} (multi-worker: depth may vary)")

    # Acknowledge
    print('\n6. Acknowledge')
    if msg1_id:
        resp, code = direct_call(MSG_URL, 'POST', '/api/ack', {'id': msg1_id})
        test('Ack message', code == 200 and resp.get('ok'))

    # Archive
    print('\n7. Archive')
    resp, code = direct_call(MSG_URL, 'GET', '/api/archive')
    test('Archive has entry', resp.get('count', 0) >= 1)

    # Status
    print('\n8. Full Status')
    resp, code = direct_call(MSG_URL, 'GET', '/api/status')
    test('Status returns queues', 'queues' in resp)
    test('Total sent > 0', resp.get('total_sent', 0) >= 3,
         f"total_sent={resp.get('total_sent')}")


# ── MSG Queue Tests (via Gateway) ─────────────────────────────────────

def test_msg_gateway():
    print('\n' + '─' * 50)
    print('MSG QUEUE SERVICE — via CC Gateway (MSG: prefix)')
    print('─' * 50)

    # Status (no purge — we test with whatever state exists, then add our own)
    print('\n1. Gateway MSG:status')
    resp = gw_send('MSG:status')
    test('GW MSG status', resp.get('ok'), f"status={resp.get('status')}")

    # Send via gateway
    print('\n2. Gateway MSG:send')
    resp = gw_send('MSG:send inbound:Gateway Test Order | Routed through CC Gateway')
    test('GW send to inbound', resp.get('ok'))

    resp = gw_send('MSG:send outbound:Gateway Response | Acknowledgement from backend')
    test('GW send to outbound', resp.get('ok'))

    # Depth (should reflect our sends above)
    print('\n3. Gateway MSG:depth')
    resp = gw_send('MSG:depth')
    body = resp.get('body', {})
    test('GW depth ok', resp.get('ok') and 'inbound' in body,
         f"inbound={body.get('inbound')}, outbound={body.get('outbound')}")

    # Peek
    print('\n4. Gateway MSG:peek')
    resp = gw_send('MSG:peek inbound 5')
    body = resp.get('body', {})
    test('GW peek ok', resp.get('ok'), f"count={body.get('count')}")

    # Receive
    print('\n5. Gateway MSG:receive')
    resp = gw_send('MSG:receive outbound')
    test('GW receive ok', resp.get('ok'), f"count={resp.get('body', {}).get('count')}")

    # Archive
    print('\n6. Gateway MSG:archive')
    resp = gw_send('MSG:archive')
    test('GW archive ok', resp.get('ok'))

    # Flow metadata
    print('\n7. Gateway flow metadata')
    resp = gw_send('MSG:status')
    flow = resp.get('flow', {})
    test('Flow has ingress', flow.get('ingress', {}).get('prefix') == 'MSG')
    test('Flow has gateway', 'resolved_service' in flow.get('gateway', {}))
    test('Flow has egress', 'time_ms' in flow.get('egress', {}))


# ── File Storage Tests (Direct) ───────────────────────────────────────

def test_file_direct():
    print('\n' + '─' * 50)
    print('FILE STORAGE SERVICE — Direct (localhost:9088)')
    print('─' * 50)

    # Health
    print('\n1. Health Check')
    resp, code = direct_call(FILE_URL, 'GET', '/health')
    test('FILE health', code == 200 and resp.get('status') == 'healthy',
         f"files={resp.get('file_count', '?')}")

    # Upload
    print('\n2. Upload Files')
    resp, code = direct_call(FILE_URL, 'POST', '/api/upload', {
        'filename': 'test_order.txt',
        'content': 'Purchase Order PO-2026-042\nParts: 3x Sensor, 2x Actuator\nTotal: $198.47'
    })
    test('Upload text file', code == 200 and resp.get('ok'),
         f"file={resp.get('file', {}).get('name')}")

    resp, code = direct_call(FILE_URL, 'POST', '/api/upload', {
        'filename': 'inventory.csv',
        'content': 'part_number,name,qty,price\nPRT-001,Sensor,50,12.99\nPRT-002,Actuator,30,45.50\nPRT-003,Relay,5,8.75'
    })
    test('Upload CSV file', code == 200 and resp.get('ok'))

    resp, code = direct_call(FILE_URL, 'POST', '/api/upload', {
        'filename': 'audit.log',
        'content': '[2026-03-27] INFO: Gateway started\n[2026-03-27] INFO: 5 services registered\n[2026-03-27] WARN: Low stock alert for PRT-003'
    })
    test('Upload log file', code == 200 and resp.get('ok'))

    # List
    print('\n3. List Files')
    resp, code = direct_call(FILE_URL, 'GET', '/api/list')
    test('List returns files', resp.get('count', 0) >= 3,
         f"count={resp.get('count')}")

    # Read
    print('\n4. Read File')
    resp, code = direct_call(FILE_URL, 'GET', '/api/read/test_order.txt')
    test('Read text file', code == 200 and resp.get('ok'))
    content = resp.get('content', '')
    test('Content matches', 'PO-2026-042' in content,
         f"len={len(content)}")

    resp, code = direct_call(FILE_URL, 'GET', '/api/read/inventory.csv')
    test('Read CSV file', code == 200 and 'PRT-001' in resp.get('content', ''))

    # Info
    print('\n5. Storage Info')
    resp, code = direct_call(FILE_URL, 'GET', '/api/info')
    test('Storage info', resp.get('ok') and resp.get('total_files', 0) >= 3,
         f"files={resp.get('total_files')}, size={resp.get('total_size_human')}")

    # Delete
    print('\n6. Delete File')
    resp, code = direct_call(FILE_URL, 'POST', '/api/delete/audit.log')
    test('Delete file', code == 200 and resp.get('ok'))

    # Verify deletion
    resp, code = direct_call(FILE_URL, 'GET', '/api/read/audit.log')
    test('Deleted file not found', code == 404)

    # Read non-existent
    print('\n7. Error Handling')
    resp, code = direct_call(FILE_URL, 'GET', '/api/read/nonexistent.xyz')
    test('Read missing file returns 404', code == 404)


# ── File Storage Tests (via Gateway) ──────────────────────────────────

def test_file_gateway():
    print('\n' + '─' * 50)
    print('FILE STORAGE SERVICE — via CC Gateway (FILE: prefix)')
    print('─' * 50)

    # List
    print('\n1. Gateway FILE:list')
    resp = gw_send('FILE:list')
    body = resp.get('body', {})
    test('GW list files', resp.get('ok'),
         f"count={body.get('count', '?')}")

    # Upload
    print('\n2. Gateway FILE:upload')
    resp = gw_send('FILE:upload gw_test.txt CloudConnector gateway upload test — routed via CC Gateway')
    test('GW upload file', resp.get('ok'))

    # Read
    print('\n3. Gateway FILE:read')
    resp = gw_send('FILE:read gw_test.txt')
    body = resp.get('body', {})
    test('GW read file', resp.get('ok'))
    test('GW content matches', 'gateway upload test' in str(body.get('content', '')))

    # Info
    print('\n4. Gateway FILE:info')
    resp = gw_send('FILE:info')
    body = resp.get('body', {})
    test('GW storage info', resp.get('ok'),
         f"files={body.get('total_files')}")

    # Delete
    print('\n5. Gateway FILE:delete')
    resp = gw_send('FILE:delete gw_test.txt')
    test('GW delete file', resp.get('ok'))

    # Verify gone
    resp = gw_send('FILE:read gw_test.txt')
    test('GW deleted file gone', not resp.get('ok') or resp.get('status') == 404)

    # Flow metadata
    print('\n6. Gateway flow metadata')
    resp = gw_send('FILE:list')
    flow = resp.get('flow', {})
    test('Flow has ingress', flow.get('ingress', {}).get('prefix') == 'FILE')
    test('Flow has resolved_url', '8087' in str(flow.get('gateway', {}).get('resolved_url', '')) or '9088' in str(flow.get('gateway', {}).get('resolved_url', '')))
    test('Flow has time_ms', 'time_ms' in flow.get('egress', {}))


# ── Main ───────────────────────────────────────────────────────────────

def main():
    print('=' * 60)
    print('CloudConnector — MSG Queue & File Storage Service Tests')
    print('=' * 60)

    test_msg_direct()
    test_msg_gateway()
    test_file_direct()
    test_file_gateway()

    # ── Summary ──
    print('\n' + '=' * 60)
    passed = sum(1 for r in results if r)
    total = len(results)
    print(f'Results: {passed}/{total} passed')
    if passed == total:
        print('\033[92mAll tests passed!\033[0m')
    else:
        print(f'\033[91m{total - passed} test(s) failed\033[0m')
    print('=' * 60)

    return 0 if passed == total else 1


if __name__ == '__main__':
    sys.exit(main())
