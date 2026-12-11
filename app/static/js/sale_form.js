/* =============================================================================
   sale_form.js: Sale form customer picker and Add New Customer (plain JavaScript)

   The picker searches customers by name, NIC or phone number (at least 2
   characters, 250 ms after the last key) and stores the chosen CustomerID in the
   hidden Customer_CustomerID field. Add New Customer posts the modal fields as
   JSON and selects the new customer. The server validates everything again.
   Text from the server is always inserted with textContent, never as HTML.
   ============================================================================= */
(function () {
    'use strict';

    var DEBOUNCE_MS = 250;
    var MIN_CHARS = 2;

    var picker = document.getElementById('customer-picker');
    if (!picker) return;

    var searchUrl = picker.getAttribute('data-search-url');
    var addUrl = picker.getAttribute('data-add-url');
    var hidden = document.getElementById('Customer_CustomerID');
    var input = document.getElementById('customer-search');
    var results = document.getElementById('customer-results');
    var statusEl = document.getElementById('customer-search-status');
    var notice = document.getElementById('customer-notice');

    var timer = null;
    var requestSeq = 0;
    var items = [];
    var activeIndex = -1;

    function setStatus(text) {
        statusEl.textContent = text || '';
    }

    function showNotice(text, kind) {
        notice.className = 'alert alert-' + (kind || 'info') + ' py-2 px-3 mt-2 mb-0 small';
        notice.textContent = text;
        notice.hidden = false;
    }

    function hideNotice() {
        notice.hidden = true;
        notice.textContent = '';
    }

    function closeResults() {
        results.hidden = true;
        results.textContent = '';
        items = [];
        activeIndex = -1;
        input.setAttribute('aria-expanded', 'false');
        input.removeAttribute('aria-activedescendant');
    }

    function choose(customer) {
        hidden.value = String(customer.id);
        input.value = customer.label;
        input.classList.remove('is-invalid');
        closeResults();
        setStatus('Selected: ' + customer.label);
    }

    function highlight(index) {
        var options = results.querySelectorAll('[role="option"]');
        if (!options.length) return;
        if (index < 0) index = options.length - 1;
        if (index >= options.length) index = 0;
        activeIndex = index;
        Array.prototype.forEach.call(options, function (el, i) {
            el.classList.toggle('active', i === index);
            el.setAttribute('aria-selected', i === index ? 'true' : 'false');
        });
        input.setAttribute('aria-activedescendant', options[index].id);
        options[index].scrollIntoView({ block: 'nearest' });
    }

    function render(found, query) {
        results.textContent = '';
        items = found;
        activeIndex = -1;
        if (!found.length) {
            var empty = document.createElement('div');
            empty.className = 'list-group-item text-muted small';
            empty.textContent = 'No customer matches "' + query + '". Use Add New Customer.';
            results.appendChild(empty);
        }
        found.forEach(function (customer, i) {
            var option = document.createElement('button');
            option.type = 'button';
            option.id = 'customer-option-' + i;
            option.className = 'list-group-item list-group-item-action';
            option.setAttribute('role', 'option');
            option.setAttribute('aria-selected', 'false');

            var name = document.createElement('div');
            name.className = 'fw-semibold';
            name.textContent = customer.name;
            option.appendChild(name);

            var details = [customer.nic ? 'NIC ' + customer.nic : '', customer.phone]
                .filter(Boolean).join(' | ');
            if (details) {
                var meta = document.createElement('div');
                meta.className = 'small text-muted';
                meta.textContent = details;
                option.appendChild(meta);
            }

            // mousedown would blur the search box and close the list before the click.
            option.addEventListener('mousedown', function (e) { e.preventDefault(); });
            option.addEventListener('click', function () { choose(customer); });
            results.appendChild(option);
        });
        results.hidden = false;
        input.setAttribute('aria-expanded', 'true');
    }

    function search(query) {
        var seq = ++requestSeq;
        setStatus('Searching...');
        fetch(searchUrl + '?q=' + encodeURIComponent(query), {
            headers: { 'Accept': 'application/json' },
            credentials: 'same-origin'
        })
            .then(function (response) {
                if (!response.ok) throw new Error('HTTP ' + response.status);
                return response.json();
            })
            .then(function (found) {
                if (seq !== requestSeq) return;          // a newer search is on its way
                if (!Array.isArray(found)) throw new Error('Unexpected response');
                setStatus(found.length === 1 ? '1 customer found.' : found.length + ' customers found.');
                render(found, query);
            })
            .catch(function () {
                if (seq !== requestSeq) return;
                closeResults();
                setStatus('The search failed. Reload the page (you may need to sign in again).');
            });
    }

    input.addEventListener('input', function () {
        hidden.value = '';                               // typing cancels the previous choice
        hideNotice();
        clearTimeout(timer);
        var query = input.value.trim();
        if (query.length < MIN_CHARS) {
            requestSeq++;                                // ignore any search still running
            closeResults();
            setStatus(query ? 'Type at least 2 characters.' : '');
            return;
        }
        timer = setTimeout(function () { search(query); }, DEBOUNCE_MS);
    });

    input.addEventListener('keydown', function (e) {
        if (e.key === 'Enter') {
            e.preventDefault();                          // never submit the sale from the search box
            if (!results.hidden && activeIndex >= 0 && items[activeIndex]) choose(items[activeIndex]);
        } else if (e.key === 'ArrowDown' && !results.hidden) {
            e.preventDefault();
            highlight(activeIndex + 1);
        } else if (e.key === 'ArrowUp' && !results.hidden) {
            e.preventDefault();
            highlight(activeIndex - 1);
        } else if (e.key === 'Escape' && !results.hidden) {
            e.preventDefault();
            closeResults();
        }
    });

    input.addEventListener('blur', closeResults);

    // -------------------------------------------------------------------------
    // Add New Customer
    // -------------------------------------------------------------------------
    var modalEl = document.getElementById('quickAddCustomerModal');
    var form = document.getElementById('quickAddCustomerForm');
    var saveBtn = document.getElementById('quickAddSave');
    var alertBox = document.getElementById('quickAddAlert');
    if (!modalEl || !form || !saveBtn || !alertBox) return;

    function clearErrors() {
        Array.prototype.forEach.call(form.querySelectorAll('.is-invalid'), function (el) {
            el.classList.remove('is-invalid');
        });
        Array.prototype.forEach.call(form.querySelectorAll('.qa-feedback'), function (el) {
            el.parentNode.removeChild(el);
        });
        alertBox.hidden = true;
        alertBox.textContent = '';
    }

    function fieldError(name, message) {
        var field = form.elements[name];
        if (!field || !field.classList) return false;
        field.classList.add('is-invalid');
        var feedback = document.createElement('div');
        feedback.className = 'invalid-feedback qa-feedback';
        feedback.textContent = message;
        field.insertAdjacentElement('afterend', feedback);
        return true;
    }

    function hideModal() {
        if (window.bootstrap && window.bootstrap.Modal) {
            window.bootstrap.Modal.getOrCreateInstance(modalEl).hide();
        }
    }

    function showAlert(text, existing) {
        alertBox.textContent = '';
        var message = document.createElement('div');
        message.textContent = text;
        alertBox.appendChild(message);
        if (existing) {
            var use = document.createElement('button');
            use.type = 'button';
            use.className = 'btn btn-sm btn-outline-primary mt-2';
            use.textContent = 'Use ' + existing.name;
            use.addEventListener('click', function () {
                choose(existing);
                form.reset();
                hideModal();
            });
            alertBox.appendChild(use);
        }
        alertBox.hidden = false;
    }

    function handleResult(result) {
        var body = result.body;
        if (!body || typeof body !== 'object') {
            showAlert('Could not add the customer. Reload the page (you may need to sign in again).');
            return;
        }
        if (body.ok && body.customer) {
            choose(body.customer);
            form.reset();
            hideModal();
            if (body.warning) {
                showNotice(body.warning + ' ' + body.customer.name +
                           ' was added and selected; check that it is not the same person.', 'warning');
            } else {
                showNotice(body.customer.name + ' was added and selected.', 'success');
            }
            return;
        }
        if (body.duplicate) {
            var d = body.duplicate;
            var what = d.field === 'NIC' ? 'NIC number' : 'phone number';
            showAlert('A customer with this ' + what + ' already exists: ' + d.label + '.', d);
            fieldError(d.field, 'Already used by ' + d.name + '.');
            return;
        }
        var errors = body.errors || {};
        var general = [];
        Object.keys(errors).forEach(function (name) {
            if (!fieldError(name, errors[name])) general.push(errors[name]);
        });
        if (general.length) showAlert(general.join(' '));
    }

    form.addEventListener('submit', function (e) {
        e.preventDefault();
        if (saveBtn.disabled) return;                    // one request at a time
        clearErrors();
        var payload = {};
        Array.prototype.forEach.call(form.elements, function (el) {
            if (el.name) payload[el.name] = el.value;
        });
        saveBtn.disabled = true;
        fetch(addUrl, {
            method: 'POST',
            credentials: 'same-origin',
            headers: {
                'Content-Type': 'application/json',
                'Accept': 'application/json',
                'X-Requested-With': 'XMLHttpRequest'
            },
            body: JSON.stringify(payload)
        })
            .then(function (response) {
                return response.json()
                    .catch(function () { return null; })
                    .then(function (body) { return { status: response.status, body: body }; });
            })
            .then(handleResult)
            .catch(function () {
                showAlert('Could not reach the server. Check the connection and try again.');
            })
            .then(function () {
                saveBtn.disabled = false;
            });
    });

    modalEl.addEventListener('hidden.bs.modal', clearErrors);
})();


