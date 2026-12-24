"""
Payments to refund by hand after a bike reservation is cancelled (Task 69).

The database function reservation_refunds() lists every online payment of a reservation, before
and after it is cancelled. Only the refund of the deposit is recorded in the database (by the
Stripe webhook); refunds of balance payments are visible in Stripe only.
"""

REFUNDED = 'Refunded'


def refund_state(kind, amount, refunded):
    """What is known about the refund of one payment."""
    if kind != 'Deposit' or refunded is None:
        return 'Check in Stripe'
    if float(refunded) <= 0:
        return 'Not refunded yet'
    if float(refunded) < amount:
        return f'Rs. {float(refunded):,.2f} refunded so far'
    return REFUNDED


def reservation_refunds(client, order_id):
    """[{intent, kind, amount, state}] for every online payment, or None when it cannot be read."""
    try:
        rows = client.rpc('reservation_refunds', {'p_order_id': order_id}).execute().data or []
    except Exception:
        return None
    result = []
    for row in rows:
        amount = float(row.get('amount') or 0)
        result.append({
            'intent': row.get('payment_intent'), 'kind': row.get('kind'), 'amount': amount,
            'state': refund_state(row.get('kind'), amount, row.get('refunded')),
        })
    return result
