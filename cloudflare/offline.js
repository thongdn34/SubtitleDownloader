// Sample videos are cached by the player on first use.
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
      if (!name.startsWith("subframe-shell-") || name === version) continue;
      const oldShell = await caches.open(name);
      for (const path of __SAMPLE_VIDEOS__) {
        const saved = await oldShell.match(path);
        if (!saved) continue;
        // Preserve samples already cached by earlier versions without fetching them again.
        try {
          const samples = await caches.open("subframe-samples-v1");
          if (!await samples.match(path)) await samples.put(path, saved);
        } catch {}
      }
      await caches.delete(name);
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
