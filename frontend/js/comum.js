"use strict";
try { const t = localStorage.getItem("cp-tema"); if (t) document.documentElement.dataset.tema = t; } catch {}
/* Cartas Pocket — utilidades compartilhadas.
   Coleção: logado, mora na nuvem (conta); deslogado, no localStorage.
   No primeiro login a coleção local é mesclada na conta sem perder nada
   (quantidade fica a maior, wishlist é OU) e o local é limpo.
   Formato: { "A1-001": {"qtd": 2, "wish": false}, ... } */

const CHAVE_COLECAO = "cartas-pocket-colecao";

const RARIDADES = {
  "One Diamond": "◆ 1 losango",
  "Two Diamond": "◆◆ 2 losangos",
  "Three Diamond": "◆◆◆ 3 losangos",
  "Four Diamond": "◆◆◆◆ 4 losangos (ex)",
  "One Star": "★ 1 estrela",
  "Two Star": "★★ 2 estrelas",
  "Three Star": "★★★ 3 estrelas",
  "Crown": "👑 Coroa",
  "None": "Sem raridade",
};

function rotuloRaridade(raridade) {
  if (!raridade) return "Raridade não informada";
  return RARIDADES[raridade] || raridade;
}

let _colecao = null;   // cache em memória da coleção ativa
let _usuario = null;   // e-mail logado ou null

function lerLocal() {
  try {
    const bruto = JSON.parse(localStorage.getItem(CHAVE_COLECAO) || "{}");
    if (Array.isArray(bruto)) {
      const migrada = {};
      for (const id of bruto) migrada[id] = { qtd: 1, wish: false };
      return migrada;
    }
    return (bruto && typeof bruto === "object") ? bruto : {};
  } catch (e) {
    return {};
  }
}

function salvarLocal(colecao) {
  const limpa = {};
  for (const [id, item] of Object.entries(colecao)) {
    if ((item.qtd || 0) > 0 || item.wish) limpa[id] = { qtd: item.qtd || 0, wish: !!item.wish };
  }
  localStorage.setItem(CHAVE_COLECAO, JSON.stringify(limpa));
}

async function enviarJSON(url, metodo, corpo) {
  const resposta = await fetch(url, {
    method: metodo,
    headers: { "Content-Type": "application/json", "X-Cartas-Pocket": "1" },
    body: corpo === undefined ? undefined : JSON.stringify(corpo),
  });
  const dados = await resposta.json().catch(() => ({}));
  if (!resposta.ok) throw new Error(dados.detail || "Erro ao falar com o servidor.");
  return dados;
}

/* Chamar no início de cada página: descobre se está logado, carrega a
   coleção certa e desenha o estado da conta no cabeçalho. */
async function iniciarColecao() {
  if (_colecao) return _colecao;
  try {
    const eu = await buscarJSON("/api/eu");
    if (eu.logado) {
      _usuario = eu.email;
      const local = lerLocal();
      if (Object.keys(local).length) {
        const mesclada = await enviarJSON("/api/colecao/mesclar", "POST", { itens: local });
        _colecao = mesclada.itens;
        localStorage.removeItem(CHAVE_COLECAO);
      } else {
        _colecao = (await buscarJSON("/api/colecao")).itens;
      }
    }
  } catch (e) { /* sem servidor, cai para o local */ }
  if (!_colecao) _colecao = lerLocal();
  desenharConta();
  return _colecao;
}

function desenharConta() {
  const nav = document.querySelector("header nav");
  if (!nav || document.getElementById("conta-nav")) return;
  const span = document.createElement("span");
  span.id = "conta-nav";
  if (_usuario) {
    const email = document.createElement("span");
    email.className = "conta-email";
    email.textContent = _usuario;
    const sair = document.createElement("button");
    sair.type = "button";
    sair.className = "botao-link";
    sair.textContent = "Sair";
    sair.addEventListener("click", async () => {
      await enviarJSON("/api/sair", "POST", {}).catch(() => {});
      location.href = "/";
    });
    span.append(email, sair);
  } else {
    const entrar = document.createElement("a");
    entrar.href = "/entrar.html";
    entrar.textContent = "Entrar";
    span.appendChild(entrar);
  }
  nav.appendChild(span);
}

