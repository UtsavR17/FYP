from flask import render_template, request, redirect, url_for
from app.modules.customer import bp
from app.auth.decorators import login_required
from app.supabase_client import supabase
from app.utils.pagination import paginate
from app.utils.flash_messages import flash_success, flash_error, flash_warning, flash_info
from app.modules.customer.accounts import (
    BAN_DURATION, NOT_CONFIGURED_MSG, PROTECTED_LOGIN_MSG, UNBAN_DURATION,
    auth_error_reason, customer_history, get_service_client, is_not_found_error,
    login_is_protected, online_account,
)
from app.utils.customer_validation import validate_customer
from app.utils.text import norm


@bp.route('/')
@login_required
def index():
    search_query = request.args.get('q', '').strip()
    page = request.args.get('page', 1, type=int)

    try:
        result = (
            supabase.table('Customer')
            .select('*')
            .order('LastName')
            .execute()
        )
        all_records = result.data or []
    except Exception as e:
        flash_error(f'Could not load customers: {str(e)}')
        all_records = []

    if search_query:
        q = search_query.lower()
        all_records = [
            r for r in all_records
            if q in norm(r.get('FirstName'))
            or q in norm(r.get('LastName'))
            or q in norm(f"{r.get('FirstName') or ''} {r.get('LastName') or ''}")
            or q in norm(r.get('PhoneNumber'))
            or q in norm(r.get('Email'))
            or q in norm(r.get('Town'))
            or q in norm(r.get('NIC'))
        ]

    pagination = paginate(all_records, page, per_page=10)

    return render_template(
        'modules/customer/list.html',
        pagination=pagination,
        search_query=search_query
    )


@bp.route('/create', methods=['GET', 'POST'])
@login_required
def create():
    form_data = {}
    errors = {}

    if request.method == 'POST':
        form_data = request.form.to_dict()

        cleaned, errors = validate_customer(form_data)
        first_name, last_name = cleaned['FirstName'], cleaned['LastName']

        if not errors:
            try:
                supabase.table('Customer').insert(cleaned).execute()
                flash_success(
                    f'Customer "{first_name} {last_name}" was added successfully.'
                )
                return redirect(url_for('customer.index'))


            # except Exception as e:
            #     flash_error(f'Could not add customer: {str(e)}')

            except Exception as e:
                error_msg = str(e)
                if 'duplicate' in error_msg.lower() or 'unique' in error_msg.lower():
                    if 'nic' in error_msg.lower():
                        flash_error(
                            'A customer with this NIC number already exists.'
                        )
                    elif 'phone' in error_msg.lower():
                        flash_error(
                            'A customer with this phone number already exists.'
                        )
                    else:
                        flash_error(
                            'A duplicate value was detected. '
                            'Please check the NIC and phone number.'
                        )
                else:
                    flash_error(f'Could not add customer: {error_msg}')


    return render_template(
        'modules/customer/form.html',
        form_data=form_data,
        errors=errors,
        is_edit=False
    )


@bp.route('/edit/<int:customer_id>', methods=['GET', 'POST'])
@login_required
def edit(customer_id):
    try:
        result = (
            supabase.table('Customer')
            .select('*')
            .eq('CustomerID', customer_id)
            .single()
            .execute()
        )
        record = result.data
    except Exception:
        flash_error(f'Customer ID {customer_id} was not found.')
        return redirect(url_for('customer.index'))

    errors = {}
    form_data = record.copy()

    if request.method == 'POST':
        form_data = request.form.to_dict()

        cleaned, errors = validate_customer(form_data)
        first_name, last_name = cleaned['FirstName'], cleaned['LastName']

        if not errors:
            try:
                supabase.table('Customer').update(cleaned).eq('CustomerID', customer_id).execute()
                flash_success(
                    f'Customer "{first_name} {last_name}" was updated successfully.'
                )
                return redirect(url_for('customer.index'))


            # except Exception as e:
            #     flash_error(f'Could not update customer: {str(e)}')

            except Exception as e:
                error_msg = str(e)
                if 'duplicate' in error_msg.lower() or 'unique' in error_msg.lower():
                    if 'nic' in error_msg.lower():
                        flash_error(
                            'A customer with this NIC number already exists.'
                        )
                    elif 'phone' in error_msg.lower():
                        flash_error(
                            'A customer with this phone number already exists.'
                        )
                    else:
                        flash_error(
                            'A duplicate value was detected. '
                            'Please check the NIC and phone number.'
                        )
                else:
                    flash_error(f'Could not update customer: {error_msg}')

                    

    return render_template(
        'modules/customer/form.html',
        form_data=form_data,
        errors=errors,
        is_edit=True,
        record=record,
        customer_id=customer_id,
        online_account=online_account(record.get('AuthUserID')),
    )


