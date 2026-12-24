"""
Employee Portal sales helpers (Task 70): motorbike sales, spare part sales and their payments.

Same rules as services.py: every helper takes the per-request employee client, reads only the
sales views (sale_bikes, sale_parts, my_sales, my_sale_items, my_sale_payments) and writes only
through the sales functions (docs/task70_employee_sales.sql). Base tables are never queried.

The database decides the price, the date and the salesperson, and checks the role and the open
shift again. The page only sends back the price or the balance it showed, so that a sale or a
payment is refused when that is no longer the current one, or when a form is sent twice.
"""
import json
from decimal import Decimal, InvalidOperation

from app.modules.employee_portal.decorators import CLOCK_IN_FIRST_MSG, NOT_SALES_MSG
from app.modules.employee_portal.services import NOT_LINKED_MSG, format_date, format_money
from app.utils.ids import display_id

# -- Explicit view columns (never select *) ----------------------------------
BIKE_COLUMNS = 'bike_id, brand, model, year, color, vin, price, warranty_months'
PART_COLUMNS = 'stock_id, category_id, category_name, label, price, in_stock, warranty_months'
SALE_COLUMNS = ('sale_id, sale_type, sale_date, customer_name, description, vin, total, paid, '
                'balance, payment_status')
ITEM_COLUMNS = 'item_id, description, quantity, unit_price, line_total, warranty_months'
PAYMENT_COLUMNS = 'payment_id, payment_date, amount, payment_method, payment_type'

# The two areas: the last part of the address, the sale type in the database and the page texts
AREAS = {
    'motorbikes': {'type': 'Motorcycle', 'title': 'Sales', 'subtitle': 'Your motorbike sales',
                   'new': 'New Motorbike Sale', 'icon': 'fa-motorcycle'},
    'parts': {'type': 'Spare Part', 'title': 'Spare Parts', 'subtitle': 'Your counter sales of spare parts',
              'new': 'New Spare Part Sale', 'icon': 'fa-gears'},
}
TABS = (('unpaid', 'Unpaid'), ('part-paid', 'Part paid'), ('paid', 'Paid'))
SALES_SHOWN = 100
READ_PAGE = 1000          # the API never returns more rows than this in one answer
MAX_LINES = 50

METHODS = ('Cash', 'Card')
TYPE_FULL, TYPE_DEPOSIT, TYPE_INSTALMENT = 'Full Payment', 'Deposit', 'Instalment'
TYPES = (TYPE_FULL, TYPE_DEPOSIT, TYPE_INSTALMENT)

# -- Messages (the words of the Admin Panel where it has them) -----------------
# The shift or the role ended while a page was open: back to the dashboard with one of these
SHIFT_MESSAGES = {
    'NOT_EMPLOYEE':    NOT_LINKED_MSG,
    'NOT_SALES_STAFF': NOT_SALES_MSG,
    'NOT_CLOCKED_IN':  CLOCK_IN_FIRST_MSG,
}
CUSTOMER_REQUIRED = 'Customer is required.'
BIKE_REQUIRED = 'Motorbike is required.'
PARTS_REQUIRED = 'Add at least one spare part.'
PARTS_UNREADABLE = 'The spare-part lines could not be read. Add the parts again.'
SALE_ERRORS = {
    'CUSTOMER_NOT_FOUND': ('customer', 'Please select a valid customer.'),
    'BIKE_UNAVAILABLE':   ('item', 'This motorbike is no longer available. If you have just saved this '
                                   'sale, open it from your Sales list.'),
    'BIKE_HELD':          ('item', 'This motorbike is held for a reservation application. It cannot be sold '
                                   'unless that application is rejected or expires.'),
    'INVALID_PRICE':      ('item', 'This item has no price yet. Ask an admin to set it.'),
    'PRICE_CHANGED':      ('item', 'The price has changed. Check the new price, then save again.'),
    'INVALID_ITEMS':      ('item', PARTS_UNREADABLE),
    'INVALID_QUANTITY':   ('item', 'The quantity must be a whole number of at least 1.'),
    'DUPLICATE_ITEM':     ('item', 'The same part appears on two lines. Combine them into one line.'),
    'ITEM_NOT_FOUND':     ('item', 'One of the parts no longer exists. Add the parts again.'),
    'INSUFFICIENT_STOCK': ('item', 'There is not enough stock for one of the parts.'),
}
# Errors whose detail is a sentence written for the page (it names the part)
DETAIL_CODES = ('INVALID_QUANTITY', 'INVALID_PRICE', 'PRICE_CHANGED', 'INSUFFICIENT_STOCK')
DUPLICATE_SALE_MSG = ('The same sale was saved less than a minute ago, so nothing was saved now. Look for it in the '
                      'lists below. If this is another sale, wait a minute and save it again.')
