/* UN PWA shell service worker.
   캐시는 셸(이 런처 페이지와 아이콘)만. 앱 본체(Streamlit Cloud)는
   항상 네트워크에서 불러오고, 사용자 데이터는 절대 캐시하지 않는다. */
var CACHE_NAME = "un-shell-v1";
var SHELL_FILES = [
  "./",
  "./index.html",
  "./manifest.webmanifest",
  "./icons/icon-192.png",
  "./icons/icon-512.png",
  "./icons/icon-maskable-512.png",
  "./icons/apple-touch-icon.png"
];

self.addEventListener("install", function (event) {
  event.waitUntil(
    caches.open(CACHE_NAME).then(function (cache) {
      return cache.addAll(SHELL_FILES);
    }).then(function () { return self.skipWaiting(); })
  );
});

self.addEventListener("activate", function (event) {
  event.waitUntil(
    caches.keys().then(function (keys) {
      return Promise.all(keys.map(function (key) {
        if (key !== CACHE_NAME) { return caches.delete(key); }
      }));
    }).then(function () { return self.clients.claim(); })
  );
});

self.addEventListener("fetch", function (event) {
  var url = new URL(event.request.url);
  /* 셸과 같은 오리진의 정적 파일만 캐시 우선. 그 외(Streamlit 앱 포함)는
     가로채지 않고 브라우저 기본 동작에 맡긴다. */
  if (url.origin !== self.location.origin) { return; }
  if (event.request.mode === "navigate") {
    event.respondWith(
      fetch(event.request).catch(function () {
        return caches.match("./index.html");
      })
    );
    return;
  }
  event.respondWith(
    caches.match(event.request).then(function (cached) {
      return cached || fetch(event.request);
    })
  );
});
