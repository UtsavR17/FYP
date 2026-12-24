"""
Employee Portal sales pages (Task 70). Sales staff only, and only while clocked in.

The rules of routes.py hold here too: every query runs as the signed-in employee, every change is
a POST to a database function, and a failure shows a message, never an error page. An employee can
not edit or delete a sale or a payment here: admins correct mistakes in the Admin Panel.
"""
from flask import jsonify, redirect, render_template, request, url_for

from app.modules.employee_portal import bp
from app.modules.employee_portal import sales as sl
from app.modules.employee_portal import services as svc
from app.modules.employee_portal.decorators import employee_login_required, get_employee_client, sales_required
from app.utils.customer_validation import validate_customer
from app.utils.flash_messages import flash_error, flash_success, flash_warning

AREA = '<any(motorbikes, parts):area>'


def _shift_ended(code):
    """Redirect to the dashboard when the role or the shift is gone, else None."""
    if code not in sl.SHIFT_MESSAGES:
        return None
    flash_warning(sl.SHIFT_MESSAGES[code])
    return redirect(url_for('employee_portal.dashboard'))


# =============================================================================
# LISTS
# =============================================================================

@bp.route(f'/sales/{AREA}')
@employee_login_required
@sales_required
def sales(area):
    tabs = dict(sl.TABS)
    tab = request.args.get('tab')
    if tab not in tabs:
        tab = sl.TABS[0][0]
    rows, failed = [], False
    try:
        rows = [sl.shape_sale(r) for r in sl.get_sales(get_employee_client(), sl.AREAS[area]['type'], tabs[tab])]
    except Exception:
        failed = True
        flash_error('Your sales could not be loaded. Please refresh the page.')
    return render_template('employee_portal/sales.html', area=area, info=sl.AREAS[area], tabs=sl.TABS, tab=tab,
                           tab_label=tabs[tab], sales=rows, failed=failed, shown=sl.SALES_SHOWN)


# =============================================================================
# NEW SALE
# =============================================================================

def _render_new(client, area, form=None, errors=None):
    items, failed, errors = [], False, dict(errors or {})
    try:
        if area == 'parts':
            items = [sl.shape_part(r) for r in sl.get_parts(client)]
        else:
            items = [sl.shape_bike(r) for r in sl.get_bikes(client)]
    except Exception:
        failed = True
        flash_error('The list of items could not be loaded. Please try again.')
    if not items:
        # The form is not shown without items: say here why the sale was refused
        for message in errors.values():
            flash_error(message)
    picked = sl.parse_bike((form or {}).get('bike'))
    for bike in items if picked else ():
        if bike['bike_id'] == picked[0] and sl.plain_amount(bike['price']) != picked[1]:
            errors['item'] = sl.BIKE_PRICE_MSG.format(now=bike['_price'], before=svc.format_money(picked[1]))
    return render_template(f'employee_portal/sale_new_{area}.html', area=area, info=sl.AREAS[area], items=items,
                           failed=failed, form=form or {}, errors=errors, max_lines=sl.MAX_LINES)


@bp.route(f'/sales/{AREA}/new', methods=['GET', 'POST'])
@employee_login_required
@sales_required
def new_sale(area):
    client = get_employee_client()
    if request.method == 'GET':
        return _render_new(client, area)

    form = {k: request.form.get(k, '') for k in ('customer_id', 'customer_label', 'bike', 'items_json')}
    errors = {}
    customer_id = sl.parse_id(form['customer_id'])
    if customer_id is None:
        errors['customer'] = sl.CUSTOMER_REQUIRED

    if area == 'parts':
        lines, problem = sl.parse_lines(form['items_json'])
        if problem:
            errors['item'] = problem
        name, params = 'create_my_parts_sale', {'p_customer_id': customer_id, 'p_items': lines}
    else:
        bike = sl.parse_bike(form['bike'])
        if bike is None:
            errors['item'] = sl.BIKE_REQUIRED
        bike_id, price = bike or (None, None)
        name, params = 'create_my_bike_sale', {'p_customer_id': customer_id, 'p_bike_id': bike_id,
                                               'p_shown_price': price}
    if errors:
        return _render_new(client, area, form, errors)

    try:
        sale_id = client.rpc(name, params).execute().data
    except Exception as e:
        code = svc.error_code(e)
        ended = _shift_ended(code)
        if ended:
            return ended
        if code == 'DUPLICATE_SALE':
            flash_warning(sl.DUPLICATE_SALE_MSG)
            return redirect(url_for('employee_portal.sales', area=area))
        if code in sl.SALE_ERRORS:
            field, message = sl.sale_error(code, e)
            return _render_new(client, area, form, {field: message})
        sale_id = None

    if sl.parse_id(sale_id) is None:
        # No clear answer: the sale may or may not have been saved
        flash_warning(sl.SALE_UNKNOWN_MSG)
        return redirect(url_for('employee_portal.sales', area=area))
    flash_success(sl.SALE_SAVED_MSG.format(sale=sale_id))
    return redirect(url_for('employee_portal.sale_view', sale_id=sale_id))


