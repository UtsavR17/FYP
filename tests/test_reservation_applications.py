"""
Task 69: staff review motorbike reservation applications, and the screens that depend on them.

  Applications  list (default Pending, filters, search, Mauritius times), view, approve, reject with a
                reason, every database error, both documents through a fresh short-lived link that is
                never logged or written on a page, and nothing for a user who is not staff
  Dashboard     count of Pending applications (own read: the live dashboard_counts() has no such key)
  Sale form     a bike held by a Pending or Approved application is not offered and is refused on the
                server, on Create and on Edit; an unreadable list refuses the save
  Motorbike     a held bike cannot be set to Sold on the New Motorbikes edit page
  Reservation   cancelling lists every online payment to refund; counter payments give a clear
                message; pickup or the delivery address is shown; Completed still needs a zero balance
  Deletes       motorbike or customer with an application: a clear message, nothing deleted
  Appointment   no Edit pencil on an online payment

The fake database functions follow docs/Task68_Schema_Changes.sql in the client repository.

Run from the repo root:  venv/Scripts/python -W ignore tests/test_reservation_applications.py
"""
import logging
import os
import re
import unittest
from datetime import datetime, timedelta, timezone

from harness import APP, REPO, Base, url
from test_fix1 import TODAY, base_tables

import app.dashboard.routes as dash  # noqa: E402

NOW = datetime.now(timezone.utc)
PATH_A, PATH_B = 'uid-1/aaaa-secret.pdf', 'uid-1/bbbb-secret.pdf'
SECRETS = ('aaaa-secret', 'bbbb-secret', 'uid-1')


def iso(**delta):
    return (NOW + timedelta(**delta)).isoformat()


def application(app_id, status, bike_id=12, **over):
    row = {
        'application_id': app_id, 'status': status, 'customer_id': 1, 'customer_name': 'Asha Ramdin',
        'bike_id': bike_id, 'bike_description': 'Yamaha MT-07 2026 Blue', 'bike_price': 485000,
        'submitted_at': '2026-12-20T21:30:00+00:00', 'decide_by': '2026-12-23T21:30:00+00:00',
        'reviewed_at': None, 'pay_by': None, 'rejection_reason': None, 'order_id': None,
        'proof_of_address_path': PATH_A, 'bank_statement_path': PATH_B,
    }
    row.update(over)
    return row


def raising(code):
    def handler(db, params):
        raise Exception("{'code': 'P0001', 'message': '%s'}" % code)
    return handler


def flat(body):
    return re.sub(r'\s+', ' ', re.sub(r'<[^>]+>', ' ', body))


class AppBase(Base):
    tables = staticmethod(base_tables)

    def setUp(self):
        super().setUp()
        self.staff = True
        self.apps = [
            application(5, 'Pending'),
            application(4, 'Approved', bike_id=13, customer_name='Ben Li', reviewed_at='2026-12-21T06:00:00+00:00',
                        pay_by='2026-12-23T06:00:00+00:00'),
            application(3, 'Paid', bike_id=10, order_id=77, reviewed_at='2026-12-11T06:00:00+00:00',
                        pay_by='2026-12-13T06:00:00+00:00'),
            application(2, 'Rejected', bike_id=11, rejection_reason='The bank statement is not readable'),
            application(1, 'Expired', bike_id=12),
        ]
        self.db.rpc_handlers.update({
            'list_reservation_applications': self.rpc_list,
            'approve_reservation_application': self.rpc_approve,
            'reject_reservation_application': self.rpc_reject,
        })
        self.db.storage_objects.update({PATH_A, PATH_B})

    # The same checks, in the same order, as the live functions.
    def check(self):
        if not self.staff:
            raise Exception('NOT_STAFF')

    def rpc_list(self, db, params):
        self.check()
        return [dict(a) for a in self.apps]

    def pending(self, app_id):
        row = next((a for a in self.apps if a['application_id'] == app_id), None)
        if row is None:
            raise Exception('APPLICATION_NOT_FOUND')
        if row['status'] == 'Expired':
            raise Exception('APPLICATION_EXPIRED')
        if row['status'] != 'Pending':
            raise Exception('NOT_PENDING')
        return row

    def rpc_approve(self, db, params):
        self.check()
        self.pending(params['p_application_id']).update(status='Approved', pay_by='2026-12-26T21:30:00+00:00')
        return '2026-12-26T21:30:00+00:00'

    def rpc_reject(self, db, params):
        self.check()
        if not 5 <= len((params['p_reason'] or '').strip()) <= 255:
            raise Exception('INVALID_REASON')
        self.pending(params['p_application_id']).update(status='Rejected', rejection_reason=params['p_reason'])
        return True

    def calls(self, name):
        return [p for n, p in self.db.rpc_calls if n == name]

    def status(self, app_id):
        return next(a['status'] for a in self.apps if a['application_id'] == app_id)

    def approve(self, app_id):
        return self.post(url('reservation_application.approve', application_id=app_id))

    def reject(self, app_id, reason=None):
        return self.post(url('reservation_application.reject', application_id=app_id),
                         {} if reason is None else {'reason': reason})

    def page(self, endpoint, **args):
        r, body = self.get(url(endpoint, **args))
        self.assertEqual(r.status_code, 200)
        return body


