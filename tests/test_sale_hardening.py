"""
Sale hardening tests (Sales Spare Parts, Stage 1): the motorbike must be Available before a sale is
saved (Create, and Edit when the bike changes), a sale is removed again when its bike cannot be
marked Sold, _set_bike_status reports success, the shared customer validator, and the Stock delete
message that now names sales. Fake Supabase + Flask test client.

Run from the repo root:  venv/Scripts/python -W ignore tests/test_sale_hardening.py
"""
import os
import unittest

from harness import APP, REPO, Base, url  # noqa: F401
from test_fix1 import TODAY, base_tables

import app.modules.sale.routes as sale  # noqa: E402
from app.utils.customer_validation import CUSTOMER_FIELDS, validate_customer  # noqa: E402

NEW_ID = 3          # base_tables has Sales 1 and 2; bike 12 (Rs 1,200) is the only Available bike
UNAVAILABLE = 'This motorbike is no longer available.'
DUPLICATE = 'This motorbike is already linked to another sale. Each bike can only be sold once.'
CHECK_FAILED = 'Could not check whether this motorbike is available. Nothing was saved; please try again.'
ROLLED_BACK = ('The sale was not recorded because the motorbike could not be marked as Sold. '
               'Please try again.')
ROLLBACK_FAILED = ('Sale 3 was saved but the motorbike could not be marked as Sold, and the sale could '
                   'not be removed. Open the sale and check the motorbike status.')
UNIQUE_ERROR = 'duplicate key value violates unique constraint "Sale_unique_bike"'
AUDIT_FIELDS = ('Date_Created', 'Created_By', 'Date_Updated', 'Updated_By')


def tables():
    t = base_tables()
    t['New_MotorBike'] += [
        {'NB_ID': 13, 'Model_Model_No': 2, 'Year': 2026, 'VIN': 'VIN-13', 'Color_Color': 'Blue',
         'Price': 950, 'Status': 'Reserved'},                  # reserved online, no sale yet
        {'NB_ID': 14, 'Model_Model_No': 1, 'Year': 2026, 'VIN': 'VIN-14', 'Color_Color': 'White',
         'Price': 1100, 'Status': 'Sold'},                     # Sold but in no sale
    ]
    return t


def sale_form(**over):
    data = {'SaleType': 'Motorcycle', 'Customer_CustomerID': '1', 'New_MotorBike_NB_ID': '12',
            'Employee_EmployeeID': '1', 'SaleDate': TODAY, 'TotalAmount': '1200'}
    data.update(over)
    return data


def customer_form(**over):
    data = {'FirstName': 'Nina', 'LastName': 'Ramdin', 'PhoneNumber': '57001122', 'HomeNumber': '',
            'Email': 'nina@example.com', 'Street': '1 Royal Road', 'Town': 'Curepipe',
            'PostCode': '', 'NIC': 'R1234567890123'}
    data.update(over)
    return data


class HardeningBase(Base):
    tables = staticmethod(tables)

    def create(self, **over):
        return self.post(url('sale.create'), sale_form(**over))

    def edit(self, sale_id=1, **over):
        data = sale_form(New_MotorBike_NB_ID='10', TotalAmount='1000')
        data.update(over)
        return self.post(url('sale.edit', sale_id=sale_id), data)

    def status(self, nb_id):
        return self.rows('New_MotorBike', NB_ID=nb_id)[0]['Status']

    def bike_checked(self):
        """True when the availability query (NB_ID, Status) ran."""
        return any(e[0] == 'New_MotorBike' and e[2] == 'NB_ID, Status' for e in self.db.log)


class StrayImport(unittest.TestCase):
    def test_pydantic_import_removed(self):
        with open(os.path.join(REPO, 'app', 'modules', 'sale', 'routes.py'), encoding='utf-8') as f:
            source = f.read()
        self.assertNotIn('pydantic', source)
        self.assertNotIn('ExpectedSerializationTypes', source)


class SetBikeStatus(HardeningBase):
    def test_returns_true_when_the_bike_row_is_updated(self):
        self.assertIs(sale._set_bike_status(12, 'Sold'), True)
        self.assertEqual(self.status(12), 'Sold')

    def test_returns_false_when_no_row_matches(self):
        self.assertIs(sale._set_bike_status(999, 'Sold'), False)

    def test_returns_false_on_a_database_error(self):
        self.db.raise_on[('New_MotorBike', 'update')] = Exception('network down')
        self.assertIs(sale._set_bike_status(12, 'Sold'), False)
        self.assertEqual(self.status(12), 'Available')


