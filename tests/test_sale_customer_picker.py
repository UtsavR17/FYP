"""
Sale customer picker tests (Sales Spare Parts, Stage 3): GET /sales/customers/search, POST
/sales/customers/quick-add, the picker on the Sale Create and Edit forms (no "load all customers"
query any more) and the sale_form.js script. Fake Supabase + Flask test client.

The fake client ignores or_() and ilike(), so these tests exercise the Python-side filter that the
route applies after the database filter. The or_() text itself is captured separately.

Run from the repo root:  venv/Scripts/python -W ignore tests/test_sale_customer_picker.py
"""
import json
import os
import unittest
from unittest import mock

import fake_supabase
from harness import APP, REPO, Base, url  # noqa: F401
from test_fix1 import TODAY, base_tables

import app.modules.sale.routes as sale  # noqa: E402
from app.utils.customer_validation import CUSTOMER_FIELDS  # noqa: E402

PICK_KEYS = {'id', 'label', 'name', 'nic', 'phone'}
XHR = {'X-Requested-With': 'XMLHttpRequest'}
EMAIL_WARNING = 'A customer with this email already exists.'
AUDIT_FIELDS = ('Date_Created', 'Created_By', 'Date_Updated', 'Updated_By')


def customers():
    return [
        {'CustomerID': 1, 'FirstName': 'Alice', 'LastName': 'Martin', 'NIC': 'A1234567', 'PhoneNumber': '57001122',
         'Email': 'alice@example.com', 'Street': '1 Royal Road', 'Town': 'Curepipe', 'PostCode': '74404',
         'HomeNumber': '4601111'},
        {'CustomerID': 2, 'FirstName': 'Bob', 'LastName': 'Lee', 'NIC': 'B7654321', 'PhoneNumber': '57003344',
         'Email': 'bob@example.com', 'Street': '2 Coastal Road', 'Town': 'Flacq', 'PostCode': None,
         'HomeNumber': None},
        {'CustomerID': 3, 'FirstName': 'Alicia', 'LastName': 'Ramdin', 'NIC': 'R1112223', 'PhoneNumber': '59005566',
         'Email': 'alicia@example.com', 'Street': '3 Main Street', 'Town': 'Rose Hill', 'PostCode': None,
         'HomeNumber': None},
        {'CustomerID': 4, 'FirstName': 'Martin', 'LastName': 'Aubert', 'NIC': 'M9998887', 'PhoneNumber': '52007788',
         'Email': 'martin@example.com', 'Street': '4 Pope Hennessy', 'Town': 'Port Louis', 'PostCode': None,
         'HomeNumber': None},
    ]


def tables():
    t = base_tables()
    t['Customer'] = customers()
    return t


def new_customer(**over):
    data = {'FirstName': 'Nina', 'LastName': 'Patel', 'PhoneNumber': '58001234', 'HomeNumber': '',
            'Email': 'nina@example.com', 'Street': '5 Sea View', 'Town': 'Mahebourg', 'PostCode': '',
            'NIC': 'P5556667'}
    data.update(over)
    return data


def sale_form(**over):
    data = {'SaleType': 'Motorcycle', 'Customer_CustomerID': '1', 'New_MotorBike_NB_ID': '12',
            'Employee_EmployeeID': '1', 'SaleDate': TODAY, 'TotalAmount': '1200'}
    data.update(over)
    return data


class PickerBase(Base):
    tables = staticmethod(tables)

    def search(self, q):
        r = self.client.get(url('sale.customer_search', q=q))
        return r, r.get_json()

    def quick_add(self, data, headers=XHR, as_json=True):
        if as_json:
            r = self.client.post(url('sale.customer_quick_add'), data=json.dumps(data),
                                 content_type='application/json', headers=headers)
        else:
            r = self.client.post(url('sale.customer_quick_add'), data=data, headers=headers)
        return r, r.get_json()

    def customer_queries(self):
        return [e for e in self.db.log if e[0] == 'Customer' and e[1] == 'select']

    def customer_inserts(self):
        return [rows for t, rows in self.db.inserts if t == 'Customer']