/* =============================================================================
   Sale type and spare-part lines (Record Sale only)

   The sale type radios show the Motorcycle fields or the spare-part lines.
   Each line: category, then an in-stock part of that category (loaded once per
   category from /sales/parts), its catalogue price, a quantity from 1 to the
   stock on hand and a warranty of 0 to 120 months (the stock default first).
   A part chosen on one line is disabled on the others. Every change writes the
   lines to the hidden items_json field. Save stays disabled while a part list
   is loading. The server and the database check everything again, and the
   stock itself only changes when the first payment is recorded.
   ============================================================================= */
(function () {
    'use strict';

    var MAX_LINES = 50;
    var MAX_WARRANTY = 120;
    var PARTS_TYPE = 'Spare Part';

    var form = document.getElementById('saleForm');
    var block = document.getElementById('sale-parts');
    if (!form || !block) return;                         // Edit: Motorcycle only

    var partsUrl = block.getAttribute('data-parts-url');
    var rowsEl = document.getElementById('sale-parts-rows');
    var addBtn = document.getElementById('add-part-row');
    var totalEl = document.getElementById('parts-grand-total');
    var statusEl = document.getElementById('parts-status');
    var itemsInput = document.getElementById('items_json');
    var submitBtn = document.getElementById('saleSubmit');
    var defaultStatus = statusEl ? statusEl.textContent.trim() : '';

    var categories = [];
    try {
        categories = JSON.parse(document.getElementById('parts-categories').textContent || '[]');
    } catch (e) {
        categories = [];
    }

    var cache = {};       // category id -> promise of its parts (one request per category)
    var pending = 0;      // part lists still loading
    var rows = [];
    var rowSeq = 0;

    function money(value) {
        return Number(value || 0).toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
    }

    function wholeNumber(value) {
        var text = String(value == null ? '' : value).trim();
        return /^\d+$/.test(text) ? parseInt(text, 10) : null;
    }

    function setStatus(text) {
        if (statusEl) statusEl.textContent = text || defaultStatus;
    }

    function currentType() {
        var checked = form.querySelector('input[name="SaleType"]:checked');
        return checked ? checked.value : '';
    }

    function updateSubmit() {
        if (submitBtn) submitBtn.disabled = currentType() === PARTS_TYPE && pending > 0;
    }

    function syncSections() {
        var type = currentType();
        Array.prototype.forEach.call(document.querySelectorAll('[data-sale-section]'), function (el) {
            el.hidden = el.getAttribute('data-sale-section') !== type;
        });
        if (type === PARTS_TYPE && !rows.length) addRow(null);
        updateSubmit();
    }

    function loadParts(categoryId) {
        if (!cache[categoryId]) {
            pending++;
            updateSubmit();
            var request = fetch(partsUrl + '?category_id=' + encodeURIComponent(categoryId), {
                headers: { 'Accept': 'application/json' },
                credentials: 'same-origin'
            })
                .then(function (response) {
                    if (!response.ok) throw new Error('HTTP ' + response.status);
                    return response.json();
                })
                .then(function (parts) {
                    if (!Array.isArray(parts)) throw new Error('Unexpected response');
                    return parts;
                });
            cache[categoryId] = request;
            request.then(function () {
                pending--;
                updateSubmit();
            }, function () {
                delete cache[categoryId];                    // let the admin try again
                pending--;
                updateSubmit();
            });
        }
        return cache[categoryId];
    }

    function addOption(select, value, text) {
        var option = document.createElement('option');
        option.value = value;
        option.textContent = text;
        select.appendChild(option);
        return option;
    }

    function cell(child, className) {
        var td = document.createElement('td');
        if (className) td.className = className;
        if (child) td.appendChild(child);
        return td;
    }

    function setNote(row, text, isError) {
        row.note.textContent = text || '';
        row.note.className = 'part-note form-text mt-1 ' + (isError ? 'text-danger' : 'text-muted');
    }

    function resetParts(row, placeholder) {
        row.partSel.textContent = '';
        addOption(row.partSel, '', placeholder);
        row.partSel.disabled = true;
        row.part = null;
        row.parts = [];
        row.priceCell.textContent = '-';
        row.qty.removeAttribute('max');
        setNote(row, '');
    }

    function chosenElsewhere(row) {
        var ids = {};
        rows.forEach(function (other) {
            if (other !== row && other.part) ids[String(other.part.stock_id)] = true;
        });
        return ids;
    }

    function refreshDisabled() {
        rows.forEach(function (row) {
            var taken = chosenElsewhere(row);
            Array.prototype.forEach.call(row.partSel.options, function (option) {
                option.disabled = option.value !== '' && !!taken[option.value];
            });
        });
    }

    function clampQuantity(row) {
        var qty = wholeNumber(row.qty.value);
        if (qty === null || qty < 1) qty = 1;
        if (row.part && qty > row.part.qoh) {
            qty = row.part.qoh;
            setNote(row, 'Only ' + row.part.qoh + ' in stock.', true);
        } else if (row.part) {
            setNote(row, 'In stock: ' + row.part.qoh);
        }
        row.qty.value = String(qty);
    }

    function clampWarranty(row) {
        var months = wholeNumber(row.warranty.value);
        if (months === null) months = row.part ? Math.min(row.part.warranty, MAX_WARRANTY) : 0;
        if (months > MAX_WARRANTY) months = MAX_WARRANTY;
        row.warranty.value = String(months);
    }

    function serialize() {
        var lines = rows.map(function (row) {
            var warranty = wholeNumber(row.warranty.value);
            return {
                category_id: row.catSel.value ? parseInt(row.catSel.value, 10) : null,
                stock_id: row.part ? row.part.stock_id : null,
                quantity: wholeNumber(row.qty.value),
                warranty_months: warranty,
                expected_price: row.part ? row.part.price : null,
                label: row.part ? row.part.label : ''
            };
        });
        itemsInput.value = JSON.stringify(lines);
    }

    function recalc() {
        var total = 0;
        rows.forEach(function (row) {
            var qty = wholeNumber(row.qty.value) || 0;
            var line = row.part ? row.part.price * qty : 0;
            row.lineCell.textContent = row.part ? money(line) : '-';
            total += line;
        });
        totalEl.textContent = money(total);
        serialize();
    }

    function choosePart(row, stockId, line) {
        var part = null;
        row.parts.forEach(function (p) {
            if (String(p.stock_id) === String(stockId)) part = p;
        });
        row.part = part;
        if (!part) {
            row.priceCell.textContent = '-';
            row.qty.removeAttribute('max');
            setNote(row, '');
        } else {
            row.priceCell.textContent = money(part.price);
            row.qty.max = String(part.qoh);
            if (line) {
                row.qty.value = String(wholeNumber(line.quantity) || 1);
                var months = wholeNumber(line.warranty_months);
                row.warranty.value = String(months === null ? Math.min(part.warranty, MAX_WARRANTY) : months);
            } else {
                row.qty.value = '1';
                row.warranty.value = String(Math.min(part.warranty, MAX_WARRANTY));
            }
            clampQuantity(row);
            clampWarranty(row);
            if (line && line.price_was != null && Number(line.price_was) !== Number(part.price)) {
                setNote(row, 'Price changed: now Rs. ' + money(part.price) + ' (was Rs. ' + money(line.price_was) + ').', true);
            }
        }
        refreshDisabled();
        recalc();
    }

    function chooseCategory(row, categoryId, line) {
        var seq = ++row.loadSeq;
        resetParts(row, categoryId ? 'Loading parts...' : 'Choose a category first');
        refreshDisabled();
        recalc();
        if (!categoryId) return;
        loadParts(categoryId).then(function (parts) {
            if (seq !== row.loadSeq || rows.indexOf(row) < 0) return;   // changed or removed meanwhile
            row.parts = parts;
            row.partSel.textContent = '';
            addOption(row.partSel, '', parts.length ? 'Choose a part' : 'Nothing of this category is in stock');
            parts.forEach(function (p) {
                addOption(row.partSel, String(p.stock_id), p.label + ' - Rs. ' + money(p.price) + ' - ' + p.qoh + ' in stock');
            });
            row.partSel.disabled = !parts.length;
            refreshDisabled();
            if (line && line.stock_id != null) {
                var stillThere = parts.some(function (p) { return String(p.stock_id) === String(line.stock_id); });
                if (stillThere) {
                    row.partSel.value = String(line.stock_id);
                    choosePart(row, line.stock_id, line);
                    return;
                }
                setNote(row, (line.label || 'The part chosen before') + ' is no longer in stock. Choose another part.', true);
            }
            recalc();
        }, function () {
            if (seq !== row.loadSeq || rows.indexOf(row) < 0) return;
            resetParts(row, 'Could not load the parts');
            setNote(row, 'Could not load the parts. Choose the category again or reload the page.', true);
            recalc();
        });
    }

    function removeRow(row) {
        rows.splice(rows.indexOf(row), 1);
        row.tr.parentNode.removeChild(row.tr);
        row.loadSeq++;
        refreshDisabled();
        recalc();
        setStatus('');
    }

    function addRow(line) {
        if (rows.length >= MAX_LINES) {
            setStatus('A sale can have at most ' + MAX_LINES + ' spare-part lines.');
            return null;
        }
        var id = ++rowSeq;
        var row = { loadSeq: 0, parts: [], part: null };

        row.catSel = document.createElement('select');
        row.catSel.className = 'form-select form-select-sm';
        row.catSel.id = 'part-category-' + id;
        row.catSel.setAttribute('aria-label', 'Category, line ' + id);
        addOption(row.catSel, '', categories.length ? 'Choose a category' : 'No categories');
        categories.forEach(function (c) { addOption(row.catSel, String(c.id), c.name); });

        row.partSel = document.createElement('select');
        row.partSel.className = 'form-select form-select-sm';
        row.partSel.id = 'part-stock-' + id;
        row.partSel.setAttribute('aria-label', 'Part, line ' + id);
        row.note = document.createElement('div');

        row.priceCell = cell(null, 'text-end text-nowrap');
        row.qty = document.createElement('input');
        row.qty.type = 'number';
        row.qty.min = '1';
        row.qty.step = '1';
        row.qty.value = '1';
        row.qty.className = 'form-control form-control-sm';
        row.qty.setAttribute('aria-label', 'Quantity, line ' + id);

        row.warranty = document.createElement('input');
        row.warranty.type = 'number';
        row.warranty.min = '0';
        row.warranty.max = String(MAX_WARRANTY);
        row.warranty.step = '1';
        row.warranty.value = '0';
        row.warranty.className = 'form-control form-control-sm';
        row.warranty.setAttribute('aria-label', 'Warranty in months, line ' + id);

        row.lineCell = cell(null, 'text-end text-nowrap fw-semibold');

        var remove = document.createElement('button');
        remove.type = 'button';
        remove.className = 'btn btn-sm btn-outline-danger';
        remove.setAttribute('aria-label', 'Remove line ' + id);
        var icon = document.createElement('i');
        icon.className = 'fa-solid fa-trash';
        remove.appendChild(icon);

        var partCell = cell(row.partSel);
        partCell.appendChild(row.note);

        row.tr = document.createElement('tr');
        row.tr.appendChild(cell(row.catSel));
        row.tr.appendChild(partCell);
        row.tr.appendChild(row.priceCell);
        row.tr.appendChild(cell(row.qty));
        row.tr.appendChild(cell(row.warranty));
        row.tr.appendChild(row.lineCell);
        row.tr.appendChild(cell(remove, 'text-end'));

        row.catSel.addEventListener('change', function () { chooseCategory(row, row.catSel.value, null); });
        row.partSel.addEventListener('change', function () { choosePart(row, row.partSel.value, null); });
        row.qty.addEventListener('input', recalc);
        row.qty.addEventListener('change', function () { clampQuantity(row); recalc(); });
        row.warranty.addEventListener('input', serialize);
        row.warranty.addEventListener('change', function () { clampWarranty(row); recalc(); });
        remove.addEventListener('click', function () { removeRow(row); });

        rows.push(row);
        rowsEl.appendChild(row.tr);
        resetParts(row, 'Choose a category first');

        if (line && line.category_id != null && line.category_id !== '') {
            row.catSel.value = String(line.category_id);
            if (row.catSel.value === String(line.category_id)) {
                chooseCategory(row, String(line.category_id), line);
            }
        }
        recalc();
        return row;
    }

    // Lines kept by the server after a refused save.
    var saved = [];
    try {
        saved = JSON.parse(itemsInput.value || '[]');
    } catch (e) {
        saved = [];
    }
    if (Array.isArray(saved) && currentType() === PARTS_TYPE) {
        saved.slice(0, MAX_LINES).forEach(function (line) {
            addRow(line && typeof line === 'object' ? line : null);
        });
    }

    addBtn.addEventListener('click', function () {
        var row = addRow(null);
        if (row) row.catSel.focus();
    });

    Array.prototype.forEach.call(form.querySelectorAll('input[name="SaleType"]'), function (radio) {
        radio.addEventListener('change', syncSections);
    });

    form.addEventListener('submit', function (e) {
        if (currentType() !== PARTS_TYPE) return;
        serialize();
        if (pending > 0) {
            e.preventDefault();
            setStatus('Wait for the parts to finish loading, then save again.');
            return;
        }
        if (submitBtn) submitBtn.disabled = true;           // one submission per click
    });

    // A page restored from the back-forward cache must not keep a disabled button.
    window.addEventListener('pageshow', updateSubmit);

    syncSections();
})();