class ListPage(AppBase):
    def rows_shown(self, **args):
        body = self.page('reservation_application.index', **args)
        return [int(i) for i in re.findall(r'/reservation-applications/view/(\d+)" class="fw-semibold"', body)]

    def test_pending_by_default_and_every_filter(self):
        self.assertEqual(self.rows_shown(), [5])
        self.assertEqual(self.rows_shown(status='nonsense'), [5])
        for status, ids in (('Approved', [4]), ('Paid', [3]), ('Rejected', [2]), ('Expired', [1]),
                            ('all', [5, 4, 3, 2, 1])):
            self.assertEqual(self.rows_shown(status=status), ids, status)

    def test_row_shows_customer_bike_price_and_mauritius_deadline(self):
        text = flat(self.page('reservation_application.index'))
        self.assertIn('Asha Ramdin', text)
        self.assertIn('Yamaha MT-07 2026 Blue', text)
        self.assertIn('Rs. 485,000.00', text)
        self.assertIn('2026-12-21 01:30', text)                # submitted 21:30 UTC
        self.assertIn('Decide by 2026-12-24 01:30', text)
        self.assertIn('Pay by 2026-12-23 10:00', flat(self.page('reservation_application.index', status='Approved')))
        self.assertNotIn('Decide by', flat(self.page('reservation_application.index', status='Paid')))

    def test_search(self):
        self.assertEqual(self.rows_shown(status='all', q='ben'), [4])
        self.assertEqual(self.rows_shown(status='all', q='#3'), [3])
        self.assertEqual(self.rows_shown(status='all', q='mt-07'), [5, 4, 3, 2, 1])
        self.assertEqual(self.rows_shown(status='all', q='zzz'), [])

    def test_load_failure_is_not_shown_as_an_error_text(self):
        self.db.rpc_handlers['list_reservation_applications'] = raising('internal detail ' + PATH_A)
        body = self.page('reservation_application.index')
        self.assertIn('Could not load the reservation applications', body)
        self.assertNotIn('internal detail', body)

    def test_sidebar_entry(self):
        body = self.page('reservation_application.index')
        self.assertRegex(body, r'href="/reservation-applications/"\s+class="nav-link active"\s+aria-current="page"')


class ViewPage(AppBase):
    def test_pending_has_the_actions_and_both_documents(self):
        body = self.page('reservation_application.view', application_id=5)
        self.assertIn('id="approveModal"', body)
        self.assertIn('id="rejectModal"', body)
        self.assertIn('/reservation-applications/5/document/proof-of-address"', body)
        self.assertIn('/reservation-applications/5/document/bank-statement"', body)
        self.assertIn('2026-12-24 01:30', body)
        self.assertIn('minlength="5" maxlength="255"', body)

    def test_decided_applications_have_no_actions(self):
        for app_id, text in ((4, '2026-12-23 10:00'), (3, '/online-orders/view/77'),
                             (2, 'The bank statement is not readable'), (1, 'Nobody decided')):
            body = self.page('reservation_application.view', application_id=app_id)
            self.assertNotIn('approveModal', body)
            self.assertNotIn('rejectModal', body)
            self.assertIn(text, body)

    def test_expired_after_approval_says_the_deposit_was_not_paid(self):
        self.apps[0].update(status='Expired', reviewed_at=iso(hours=-60), pay_by=iso(hours=-12))
        self.assertIn('The deposit was not paid', flat(self.page('reservation_application.view', application_id=5)))

    def test_no_storage_path_or_link_on_any_page(self):
        pages = [self.page('reservation_application.index', status='all')]
        pages += [self.page('reservation_application.view', application_id=i) for i in range(1, 6)]
        for body in pages:
            for secret in SECRETS + ('storage.example',):
                self.assertNotIn(secret, body)
        self.assertEqual(self.db.storage_calls, [])

    def test_unknown_application(self):
        r, body = self.get(url('reservation_application.view', application_id=99), follow_redirects=True)
        self.assertIn('Application 99 was not found', body)


