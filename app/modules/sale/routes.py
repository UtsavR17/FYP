import json
import math
import re
import uuid

from flask import render_template, request, redirect, url_for, jsonify, session
from app.modules.sale import bp
from app.auth.decorators import login_required
from app.supabase_client import supabase
from app.utils.pagination import paginate
from app.utils.flash_messages import flash_success, flash_error, flash_warning
from app.utils.validators import required_fields, is_positive_number
from app.utils.order_ref import format_order_ref
from app.utils.ids import display_id, legacy_ref, parse_id_query, typed_id
from app.utils.text import norm
from app.modules.online_order.routes import today_mauritius
from app.modules.reservation_application.data import held_bikes
from app.modules.payment.routes import CENT, payment_summary, _is_online_payment
from app.modules.stock.routes import is_unique_violation
from app.utils.customer_validation import validate_customer


# Shown wherever a sale has no salesperson (online reservations have none).
NO_EMPLOYEE_LABEL = 'Not assigned'

# Only employees with this role are offered as the salesperson (DEC-13), compared trimmed
# and case-insensitively.
SALESPERSON_ROLE = 'Salesperson'
NO_SALESPERSON_HELP = 'Create a role named Salesperson and assign it to employees.'

# A motorbike can be sold only while it is Available. Checked on Create and when Edit
# changes the bike; the database (Sale_unique_bike) remains the final guard.
BIKE_UNAVAILABLE_MSG = 'This motorbike is no longer available.'
BIKE_ALREADY_SOLD_MSG = ('This motorbike is already linked to another sale. '
                         'Each bike can only be sold once.')
BIKE_CHECK_FAILED_MSG = ('Could not check whether this motorbike is available. '
                         'Nothing was saved; please try again.')
# A Pending or Approved reservation application (Task 68) holds an Available motorbike.
BIKE_HELD_MSG = ('This motorbike is held for reservation application {application}. '
                 'It cannot be sold unless that application is rejected or expires.')
HELD_BIKES_FAILED_MSG = ('Could not check which motorbikes are held for a reservation application. '
                         'A held motorbike may be listed below; saving it will be refused.')
SALE_ROLLED_BACK_MSG = ('The sale was not recorded because the motorbike could not be '
                        'marked as Sold. Please try again.')
# Sale types. A Motorcycle sale has one motorbike; a Spare Part sale has Sale_Item lines and
# no motorbike. Spare-part sales are saved by the record_spare_part_sale database function,
# and their stock is deducted by the Payment trigger when the first payment is recorded.
# The Admin Panel never changes Stock.QOH for a sale.
SALE_TYPE_MOTORCYCLE = 'Motorcycle'
SALE_TYPE_PARTS = 'Spare Part'
SALE_TYPE_CHOICES = ((SALE_TYPE_MOTORCYCLE, 'Motorcycle'), (SALE_TYPE_PARTS, 'Spare Parts'))
SALE_TYPE_REQUIRED_MSG = 'Choose the sale type: Motorcycle or Spare Parts.'
MAX_SALE_LINES = 50
MAX_WARRANTY_MONTHS = 120
ITEM_LABEL_MAX = 150
SALE_FORM_TOKEN_KEY = 'sale_form_token'
SALE_RESUBMITTED_MSG = ('This sale appears to have already been submitted. '
                        'Check the Sales list before trying again.')
PARTS_RECORDED_MSG = ('Sale {sale} recorded. Record the first payment below. '
                      'Stock is deducted when the payment is saved.')
PARTS_ID_UNREADABLE_MSG = ('The spare-part sale was recorded, but its number could not be read. '
                           'Find it at the top of the Sales list.')
# The database gave no readable answer, so the sale may or may not have been saved.
PARTS_SAVE_UNKNOWN_MSG = ('Could not confirm that the sale was saved. '
                          'Check the Sales list before entering it again.')
PRICES_REFRESHED_MSG = ('The prices on the form were updated from the catalogue. '
                        'Check the lines and the total, then save again.')
PARTS_LOAD_FAILED_MSG = 'Could not load the spare parts. Please try again.'
CATEGORY_INVALID_MSG = 'Choose a valid category.'
CATEGORIES_FAILED_MSG = 'Could not load the spare-part categories. Reload the page to try again.'
# Database errors raised on purpose by the sale functions (RAISE EXCEPTION, and the
# 'Not authorised.' check): their message is written for the admin and is shown as it is.
READABLE_DB_CODES = ('P0001', '42501')
SALE_TYPE_FILTERS = (('', 'All'), (SALE_TYPE_MOTORCYCLE, 'Motorcycle'), (SALE_TYPE_PARTS, 'Spare Part'))
PARTS_LABEL = 'Spare parts'
PARTS_EDIT_BLOCKED_MSG = ('Spare part sales cannot be edited. '
                          'Delete and re-enter the sale if payments have not been taken.')
PARTS_DELETED_MSG = 'Sale deleted.'
PARTS_DELETE_FAILED_MSG = 'Could not delete the sale. Please try again.'
PARTS_ITEMS_FAILED_MSG = 'Could not load the items of this sale.'
SALE_LOAD_FAILED_MSG = 'Could not load the sale, please try again.'
STOCK_PENDING_TEXT = 'Stock: not deducted yet (deducted when the first payment is recorded)'
STOCK_DONE_TEXT = 'Stock: deducted'

# Customer picker (search by name, NIC or phone) and quick-add on the sale form.
# The picker never returns a customer's email or address.
CUSTOMER_SEARCH_MIN = 2
CUSTOMER_SEARCH_LIMIT = 20
# Rows read when more than one word must match: the database filters on the first word
# only and the other words are matched here, so read more than the 20 shown.
CUSTOMER_SEARCH_FETCH = 200
# Removed from the search text: they would change the meaning of the database filter.
CUSTOMER_SEARCH_STRIP = str.maketrans('', '', ',()%*"\\')
CUSTOMER_PICK_COLUMNS = 'CustomerID, FirstName, LastName, NIC, PhoneNumber'
CUSTOMER_REQUIRED_MSG = 'Customer is required.'
CUSTOMER_INVALID_MSG = 'Please select a valid customer.'
CUSTOMER_CHECK_FAILED_MSG = 'Could not check the selected customer. Please try again.'
CUSTOMER_EMAIL_WARNING = 'A customer with this email already exists.'
# Quick-add only answers requests sent by the sale form script (a custom header that a
# form on another site cannot send), on top of login_required.
QUICK_ADD_HEADER = 'X-Requested-With'
QUICK_ADD_HEADER_VALUE = 'XMLHttpRequest'
QUICK_ADD_BAD_REQUEST_MSG = 'Add the customer from the Add New Customer form on the sale page.'
QUICK_ADD_FAILED_MSG = 'Could not add the customer. Please try again.'
DUPLICATE_CHECK_FAILED_MSG = 'Could not check for an existing customer. Please try again.'
DUPLICATE_FIELD_MSGS = {
    'NIC': 'A customer with this NIC number already exists.',
    'PhoneNumber': 'A customer with this phone number already exists.',
}
SALE_ROLLBACK_FAILED_MSG = ('Sale {sale} was saved but the motorbike could not be marked as Sold, '
                            'and the sale could not be removed. Open the sale and check the '
                            'motorbike status.')


# Helpers -----------------------------------

class _SaleRolledBack(Exception):
    """Raised inside create() after a sale was removed again; the form is re-rendered."""