class Search(PickerBase):
    def test_short_or_empty_text_returns_nothing_without_a_query(self):
        for q in ('', 'a', '  a  ', '%*', '(a)', ', ,'):
            r, body = self.search(q)
            self.assertEqual(r.status_code, 200, q)
            self.assertEqual(body, [], q)
        self.assertEqual(self.customer_queries(), [])

    def test_entries_never_include_email_or_address(self):
        _, body = self.search('alice')
        self.assertEqual([c['id'] for c in body], [1])
        self.assertEqual(set(body[0]), PICK_KEYS)
        self.assertEqual(body[0], {'id': 1, 'label': 'Alice Martin (NIC A1234567, 57001122)',
                                   'name': 'Alice Martin', 'nic': 'A1234567', 'phone': '57001122'})
        text = json.dumps(body)
        for private in ('alice@example.com', 'Royal Road', 'Curepipe', '74404', '4601111'):
            self.assertNotIn(private, text)
        self.assertEqual({e[2] for e in self.customer_queries()},
                         {'CustomerID, FirstName, LastName, NIC, PhoneNumber'})

    def test_matches_first_name_last_name_nic_and_phone(self):
        self.assertEqual([c['id'] for c in self.search('ALIC')[1]], [1, 3])
        self.assertEqual([c['id'] for c in self.search('ramdin')[1]], [3])
        self.assertEqual([c['id'] for c in self.search('b7654')[1]], [2])
        self.assertEqual([c['id'] for c in self.search('5566')[1]], [3])

    def test_every_word_must_match(self):
        self.assertEqual([c['id'] for c in self.search('alice mar')[1]], [1])
        self.assertEqual([c['id'] for c in self.search('martin')[1]], [4, 1])
        self.assertEqual([c['id'] for c in self.search('  martin   aub ')[1]], [4])
        self.assertEqual([c['id'] for c in self.search('alice 3344')[1]], [])

    def test_filter_characters_are_removed(self):
        self.assertEqual([c['id'] for c in self.search('ali(ce)')[1]], [1])
        self.assertEqual([c['id'] for c in self.search('%lee*,')[1]], [2])

    def test_database_filter_uses_the_first_word_on_four_columns(self):
        calls = []

        def or_(query, filters, *a, **k):
            calls.append(filters)
            return query
        with mock.patch.object(fake_supabase.Query, 'or_', or_, create=True):
            self.search('Ali(ce) Mar,tin')
        self.assertEqual(calls, ['FirstName.ilike.*alice*,LastName.ilike.*alice*,'
                                 'NIC.ilike.*alice*,PhoneNumber.ilike.*alice*'])

    def test_ordered_by_last_then_first_name(self):
        _, body = self.search('martin')
        self.assertEqual([c['name'] for c in body], ['Martin Aubert', 'Alice Martin'])

    def test_at_most_twenty_results(self):
        self.db.tables['Customer'] = [
            {'CustomerID': 100 + i, 'FirstName': f'Sam{i:02d}', 'LastName': 'Smith', 'NIC': f'S{i:07d}',
             'PhoneNumber': f'5800{i:04d}'} for i in range(25)]
        _, body = self.search('smith')
        self.assertEqual(len(body), sale.CUSTOMER_SEARCH_LIMIT)
        self.assertEqual(body[0]['name'], 'Sam00 Smith')
        self.assertEqual(body[-1]['name'], 'Sam19 Smith')
        _, body = self.search('smith sam')                  # read 200 rows, still show 20
        self.assertEqual(len(body), sale.CUSTOMER_SEARCH_LIMIT)

    def test_reads_more_rows_when_several_words_must_match(self):
        limits = []
        original = fake_supabase.Query.limit

        def limit(query, n):
            if query.table == 'Customer':
                limits.append(n)
            return original(query, n)
        with mock.patch.object(fake_supabase.Query, 'limit', limit):
            self.search('alice')
            self.search('alice martin')
        self.assertEqual(limits, [sale.CUSTOMER_SEARCH_LIMIT, sale.CUSTOMER_SEARCH_FETCH])

    def test_database_error_is_reported_as_json(self):
        self.db.raise_on[('Customer', 'select')] = Exception('network down')
        r, body = self.search('alice')
        self.assertEqual(r.status_code, 500)
        self.assertEqual(body, {'error': 'Could not search customers. Please try again.'})

    def test_requires_sign_in(self):
        with self.client.session_transaction() as s:
            s.clear()
        r = self.client.get(url('sale.customer_search', q='alice'))
        self.assertEqual(r.status_code, 302)
        self.assertIn(url('auth.login'), r.headers['Location'])