class Approve(AppBase):
    def test_approve_shows_the_deposit_deadline(self):
        r, _, flashes = self.approve(5)
        self.assertEqual(r.location, url('reservation_application.view', application_id=5))
        self.assertEqual(self.calls('approve_reservation_application'), [{'p_application_id': 5}])
        self.assertIn('2026-12-27 01:30', flashes[0])
        self.assertIn('not emailed', flashes[0])
        self.assertEqual(self.status(5), 'Approved')

    def test_already_decided_or_expired(self):
        for app_id, text in ((4, 'already been reviewed'), (3, 'already been reviewed'),
                             (2, 'already been reviewed'), (1, 'expired'), (99, 'not found')):
            before = [dict(a) for a in self.apps]
            _, _, flashes = self.approve(app_id)
            self.assertEqual(len(flashes), 1)
            self.assertIn(text, flashes[0])
            self.assertEqual(self.apps, before)

    def test_bike_no_longer_available(self):
        self.db.rpc_handlers['approve_reservation_application'] = raising('BIKE_UNAVAILABLE')
        _, _, flashes = self.approve(5)
        self.assertIn('no longer available', flashes[0])
        self.assertIn('Reject', flashes[0])

    def test_get_does_not_approve(self):
        self.assertEqual(self.client.get(url('reservation_application.approve', application_id=5)).status_code, 405)
        self.assertEqual(self.client.get(url('reservation_application.reject', application_id=5)).status_code, 405)


class Reject(AppBase):
    def test_missing_short_or_long_reason_never_reaches_the_database(self):
        for reason in (None, '', '    ', 'no', '  abcd  ', 'x' * 256):
            _, _, flashes = self.reject(5, reason)
            self.assertEqual(flashes, ['Enter a reason of 5 to 255 characters.'], reason)
        self.assertEqual(self.calls('reject_reservation_application'), [])
        self.assertEqual(self.status(5), 'Pending')

    def test_reject_with_a_reason(self):
        for reason in ('abcde', 'x' * 255):
            self.apps[0]['status'] = 'Pending'
            _, _, flashes = self.reject(5, f'  {reason} ')
            self.assertEqual(self.calls('reject_reservation_application')[-1],
                             {'p_application_id': 5, 'p_reason': reason})
            self.assertIn('rejected', flashes[0])
            self.assertIn('no longer held for this customer', flashes[0])
            self.assertNotIn('for sale', flashes[0])          # it may have been sold meanwhile
        self.assertEqual(self.status(5), 'Rejected')

    def test_already_decided_or_expired(self):
        for app_id, text in ((4, 'already been reviewed'), (2, 'already been reviewed'), (1, 'expired'),
                             (99, 'not found')):
            before = [dict(a) for a in self.apps]
            _, _, flashes = self.reject(app_id, 'A good reason')
            self.assertIn(text, flashes[0])
            self.assertEqual(self.apps, before)

    def test_database_refuses_the_reason(self):
        self.db.rpc_handlers['reject_reservation_application'] = raising('INVALID_REASON')
        self.assertEqual(self.reject(5, 'A good reason')[2], ['Enter a reason of 5 to 255 characters.'])


class Documents(AppBase):
    def open(self, kind, app_id=5):
        return self.client.get(url('reservation_application.document', application_id=app_id, kind=kind))

    def test_each_document_opens_through_a_fresh_short_link(self):
        for kind, path in (('proof-of-address', PATH_A), ('bank-statement', PATH_B)):
            r = self.open(kind)
            self.assertEqual(r.status_code, 302)
            self.assertTrue(r.location.startswith('https://storage.example/signed/reservation-documents/'))
            op, bucket, signed, seconds = self.db.storage_calls[-1]
            self.assertEqual((op, bucket, signed), ('create_signed_url', 'reservation-documents', path))
            self.assertLessEqual(seconds, 60)
            self.assertEqual(r.headers['Cache-Control'], 'no-store')
            self.assertEqual(r.headers['Referrer-Policy'], 'no-referrer')
        self.assertNotEqual(self.open('bank-statement').location, self.open('bank-statement').location)

    def test_missing_file_unknown_kind_and_unknown_application(self):
        self.db.storage_fail = True
        r = self.open('bank-statement')
        self.assertEqual(r.location, url('reservation_application.view', application_id=5))
        self.assertIn('could not be opened', self.get(r.location)[1])
        self.db.storage_fail = False
        self.assertEqual(self.open('passport').status_code, 404)
        self.assertEqual(self.open('bank-statement', 99).location, url('reservation_application.index'))

    def test_path_and_link_are_never_logged(self):
        records = []

        class Keep(logging.Handler):
            def emit(self, record):
                records.append(record.getMessage())
        handler, root = Keep(level=0), logging.getLogger()
        level = root.level
        root.addHandler(handler)
        root.setLevel(0)
        try:
            self.open('bank-statement')
            self.db.storage_fail = True
            self.open('bank-statement')
            self.approve(5)
        finally:
            root.removeHandler(handler)
            root.setLevel(level)
        for secret in SECRETS + ('storage.example',):
            self.assertNotIn(secret, '\n'.join(records))

    def test_http_client_requests_are_not_logged(self):
        """httpx logs every URL at INFO, and the URL that signs a document holds its path."""
        self.assertGreater(logging.getLogger('httpx').getEffectiveLevel(), logging.INFO)


