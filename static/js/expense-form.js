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
  var d = form.dataset;
  var t = {
    pctLegend: d.i18nPctLegend || "Percentage per member (must total 100%)",
    exactLegend: d.i18nExactLegend || "Exact amount per member in",
    enterAmount: d.i18nEnterAmount || "Enter an amount to preview the split.",
    waitingRate: d.i18nWaitingRate || "Waiting for exchange rate…",
    selectParticipant: d.i18nSelectParticipant || "Select at least one participant to preview the split.",
    equalSplit: d.i18nEqualSplit || "Equal split in",
    total: d.i18nTotal || "total",
    entered: d.i18nEntered || "Entered",
    ready: d.i18nReady || "Ready to save",
    remaining: d.i18nRemaining || "remaining",
    totalPct: d.i18nTotalPct || "Total percentage",
    loadingRate: d.i18nLoadingRate || "Loading rate…",
    noRate: d.i18nNoRate || "No automatic rate available. Enter a manual rate below.",
    rateAsOf: d.i18nRateAsOf || "rate as of",
    stale: d.i18nStale || "rate may be outdated",
    rateError: d.i18nRateError || "Could not load rate. Enter a manual rate."
  };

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
        ? t.pctLegend
        : t.exactLegend + " " + currency.value;
    }
    render();
  }
  function render() {
    var amt = parseFloat(amount.value);
    var mode = splitType ? splitType.value : "equal";
    var r = rate;
    if (manual && manual.value) r = parseFloat(manual.value);
    if (!amt || amt <= 0) {
      preview.textContent = t.enterAmount;
      return;
    }
    var totalBase = Math.round(amt * 100);
    if (currency.value !== base) {
      if (!r) { preview.textContent = t.waitingRate; return; }
      totalBase = Math.round(totalBase * r);
    }
    if (mode === "equal") {
      var people = names();
      if (!people.length) { preview.textContent = t.selectParticipant; return; }
      var each = Math.floor(totalBase / people.length), rem = totalBase % people.length;
      var parts = people.map(function (p, i) { return p.name + ": " + fmt(each + (i < rem ? 1 : 0)); });
      preview.textContent = t.equalSplit + " " + base + " — " + parts.join(" · ") + " (" + t.total + " " + fmt(totalBase) + ")";
      return;
    }
    var sum = 0, entered = [];
    customInputs.forEach(function (inp) {
      var v = parseFloat(inp.value);
      if (v > 0) { sum += v; entered.push({ name: inp.dataset.memberName, val: v }); }
    });
    if (mode === "exact") {
      var diff = (amt - sum).toFixed(2);
      preview.textContent = t.entered + ": " + sum.toFixed(2) + " / " + amt.toFixed(2) + " " + currency.value +
        (Math.abs(amt - sum) < 0.005 ? " — " + t.ready : " (" + t.remaining + ": " + diff + " " + currency.value + ")");
    } else {
      var pctDiff = (100 - sum).toFixed(2);
      preview.textContent = t.totalPct + ": " + sum.toFixed(2) + "% / 100%" +
        (Math.abs(100 - sum) < 0.005 ? " — " + t.ready + " (" + fmt(totalBase) + " " + base + ")" : " (" + t.remaining + ": " + pctDiff + "%)");
    }
  }
  function loadRate() {
    if (currency.value === base) { rate = 1; widget.textContent = ""; widget.className = "fx-widget"; syncBoxes(); return; }
    widget.textContent = t.loadingRate;
    fetch(form.dataset.rateUrl + "?from=" + currency.value + "&to=" + base, { credentials: "same-origin" })
      .then(function (r) { return r.json(); })
      .then(function (data) {
        if (!data.ok) { rate = null; widget.className = "fx-widget stale"; widget.textContent = t.noRate; }
        else {
          rate = parseFloat(data.rate);
          var when = new Date(data.timestamp).toLocaleString();
          widget.className = "fx-widget" + (data.stale ? " stale" : "");
          widget.textContent = "1 " + currency.value + " = " + data.rate + " " + base + " (" + data.source + ", " + t.rateAsOf + " " + when + ")" + (data.stale ? " — " + t.stale : "");
        }
        syncBoxes();
      })
      .catch(function () { rate = null; widget.className = "fx-widget stale"; widget.textContent = t.rateError; syncBoxes(); });
  }
  [amount, manual].forEach(function (el) { if (el) el.addEventListener("input", render); });
  boxes.forEach(function (b) { b.addEventListener("change", render); });
  customInputs.forEach(function (inp) { inp.addEventListener("input", render); });
  if (splitType) splitType.addEventListener("change", syncBoxes);
  currency.addEventListener("change", loadRate);
  loadRate();
})();
