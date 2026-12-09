/*
 * Settings -> Groups (access_control).
 *
 * 1. "Partly on" tick-boxes show as half-ticked, and once clicked they record
 *    that the person chose a value, so the server applies it (an untouched
 *    one is kept as it was).
 * 2. A list of sites / collections only shows while "Only these…" is chosen.
 * 3. A page section's extra tick-boxes (lock, delete) are tucked away while
 *    the section is set to "No access" and none of them is ticked.
 *
 * Everything still works without this file: partial values are simply kept,
 * and the lists stay visible.
 */
(function () {
    'use strict';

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

    function setUpScope(list) {
        var name = list.getAttribute('data-ac-targets');
        var showWhen = list.getAttribute('data-ac-show-when');
        var radios = document.querySelectorAll('input[type="radio"][name="' + name + '"]');
        if (!radios.length) {
            return;
        }
        function sync() {
            var chosen = document.querySelector('input[type="radio"][name="' + name + '"]:checked');
            list.hidden = !(chosen && chosen.value === showWhen);
        }
        radios.forEach(function (radio) {
            radio.addEventListener('change', sync);
        });
        sync();
    }

    function setUpExtras(box) {
        var level = document.getElementById(box.getAttribute('data-ac-extras-for'));
        if (!level) {
            return;
        }
        function sync() {
            var ticked = box.querySelector('input[type="checkbox"]:checked, input[data-ac-partial]');
            box.hidden = level.value === 'none' && !ticked;
        }
        level.addEventListener('change', sync);
        sync();
    }

    function init() {
        document.querySelectorAll('input[data-ac-partial]').forEach(setUpPartial);
        document.querySelectorAll('[data-ac-targets]').forEach(setUpScope);
        document.querySelectorAll('[data-ac-extras-for]').forEach(setUpExtras);
    }

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', init);
    } else {
        init();
    }
})();
