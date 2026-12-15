"use strict";
/* Service worker do Cartas Pocket (PWA).
   Cache só do shell do app (páginas, CSS, JS, ícones). API e coleção
   NUNCA entram no cache: dado de conta precisa de rede, e offline a
   gente mostra aviso honesto em vez de dado velho inventado. */
const CACHE = "cartas-pocket-shell-v15";
const SHELL = [
  "/", "/index.html", "/expansao.html", "/colecao.html", "/entrar.html", "/planos.html",
  "/privacidade.html", "/termos.html", "/offline.html", "/perfil.html", "/adicionar.html",
  "/fisicas.html", "/fisica-expansao.html", "/trocas.html", "/ferramentas.html", "/fichario.html",
  "/css/style.css",
  "/js/tema.js", "/js/comum.js", "/js/home.js", "/js/expansao.js", "/js/colecao.js",
  "/js/entrar.js", "/js/planos.js", "/js/pagina.js", "/js/perfil.js", "/js/adicionar.js",
  "/js/fisicas.js", "/js/fisica-expansao.js", "/js/trocas.js",
  "/manifest.webmanifest", "/img/logo.svg", "/img/logo-pokebola.svg",
  "/img/logo-energia.svg", "/img/logo-floresta.svg", "/img/logo-clareira.svg",
  "/icons/icon-192.png", "/icons/icon-512.png",
  "/icons/icon-maskable-512.png", "/icons/apple-touch-icon.png",
];

self.addEventListener("install", (evento) => {
  evento.waitUntil(
    caches.open(CACHE).then((cache) => cache.addAll(SHELL)).then(() => self.skipWaiting())
  );
});

self.addEventListener("activate", (evento) => {
  evento.waitUntil(
    caches.keys()
      .then((chaves) => Promise.all(chaves.filter((c) => c !== CACHE).map((c) => caches.delete(c))))
      .then(() => self.clients.claim())
  );
});

self.addEventListener("fetch", (evento) => {
  const url = new URL(evento.request.url);
  if (evento.request.method !== "GET" || url.origin !== self.location.origin) return;
  if (url.pathname.startsWith("/api/")) return; // rede sempre, sem cache
  if (evento.request.mode === "navigate") {
    // Página: rede primeiro; offline, shell salvo ou página offline.
    evento.respondWith(
      fetch(evento.request).catch(async () => {
        const cache = await caches.open(CACHE);
        return (await cache.match(url.pathname)) || cache.match("/offline.html");
      })
    );
    return;
  }
  // Arquivos do shell: cache primeiro, rede atualiza em segundo plano.
  evento.respondWith(
    caches.open(CACHE).then(async (cache) => {
      const salvo = await cache.match(evento.request);
      const rede = fetch(evento.request).then((resposta) => {
        if (resposta.ok) cache.put(evento.request, resposta.clone());
        return resposta;
      }).catch(() => salvo);
      return salvo || rede;
    })
  );
});
