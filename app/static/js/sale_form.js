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