# =============================================================================
# CUSTOMERS (JSON for sale_form.js, the customer picker of the Admin sale form)
# =============================================================================

@bp.route('/sales/customers')
@employee_login_required
@sales_required
def sale_customers():
    """Picker entries for ?q= (at least 2 characters, at most 20 customers)."""
    try:
        rows = sl.search_customers(get_employee_client(), request.args.get('q', ''))
    except Exception:
        return jsonify({'error': sl.CUSTOMER_SEARCH_FAILED}), 500
    return jsonify([sl.shape_customer(r) for r in rows])


@bp.route('/sales/customers/add', methods=['POST'])
@employee_login_required
@sales_required
def add_sale_customer():
    """
    Add a walk-in customer. 200 {ok, customer[, warning]}; 400 {ok, errors}; 409 {ok, duplicate} when
    the NIC or the phone already belongs to a customer, who can then be chosen instead.
    """
    # A header that a form on another site cannot send, as on the Admin sale form
    if request.headers.get('X-Requested-With') != 'XMLHttpRequest':
        return jsonify({'ok': False, 'errors': {'form': sl.CUSTOMER_ADD_FAILED}}), 400
    client = get_employee_client()
    data = request.get_json(silent=True)
    clean, errors = validate_customer(data if isinstance(data, dict) else {})
    if errors:
        return jsonify({'ok': False, 'errors': errors}), 400
    try:
        result = client.rpc('add_sale_customer', {
            'p_first_name': clean['FirstName'], 'p_last_name': clean['LastName'], 'p_phone': clean['PhoneNumber'],
            'p_email': clean['Email'], 'p_street': clean['Street'], 'p_town': clean['Town'], 'p_nic': clean['NIC'],
            'p_home_number': clean['HomeNumber'], 'p_post_code': clean['PostCode'],
        }).execute().data or {}
    except Exception as e:
        code = svc.error_code(e)
        if code in sl.SHIFT_MESSAGES:
            return jsonify({'ok': False, 'errors': {'form': sl.SHIFT_MESSAGES[code]}}), 403
        if code not in sl.DUPLICATE_CUSTOMERS:
            return jsonify({'ok': False, 'errors': {'form': sl.CUSTOMER_ADD_FAILED}}), 500
        field, key, message = sl.DUPLICATE_CUSTOMERS[code]
        duplicate = None
        try:
            duplicate = next((sl.shape_customer(r) for r in sl.search_customers(client, clean[field])
                              if r.get(key) == clean[field]), None)
        except Exception:
            pass
        if duplicate:
            return jsonify({'ok': False, 'duplicate': dict(duplicate, field=field)}), 409
        return jsonify({'ok': False, 'errors': {field: message}}), 409

    body = {'ok': True, 'customer': sl.shape_customer({
        'customer_id': result.get('customer_id'), 'customer_name': f"{clean['FirstName']} {clean['LastName']}",
        'nic': clean['NIC'], 'phone': clean['PhoneNumber']})}
    if result.get('email_in_use') is True:
        body['warning'] = sl.CUSTOMER_EMAIL_WARNING
    return jsonify(body)


