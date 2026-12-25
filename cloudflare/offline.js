// Only the public app shell and bundled samples are shared in this cache.
// Personal videos and tracks use the player's existing browser library.
const version = "subframe-shell-__VERSION__";
const assets = new Set(__ASSETS__);
self.addEventListener("install", (event) => {
  event.waitUntil(caches.open(version).then((cache) =>
    cache.addAll([...assets].map((path) => new Request(path, { cache: "reload" })))
  ));
});
self.addEventListener("activate", (event) => {
  event.waitUntil((async () => {
    for (const name of await caches.keys()) {
      if (name.startsWith("subframe-shell-") && name !== version) await caches.delete(name);
    }
    await self.clients.claim();
  })());
});
self.addEventListener("fetch", (event) => {
  const { request } = event;
  const url = new URL(request.url);
  if (request.method !== "GET" || url.origin !== self.location.origin || !assets.has(url.pathname)) return;
  event.respondWith((async () => {
    const cache = await caches.open(version);
    return (await cache.match(url.pathname)) || fetch(request);
  })());
});