class CreateAvailability(HardeningBase):
    def assert_refused(self, page, message):
        self.assertIn(message, page)
        self.assertEqual(self.rows('Sale', SaleID=NEW_ID), [])
        self.assertFalse(any(t == 'Sale' for t, _ in self.db.inserts))

    def test_available_bike_is_sold(self):
        r, _, flashes = self.create()
        self.assertEqual(r.status_code, 302)
        self.assertEqual(flashes, ['Sale 3 recorded. Record the first payment below.'])
        self.assertEqual(self.status(12), 'Sold')

    def test_reserved_bike_refused_before_insert(self):
        r, page, _ = self.create(New_MotorBike_NB_ID='13')
        self.assertEqual(r.status_code, 200)
        self.assert_refused(page, UNAVAILABLE)
        self.assertEqual(self.status(13), 'Reserved')

    def test_sold_bike_without_sale_refused(self):
        r, page, _ = self.create(New_MotorBike_NB_ID='14')
        self.assertEqual(r.status_code, 200)
        self.assert_refused(page, UNAVAILABLE)

    def test_missing_bike_refused(self):
        r, page, _ = self.create(New_MotorBike_NB_ID='999')
        self.assertEqual(r.status_code, 200)
        self.assert_refused(page, UNAVAILABLE)

    def test_bike_in_another_sale_gets_the_duplicate_message(self):
        r, page, _ = self.create(New_MotorBike_NB_ID='10')
        self.assertEqual(r.status_code, 200)
        self.assert_refused(page, DUPLICATE)
        self.assertNotIn(UNAVAILABLE, page)

    def test_check_failure_saves_nothing(self):
        def fail_status_check(q):
            return Exception('network down') if q.columns == 'NB_ID, Status' else None
        self.db.raise_on[('New_MotorBike', 'select')] = fail_status_check
        r, page, _ = self.create()
        self.assertEqual(r.status_code, 200)
        self.assert_refused(page, CHECK_FAILED)

    def test_race_at_insert_still_shows_the_duplicate_message(self):
        # The bike is Available when checked, but another sale takes it before the insert.
        self.db.raise_on[('Sale', 'insert')] = Exception(UNIQUE_ERROR)
        r, page, _ = self.create()
        self.assertEqual(r.status_code, 200)
        self.assertIn(DUPLICATE, page)
        self.assertEqual(self.status(12), 'Available')

    def test_validation_errors_skip_the_bike_check(self):
        r, page, _ = self.create(Customer_CustomerID='')
        self.assertEqual(r.status_code, 200)
        self.assertIn('Customer is required.', page)
        self.assertFalse(self.bike_checked())


class CreateRollback(HardeningBase):
    def test_status_update_failure_removes_the_sale(self):
        self.db.raise_on[('New_MotorBike', 'update')] = Exception('network down')
        r, page, _ = self.create()
        self.assertEqual(r.status_code, 200)
        self.assertIn(ROLLED_BACK, page)
        self.assertEqual(self.rows('Sale', SaleID=NEW_ID), [])
        self.assertIn(('Sale', 1), self.db.deletes)
        self.assertEqual(self.status(12), 'Available')
        self.assertNotIn('Record the first payment below', page)

    def test_status_update_matching_no_row_removes_the_sale(self):
        def bike_vanishes(db):
            db.tables['New_MotorBike'] = [b for b in db.tables['New_MotorBike'] if b['NB_ID'] != 12]
        self.db.before_update['New_MotorBike'] = bike_vanishes
        r, page, _ = self.create()
        self.assertEqual(r.status_code, 200)
        self.assertIn(ROLLED_BACK, page)
        self.assertEqual(self.rows('Sale', SaleID=NEW_ID), [])

    def test_rollback_failure_is_reported_with_the_sale_id(self):
        self.db.raise_on[('New_MotorBike', 'update')] = Exception('network down')
        self.db.raise_on[('Sale', 'delete')] = Exception('network down')
        r, page, _ = self.create()
        self.assertEqual(r.status_code, 200)
        self.assertIn(ROLLBACK_FAILED, page)
        self.assertEqual(len(self.rows('Sale', SaleID=NEW_ID)), 1)

    def test_rollback_without_an_id_deletes_by_bike(self):
        self.db.raise_on[('New_MotorBike', 'update')] = Exception('network down')
        original = sale._inserted_sale_id
        sale._inserted_sale_id = lambda result: None
        try:
            r, page, _ = self.create()
        finally:
            sale._inserted_sale_id = original
        self.assertIn(ROLLED_BACK, page)
        self.assertEqual(self.rows('Sale', New_MotorBike_NB_ID=12), [])
        self.assertEqual(len(self.rows('Sale')), 2)

    def test_insert_payload_has_no_audit_fields(self):
        self.create()
        payload = [rows for t, rows in self.db.inserts if t == 'Sale'][0][0]
        for field in AUDIT_FIELDS:
            self.assertNotIn(field, payload)


