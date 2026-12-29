// Grimorio: abre sin internet usando la última versión guardada.
// Siempre intenta bajar la versión nueva primero, así las actualizaciones llegan solas.
const CACHE = "grimorio-v45";
const IMG = "grimorio-img"; // imágenes de cartas guardadas para usar sin internet
const FILES = ["./", "index.html", "manifest.webmanifest", "icon-180.png", "icon-192.png", "icon-512.png"];
self.addEventListener("install", e => { e.waitUntil(caches.open(CACHE).then(c => c.addAll(FILES))); self.skipWaiting(); });
self.addEventListener("activate", e => { e.waitUntil(caches.keys().then(ks => Promise.all(ks.filter(k => k !== CACHE && k !== IMG).map(k => caches.delete(k))))); self.clients.claim(); setTimeout(imgTidy, 4000); });
self.addEventListener("fetch", e => {
  const u = new URL(e.request.url);
  if (e.request.method === "GET" && u.hostname === "cards.scryfall.io") {
    if (!u.searchParams.has("directo")) e.respondWith(cardImage(e.request.url, u)); // "directo" = prueba de conexión desde Ajustes, sin pasar por aquí
    return;
  }
  if (e.request.method !== "GET" || u.origin !== location.origin) return; // Scryfall y fuentes van directo a internet
  e.respondWith(fetch(e.request).then(r => { const copy = r.clone(); caches.open(CACHE).then(c => c.put(e.request, copy)); return r; })
    .catch(() => caches.match(e.request, { ignoreSearch: true }).then(r => r || caches.match("index.html"))));
});
// La app avisa cuando una imagen guardada no se pudo mostrar: se borra para bajarla de nuevo.
self.addEventListener("message", e => {
  const d = e.data || {};
  if (d.t === "imgbad" && d.url) e.waitUntil(imgStore().then(c => c && c.delete(imgKey(d.url))).catch(() => {}));
});
// Avisos en el celular: los manda GitHub (scripts/avisos.mjs) y aquí se muestran.
self.addEventListener("push", e => {
  let d = {};
  try { d = e.data ? e.data.json() : {}; } catch (x) { d = { body: e.data ? e.data.text() : "" }; }
  e.waitUntil(self.registration.showNotification(d.title || "Grimorio", { body: d.body || "", icon: "icon-192.png", badge: "icon-192.png", tag: d.tag || undefined, data: { url: d.url || "./" } }));
});
self.addEventListener("notificationclick", e => {
  e.notification.close();
  const url = new URL((e.notification.data && e.notification.data.url) || "./", self.registration.scope).href;
  e.waitUntil(self.clients.matchAll({ type: "window", includeUncontrolled: true }).then(ws => {
    const w = ws.find(x => x.url.startsWith(self.registration.scope));
    if (w) return w.focus().then(f => (f || w).navigate ? (f || w).navigate(url).catch(() => {}) : null);
    return self.clients.openWindow(url);
  }));
});

/* ---- Imágenes de cartas (cards.scryfall.io) ----
   1) La copia guardada, solo si está sana (si no, se borra).
   2) Si no hay, se baja con tiempo límite (una descarga trabada ya no deja la carta rota) y un reintento si falló al toque.
   3) Si Scryfall no responde, otra copia guardada de la misma carta (otro tamaño) antes de rendirse.
   El parámetro ?r= (reintento) no cuenta para guardarla: antes cada reintento quedaba guardado como una imagen nueva. */
const IMG_MAX = 5000;     // imágenes guardadas como máximo; las más viejas se borran
const NET_IDLE = 15000;   // ms sin recibir nada = descarga trabada
let imgPuts = 0, tidying = null;
const sleep = ms => new Promise(r => setTimeout(r, ms));
const imgKey = url => { const x = new URL(url); x.searchParams.delete("r"); return x.href; };
function timed(p, ms) { let t; return Promise.race([p, new Promise((_, no) => { t = setTimeout(() => no(new Error("lento")), ms); })]).finally(() => clearTimeout(t)); }
async function imgStore() { try { return await timed(caches.open(IMG), 5000); } catch (e) { return null; } }
function tell(m) { self.clients.matchAll({ type: "window" }).then(cs => cs.forEach(c => c.postMessage(m))).catch(() => {}); }