class QuickAdd(PickerBase):
    def test_adds_and_returns_the_picker_entry(self):
        r, body = self.quick_add(new_customer(FirstName='  Nina '))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(body, {'ok': True, 'customer': {
            'id': 5, 'label': 'Nina Patel (NIC P5556667, 58001234)', 'name': 'Nina Patel',
            'nic': 'P5556667', 'phone': '58001234'}})
        payload = self.customer_inserts()[0][0]
        self.assertEqual(set(payload) - {'CustomerID'}, set(CUSTOMER_FIELDS))     # id added by the fake
        self.assertEqual(payload['FirstName'], 'Nina')
        self.assertIsNone(payload['HomeNumber'])
        for field in AUDIT_FIELDS:
            self.assertNotIn(field, payload)

    def test_form_fields_are_accepted_too(self):
        r, body = self.quick_add(new_customer(), as_json=False)
        self.assertEqual(r.status_code, 200)
        self.assertTrue(body['ok'])
        self.assertEqual(len(self.rows('Customer', NIC='P5556667')), 1)

    def test_request_without_the_script_header_is_refused(self):
        r, body = self.quick_add(new_customer(), headers={})
        self.assertEqual(r.status_code, 400)
        self.assertEqual(body, {'ok': False, 'errors': {'form': sale.QUICK_ADD_BAD_REQUEST_MSG}})
        self.assertEqual(self.customer_inserts(), [])

    def test_validation_errors_use_the_shared_validator(self):
        r, body = self.quick_add(new_customer(Email='not-an-email', Town='', NIC='x' * 21))
        self.assertEqual(r.status_code, 400)
        self.assertEqual(body, {'ok': False, 'errors': {
            'Email': 'Please enter a valid email address.', 'Town': 'Town is required.',
            'NIC': 'NIC must not exceed 20 characters.'}})
        self.assertEqual(self.customer_inserts(), [])

    def test_non_object_json_is_a_validation_error(self):
        r = self.client.post(url('sale.customer_quick_add'), data='[1, 2]',
                             content_type='application/json', headers=XHR)
        self.assertEqual(r.status_code, 400)
        self.assertEqual(r.get_json()['errors']['FirstName'], 'First name is required.')

    def test_duplicate_nic_returns_the_existing_customer(self):
        r, body = self.quick_add(new_customer(NIC='B7654321'))
        self.assertEqual(r.status_code, 409)
        self.assertEqual(body, {'ok': False, 'duplicate': {
            'field': 'NIC', 'id': 2, 'label': 'Bob Lee (NIC B7654321, 57003344)', 'name': 'Bob Lee',
            'nic': 'B7654321', 'phone': '57003344'}})
        self.assertNotIn('bob@example.com', r.get_data(as_text=True))
        self.assertEqual(self.customer_inserts(), [])

    def test_duplicate_phone_returns_the_existing_customer(self):
        r, body = self.quick_add(new_customer(PhoneNumber=' 59005566 '))
        self.assertEqual(r.status_code, 409)
        self.assertEqual(body['duplicate']['field'], 'PhoneNumber')
        self.assertEqual(body['duplicate']['id'], 3)
        self.assertEqual(self.customer_inserts(), [])

    def test_same_email_is_added_with_a_warning(self):
        r, body = self.quick_add(new_customer(Email='ALICE@example.com'))
        self.assertEqual(r.status_code, 200)
        self.assertTrue(body['ok'])
        self.assertEqual(body['warning'], EMAIL_WARNING)
        self.assertEqual(body['customer']['id'], 5)
        self.assertEqual(len(self.customer_inserts()), 1)

    def test_new_email_has_no_warning(self):
        _, body = self.quick_add(new_customer())
        self.assertNotIn('warning', body)

    def test_unique_race_reports_the_customer_added_meanwhile(self):
        def race(query):
            self.db.tables['Customer'].append({'CustomerID': 9, 'FirstName': 'Other', 'LastName': 'Clerk',
                                               'NIC': 'P5556667', 'PhoneNumber': '50000000'})
            return Exception('duplicate key value violates unique constraint "unique_customer_nic"')
        self.db.raise_on[('Customer', 'insert')] = race
        r, body = self.quick_add(new_customer())
        self.assertEqual(r.status_code, 409)
        self.assertEqual(body['duplicate']['id'], 9)
        self.assertEqual(body['duplicate']['field'], 'NIC')

    def test_unique_race_without_a_readable_row_names_the_field(self):
        self.db.raise_on[('Customer', 'insert')] = Exception(
            'duplicate key value violates unique constraint "unique_customer_phone" (23505)')
        r, body = self.quick_add(new_customer())
        self.assertEqual(r.status_code, 409)
        self.assertEqual(body, {'ok': False, 'errors': {
            'PhoneNumber': 'A customer with this phone number already exists.'}})

    def test_other_insert_error(self):
        self.db.raise_on[('Customer', 'insert')] = Exception('network down')
        r, body = self.quick_add(new_customer())
        self.assertEqual(r.status_code, 500)
        self.assertEqual(body, {'ok': False, 'errors': {'form': sale.QUICK_ADD_FAILED_MSG}})

    def test_duplicate_check_failure_adds_nothing(self):
        self.db.raise_on[('Customer', 'select')] = Exception('network down')
        r, body = self.quick_add(new_customer())
        self.assertEqual(r.status_code, 500)
        self.assertEqual(body, {'ok': False, 'errors': {'form': sale.DUPLICATE_CHECK_FAILED_MSG}})
        self.assertEqual(self.customer_inserts(), [])

    def test_requires_sign_in(self):
        with self.client.session_transaction() as s:
            s.clear()
        r, _ = self.quick_add(new_customer())
        self.assertEqual(r.status_code, 302)
        self.assertEqual(self.customer_inserts(), [])


