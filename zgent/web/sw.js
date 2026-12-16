/* Zgent app shell cache. API 请求一律不缓存，避免配置与会话读到旧数据。 */
const CACHE = "zgent-shell-v26";
const SHELL = [
  "/", "/theme.css", "/app.css", "/app-nav.css", "/workbench.css",
  "/app-core.js", "/app-rail.js", "/app-composer.js", "/app-bench.js", "/app-intro.js", "/app-boot.js",
  "/lab", "/lab.css", "/lab.js", "/lab-galaxy.js",
  "/settings", "/settings.css", "/settings.js",
  "/icon.svg", "/icon-192.png", "/icon-512.png", "/manifest.webmanifest",
];

/* 页面与 css/js 走"网络优先"：服务就在本机，回源很快，
   这样改完前端刷新就能看到，不会被上一版的缓存挡住。
   图片这类基本不变的资源仍然缓存优先。 */
function isShellAsset(pathname) {
  return pathname === "/" || /\.(css|js|html)$/.test(pathname);
}

self.addEventListener("install", (event) => {
  event.waitUntil(caches.open(CACHE).then((cache) => cache.addAll(SHELL)).then(() => self.skipWaiting()));
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys().then((keys) => Promise.all(keys.filter((key) => key !== CACHE).map((key) => caches.delete(key))))
      .then(() => self.clients.claim())
  );
});

self.addEventListener("fetch", (event) => {
  const url = new URL(event.request.url);
  if (url.origin !== self.location.origin) return;
  // 开发模式的热更新端点必须直连服务端，不能走缓存优先，否则页面会一直读到旧版本令牌。
  if (url.pathname.startsWith("/__dev/")) return;
  if (url.pathname.startsWith("/api/") || event.request.method !== "GET") return;

  if (event.request.mode === "navigate" || isShellAsset(url.pathname)) {
    event.respondWith(
      fetch(event.request).then((response) => {
        const copy = response.clone();
        caches.open(CACHE).then((cache) => cache.put(event.request, copy));
        return response;
      }).catch(() => caches.match(event.request).then((hit) => hit || caches.match("/")))
    );
    return;
  }

  event.respondWith(
    caches.match(event.request).then((hit) => hit || fetch(event.request).then((response) => {
      if (response.ok) {
        const copy = response.clone();
        caches.open(CACHE).then((cache) => cache.put(event.request, copy));
      }
      return response;
    }))
  );
});
