// Service worker: Web Push display + click handling. Payloads never contain FIN or email (NOT-6).
self.addEventListener("install", function () { self.skipWaiting(); });
self.addEventListener("activate", function (e) { e.waitUntil(self.clients.claim()); });

self.addEventListener("push", function (event) {
  var data = {};
  try { data = event.data ? event.data.json() : {}; } catch (e) { data = { title: "Expense Splitter", body: "" }; }
  event.waitUntil(self.registration.showNotification(data.title || "Expense Splitter", {
    body: data.body || "", data: { url: data.url || "/notifications/" }, icon: "/static/img/icon.svg", badge: "/static/img/icon.svg"
  }));
});

self.addEventListener("notificationclick", function (event) {
  event.notification.close();
  var url = (event.notification.data && event.notification.data.url) || "/notifications/";
  event.waitUntil(self.clients.matchAll({ type: "window" }).then(function (list) {
    for (var i = 0; i < list.length; i++) { if ("focus" in list[i]) { list[i].navigate(url); return list[i].focus(); } }
    return self.clients.openWindow(url);
  }));
});