BIKE_PRICE_MSG = 'The price of this motorbike is now {now} (it was {before}). Check it, then save again.'
SALE_UNKNOWN_MSG = 'Could not confirm that the sale was saved. Check the list before entering it again.'
SALE_SAVED_MSG = 'Sale {sale} recorded. Record the first payment below.'
SALE_NOT_FOUND_MSG = 'Sale {sale} was not found in your sales.'

PAYMENT_ERRORS = {
    'INVALID_METHOD':       ('method', 'Please select a valid payment method.'),
    'INVALID_PAYMENT_TYPE': ('type', 'Please select a valid payment type.'),
    'INVALID_AMOUNT':       ('amount', 'Amount paid must be a number greater than 0, with at most 2 decimals.'),
    'FULL_PAYMENT_AMOUNT':  ('amount', 'A full payment must settle the remaining balance of {balance}.'),
    'DEPOSIT_NOT_FIRST':    ('type', 'A deposit can only be the first payment on this sale. '
                                     'Choose Instalment or Full Payment.'),
    'DEPOSIT_TOO_HIGH':     ('amount', 'A deposit must be less than the total of {total}. '
                                       'Choose Full Payment to pay everything.'),
    'DEPOSIT_REQUIRED':     ('type', 'Record the deposit first. Instalments can only follow a deposit.'),
    'EXCEEDS_BALANCE':      ('amount', 'Amount paid exceeds the remaining balance of {balance} for this sale.'),
}
ALREADY_PAID_MSG = 'This sale is already fully paid.'
BALANCE_CHANGED_MSG = ('Nothing was saved: the balance of this sale has changed, or this payment was already '
                       'recorded. Check the payments below before trying again.')
PAYMENT_UNKNOWN_MSG = 'Could not confirm that the payment was saved. Check the payments below before trying again.'
# The stock trigger refuses a first payment when the parts are gone. Its last sentence tells staff to
# delete the sale, which a sales person cannot do.
STOCK_REFUSED_PREFIX = 'Payment not recorded:'
STOCK_REFUSED_STAFF_ADVICE = ' Delete this sale'
STOCK_REFUSED_ADVICE = ('Nothing was saved. Ask an admin to delete this sale, then record a new one with the '
                        'quantity available.')

DUPLICATE_CUSTOMERS = {
    'CUSTOMER_NIC_EXISTS':   ('NIC', 'nic', 'A customer with this NIC number already exists.'),
    'CUSTOMER_PHONE_EXISTS': ('PhoneNumber', 'phone', 'A customer with this phone number already exists.'),
}
CUSTOMER_EMAIL_WARNING = 'A customer with this email already exists.'
CUSTOMER_ADD_FAILED = 'Could not add the customer. Please try again.'
CUSTOMER_SEARCH_FAILED = 'Could not search customers. Please try again.'


# =============================================================================
# READS (views only)
# =============================================================================

def _read_all(query):
    """Every row of a sorted query, in pages, so a long list is never cut without a word."""
    rows = []
    while True:
        page = query().range(len(rows), len(rows) + READ_PAGE - 1).execute().data or []
        rows += page
        if len(page) < READ_PAGE:
            return rows


def get_bikes(client):
    return _read_all(lambda: client.table('sale_bikes').select(BIKE_COLUMNS)
                     .order('brand').order('model').order('bike_id'))


def get_parts(client):
    return _read_all(lambda: client.table('sale_parts').select(PART_COLUMNS)
                     .order('label').order('stock_id'))


def get_sales(client, sale_type, status):
    """The newest sales of one tab, at most SALES_SHOWN."""
    return (
        client.table('my_sales').select(SALE_COLUMNS)
        .eq('sale_type', sale_type).eq('payment_status', status)
        .order('sale_id', desc=True).limit(SALES_SHOWN).execute()
    ).data or []


def get_sale(client, sale_id):
    """One of the employee's own sales, or None (also for a colleague's sale)."""
    rows = client.table('my_sales').select(SALE_COLUMNS).eq('sale_id', sale_id).limit(1).execute().data or []
    return rows[0] if rows else None


def get_items(client, sale_id):
    return (client.table('my_sale_items').select(ITEM_COLUMNS).eq('sale_id', sale_id)
            .order('item_id').execute()).data or []


def get_payments(client, sale_id):
    return (client.table('my_sale_payments').select(PAYMENT_COLUMNS).eq('sale_id', sale_id)
            .order('payment_id').execute()).data or []


def search_customers(client, text):
    return client.rpc('search_sale_customers', {'p_search': text}).execute().data or []


# =============================================================================
# SHAPING
# =============================================================================

def plain_amount(value):
    """1234.5 -> '1234.50': the exact text that is sent back to the database."""
    return f'{Decimal(str(value or 0)):.2f}'


def area_of(sale):
    return 'parts' if sale.get('sale_type') == AREAS['parts']['type'] else 'motorbikes'


def tab_of(sale):
    return next((slug for slug, status in TABS if status == sale.get('payment_status')), TABS[0][0])


def shape_bike(row):
    return dict(row, _label=f"{row.get('brand')} {row.get('model')} ({row.get('year')}), {row.get('color')}",
                _price=format_money(row.get('price')), _value=f"{row.get('bike_id')}:{plain_amount(row.get('price'))}")


