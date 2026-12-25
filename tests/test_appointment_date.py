"""
Appointment dates in the Admin Panel (Task 74), Mauritius time (UTC+4): a new appointment must be
tomorrow or later and not a Sunday, as in the shop. An edit keeps an unchanged date, also a past one or
a Sunday; a changed date follows the rule. The Confirm panel is the edit form of a Pending booking and follows the same rule.
The clock is frozen. Fake Supabase + Flask.

Run from the repo root:  venv/Scripts/python -W ignore tests/test_appointment_date.py
"""
import re
import unittest

from harness import APP, Base, url  # noqa: F401
from test_appt_create_status import tables
from test_sale_date_locked import at, frozen_clock

PAST = '2026-11-20'
YESTERDAY, TODAY, TOMORROW, LATER = '2026-12-17', '2026-12-18', '2026-12-19', '2027-01-15'
PAST_SUNDAY, SUNDAY, MONDAY = '2026-12-13', '2026-12-20', '2026-12-21'      # the frozen today is a Friday
REFUSED = 'Appointment Date must be tomorrow or later (from Sat 19 Dec 2026).'
CLOSED = 'The workshop is closed on Sundays. Please choose another day.'       # the text of the shop


class DateBase(Base):
    tables = staticmethod(tables)
    NOW = at('2026-12-18 10:00:00')        # 14:00 in Mauritius

    def setUp(self):
        super().setUp()
        self.freeze(self.NOW)

    def freeze(self, instant):
        patcher = frozen_clock(instant)
        patcher.start()
        self.addCleanup(patcher.stop)

    def make(self, day, status='Confirmed', employee=2):
        self.db.tables['Appointment'].append({
            'AppointmentID': 1, 'Customer_bike_BikeID': 5, 'Employee_EmployeeID': employee,
            'Appointment_Date': day, 'Appointment_time': '10:00:00', 'AppointmentType': 'Service',
            'Status': status})

    def row(self):
        return self.rows('Appointment', AppointmentID=1)[0]

    def create(self, day):
        return self.post(url('appointment.create'), {
            'Customer_bike_BikeID': '5', 'Employee_EmployeeID': '2', 'Appointment_Date': day,
            'Appointment_time': '10:00', 'AppointmentType': 'Service', 'Status': 'Pending'})

    def edit(self, day, status='Confirmed', **over):
        data = {'Employee_EmployeeID': '2', 'Appointment_Date': day, 'Appointment_time': '10:00',
                'AppointmentType': 'Service', 'Status': status}
        return self.post(url('appointment.edit', appt_id=1), dict(data, **over))

    def confirm(self, day):
        return self.post(url('appointment.confirm', appt_id=1), {
            'Employee_EmployeeID': '2', 'Appointment_Date': day, 'Appointment_time': '10:00',
            'AppointmentType': 'Service'})

    def date_input(self, page):
        match = re.search(r'<input[^>]*id="Appointment_Date"[^>]*>', page)
        self.assertIsNotNone(match, 'Appointment Date field missing')
        return match.group(0)

    def assert_refused(self, response, page, day, message=REFUSED):
        self.assertEqual(response.status_code, 200)
        self.assertIn(message, page)
        self.assertIn(f'value="{day}"', self.date_input(page))          # what was typed is kept
        self.assertEqual(self.db.updates, [])


class Create(DateBase):
    def test_yesterday_and_today_refused(self):
        for day in (PAST, YESTERDAY, TODAY):
            with self.subTest(day=day):
                r, page, _ = self.create(day)
                self.assert_refused(r, page, day)
                self.assertEqual(self.db.tables['Appointment'], [])

    def test_tomorrow_and_later_accepted(self):
        for day in (TOMORROW, LATER):
            with self.subTest(day=day):
                self.db.tables['Appointment'].clear()
                r, _, flashes = self.create(day)
                self.assertEqual(r.status_code, 302)
                self.assertEqual(flashes, ['Appointment was created successfully.'])
                self.assertEqual(self.db.tables['Appointment'][0]['Appointment_Date'], day)

    def test_empty_and_invalid_dates_keep_their_messages(self):
        for day, message in (('', 'Appointment Date is required.'),
                             ('2026-02-30', 'Appointment Date must be a valid date.')):
            r, page, _ = self.create(day)
            self.assertEqual(r.status_code, 200)
            self.assertIn(message, page)
        self.assertEqual(self.db.tables['Appointment'], [])

    def test_the_day_is_the_one_in_mauritius(self):
        self.freeze(at('2026-12-18 20:30:00'))         # already 00:30 on the 19th in Mauritius
        _, page = self.get(url('appointment.create'))
        self.assertIn(f'min="{MONDAY}"', self.date_input(page))          # tomorrow is a Sunday
        r, page, _ = self.create('2026-12-19')
        self.assertEqual(r.status_code, 200)
        self.assertIn('must be tomorrow or later (from Mon 21 Dec 2026).', page)
        r, page, _ = self.create(SUNDAY)
        self.assertIn(CLOSED, page)
        r, _, _ = self.create(MONDAY)
        self.assertEqual(r.status_code, 302)

    def test_sunday_refused(self):
        for day in (SUNDAY, '2027-01-17'):
            with self.subTest(day=day):
                r, page, _ = self.create(day)
                self.assert_refused(r, page, day, CLOSED)
                self.assertEqual(self.db.tables['Appointment'], [])
        r, _, _ = self.create(MONDAY)
        self.assertEqual(r.status_code, 302)