class NotStaff(AppBase):
    def test_signed_out_goes_to_the_login_page(self):
        with self.client.session_transaction() as s:
            s.clear()
        for path in (url('reservation_application.index'), url('reservation_application.view', application_id=5),
                     url('reservation_application.document', application_id=5, kind='bank-statement')):
            self.assertEqual(self.client.get(path).location, url('auth.login'))
        for path in (url('reservation_application.approve', application_id=5),
                     url('reservation_application.reject', application_id=5)):
            self.assertEqual(self.client.post(path, data={'reason': 'A good reason'}).location, url('auth.login'))
        self.assertEqual((self.db.rpc_calls, self.db.storage_calls), ([], []))

    def test_signed_in_but_not_staff_sees_and_opens_nothing(self):
        self.staff = False
        body = self.page('reservation_application.index', status='all')
        self.assertIn('Only staff members', body)
        self.assertNotIn('Asha Ramdin', body)
        _, body = self.get(url('reservation_application.view', application_id=5), follow_redirects=True)
        self.assertNotIn('Asha Ramdin', body)
        r = self.client.get(url('reservation_application.document', application_id=5, kind='bank-statement'))
        self.assertEqual(r.location, url('reservation_application.index'))
        self.assertEqual(self.db.storage_calls, [])
        for _, _, flashes in (self.approve(5), self.reject(5, 'A good reason')):
            self.assertIn('Only staff members', flashes[-1])
        self.assertEqual(self.status(5), 'Pending')


class DashboardCount(AppBase):
    def tile(self):
        body = self.page('dashboard.index')
        start = body.index('href="/reservation-applications/"', body.index('Customers & Sales'))
        return flat(body[start:start + 1500])

    def seed(self):
        self.db.tables['Reservation_Application'] = [
            {'ApplicationID': 1, 'Status': 'Pending', 'DecideBy': iso(hours=5)},
            {'ApplicationID': 2, 'Status': 'Pending', 'DecideBy': iso(days=2)},
            {'ApplicationID': 3, 'Status': 'Pending', 'DecideBy': iso(hours=-1)},     # expired, stored as Pending
            {'ApplicationID': 4, 'Status': 'Approved', 'DecideBy': iso(days=2)},
        ]

    def test_pending_count_leaves_out_expired_and_decided(self):
        self.seed()
        tile = self.tile()
        self.assertIn('4 records', tile)
        self.assertIn('2 pending', tile)

    def test_shown_with_the_live_counts_function_too(self):
        self.seed()
        self.db.rpc_handlers['dashboard_counts'] = lambda db, p: {k: 1 for k in dash.COUNT_KEYS}
        self.assertIn('2 pending', self.tile())

    def test_zero_has_no_pill_and_a_failure_shows_a_dash(self):
        self.assertNotIn('pending', self.tile())
        self.db.fail_tables.add('Reservation_Application')
        tile = self.tile()
        self.assertIn('unavailable', tile)
        self.assertNotIn('0 records', tile)


class MotorbikeStatus(AppBase):
    """New Motorbikes, Edit: a held motorbike cannot be set to Sold by hand."""
    def edit(self, nb_id=12, **over):
        data = {'Model_Model_No': '1', 'Color_Color': 'Black', 'Year': '2026', 'VIN': 'VIN-12', 'Price': '1200',
                'Status': 'Sold', 'Warranty_Months': '12', 'EngineCC': '700', 'FuelType': 'Petrol',
                'Transmission': 'Manual', 'FuelTankCapacity': '14'}
        data.update(over)
        return self.post(url('new_motorbike.edit', nb_id=nb_id), data)

    def bike(self, nb_id=12):
        return dict(self.rows('New_MotorBike', NB_ID=nb_id)[0])

    def test_held_bike_cannot_be_set_to_sold(self):
        for status in ('Pending', 'Approved'):
            self.apps[:] = [application(5, status, bike_id=12)]
            before = self.bike()
            r, body, _ = self.edit(Price='999')
            self.assertEqual(r.status_code, 200, status)
            self.assertIn('held for reservation application 5', body)
            self.assertEqual(self.bike(), before, 'nothing may be saved')

    def test_bike_without_an_open_application_can_be_set_to_sold(self):
        for apps in ([], [application(5, 'Rejected')], [application(5, 'Expired')], [application(5, 'Pending', bike_id=99)]):
            self.apps[:] = apps
            self.db.tables['New_MotorBike'][2]['Status'] = 'Available'
            r, _, _ = self.edit()
            self.assertEqual(r.status_code, 302)
            self.assertEqual(self.bike()['Status'], 'Sold')

    def test_other_details_of_a_held_bike_can_still_be_edited(self):
        self.apps[:] = [application(5, 'Pending', bike_id=12)]
        r, _, _ = self.edit(Status='Available', Price='1300')
        self.assertEqual(r.status_code, 302)
        self.assertEqual((self.bike()['Status'], float(self.bike()['Price'])), ('Available', 1300.0))

    def test_unreadable_applications_refuse_only_the_change_to_sold(self):
        self.db.rpc_handlers['list_reservation_applications'] = raising('boom')
        before = self.bike()
        r, body, _ = self.edit()
        self.assertEqual(r.status_code, 200)
        self.assertIn('Could not check whether this motorbike is held', body)
        self.assertNotIn('boom', body)
        self.assertEqual(self.bike(), before)
        self.assertEqual(self.edit(Status='Available', Price='1300')[0].status_code, 302)
        self.assertEqual(self.edit(10, VIN='VIN-SHINE-10', Price='1100')[0].status_code, 302)     # already Sold
        self.assertEqual(float(self.bike(10)['Price']), 1100.0)