@bp.route('/delete/<int:customer_id>', methods=['POST'])
@login_required
def delete(customer_id):
    """
    DEC-4 A: delete only a customer without history (no appointments, sales, online orders
    or reservation applications). Their unused garage bikes go first, then the Customer row, then the online
    login, unless it is a staff or supplier login. With history nothing is deleted and the
    admin is pointed to Deactivate online account instead.
    """
    try:
        data = (
            supabase.table('Customer')
            .select('FirstName, LastName, Email, AuthUserID')
            .eq('CustomerID', customer_id)
            .single()
            .execute()
        ).data or {}
    except Exception:
        flash_error(f'Customer ID {customer_id} was not found. Nothing was deleted.')
        return redirect(url_for('customer.index'))

    full_name = (
        f"{data.get('FirstName') or ''} {data.get('LastName') or ''}".strip()
        or f'ID {customer_id}'
    )
    auth_user_id = data.get('AuthUserID')

    try:
        history = customer_history(customer_id)
    except Exception:
        flash_error(
            f'Could not check the history of "{full_name}", so nothing was deleted. '
            f'Please try again.'
        )
        return redirect(url_for('customer.index'))

    if history.has_history:
        message = (
            f'Cannot delete "{full_name}". This customer has {history.summary()}. '
            f'Deleting would erase history. Nothing was deleted.'
        )
        if auth_user_id:
            flash_error(
                message + ' To stop them signing in online, use Deactivate online account below.'
            )
            return redirect(url_for('customer.edit', customer_id=customer_id, _anchor='online-account'))
        flash_error(message)
        return redirect(url_for('customer.index'))

    # Decided before any row is deleted: a staff or supplier login must survive (rule 3)
    admin_client = get_service_client() if auth_user_id else None
    login_protected = bool(auth_user_id and admin_client and login_is_protected(auth_user_id, admin_client))

    try:
        if history.unused_bike_ids:
            (
                supabase.table('Customer_bike')
                .delete()
                .in_('BikeID', history.unused_bike_ids)
                .eq('Customer_CustomerID', customer_id)
                .execute()
            )
        deleted = supabase.table('Customer').delete().eq('CustomerID', customer_id).execute()
    except Exception as e:
        error_msg = str(e)
        if 'foreign key' in error_msg.lower() or 'violates' in error_msg.lower():
            flash_error(
                f'Cannot delete "{full_name}" because they have associated bike registrations or sales records. '
                f'Remove the records first before deleting this customer.'
            )
        else:
            flash_error(f'Could not delete customer: {error_msg}')
        return redirect(url_for('customer.index'))

    if not deleted.data:
        flash_error(f'Customer "{full_name}" was not deleted. Reload the page and try again.')
        return redirect(url_for('customer.index'))

    bikes_removed = len(history.unused_bike_ids)
    bikes_note = ''
    if bikes_removed:
        bikes_note = f' with {bikes_removed} garage bike{"" if bikes_removed == 1 else "s"}'
    flash_success(f'Customer "{full_name}" was deleted successfully{bikes_note}.')

    if auth_user_id:
        if login_protected:
            flash_info(
                'The online login was kept because it is also used by staff or a supplier.'
            )
        elif _delete_login(admin_client, auth_user_id):
            flash_success('Their online login was removed, so they can no longer sign in.')
        else:
            flash_warning(
                'Customer deleted, but the online login could not be removed. '
                'Deactivate or remove it in Supabase Authentication. '
                f'Email: {data.get("Email") or "not recorded"}.'
            )

    return redirect(url_for('customer.index'))


def _delete_login(admin_client, auth_user_id):
    """True when the login is gone (deleted now, or already missing)."""
    if admin_client is None:
        return False
    try:
        admin_client.auth.admin.delete_user(auth_user_id)
    except Exception as e:
        return is_not_found_error(e)
    return True


# =============================================================================
# ONLINE ACCOUNT: deactivate and reactivate (Fix Phase 5, DEC-4 B)
# A ban stops the login from signing in and a password reset does not lift it.
# All of the customer's records are kept. Staff and supplier logins are refused.
# =============================================================================

@bp.route('/<int:customer_id>/deactivate-login', methods=['POST'])
@login_required
def deactivate_login(customer_id):
    return _set_login_ban(customer_id, deactivate=True)


@bp.route('/<int:customer_id>/reactivate-login', methods=['POST'])
@login_required
def reactivate_login(customer_id):
    return _set_login_ban(customer_id, deactivate=False)


def _set_login_ban(customer_id, deactivate):
    try:
        record = (
            supabase.table('Customer')
            .select('FirstName, LastName, AuthUserID')
            .eq('CustomerID', customer_id)
            .single()
            .execute()
        ).data or {}
    except Exception:
        flash_error(f'Customer ID {customer_id} was not found.')
        return redirect(url_for('customer.index'))

    back = redirect(url_for('customer.edit', customer_id=customer_id, _anchor='online-account'))
    full_name = (
        f"{record.get('FirstName') or ''} {record.get('LastName') or ''}".strip()
        or f'ID {customer_id}'
    )
    action = 'deactivate' if deactivate else 'reactivate'

    auth_user_id = record.get('AuthUserID')
    if not auth_user_id:
        flash_error(f'"{full_name}" has no online account.')
        return back

    admin_client = get_service_client()
    if admin_client is None:
        flash_error(NOT_CONFIGURED_MSG)
        return back

    # Checked on the server too: a forged POST for a staff or supplier login is refused
    if login_is_protected(auth_user_id, admin_client):
        flash_error(PROTECTED_LOGIN_MSG)
        return back

    try:
        admin_client.auth.admin.update_user_by_id(
            auth_user_id,
            {'ban_duration': BAN_DURATION if deactivate else UNBAN_DURATION},
        )
    except Exception as e:
        if is_not_found_error(e):
            flash_error(
                f'The online login of "{full_name}" no longer exists, so there is nothing to {action}.'
            )
        else:
            flash_error(f'Could not {action} the online account: {auth_error_reason(e)}.')
        return back

    if deactivate:
        flash_success(
            f'Online account of "{full_name}" deactivated. They can no longer sign in. '
            f'A session that is already open ends within an hour. All records are kept.'
        )
    else:
        flash_success(f'Online account of "{full_name}" reactivated. They can sign in again.')
    return back
