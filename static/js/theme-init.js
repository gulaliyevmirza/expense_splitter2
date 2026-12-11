// Applied synchronously in <head> to avoid a flash of the wrong theme (UI-2, UI-3).
(function () {
  var html = document.documentElement;
  var stored = null;
  try { stored = localStorage.getItem("theme"); } catch (e) {}
  // Logged-in users: server value in data-theme wins unless it is "system" and a local choice exists.
  if (stored && (html.dataset.theme === "system" || html.dataset.anon === "1")) {
    html.dataset.theme = stored;
  }
})();