def _inserted_sale_id(result):
    """SaleID of the row returned by an insert, or None when it cannot be read."""
    try:
        rows = result.data
        row = rows[0] if isinstance(rows, list) else rows
        sale_id = row.get('SaleID')
    except Exception:
        return None
    if isinstance(sale_id, bool) or not isinstance(sale_id, int) or sale_id <= 0:
        return None
    return sale_id


def _server_sale_date():
    """
    The date of a new sale, always set here and never taken from the form: today's date
    in Mauritius (UTC+4). The server's own date is not used, because Render runs in UTC and
    that date is a day behind between 00:00 and 04:00 Mauritius time.
    """
    return today_mauritius().isoformat()


def _build_bike_label(nb_id, year, model_desc, brand_name, colour=None):
    """Display label for a New_MotorBike record: 'x - Brand Model (Year), Colour'."""
    label = f"{display_id(nb_id)} - {brand_name} {model_desc} ({year})"
    return f"{label}, {colour}" if colour else label


def _bike_label_from_row(b, model_lookup):
    m_info = model_lookup.get(b.get('Model_Model_No'), {})
    return _build_bike_label(
        b['NB_ID'],
        b.get('Year', '?'),
        m_info.get('description', 'Unknown Model'),
        m_info.get('brand_name', 'Unknown Brand'),
        b.get('Color_Color'),
    )


def _bike_option_label(b, model_lookup):
    """Bike select option: 'id - Brand Model (Year), Colour - Rs. price - VIN x'."""
    price = b.get('Price')
    price_text = f"Rs. {float(price):,.2f}" if price is not None else 'price not set'
    vin = str(b.get('VIN') or '').strip()
    return f"{_bike_label_from_row(b, model_lookup)} - {price_text} - VIN {vin or 'not recorded'}"


def _salesperson_options(current_employee_id=None):
    """
    (options, has_salespeople): employees whose role is SALESPERSON_ROLE. On Edit,
    a saved employee who is not a salesperson is still listed, marked, so the
    sale can be saved unchanged.
    """
    try:
        roles = supabase.table('Role').select('Role_ID, Role_Name').execute().data or []
        role_ids = [r['Role_ID'] for r in roles if norm(r.get('Role_Name')) == norm(SALESPERSON_ROLE)]
        employees = (
            supabase.table('Employee')
            .select('EmployeeID, FirstName, LastName, Role_Role_ID')
            .order('LastName')
            .execute()
        ).data or []
    except Exception:
        return [], False
    options = [
        (e['EmployeeID'], f"{e['FirstName']} {e['LastName']}")
        for e in employees if e.get('Role_Role_ID') in role_ids
    ]
    has_salespeople = bool(options)
    if current_employee_id and current_employee_id not in {eid for eid, _ in options}:
        current = next((e for e in employees if e['EmployeeID'] == current_employee_id), None)
        if current:
            options.insert(0, (current['EmployeeID'],
                               f"{current['FirstName']} {current['LastName']} (not a salesperson)"))
    return options, has_salespeople


def _get_brand_model_lookups():
    """Fetch Brand and Model lookups for bike label building."""
    brand_lookup = {}
    model_lookup = {}

    try:
        br = supabase.table('Brand').select('Brand_ID, Brand_Name').execute()
        brand_lookup = {r['Brand_ID']: r['Brand_Name'] for r in (br.data or [])}
    except Exception:
        pass

    try:
        ml = (
            supabase.table('Model')
            .select('Model_No, Brand_Brand_ID, Description')
            .execute()
        )
        for m in (ml.data or []):
            brand_name = brand_lookup.get(m.get('Brand_Brand_ID'), 'Unknown Brand')
            model_lookup[m['Model_No']] = {
                'description': m['Description'],
                'brand_name':  brand_name,
            }
    except Exception:
        pass

    return brand_lookup, model_lookup


def _get_form_options(current_nb_id=None, current_employee_id=None):
    """
    Fetch dropdown options for the Sale Create and Edit forms. Customers are not
    loaded here: the form searches them (customer_search) instead.

    bike_options:     (NB_ID, label) - Available bikes only on Create, without those
                      held for a reservation application.
                      On Edit, also includes the currently linked bike.
    employee_options: (EmployeeID, 'FirstName LastName') ordered by LastName.

    Returns:
        bike_options, employee_options, has_available_bikes, bike_prices, has_salespeople
    """
    bike_options      = []
    employee_options  = []

    _, model_lookup = _get_brand_model_lookups()

    # # Fetch Available bikes
    # try:
    #     available_bikes = (
    #         supabase.table('New_MotorBike')
    #         .select('NB_ID, Year, Model_Model_No, Status')
    #         .eq('Status', 'Available')
    #         .order('NB_ID')
    #         .execute()
    #     )
    #     for b in (available_bikes.data or []):
    #         m_info = model_lookup.get(b.get('Model_Model_No'), {})
    #         label  = _build_bike_label(
    #             b['NB_ID'],
    #             b.get('Year', '?'),
    #             m_info.get('description', 'Unknown Model'),
    #             m_info.get('brand_name', 'Unknown Brand')
    #         )
    #         bike_options.append((b['NB_ID'], label))
    # except Exception:
    #     pass



    # Bikes held for a reservation application are left out. If that cannot be read the list
    # is shown with a warning, and _bike_unavailable_error refuses the save.
    held = {}
    try:
        held = held_bikes(supabase)
    except Exception:
        if request.method == 'GET':
            flash_warning(HELD_BIKES_FAILED_MSG)

    # Fetch Available bikes
    bike_prices = {}
    try:
        available_bikes = (
            supabase.table('New_MotorBike')
            .select('NB_ID, Year, Model_Model_No, Status, Price, Color_Color, VIN')
            .eq('Status', 'Available')
            .order('NB_ID')
            .execute()
        )
        for b in (available_bikes.data or []):
            if b['NB_ID'] in held:
                continue
            bike_options.append((b['NB_ID'], _bike_option_label(b, model_lookup)))
            bike_prices[b['NB_ID']] = float(b.get('Price') or 0)
    except Exception:
        pass

        # On Edit, include the currently linked bike if it is not already in the list
    if current_nb_id is not None:
        ids_in_options = {bid for bid, _ in bike_options}
        if current_nb_id not in ids_in_options:
            try:
                curr = (
                    supabase.table('New_MotorBike')
                    .select('NB_ID, Year, Model_Model_No, Price, Color_Color, VIN')
                    .eq('NB_ID', current_nb_id)
                    .single()
                    .execute()
                )
                b = curr.data
                # Insert at the beginning so it is pre-selected easily
                bike_options.insert(0, (b['NB_ID'], _bike_option_label(b, model_lookup)))
                bike_prices[b['NB_ID']] = float(b.get('Price') or 0)
            except Exception:
                pass

    has_available_bikes = len(bike_options) > 0

    employee_options, has_salespeople = _salesperson_options(current_employee_id)

    return bike_options, employee_options, has_available_bikes, bike_prices, has_salespeople


def _set_bike_status(nb_id, status):
    """
    Update a New_MotorBike record's Status field.
    Called after sale create, edit, or delete to keep bike availability current.
    Returns True when the bike row was updated, False when the update failed or
    matched no row. Callers decide whether a failure matters (Create rolls back).
    """
    try:
        result = supabase.table('New_MotorBike').update(
            {'Status': status}
        ).eq('NB_ID', nb_id).execute()
    except Exception:
        return False
    return bool(result.data)


