// Expense form: Equal / Exact / Percentage split preview + live FX rate (FX-6).
(function () {
  "use strict";
  var form = document.getElementById("expense-form");
  if (!form) return;
  var amount = form.querySelector("#id_amount");
  var currency = form.querySelector("#id_currency");
  var splitType = form.querySelector("#id_split_type");
  var equalBox = document.getElementById("equal-split-box");
  var customBox = document.getElementById("custom-split-box");
  var customLegend = document.getElementById("custom-split-legend");
  var customInputs = form.querySelectorAll(".custom-share-input");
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
  function syncBoxes() {
    var mode = splitType ? splitType.value : "equal";
    if (equalBox) equalBox.hidden = mode !== "equal";
    if (customBox) customBox.hidden = mode === "equal";
    if (customLegend) {
      customLegend.textContent = mode === "percentage"
        ? "Percentage per member (must total 100%)"
        : "Exact amount per member in " + currency.value;
    }
    render();
  }
  function render() {
    var amt = parseFloat(amount.value);
    var mode = splitType ? splitType.value : "equal";
    var r = rate;
    if (manual && manual.value) r = parseFloat(manual.value);
    if (!amt || amt <= 0) {
      preview.textContent = "Enter an amount to preview the split.";
      return;
    }
    var totalBase = Math.round(amt * 100);
    if (currency.value !== base) {
      if (!r) { preview.textContent = "Waiting for exchange rate…"; return; }
      totalBase = Math.round(totalBase * r);
    }
    if (mode === "equal") {
      var people = names();
      if (!people.length) { preview.textContent = "Select at least one participant to preview the split."; return; }
      var each = Math.floor(totalBase / people.length), rem = totalBase % people.length;
      var parts = people.map(function (p, i) { return p.name + ": " + fmt(each + (i < rem ? 1 : 0)); });
      preview.textContent = "Equal split in " + base + " — " + parts.join(" · ") + " (total " + fmt(totalBase) + ")";
      return;
    }
    var sum = 0, entered = [];
    customInputs.forEach(function (inp) {
      var v = parseFloat(inp.value);
      if (v > 0) { sum += v; entered.push({ name: inp.dataset.memberName, val: v }); }
    });
    if (mode === "exact") {
      var diff = (amt - sum).toFixed(2);
      preview.textContent = "Entered: " + sum.toFixed(2) + " / " + amt.toFixed(2) + " " + currency.value +
        (Math.abs(amt - sum) < 0.005 ? " — Ready to save" : " (remaining: " + diff + " " + currency.value + ")");
    } else {
      var pctDiff = (100 - sum).toFixed(2);
      preview.textContent = "Total percentage: " + sum.toFixed(2) + "% / 100%" +
        (Math.abs(100 - sum) < 0.005 ? " — Ready to save (" + fmt(totalBase) + " " + base + ")" : " (remaining: " + pctDiff + "%)");
    }
  }
  function loadRate() {
    if (currency.value === base) { rate = 1; widget.textContent = ""; widget.className = "fx-widget"; syncBoxes(); return; }
    widget.textContent = "Loading rate…";
    fetch(form.dataset.rateUrl + "?from=" + currency.value + "&to=" + base, { credentials: "same-origin" })
      .then(function (r) { return r.json(); })
      .then(function (d) {
        if (!d.ok) { rate = null; widget.className = "fx-widget stale"; widget.textContent = "No automatic rate available. Enter a manual rate below."; }
        else {
          rate = parseFloat(d.rate);
          var when = new Date(d.timestamp).toLocaleString();
          widget.className = "fx-widget" + (d.stale ? " stale" : "");
          widget.textContent = "1 " + currency.value + " = " + d.rate + " " + base + " (" + d.source + ", rate as of " + when + ")" + (d.stale ? " — rate may be outdated" : "");
        }
        syncBoxes();
      })
      .catch(function () { rate = null; widget.className = "fx-widget stale"; widget.textContent = "Could not load rate. Enter a manual rate."; syncBoxes(); });
  }
  [amount, manual].forEach(function (el) { if (el) el.addEventListener("input", render); });
  boxes.forEach(function (b) { b.addEventListener("change", render); });
  customInputs.forEach(function (inp) { inp.addEventListener("input", render); });
  if (splitType) splitType.addEventListener("change", syncBoxes);
  currency.addEventListener("change", loadRate);
  loadRate();
})();
