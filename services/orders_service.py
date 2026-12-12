"""SupplierChangeCoPilot — Parts Ordering Service.

Manages order creation, listing, and detail retrieval for
authenticated AD/SSO users. Requires API group access.

Class:
    OrdersService — CRUD operations for parts orders.
"""

import json
import random
import string

from utils.helpers import DBHelper, log_gateway_request


class OrdersService:
    """Parts ordering service backed by MariaDB.

    All methods receive the authenticated user dict (from SSO validation)
    as a parameter. SSO validation is performed in the route handler.
    """

    def list_orders(self, user, remote_addr=''):
        """List orders for the authenticated user.

        Args:
            user: Authenticated user dict from SSO token.
            remote_addr: Client IP for audit logging.

        Returns:
            dict with 'ok', 'orders', 'count' or 'error' keys.
        """
        email = user.get('email', user.get('uid', ''))
        try:
            conn = DBHelper.get_connection(dict_cursor=True)
            with conn:
                with conn.cursor() as cur:
                    cur.execute(
                        "SELECT o.*, GROUP_CONCAT(CONCAT(oi.part_number, ' x', oi.quantity) SEPARATOR ', ') as items_summary "
                        "FROM parts_orders o LEFT JOIN order_items oi ON o.id = oi.order_id "
                        "WHERE o.user_email = %s GROUP BY o.id ORDER BY o.created_at DESC LIMIT 50",
                        (email,))
                    orders = cur.fetchall()
            for o in orders:
                o['created_at'] = str(o['created_at'])
                o['updated_at'] = str(o['updated_at'])
                o['total_amount'] = float(o['total_amount'])
            log_gateway_request(email, 'API', 'GET /api/orders', 'ok', remote_addr)
            return {'ok': True, 'orders': orders, 'count': len(orders)}
        except Exception as e:
            return {'ok': False, 'error': str(e)}

    def create_order(self, user, items, notes='', remote_addr=''):
        """Place a new order.

        Args:
            user: Authenticated user dict from SSO token.
            items: List of dicts with 'part_id' and 'quantity'.
            notes: Optional order notes.
            remote_addr: Client IP for audit logging.

        Returns:
            dict with order result.
        """
        email = user.get('email', user.get('uid', ''))

        if not items:
            return {'ok': False, 'error': 'No items in order'}

        order_num = 'ORD-' + ''.join(random.choices(string.digits, k=6))

        try:
            conn = DBHelper.get_connection(dict_cursor=True)
            with conn:
                with conn.cursor() as cur:
                    total = 0.0
                    validated_items = []
                    for item in items:
                        cur.execute(
                            "SELECT id, part_number, name, unit_price, quantity as stock, status "
                            "FROM parts_inventory WHERE id = %s", (item['part_id'],))
                        part = cur.fetchone()
                        if not part:
                            return {'ok': False, 'error': f"Part ID {item['part_id']} not found"}
                        qty = int(item.get('quantity', 1))
                        price = float(part['unit_price'])
                        line_total = qty * price
                        total += line_total
                        validated_items.append({
                            'part_id': part['id'], 'part_number': part['part_number'],
                            'part_name': part['name'], 'quantity': qty,
                            'unit_price': price, 'line_total': line_total,
                        })

                    cur.execute(
                        "INSERT INTO parts_orders (order_number, user_email, user_domain, total_amount, notes) "
                        "VALUES (%s, %s, %s, %s, %s)",
                        (order_num, email, user.get('domain', ''), total, notes))
                    order_id = cur.lastrowid

                    for vi in validated_items:
                        cur.execute(
                            "INSERT INTO order_items (order_id, part_id, part_number, part_name, quantity, unit_price, line_total) "
                            "VALUES (%s, %s, %s, %s, %s, %s, %s)",
                            (order_id, vi['part_id'], vi['part_number'], vi['part_name'],
                             vi['quantity'], vi['unit_price'], vi['line_total']))
                conn.commit()

            log_gateway_request(
                email, 'API',
                f'POST /api/orders ({order_num}, ${total:.2f}, {len(validated_items)} items)',
                'ok', remote_addr)
            return {'ok': True, 'order_number': order_num, 'order_id': order_id,
                    'total': total, 'items': len(validated_items)}
        except Exception as e:
            log_gateway_request(email, 'API', f'POST /api/orders FAILED: {e}',
                                'fail', remote_addr)
            return {'ok': False, 'error': str(e)}

    def update_status(self, order_id, user, new_status):
        """Cycle order status.

        Args:
            order_id: Order ID.
            user: Authenticated user dict from SSO token.
            new_status: New status string.

        Returns:
            dict with result.
        """
        valid = ('pending', 'confirmed', 'shipped', 'delivered', 'cancelled')
        if new_status not in valid:
            return {'ok': False, 'error': f'Invalid status: {new_status}. Must be one of {valid}'}
        email = user.get('email', user.get('uid', ''))
        try:
            conn = DBHelper.get_connection(dict_cursor=True)
            with conn:
                with conn.cursor() as cur:
                    cur.execute(
                        "UPDATE parts_orders SET status = %s WHERE id = %s AND user_email = %s",
                        (new_status, order_id, email))
                    if cur.rowcount == 0:
                        return {'ok': False, 'error': 'Order not found or not yours'}
                conn.commit()
            return {'ok': True, 'order_id': order_id, 'status': new_status}
        except Exception as e:
            return {'ok': False, 'error': str(e)}

    def get_order_detail(self, order_id, user):
        """Get order detail with line items.

        Args:
            order_id: Order ID.
            user: Authenticated user dict from SSO token.

        Returns:
            dict with 'ok', 'order', 'items' or 'error' keys.
        """
        email = user.get('email', user.get('uid', ''))
        try:
            conn = DBHelper.get_connection(dict_cursor=True)
            with conn:
                with conn.cursor() as cur:
                    cur.execute("SELECT * FROM parts_orders WHERE id = %s AND user_email = %s",
                                (order_id, email))
                    order = cur.fetchone()
                    if not order:
                        return {'ok': False, 'error': 'Order not found'}
                    cur.execute("SELECT * FROM order_items WHERE order_id = %s", (order_id,))
                    items = cur.fetchall()
            order['created_at'] = str(order['created_at'])
            order['updated_at'] = str(order['updated_at'])
            order['total_amount'] = float(order['total_amount'])
            for it in items:
                it['unit_price'] = float(it['unit_price'])
                it['line_total'] = float(it['line_total'])
            return {'ok': True, 'order': order, 'items': items}
        except Exception as e:
            return {'ok': False, 'error': str(e)}