def _bike_unavailable_error(nb_id):
    """
    Field error when this motorbike cannot be sold now, or None when the sale may go ahead.
    A bike that is not Available gets BIKE_ALREADY_SOLD_MSG when another sale already
    holds it, otherwise BIKE_UNAVAILABLE_MSG (for example Reserved, or missing). An Available
    bike held for a reservation application gets BIKE_HELD_MSG.
    Raises on a database error, so the caller refuses the save.
    """
    rows = (
        supabase.table('New_MotorBike')
        .select('NB_ID, Status')
        .eq('NB_ID', nb_id)
        .execute()
    ).data or []
    if rows and rows[0].get('Status') == 'Available':
        application_id = held_bikes(supabase).get(nb_id)
        return BIKE_HELD_MSG.format(application=application_id) if application_id else None
    if rows:
        held = (
            supabase.table('Sale')
            .select('SaleID')
            .eq('New_MotorBike_NB_ID', nb_id)
            .limit(1)
            .execute()
        ).data or []
        if held:
            return BIKE_ALREADY_SOLD_MSG
    return BIKE_UNAVAILABLE_MSG


def _remove_sale_after_failed_status(sale_id, nb_id):
    """Delete the sale just inserted (by id, or by its unique bike). True when removed."""
    try:
        query = supabase.table('Sale').delete()
        query = query.eq('SaleID', sale_id) if sale_id is not None else query.eq('New_MotorBike_NB_ID', nb_id)
        query.execute()
        return True
    except Exception:
        return False


def _customer_json(row):
    """Picker entry for one Customer row: id, label, name, NIC and phone only."""
    name = ' '.join(str(x).strip() for x in (row.get('FirstName'), row.get('LastName')) if x)
    name = name or f"Customer {display_id(row.get('CustomerID'))}"
    nic = str(row.get('NIC') or '').strip()
    phone = str(row.get('PhoneNumber') or '').strip()
    details = ', '.join(x for x in (f'NIC {nic}' if nic else '', phone) if x)
    return {
        'id': row.get('CustomerID'),
        'label': f'{name} ({details})' if details else name,
        'name': name,
        'nic': nic,
        'phone': phone,
    }


def _customer_search_tokens(raw):
    """Lower-cased search words, or [] when the text is shorter than CUSTOMER_SEARCH_MIN."""
    text = norm((raw or '').translate(CUSTOMER_SEARCH_STRIP))
    if len(text) < CUSTOMER_SEARCH_MIN:
        return []
    return text.split()


def _search_customers(raw):
    """
    Up to CUSTOMER_SEARCH_LIMIT picker entries matching every word, ordered by name.
    The database filters on the first word (name, NIC or phone); every word is then
    matched here with norm(). Raises on a database error.
    """
    tokens = _customer_search_tokens(raw)
    if not tokens:
        return []
    pattern = f'*{tokens[0]}*'
    rows = (
        supabase.table('Customer')
        .select(CUSTOMER_PICK_COLUMNS)
        .or_(f'FirstName.ilike.{pattern},LastName.ilike.{pattern},'
             f'NIC.ilike.{pattern},PhoneNumber.ilike.{pattern}')
        .order('LastName')
        .order('FirstName')
        .limit(CUSTOMER_SEARCH_LIMIT if len(tokens) == 1 else CUSTOMER_SEARCH_FETCH)
        .execute()
    ).data or []

    def haystack(r):
        return ' '.join(norm(r.get(c)) for c in ('FirstName', 'LastName', 'NIC', 'PhoneNumber'))

    matches = [r for r in rows if all(t in haystack(r) for t in tokens)]
    return [_customer_json(r) for r in matches[:CUSTOMER_SEARCH_LIMIT]]


def _selected_customer(customer_id):
    """Picker entry of this customer, or None when it does not exist. Raises on a database error."""
    rows = (
        supabase.table('Customer')
        .select(CUSTOMER_PICK_COLUMNS)
        .eq('CustomerID', customer_id)
        .limit(1)
        .execute()
    ).data or []
    rows = [r for r in rows if r.get('CustomerID') == customer_id]
    return _customer_json(rows[0]) if rows else None


def _parse_customer(raw):
    """(customer_id, picker entry, error) for a posted Customer_CustomerID; the customer must exist."""
    raw = (raw or '').strip()
    if not raw:
        return None, None, CUSTOMER_REQUIRED_MSG
    try:
        customer_id = int(raw)
    except ValueError:
        return None, None, CUSTOMER_INVALID_MSG
    if customer_id <= 0:
        return None, None, CUSTOMER_INVALID_MSG
    try:
        entry = _selected_customer(customer_id)
    except Exception:
        return customer_id, None, CUSTOMER_CHECK_FAILED_MSG
    if entry is None:
        return None, None, CUSTOMER_INVALID_MSG
    return customer_id, entry, None


def _duplicate_customer(nic, phone):
    """
    {field, id, label, name, nic, phone} of an existing customer with this NIC or phone
    number, or None. Two exact-match queries (no filter text is built from the values).
    Raises on a database error.
    """
    for field, value in (('NIC', nic), ('PhoneNumber', phone)):
        rows = (
            supabase.table('Customer')
            .select(CUSTOMER_PICK_COLUMNS)
            .eq(field, value)
            .limit(1)
            .execute()
        ).data or []
        rows = [r for r in rows if norm(r.get(field)) == norm(value)]
        if rows:
            return {'field': field, **_customer_json(rows[0])}
    return None


def _email_in_use(email):
    """True when another customer already has this email (case-insensitive). False on a database error."""
    try:
        rows = (
            supabase.table('Customer')
            .select('CustomerID, Email')
            .ilike('Email', email)
            .limit(10)
            .execute()
        ).data or []
    except Exception:
        return False
    return any(norm(r.get('Email')) == norm(email) for r in rows)


def _duplicate_field_from_error(error_text):
    """'NIC' or 'PhoneNumber' when a unique-violation message names that column, else None."""
    text = (error_text or '').lower()
    if 'nic' in text:
        return 'NIC'
    if 'phone' in text:
        return 'PhoneNumber'
    return None


