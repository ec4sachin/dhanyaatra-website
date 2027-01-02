// Dhanyaatra service worker: lets the site install as an app and open without internet (last saved copy).
// Pages and data: network first (always fresh when online), saved copy when offline.
// Libraries, icons, charts: saved copy first, refreshed in the background.
const V = 'dy-v12';
const CORE = ['./', 'index.html', 'config.js', 'manifest.webmanifest', 'lightweight-charts-4.1.3.js', 'supabase-2.45.4.js',
  'qrcode-1.4.4.js', 'img/icon-192.png', 'img/icon-512.png', 'img/apple-touch-icon.png', 'img/favicon.svg'];
self.addEventListener('install', e => { e.waitUntil(caches.open(V).then(c => c.addAll(CORE)).then(() => self.skipWaiting())); });
self.addEventListener('activate', e => {
  e.waitUntil(caches.keys().then(ks => Promise.all(ks.filter(k => k !== V).map(k => caches.delete(k)))).then(() => self.clients.claim()));
});
self.addEventListener('fetch', e => {
  const r = e.request, u = new URL(r.url);
  if (r.method !== 'GET' || u.origin !== location.origin) return;           // logins, Supabase, fonts: never cached here
  const fresh = r.mode === 'navigate' || /\.(json|html)$/.test(u.pathname) || u.pathname.endsWith('/') || u.pathname.endsWith('config.js');
  if (fresh) {
    e.respondWith(fetch(r).then(res => { if (res.ok) { const c = res.clone(); caches.open(V).then(x => x.put(r, c)); } return res; })
      .catch(() => caches.match(r).then(m => m || caches.match('index.html'))));
    return;
  }
  e.respondWith(caches.match(r).then(m => {
    const net = fetch(r).then(res => { if (res.ok) { const c = res.clone(); caches.open(V).then(x => x.put(r, c)); } return res; }).catch(() => m);
    return m || net;
  }));
});
