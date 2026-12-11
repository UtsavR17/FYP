# Sales Spare Parts: manual test checklist

Run these checks in the Admin Panel against the real Supabase database, on branch
`sales-spare-parts`, before merging. The automated suites (`tests/`) already cover the
route logic with a fake database; this list checks the parts the fake cannot run: the
database functions, the payment trigger, row level security and the pages in a browser.

Tick each box, and write the result in the log at the end.

## 0. Before you start

- [ ] `database_codes/Sales_SpareParts.sql` Sections 1 to 3 have been run, and the Section 4
      verification block printed "ALL CHECKS PASSED" (see `docs/Sales_SpareParts_RunGuide.md`).
- [ ] The Admin Panel runs from the `sales-spare-parts` branch and you are signed in as staff.
- [ ] Pick two spare parts that are in stock, in different categories if possible:
      **part P** with a small quantity (for example 2) and **part Q** with at least 3.
      Write down their quantities from the Stock list: these are the starting values.
- [ ] Use a test customer, not a real one, for every sale you record.

## 1. Motorcycle sales still work

1. [ ] Record Sale, choose **Motorcycle**. Each bike option reads like
       "12 - Honda CB Shine (2025), Red - Rs. 85,000.00 - VIN ...". Choosing a bike fills
       Total Amount with its price, and the amount can still be changed.
2. [ ] Save. The payment page for the new sale opens, and the bike is now Sold in New Motorbikes.
3. [ ] Edit that sale and change the salesperson. It saves, and the bike list still shows the
       current bike.
4. [ ] Delete the unpaid motorcycle sale. Expected: "Sale N was deleted and the motorbike has
       been reset to Available.", and the bike is Available again.

## 2. Customer picker (one real-database search)

5. [ ] On Record Sale, type at least 2 characters of a real customer's surname in the customer
       search. Matching customers appear with their NIC and phone number, and no email or
       address. Choose one: it shows as the selected customer. A search with 1 character shows
       "Type at least 2 characters." and an unknown name shows
       'No customer matches "...". Use Add New Customer.'
6. [ ] Optional (already checked in Stage 3): Add New Customer with an NIC that already exists.
       Expected: "A customer with this NIC number already exists: ..." and no new customer.

## 3. Record a spare-part sale

7. [ ] Save Record Sale without choosing a type. Expected:
       "Choose the sale type: Motorcycle or Spare Parts."
8. [ ] Choose **Spare Parts**, the test customer and today's date. Line 1: the category of P,
       part P, quantity 1. Line 2: part Q, quantity 2, warranty 6 months. The line totals and
       the grand total are correct, a part used on one line cannot be chosen on the other, and
       the quantity cannot go above the stock on hand.
9. [ ] Save. The payment page opens with "Sale N recorded. Record the first payment below.
       Stock is deducted when the payment is saved." The card shows
       "Spare parts: 2 lines, 3 units - ..." and no Motorbike or VIN.
10. [ ] In the Supabase Table Editor (look only, change nothing): the new `Sale` row has
        SaleType "Spare Part", an empty New_MotorBike_NB_ID, StockDeducted false and the right
        TotalAmount; `Sale_Item` has two rows for it with the description, quantity, unit price
        and warranty. The Stock list still shows the starting quantities for P and Q.
11. [ ] Price change: start a new spare-part sale with a line for Q. In another tab change Q's
        selling price on its Stock record, then save the sale. Expected: "The price of ...
        changed to Rs. ... Reload the form and check the total." and "The prices on the form
        were updated from the catalogue. Check the lines and the total, then save again."
        Nothing is saved. Put Q's price back afterwards.
12. [ ] Repeated submit: after saving a sale, go back in the browser and submit the same form
        again. Expected: "This sale appears to have already been submitted. Check the Sales
        list before trying again." and no second sale.

## 4. Sale page, Edit and the Sales list

13. [ ] Open the sale from step 9. The Spare Parts card lists both lines with quantity, unit
        price, warranty, line totals and the grand total, and the page says "Stock: not
        deducted yet (deducted when the first payment is recorded)". There is no Motorbike
        field and no Edit button.
14. [ ] Type the address `/sales/edit/N` for that sale. You are sent back to the Sale page with
        "Spare part sales cannot be edited. Delete and re-enter the sale if payments have not
        been taken."
15. [ ] Sales list: the Bike column shows "Spare parts (2 items)" for that sale. The Type filter
        set to Spare Part shows only spare-part sales, Motorcycle shows only motorcycle sales,
        and the filter stays on the next page. Search by customer name, employee and sale id
        still works, and searching "spare" finds the spare-part sales.
16. [ ] Wording check: the Sales list subtitle now reads "Manage motorbike and spare part
        sales" (it used to be "Manage motorbike sales records"). Confirm this change is
        intended; if not, ask for it to be changed back. The dashboard Sales tile uses the same
        text on purpose.

## 5. Payments and stock

17. [ ] On the sale from step 9 record a **Deposit**. It saves, P goes down by 1 and Q by 2 in
        the Stock list, the Sale page says "Stock: deducted", and StockDeducted is true in the
        Table Editor.
18. [ ] Record a **Full Payment** for the rest. It saves and the stock does not change again.
19. [ ] Payment rules on a new unpaid spare-part sale: an Instalment as the first payment is
        refused with "Record the deposit first. Instalments can only follow a deposit.", and
        an amount above the remaining balance is refused.
20. [ ] First payment wins: record two new spare-part sales, S1 and S2, each with part P and
        the whole current quantity of P. Both save. Record a payment on S1: it saves and P goes
        to 0. Record a payment on S2: it is refused with a red message that starts
        "Payment not recorded: only 0 of ..." and a yellow "Nothing was saved. If the stock
        cannot be supplied, open Sale S2 and delete it, then record a new sale with the
        quantity available." The form keeps the values, the Payments list has no payment for
        S2 and P is still 0.
21. [ ] Moving a payment onto a spare-part sale: open the Edit page of a payment on another
        sale and choose S2. The card switches from Motorbike and VIN to Items (and back when
        a motorcycle sale is chosen). Save with S2: it is refused with the same "Payment not
        recorded:" message, and the payment stays on its old sale.

## 6. Delete

22. [ ] Delete S2 (no payments). Expected: "Sale deleted." The P quantity does not change,
        because S2 never took stock.
23. [ ] Delete the sale from step 9 while it still has payments. Expected: "This sale has
        payments. Delete the payments first." Nothing changes.
24. [ ] Delete that sale's payments, then delete the sale. Expected: "Sale deleted.", and P and
        Q go back up by the quantities of that sale. Do the same for S1: P goes back up.
25. [ ] Motorcycle delete is unchanged (step 4). The "Could not load the sale, please try
        again." message cannot be triggered safely on the real database; it is covered by
        `tests/test_sale_integration.py`.

## 7. Dashboard

26. [ ] The Sales chart shows this month's spare-part sales in the parts series and motorcycle
        sales in the motorcycle series. The Sales tile reads "Manage motorbike and spare part
        sales". Recent payments lists the spare-part payments and each link opens its sale.

## 8. Clean-up

27. [ ] Every test sale has been deleted through the app (payments first), the Stock list shows
        the starting quantities for P and Q again, and any price changed in step 11 is back to
        its old value.

## Results log

| Step | Result (pass or fail) | Notes |
|---|---|---|
| | | |
