# Sales Spare Parts: database run guide and record

File: `database_codes/Sales_SpareParts.sql` (committed on branch `sales-spare-parts`).
Where it runs: the Supabase SQL Editor of the Admin Panel project, by the project owner.
The Admin Panel code never runs this file and never changes the schema.

This document records what was run, in what order, and the expected result of the
verification block. It also serves as the guide for running the same file on another
database (for example a fresh copy of the project).

## Run record

| Step | What | Status |
|---|---|---|
| Backup | Export the `Sale` table (Table Editor: Sale, Export, CSV) before Section 1 | Recommended before any run |
| Section 0 | Read-only check: functions and views that mention Sale, triggers on Payment | Run by the owner; result kept by the owner |
| Section 1 | `Sale`: `SaleType`, `StockDeducted`, bike column nullable, three CHECK constraints | Run, succeeded |
| Section 2 | `Sale_Item` table, index, audit trigger, RLS policy, grants | Run, succeeded |
| Section 3 | Functions, triggers and permissions (3.1 to 3.5) | Run, succeeded |
| Patch 1 | `payment_deduct_stock()` made SECURITY DEFINER, and `payment_deduct_stock_move_trg` added | Run, succeeded. Already included in the committed file (Section 3.3) |
| Section 4 | Verification block, checks T1 to T12, rolled back on purpose | Run, result "ALL CHECKS PASSED" |
| Section 5 | Optional `Stock_QOH_nonnegative` constraint | Not run |

Because Patch 1 is part of Section 3.3 in the committed file, a fresh database needs only
Sections 1 to 3 in order; there is no separate patch step.

## Order to run (fresh database)

Run each step on its own in the SQL Editor and wait for it to finish before the next one.

1. **Backup.** Export the `Sale` table to CSV and keep the file until the feature is
   confirmed working. Section 1 changes this table (new columns and constraints).
2. **Section 0 (read-only).** Run it and keep the result. It lists every public function and
   view whose definition mentions Sale, and every trigger on Payment. Expected: the online
   reservation and checkout functions, the `my_orders` view, and no trigger named
   `payment_deduct_stock_trg` or `payment_deduct_stock_move_trg` yet (on a fresh run).
   Before continuing, check that no listed function or view inserts into `Sale` or relies on
   `New_MotorBike_NB_ID` being NOT NULL. Reservation functions only create Motorcycle sales,
   which still always have a bike, so they are not affected.
3. **Section 1.** Sale changes. Every existing row becomes `SaleType = 'Motorcycle'` with
   `StockDeducted = false`; existing rows all have a bike, so the new checks pass.
   `Sale_unique_bike` stays.
4. **Section 2.** Creates `Sale_Item` with its foreign keys (RESTRICT), checks
   (quantity above 0, price 0 or more, warranty 0 to 120 months, one line per stock item
   per sale), the `audit_sale_item` trigger, RLS with the staff policy, and grants.
5. **Section 3.** Creates:
   - 3.1 `sale_item_label(name, brand, size)`: the "Name (Brand) [Size]" description.
   - 3.2 `record_spare_part_sale(p_customer_id, p_employee_id, p_sale_date, p_items jsonb)`:
     validates the lines, checks stock and prices, saves the sale and its lines, and returns
     the new SaleID. It does not change stock.
   - 3.3 `payment_deduct_stock()` (SECURITY DEFINER) with two triggers on `Payment`:
     `payment_deduct_stock_trg` (after insert) and `payment_deduct_stock_move_trg` (after a
     payment's `Sale_SaleID` changes). The first payment of a spare-part sale deducts its stock
     once. Short stock refuses the payment with a message that starts "Payment not recorded:".
   - 3.4 `delete_spare_part_sale(p_sale_id)`: refused while payments exist; returns stock
     only if it was already deducted.
   - 3.5 Permissions for signed-in users, then `NOTIFY pgrst, 'reload schema'`.
6. **Section 4 (verification).** See below.
7. **Section 5 (optional).** See below.

## Section 4: verification

Before running:

- Replace `PUT_ADMIN_EMAIL_HERE` with the email of an Admin Panel login that is in
  `Staff_User`. Do not save or commit the file with the real email; put the placeholder back.
- The database needs at least one Customer and one Stock row with `QOH >= 3`.
- Checks T10 and T12 use the first Motorcycle sale. With no Motorcycle sale they are skipped
  silently, so run the block on a database that has at least one.

Run the whole block (from `BEGIN;` to `ROLLBACK;`) in one go.

**Expected result:** the editor shows an ERROR whose message is

```
ALL CHECKS PASSED. Nothing was saved (rolled back on purpose).
```

The error is deliberate: it stops the transaction so every test row is rolled back.
Any other message names the check that failed (for example `T5 FAILED: ...`) and also saves
nothing. A message starting `SETUP:` means the customer or stock prerequisite is missing.

What the checks cover:

| Check | Rule |
|---|---|
| T1 | Saving a sale does not change stock; total is price x quantity; SaleType, StockDeducted and warranty are stored |
| T2 | Asking for more than the stock is refused at save, and nothing is created |
| T3 | A stale on-screen price is refused |
| T4 | The same part on two lines is refused |
| T5 | The first payment deducts the stock exactly once; a second payment does not deduct again |
| T6 | A sale with payments cannot be deleted |
| T7 | After its payments are removed, deleting the sale returns the deducted stock and removes the lines |
| T8 | Deleting an unpaid sale changes no stock |
| T9 | If the stock was used elsewhere before the first payment, the payment is refused and nothing is left behind |
| T10 | Payments on a Motorcycle sale do not touch stock |
| T11 | A Motorcycle sale without a bike is refused by the check constraint |
| T12 | Moving an existing payment onto an unpaid spare-part sale deducts its stock |

## Section 5: optional, not run

Adds `Stock_QOH_nonnegative` (`QOH >= 0`) as NOT VALID, so it applies to every new change
without re-checking existing rows. Check first:

```sql
SELECT "Stock_ID", "QOH" FROM public."Stock" WHERE "QOH" < 0;
```

If this returns rows, correct those quantities in Admin, Stock before adding the constraint.
The triggers already refuse a payment that would take stock below zero, so this is defence
in depth only. The Admin Panel does not depend on it.

## What the Admin Panel relies on after this

- `Sale.SaleType` ('Motorcycle' or 'Spare Part') and `Sale.StockDeducted`.
- `Sale.New_MotorBike_NB_ID` is NULL for spare-part sales.
- `Sale_Item` lines, read in one query per page.
- `supabase.rpc('record_spare_part_sale', ...)` and `supabase.rpc('delete_spare_part_sale', ...)`.
- Payment inserts and payment moves that may raise "Payment not recorded: ...".
- The app never updates `Stock.QOH` for a sale and never writes audit fields.
