"""
In-memory fake of the sales views and functions (Task 70) on top of employee_portal_fake.py.

A Shop holds what all employees share (motorbikes, parts, customers, sales, payments). Each
employee's views are filled from it before every call, like the real views: empty unless the role
is Sales and a shift is open, and only the employee's own sales. The functions raise the same error
codes, in the same order, as docs/task70_employee_sales.sql; the SQL itself is checked by
tests/task70_sql_check.mjs.
"""
from decimal import Decimal

from employee_portal_fake import FakeAPIError

VIEWS = ('sale_bikes', 'sale_parts', 'my_sales', 'my_sale_items', 'my_sale_payments')


class SalesError(FakeAPIError):
    def __init__(self, message, details=None):
        super().__init__(message)
        self.details = details


def bike(bike_id, price=100000.0, **kw):
    row = {'bike_id': bike_id, 'brand': 'Honda', 'model': 'CB Shine', 'year': 2026, 'color': 'Red',
           'vin': f'VIN{bike_id}', 'price': price, 'warranty_months': 24, 'status': 'Available', 'held': False}
    row.update(kw)
    return row


def part(stock_id, price=250.5, in_stock=5, **kw):
    row = {'stock_id': stock_id, 'category_id': 1, 'category_name': 'Brakes', 'label': f'Brake pad {stock_id}',
           'price': price, 'in_stock': in_stock, 'warranty_months': 6}
    row.update(kw)
    return row


def customer(customer_id, name='Alice Martin', nic='A123', phone='57001111', email='alice@mail.mu'):
    return {'customer_id': customer_id, 'customer_name': name, 'nic': nic, 'phone': phone, 'email': email}


def dec(value):
    return Decimal(str(value))