class Edit(DateBase):
    def test_unchanged_date_saves(self):
        """Old appointments must still be progressed, completed or cancelled."""
        for day in (PAST, PAST_SUNDAY, YESTERDAY, TODAY, TOMORROW, SUNDAY):
            for status in ('Confirmed', 'In Progress', 'Completed', 'Cancelled', 'No Show'):
                with self.subTest(day=day, status=status):
                    self.db.tables['Appointment'].clear()
                    self.make(day)
                    r, page, _ = self.edit(day, status)
                    self.assertEqual(r.status_code, 302, page)
                    self.assertEqual((self.row()['Status'], self.row()['Appointment_Date']), (status, day))

    def test_unchanged_past_date_with_another_time(self):
        self.make(PAST)
        r, _, _ = self.edit(PAST, Appointment_time='11:30')
        self.assertEqual(r.status_code, 302)
        self.assertEqual(self.row()['Appointment_time'], '11:30')

    def test_moving_to_today_or_earlier_refused(self):
        for stored in (PAST, TODAY, LATER):
            for day in ('2026-11-19', YESTERDAY, TODAY):
                if day == stored:
                    continue
                with self.subTest(stored=stored, day=day):
                    self.db.tables['Appointment'].clear()
                    self.make(stored)
                    r, page, _ = self.edit(day, 'Completed')
                    self.assert_refused(r, page, day)
                    self.assertEqual((self.row()['Status'], self.row()['Appointment_Date']), ('Confirmed', stored))

    def test_moving_to_a_sunday_refused(self):
        self.make(PAST)
        r, page, _ = self.edit(SUNDAY)
        self.assert_refused(r, page, SUNDAY, CLOSED)
        self.assertEqual(self.row()['Appointment_Date'], PAST)

    def test_moving_to_tomorrow_or_later(self):
        for stored in (PAST, LATER):
            with self.subTest(stored=stored):
                self.db.tables['Appointment'].clear()
                self.make(stored)
                r, _, _ = self.edit(TOMORROW)
                self.assertEqual(r.status_code, 302)
                self.assertEqual(self.row()['Appointment_Date'], TOMORROW)


class Confirm(DateBase):
    """An online booking may be for today, and an old Pending booking has a past date."""

    def test_unchanged_date_confirms(self):
        for day in (PAST, TODAY, TOMORROW, SUNDAY):
            with self.subTest(day=day):
                self.db.tables['Appointment'].clear()
                self.make(day, 'Pending', employee=None)
                r, page, _ = self.confirm(day)
                self.assertEqual(r.status_code, 302, page)
                self.assertEqual((self.row()['Status'], self.row()['Appointment_Date']), ('Confirmed', day))

    def test_changed_date(self):
        self.make(LATER, 'Pending', employee=None)
        for day, message in ((YESTERDAY, REFUSED), (TODAY, REFUSED), (SUNDAY, CLOSED)):
            with self.subTest(day=day):
                r, page, _ = self.confirm(day)
                self.assert_refused(r, page, day, message)
                self.assertEqual(self.row()['Status'], 'Pending')
        r, _, _ = self.confirm(TOMORROW)
        self.assertEqual(r.status_code, 302)
        self.assertEqual(self.row()['Appointment_Date'], TOMORROW)

    def test_old_booking_can_be_cancelled(self):
        self.make(PAST, 'Pending', employee=None)
        r, _, _ = self.post(url('appointment.cancel', appt_id=1))
        self.assertEqual((r.status_code, self.row()['Status']), (302, 'Cancelled'))


class DateField(DateBase):
    def test_min_is_tomorrow_on_every_form(self):
        _, page = self.get(url('appointment.create'))
        self.assertIn(f'min="{TOMORROW}"', self.date_input(page))
        for status, endpoint in (('Confirmed', 'appointment.edit'), ('Pending', 'appointment.view')):
            with self.subTest(status=status):
                self.db.tables['Appointment'].clear()
                self.make(PAST, status)
                _, page = self.get(url(endpoint, appt_id=1))
                field = self.date_input(page)
                self.assertIn(f'min="{TOMORROW}"', field)
                self.assertIn(f'value="{PAST}"', field)
                # Without novalidate the browser would refuse the unchanged past date itself.
                form = page[:page.index(field)].rsplit('<form', 1)[1]
                self.assertIn('novalidate', form.split('>')[0])


if __name__ == '__main__':
    unittest.main(verbosity=1)
