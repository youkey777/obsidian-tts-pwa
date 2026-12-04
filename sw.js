const CACHE_VERSION = 'obs-tts-v70';
const CACHE_ASSETS = [
  './',
  './index.html',
  './manifest.json',
  './icons/icon-192.png',
  './icons/icon-512.png'
];

self.addEventListener('install', event => {
  event.waitUntil(
    caches.open(CACHE_VERSION)
      .then(cache => cache.addAll(CACHE_ASSETS))
      .then(() => self.skipWaiting())
  );
});

self.addEventListener('activate', event => {
  event.waitUntil(
    caches.keys()
      .then(keys => Promise.all(
        keys.filter(k => k !== CACHE_VERSION).map(k => caches.delete(k))
      ))
      .then(() => self.clients.claim())
  );
});

self.addEventListener('fetch', event => {
  const url = new URL(event.request.url);
  // 同一オリジンのPOSTのみShareTargetとして処理（クロスオリジンAPI呼び出しは素通り）
  if (event.request.method === 'POST' && url.origin === self.location.origin) {
    event.respondWith(handleShareTarget(event.request));
    return;
  }
  if (event.request.method !== 'GET') return;
  // v64: 外のAPI（VOICEVOX・Google など）には一切手を出さない。
  //   以前は通信失敗時に index.html を返してしまい、音声の代わりにHTMLを受け取って再生が止まっていた。
  if (url.origin !== self.location.origin) return;

  // HTMLナビゲーション（index.html）は network-first。
  //   → 新バージョンを開いた時点でキャッシュも更新される。オフライン時のみキャッシュへフォールバック。
  const isNavigation = event.request.mode === 'navigate'
    || (event.request.destination === 'document')
    || url.pathname.endsWith('/')
    || url.pathname.endsWith('/index.html');
  if (isNavigation && url.origin === self.location.origin) {
    event.respondWith(
      fetch(event.request)
        .then(resp => {
          const copy = resp.clone();
          caches.open(CACHE_VERSION).then(c => c.put('./index.html', copy)).catch(() => {});
          return resp;
        })
        .catch(() => caches.match('./index.html') || caches.match(event.request))
    );
    return;
  }

  // それ以外（アイコン・manifest 等）は cache-first
  event.respondWith(
    caches.match(event.request)
      .then(cached => cached || fetch(event.request)
        .catch(() => caches.match('./index.html'))
      )
  );
});

async function handleShareTarget(request) {
  const formData = await request.formData();
  const title = formData.get('title') || '';
  const text  = formData.get('text')  || '';
  const url   = formData.get('url')   || '';

  await storeSharedContent({ title, text, url, ts: Date.now() });

  const clients = await self.clients.matchAll({ type: 'window', includeUncontrolled: true });
  clients.forEach(client => {
    client.postMessage({ type: 'SHARE_TARGET', title, text, url });
  });

  return Response.redirect('./?shared=1', 303);
}

function storeSharedContent(data) {
  return new Promise((resolve, reject) => {
    const req = indexedDB.open('obs-tts-share', 1);
    req.onupgradeneeded = e => e.target.result.createObjectStore('pending');
    req.onsuccess = e => {
      const db = e.target.result;
      const tx = db.transaction('pending', 'readwrite');
      tx.objectStore('pending').put(data, 'latest');
      tx.oncomplete = () => { db.close(); resolve(); };
      tx.onerror = reject;
    };
    req.onerror = reject;
  });
}
