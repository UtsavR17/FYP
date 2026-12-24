/* =============================================================================
   employee_sale_parts.js: spare-part lines of the Employee Portal sale (Task 70)

   One block per part: the part, its price, a quantity up to the stock on hand and
   the line total. A part chosen on one line is disabled on the others. Every
   change writes the lines to the hidden items_json field. The server and the
   database check everything again, and the price always comes from the database.
   ============================================================================= */
(function () {
    'use strict';

    var dataEl = document.getElementById('partsData');
    var box = document.getElementById('partLines');
    if (!dataEl || !box) return;

    var parts = JSON.parse(dataEl.textContent);
    var maxLines = parseInt(box.getAttribute('data-max-lines'), 10);
    var rowsEl = document.getElementById('partRows');
    var addBtn = document.getElementById('addPart');
    var totalEl = document.getElementById('partsTotal');
    var output = document.getElementById('items_json');
    var byId = {};
    var rows = [];
    var lineNumber = 0;
    parts.forEach(function (part) { byId[part.id] = part; });

    // Prices are exact text ("250.50"): totals are added in cents
    function cents(price) {
        return Math.round(Number(price) * 100);
    }

    function money(amount) {
        return 'Rs. ' + (amount / 100).toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
    }

    function make(tag, className, text) {
        var el = document.createElement(tag);
        if (className) el.className = className;
        if (text) el.textContent = text;
        return el;
    }

    function update() {
        var total = 0;
        var chosen = {};
        rows.forEach(function (row) { if (row.select.value) chosen[row.select.value] = true; });
        var lines = rows.map(function (row) {
            var part = byId[row.select.value];
            var quantity = /^\d+$/.test(row.quantity.value.trim()) ? parseInt(row.quantity.value, 10) : 0;
            Array.prototype.forEach.call(row.select.options, function (option) {
                option.disabled = option.value !== row.select.value && !!chosen[option.value];
            });
            if (!part) {
                row.note.textContent = row.message || '';
                row.note.classList.toggle('text-danger', !!row.message);
                return { stock_id: null, quantity: row.quantity.value, shown_price: null };
            }
            var tooMany = quantity > part.stock;
            row.quantity.max = part.stock;
            row.note.textContent = quantity < 1 ? 'Enter a quantity of at least 1.'
                : tooMany ? 'Only ' + part.stock + ' in stock.'
                : (row.was ? 'Price changed: now ' + money(cents(part.price)) + ' (was ' + money(cents(row.was)) + '). ' : '') +
                  quantity + ' x ' + money(cents(part.price)) + ' = ' + money(quantity * cents(part.price)) +
                  ' (' + part.stock + ' in stock)';
            row.note.classList.toggle('text-danger', quantity < 1 || tooMany || !!row.was);
            total += quantity * cents(part.price);
            return { stock_id: part.id, quantity: row.quantity.value, shown_price: part.price };
        });
        totalEl.textContent = money(total);
        output.value = JSON.stringify(lines);
        addBtn.disabled = rows.length >= maxLines;
        rows.forEach(function (row) { row.remove.hidden = rows.length === 1; });
    }

    function addRow(line) {
        var id = ++lineNumber;
        var row = { message: '', was: null };
        row.el = make('div', 'ep-part-line');

        row.select = make('select', 'form-select');
        row.select.setAttribute('aria-label', 'Part, line ' + id);
        row.select.appendChild(new Option('- Select a part -', ''));
        var groups = {};
        parts.forEach(function (part) {
            var name = part.category || 'Other parts';
            if (!groups[name]) {
                groups[name] = make('optgroup');
                groups[name].label = name;
                row.select.appendChild(groups[name]);
            }
            groups[name].appendChild(new Option(part.label + ' - ' + money(cents(part.price)), part.id));
        });

        row.quantity = make('input', 'form-control');
        row.quantity.type = 'number';
        row.quantity.min = '1';
        row.quantity.step = '1';
        row.quantity.inputMode = 'numeric';
        row.quantity.value = '1';
        row.quantity.setAttribute('aria-label', 'Quantity, line ' + id);

        row.remove = make('button', 'btn btn-outline-danger');
        row.remove.type = 'button';
        row.remove.setAttribute('aria-label', 'Remove line ' + id);
        row.remove.appendChild(make('i', 'fa-solid fa-trash'));

        row.note = make('div', 'form-text ep-part-note');
        row.note.setAttribute('aria-live', 'polite');

        if (line) {                                          // kept by the server after a refused save
            row.quantity.value = String(line.quantity == null ? '' : line.quantity);
            if (byId[line.stock_id]) {
                row.select.value = String(line.stock_id);
                if (line.shown_price && line.shown_price !== byId[line.stock_id].price) row.was = line.shown_price;
            } else if (line.stock_id) row.message = 'The part chosen before is no longer in stock. Choose another part.';
        }

        [row.select, row.quantity, row.remove, row.note].forEach(function (el) { row.el.appendChild(el); });
        row.select.addEventListener('change', function () { row.message = ''; row.was = null; update(); });
        row.quantity.addEventListener('input', update);
        row.remove.addEventListener('click', function () {
            rows.splice(rows.indexOf(row), 1);
            rowsEl.removeChild(row.el);
            update();
            addBtn.focus();
        });
        rows.push(row);
        rowsEl.appendChild(row.el);
        return row;
    }

    var saved = [];
    try {
        saved = JSON.parse(output.value || '[]');
    } catch (e) {
        saved = [];
    }
    if (Array.isArray(saved)) {
        saved.slice(0, maxLines).forEach(function (line) { if (line && typeof line === 'object') addRow(line); });
    }
    if (!rows.length) addRow(null);
    addBtn.addEventListener('click', function () {
        var row = addRow(null);
        update();
        row.select.focus();
    });
    update();
})();