class SaleFormPicker(PickerBase):
    def test_create_form_loads_no_customer_list(self):
        r, page = self.get(url('sale.create'))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.customer_queries(), [])
        self.assertNotIn('Alice Martin', page)
        self.assertIn('id="customer-picker"', page)
        self.assertIn(f'data-search-url="{url("sale.customer_search")}"', page)
        self.assertIn(f'data-add-url="{url("sale.customer_quick_add")}"', page)
        self.assertRegex(page, r'<input type="hidden" id="Customer_CustomerID" name="Customer_CustomerID" value="">')
        self.assertIn('id="quickAddCustomerModal"', page)
        self.assertIn('Add New Customer', page)
        self.assertIn('js/sale_form.js', page)
        self.assertNotIn('<select class="form-select " id="Customer_CustomerID"', page)

    def test_modal_form_is_not_inside_the_sale_form(self):
        _, page = self.get(url('sale.create'))
        sale_form_end = page.index('</form>')
        self.assertGreater(page.index('id="quickAddCustomerForm"'), sale_form_end)

    def test_create_with_a_picked_customer(self):
        r, _, flashes = self.post(url('sale.create'), sale_form())
        self.assertEqual(r.status_code, 302)
        self.assertEqual(self.rows('Sale', SaleID=3)[0]['Customer_CustomerID'], 1)

    def test_unknown_customer_is_refused_and_cleared(self):
        r, page, _ = self.post(url('sale.create'), sale_form(Customer_CustomerID='999'))
        self.assertEqual(r.status_code, 200)
        self.assertIn('Please select a valid customer.', page)
        self.assertRegex(page, r'name="Customer_CustomerID" value=""')
        self.assertEqual(self.rows('Sale', SaleID=3), [])

    def test_bad_customer_values_are_refused(self):
        for value in ('abc', '0', '-4'):
            r, page, _ = self.post(url('sale.create'), sale_form(Customer_CustomerID=value))
            self.assertEqual(r.status_code, 200, value)
            self.assertIn('Please select a valid customer.', page)
        r, page, _ = self.post(url('sale.create'), sale_form(Customer_CustomerID=''))
        self.assertIn('Customer is required.', page)
        self.assertEqual(self.rows('Sale', SaleID=3), [])

    def test_customer_check_failure_saves_nothing(self):
        self.db.raise_on[('Customer', 'select')] = Exception('network down')
        r, page, _ = self.post(url('sale.create'), sale_form())
        self.assertEqual(r.status_code, 200)
        self.assertIn(sale.CUSTOMER_CHECK_FAILED_MSG, page)
        self.assertEqual(self.rows('Sale', SaleID=3), [])

    def test_other_errors_keep_the_picked_customer(self):
        # Task 61: the sale date can no longer be wrong (the server sets it), so another
        # field error stands in for it.
        r, page, _ = self.post(url('sale.create'), sale_form(TotalAmount=''))
        self.assertEqual(r.status_code, 200)
        self.assertIn('Total amount is required.', page)
        self.assertRegex(page, r'name="Customer_CustomerID" value="1"')
        self.assertIn('value="Alice Martin (NIC A1234567, 57001122)"', page)
        self.assertIn('Selected: Alice Martin (NIC A1234567, 57001122)', page)

    def test_edit_preselects_the_saved_customer(self):
        r, page = self.get(url('sale.edit', sale_id=1))
        self.assertEqual(r.status_code, 200)
        self.assertRegex(page, r'name="Customer_CustomerID" value="1"')
        self.assertIn('Selected: Alice Martin (NIC A1234567, 57001122)', page)
        self.assertNotIn('Bob Lee', page)
        self.assertEqual(len(self.customer_queries()), 1)

    def test_edit_shows_the_id_when_the_customer_cannot_be_read(self):
        self.db.raise_on[('Customer', 'select')] = Exception('network down')
        r, page = self.get(url('sale.edit', sale_id=1))
        self.assertEqual(r.status_code, 200)
        self.assertRegex(page, r'name="Customer_CustomerID" value="1"')
        self.assertIn('Selected: Customer 1', page)

    def test_edit_of_a_sale_without_customer(self):
        r, page = self.get(url('sale.edit', sale_id=2))
        self.assertEqual(r.status_code, 200)
        self.assertRegex(page, r'name="Customer_CustomerID" value=""')

    def test_edit_changes_the_customer(self):
        r, _, flashes = self.post(url('sale.edit', sale_id=1),
                                  sale_form(Customer_CustomerID='2', New_MotorBike_NB_ID='10', TotalAmount='1000'))
        self.assertEqual(r.status_code, 302)
        self.assertEqual(self.rows('Sale', SaleID=1)[0]['Customer_CustomerID'], 2)

    def test_edit_refuses_an_unknown_customer(self):
        r, page, _ = self.post(url('sale.edit', sale_id=1),
                               sale_form(Customer_CustomerID='999', New_MotorBike_NB_ID='10', TotalAmount='1000'))
        self.assertEqual(r.status_code, 200)
        self.assertIn('Please select a valid customer.', page)
        self.assertEqual(self.db.updates, [])


