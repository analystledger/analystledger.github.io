// Analyst Ledger app (installable website). Pages: network first, so content is always fresh;
// the last copy is shown when offline. Styles, scripts and icons: cached.
const CACHE = "al-v1";
self.addEventListener("install", e => { self.skipWaiting(); e.waitUntil(caches.open(CACHE).then(c => c.addAll(["/", "/assets/style.css", "/assets/app.js", "/assets/logo.svg"]))); });
self.addEventListener("activate", e => { e.waitUntil(caches.keys().then(ks => Promise.all(ks.filter(k => k !== CACHE).map(k => caches.delete(k))))); self.clients.claim(); });
self.addEventListener("fetch", e => {
  const r = e.request, u = new URL(r.url);
  if (r.method !== "GET" || u.origin !== location.origin) return;          // the AI assistant and other sites are never cached
  if (r.mode === "navigate" || u.pathname.endsWith(".json")) {
    e.respondWith(fetch(r).then(res => { const c = res.clone(); caches.open(CACHE).then(x => x.put(r, c)); return res; })
      .catch(() => caches.match(r).then(m => m || caches.match("/"))));
    return;
  }
  if (/\.(css|js|svg|png|jpg|webp|woff2?)$/.test(u.pathname)) {
    e.respondWith(caches.match(r).then(m => m || fetch(r).then(res => { const c = res.clone(); caches.open(CACHE).then(x => x.put(r, c)); return res; })));
  }
});
