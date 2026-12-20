"""
Sale date set by the server and locked (Task 61). A new sale always gets today's date in
Mauritius (UTC+4), whatever the post says; an edit never changes the stored date; the Sale form
shows the date greyed out with a "Set automatically" hint and never posts it.

Run from the repo root:  venv/Scripts/python -W ignore tests/test_sale_date_locked.py
"""
import re
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

from harness import APP, Base, url  # noqa: F401
from test_fix1 import base_tables
import test_sale_flow as flow
import test_sale_spare_parts as parts

import app.modules.online_order.routes as online_order  # noqa: E402

UTC = timezone.utc
NEW_ID = 3                     # base_tables has Sales 1 and 2; bike 12 is the only Available bike
FORGED = '2020-01-01'
STORED = '2026-10-01'          # Sale 1 in base_tables


def frozen_clock(utc_instant):
    """Make today_mauritius() see this UTC instant (the server runs in UTC on Render)."""
    class FrozenDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return utc_instant if tz is None else utc_instant.astimezone(tz)
    return mock.patch.object(online_order, 'datetime', FrozenDateTime)


def at(text):
    return datetime.fromisoformat(text).replace(tzinfo=UTC)


class Clock(Base):
    tables = staticmethod(base_tables)
    NOW = at('2026-12-18 10:00:00')        # 14:00 in Mauritius
    TODAY = '2026-12-18'

    def setUp(self):
        super().setUp()
        patcher = frozen_clock(self.NOW)
        patcher.start()
        self.addCleanup(patcher.stop)

    def create(self, **over):
        return self.post(url('sale.create'), flow.sale_form(**over))

    def new_sale(self):
        rows = self.rows('Sale', SaleID=NEW_ID)
        self.assertEqual(len(rows), 1)
        return rows[0]

    def date_input(self, page):
        match = re.search(r'<input[^>]*id="SaleDate"[^>]*>', page)
        self.assertIsNotNone(match, 'Sale Date field missing')
        return match.group(0)


# --------------------------------------------------------------------------- create
class CreateMotorcycle(Clock):
    def test_new_sale_gets_today_in_mauritius(self):
        r, _, _ = self.create()
        self.assertEqual(r.status_code, 302)
        self.assertEqual(self.new_sale()['SaleDate'], self.TODAY)

    def test_forged_date_is_ignored(self):
        r, _, _ = self.create(SaleDate=FORGED)
        self.assertEqual(r.status_code, 302)
        self.assertEqual(self.new_sale()['SaleDate'], self.TODAY)

    def test_empty_date_does_not_block_the_sale(self):
        r, page, _ = self.create(SaleDate='')
        self.assertEqual(r.status_code, 302, page)
        self.assertEqual(self.new_sale()['SaleDate'], self.TODAY)

    def test_invalid_date_does_not_block_the_sale(self):
        r, page, _ = self.create(SaleDate='not-a-date')
        self.assertEqual(r.status_code, 302, page)
        self.assertEqual(self.new_sale()['SaleDate'], self.TODAY)

    def test_no_date_field_left_out(self):
        posted = flow.sale_form()
        del posted['SaleDate']
        r, _, _ = self.post(url('sale.create'), posted)
        self.assertEqual(r.status_code, 302)
        self.assertEqual(self.new_sale()['SaleDate'], self.TODAY)

    def test_insert_sets_the_date_explicitly(self):
        self.create(SaleDate=FORGED)
        inserts = [rows for table, rows in self.db.inserts if table == 'Sale']
        self.assertEqual(len(inserts), 1)
        row = inserts[0][0] if isinstance(inserts[0], list) else inserts[0]
        self.assertEqual(row['SaleDate'], self.TODAY)

    def test_form_shown_again_keeps_the_server_date(self):
        r, page, _ = self.create(SaleDate=FORGED, TotalAmount='')
        self.assertEqual(r.status_code, 200)
        self.assertIn('Total amount is required.', page)
        self.assertIn(f'value="{self.TODAY}"', self.date_input(page))
        self.assertNotIn(FORGED, page)
        self.assertEqual(self.rows('Sale', SaleID=NEW_ID), [])


class CreateSparePart(parts.PartsBase):
    NOW = at('2026-12-18 10:00:00')
    TODAY = '2026-12-18'

    def setUp(self):
        super().setUp()
        patcher = frozen_clock(self.NOW)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_new_sale_gets_today_in_mauritius(self):
        r, _, _ = self.post_parts()
        self.assertEqual(r.status_code, 302)
        self.assertEqual([c['p_sale_date'] for c in self.rpc_calls()], [self.TODAY])

    def test_forged_date_is_ignored(self):
        r, _, _ = self.post_parts(SaleDate=FORGED)
        self.assertEqual(r.status_code, 302)
        self.assertEqual([c['p_sale_date'] for c in self.rpc_calls()], [self.TODAY])

    def test_form_shown_again_keeps_the_server_date(self):
        r, page, _ = self.post_parts(SaleDate=FORGED, Customer_CustomerID='')
        self.assertEqual(r.status_code, 200)
        self.assertIn('Customer is required.', page)
        field = re.search(r'<input[^>]*id="SaleDate"[^>]*>', page).group(0)
        self.assertIn(f'value="{self.TODAY}"', field)
        self.assertEqual(self.rpc_calls(), [])


