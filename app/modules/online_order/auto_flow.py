"""
Automatic order flow after payment (Task 66): what the Admin Panel says about it.

The rule itself lives in the database (trigger auto_order_flow_trg in
docs/Task66_Schema_Changes.sql). When a parts order becomes Paid:
  - store pickup: straight to Ready for Pickup;
  - home delivery under the limit: straight to Out for Delivery;
  - home delivery at the limit or more: stays Paid, staff move it by hand.
This module changes no order. It reads the limit, so the amount is defined in one place only
(the database function auto_delivery_limit), and builds the texts shown to staff.

Until the SQL has been run the function does not exist: the limit is None and the pages keep
the wording of the manual workflow, which is then still the true one.
"""
import logging
import time

log = logging.getLogger(__name__)

LIMIT_RPC = 'auto_delivery_limit'
LIMIT_CACHE_SECONDS = 600     # the limit almost never changes
FAILURE_CACHE_SECONDS = 60    # function missing or read failed: ask again after a minute

DELIVERED_LABEL = 'Delivered'

_cache = {'value': None, 'until': 0.0}


def auto_delivery_limit(client):
    """The limit in rupees, or None when the automatic flow is not installed or cannot be read."""
    now = time.monotonic()
    if now < _cache['until']:
        return _cache['value']
    try:
        value, keep = float(client.rpc(LIMIT_RPC).execute().data), LIMIT_CACHE_SECONDS
    except Exception as e:
        log.info('Automatic order flow limit not available (%s): manual workflow wording used.',
                 type(e).__name__)
        value, keep = None, FAILURE_CACHE_SECONDS
    _cache.update(value=value, until=now + keep)
    return value


def is_home_delivery(order):
    """A parts order delivered to the customer (reservations are always collected)."""
    return order.get('OrderType') != 'Reservation' and order.get('FulfilmentMethod') == 'Delivery'


def status_label(order):
    """The status as shown on screen: a Completed home delivery reads "Delivered"."""
    status = order.get('Status')
    return DELIVERED_LABEL if status == 'Completed' and is_home_delivery(order) else status


def format_limit(limit):
    """5000.0 -> 'Rs. 5,000'; 4999.5 -> 'Rs. 4,999.50'."""
    return f'Rs. {limit:,.0f}' if limit == int(limit) else f'Rs. {limit:,.2f}'


def workflow_hint(order, limit):
    """The "Workflow" text under the action buttons of a parts order."""
    status = order.get('Status')
    delivery = is_home_delivery(order)
    if status == 'Pending Payment':
        return ('The customer has not completed payment yet. Unpaid orders are also cancelled '
                'automatically when the payment page expires.')
    if limit is None:
        return ('Workflow: Paid, Processing, Out for Delivery, Delivered.' if delivery
                else 'Workflow: Paid, Processing, Ready for Pickup, Completed.')

    waiting = status in ('Paid', 'Processing')
    if not delivery:
        if waiting:
            return ('Pickup orders now go to Ready for Pickup automatically when they are paid, but this '
                    'one did not. Move it by hand: Paid, Processing, Ready for Pickup, Completed.')
        return ('Pickup orders go to Ready for Pickup automatically when they are paid. Mark the order '
                'Completed when the customer collects it. It can no longer be cancelled here.')

    amount = format_limit(limit)
    if waiting and float(order.get('TotalAmount') or 0) < limit:
        return (f'Delivery orders under {amount} now go to Out for Delivery automatically when they are '
                'paid, but this one did not. Move it by hand: Paid, Processing, Out for Delivery, Delivered.')
    if waiting:
        return (f'Delivery orders of {amount} or more are handled by staff: Paid, Processing, '
                'Out for Delivery, Delivered.')
    return ('A delivery employee marks the order Delivered in the Employee Portal. Staff can also mark '
            'it here. It can no longer be cancelled here.')


def list_hint(limit):
    """One line above the Online Orders list, or None while the automatic flow is not installed."""
    if limit is None:
        return None
    amount = format_limit(limit)
    return (f'When a spare part order is paid, pickup orders go to Ready for Pickup and deliveries under '
            f'{amount} go to Out for Delivery automatically. Paid deliveries of {amount} or more wait for staff.')
