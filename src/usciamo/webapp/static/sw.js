// usciamo's service worker. It exists for the notifications a creator switched
// on in Impostazioni › Notifiche, and for nothing else: there is no fetch
// handler, so every page comes from the network as if the worker were not
// there, the recipients' pages included.

self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", (event) => event.waitUntil(self.clients.claim()));

// A push from the server: JSON with title, body, url and tag. The same tag
// replaces the notification before it (a changed answer takes the place of
// the answer), and renotify makes the phone say so again.
self.addEventListener("push", (event) => {
  let data = {};
  try {
    data = event.data ? event.data.json() : {};
  } catch (e) {
    data = {};
  }
  const options = {
    body: data.body || "",
    icon: "/static/icons/icon-192.png",
    badge: "/static/icons/badge-96.png",
    data: { url: data.url || "/" },
  };
  if (data.tag) {
    options.tag = data.tag;
    options.renotify = true;
  }
  event.waitUntil(self.registration.showNotification(data.title || "usciamo?", options));
});

// A tap opens the page the notification is about, in a window of the app that
// is already open if there is one.
self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  let target = new URL((event.notification.data && event.notification.data.url) || "/", self.location.origin);
  if (target.origin !== self.location.origin) target = new URL("/", self.location.origin);
  event.waitUntil(
    self.clients.matchAll({ type: "window", includeUncontrolled: true }).then((windows) => {
      for (const one of windows) {
        if ("navigate" in one && "focus" in one) {
          return one.focus().then(() => one.navigate(target.href));
        }
      }
      return self.clients.openWindow(target.href);
    })
  );
});
