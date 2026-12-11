// Drawer (UI-1), theme toggle (UI-2/3), copy-to-clipboard helper, service worker registration.
(function () {
  "use strict";
  var html = document.documentElement;

  function csrf() {
    var m = document.cookie.match(/csrftoken=([^;]+)/);
    return m ? m[1] : "";
  }

  // ---------- Theme (icons swap purely via CSS; label updates cleanly) ----------
  function effectiveTheme() {
    var t = html.dataset.theme;
    if (t === "light" || t === "dark") return t;
    return window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
  }
  function syncButtons(cur) {
    document.querySelectorAll("[data-theme-toggle]").forEach(function (b) {
      b.setAttribute("aria-pressed", cur === "dark" ? "true" : "false");
      var label = b.querySelector(".theme-label");
      if (label) label.textContent = cur === "dark" ? "Light mode" : "Dark mode";
    });
  }
  function setTheme(theme) {
    html.dataset.theme = theme;
    try { localStorage.setItem("theme", theme); } catch (e) {}
    syncButtons(theme);
    if (html.dataset.auth === "1") {
      var body = new URLSearchParams({ theme: theme });
      fetch(html.dataset.themeUrl, {
        method: "POST",
        headers: { "X-CSRFToken": csrf(), "Content-Type": "application/x-www-form-urlencoded" },
        body: body,
        credentials: "same-origin"
      });
    }
  }
  syncButtons(effectiveTheme());
  document.querySelectorAll("[data-theme-toggle]").forEach(function (b) {
    b.addEventListener("click", function () {
      setTheme(effectiveTheme() === "dark" ? "light" : "dark");
    });
  });

  // ---------- Drawer ----------
  var drawer = document.getElementById("drawer");
  var toggle = document.getElementById("menu-toggle");
  var overlay = document.getElementById("overlay");
  var mq = window.matchMedia("(max-width: 959px)");
  var lastFocus = null;

  function focusables() {
    return drawer.querySelectorAll('a[href], button:not([disabled]), input, select, textarea, [tabindex]:not([tabindex="-1"])');
  }
  function openDrawer() {
    lastFocus = document.activeElement;
    drawer.classList.add("open");
    overlay.classList.add("open");
    toggle.setAttribute("aria-expanded", "true");
    var f = focusables();
    if (f.length) f[0].focus();
    document.addEventListener("keydown", onKey);
  }
  function closeDrawer() {
    drawer.classList.remove("open");
    overlay.classList.remove("open");
    toggle.setAttribute("aria-expanded", "false");
    document.removeEventListener("keydown", onKey);
    if (lastFocus) lastFocus.focus();
  }
  function onKey(e) {
    if (e.key === "Escape") { e.preventDefault(); closeDrawer(); return; }
    if (e.key === "Tab" && mq.matches) {
      var f = focusables();
      if (!f.length) return;
      var first = f[0], last = f[f.length - 1];
      if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
      else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
    }
  }
  if (drawer && toggle) {
    toggle.addEventListener("click", function () { drawer.classList.contains("open") ? closeDrawer() : openDrawer(); });
    overlay.addEventListener("click", closeDrawer);
    var close = document.getElementById("drawer-close");
    if (close) close.addEventListener("click", closeDrawer);
    mq.addEventListener("change", function () {
      if (!mq.matches) { drawer.classList.remove("open"); overlay.classList.remove("open"); }
    });
  }

  // ---------- Copy-to-clipboard (invite link) ----------
  document.querySelectorAll("[data-copy-target]").forEach(function (btn) {
    btn.addEventListener("click", function () {
      var target = document.getElementById(btn.dataset.copyTarget);
      if (!target) return;
      var label = btn.querySelector("[data-copy-label]");
      var orig = label ? label.textContent : "";
      function done() {
        if (label) {
          label.textContent = "Copied";
          setTimeout(function () { label.textContent = orig; }, 1800);
        }
      }
      if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(target.value).then(done).catch(function () { target.select(); });
      } else {
        target.select();
        try { document.execCommand("copy"); done(); } catch (e) {}
      }
    });
  });

  // ---------- Auto-submit language switcher (CSP-safe, no inline onchange) ----------
  document.querySelectorAll("[data-auto-submit]").forEach(function (sel) {
    sel.addEventListener("change", function () { if (sel.form) sel.form.submit(); });
  });

  // ---------- Service worker ----------
  if ("serviceWorker" in navigator && html.dataset.auth === "1") {
    navigator.serviceWorker.register("/sw.js", { scope: "/" }).catch(function () {});
  }
})();
