// Browser-side validation mirroring apps/accounts/validators.py (PRD 4.2). Server remains authoritative.
(function () {
  "use strict";
  var GMAIL = /^[a-z0-9](?:[a-z0-9]|\.(?!\.)){4,28}[a-z0-9]@gmail\.com$/;
  var FIN = /^[A-Z0-9]{7}$/;
  var USERNAME = /^[A-Za-z0-9_]{3,30}$/;
  var NAME = /^[\p{L}]+(?:[ \-'’][\p{L}]+)*$/u;

  var rules = {
    gmail: function (v) { return GMAIL.test(v.trim().toLowerCase()) ? "" : "Please enter a valid Gmail address ending in @gmail.com."; },
    fin: function (v) { return FIN.test(v.trim().toUpperCase()) ? "" : "FIN must be exactly 7 characters (letters and digits only)."; },
    fullname: function (v) {
      v = v.trim().replace(/\s+/g, " ");
      if (v.length < 2 || v.length > 100) return "Full name must be between 2 and 100 characters.";
      if (!NAME.test(v)) return "Full name may contain only letters, spaces, hyphens and apostrophes.";
      if (v.split(" ").length < 2) return "Please enter your first name and surname.";
      return "";
    },
    username: function (v) { return USERNAME.test(v.trim()) ? "" : "Username must be 3–30 characters: letters, digits and underscores only."; },
    password: function (v) { return v.length >= 8 ? "" : "Password must be at least 8 characters."; },
    password2: function (v, input) {
      var other = input.form.querySelector('[data-rule="password"]');
      return other && other.value !== v ? "The two passwords do not match." : "";
    }
  };

  function errorBox(input) {
    var id = "client-err-" + (input.id || input.name);
    var box = document.getElementById(id);
    if (!box) {
      box = document.createElement("div");
      box.id = id; box.className = "field-error"; box.setAttribute("role", "alert");
      input.closest(".field").appendChild(box);
    }
    return box;
  }
  function check(input) {
    var rule = rules[input.dataset.rule]; if (!rule) return true;
    var msg = input.value ? rule(input.value, input) : "";
    var field = input.closest(".field");
    var box = errorBox(input);
    box.textContent = msg;
    field.classList.toggle("invalid", !!msg);
    field.classList.toggle("valid", !msg && !!input.value);
    input.setAttribute("aria-invalid", msg ? "true" : "false");
    return !msg;
  }
  document.querySelectorAll("[data-rule]").forEach(function (input) {
    input.addEventListener("blur", function () { check(input); });
    input.addEventListener("input", function () { if (input.closest(".field").classList.contains("invalid")) check(input); });
    if (input.dataset.rule === "fin") input.addEventListener("input", function () { input.value = input.value.toUpperCase(); });
  });
  document.querySelectorAll("form").forEach(function (form) {
    form.addEventListener("submit", function (e) {
      var ok = true;
      form.querySelectorAll("[data-rule]").forEach(function (i) { if (!check(i)) ok = false; });
      if (!ok) { e.preventDefault(); var bad = form.querySelector(".invalid .input"); if (bad) bad.focus(); }
    });
  });
})();