class EditAvailability(HardeningBase):
    def test_unchanged_bike_is_not_rechecked(self):
        r, _, flashes = self.edit(TotalAmount='1050')
        self.assertEqual(r.status_code, 302)
        self.assertEqual(flashes, ['Sale 1 was updated successfully.'])
        self.assertEqual(self.rows('Sale', SaleID=1)[0]['TotalAmount'], 1050.0)
        self.assertFalse(self.bike_checked())

    def test_change_to_available_bike_swaps_statuses(self):
        r, _, flashes = self.edit(New_MotorBike_NB_ID='12')
        self.assertEqual(r.status_code, 302)
        self.assertEqual(self.rows('Sale', SaleID=1)[0]['New_MotorBike_NB_ID'], 12)
        self.assertEqual(self.status(12), 'Sold')
        self.assertEqual(self.status(10), 'Available')

    def test_change_to_reserved_bike_refused(self):
        r, page, _ = self.edit(New_MotorBike_NB_ID='13')
        self.assertEqual(r.status_code, 200)
        self.assertIn(UNAVAILABLE, page)
        self.assertEqual(self.rows('Sale', SaleID=1)[0]['New_MotorBike_NB_ID'], 10)
        self.assertEqual(self.db.updates, [])

    def test_change_to_bike_in_another_sale_refused(self):
        r, page, _ = self.edit(New_MotorBike_NB_ID='11')
        self.assertEqual(r.status_code, 200)
        self.assertIn(DUPLICATE, page)
        self.assertEqual(self.db.updates, [])

    def test_check_failure_saves_nothing(self):
        def fail_status_check(q):
            return Exception('network down') if q.columns == 'NB_ID, Status' else None
        self.db.raise_on[('New_MotorBike', 'select')] = fail_status_check
        r, page, _ = self.edit(New_MotorBike_NB_ID='12')
        self.assertEqual(r.status_code, 200)
        self.assertIn(CHECK_FAILED, page)
        self.assertEqual(self.db.updates, [])

    def test_reservation_sale_keeps_its_bike_without_a_check(self):
        r, _, flashes = self.edit(sale_id=2, New_MotorBike_NB_ID='13', TotalAmount='900',
                                  Customer_CustomerID='2', Employee_EmployeeID='')
        self.assertEqual(r.status_code, 302)
        self.assertEqual(self.rows('Sale', SaleID=2)[0]['New_MotorBike_NB_ID'], 11)
        self.assertEqual(self.status(13), 'Reserved')
        self.assertFalse(self.bike_checked())


class CustomerValidator(unittest.TestCase):
    def test_valid_values_are_trimmed_and_optional_blanks_become_none(self):
        cleaned, errors = validate_customer(customer_form(FirstName='  Nina ', Town=' Curepipe '))
        self.assertEqual(errors, {})
        self.assertEqual(cleaned['FirstName'], 'Nina')
        self.assertEqual(cleaned['Town'], 'Curepipe')
        self.assertIsNone(cleaned['HomeNumber'])
        self.assertIsNone(cleaned['PostCode'])
        self.assertEqual(tuple(cleaned), CUSTOMER_FIELDS)

    def test_optional_values_are_kept(self):
        cleaned, errors = validate_customer(customer_form(HomeNumber=' 4601234 ', PostCode='74404'))
        self.assertEqual(errors, {})
        self.assertEqual(cleaned['HomeNumber'], '4601234')
        self.assertEqual(cleaned['PostCode'], '74404')

    def test_each_required_field_has_its_message(self):
        expected = {
            'FirstName': 'First name is required.', 'LastName': 'Last name is required.',
            'PhoneNumber': 'Phone number is required.', 'Email': 'Email address is required.',
            'Street': 'Street address is required.', 'Town': 'Town is required.',
            'NIC': 'NIC number is required.',
        }
        for field, message in expected.items():
            _, errors = validate_customer(customer_form(**{field: '   '}))
            self.assertEqual(errors, {field: message}, field)
        _, errors = validate_customer({})
        self.assertEqual(errors, expected)

    def test_length_limits(self):
        limits = {'FirstName': 50, 'LastName': 50, 'PhoneNumber': 20, 'HomeNumber': 20,
                  'Street': 50, 'Town': 60, 'PostCode': 10, 'NIC': 20}
        for field, limit in limits.items():
            _, errors = validate_customer(customer_form(**{field: 'x' * limit}))
            self.assertNotIn(field, errors, field)
            _, errors = validate_customer(customer_form(**{field: 'x' * (limit + 1)}))
            self.assertIn('must not exceed', errors.get(field, ''), field)
        _, errors = validate_customer(customer_form(Email='a' * 89 + '@example.com'))
        self.assertEqual(errors, {'Email': 'Email must not exceed 100 characters.'})

    def test_email_format(self):
        for bad in ('nina', 'nina@example', '@example.com', 'a@b@c.com'):
            _, errors = validate_customer(customer_form(Email=bad))
            self.assertEqual(errors, {'Email': 'Please enter a valid email address.'}, bad)

    def test_json_values_are_accepted(self):
        cleaned, errors = validate_customer(customer_form(PhoneNumber=57001122, HomeNumber=None))
        self.assertEqual(errors, {})
        self.assertEqual(cleaned['PhoneNumber'], '57001122')
        self.assertIsNone(cleaned['HomeNumber'])