class SaleForm(AppBase):
    """Bike 12 is Available in the inventory; application 5 (Pending) holds it."""
    def sale(self, **over):
        data = {'SaleType': 'Motorcycle', 'Customer_CustomerID': '1', 'New_MotorBike_NB_ID': '12',
                'Employee_EmployeeID': '1', 'SaleDate': TODAY, 'TotalAmount': '1200'}
        data.update(over)
        return data

    def hold(self, status):
        self.apps[:] = [application(5, status, bike_id=12)]

    def test_held_bike_is_not_offered(self):
        for status, offered in (('Pending', False), ('Approved', False), ('Rejected', True), ('Expired', True)):
            self.hold(status)
            body = self.page('sale.create')
            self.assertEqual('VIN VIN-12' in body, offered, status)

    def test_held_bike_posted_directly_is_refused(self):
        for status in ('Pending', 'Approved'):
            self.hold(status)
            sales = len(self.db.tables['Sale'])
            r, body, _ = self.post(url('sale.create'), self.sale())
            self.assertEqual(r.status_code, 200)
            self.assertIn('held for reservation application 5', body)
            self.assertEqual(len(self.db.tables['Sale']), sales)
            self.assertEqual(self.rows('New_MotorBike', NB_ID=12)[0]['Status'], 'Available')

    def test_a_bike_whose_application_ended_can_be_sold(self):
        self.hold('Expired')
        r, _, _ = self.post(url('sale.create'), self.sale())
        self.assertEqual(r.status_code, 302)
        self.assertEqual(self.rows('New_MotorBike', NB_ID=12)[0]['Status'], 'Sold')

    def test_edit_cannot_move_a_sale_to_a_held_bike(self):
        self.hold('Pending')
        path = url('sale.edit', sale_id=1)
        self.assertNotIn('VIN VIN-12', self.get(path)[1])
        before = dict(self.rows('Sale', SaleID=1)[0])
        r, body, _ = self.post(path, self.sale())
        self.assertIn('held for reservation application 5', body)
        self.assertEqual(self.rows('Sale', SaleID=1)[0], before)

    def test_unreadable_applications_refuse_the_save(self):
        self.db.rpc_handlers['list_reservation_applications'] = raising('boom')
        self.assertIn('Could not check which motorbikes are held', self.page('sale.create'))
        sales = len(self.db.tables['Sale'])
        r, body, _ = self.post(url('sale.create'), self.sale())
        self.assertIn('Nothing was saved; please try again.', body)
        self.assertEqual(len(self.db.tables['Sale']), sales)


ORDER = 77


def reservation_tables():
    t = base_tables()
    t['Online_Order'] = [{
        'OrderID': ORDER, 'OrderDate': '2026-12-20', 'Customer_CustomerID': 1, 'Status': 'Paid',
        'FulfilmentMethod': 'Pickup', 'OrderType': 'Reservation', 'TotalAmount': 100, 'New_MotorBike_NB_ID': 10,
        'Sale_SaleID': 50, 'BikeDescription': 'Yamaha MT-07 2026 Blue', 'BikePrice': 1000,
        'ReservedUntil': '2099-01-01', 'PaidAt': '2026-12-20T10:00:00+00:00', 'StripePaymentIntentID': 'pi_dep',
        'DeliveryStreet': None, 'DeliveryTown': None, 'DeliveryPostCode': None, 'DeliveryPhone': None,
    }]
    t['Sale'] = [{'SaleID': 50, 'Customer_CustomerID': 1, 'New_MotorBike_NB_ID': 10, 'SaleDate': '2026-12-20',
                  'TotalAmount': 1000, 'SaleType': 'Motorcycle', 'Employee_EmployeeID': None}]
    t['Payment'] = [pay(1, 100, 'pi_dep', 'Deposit'), pay(2, 300, 'pi_bal1', 'Instalment')]
    return t


