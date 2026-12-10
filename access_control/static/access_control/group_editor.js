/*
 * Settings -> Groups (access_control).
 *
 * 1. "Partly on" tick-boxes show as half-ticked, and once clicked they record
 *    that the person chose a value, so the server applies it (an untouched
 *    one is kept as it was).
 * 2. A list of sites / collections only shows while "Only these…" is chosen.
 * 3. A page section's extra tick-boxes (lock, delete) are tucked away while
 *    the section is set to "No access" and none of them is ticked.
 * 4. What one control already gives another shows there, greyed out:
 *    - a page section shows its site's "Whole site" level as
 *      "Edit all (from Whole site)", with the levels below it greyed out,
 *      and the extras "Whole site" has ticked and greyed out;
 *    - in a collection list, the collections inside a ticked one show
 *      ticked and greyed out, "(included in X)";
 *    - "Sign in to the admin" shows ticked and greyed out, "(needed)",
 *      while anything else is ticked.
 *    Each greyed-out control keeps its own setting and goes back to it when
 *    the control above changes back.  Greyed-out controls are not sent with
 *    the form, so a hidden field says which were greyed out; the server
 *    then keeps their own setting (and drops it when it is still covered).
 *
 * Everything still works without this file: partial values are simply kept,
 * the lists stay visible, and the greyed-out states shown are the ones from
 * when the page was opened.
 */