class SaleFormScript(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(os.path.join(REPO, 'app', 'static', 'js', 'sale_form.js'), encoding='utf-8') as f:
            cls.js = f.read()

    def test_debounce_and_minimum_length(self):
        self.assertIn('var DEBOUNCE_MS = 250;', self.js)
        self.assertIn('var MIN_CHARS = 2;', self.js)
        self.assertIn('setTimeout(function () { search(query); }, DEBOUNCE_MS)', self.js)

    def test_server_text_is_never_inserted_as_html(self):
        self.assertNotIn('innerHTML', self.js)
        self.assertNotIn('insertAdjacentHTML', self.js)
        self.assertNotIn('console.log', self.js)

    def test_quick_add_sends_json_with_the_script_header(self):
        self.assertIn("'X-Requested-With': 'XMLHttpRequest'", self.js)
        self.assertIn("'Content-Type': 'application/json'", self.js)
        self.assertIn('if (saveBtn.disabled) return;', self.js)

    def test_stale_search_results_are_ignored(self):
        self.assertEqual(self.js.count('if (seq !== requestSeq) return;'), 2)     # success and failure paths

    def test_typing_clears_the_previous_choice(self):
        self.assertIn("hidden.value = '';", self.js)


if __name__ == '__main__':
    unittest.main()