def pay(pid, amount, intent, kind='Instalment'):
    return {'PaymentID': pid, 'Sale_SaleID': 50, 'Appointment_AppointmentID': None, 'Online_Order_OrderID': None,
            'StripePaymentIntentID': intent, 'PaymentDate': '2026-12-21', 'AmountPaid': amount,
            'PaymentMethod': 'Online' if intent else 'Cash', 'PaymentType': kind}


class ReservationBase(Base):
    tables = staticmethod(reservation_tables)

    def setUp(self):
        super().setUp()
        self.refunded = 0
        self.db.rpc_handlers.update({'cancel_bike_reservation': self.rpc_cancel, 'reservation_refunds': self.rpc_refunds})

    def rpc_cancel(self, db, params):
        order = db.tables['Online_Order'][0]
        if order['Status'] != 'Paid':
            raise Exception('NOT_CANCELLABLE')
        on_sale = [p for p in db.tables['Payment'] if p['Sale_SaleID'] == order['Sale_SaleID']]
        if any(p['StripePaymentIntentID'] is None for p in on_sale):
            raise Exception('SALE_HAS_PAYMENTS')
        for p in on_sale:
            if p['StripePaymentIntentID'] == order['StripePaymentIntentID']:
                db.tables['Payment'].remove(p)
            else:
                p.update(Sale_SaleID=None, Online_Order_OrderID=order['OrderID'])
        order.update(Status='Cancelled', Sale_SaleID=None)
        db.tables['Sale'] = []
        return True

    def rpc_refunds(self, db, params):
        order = next(o for o in db.tables['Online_Order'] if o['OrderID'] == params['p_order_id'])
        if not order['StripePaymentIntentID']:
            return []
        rows = [{'payment_intent': order['StripePaymentIntentID'], 'kind': 'Deposit',
                 'amount': order['TotalAmount'], 'refunded': self.refunded}]
        for p in db.tables['Payment']:
            linked = p['Sale_SaleID'] == order['Sale_SaleID'] if p['Sale_SaleID'] else \
                p['Online_Order_OrderID'] == order['OrderID']
            if linked and p['StripePaymentIntentID'] and p['StripePaymentIntentID'] != order['StripePaymentIntentID']:
                rows.append({'payment_intent': p['StripePaymentIntentID'], 'kind': 'Balance',
                             'amount': p['AmountPaid'], 'refunded': None})
        return rows

    @property
    def order(self):
        return self.db.tables['Online_Order'][0]

    def view(self):
        r, body = self.get(url('online_order.view', order_id=ORDER))
        self.assertEqual(r.status_code, 200)
        return body

    def cancel(self):
        return self.post(url('online_order.cancel', order_id=ORDER), {'expected_status': 'Paid'})

    def complete(self):
        return self.post(url('online_order.change_status', order_id=ORDER),
                         {'new_status': 'Completed', 'expected_status': 'Paid'})

    def settle(self):
        self.db.tables['Payment'].append(pay(3, 600, 'pi_bal2'))

    def deliver(self):
        self.order.update(FulfilmentMethod='Delivery', DeliveryStreet='12 Royal Road', DeliveryTown='Curepipe',
                          DeliveryPostCode='74504', DeliveryPhone='5555 0000')


