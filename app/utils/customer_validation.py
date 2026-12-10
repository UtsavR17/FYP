"""
Customer field validation shared by the Customer module (create and edit) and the
Sales module (quick-add). One set of rules and messages for every place a customer
is saved.
"""
from app.utils.validators import required_fields, is_valid_email

# Columns written to Customer, in form order.
CUSTOMER_FIELDS = ('FirstName', 'LastName', 'PhoneNumber', 'HomeNumber', 'Email',
                   'Street', 'Town', 'PostCode', 'NIC')
REQUIRED_CUSTOMER_FIELDS = ('FirstName', 'LastName', 'PhoneNumber', 'Email', 'Street', 'Town', 'NIC')
OPTIONAL_CUSTOMER_FIELDS = ('HomeNumber', 'PostCode')


def _text(value):
    """Trimmed text for any submitted value (form strings, or JSON numbers and nulls)."""
    if value is None:
        return ''
    return str(value).strip()


def validate_customer(data):
    """
    Validate customer form values.

    Args:
        data: dict of submitted values (request.form.to_dict() or parsed JSON).

    Returns:
        (cleaned, errors). cleaned holds every column in CUSTOMER_FIELDS, trimmed,
        with empty optional fields as None, ready to insert or update. errors maps
        a field name to its message; empty when the values are valid.
    """
    values = {f: _text((data or {}).get(f)) for f in CUSTOMER_FIELDS}
    missing = required_fields(values, list(REQUIRED_CUSTOMER_FIELDS))
    errors = {}

    if 'FirstName' in missing:
        errors['FirstName'] = 'First name is required.'
    elif len(values['FirstName']) > 50:
        errors['FirstName'] = 'First name must not exceed 50 characters.'

    if 'LastName' in missing:
        errors['LastName'] = 'Last name is required.'
    elif len(values['LastName']) > 50:
        errors['LastName'] = 'Last name must not exceed 50 characters.'

    if 'PhoneNumber' in missing:
        errors['PhoneNumber'] = 'Phone number is required.'
    elif len(values['PhoneNumber']) > 20:
        errors['PhoneNumber'] = 'Phone number must not exceed 20 characters.'

    if values['HomeNumber'] and len(values['HomeNumber']) > 20:
        errors['HomeNumber'] = 'Home number must not exceed 20 characters.'

    if 'Email' in missing:
        errors['Email'] = 'Email address is required.'
    elif len(values['Email']) > 100:
        errors['Email'] = 'Email must not exceed 100 characters.'
    elif not is_valid_email(values['Email']):
        errors['Email'] = 'Please enter a valid email address.'

    if 'Street' in missing:
        errors['Street'] = 'Street address is required.'
    elif len(values['Street']) > 50:
        errors['Street'] = 'Street must not exceed 50 characters.'

    if 'Town' in missing:
        errors['Town'] = 'Town is required.'
    elif len(values['Town']) > 60:
        errors['Town'] = 'Town must not exceed 60 characters.'

    if values['PostCode'] and len(values['PostCode']) > 10:
        errors['PostCode'] = 'Post code must not exceed 10 characters.'

    if 'NIC' in missing:
        errors['NIC'] = 'NIC number is required.'
    elif len(values['NIC']) > 20:
        errors['NIC'] = 'NIC must not exceed 20 characters.'

    cleaned = dict(values)
    for f in OPTIONAL_CUSTOMER_FIELDS:
        cleaned[f] = cleaned[f] or None
    return cleaned, errors