class CustomerRoutesUseValidator(Base):
    tables = staticmethod(lambda: {'Customer': [
        {'CustomerID': 1, 'FirstName': 'Ana', 'LastName': 'Test', 'PhoneNumber': '5001', 'HomeNumber': None,
         'Email': 'ana@example.com', 'Street': 'Main', 'Town': 'Port Louis', 'PostCode': None,
         'NIC': 'A1', 'AuthUserID': None}]})

    def test_create_inserts_cleaned_values_only(self):
        r, _, flashes = self.post(url('customer.create'), customer_form(FirstName=' Nina ', PostCode=' 74404 '))
        self.assertEqual(r.status_code, 302)
        self.assertEqual(flashes, ['Customer "Nina Ramdin" was added successfully.'])
        payload = [rows for t, rows in self.db.inserts if t == 'Customer'][0][0]
        self.assertEqual(set(payload) - {'CustomerID'}, set(CUSTOMER_FIELDS))
        self.assertEqual(payload['FirstName'], 'Nina')
        self.assertEqual(payload['PostCode'], '74404')
        self.assertIsNone(payload['HomeNumber'])

    def test_create_shows_validator_errors(self):
        r, page, _ = self.post(url('customer.create'), customer_form(Email='bad', Town=''))
        self.assertEqual(r.status_code, 200)
        self.assertIn('Please enter a valid email address.', page)
        self.assertIn('Town is required.', page)
        self.assertFalse(any(t == 'Customer' for t, _ in self.db.inserts))

    def test_edit_updates_cleaned_values(self):
        r, _, flashes = self.post(url('customer.edit', customer_id=1), customer_form(LastName=' Ramdin '))
        self.assertEqual(r.status_code, 302)
        self.assertEqual(flashes, ['Customer "Nina Ramdin" was updated successfully.'])
        table, payload, count = self.db.updates[0]
        self.assertEqual((table, count), ('Customer', 1))
        self.assertEqual(set(payload), set(CUSTOMER_FIELDS))
        self.assertEqual(payload['LastName'], 'Ramdin')

    def test_edit_shows_validator_errors(self):
        r, page, _ = self.post(url('customer.edit', customer_id=1), customer_form(NIC='x' * 21))
        self.assertEqual(r.status_code, 200)
        self.assertIn('NIC must not exceed 20 characters.', page)
        self.assertEqual(self.db.updates, [])


class StockDeleteMessage(Base):
    tables = staticmethod(lambda: {
        'Stock': [{'Stock_ID': 5, 'Size': 'M', 'Spare_Parts_SP_id': 1, 'QOH': 3}],
        'Spare_Parts': [{'SP_id': 1, 'SP_name': 'Brake Pad'}],
    })

    def test_blocked_delete_mentions_sales(self):
        self.db.raise_on[('Stock', 'delete')] = Exception(
            'update or delete on table "Stock" violates foreign key constraint "Sale_Item_Stock_fk"')
        _, _, flashes = self.post(url('stock.delete', stock_id=5))
        self.assertEqual(len(flashes), 1)
        self.assertIn('referenced by one or more purchase order, appointment or sale records.', flashes[0])


if __name__ == '__main__':
    unittest.main()