(function () {
    'use strict';

    // Run in this order after every change in the form, and once at the start.
    var syncs = [];

    function each(list, fn) {
        Array.prototype.forEach.call(list, fn);
    }

    function setHidden(id, value) {
        var field = id && document.getElementById(id);
        if (field) {
            field.value = value;
        }
    }

    function noteFor(input) {
        var holder = input.closest('.ac-toggle, .ac-choice');
        return holder ? holder.querySelector('[data-ac-note]') : null;
    }

    // ── 1. Partly on ───────────────────────────────────────────────────────

    function setUpPartial(box) {
        var touched = document.getElementById(box.getAttribute('data-ac-touched'));
        // Browsers announce an indeterminate tick-box as "mixed".
        box.indeterminate = true;
        box.addEventListener('change', function () {
            if (touched) {
                touched.value = '1';
            }
        });
    }

    // ── 2. "Only these…" lists ─────────────────────────────────────────────

    function setUpScope(list) {
        var name = list.getAttribute('data-ac-targets');
        var showWhen = list.getAttribute('data-ac-show-when');
        if (!document.querySelector('input[type="radio"][name="' + name + '"]')) {
            return;
        }
        syncs.push(function () {
            var chosen = document.querySelector('input[type="radio"][name="' + name + '"]:checked');
            list.hidden = !(chosen && chosen.value === showWhen);
        });
    }

    // ── 3. Page extras tucked away ─────────────────────────────────────────

    function setUpExtras(box) {
        var level = document.getElementById(box.getAttribute('data-ac-extras-for'));
        if (!level) {
            return;
        }
        syncs.push(function () {
            var ticked = box.querySelector('input[type="checkbox"]:checked, input[data-ac-partial]');
            box.hidden = level.value === 'none' && !ticked;
        });
    }

    // ── 4a. Page sections and their "Whole site" row ──────────────────────

    function rankOf(option) {
        return option && option.hasAttribute('data-ac-rank')
            ? parseInt(option.getAttribute('data-ac-rank'), 10)
            : null;
    }

    function selectedOption(select) {
        return select.options[select.selectedIndex] || null;
    }

    // The level a "Whole site" row gives every section of its site.
    function givenRank(whole) {
        if (whole.value === 'keep') {
            return parseInt(whole.getAttribute('data-ac-keep-rank') || '0', 10);
        }
        return rankOf(selectedOption(whole)) || 0;
    }

    function setUpSection(select) {
        var whole = document.getElementById(select.getAttribute('data-ac-inherits'));
        if (!whole) {
            return;
        }
        var from = select.getAttribute('data-ac-from');
        var byRank = {};
        each(select.options, function (option) {
            var rank = rankOf(option);
            if (rank !== null) {
                byRank[rank] = option;
            }
        });

        function rememberOwn() {
            var rank = rankOf(selectedOption(select));
            var given = givenRank(whole);
            // Choosing what "Whole site" gives means: nothing of its own.
            if (rank !== null && given > 0 && rank <= given) {
                select.setAttribute('data-ac-own', 'none');
            } else {
                select.setAttribute('data-ac-own', select.value);
            }
        }

        // When the page was sent back with an error, the menu shows what was
        // chosen: that is the section's own setting, unless it is given.
        var shown = rankOf(selectedOption(select));
        if (select.value === 'keep' || shown === null || shown > givenRank(whole)) {
            select.setAttribute('data-ac-own', select.value);
        }
        select.addEventListener('change', rememberOwn);

        syncs.push(function () {
            var given = givenRank(whole);
            Object.keys(byRank).forEach(function (key) {
                var rank = parseInt(key, 10);
                var option = byRank[key];
                var label = option.getAttribute('data-ac-label');
                option.disabled = rank < given || (option.hasAttribute('data-ac-only-given') && rank > given);
                option.textContent = rank === given && given > 0 ? from.replace('%(level)s', label) : label;
            });

            var own = select.getAttribute('data-ac-own');
            if (own === 'keep') {
                select.value = 'keep';
                select.classList.remove('ac-given');
                return;
            }
            var ownRank = 0;
            each(select.options, function (option) {
                if (option.value === own && rankOf(option) !== null) {
                    ownRank = rankOf(option);
                }
            });
            var want = Math.max(ownRank, given);
            for (var rank = want; rank >= 0; rank -= 1) {
                if (byRank[rank]) {
                    select.value = byRank[rank].value;
                    break;
                }
            }
            select.classList.toggle('ac-given', given > 0 && ownRank <= given);
        });
    }

    function setUpGivenExtra(box) {
        var whole = document.getElementById(box.getAttribute('data-ac-inherits-extra'));
        if (!whole) {
            return;
        }
        var givenField = box.getAttribute('data-ac-given-field');
        var wasGiven = box.hasAttribute('data-ac-given');
        var locked = box.disabled && !wasGiven;
        if (!wasGiven && !box.hasAttribute('data-ac-partial')) {
            box.setAttribute('data-ac-own', box.checked ? '1' : '0');
        }
        box.addEventListener('change', function () {
            box.setAttribute('data-ac-own', box.checked ? '1' : '0');
        });

        syncs.push(function () {
            var given = whole.checked && !whole.indeterminate;
            var own = box.getAttribute('data-ac-own');
            if (given) {
                box.indeterminate = false;
                box.checked = true;
                box.disabled = true;
            } else {
                box.disabled = locked;
                if (own === 'partial') {
                    box.checked = false;
                    box.indeterminate = true;
                } else {
                    box.indeterminate = false;
                    box.checked = own === '1';
                }
            }
            var note = noteFor(box);
            if (note) {
                note.hidden = !given;
            }
            setHidden(givenField, given ? '1' : '');
        });
    }

    // ── 4b. Collections inside a ticked collection ────────────────────────

    function setUpTree(list) {
        var boxes = Array.prototype.slice.call(list.querySelectorAll('input[type="checkbox"]'));
        var byId = {};
        var format = list.getAttribute('data-ac-included-in');
        var givenField = list.getAttribute('data-ac-given-field');
        boxes.forEach(function (box) {
            byId[box.value] = box;
            if (box.disabled && !box.hasAttribute('data-ac-given')) {
                box.setAttribute('data-ac-locked', '');
            }
            if (!box.hasAttribute('data-ac-given')) {
                box.setAttribute('data-ac-own', box.checked ? '1' : '0');
            }
            box.addEventListener('change', function () {
                box.setAttribute('data-ac-own', box.checked ? '1' : '0');
            });
        });

        syncs.push(function () {
            var given = [];
            boxes.forEach(function (box) {
                // The topmost ticked collection above this one gives it.
                var source = null;
                (box.getAttribute('data-ac-above') || '').split(' ').some(function (id) {
                    var above = byId[id];
                    if (above && above.getAttribute('data-ac-own') === '1') {
                        source = above;
                        return true;
                    }
                    return false;
                });
                var note = noteFor(box);
                if (source) {
                    box.checked = true;
                    box.disabled = true;
                    given.push(box.value);
                    if (note) {
                        note.textContent = format.replace('%(name)s', source.getAttribute('data-ac-name'));
                        note.hidden = false;
                    }
                } else {
                    box.checked = box.getAttribute('data-ac-own') === '1';
                    box.disabled = box.hasAttribute('data-ac-locked');
                    if (note) {
                        note.hidden = true;
                    }
                }
            });
            setHidden(givenField, given.join(' '));
        });
    }

    // ── 4c. "Sign in to the admin" while anything else is ticked ──────────

    // "Only these…" with nothing ticked gives nothing.
    function scopeGives(name) {
        if (!name) {
            return true;
        }
        var chosen = document.querySelector('input[type="radio"][name="' + name + '"]:checked');
        if (!chosen || chosen.value !== 'some') {
            return true;
        }
        var list = document.querySelector('[data-ac-targets="' + name + '"]');
        return Boolean(list && list.querySelector('input[type="checkbox"]:checked'));
    }

    function grantsAnything(form) {
        return Array.prototype.some.call(form.querySelectorAll('[data-ac-grants]'), function (el) {
            if (el.type === 'checkbox') {
                return el.checked || el.indeterminate;
            }
            if (el.tagName === 'SELECT') {
                return el.value !== 'none' && scopeGives(el.getAttribute('data-ac-scope-name'));
            }
            var radio = el.querySelector('input[type="radio"]:checked');
            return Boolean(radio && radio.value !== 'off' && scopeGives(el.getAttribute('data-ac-scope')));
        });
    }

    function setUpMain(main) {
        var form = main.form || document;
        var givenField = main.getAttribute('data-ac-given-field');
        var locked = main.disabled && !main.hasAttribute('data-ac-given');
        if (!main.hasAttribute('data-ac-given')) {
            main.setAttribute('data-ac-own', main.checked ? '1' : '0');
        }
        main.addEventListener('change', function () {
            main.setAttribute('data-ac-own', main.checked ? '1' : '0');
        });

        syncs.push(function () {
            var needed = grantsAnything(form);
            if (needed) {
                main.checked = true;
                main.disabled = true;
            } else {
                main.checked = main.getAttribute('data-ac-own') === '1';
                main.disabled = locked;
            }
            var note = noteFor(main);
            if (note) {
                note.hidden = !needed;
            }
            setHidden(givenField, needed ? '1' : '');
        });
    }

    function refresh() {
        syncs.forEach(function (sync) {
            sync();
        });
    }

    function init() {
        each(document.querySelectorAll('input[data-ac-partial]'), setUpPartial);
        // Sections follow their "Whole site" row before anything reads them.
        each(document.querySelectorAll('select[data-ac-inherits]'), setUpSection);
        each(document.querySelectorAll('input[data-ac-inherits-extra]'), setUpGivenExtra);
        each(document.querySelectorAll('[data-ac-tree]'), setUpTree);
        each(document.querySelectorAll('[data-ac-targets]'), setUpScope);
        each(document.querySelectorAll('[data-ac-extras-for]'), setUpExtras);
        var main = document.querySelector('input[data-ac-main]');
        if (main) {
            setUpMain(main);
        }
        if (!syncs.length) {
            return;
        }
        // Each control's own listener (which remembers its own setting) runs
        // before this one, which the change reaches as it bubbles up.
        var form = main && main.form ? main.form : document;
        form.addEventListener('change', refresh);
        refresh();
    }

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', init);
    } else {
        init();
    }
})();