# --------------------------------------------------------------------------- the Mauritius day
class MauritiusDay(Clock):
    """Render runs in UTC: from 20:00 UTC it is already the next day in Mauritius."""

    def sale_date_at(self, instant):
        with frozen_clock(at(instant)):
            r, _, _ = self.create()
        self.assertEqual(r.status_code, 302)
        return self.new_sale()['SaleDate']

    def test_just_after_20_utc_is_the_next_day(self):
        self.assertEqual(self.sale_date_at('2026-12-18 20:00:01'), '2026-12-19')

    def test_just_before_midnight_in_mauritius(self):
        self.assertEqual(self.sale_date_at('2026-12-18 19:59:59'), '2026-12-18')

    def test_early_morning_in_mauritius_is_not_the_utc_date(self):
        self.assertEqual(self.sale_date_at('2026-12-31 22:30:00'), '2027-01-01')

    def test_the_form_shows_the_same_day(self):
        with frozen_clock(at('2026-12-18 20:00:01')):
            _, page = self.get(url('sale.create'))
        self.assertIn('value="2026-12-19"', self.date_input(page))


# --------------------------------------------------------------------------- edit
class EditKeepsTheDate(Clock):
    def edit_form(self, **over):
        data = {'Customer_CustomerID': '1', 'New_MotorBike_NB_ID': '10', 'Employee_EmployeeID': '1',
                'SaleDate': FORGED, 'TotalAmount': '1000'}
        data.update(over)
        return data

    def test_forged_date_does_not_change_the_sale(self):
        r, _, flashes = self.post(url('sale.edit', sale_id=1), self.edit_form())
        self.assertEqual(r.status_code, 302, flashes)
        self.assertEqual(self.rows('Sale', SaleID=1)[0]['SaleDate'], STORED)

    def test_update_never_writes_the_date(self):
        self.post(url('sale.edit', sale_id=1), self.edit_form())
        sale_updates = [payload for table, payload, _ in self.db.updates if table == 'Sale']
        self.assertEqual(len(sale_updates), 1)
        self.assertNotIn('SaleDate', sale_updates[0])

    def test_not_moved_to_today_either(self):
        posted = self.edit_form()
        del posted['SaleDate']
        r, _, _ = self.post(url('sale.edit', sale_id=1), posted)
        self.assertEqual(r.status_code, 302)
        self.assertEqual(self.rows('Sale', SaleID=1)[0]['SaleDate'], STORED)

    def test_edit_page_shows_the_stored_date_locked(self):
        _, page = self.get(url('sale.edit', sale_id=1))
        field = self.date_input(page)
        self.assertIn(f'value="{STORED}"', field)
        self.assertIn('disabled', field)
        self.assertIn('Set automatically when the sale was recorded. It cannot be changed.', page)

    def test_form_shown_again_keeps_the_stored_date(self):
        r, page, _ = self.post(url('sale.edit', sale_id=1), self.edit_form(TotalAmount=''))
        self.assertEqual(r.status_code, 200)
        self.assertIn(f'value="{STORED}"', self.date_input(page))
        self.assertNotIn(FORGED, page)

    def test_stored_timestamp_is_shown_as_a_date(self):
        self.db.tables['Sale'][0]['SaleDate'] = '2026-10-01T00:00:00+00:00'
        _, page = self.get(url('sale.edit', sale_id=1))
        self.assertIn(f'value="{STORED}"', self.date_input(page))


# --------------------------------------------------------------------------- the locked field
class LockedField(Clock):
    def test_create_field_is_disabled_and_never_posted(self):
        _, page = self.get(url('sale.create'))
        field = self.date_input(page)
        self.assertIn(f'value="{self.TODAY}"', field)
        self.assertRegex(field, r'\sdisabled[\s>]')
        self.assertNotIn('name=', field)
        self.assertNotIn('name="SaleDate"', page)
        self.assertIn("Set automatically to today's date (Mauritius time). It cannot be changed.", page)

    def test_hint_is_linked_to_the_field(self):
        _, page = self.get(url('sale.create'))
        self.assertIn('aria-describedby="SaleDate-help"', self.date_input(page))
        self.assertIn('id="SaleDate-help"', page)

    def test_label_still_points_at_the_field(self):
        _, page = self.get(url('sale.create'))
        self.assertRegex(page, r'<label for="SaleDate" class="form-label">Sale Date</label>')


if __name__ == '__main__':
    unittest.main()
