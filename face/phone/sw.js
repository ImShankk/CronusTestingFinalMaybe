// Chronos phone app: keeps the app's own page, so it opens at once (and can
// say so when the PC can't be reached), and shows notifications. A kept page
// is looked up again behind it, and the page loads itself again if the PC has
// a newer one. Conversations and everything under /phone/ always come live
// from the PC, never from here.
const SHELL = "chronos-shell-v5";
const FILES = ["/m/", "/m/manifest.webmanifest", "/m/icon-180.png", "/m/icon-192.png", "/m/newsreader.woff2", "/m/cards.js"];

self.addEventListener("install", e => {
  e.waitUntil(caches.open(SHELL).then(c => c.addAll(FILES)).catch(() => {}));
  self.skipWaiting();
});

self.addEventListener("activate", e => {
  e.waitUntil(caches.keys()
    .then(keys => Promise.all(keys.filter(k => k !== SHELL).map(k => caches.delete(k))))
    .then(() => self.clients.claim()));
});

self.addEventListener("fetch", e => {
  const url = new URL(e.request.url);
  if (e.request.method !== "GET" || url.origin !== location.origin || !url.pathname.startsWith("/m/")) return;
  e.respondWith((async () => {
    const shell = await caches.open(SHELL), kept = await shell.match(url.pathname);
    const live = fetch(e.request).then(async r => { if (r.ok) await shell.put(url.pathname, r.clone()); return r; });
    if (!kept) return live.catch(async err => (e.request.mode === "navigate" && await shell.match("/m/")) || Promise.reject(err));
    e.waitUntil(live.catch(() => {}));
    return kept;
  })());
});

self.addEventListener("push", e => {
  let m = {};
  try { m = e.data ? e.data.json() : {}; } catch (_) { m = { body: e.data ? e.data.text() : "" }; }
  e.waitUntil(self.registration.showNotification(m.title || "Chronos", {
    body: m.body || "", tag: m.tag || undefined, icon: "/m/icon-192.png", badge: "/m/icon-192.png",
    data: { url: m.url || "/m/" },
  }));
});

self.addEventListener("notificationclick", e => {
  e.notification.close();
  const target = (e.notification.data && e.notification.data.url) || "/m/";
  e.waitUntil(self.clients.matchAll({ type: "window", includeUncontrolled: true }).then(list => {
    for (const c of list) if ("focus" in c) return c.focus();
    return self.clients.openWindow(target);
  }));
});
