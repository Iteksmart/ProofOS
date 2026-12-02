/* ProofOS phone app: notifications and an offline notice. Data is never cached: it always comes live from ProofOS. */
self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", (event) => event.waitUntil(self.clients.claim()));

self.addEventListener("push", (event) => {
  let data = {};
  try { data = event.data ? event.data.json() : {}; } catch { data = { title: "ProofOS", body: event.data ? event.data.text() : "" }; }
  event.waitUntil(self.registration.showNotification(data.title || "ProofOS", {
    body: data.body || "", tag: data.tag || undefined, renotify: true, icon: "/icon-192.png", badge: "/icon-192.png",
    data: { url: data.url || "/app" },
  }));
});

self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  const url = new URL(event.notification.data?.url || "/app", self.location.origin).href;
  event.waitUntil((async () => {
    const wins = await self.clients.matchAll({ type: "window", includeUncontrolled: true });
    for (const w of wins) { if (w.url.startsWith(self.location.origin)) { await w.focus(); w.navigate(url); return; } }
    await self.clients.openWindow(url);
  })());
});

self.addEventListener("fetch", (event) => {
  if (event.request.mode !== "navigate") return;  // only page loads: show a friendly page when there is no connection
  event.respondWith(fetch(event.request).catch(() => new Response(
    "<!doctype html><meta name=viewport content='width=device-width,initial-scale=1'><title>ProofOS</title>" +
    "<body style='font:16px system-ui;background:#0b1220;color:#e2e8f0;display:grid;place-items:center;height:100vh;margin:0;text-align:center'>" +
    "<div><img src='/icon-192.png' width=72 height=72 alt=''><h1 style='font-size:20px'>You are offline</h1><p>ProofOS needs a connection. It will load as soon as you are back online.</p></div>",
    { headers: { "Content-Type": "text/html; charset=utf-8" } })));
});
