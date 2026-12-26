"""
Employee Portal: parts used on a job (docs/employee_job_parts.sql). The database function is a
fake here with the same error codes; the rules themselves are enforced and checked in the database
(employee_job_parts_sql_check.mjs). That the stock moves once, when an admin completes the appointment,
is test_completion_deducts_stock_once in test_fix3.py.

Run from the repo root:  venv/Scripts/python -W ignore tests/test_employee_job_parts.py
"""
import re
import unittest
from datetime import timedelta

from employee_portal_fake import FakeAPIError
from test_employee_portal import P, PortalBase, job, today

import app.modules.appointment.routes as admin_appointment
import app.modules.employee_portal.job_parts as jp

URL = f'{P}/jobs/11/parts'
PADS, FILTER = 'Brake Pad (Honda)', 'Air Filter (Honda)'


class JobPartsTests(PortalBase):
    def setUp(self):
        super().setUp()
        t = today()
        self.uid = self.add_mechanic(
            my_jobs=[job(11, t + timedelta(days=2)), job(12, t, status='In Progress'),
                     job(13, t - timedelta(days=5), status='Completed'),
                     job(14, t + timedelta(days=1), status='Cancelled')],
            available_appointments=[job(21, t + timedelta(days=3), status='Pending')],
            job_parts=[{'stock_id': 1, 'category_name': 'Brakes', 'label': PADS, 'in_stock': 5},
                       {'stock_id': 3, 'category_name': 'Engine', 'label': FILTER, 'in_stock': 9}],
            my_job_parts=[{'appointment_id': 11, 'stock_id': 1, 'label': PADS, 'quantity': 2},
                          {'appointment_id': 13, 'stock_id': 3, 'label': FILTER, 'quantity': 4}])
        self.db_rows = self.backend.data[self.uid]
        self.db_rows.rpc_handlers['add_my_job_part'] = self.add_my_job_part
        self.db_rows.rpc_handlers['remove_my_job_part'] = self.remove_my_job_part
        self.login()

    def add_my_job_part(self, db, params):
        code = self.backend.rpc_errors.get('add_my_job_part')
        if code:
            raise code if isinstance(code, Exception) else FakeAPIError(code)
        if 'add_my_job_part' in self.backend.rpc_results:
            return self.backend.rpc_results['add_my_job_part']
        rows = [r for r in db.tables['my_job_parts'] if r['appointment_id'] == params['p_appointment_id']
                and r['stock_id'] == params['p_stock_id']]
        if params['p_shown_quantity'] != (rows[0]['quantity'] if rows else 0):
            raise FakeAPIError('PARTS_CHANGED')
        if rows:
            rows[0]['quantity'] += params['p_quantity']
            return rows[0]['quantity']
        label = next(p['label'] for p in db.tables['job_parts'] if p['stock_id'] == params['p_stock_id'])
        db.tables['my_job_parts'].append({'appointment_id': params['p_appointment_id'], 'label': label,
                                          'stock_id': params['p_stock_id'], 'quantity': params['p_quantity']})
        return params['p_quantity']

    def remove_my_job_part(self, db, params):
        code = self.backend.rpc_errors.get('remove_my_job_part')
        if code:
            raise FakeAPIError(code)
        if 'remove_my_job_part' in self.backend.rpc_results:
            return self.backend.rpc_results['remove_my_job_part']
        for r in db.tables['my_job_parts']:
            if (r['appointment_id'], r['stock_id'], r['quantity']) == (
                    params['p_appointment_id'], params['p_stock_id'], params['p_shown_quantity']):
                db.tables['my_job_parts'].remove(r)
                return r['quantity']
        raise FakeAPIError('PARTS_CHANGED')

    def sent(self, name='add_my_job_part'):
        return [c for c in self.db_rows.rpc_calls if c[0] == name]

    def test_jobs_page_links(self):
        _, body = self.get(f'{P}/jobs')
        for appt, shown in ((11, True), (12, True), (13, True), (14, False), (21, False)):
            self.assertEqual(f'href="{P}/jobs/{appt}/parts"' in body, shown, appt)
        self.assertIn(f'action="{P}/jobs/11/release"', body)
        self.assertRegex(body, r'data-ep-confirm="Release the job on [^"]*Parts that were added stay on the job: '
                               r'remove them first if they were not used\."')

    def test_page_shows_the_parts_of_this_job_and_the_form(self):
        r, body = self.get(URL)
        self.assertEqual(r.status_code, 200)
        self.assertRegex(body, re.escape(PADS) + r'</span>\s*<span class="ep-nowrap">\s*x 2\s')
        self.assertIn('name="part" value="1:2"', body)
        self.assertIn(f'data-ep-once data-ep-confirm="Remove 2 x {PADS} from this job?"', body)
        self.assertNotIn('x 4', body)
        self.assertIn('<optgroup label="Brakes">', body)
        self.assertRegex(body, r'<option value="1:2" >' + re.escape(PADS) + r' \(5 in stock\)')
        self.assertIn('<option value="3:0"', body)
        self.assertIn('data-ep-once data-ep-confirm="Add this part to the job?', body)
        self.assertRegex(body, r'nav-link active"\s+href="/employee-portal/jobs"')
        self.assertNotRegex(body, r'Rs\.|[Pp]rice')
        self.assert_shared_client_untouched()

    def test_open_statuses_are_those_of_the_admin_panel(self):
        self.assertEqual(jp.OPEN_STATUSES, admin_appointment.LINE_EDIT_STATUSES)

    def test_completed_job_is_read_only(self):
        _, body = self.get(f'{P}/jobs/13/parts')
        self.assertIn('x 4', body)
        self.assertIn('Parts can only be added while the job is Confirmed or In Progress.', body)
        self.assertNotIn('<select', body)
        self.assertNotIn('/parts/remove', body)

    def test_add_a_new_part_and_more_of_it(self):
        r, flashes = self.post(URL, {'part': '3:0', 'quantity': '2'})
        self.assertTrue(r.headers['Location'].endswith(URL))
        self.assertIn('The part was added. This job now has 2 of it.', flashes)
        self.assertEqual(self.sent()[-1][1], {'p_appointment_id': 11, 'p_stock_id': 3, 'p_quantity': 2,
                                              'p_shown_quantity': 0})
        r, flashes = self.post(URL, {'part': '1:2', 'quantity': '1'})
        self.assertIn('The part was added. This job now has 3 of it.', flashes)
        self.assert_shared_client_untouched()

    def test_a_price_in_the_request_is_ignored(self):
        self.post(URL, {'part': '3:0', 'quantity': '1', 'price': '1', 'S_Price': '1', 'p_price': '1'})
        self.assertEqual(set(self.sent()[-1][1]), {'p_appointment_id', 'p_stock_id', 'p_quantity', 'p_shown_quantity'})
        self.post(f'{URL}/remove', {'part': '1:2', 'price': '1', 'p_price': '1'})
        self.assertEqual(set(self.sent('remove_my_job_part')[-1][1]), {'p_appointment_id', 'p_stock_id', 'p_shown_quantity'})

    def test_remove(self):
        r, flashes = self.post(f'{URL}/remove', {'part': '1:2'})
        self.assertTrue(r.headers['Location'].endswith(URL))
        self.assertEqual(flashes, ['The part was removed from this job.'])
        self.assertEqual(self.sent('remove_my_job_part')[-1][1],
                         {'p_appointment_id': 11, 'p_stock_id': 1, 'p_shown_quantity': 2})
        _, body = self.get(URL)
        self.assertIn('No parts have been added yet.', body)
        _, flashes = self.post(f'{URL}/remove', {'part': '1:2'})       # sent twice
        self.assertEqual(flashes, [jp.REMOVE_ERRORS['PARTS_CHANGED']])
        self.assertEqual(self.client.get(f'{URL}/remove').status_code, 405)
        self.assert_shared_client_untouched()

    def test_remove_refused(self):
        for code, text, target in (
                ('BILL_BELOW_PAID', 'This part cannot be removed: the bill would fall below the amount the customer '
                                    'has already paid. Ask an admin.', URL),
                ('JOB_CLOSED', 'Parts can only be changed while the job is Confirmed or In Progress. Nothing was changed.', URL),
                ('PARTS_CHANGED', 'The parts of this job changed in the meantime. Nothing was removed now: check the list.', URL),
                ('JOB_NOT_FOUND', 'This job was not found, or it is no longer yours.', f'{P}/jobs'),
                ('NOT_A_MECHANIC', 'Only staff who take appointments can change the parts of a job.', f'{P}/jobs'),
                ('server closed the connection', jp.UNKNOWN_MSG, URL)):
            self.backend.rpc_errors['remove_my_job_part'] = code
            r, flashes = self.post(f'{URL}/remove', {'part': '1:2'})
            self.assertTrue(r.headers['Location'].endswith(target), code)
            self.assertEqual(flashes, [text], code)
        self.backend.rpc_errors.clear()
        self.backend.rpc_results['remove_my_job_part'] = None
        _, flashes = self.post(f'{URL}/remove', {'part': '1:2'})
        self.assertEqual(flashes, [jp.UNKNOWN_MSG])
        sent = len(self.sent('remove_my_job_part'))
        for part in ('', 'x', '1', '1:', ':2', '1:-2'):
            _, flashes = self.post(f'{URL}/remove', {'part': part})
            self.assertEqual(flashes, ['Please choose a part.'], part)
        self.assertEqual(len(self.sent('remove_my_job_part')), sent)

    def test_the_same_form_twice(self):
        self.post(URL, {'part': '3:0', 'quantity': '2'})
        r, body = self.follow(URL, {'part': '3:0', 'quantity': '2'})
        self.assertIn('The parts of this job changed in the meantime. Nothing was added now', body)
        self.assertIn('<option value="3:2" selected>', body)          # the current quantity, part kept
        self.assertRegex(body, r'name="quantity" value="2"')

    def test_bad_input_is_not_sent(self):
        for part in ('', 'abc', '3', '3:', '3:x', '3:-1', ':0', '-3:0', '9' * 5000 + ':0'):
            _, body = self.follow(URL, {'part': part, 'quantity': '1'})
            self.assertIn('Please choose a part.', body, part[:20])
        for quantity in ('', '0', '-1', '1.5', 'two', '1001', '\u0662'):
            _, body = self.follow(URL, {'part': '3:0', 'quantity': quantity})
            self.assertIn('The quantity must be a whole number from 1 to 1000.', body, quantity)
            self.assertIn('<option value="3:0" selected>', body)
        self.assertEqual(self.sent(), [])

    def test_errors_on_the_form(self):
        for code, text in {'PART_NOT_FOUND': 'This part no longer exists.',
                           'INVALID_QUANTITY': 'The quantity must be a whole number',
                           'INSUFFICIENT_STOCK': 'There is not enough of this part in stock.'}.items():
            self.backend.rpc_errors['add_my_job_part'] = code
            r, body = self.follow(URL, {'part': '3:0', 'quantity': '1'})
            self.assertEqual(r.status_code, 200)
            self.assertRegex(body, r'invalid-feedback">' + re.escape(text), code)
        error = FakeAPIError('INSUFFICIENT_STOCK')
        error.details = 'Only 5 of Brake Pad in stock, and 2 already on this job.'
        self.backend.rpc_errors['add_my_job_part'] = error
        _, body = self.follow(URL, {'part': '1:2', 'quantity': '4'})
        self.assertIn('invalid-feedback">Only 5 of Brake Pad in stock, and 2 already on this job.', body)

    def test_errors_that_leave_the_form(self):
        for code, text, target in (
                ('JOB_NOT_FOUND', 'This job was not found, or it is no longer yours.', f'{P}/jobs'),
                ('NOT_A_MECHANIC', 'Only staff who take appointments can change the parts of a job.', f'{P}/jobs'),
                ('NOT_EMPLOYEE', 'This login is not linked to an employee account.', f'{P}/jobs'),
                ('JOB_CLOSED', 'Parts can only be changed while the job is Confirmed or In Progress. Nothing was changed.', URL),
                ('server closed the connection', jp.UNKNOWN_MSG, URL)):
            self.backend.rpc_errors['add_my_job_part'] = code
            r, flashes = self.post(URL, {'part': '3:0', 'quantity': '1'})
            self.assertTrue(r.headers['Location'].endswith(target), code)
            self.assertEqual(flashes, [text], code)
        self.backend.rpc_errors.clear()
        self.backend.rpc_results['add_my_job_part'] = None
        _, flashes = self.post(URL, {'part': '3:0', 'quantity': '1'})
        self.assertEqual(flashes, [jp.UNKNOWN_MSG])

    def test_job_of_somebody_else(self):
        r = self.client.get(f'{P}/jobs/99/parts')
        self.assertTrue(r.headers['Location'].endswith(f'{P}/jobs'))
        _, body = self.get(f'{P}/jobs')
        self.assertIn(jp.JOB_NOT_FOUND_MSG, body)

    def test_load_failures(self):
        self.backend.fail_views = {'my_jobs'}
        self.assertTrue(self.client.get(URL).headers['Location'].endswith(f'{P}/jobs'))
        for view in ('job_parts', 'my_job_parts'):
            self.backend.fail_views = {view}
            r, body = self.get(URL)
            self.assertEqual(r.status_code, 200)
            self.assertIn('The parts could not be loaded. Please refresh the page.', body)
            self.assertIn('Parts cannot be added right now.', body)
            self.assertNotIn('There are no parts in stock', body)
        self.assertNotIn('No parts have been added yet.', body)       # the list itself failed

    def test_nothing_in_stock_keeps_the_refusal(self):
        self.db_rows.tables['job_parts'] = []
        _, body = self.get(URL)
        self.assertIn('There are no parts in stock right now.', body)
        self.backend.rpc_errors['add_my_job_part'] = 'INSUFFICIENT_STOCK'
        _, body = self.follow(URL, {'part': '3:0', 'quantity': '1'})
        self.assertIn('There is not enough of this part in stock.', body)

    def test_other_roles_and_visitors(self):
        self.client.post(f'{P}/logout')
        self.assertTrue(self.client.get(URL).headers['Location'].endswith(f'{P}/login'))
        self.assertTrue(self.client.post(URL).headers['Location'].endswith(f'{P}/login'))
        self.add_clerk(my_jobs=[job(11, today())])
        self.login('carl@shop.mu')
        for call in (self.client.get, self.client.post):
            self.assertTrue(call(URL).headers['Location'].endswith(f'{P}/'))
        self.assertTrue(self.client.post(f'{URL}/remove', data={'part': '1:2'}).headers['Location'].endswith(f'{P}/'))
        self.assertEqual(self.rpc_calls('add_my_job_part') + self.rpc_calls('remove_my_job_part'), [])


if __name__ == '__main__':
    unittest.main()
