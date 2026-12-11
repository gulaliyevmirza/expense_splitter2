// Web Push opt-in. Permission is requested ONLY after the user clicks the button (NOT-1).
(function () {
  "use strict";
  var btn = document.getElementById("push-toggle");
  if (!btn) return;
  var status = document.getElementById("push-status");
  var key = btn.dataset.key;

  function csrf() { var m = document.cookie.match(/csrftoken=([^;]+)/); return m ? m[1] : ""; }
  function b64ToUint8(s) {
    var pad = "=".repeat((4 - (s.length % 4)) % 4), b = (s + pad).replace(/-/g, "+").replace(/_/g, "/");
    var raw = atob(b), out = new Uint8Array(raw.length);
    for (var i = 0; i < raw.length; i++) out[i] = raw.charCodeAt(i);
    return out;
  }
  function post(url, data) {
    return fetch(url, { method: "POST", credentials: "same-origin", headers: { "X-CSRFToken": csrf(), "Content-Type": "application/json" }, body: JSON.stringify(data) });
  }
  if (!("serviceWorker" in navigator) || !("PushManager" in window) || !key) {
    btn.disabled = true;
    status.textContent = key ? "Push notifications are not supported in this browser. You will still see notifications in the app." :
      "Push is not configured on this server. Notifications are still available in the app.";
    return;
  }
  function refresh() {
    navigator.serviceWorker.ready.then(function (reg) { return reg.pushManager.getSubscription(); }).then(function (sub) {
      btn.textContent = sub ? "Disable browser notifications" : "Enable browser notifications";
      btn.dataset.on = sub ? "1" : "0";
    });
  }
  btn.addEventListener("click", function () {
    navigator.serviceWorker.ready.then(function (reg) {
      return reg.pushManager.getSubscription().then(function (sub) {
        if (sub) {
          return post(btn.dataset.unsub, { endpoint: sub.endpoint }).then(function () { return sub.unsubscribe(); })
            .then(function () { status.textContent = "Browser notifications disabled."; });
        }
        return Notification.requestPermission().then(function (perm) {
          if (perm !== "granted") { status.textContent = "Permission was not granted. You will still see notifications in the app."; return; }
          return reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: b64ToUint8(key) }).then(function (s) {
            var j = s.toJSON();
            return post(btn.dataset.sub, { endpoint: j.endpoint, keys: j.keys });
          }).then(function () { status.textContent = "Browser notifications enabled."; });
        });
      });
    }).then(refresh);
  });
  refresh();
})();