class Shop:
    def __init__(self, bikes=(), parts=(), customers=()):
        self.bikes, self.parts, self.customers = list(bikes), list(parts), list(customers)
        self.sales, self.items, self.payments = [], [], []

    # -- setup -----------------------------------------------------------------
    def attach(self, backend, user_id):
        """Give one employee the sales views and functions."""
        db = backend.data[user_id]

        def refresh():
            rows = self.view_rows(db) if self.can_sell(db) else {}
            for name in VIEWS:
                db.tables[name] = rows.get(name, [])

        original_table = db.table

        def table(name):
            if name in VIEWS:
                refresh()
            return original_table(name)
        db.table = table

        def guarded(name, function):
            def handler(_db, params):
                code = backend.rpc_errors.get(name)
                if code:
                    raise code if isinstance(code, Exception) else SalesError(code)
                if name in backend.rpc_results:
                    return backend.rpc_results[name]
                return function(db, params)
            return handler
        for name in ('search_sale_customers', 'add_sale_customer', 'create_my_bike_sale',
                     'create_my_parts_sale', 'record_my_sale_payment'):
            db.rpc_handlers[name] = guarded(name, getattr(self, name))

    def add_sale(self, employee_id, sale_type='Motorcycle', total=1000.0, customer_id=1, **kw):
        sale = {'sale_id': len(self.sales) + 1, 'employee_id': employee_id, 'sale_type': sale_type,
                'sale_date': '2026-12-24', 'customer_id': customer_id, 'description': 'Honda CB Shine (2026), Red',
                'vin': 'VIN1' if sale_type == 'Motorcycle' else None, 'total': total}
        sale.update(kw)
        self.sales.append(sale)
        return sale['sale_id']

    def add_payment(self, sale_id, amount, kind='Deposit', method='Cash'):
        self.payments.append({'payment_id': len(self.payments) + 1, 'sale_id': sale_id, 'amount': float(amount),
                              'payment_date': '2026-12-24', 'payment_method': method, 'payment_type': kind})

    # -- who may do what ---------------------------------------------------------
    @staticmethod
    def employee(db):
        rows = db.tables['my_employee_profile']
        return rows[0] if rows else None

    def is_sales(self, db):
        return ((self.employee(db) or {}).get('role_name') or '').strip().lower() == 'sales'

    def can_sell(self, db):
        return self.is_sales(db) and any(s.get('is_open') for s in db.tables['my_attendance'])

    def on_shift(self, db):
        if not self.employee(db):
            raise SalesError('NOT_EMPLOYEE')
        if not self.is_sales(db):
            raise SalesError('NOT_SALES_STAFF')
        if not self.can_sell(db):
            raise SalesError('NOT_CLOCKED_IN')
        return self.employee(db)['employee_id']

    # -- views -----------------------------------------------------------------
    def paid(self, sale):
        return sum((dec(p['amount']) for p in self.payments if p['sale_id'] == sale['sale_id']), Decimal(0))

    def view_rows(self, db):
        me = self.employee(db)['employee_id']
        sales = []
        for sale in (s for s in self.sales if s['employee_id'] == me):
            paid, total = self.paid(sale), dec(sale['total'])
            name = next((c['customer_name'] for c in self.customers if c['customer_id'] == sale['customer_id']), None)
            sales.append({k: sale[k] for k in ('sale_id', 'sale_type', 'sale_date', 'description', 'vin', 'total')} | {
                'customer_name': name, 'paid': float(paid), 'balance': float(max(total - paid, Decimal(0))),
                'payment_status': 'Paid' if paid >= total else 'Part paid' if paid > 0 else 'Unpaid'})
        mine = {s['sale_id'] for s in sales}
        return {
            'sale_bikes': [{k: v for k, v in b.items() if k not in ('status', 'held')} for b in self.bikes
                           if b['status'] == 'Available' and not b['held'] and b['price'] > 0],
            'sale_parts': [p for p in self.parts if p['in_stock'] > 0 and p['price'] > 0],
            'my_sales': sales,
            'my_sale_items': [i for i in self.items if i['sale_id'] in mine],
            'my_sale_payments': [p for p in self.payments if p['sale_id'] in mine],
        }

    # -- functions ---------------------------------------------------------------
    def search_sale_customers(self, db, p):
        if not self.can_sell(db):
            return []
        text = (p['p_search'] or '').strip().lower()
        if len(text) < 2:
            return []
        return [{k: c[k] for k in ('customer_id', 'customer_name', 'nic', 'phone')} for c in self.customers
                if text in f"{c['customer_name']} {c['nic']} {c['phone']}".lower()][:20]

    def add_sale_customer(self, db, p):
        self.on_shift(db)
        if any(c['nic'] == p['p_nic'] for c in self.customers):
            raise SalesError('CUSTOMER_NIC_EXISTS')
        if any(c['phone'] == p['p_phone'] for c in self.customers):
            raise SalesError('CUSTOMER_PHONE_EXISTS')
        in_use = any(c['email'].lower() == p['p_email'].lower() for c in self.customers)
        new = customer(max([c['customer_id'] for c in self.customers], default=0) + 1,
                       f"{p['p_first_name']} {p['p_last_name']}", p['p_nic'], p['p_phone'], p['p_email'])
        self.customers.append(new)
        return {'customer_id': new['customer_id'], 'email_in_use': in_use}

    def check_customer(self, customer_id):
        if not any(c['customer_id'] == customer_id for c in self.customers):
            raise SalesError('CUSTOMER_NOT_FOUND')

    def create_my_bike_sale(self, db, p):
        me = self.on_shift(db)
        self.check_customer(p['p_customer_id'])
        found = next((b for b in self.bikes if b['bike_id'] == p['p_bike_id']), None)
        if not found or found['status'] != 'Available':
            raise SalesError('BIKE_UNAVAILABLE')
        if found['held']:
            raise SalesError('BIKE_HELD')
        if found['price'] <= 0:
            raise SalesError('INVALID_PRICE')
        if dec(p['p_shown_price']) != dec(found['price']):
            raise SalesError('PRICE_CHANGED')
        found['status'] = 'Sold'
        return self.add_sale(me, total=found['price'], customer_id=p['p_customer_id'], vin=found['vin'])

    def create_my_parts_sale(self, db, p):
        me = self.on_shift(db)
        self.check_customer(p['p_customer_id'])
        lines, total = p['p_items'], Decimal(0)
        if not isinstance(lines, list) or not 1 <= len(lines) <= 50:
            raise SalesError('INVALID_ITEMS')
        if len({x['stock_id'] for x in lines}) < len(lines):
            raise SalesError('DUPLICATE_ITEM')
        for line in lines:
            found = next((x for x in self.parts if x['stock_id'] == line['stock_id']), None)
            if not found:
                raise SalesError('ITEM_NOT_FOUND')
            if dec(line['shown_price']) != dec(found['price']):
                raise SalesError('PRICE_CHANGED', f"The price of {found['label']} is Rs. {found['price']:,.2f}.")
            if line['quantity'] > found['in_stock']:
                raise SalesError('INSUFFICIENT_STOCK', f"Only {found['in_stock']} of {found['label']} in stock "
                                                       f"(requested {line['quantity']}).")
            total += dec(found['price']) * line['quantity']
        same = [(x['stock_id'], x['quantity']) for x in lines]
        if any(s['employee_id'] == me and s['customer_id'] == p['p_customer_id'] and s.get('lines') == same
               for s in self.sales):
            raise SalesError('DUPLICATE_SALE')
        sale_id = self.add_sale(me, 'Spare Part', float(total), p['p_customer_id'], description='Spare parts',
                                lines=same)
        for line in lines:
            found = next(x for x in self.parts if x['stock_id'] == line['stock_id'])
            self.items.append({'sale_id': sale_id, 'item_id': len(self.items) + 1, 'description': found['label'],
                               'quantity': line['quantity'], 'unit_price': found['price'],
                               'line_total': float(dec(found['price']) * line['quantity']),
                               'warranty_months': found['warranty_months']})
        return sale_id

    def record_my_sale_payment(self, db, p):
        me = self.on_shift(db)
        amount = dec(p['p_amount'])
        sale = next((s for s in self.sales if s['sale_id'] == p['p_sale_id'] and s['employee_id'] == me), None)
        if not sale:
            raise SalesError('SALE_NOT_FOUND')
        total, balance = dec(sale['total']), dec(sale['total']) - self.paid(sale)
        earlier = [x for x in self.payments if x['sale_id'] == sale['sale_id']]
        if balance <= 0:
            raise SalesError('ALREADY_PAID')
        if p['p_shown_balance'] is None or dec(p['p_shown_balance']) != balance:
            raise SalesError('BALANCE_CHANGED')
        kind = p['p_type']
        for refused, code in (
                (kind == 'Full Payment' and amount != balance, 'FULL_PAYMENT_AMOUNT'),
                (kind == 'Deposit' and earlier, 'DEPOSIT_NOT_FIRST'),
                (kind == 'Deposit' and amount >= total, 'DEPOSIT_TOO_HIGH'),
                (kind == 'Instalment' and not any(x['payment_type'] == 'Deposit' or x['payment_method'] == 'Online'
                                                  for x in earlier), 'DEPOSIT_REQUIRED'),
                (amount > balance, 'EXCEEDS_BALANCE')):
            if refused:
                raise SalesError(code)
        self.add_payment(sale['sale_id'], amount, kind, p['p_method'])
        return float(balance - amount)