def shape_part(row):
    """What the spare part form needs, with the price as exact text."""
    return {'id': row.get('stock_id'), 'label': row.get('label'), 'category': row.get('category_name'),
            'price': plain_amount(row.get('price')), 'stock': row.get('in_stock')}


def shape_sale(row):
    return dict(row, _date=format_date(row.get('sale_date')), _total=format_money(row.get('total')),
                _paid=format_money(row.get('paid')), _balance=format_money(row.get('balance')),
                _shown_balance=plain_amount(row.get('balance')),
                _open=Decimal(plain_amount(row.get('balance'))) > 0, _area=area_of(row), _tab=tab_of(row),
                _status_class=(row.get('payment_status') or '').lower().replace(' ', '-'))


def shape_item(row):
    return dict(row, _price=format_money(row.get('unit_price')), _total=format_money(row.get('line_total')))


def shape_payment(row):
    return dict(row, _date=format_date(row.get('payment_date')), _amount=format_money(row.get('amount')))


def shape_customer(row):
    """Entry of the customer picker (sale_form.js, shared with the Admin sale form)."""
    name = (row.get('customer_name') or '').strip() or f"Customer {display_id(row.get('customer_id'))}"
    nic, phone = row.get('nic') or '', row.get('phone') or ''
    details = ', '.join(x for x in (f'NIC {nic}' if nic else '', phone) if x)
    return {'id': row.get('customer_id'), 'name': name, 'nic': nic, 'phone': phone,
            'label': f'{name} ({details})' if details else name}


def allowed_types(payments):
    """
    The payment types that can be used now: a deposit only first, an instalment only after a
    deposit. An online payment on a sale is the reservation deposit.
    """
    if not payments:
        return (TYPE_FULL, TYPE_DEPOSIT)
    if any(p.get('payment_type') == TYPE_DEPOSIT or p.get('payment_method') == 'Online' for p in payments):
        return (TYPE_FULL, TYPE_INSTALMENT)
    return (TYPE_FULL,)


# =============================================================================
# FORMS
# =============================================================================

def parse_id(raw):
    """Positive whole number, or None."""
    text = str(raw or '').strip()
    return int(text) if text.isascii() and text.isdigit() and len(text) <= 10 and 0 < int(text) < 2**31 else None


def parse_amount(raw):
    """Exact text of an amount above 0 with at most 2 decimals, or None."""
    try:
        amount = Decimal(str(raw or '').strip())
        if amount <= 0 or amount >= 10**8 or amount != round(amount, 2):
            return None
    except InvalidOperation:      # not a number at all, or NaN
        return None
    return f'{amount:.2f}'


def parse_bike(raw):
    """'12:100000.00' (motorbike and shown price) -> (12, '100000.00'), or None."""
    bike, _, price = str(raw or '').partition(':')
    bike_id, shown = parse_id(bike), parse_amount(price)
    return (bike_id, shown) if bike_id and shown else None


def parse_lines(raw):
    """
    (lines for create_my_parts_sale, error) from the posted JSON. Only the part, the quantity and
    the shown price are kept: anything else in the request is dropped here.
    """
    try:
        data = json.loads(raw or '[]')
    except (ValueError, RecursionError):
        return [], PARTS_UNREADABLE
    if not isinstance(data, list) or not all(isinstance(x, dict) for x in data):
        return [], PARTS_UNREADABLE
    if not data:
        return [], PARTS_REQUIRED
    if len(data) > MAX_LINES:
        return [], f'A sale can have at most {MAX_LINES} spare-part lines.'
    lines = []
    for number, line in enumerate(data, 1):
        stock_id, quantity, price = (line.get(k) for k in ('stock_id', 'quantity', 'shown_price'))
        if parse_id(stock_id) is None:
            return [], f'Line {number}: choose a spare part.'
        if parse_id(quantity) is None:
            return [], f'Line {number}: the quantity must be a whole number of at least 1.'
        if parse_amount(price) is None:
            return [], f'Line {number}: the price is missing. Choose the part again.'
        lines.append({'stock_id': parse_id(stock_id), 'quantity': parse_id(quantity), 'shown_price': parse_amount(price)})
    return lines, None


def sale_error(code, error):
    """(field, message) for a refused sale; the database sentence that names the part when it has one."""
    field, message = SALE_ERRORS[code]
    detail = getattr(error, 'details', None)
    if code in DETAIL_CODES and isinstance(detail, str) and detail.strip():
        message = detail.strip()
        if code == 'PRICE_CHANGED':
            message += ' Check the total, then save again.'
    return field, message


def stock_refusal(text):
    """The stock trigger's sentence without its advice for staff, or None for any other error."""
    text = (text or '').strip()
    if not text.startswith(STOCK_REFUSED_PREFIX):
        return None
    return text.split(STOCK_REFUSED_STAFF_ADVICE)[0]
