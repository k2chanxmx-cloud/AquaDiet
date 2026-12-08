const CACHE = "aquadiet-pwa-v924";

const STATIC_ASSETS = [
  "/static/style.css?v=924",
  "/static/training.js?v=920",
  "/static/plan.js?v=924",
  "/static/akio_calorie.png",
  "/static/akio_training.png",
  "/static/icon-192.png?v=813",
  "/static/icon-512.png?v=813",
  "/static/apple-touch-icon.png?v=813",
  "/static/manifest.json?v=813"
];

self.addEventListener("install", event => {
  event.waitUntil(
    caches.open(CACHE).then(cache => cache.addAll(STATIC_ASSETS))
  );
  self.skipWaiting();
});

self.addEventListener("activate", event => {
  event.waitUntil(
    caches.keys().then(names =>
      Promise.all(
        names
          .filter(name => name.startsWith("aquadiet-pwa-") && name !== CACHE)
          .map(name => caches.delete(name))
      )
    )
  );
  self.clients.claim();
});

self.addEventListener("fetch", event => {
  const request = event.request;

  // Never intercept API requests or non-GET requests.
  if (
    request.method !== "GET" ||
    request.url.includes("/api/")
  ) {
    return;
  }

  // Always prefer the network for pages, so deployed UI changes appear quickly.
  if (request.mode === "navigate") {
    event.respondWith(
      fetch(request).catch(() => caches.match("/"))
    );
    return;
  }

  // Static files: network first, cache fallback.
  event.respondWith(
    fetch(request)
      .then(response => {
        if (response && response.ok) {
          const clone = response.clone();
          caches.open(CACHE).then(cache => cache.put(request, clone));
        }
        return response;
      })
      .catch(() => caches.match(request))
  );
});