async function cardImage(url, u) {
  const key = imgKey(url), c = await imgStore();
  if (c && !u.searchParams.has("r")) {
    try {
      const hit = await timed(c.match(key), 5000);
      if (hit && hit.ok && /^image\//.test(hit.headers.get("content-type") || "")) return hit;
      if (hit) c.delete(key).catch(() => {}); // copia dañada: se vuelve a bajar
    } catch (e) {}
  }
  const got = await download(key);
  if (got.res) {
    if (c) c.put(key, got.res.clone()).then(() => { if (++imgPuts % 50 === 0) imgTidy(); }).catch(() => {});
    return got.res;
  }
  tell({ t: "imgfail", u: key, why: got.why });
  const alt = c && await otherCopy(c, key);
  return alt || got.gone || Response.error();
}

async function download(url) {
  let why = "", gone = null;
  for (let n = 0; n < 2; n++) {
    if (n) { if (self.navigator && self.navigator.onLine === false) break; await sleep(1200); }
    const ctl = new AbortController(), t0 = Date.now(); let dog = 0, again = false;
    const pet = () => { clearTimeout(dog); dog = setTimeout(() => ctl.abort(), NET_IDLE); };
    try {
      pet();
      const r = await fetch(url, { mode: "cors", credentials: "omit", signal: ctl.signal });
      if (!r.ok) {
        why = "Scryfall respondió " + r.status;
        try { r.body && r.body.cancel(); } catch (e) {}
        if (r.status === 404 || r.status === 410) { gone = new Response("", { status: r.status }); break; }
        if (r.status === 429 || r.status >= 500) again = true;
        continue;
      }
      const type = (r.headers.get("content-type") || "image/jpeg").split(";")[0];
      const parts = [];
      if (r.body) { const rd = r.body.getReader(); for (;;) { pet(); const { done, value } = await rd.read(); if (done) break; parts.push(value); } }
      const blob = new Blob(parts, { type });
      if (!blob.size || !/^image\//.test(type)) { why = "llegó dañada"; again = true; continue; }
      return { res: new Response(blob, { status: 200, headers: { "Content-Type": type } }) };
    } catch (e) {
      why = ctl.signal.aborted ? "tardó demasiado" : "sin conexión con Scryfall";
      again = !ctl.signal.aborted && Date.now() - t0 < 4000; // un corte al toque se reintenta; una trabada no (la app reintenta después)
    } finally { clearTimeout(dog); if (!again) n = 2; }
  }
  return { why, gone };
}

// Sin conexión: la misma carta en otro tamaño o versión que sí esté guardada (por ejemplo la chica de "Usar sin internet").
async function otherCopy(c, key) {
  const m = key.match(/^(https:\/\/cards\.scryfall\.io\/)([a-z_]+)(\/(?:front|back)\/[^?]+?)\.(jpg|png)/);
  if (!m) return null;
  const sizes = m[2] === "art_crop" ? ["art_crop"] : [...new Set([m[2], "large", "normal", "png", "border_crop", "small"])];
  for (const size of sizes) {
    const u = m[1] + size + m[3] + (size === "png" ? ".png" : ".jpg");
    try { const h = await timed(c.match(u, { ignoreSearch: true }), 5000); if (h && h.ok) return h; } catch (e) {}
  }
  return null;
}

// Limpieza: borra los reintentos viejos guardados como imágenes aparte y deja como máximo IMG_MAX imágenes.
function imgTidy() {
  return tidying || (tidying = (async () => {
    try {
      const c = await caches.open(IMG), ks = await c.keys(), retry = k => /[?&]r=/.test(k.url);
      const keep = ks.filter(k => !retry(k)), del = ks.filter(retry).concat(keep.slice(0, Math.max(0, keep.length - IMG_MAX)));
      for (let i = 0; i < del.length; i += 40) await Promise.all(del.slice(i, i + 40).map(k => c.delete(k).catch(() => {})));
    } catch (e) {}
  })().finally(() => { tidying = null; }));
}