class CancelReservation(ReservationBase):
    def refund_rows(self, body):
        return re.findall(r'<li class="oo-refund-row">\s*(.*?)\s*</li>', re.sub(r'\s+', ' ', body))

    def test_every_payment_is_listed_before_and_after_cancelling(self):
        self.settle()
        before = self.refund_rows(self.view())
        r, _, flashes = self.cancel()
        self.assertIn('Refund every online payment listed', flashes[0])
        body = self.view()
        after = self.refund_rows(body)
        for rows in (before, after):
            self.assertEqual(len(rows), 3)
            for row, (intent, amount, kind) in zip(rows, (('pi_dep', '100.00', 'Deposit'), ('pi_bal1', '300.00', 'Balance'),
                                                          ('pi_bal2', '600.00', 'Balance'))):
                for text in (intent, f'Rs. {amount}', kind):
                    self.assertIn(text, row)
        self.assertIn('Rs. 1,000.00', flat(body))
        self.assertEqual(self.order['Status'], 'Cancelled')

    def test_refund_state_of_each_payment(self):
        self.cancel()
        self.assertIn('Not refunded yet', self.refund_rows(self.view())[0])
        self.refunded = 40
        self.assertIn('Rs. 40.00 refunded so far', self.refund_rows(self.view())[0])
        self.refunded = 100
        rows = self.refund_rows(self.view())
        self.assertIn('Refunded', rows[0])
        self.assertNotIn('Not refunded', rows[0])
        self.assertIn('Check in Stripe', rows[1])               # the database does not follow balance refunds

    def test_nothing_left_once_the_only_payment_is_refunded(self):
        self.db.tables['Payment'] = [pay(1, 100, 'pi_dep', 'Deposit')]
        self.cancel()
        self.assertIn('Refund each payment', self.view())
        self.refunded = 100
        body = self.view()
        self.assertNotIn('Refund each payment', body)
        self.assertIn('has been refunded', body)

    def test_warning_mentions_every_online_payment(self):
        self.assertIn('Refund every online payment below in the Stripe Dashboard', self.view())
        self.assertNotIn('online deposit record', self.view())

    def test_counter_payment_gives_a_clear_message(self):
        self.db.tables['Payment'].append(pay(3, 50, None))
        self.assertIn('cash or card payment', self.view())       # said before the button is pressed
        _, _, flashes = self.cancel()
        self.assertIn('taken at the dealership', flashes[0])
        self.assertIn('Payments page', flashes[0])
        self.assertIn('Nothing was cancelled', flashes[0])
        self.assertEqual(self.order['Status'], 'Paid')
        self.assertEqual(len(self.db.tables['Payment']), 3)

    def test_unreadable_refund_list_is_said_and_keeps_the_deposit(self):
        self.cancel()
        self.db.rpc_handlers['reservation_refunds'] = raising('boom')
        body = self.view()
        self.assertIn('could not be loaded', body)
        self.assertIn('pi_dep', body)

    def test_unpaid_cancelled_reservation_has_nothing_to_refund(self):
        self.order.update(Status='Cancelled', PaidAt=None, StripePaymentIntentID=None, Sale_SaleID=None)
        body = self.view()
        self.assertEqual(self.refund_rows(body), [])
        self.assertNotIn('Refund each payment', body)
        self.assertEqual(self.db.rpc_calls, [])


    def test_unpaid_reservation_says_where_a_balance_is_recorded(self):
        self.order.update(Status='Pending Payment', PaidAt=None, StripePaymentIntentID=None, Sale_SaleID=None)
        body = flat(self.view())
        self.assertIn('open the Sale and choose Record payment', body)
        self.assertNotIn('through the Payments page', body)


class Handover(ReservationBase):
    def test_pickup(self):
        body = flat(self.view())
        self.assertIn('Store pickup', body)
        self.assertIn('once the balance is paid', body)
        self.assertNotIn('Delivery Address', body)

    def test_delivery_shows_the_address_and_phone(self):
        self.settle()
        self.deliver()
        body = flat(self.view())
        self.assertIn('Home delivery', body)
        self.assertIn('12 Royal Road, Curepipe, 74504', body)
        self.assertIn('5555 0000', body)
        self.assertNotIn('Collect from the dealership', body)
        self.assertIn('Mark Delivered', body)
        self.assertNotIn('Mark Collected', body)

    def test_completion_refused_while_a_balance_remains(self):
        for deliver in (False, True):
            if deliver:
                self.deliver()
            self.assertNotIn('completeReservationModal', self.view())
            _, _, flashes = self.complete()
            self.assertIn('balance', flashes[0].lower())
            self.assertEqual(self.order['Status'], 'Paid')

    def test_completed_pickup_and_completed_delivery(self):
        self.settle()
        self.assertIn('Mark Collected', self.view())
        self.assertIn('collected', self.complete()[2][0])
        self.assertIn('oo-status-completed">Completed<', self.view())
        self.order['Status'] = 'Paid'
        self.deliver()
        self.assertIn('delivered', self.complete()[2][0])
        self.assertIn('oo-status-completed">Delivered<', self.view())
        self.assertIn('>Delivered<', self.get(url('online_order.index'))[1])
        self.assertEqual(self.order['Status'], 'Completed')

    def test_wording_covers_both_ways(self):
        body = flat(self.view())
        self.assertIn('collected at the dealership or delivered', body)
        _, _, flashes = self.post(url('online_order.change_status', order_id=ORDER),
                                  {'new_status': 'Processing', 'expected_status': 'Paid'})
        self.assertIn('collected or delivered', flashes[0])


FK_BIKE = ('update or delete on table "New_MotorBike" violates foreign key constraint '
           '"Reservation_Application_Bike_FK" on table "Reservation_Application"')
FK_ORDER = ('update or delete on table "New_MotorBike" violates foreign key constraint '
            '"Online_Order_New_MotorBike_FK" on table "Online_Order"')