function lerColecao() {
  return _colecao || lerLocal();
}

function _persistir(id) {
  const item = itemDaCarta(_colecao, id);
  if (_usuario) {
    enviarJSON("/api/colecao/" + encodeURIComponent(id), "PUT",
               { qtd: item.qtd, wish: item.wish }).catch(() => {});
  } else {
    salvarLocal(_colecao);
  }
}

function itemDaCarta(colecao, id) {
  return colecao[id] || { qtd: 0, wish: false };
}

function definirQuantidade(id, qtd) {
  _colecao = lerColecao();
  const item = itemDaCarta(_colecao, id);
  item.qtd = Math.max(0, Math.min(999, qtd | 0));
  _colecao[id] = item;
  _persistir(id);
  return item;
}

function alternarWishlist(id) {
  _colecao = lerColecao();
  const item = itemDaCarta(_colecao, id);
  item.wish = !item.wish;
  _colecao[id] = item;
  _persistir(id);
  return item;
}

function resumoExpansao(colecao, setId, totalCartas) {
  let unicas = 0, copias = 0, wishlist = 0;
  for (const [id, item] of Object.entries(colecao)) {
    if (!id.startsWith(setId + "-")) continue;
    if ((item.qtd || 0) > 0) { unicas += 1; copias += item.qtd; }
    if (item.wish) wishlist += 1;
  }
  return { unicas, copias, wishlist, total: totalCartas, pct: percentual(unicas, totalCartas) };
}

function percentual(tenho, total) {
  if (!total) return 0;
  return Math.round((tenho / total) * 1000) / 10;
}

async function buscarJSON(url) {
  const resposta = await fetch(url);
  const dados = await resposta.json().catch(() => ({}));
  if (!resposta.ok) {
    throw new Error(dados.detail || "Erro ao carregar os dados.");
  }
  return dados;
}

function escapar(texto) {
  return String(texto == null ? "" : texto)
    .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;").replace(/'/g, "&#39;");
}

function avisoCacheVencido(el, vencido) {
  if (!el) return;
  el.hidden = !vencido;
  if (vencido) {
    el.textContent = "A fonte de dados (TCGdex) não respondeu agora; mostrando a última cópia salva.";
  }
}

/* PWA: registra o service worker e oferece instalar o app. */
if ("serviceWorker" in navigator) {
  window.addEventListener("load", () => {
    navigator.serviceWorker.register("/sw.js").catch(() => {});
  });
}

let _promptInstalar = null;
window.addEventListener("beforeinstallprompt", (evento) => {
  evento.preventDefault();
  _promptInstalar = evento;
  mostrarInstalar(true);
});

function mostrarInstalar(comBotao) {
  const caixa = document.getElementById("instalar");
  if (!caixa) return;
  const jaInstalado = window.matchMedia("(display-mode: standalone)").matches
    || window.navigator.standalone === true;
  if (jaInstalado) return;
  caixa.hidden = false;
  const botao = document.getElementById("btn-instalar");
  const texto = document.getElementById("instalar-texto");
  if (comBotao && botao) {
    botao.hidden = false;
    botao.addEventListener("click", async () => {
      if (!_promptInstalar) return;
      _promptInstalar.prompt();
      await _promptInstalar.userChoice.catch(() => {});
      _promptInstalar = null;
      caixa.hidden = true;
    });
  } else if (texto && /iphone|ipad|ipod/i.test(navigator.userAgent)) {
    texto.textContent = "No iPhone: toca em Compartilhar e depois em \u201cAdicionar \u00e0 Tela de In\u00edcio\u201d. Abre igual app, em tela cheia.";
  } else if (texto) {
    texto.textContent = "No menu do navegador, escolhe \u201cInstalar app\u201d ou \u201cAdicionar \u00e0 tela inicial\u201d. Abre igual app, em tela cheia.";
  }
}

window.addEventListener("DOMContentLoaded", () => mostrarInstalar(false));
