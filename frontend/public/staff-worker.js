// Only public assets. The ERP page contains a session-specific CSRF token.
const cacheName = "smartstock-staff-v1";
const base = self.location.pathname.startsWith("/smartstock/") ? "/smartstock/" : "/assets/smartstock/frontend/";
const assets = ["offline.html","icon-192.png","icon-512.png","favicon.svg"].map(path=>base+path);
self.addEventListener("install",event=>{
  event.waitUntil(caches.open(cacheName).then(cache=>cache.addAll(assets)));
});
self.addEventListener("activate",event=>{
  event.waitUntil(caches.keys().then(keys=>Promise.all(keys.filter(k=>k.startsWith("smartstock-staff-") && k!==cacheName).map(k=>caches.delete(k)))));
});
self.addEventListener("fetch",event=>{
  const request=event.request;
  const url=new URL(request.url);
  if(request.method!=="GET" || url.origin!==self.location.origin) return;
  if(request.mode==="navigate" && /^\/smartstock\/?$/.test(url.pathname)){
    event.respondWith(fetch(request).catch(async()=> (await caches.open(cacheName)).match(assets[0])));
  } else if(assets.includes(url.pathname) && !url.search){
    event.respondWith(caches.open(cacheName).then(async cache=>await cache.match(request) || fetch(request)));
  }
});
