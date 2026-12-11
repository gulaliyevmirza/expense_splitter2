// Expense form: equal-split preview (mirrors apps/expenses/services.split_equally) and live FX rate (FX-6).
(function () {
  "use strict";
  var form = document.getElementById("expense-form");
  if (!form) return;
  var amount = form.querySelector("#id_amount");
  var currency = form.querySelector("#id_currency");
  var preview = document.getElementById("split-preview");
  var widget = document.getElementById("fx-widget");
  var manual = form.querySelector("#id_manual_rate");
  var base = form.dataset.base;
  var rate = base ? 1 : null;
  var boxes = form.querySelectorAll('input[name="participants"]');

  function names() {
    return Array.prototype.filter.call(boxes, function (b) { return b.checked; })
      .map(function (b) { return { id: parseInt(b.value, 10), name: b.parentNode.textContent.trim() }; })
      .sort(function (a, b) { return a.id - b.id; });
  }
  function fmt(cents) { return (cents / 100).toFixed(2); }
  function render() {
    var amt = parseFloat(amount.value);
    var people = names();
    if (!amt || amt <= 0 || !people.length) { preview.textContent = "Enter an amount and select participants to preview the split."; return; }
    var r = rate;
    if (manual && manual.value) r = parseFloat(manual.value);
    var total = Math.round(amt * 100);
    if (currency.value !== base) {
      if (!r) { preview.textContent = "Waiting for exchange rate…"; return; }
      total = Math.round(total * r);
    }
    var each = Math.floor(total / people.length), rem = total % people.length;
    var parts = people.map(function (p, i) { return p.name + ": " + fmt(each + (i < rem ? 1 : 0)); });
    preview.textContent = "Split in " + base + " — " + parts.join(" · ") + " (total " + fmt(total) + ")";
  }
  function loadRate() {
    if (currency.value === base) { rate = 1; widget.textContent = ""; widget.className = "fx-widget"; render(); return; }
    widget.textContent = "Loading rate…";
    fetch(form.dataset.rateUrl + "?from=" + currency.value + "&to=" + base, { credentials: "same-origin" })
      .then(function (r) { return r.json(); })
      .then(function (d) {
        if (!d.ok) { rate = null; widget.className = "fx-widget stale"; widget.textContent = "No automatic rate available. Please enter a manual rate below."; }
        else {
          rate = parseFloat(d.rate);
          var when = new Date(d.timestamp).toLocaleString();
          widget.className = "fx-widget" + (d.stale ? " stale" : "");
          widget.textContent = "1 " + currency.value + " = " + d.rate + " " + base + " (" + d.source + ", rate as of " + when + ")" + (d.stale ? " — rate may be outdated" : "");
        }
        render();
      })
      .catch(function () { rate = null; widget.className = "fx-widget stale"; widget.textContent = "Could not load rate. Enter a manual rate."; render(); });
  }
  [amount, manual].forEach(function (el) { if (el) el.addEventListener("input", render); });
  boxes.forEach(function (b) { b.addEventListener("change", render); });
  currency.addEventListener("change", loadRate);
  loadRate();
})();