FK_SALE = ('update or delete on table "New_MotorBike" violates foreign key constraint "Sale_Bike_FK" on table "Sale"')


class Deletes(Base):
    tables = staticmethod(base_tables)

    def test_motorbike_with_an_application(self):
        self.db.raise_on[('New_MotorBike', 'delete')] = Exception(FK_BIKE)
        _, _, flashes = self.post(url('new_motorbike.delete', nb_id=12))
        self.assertIn('reservation application', flashes[0])
        self.assertNotIn('violates', flashes[0])
        self.assertNotIn('purchase order', flashes[0])

    def test_motorbike_with_an_application_and_an_order(self):
        """The database names only the first record that blocks: often the order, not the application."""
        self.db.tables['Reservation_Application'] = [{'ApplicationID': 5, 'New_MotorBike_NB_ID': 12}]
        self.db.raise_on[('New_MotorBike', 'delete')] = Exception(FK_ORDER)
        _, _, flashes = self.post(url('new_motorbike.delete', nb_id=12))
        self.assertIn('reservation application', flashes[0])
        self.db.fail_tables.add('Reservation_Application')       # the lookup itself fails: still a clear message
        _, _, flashes = self.post(url('new_motorbike.delete', nb_id=12))
        self.assertIn('online order', flashes[0])
        self.assertNotIn('violates', flashes[0])

    def test_motorbike_with_a_sale_keeps_its_message(self):
        self.db.raise_on[('New_MotorBike', 'delete')] = Exception(FK_SALE)
        _, _, flashes = self.post(url('new_motorbike.delete', nb_id=12))
        self.assertIn('sale, purchase order or online order record', flashes[0])
        self.assertNotIn('reservation application', flashes[0])

    def customer(self):
        self.db.tables['Customer'].append({'CustomerID': 90, 'FirstName': 'Asha', 'LastName': 'Ramdin',
                                           'Email': 'a@x.mu', 'AuthUserID': None})
        self.db.tables['Customer_bike'] = [{'BikeID': 901, 'Customer_CustomerID': 90}]

    def test_customer_with_an_application_keeps_everything(self):
        self.customer()
        self.db.tables['Reservation_Application'] = [{'ApplicationID': 5, 'Customer_CustomerID': 90, 'Status': 'Expired'}]
        _, _, flashes = self.post(url('customer.delete', customer_id=90))
        self.assertIn('1 reservation application', flashes[0])
        self.assertIn('Nothing was deleted', flashes[0])
        self.assertEqual(len(self.rows('Customer', CustomerID=90)), 1)
        self.assertEqual(self.db.tables['Customer_bike'], [{'BikeID': 901, 'Customer_CustomerID': 90}])

    def test_delete_question_names_applications(self):
        self.assertIn('online orders or reservation applications is not deleted', self.get(url('customer.index'))[1])

    def test_customer_without_an_application_is_deleted(self):
        self.customer()
        self.post(url('customer.delete', customer_id=90))
        self.assertEqual(self.rows('Customer', CustomerID=90), [])


class AppointmentPencil(Base):
    @staticmethod
    def tables():
        from test_smoke import tables
        t = tables()
        t['Payment'] = [
            {'PaymentID': 31, 'Appointment_AppointmentID': 1, 'AmountPaid': 100, 'PaymentMethod': 'Cash',
             'PaymentType': 'Deposit', 'StripePaymentIntentID': None},
            {'PaymentID': 32, 'Appointment_AppointmentID': 1, 'AmountPaid': 100, 'PaymentMethod': 'Online',
             'PaymentType': 'Instalment', 'StripePaymentIntentID': 'pi_x'},
        ]
        return t

    def test_only_counter_payments_can_be_edited(self):
        _, body = self.get(url('appointment.view', appt_id=1))
        self.assertIn(url('payment.edit', payment_id=31), body)
        self.assertNotIn(url('payment.edit', payment_id=32), body)
        self.assertIn('Locked: online payment', body)


class Source(unittest.TestCase):
    def test_no_dash_characters_in_the_new_files(self):
        files = ['tests/test_reservation_applications.py', 'tests/reservation_applications_mutate.py',
                 'app/modules/online_order/refunds.py']
        for folder in ('app/modules/reservation_application', 'app/templates/modules/reservation_application'):
            files += [f'{folder}/{n}' for n in os.listdir(os.path.join(REPO, folder)) if n.endswith(('.py', '.html'))]
        for name in files:
            with open(os.path.join(REPO, name), encoding='utf-8') as f:
                text = f.read()
            self.assertNotIn(chr(0x2013), text, name)
            self.assertNotIn(chr(0x2014), text, name)


if __name__ == '__main__':
    unittest.main(verbosity=1)