# =============================================================================
# ONE SALE AND ITS PAYMENTS
# =============================================================================

def _render_sale(client, sale_id, form=None, errors=None):
    """The sale page, or back to the dashboard when it is not one of the employee's own sales."""
    try:
        sale = sl.get_sale(client, sale_id)
        if sale is None:
            flash_error(sl.SALE_NOT_FOUND_MSG.format(sale=sale_id))
            return redirect(url_for('employee_portal.dashboard'))
        sale = sl.shape_sale(sale)
        payments = [sl.shape_payment(r) for r in sl.get_payments(client, sale_id)]
        items = [sl.shape_item(r) for r in sl.get_items(client, sale_id)] if sale['_area'] == 'parts' else []
    except Exception:
        flash_error('The sale could not be loaded. Please try again.')
        return redirect(url_for('employee_portal.dashboard'))
    errors = {k: m.format(balance=sale['_balance'], total=sale['_total']) for k, m in (errors or {}).items()}
    return render_template('employee_portal/sale_view.html', sale=sale, info=sl.AREAS[sale['_area']], items=items,
                           payments=payments, types=sl.allowed_types(payments), methods=sl.METHODS,
                           form=form or {}, errors=errors)


@bp.route('/sales/<int:sale_id>')
@employee_login_required
@sales_required
def sale_view(sale_id):
    return _render_sale(get_employee_client(), sale_id)


@bp.route('/sales/<int:sale_id>/payments')
@employee_login_required
@sales_required
def sale_payments(sale_id):
    """A refused payment leaves this address in the browser: opening it shows the sale."""
    return redirect(url_for('employee_portal.sale_view', sale_id=sale_id))


@bp.route('/sales/<int:sale_id>/payments', methods=['POST'])
@employee_login_required
@sales_required
def pay_sale(sale_id):
    client = get_employee_client()
    form = {k: request.form.get(k, '').strip() for k in ('type', 'method', 'amount', 'shown_balance')}
    here = redirect(url_for('employee_portal.sale_view', sale_id=sale_id))

    errors = {}
    if form['type'] not in sl.TYPES:
        errors['type'] = sl.PAYMENT_ERRORS['INVALID_PAYMENT_TYPE'][1]
    if form['method'] not in sl.METHODS:
        errors['method'] = sl.PAYMENT_ERRORS['INVALID_METHOD'][1]
    amount = sl.parse_amount(form['amount'])
    if amount is None:
        errors['amount'] = sl.PAYMENT_ERRORS['INVALID_AMOUNT'][1]
    if errors:
        return _render_sale(client, sale_id, form, errors)

    try:
        left = client.rpc('record_my_sale_payment', {
            'p_sale_id': sale_id, 'p_type': form['type'], 'p_method': form['method'], 'p_amount': amount,
            'p_shown_balance': sl.parse_amount(form['shown_balance']),
        }).execute().data
    except Exception as e:
        refusal = sl.stock_refusal(svc.error_text(e))
        if refusal:
            flash_error(refusal)
            flash_warning(sl.STOCK_REFUSED_ADVICE)
            return here
        code = svc.error_code(e)
        ended = _shift_ended(code)
        if ended:
            return ended
        if code in sl.PAYMENT_ERRORS:
            field, message = sl.PAYMENT_ERRORS[code]
            return _render_sale(client, sale_id, form, {field: message})
        if code == 'SALE_NOT_FOUND':
            return _render_sale(client, sale_id)      # says so and goes back
        flash_warning({'ALREADY_PAID': sl.ALREADY_PAID_MSG,
                       'BALANCE_CHANGED': sl.BALANCE_CHANGED_MSG}.get(code, sl.PAYMENT_UNKNOWN_MSG))
        return here

    if left is None:
        flash_warning(sl.PAYMENT_UNKNOWN_MSG)
    elif svc.as_number(left) > 0:
        flash_success(f'Payment recorded. {svc.format_money(left)} is left to pay.')
    else:
        flash_success('Payment recorded. This sale is fully paid.')
    return here