def _strict_int(value):
    """int for a whole number (int, integral float or digit string), else None. Booleans are refused."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value) if math.isfinite(value) and value.is_integer() else None
    if isinstance(value, str) and re.fullmatch(r'[+-]?\d+', value.strip()):
        return int(value.strip())
    return None


def _price_value(value):
    """Non-negative finite price as a float (number or numeric string), else None."""
    if isinstance(value, bool) or value is None:
        return None
    try:
        price = float(value)
    except (TypeError, ValueError):
        return None
    return price if math.isfinite(price) and price >= 0 else None


def _sale_item_label(name, brand, size):
    """'Name (Brand) [Size]' with empty parts left out (same rule as sale_item_label in the database)."""
    label = str(name or '').strip()
    if str(brand or '').strip():
        label += f' ({str(brand).strip()})'
    if str(size or '').strip():
        label += f' [{str(size).strip()}]'
    return label


def _category_options():
    """[{id, name}] of every spare-part category, by name. Raises on a database error."""
    rows = (
        supabase.table('Category')
        .select('CAT_ID, CAT_desc')
        .order('CAT_desc')
        .execute()
    ).data or []
    return [{'id': r['CAT_ID'], 'name': str(r.get('CAT_desc') or '').strip() or f"Category {r['CAT_ID']}"}
            for r in rows if r.get('CAT_ID') is not None]


def _parts_for_category(category_id):
    """
    In-stock spare parts of one category for the sale form, sorted by part name.
    Three queries at most: Spare_Parts of the category, their Stock rows with QOH above 0,
    then the brands of those rows. Raises on a database error.
    """
    parts = (
        supabase.table('Spare_Parts')
        .select('SP_id, SP_name')
        .eq('Category_CAT_ID', category_id)
        .execute()
    ).data or []
    names = {p['SP_id']: str(p.get('SP_name') or '').strip()
             for p in parts if p.get('SP_id') is not None}
    if not names:
        return []

    stock = (
        supabase.table('Stock')
        .select('Stock_ID, Size, QOH, S_Price, Warranty, Spare_Parts_SP_id, Brand_Brand_ID')
        .in_('Spare_Parts_SP_id', sorted(names))
        .gt('QOH', 0)
        .execute()
    ).data or []
    stock = [s for s in stock
             if s.get('Spare_Parts_SP_id') in names
             and (_strict_int(s.get('QOH')) or 0) > 0
             and _price_value(s.get('S_Price')) is not None]
    if not stock:
        return []

    brand_ids = sorted({s['Brand_Brand_ID'] for s in stock if s.get('Brand_Brand_ID') is not None})
    brands = {}
    if brand_ids:
        rows = (
            supabase.table('Brand')
            .select('Brand_ID, Brand_Name')
            .in_('Brand_ID', brand_ids)
            .execute()
        ).data or []
        brands = {b['Brand_ID']: str(b.get('Brand_Name') or '').strip() for b in rows}

    items = []
    for s in stock:
        part_name = names[s['Spare_Parts_SP_id']]
        brand = brands.get(s.get('Brand_Brand_ID'), '')
        size = str(s.get('Size') or '').strip()
        items.append({
            'stock_id': s['Stock_ID'],
            'label': _sale_item_label(part_name, brand, size),
            'part_name': part_name,
            'brand': brand,
            'size': size,
            'price': _price_value(s.get('S_Price')),
            'warranty': max(0, _strict_int(s.get('Warranty')) or 0),
            'qoh': _strict_int(s.get('QOH')),
        })
    items.sort(key=lambda i: (norm(i['part_name']), norm(i['brand']), norm(i['size']), i['stock_id']))
    return items


def _parse_salesperson(raw, employee_options):
    """(employee_id or None, error or None): optional, and must be one of the offered salespeople."""
    raw = (raw or '').strip()
    if not raw:
        return None, None
    try:
        employee_id = int(raw)
    except ValueError:
        return None, 'Invalid salesperson selection.'
    if employee_id not in {eid for eid, _ in employee_options}:
        return None, 'Please choose a salesperson from the list.'
    return employee_id, None


def _parse_sale_items(raw):
    """
    Read the spare-part lines posted as items_json.

    Returns (items, preserved, error):
      items      lines for record_spare_part_sale: stock_id, quantity, warranty_months,
                 expected_price (the price shown on screen). No total is ever sent.
      preserved  the posted lines (known keys only) to rebuild the rows after an error.
      error      the first problem found, or None.
    """
    try:
        data = json.loads(raw or '')
    except (TypeError, ValueError):
        return [], [], 'The spare-part lines could not be read. Add the parts again.'
    if not isinstance(data, list) or not data:
        return [], [], 'Add at least one spare part.'

    preserved = []
    for line in data[:MAX_SALE_LINES]:
        if isinstance(line, dict):
            kept = {k: line.get(k) for k in ('category_id', 'stock_id', 'quantity', 'warranty_months',
                                              'expected_price')
                    if isinstance(line.get(k), (int, float, str)) or line.get(k) is None}
            kept['label'] = str(line.get('label') or '')[:ITEM_LABEL_MAX]
            preserved.append(kept)
    if len(data) > MAX_SALE_LINES:
        return [], preserved, f'A sale can have at most {MAX_SALE_LINES} spare-part lines.'

    items, seen = [], set()
    for number, line in enumerate(data, 1):
        if not isinstance(line, dict):
            return [], preserved, f'Line {number} could not be read. Remove it and add the part again.'
        stock_id = _strict_int(line.get('stock_id'))
        quantity = _strict_int(line.get('quantity'))
        warranty = _strict_int(line.get('warranty_months'))
        price = _price_value(line.get('expected_price'))
        if stock_id is None or stock_id <= 0:
            return [], preserved, f'Line {number}: choose a spare part.'
        if quantity is None or quantity < 1:
            return [], preserved, f'Line {number}: the quantity must be a whole number of at least 1.'
        if warranty is None or not 0 <= warranty <= MAX_WARRANTY_MONTHS:
            return [], preserved, (f'Line {number}: the warranty must be a whole number of months '
                                   f'from 0 to {MAX_WARRANTY_MONTHS}.')
        if price is None:
            return [], preserved, f'Line {number}: the price is missing. Choose the part again.'
        if stock_id in seen:
            return [], preserved, 'The same part appears on two lines. Combine them into one line.'
        seen.add(stock_id)
        items.append({'stock_id': stock_id, 'quantity': quantity,
                      'warranty_months': warranty, 'expected_price': price})
    return items, preserved, None


def _db_error_message(error):
    """The text to show for a database error: the message only, never the raw error object."""
    message = getattr(error, 'message', None)
    if isinstance(message, str) and message.strip():
        if getattr(error, 'code', None) in READABLE_DB_CODES:
            return message.strip()
        return f'Could not record the sale: {message.strip()}'
    return PARTS_SAVE_UNKNOWN_MSG


def _is_price_change(message):
    return message.startswith('The price of ') and ' changed to Rs. ' in message


def _refresh_prices(preserved):
    """
    Put the current S_Price into each preserved line (one query) and keep the old one in
    price_was so the form can show what changed. True when it worked.
    """
    ids = sorted({sid for sid in (_strict_int(line.get('stock_id')) for line in preserved) if sid})
    if not ids:
        return False
    try:
        rows = (
            supabase.table('Stock')
            .select('Stock_ID, S_Price')
            .in_('Stock_ID', ids)
            .execute()
        ).data or []
    except Exception:
        return False
    prices = {r['Stock_ID']: _price_value(r.get('S_Price')) for r in rows}
    for line in preserved:
        price = prices.get(_strict_int(line.get('stock_id')))
        if price is None:
            continue
        old = _price_value(line.get('expected_price'))
        if old is not None and abs(old - price) > CENT:
            line['price_was'] = old
        line['expected_price'] = price
    return True


def _rpc_sale_id(data):
    """SaleID returned by record_spare_part_sale, or None when it cannot be read."""
    if isinstance(data, list) and len(data) == 1:
        data = data[0]
    sale_id = _strict_int(data)
    return sale_id if sale_id and sale_id > 0 else None


def _create_spare_part_sale(form_data, employee_options):
    """
    Save a Spare Part sale through record_spare_part_sale. Stock is not touched here:
    the Payment trigger deducts it when the first payment is recorded.

    Returns a redirect, or (errors, selected_customer, items_json) to show the form again.
    """
    posted_token = form_data.get('form_token', '')
    session_token = session.pop(SALE_FORM_TOKEN_KEY, None)
    if not posted_token or posted_token != session_token:
        flash_error(SALE_RESUBMITTED_MSG)
        return redirect(url_for('sale.index'))

    errors = {}
    customer_id, selected_customer, customer_error = _parse_customer(form_data.get('Customer_CustomerID'))
    if customer_error:
        errors['Customer_CustomerID'] = customer_error
        if customer_id is None:
            form_data['Customer_CustomerID'] = ''

    sale_date = form_data['SaleDate']

    employee_id, employee_error = _parse_salesperson(form_data.get('Employee_EmployeeID'), employee_options)
    if employee_error:
        errors['Employee_EmployeeID'] = employee_error

    items, preserved, items_error = _parse_sale_items(form_data.get('items_json'))
    if items_error:
        errors['items'] = items_error

    if errors:
        return errors, selected_customer, json.dumps(preserved)

    try:
        result = supabase.rpc('record_spare_part_sale', {
            'p_customer_id': customer_id,
            'p_employee_id': employee_id,
            'p_sale_date':   sale_date,
            'p_items':       items,
        }).execute()
    except Exception as e:
        # Shown as it is; never retried automatically.
        message = _db_error_message(e)
        flash_error(message)
        if _is_price_change(message) and _refresh_prices(preserved):
            flash_warning(PRICES_REFRESHED_MSG)
        return errors, selected_customer, json.dumps(preserved)

    sale_id = _rpc_sale_id(result.data)
    if sale_id is None:
        flash_success(PARTS_ID_UNREADABLE_MSG)
        return redirect(url_for('sale.index'))
    flash_success(PARTS_RECORDED_MSG.format(sale=sale_id))
    return redirect(url_for('payment.create', sale=sale_id))


def _render_create_form(form_data, errors, selected_customer, items_json, bike_options, employee_options,
                        has_available_bikes, bike_prices, has_salespeople):
    """Render Record Sale with a fresh one-time token and the spare-part categories."""
    form_token = str(uuid.uuid4())
    session[SALE_FORM_TOKEN_KEY] = form_token
    try:
        category_options = _category_options()
    except Exception:
        category_options = []
        flash_error(CATEGORIES_FAILED_MSG)
    return render_template(
        'modules/sale/form.html',
        form_data=form_data,
        errors=errors,
        is_edit=False,
        selected_customer=selected_customer,
        bike_options=bike_options,
        employee_options=employee_options,
        has_salespeople=has_salespeople,
        no_salesperson_help=NO_SALESPERSON_HELP,
        has_available_bikes=has_available_bikes,
        bike_prices=bike_prices,
        sale_type_choices=SALE_TYPE_CHOICES,
        category_options=category_options,
        items_json=items_json or '[]',
        form_token=form_token,
    )


def _is_parts_sale(record):
    return (record or {}).get('SaleType') == SALE_TYPE_PARTS


def _sale_type(record):
    """SaleType of a Sale row; rows saved before the column existed are Motorcycle sales."""
    return (record or {}).get('SaleType') or SALE_TYPE_MOTORCYCLE


def _parts_label(count):
    return f"{PARTS_LABEL} ({count} item{'' if count == 1 else 's'})"


def _label_parts_sales(records):
    """
    'Spare parts (N items)' for the spare-part sales of one list page, N being the number of
    lines. All their items come from a single in_ query; on an error the label stays
    'Spare parts'.
    """
    ids = [r['SaleID'] for r in records if _is_parts_sale(r) and r.get('SaleID') is not None]
    if not ids:
        return
    try:
        rows = (
            supabase.table('Sale_Item')
            .select('Sale_SaleID, SaleItemID')
            .in_('Sale_SaleID', ids)
            .execute()
        ).data or []
    except Exception:
        return
    counts = {}
    for row in rows:
        counts[row.get('Sale_SaleID')] = counts.get(row.get('Sale_SaleID'), 0) + 1
    for r in records:
        if _is_parts_sale(r):
            r['_bike_label'] = _parts_label(counts.get(r.get('SaleID'), 0))


def _sale_items(sale_id):
    """(lines with '_line_total', grand total) of a spare-part sale, in one query. Raises on error."""
    rows = (
        supabase.table('Sale_Item')
        .select('SaleItemID, ItemDescription, Quantity, UnitPrice, Warranty_Months')
        .eq('Sale_SaleID', sale_id)
        .order('SaleItemID')
        .execute()
    ).data or []
    total = 0.0
    for row in rows:
        row['_line_total'] = round(int(row.get('Quantity') or 0) * float(row.get('UnitPrice') or 0), 2)
        total += row['_line_total']
    return rows, round(total, 2)


def _delete_spare_part_sale(sale_id):
    """
    Delete a spare-part sale with delete_spare_part_sale. The database refuses it while
    payments exist and puts the stock back only when it was deducted.
    """
    try:
        supabase.rpc('delete_spare_part_sale', {'p_sale_id': sale_id}).execute()
    except Exception as e:
        message = getattr(e, 'message', None)
        if isinstance(message, str) and message.strip():
            if getattr(e, 'code', None) in READABLE_DB_CODES:
                flash_error(message.strip())
            else:
                flash_error(f'Could not delete the sale: {message.strip()}')
        else:
            flash_error(PARTS_DELETE_FAILED_MSG)
        return redirect(url_for('sale.index'))
    flash_success(PARTS_DELETED_MSG)
    return redirect(url_for('sale.index'))


def _reservation_order_for_sale(sale_id):
    """
    OrderID of the online reservation that created this sale, or None.
    Raises on a database error so callers can refuse unsafe changes.
    """
    rows = (
        supabase.table('Online_Order')
        .select('OrderID')
        .eq('Sale_SaleID', sale_id)
        .limit(1)
        .execute()
    ).data or []
    return rows[0]['OrderID'] if rows else None


def _reservation_orders_by_sale():
    """{SaleID: OrderID} for every online reservation linked to a sale (list page)."""
    try:
        rows = (
            supabase.table('Online_Order')
            .select('OrderID, Sale_SaleID')
            .eq('OrderType', 'Reservation')
            .execute()
        ).data or []
    except Exception:
        return None
    return {r['Sale_SaleID']: r['OrderID'] for r in rows if r.get('Sale_SaleID')}


def _enrich_sales(all_records):
    """Enrich sale records with resolved Customer, Bike, and Employee names."""
    customer_lookup = {}
    try:
        cust = (
            supabase.table('Customer')
            .select('CustomerID, FirstName, LastName')
            .execute()
        )
        customer_lookup = {
            r['CustomerID']: f"{r['FirstName']} {r['LastName']}"
            for r in (cust.data or [])
        }
    except Exception:
        pass

    emp_lookup = {}
    try:
        emp = (
            supabase.table('Employee')
            .select('EmployeeID, FirstName, LastName')
            .execute()
        )
        emp_lookup = {
            r['EmployeeID']: f"{r['FirstName']} {r['LastName']}"
            for r in (emp.data or [])
        }
    except Exception:
        pass

    _, model_lookup = _get_brand_model_lookups()

    bike_lookup = {}
    try:
        bikes = (
            supabase.table('New_MotorBike')
            .select('NB_ID, Year, Model_Model_No, Color_Color')
            .execute()
        )
        for b in (bikes.data or []):
            bike_lookup[b['NB_ID']] = _bike_label_from_row(b, model_lookup)
    except Exception:
        pass

    for sale in all_records:
        sale['_customer_name'] = customer_lookup.get(
            sale.get('Customer_CustomerID'), '-'
        )
        sale['_bike_label'] = PARTS_LABEL if _is_parts_sale(sale) else bike_lookup.get(
            sale.get('New_MotorBike_NB_ID'), '-'
        )
        emp_id = sale.get('Employee_EmployeeID')
        sale['_employee_name'] = emp_lookup.get(emp_id, '-') if emp_id else NO_EMPLOYEE_LABEL

    return all_records


def _add_payment_status(sales):
    """Sets '_pay' (payment_summary) on each sale from a single payments query; None on error."""
    try:
        rows = (
            supabase.table('Payment')
            .select('PaymentID, Sale_SaleID, AmountPaid')
            .execute()
        ).data or []
    except Exception:
        for s in sales:
            s['_pay'] = None
        return
    by_sale = {}
    for r in rows:
        if r.get('Sale_SaleID'):
            by_sale.setdefault(r['Sale_SaleID'], []).append(r)
    for s in sales:
        s['_pay'] = payment_summary(s.get('TotalAmount'), by_sale.get(s.get('SaleID'), []))


# ─── Routes ──────────────────────────────────────────────────────────────────

@bp.route('/')
@login_required
def index():
    search_query = request.args.get('q', '').strip()
    page = request.args.get('page', 1, type=int)
    type_filter = request.args.get('type', '').strip()
    if type_filter not in (SALE_TYPE_MOTORCYCLE, SALE_TYPE_PARTS):
        type_filter = ''

    try:
        result = (
            supabase.table('Sale')
            .select('*')
            .order('SaleID', desc=True)
            .execute()
        )
        all_records = result.data or []
    except Exception as e:
        flash_error(f'Could not load sales: {str(e)}')
        all_records = []

    if type_filter:
        all_records = [r for r in all_records if _sale_type(r) == type_filter]

    all_records = _enrich_sales(all_records)
    _add_payment_status(all_records)

    reservations = _reservation_orders_by_sale()
    for r in all_records:
        if reservations is None:
            r['_reservation_ref'] = None
            r['_delete_blocked'] = True
        else:
            order_id = reservations.get(r.get('SaleID'))
            r['_reservation_ref'] = format_order_ref(order_id) if order_id else None
            r['_delete_blocked'] = bool(order_id)

    if search_query:
        q = search_query.lower()
        q_sale_id = parse_id_query(search_query, 'sale')        # 5, SALE-5 or #5
        q_bike_id = parse_id_query(search_query, 'motorbike')   # NB-7 (as before)
        all_records = [
            r for r in all_records
            if q in norm(r.get('_customer_name'))
            or q in norm(r.get('_bike_label'))
            or q in legacy_ref('motorbike', r.get('New_MotorBike_NB_ID'))
            or q in norm(r.get('_employee_name'))
            or q in str(r.get('SaleDate', '') or '')
            or (q_sale_id is not None and r.get('SaleID') == q_sale_id)
            or (q_bike_id is not None and r.get('New_MotorBike_NB_ID') == q_bike_id)
        ]

    pagination = paginate(all_records, page, per_page=10)
    _label_parts_sales(pagination['records'])

    return render_template(
        'modules/sale/list.html',
        pagination=pagination,
        search_query=search_query,
        type_filter=type_filter,
        type_filters=SALE_TYPE_FILTERS,
    )


@bp.route('/create', methods=['GET', 'POST'])
@login_required
def create():
    form_data = {}
    errors    = {}
    selected_customer = None

    (bike_options, employee_options, has_available_bikes, bike_prices,
     has_salespeople) = _get_form_options()

    if request.method == 'GET':
        form_data = {'SaleDate': _server_sale_date()}

    if request.method == 'POST':
        form_data = request.form.to_dict()
        # The sale date is set by the server: any SaleDate in the post is ignored.
        form_data['SaleDate'] = _server_sale_date()

        # The sale type decides the form: Spare Part sales go to the database function,
        # Motorcycle sales continue below exactly as before.
        sale_type = (form_data.get('SaleType') or '').strip()
        if sale_type == SALE_TYPE_PARTS:
            outcome = _create_spare_part_sale(form_data, employee_options)
            if not isinstance(outcome, tuple):
                return outcome
            parts_errors, parts_customer, items_json = outcome
            return _render_create_form(form_data, parts_errors, parts_customer, items_json, bike_options,
                                       employee_options, has_available_bikes, bike_prices, has_salespeople)
        if sale_type != SALE_TYPE_MOTORCYCLE:
            errors['SaleType'] = SALE_TYPE_REQUIRED_MSG

        cust_id_raw = form_data.get('Customer_CustomerID', '').strip()
        nb_id_raw   = form_data.get('New_MotorBike_NB_ID', '').strip()
        emp_id_raw  = form_data.get('Employee_EmployeeID', '').strip()
        sale_date   = form_data['SaleDate']
        amount_raw  = form_data.get('TotalAmount', '').strip()

        customer_id, selected_customer, customer_error = _parse_customer(cust_id_raw)
        if customer_error:
            errors['Customer_CustomerID'] = customer_error
            if customer_id is None:
                form_data['Customer_CustomerID'] = ''

        nb_id = None
        if not nb_id_raw:
            errors['New_MotorBike_NB_ID'] = 'Motorbike is required.'
        else:
            try:
                nb_id = int(nb_id_raw)
            except ValueError:
                errors['New_MotorBike_NB_ID'] = 'Please select a valid motorbike.'

        total_amount = None
        if not amount_raw:
            errors['TotalAmount'] = 'Total amount is required.'
        elif not is_positive_number(amount_raw):
            errors['TotalAmount'] = 'Total amount must be a valid number of 0 or more.'
        else:
            total_amount = float(amount_raw)

        employee_id = None
        if emp_id_raw:
            try:
                employee_id = int(emp_id_raw)
            except ValueError:
                errors['Employee_EmployeeID'] = 'Invalid salesperson selection.'
            else:
                if employee_id not in {eid for eid, _ in employee_options}:
                    errors['Employee_EmployeeID'] = 'Please choose a salesperson from the list.'

        bike_check_failed = False
        if not errors:
            try:
                bike_error = _bike_unavailable_error(nb_id)
            except Exception:
                bike_check_failed = True
                flash_error(BIKE_CHECK_FAILED_MSG)
            else:
                if bike_error:
                    errors['New_MotorBike_NB_ID'] = bike_error

        if not errors and not bike_check_failed:
            try:
                result = supabase.table('Sale').insert({
                    'Customer_CustomerID': customer_id,
                    'New_MotorBike_NB_ID': nb_id,
                    'Employee_EmployeeID': employee_id,
                    'SaleDate':            sale_date,
                    'TotalAmount':         total_amount,
                }).execute()
                new_sale_id = _inserted_sale_id(result)

                # Mark the bike as Sold. A sale must never exist while its bike is
                # still Available, so a failed status update removes the sale again.
                if not _set_bike_status(nb_id, 'Sold'):
                    if _remove_sale_after_failed_status(new_sale_id, nb_id):
                        flash_error(SALE_ROLLED_BACK_MSG)
                    else:
                        flash_error(SALE_ROLLBACK_FAILED_MSG.format(
                            sale=new_sale_id if new_sale_id is not None else 'for this motorbike'))
                    raise _SaleRolledBack()

                # Go straight to the locked payment page of the new sale. Without a
                # readable id, or with nothing to pay, fall back as before.
                if new_sale_id is None:
                    flash_success('Sale was recorded successfully.')
                    return redirect(url_for('sale.index'))
                if total_amount <= CENT:
                    flash_success(f'Sale {new_sale_id} recorded.')
                    return redirect(url_for('sale.view', sale_id=new_sale_id))
                flash_success(f'Sale {new_sale_id} recorded. Record the first payment below.')
                return redirect(url_for('payment.create', sale=new_sale_id))
            except _SaleRolledBack:
                pass
            except Exception as e:
                error_msg = str(e)
                if 'duplicate' in error_msg.lower() or 'unique' in error_msg.lower():
                    errors['New_MotorBike_NB_ID'] = (
                        'This motorbike is already linked to another sale. '
                        'Each bike can only be sold once.'
                    )
                else:
                    flash_error(f'Could not record sale: {error_msg}')

    return _render_create_form(form_data, errors, selected_customer, form_data.get('items_json'), bike_options,
                               employee_options, has_available_bikes, bike_prices, has_salespeople)


@bp.route('/edit/<int:sale_id>', methods=['GET', 'POST'])
@login_required
def edit(sale_id):
    try:
        result = (
            supabase.table('Sale')
            .select('*')
            .eq('SaleID', sale_id)
            .single()
            .execute()
        )
        record = result.data
    except Exception:
        flash_error(f'Sale ID {sale_id} was not found.')
        return redirect(url_for('sale.index'))

    if _is_parts_sale(record):
        flash_error(PARTS_EDIT_BLOCKED_MSG)
        return redirect(url_for('sale.view', sale_id=sale_id))

    original_nb_id = record.get('New_MotorBike_NB_ID')
    errors         = {}
    form_data      = record.copy()

    # A sale created by an online reservation keeps its motorbike: the bike
    # field is read-only and any posted bike id is ignored.
    reservation_order_id = None
    bike_locked = False
    try:
        reservation_order_id = _reservation_order_for_sale(sale_id)
        bike_locked = reservation_order_id is not None
    except Exception:
        bike_locked = True
        flash_error('Could not check whether this sale belongs to an online reservation, '
                    'so the motorbike cannot be changed right now.')

    (bike_options, employee_options, has_available_bikes, bike_prices,
     has_salespeople) = _get_form_options(current_nb_id=original_nb_id,
                                          current_employee_id=record.get('Employee_EmployeeID'))

    # Preselect the saved customer in the picker; without it the picker shows the id only.
    selected_customer = None
    if record.get('Customer_CustomerID'):
        try:
            selected_customer = _selected_customer(record['Customer_CustomerID'])
        except Exception:
            selected_customer = None

    if request.method == 'POST':
        form_data = request.form.to_dict()
        # The sale date never changes on edit: any SaleDate in the post is ignored, the
        # stored date is shown again and the update below leaves it out.
        form_data['SaleDate'] = record.get('SaleDate')

        cust_id_raw = form_data.get('Customer_CustomerID', '').strip()
        nb_id_raw   = form_data.get('New_MotorBike_NB_ID', '').strip()
        emp_id_raw  = form_data.get('Employee_EmployeeID', '').strip()
        amount_raw  = form_data.get('TotalAmount', '').strip()

        customer_id, selected_customer, customer_error = _parse_customer(cust_id_raw)
        if customer_error:
            errors['Customer_CustomerID'] = customer_error
            if customer_id is None:
                form_data['Customer_CustomerID'] = ''

        nb_id = None
        if bike_locked:
            # Ignore whatever bike id was posted.
            nb_id = original_nb_id
        elif not nb_id_raw:
            errors['New_MotorBike_NB_ID'] = 'Motorbike is required.'
        else:
            try:
                nb_id = int(nb_id_raw)
            except ValueError:
                errors['New_MotorBike_NB_ID'] = 'Please select a valid motorbike.'

        total_amount = None
        if not amount_raw:
            errors['TotalAmount'] = 'Total amount is required.'
        elif not is_positive_number(amount_raw):
            errors['TotalAmount'] = 'Total amount must be a valid number of 0 or more.'
        else:
            total_amount = float(amount_raw)

        employee_id = None
        if emp_id_raw:
            try:
                employee_id = int(emp_id_raw)
            except ValueError:
                errors['Employee_EmployeeID'] = 'Invalid salesperson selection.'
            else:
                if employee_id not in {eid for eid, _ in employee_options}:
                    errors['Employee_EmployeeID'] = 'Please choose a salesperson from the list.'

        bike_check_failed = False
        if not errors and not bike_locked and nb_id != original_nb_id:
            try:
                bike_error = _bike_unavailable_error(nb_id)
            except Exception:
                bike_check_failed = True
                flash_error(BIKE_CHECK_FAILED_MSG)
            else:
                if bike_error:
                    errors['New_MotorBike_NB_ID'] = bike_error

        if not errors and not bike_check_failed:
            try:
                supabase.table('Sale').update({
                    'Customer_CustomerID': customer_id,
                    'New_MotorBike_NB_ID': nb_id,
                    'Employee_EmployeeID': employee_id,
                    'TotalAmount':         total_amount,
                }).eq('SaleID', sale_id).execute()

                # Handle bike status change (never for a reservation sale)
                if not bike_locked and nb_id != original_nb_id:
                    # Reset the old bike to Available
                    _set_bike_status(original_nb_id, 'Available')
                    # Mark the new bike as Sold
                    _set_bike_status(nb_id, 'Sold')

                flash_success(f'Sale {sale_id} was updated successfully.')
                return redirect(url_for('sale.index'))
            except Exception as e:
                error_msg = str(e)
                if 'duplicate' in error_msg.lower() or 'unique' in error_msg.lower():
                    errors['New_MotorBike_NB_ID'] = (
                        'This motorbike is already linked to another sale. '
                        'Each bike can only be sold once.'
                    )
                else:
                    flash_error(f'Could not update sale: {error_msg}')

    return render_template(
        'modules/sale/form.html',
        form_data=form_data,
        errors=errors,
        is_edit=True,
        record=record,
        selected_customer=selected_customer,
        bike_options=bike_options,
        employee_options=employee_options,
        has_salespeople=has_salespeople,
        no_salesperson_help=NO_SALESPERSON_HELP,
        has_available_bikes=True,  
        bike_prices=bike_prices,
        bike_locked=bike_locked,
        locked_bike_label=dict(bike_options).get(original_nb_id, typed_id('motorbike', original_nb_id)),
        reservation_order_id=reservation_order_id,
        reservation_ref=format_order_ref(reservation_order_id) if reservation_order_id else None,
    )


@bp.route('/parts')
@login_required
def parts_for_category():
    """JSON in-stock parts of ?category_id= for the spare-part lines (see _parts_for_category)."""
    category_id = _strict_int(request.args.get('category_id'))
    if category_id is None or category_id <= 0:
        return jsonify({'error': CATEGORY_INVALID_MSG}), 400
    try:
        return jsonify(_parts_for_category(category_id))
    except Exception:
        return jsonify({'error': PARTS_LOAD_FAILED_MSG}), 500


@bp.route('/customers/search')
@login_required
def customer_search():
    """JSON picker entries for ?q= (at least 2 characters); [] for shorter text."""
    try:
        return jsonify(_search_customers(request.args.get('q', '')))
    except Exception:
        return jsonify({'error': 'Could not search customers. Please try again.'}), 500


@bp.route('/customers/quick-add', methods=['POST'])
@login_required
def customer_quick_add():
    """
    Add a customer from the sale form (JSON or form fields) with the shared validator.
    200 {ok: true, customer[, warning]}; 400 {ok: false, errors};
    409 {ok: false, duplicate: {field, id, label, name, nic, phone}} when the NIC or
    phone number already belongs to a customer.
    """
    if request.headers.get(QUICK_ADD_HEADER) != QUICK_ADD_HEADER_VALUE:
        return jsonify({'ok': False, 'errors': {'form': QUICK_ADD_BAD_REQUEST_MSG}}), 400

    data = request.get_json(silent=True) if request.is_json else request.form.to_dict()
    if not isinstance(data, dict):
        data = {}
    cleaned, errors = validate_customer(data)
    if errors:
        return jsonify({'ok': False, 'errors': errors}), 400

    try:
        duplicate = _duplicate_customer(cleaned['NIC'], cleaned['PhoneNumber'])
    except Exception:
        return jsonify({'ok': False, 'errors': {'form': DUPLICATE_CHECK_FAILED_MSG}}), 500
    if duplicate:
        return jsonify({'ok': False, 'duplicate': duplicate}), 409

    email_in_use = _email_in_use(cleaned['Email'])

    try:
        result = supabase.table('Customer').insert(cleaned).execute()
    except Exception as e:
        error_text = str(e)
        if is_unique_violation(e) or 'duplicate' in error_text.lower() or 'unique' in error_text.lower():
            # Another request added the same NIC or phone number after the check above.
            try:
                duplicate = _duplicate_customer(cleaned['NIC'], cleaned['PhoneNumber'])
            except Exception:
                duplicate = None
            if duplicate:
                return jsonify({'ok': False, 'duplicate': duplicate}), 409
            field = _duplicate_field_from_error(error_text)
            if field:
                return jsonify({'ok': False, 'errors': {field: DUPLICATE_FIELD_MSGS[field]}}), 409
            return jsonify({'ok': False, 'errors': {
                'form': 'A duplicate value was detected. Please check the NIC and phone number.'}}), 409
        return jsonify({'ok': False, 'errors': {'form': QUICK_ADD_FAILED_MSG}}), 500

    rows = result.data or []
    if not rows or rows[0].get('CustomerID') is None:
        return jsonify({'ok': False, 'errors': {
            'form': 'The customer was added but could not be read back. Search for them by NIC.'}}), 500
    body = {'ok': True, 'customer': _customer_json(rows[0])}
    if email_in_use:
        body['warning'] = CUSTOMER_EMAIL_WARNING
    return jsonify(body)


@bp.route('/view/<int:sale_id>')
@login_required
def view(sale_id):
    try:
        result = (
            supabase.table('Sale')
            .select('*')
            .eq('SaleID', sale_id)
            .single()
            .execute()
        )
        record = result.data
    except Exception:
        flash_error(f'Sale ID {sale_id} was not found.')
        return redirect(url_for('sale.index'))

    # Resolve Customer name
    customer_name = '-'
    try:
        c = (
            supabase.table('Customer')
            .select('FirstName, LastName')
            .eq('CustomerID', record.get('Customer_CustomerID'))
            .single()
            .execute()
        )
        customer_name = f"{c.data['FirstName']} {c.data['LastName']}"
    except Exception:
        pass

    # Spare-part sale: its items (one query) instead of a motorbike
    is_parts = _is_parts_sale(record)
    items, items_total = [], None
    bike_label = '-'
    if is_parts:
        try:
            items, items_total = _sale_items(sale_id)
        except Exception:
            items = None
            flash_error(PARTS_ITEMS_FAILED_MSG)
    else:
        # Resolve Bike label
        _, model_lookup = _get_brand_model_lookups()
        try:
            b = (
                supabase.table('New_MotorBike')
                .select('NB_ID, Year, Model_Model_No, Status, Color_Color')
                .eq('NB_ID', record.get('New_MotorBike_NB_ID'))
                .single()
                .execute()
            )
            bike_label = _bike_label_from_row(b.data, model_lookup)
        except Exception:
            pass

    # Resolve Employee name (online reservations have no salesperson)
    employee_name = NO_EMPLOYEE_LABEL
    emp_id = record.get('Employee_EmployeeID')
    if emp_id:
        try:
            e = (
                supabase.table('Employee')
                .select('FirstName, LastName')
                .eq('EmployeeID', emp_id)
                .single()
                .execute()
            )
            employee_name = f"{e.data['FirstName']} {e.data['LastName']}"
        except Exception:
            pass

    # Every payment of this sale, oldest first, and the balance (ISS-01).
    payments, pay_summary = [], None
    try:
        payments = (
            supabase.table('Payment')
            .select('*')
            .eq('Sale_SaleID', sale_id)
            .order('PaymentID')
            .execute()
        ).data or []
        for pay in payments:
            pay['_online'] = _is_online_payment(pay)
        pay_summary = payment_summary(record.get('TotalAmount'), payments)
    except Exception:
        flash_error('Could not load the payments of this sale.')

    reservation_order_id = None
    try:
        reservation_order_id = _reservation_order_for_sale(sale_id)
    except Exception:
        pass

    return render_template(
        'modules/sale/view.html',
        record=record,
        sale_id=sale_id,
        customer_name=customer_name,
        bike_label=bike_label,
        is_parts=is_parts,
        items=items,
        items_total=items_total,
        stock_text=(STOCK_DONE_TEXT if record.get('StockDeducted') else STOCK_PENDING_TEXT) if is_parts else None,
        employee_name=employee_name,
        payments=payments,
        pay_summary=pay_summary,
        can_record_payment=bool(pay_summary and pay_summary['balance'] > CENT),
        reservation_order_id=reservation_order_id,
        reservation_ref=format_order_ref(reservation_order_id) if reservation_order_id else None,
    )


@bp.route('/delete/<int:sale_id>', methods=['POST'])
@login_required
def delete(sale_id):
    # A sale created by an online reservation is removed only by cancelling the
    # reservation (which also deletes the deposit and frees the bike).
    try:
        reservation_order_id = _reservation_order_for_sale(sale_id)
    except Exception:
        flash_error('Could not check whether this sale belongs to an online reservation. '
                    'Nothing was deleted; please try again.')
        return redirect(url_for('sale.index'))
    if reservation_order_id is not None:
        flash_error(
            f'This sale belongs to online reservation {format_order_ref(reservation_order_id)}. '
            'Cancel the reservation from Online Orders.'
        )
        return redirect(url_for('sale.index'))

    # Fetch the linked bike ID and the sale type before deleting. The type decides how the
    # sale is deleted, so if the sale cannot be loaded nothing is deleted.
    try:
        result = (
            supabase.table('Sale')
            .select('New_MotorBike_NB_ID, SaleType')
            .eq('SaleID', sale_id)
            .single()
            .execute()
        )
        record = result.data
    except Exception:
        record = None
    if not record:
        flash_error(SALE_LOAD_FAILED_MSG)
        return redirect(url_for('sale.index'))
    if _is_parts_sale(record):
        return _delete_spare_part_sale(sale_id)
    nb_id = record.get('New_MotorBike_NB_ID')

    try:
        supabase.table('Sale').delete().eq('SaleID', sale_id).execute()

        # Reset the bike to Available
        if nb_id:
            _set_bike_status(nb_id, 'Available')

        flash_success(f'Sale {sale_id} was deleted and the motorbike has been reset to Available.')
    except Exception as e:
        error_msg = str(e)
        if 'foreign key' in error_msg.lower() or 'violates' in error_msg.lower():
            flash_error(
                f'Cannot delete sale {sale_id} because it has an associated payment record. '
                f'Remove the payment record first before deleting this sale.'
            )
        else:
            flash_error(f'Could not delete sale: {error_msg}')

    return redirect(url_for('sale.index'))