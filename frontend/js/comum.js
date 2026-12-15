"use strict";
/* Tema visual mora em /js/tema.js (head, antes de pintar, persiste). */
/* Tema: a conta manda. Premium com tema salvo -> cache local +
   aplica (vale em outro dispositivo). Sem Premium -> limpa o cache
   (escolha continua guardada na conta pra renovação) e o padrão
   volta, salvo pré-visualização ativa nesta sessão. */
const PREVIEW_TEMA_SEGUNDOS = 60; // pré-visualização curta, não uso grátis
function previewTemaValido() {
  try {
    const bruto = sessionStorage.getItem("cp-tema-preview");
    if (!bruto) return null;
    const dados = JSON.parse(bruto);
    if (!dados.tema || Date.now() - dados.desde > PREVIEW_TEMA_SEGUNDOS * 1000) {
      sessionStorage.removeItem("cp-tema-preview");
      return null;
    }
    return dados.tema;
  } catch (e) { return null; }
}
function sincronizarTema(eu) {
  try {
    const preview = previewTemaValido();
    if (eu && eu.premium && eu.tema && eu.tema !== "pokebola") {
      localStorage.setItem("cp-tema", eu.tema);
      if (!preview) aplicarTemaVisual(eu.tema);
    } else {
      localStorage.removeItem("cp-tema");
      if (!preview) aplicarTemaVisual("pokebola");
    }
    if (preview) mostrarAvisoPreview(preview, !!(eu && eu.premium));
  } catch (e) {}
}

function mostrarAvisoPreview(tema, premium) {
  if (document.getElementById("aviso-tema-preview")) return;
  const caixa = document.createElement("div");
  caixa.id = "aviso-tema-preview";
  caixa.className = "aviso-tema-preview";
  caixa.setAttribute("role", "status");
  const texto = document.createElement("span");
  texto.textContent = premium
    ? `Pré-visualizando o tema ${tema}. Pra usar de verdade, escolhe ele nos Planos.`
    : `Pré-visualizando o tema ${tema} — temas são Premium. `;
  caixa.appendChild(texto);
  const link = document.createElement("a");
  link.href = "/planos.html";
  link.textContent = premium ? "Escolher nos Planos" : "Ver planos";
  caixa.appendChild(link);
  const sair = document.createElement("button");
  sair.type = "button";
  sair.textContent = "Sair da pré-visualização";
  sair.addEventListener("click", () => {
    try { sessionStorage.removeItem("cp-tema-preview"); } catch (e) {}
    location.href = location.pathname;
  });
  // Expira sozinha: preview é vitrine de 60s, não tema grátis eterno.
  setTimeout(() => {
    try { sessionStorage.removeItem("cp-tema-preview"); } catch (e) {}
    location.href = location.pathname;
  }, PREVIEW_TEMA_SEGUNDOS * 1000);
  caixa.appendChild(sair);
  document.body.appendChild(caixa);
}

/* Pokémon favorito (Premium): o fundo vira SÓ cartas dele — busca
   várias cartas daquele Pokémon no catálogo físico (ex.: Gengar ->
   só cartas do Gengar nas bordas) e esconde o fundo variado do tema.
   Cache local pra aparecer já na abertura; /api/eu confirma depois. */
function _pintarCartasFavorito(imagens) {
  document.querySelectorAll(".favorito-fundo").forEach((e) => e.remove());
  document.body.classList.toggle("favorito-ativo", imagens.length > 0);
  imagens.slice(0, 6).forEach((src, i) => {
    const img = document.createElement("img");
    img.className = "favorito-fundo pos-" + i;
    img.src = src;
    img.alt = "";
    img.setAttribute("aria-hidden", "true");
    document.body.appendChild(img);
  });
}
async function desenharFavorito(favorito) {
  if (!favorito || !favorito.nome) { _pintarCartasFavorito([]); return; }
  let cache = null;
  try { cache = JSON.parse(localStorage.getItem("cp-favorito-cartas") || "null"); } catch {}
  if (cache && cache.nome === favorito.nome && cache.imagens?.length) {
    _pintarCartasFavorito(cache.imagens);
    return;
  }
  _pintarCartasFavorito(favorito.imagem ? [favorito.imagem] : []);
  try {
    const dados = await buscarJSON("/api/fisicas/buscar?q=" +
      encodeURIComponent(favorito.nome) + "&limite=60");
    const alvo = favorito.nome.toLowerCase();
    const imagens = [...new Set((dados.resultados || [])
      .filter((c) => c.imagem &&
        (c.nome || "").toLowerCase().startsWith(alvo))
      .map((c) => c.imagem))].slice(0, 6);
    if (imagens.length) {
      localStorage.setItem("cp-favorito-cartas",
        JSON.stringify({ nome: favorito.nome, imagens }));
      _pintarCartasFavorito(imagens);
    }
  } catch (e) { /* fica a carta escolhida */ }
}
try { desenharFavorito(JSON.parse(localStorage.getItem("cp-favorito") || "null")); } catch {}
/* Cartas Pocket — utilidades compartilhadas.
   Coleção: logado, mora na nuvem (conta); deslogado, no localStorage.
   No primeiro login a coleção local é mesclada na conta sem perder nada
   (quantidade fica a maior, wishlist é OU) e o local é limpo.
   Formato: { "A1-001": {"qtd": 2, "wish": false}, ... } */

const CHAVE_COLECAO = "cartas-pocket-colecao";
/* Coleção FÍSICA mora separada da Pocket (chave própria, API própria):
   { "sv03-001": {"qtd":2,"qtd_troca":1,"wish":false,
                  "condicao":"NM","idioma":"pt"}, ... } */
const CHAVE_COLECAO_FISICA = "cartas-pocket-colecao-fisica";

const CONDICOES = ["NM", "SP", "MP", "HP"];
const ROTULOS_CONDICAO = {
  NM: "NM · quase perfeita", SP: "SP · pouco jogada",
  MP: "MP · jogada", HP: "HP · bem jogada",
};
const IDIOMAS = ["pt", "en", "ja", "es", "de", "fr", "it", "ko", "zh"];
const ROTULOS_IDIOMA = {
  pt: "PT · português", en: "EN · inglês", ja: "JP · japonês",
  es: "ES · espanhol", de: "DE · alemão", fr: "FR · francês",
  it: "IT · italiano", ko: "KO · coreano", zh: "ZH · chinês",
};

function rotuloCondicao(condicao) {
  return ROTULOS_CONDICAO[condicao] || condicao || "condição não informada";
}
function rotuloIdioma(idioma) {
  return ROTULOS_IDIOMA[idioma] || idioma || "idioma não informado";
}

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
let _eu = null;        // {logado,email,tem_senha,premium,premium_ate}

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
  if (!resposta.ok) {
    const erro = new Error(dados.detail || "Erro ao falar com o servidor.");
    erro.status = resposta.status;
    erro.reautenticacao = resposta.headers.get("X-Reautenticacao");
    throw erro;
  }
  return dados;
}

/* Chamar no início de cada página: descobre se está logado, carrega a
   coleção certa e desenha o estado da conta no cabeçalho. */
async function iniciarColecao() {
  if (_colecao) return _colecao;
  try {
    const eu = await buscarJSON("/api/eu");
    _eu = eu;
    sincronizarTema(eu);
    if (eu.premium && eu.favorito) {
      localStorage.setItem("cp-favorito", JSON.stringify(eu.favorito));
      desenharFavorito(eu.favorito);
    } else {
      localStorage.removeItem("cp-favorito");
      localStorage.removeItem("cp-favorito-cartas");
      desenharFavorito(null);
    }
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
      /* Física: mesmo padrão de mescla, mas isolado — se a API física
         falhar, a Pocket continua funcionando e o local físico fica
         guardado pra mesclar no próximo login (nada se perde). */
      try {
        const localFisica = lerLocalFisica();
        if (Object.keys(localFisica).length) {
          const mescladaF = await enviarJSON(
            "/api/fisicas/colecao/mesclar", "POST",
            { itens: itensFisicosParaAPI(localFisica) });
          _colecaoFisica = normalizarColecaoFisica(mescladaF.itens);
          localStorage.removeItem(CHAVE_COLECAO_FISICA);
        } else {
          _colecaoFisica = normalizarColecaoFisica(
            (await buscarJSON("/api/fisicas/colecao")).itens);
        }
        _fisicaNaNuvem = true;
      } catch (e) { /* física cai para o local, sem quebrar a Pocket */ }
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

function usuarioAtual() { return _eu; }

function formatarPontos(n) {
  return Number(n || 0).toLocaleString("pt-BR");
}

function formatarData(epochSegundos) {
  if (!epochSegundos) return "";
  return new Date(epochSegundos * 1000).toLocaleDateString("pt-BR",
    { day: "2-digit", month: "2-digit", year: "numeric" });
}

/* Imagem de carta que falhou vira aviso honesto (onerror inline é
   bloqueado pelo CSP script-src 'self', então é listener de verdade). */
document.addEventListener("error", (evento) => {
  const img = evento.target;
  if (!img || img.tagName !== "IMG") return;
  // low.webp falhou: tenta high.webp antes de desistir.
  if (img.dataset.fallback && img.src !== img.dataset.fallback) {
    img.src = img.dataset.fallback;
    delete img.dataset.fallback;
    return;
  }
  // Arte em português que a fonte não publicou (404 em /pt/ ou
  // /pt-br/): tenta a mesma carta em inglês antes do placeholder.
  if (!img.dataset.tentouEn
      && /^https:\/\/assets\.tcgdex\.net\/pt(-br)?\//.test(img.src)) {
    img.dataset.tentouEn = "1";
    img.src = img.src.replace(
      /^https:\/\/assets\.tcgdex\.net\/pt(-br)?\//,
      "https://assets.tcgdex.net/en/");
    return;
  }
  if (img.closest(".carta, .bolso, .expansao, .favorito-perfil, .resultados-favorito")) {
    const aviso = document.createElement("div");
    aviso.className = "detalhe sem-imagem";
    aviso.textContent = img.alt ? img.alt.replace(/^Carta /, "") : "imagem ainda não publicada";
    img.replaceWith(aviso);
  }
}, true);

/* ============ Cartas FÍSICAS: coleção, preço e controles ============
   Separado da Pocket em tudo: chave local, API e valor em R$ (preço de
   referência de mercado, nunca pontuação). Deslogado mora no
   localStorage; logado, na nuvem, com mescla no login (ver
   iniciarColecao). */

let _colecaoFisica = null;   // cache em memória da coleção física ativa
let _fisicaNaNuvem = false;  // true só se a API física respondeu logado

function normalizarItemFisico(item) {
  const bruto = (item && typeof item === "object") ? item : {};
  const qtd = Math.max(0, Math.min(999, bruto.qtd | 0));
  return {
    qtd,
    qtd_troca: Math.max(0, Math.min(qtd, bruto.qtd_troca | 0)),
    wish: !!bruto.wish,
    condicao: CONDICOES.includes(bruto.condicao) ? bruto.condicao : "NM",
    idioma: IDIOMAS.includes(bruto.idioma) ? bruto.idioma
      : ({ jp: "ja", "pt-br": "pt", "en-us": "en" })[bruto.idioma] || "pt",
  };
}

/* Aceita o mapa local {id: item} e a lista da API
   [{carta_id, condicao, idioma, qtd, qtd_troca, wish}]. A API guarda
   uma linha por carta+condição+idioma; aqui a tela usa um item por
   carta, então linhas da mesma carta somam (wish é OU) e vale a
   condição/idioma da linha com mais cópias. */
function normalizarColecaoFisica(itens) {
  const limpa = {};
  const pares = Array.isArray(itens)
    ? itens.map((item) => [item && item.carta_id, item])
    : (itens && typeof itens === "object" ? Object.entries(itens) : []);
  for (const [id, item] of pares) {
    if (!id) continue;
    const normal = normalizarItemFisico(item);
    const atual = limpa[id];
    if (!atual) { limpa[id] = normal; continue; }
    const principal = normal.qtd > atual.qtd ? normal : atual;
    limpa[id] = normalizarItemFisico({
      qtd: atual.qtd + normal.qtd,
      qtd_troca: atual.qtd_troca + normal.qtd_troca,
      wish: atual.wish || normal.wish,
      condicao: principal.condicao,
      idioma: principal.idioma,
    });
  }
  return limpa;
}

function itensFisicosParaAPI(colecao) {
  return Object.entries(colecao || {}).map(([carta_id, item]) =>
    Object.assign({ carta_id }, normalizarItemFisico(item)));
}

/* Valor da coleção física (logado o servidor usa a conta; deslogado,
   os itens enviados). */
function buscarValorFisico() {
  return enviarJSON("/api/fisicas/valor", "POST",
    { itens: itensFisicosParaAPI(lerColecaoFisica()) });
}

function lerLocalFisica() {
  try {
    return normalizarColecaoFisica(
      JSON.parse(localStorage.getItem(CHAVE_COLECAO_FISICA) || "{}"));
  } catch (e) {
    return {};
  }
}

function salvarLocalFisica(colecao) {
  const limpa = {};
  for (const [id, item] of Object.entries(colecao)) {
    const normal = normalizarItemFisico(item);
    if (normal.qtd > 0 || normal.wish) limpa[id] = normal;
  }
  try {
    localStorage.setItem(CHAVE_COLECAO_FISICA, JSON.stringify(limpa));
  } catch (e) { /* navegador sem espaço/permissão: segue em memória */ }
}

/* Chamar nas páginas físicas/trocas/perfil: garante login descoberto e
   coleção física carregada (nuvem com mescla, ou local). */
async function iniciarColecaoFisica() {
  await iniciarColecao();
  if (!_colecaoFisica) _colecaoFisica = lerLocalFisica();
  return _colecaoFisica;
}

function lerColecaoFisica() {
  return _colecaoFisica || lerLocalFisica();
}

function itemFisico(colecao, id) {
  return normalizarItemFisico(colecao ? colecao[id] : null);
}

function _persistirFisico(id, anterior) {
  const item = itemFisico(_colecaoFisica, id);
  if (_usuario && _fisicaNaNuvem) {
    const enviar = () => enviarJSON("/api/fisicas/colecao", "PUT",
      Object.assign({ carta_id: id }, item));
    const promessa = (anterior
        && (anterior.condicao !== item.condicao
            || anterior.idioma !== item.idioma))
      ? enviarJSON("/api/fisicas/colecao", "PUT", {
          carta_id: id, condicao: anterior.condicao,
          idioma: anterior.idioma, qtd: 0, qtd_troca: 0, wish: false,
        }).then(enviar)
      : enviar();
    promessa.catch((erro) => {
      salvarLocalFisica(_colecaoFisica);
      if (erro && erro.message && !/fetch|network/i.test(erro.message)) {
        mostrarErroFlutuante(erro.message);
      }
    });
  } else {
    salvarLocalFisica(_colecaoFisica);
  }
}

/* Aviso de erro que aparece em qualquer página (ex.: wishlist cheia). */
function mostrarErroFlutuante(mensagem) {
  let caixa = document.getElementById("erro-flutuante");
  if (!caixa) {
    caixa = document.createElement("div");
    caixa.id = "erro-flutuante";
    caixa.className = "erro erro-flutuante";
    caixa.setAttribute("role", "alert");
    document.body.appendChild(caixa);
  }
  caixa.textContent = mensagem;
  caixa.hidden = false;
  clearTimeout(caixa._timer);
  caixa._timer = setTimeout(() => { caixa.hidden = true; }, 6000);
}

/* Aplica um pedaço do item ({qtd}, {qtd_troca}, {wish}, {condicao},
   {idioma}) com os limites certos: troca nunca passa do que tem. */
function definirItemFisico(id, mudanca) {
  _colecaoFisica = lerColecaoFisica();
  const anterior = itemFisico(_colecaoFisica, id);
  const item = normalizarItemFisico(Object.assign({}, anterior, mudanca));
  _colecaoFisica[id] = item;
  _persistirFisico(id, anterior);
  return item;
}

function resumoFisicas(colecao) {
  let unicas = 0, copias = 0, wishlist = 0, paraTroca = 0;
  for (const item of Object.values(colecao || {})) {
    const normal = normalizarItemFisico(item);
    if (normal.qtd > 0) { unicas += 1; copias += normal.qtd; }
    if (normal.wish) wishlist += 1;
    paraTroca += normal.qtd_troca;
  }
  return { unicas, copias, wishlist, paraTroca };
}

/* Dinheiro: null/ausente é "sem preço ainda", nunca R$ 0 inventado. */
function formatarBRL(valor) {
  if (valor == null || !isFinite(Number(valor))) return "sem preço ainda";
  return Number(valor).toLocaleString("pt-BR",
    { style: "currency", currency: "BRL" });
}

function formatarMoeda(valor, moeda) {
  if (valor == null || !isFinite(Number(valor))) return null;
  return Number(valor).toLocaleString("pt-BR",
    { style: "currency", currency: moeda });
}

/* Câmbio sempre rotulado: de onde veio e de quando é. */
function rotuloCambio(cambio) {
  if (!cambio || typeof cambio !== "object") return "";
  const taxa = (valor) => (valor && typeof valor === "object")
    ? valor.taxa : valor;
  const partes = [];
  if (taxa(cambio.eur_brl) != null && isFinite(Number(taxa(cambio.eur_brl)))) {
    partes.push("€ 1 = " + formatarBRL(taxa(cambio.eur_brl)));
  }
  if (taxa(cambio.usd_brl) != null && isFinite(Number(taxa(cambio.usd_brl)))) {
    partes.push("US$ 1 = " + formatarBRL(taxa(cambio.usd_brl)));
  }
  if (!partes.length) return "";
  const detalhe = [cambio.eur_brl, cambio.usd_brl]
    .find((valor) => valor && typeof valor === "object" && valor.taxa != null);
  const data = cambio.data || (detalhe && detalhe.data);
  const fonte = cambio.fonte || (detalhe && detalhe.fonte);
  let texto = "Câmbio de referência: " + partes.join(" · ");
  if (data) texto += " (" + data + ")";
  if (fonte) texto += " · fonte: " + fonte;
  return texto;
}

/* Aceita epoch em segundos ou texto ISO, como a API mandar. */
function formatarDataHora(valor) {
  if (!valor) return "";
  const data = typeof valor === "number"
    ? new Date(valor * 1000) : new Date(valor);
  if (isNaN(data.getTime())) return String(valor);
  return data.toLocaleDateString("pt-BR",
    { day: "2-digit", month: "2-digit", year: "numeric" });
}

function imagemCartaHTML(carta) {
  const url = carta.imagem_pequena || carta.imagem;
  const nome = carta.nome || carta.id || "";
  if (!url) return `<div class="detalhe sem-imagem">${escapar(nome)}<br><span>imagem ainda não publicada</span></div>`;
  const fallback = carta.imagem && carta.imagem !== url
    ? ` data-fallback="${escapar(carta.imagem)}"` : "";
  return `<img loading="lazy" src="${escapar(url)}"${fallback} alt="Carta ${escapar(nome)}">`;
}

/* Cartão de carta física com todos os controles. Todo dado externo
   passa por escapar(); os listeners são ligados depois, sem inline. */
function cartaoFisicoHTML(carta, colecao, opcoes) {
  const opts = opcoes || {};
  const item = itemFisico(colecao, carta.id);
  const tenho = item.qtd > 0;
  const opcoesCondicao = CONDICOES.map((c) =>
    `<option value="${c}"${item.condicao === c ? " selected" : ""}>${c}</option>`).join("");
  const opcoesIdioma = IDIOMAS.map((i) =>
    `<option value="${i}"${item.idioma === i ? " selected" : ""}>${escapar(ROTULOS_IDIOMA[i].split(" ")[0])}</option>`).join("");
  const expansao = opts.mostrarExpansao && carta.expansao
    ? `<div class="detalhe">${carta.expansao_id
        ? `<a href="/fisica-expansao.html?id=${encodeURIComponent(carta.expansao_id)}">${escapar(carta.expansao)}</a>`
        : escapar(carta.expansao)}</div>`
    : "";
  return `<article class="carta carta-fisica ${tenho ? "tenho" : "nao-tenho"}" data-id="${escapar(carta.id)}">
    ${imagemCartaHTML(carta)}
    <div class="nome">${escapar(carta.nome || carta.id)}</div>
    <div class="detalhe">#${escapar(carta.numero || "—")}${carta.raridade ? " · " + escapar(rotuloRaridade(carta.raridade)) : ""}</div>
    ${expansao}
    <div class="quantidade" role="group" aria-label="Quantidade que tenho de ${escapar(carta.nome || carta.id)}">
      <button type="button" class="qtd-btn" data-fisica="menos" aria-label="Diminuir quantidade">−</button>
      <span class="qtd-valor" data-fisica-qtd>${escapar(item.qtd)}</span>
      <button type="button" class="qtd-btn" data-fisica="mais" aria-label="Aumentar quantidade">+</button>
    </div>
    <div class="linha-troca">
      <span>Pra troca</span>
      <button type="button" class="qtd-btn qtd-btn-pequeno" data-fisica="troca-menos" aria-label="Diminuir quantidade pra troca">−</button>
      <span class="qtd-valor" data-fisica-troca>${escapar(item.qtd_troca)}</span>
      <button type="button" class="qtd-btn qtd-btn-pequeno" data-fisica="troca-mais" aria-label="Aumentar quantidade pra troca">+</button>
    </div>
    <div class="linha-selects">
      <label>Condição
        <select data-fisica="condicao" aria-label="Condição da carta">${opcoesCondicao}</select>
      </label>
      <label>Idioma
        <select data-fisica="idioma" aria-label="Idioma da carta">${opcoesIdioma}</select>
      </label>
    </div>
    <button type="button" class="botao-wish ${item.wish ? "ativo" : ""}" data-fisica="wish">
      ${item.wish ? "❤️ Na wishlist" : "🤍 Wishlist"}
    </button>
    <button type="button" class="botao-preco" data-fisica="preco" aria-expanded="false">Ver preço de referência</button>
    <div class="preco-carta" data-fisica-preco hidden></div>
  </article>`;
}

const _precosFisicos = new Map();

async function mostrarPrecoFisico(cartao, id) {
  const caixa = cartao.querySelector("[data-fisica-preco]");
  const botao = cartao.querySelector('[data-fisica="preco"]');
  if (!caixa.hidden) {
    caixa.hidden = true;
    botao.setAttribute("aria-expanded", "false");
    botao.textContent = "Ver preço de referência";
    return;
  }
  caixa.hidden = false;
  botao.setAttribute("aria-expanded", "true");
  botao.textContent = "Esconder preço";
  caixa.innerHTML = '<p class="detalhe">Buscando preço…</p>';
  try {
    if (!_precosFisicos.has(id)) {
      _precosFisicos.set(id, await buscarJSON(
        "/api/fisicas/carta/" + encodeURIComponent(id)));
    }
    const carta = _precosFisicos.get(id);
    const preco = (carta && carta.preco) || {};
    const eur = formatarMoeda(preco.cardmarket_eur, "EUR");
    const usd = formatarMoeda(preco.tcgplayer_usd, "USD");
    const brl = preco.brl != null ? preco.brl : preco.brl_estimado;
    const linhas = [];
    if (brl != null) {
      linhas.push(`<div class="preco-brl">${escapar(formatarBRL(brl))}</div>`);
    } else {
      linhas.push('<div class="preco-brl sem-preco">sem preço ainda</div>');
    }
    if (eur) linhas.push(`<div class="detalhe">Cardmarket: ${escapar(eur)}</div>`);
    if (usd) linhas.push(`<div class="detalhe">TCGplayer: ${escapar(usd)}</div>`);
    if (preco.fonte || preco.brl_fonte) {
      linhas.push(`<div class="detalhe">Fonte: ${escapar(preco.brl_fonte || preco.fonte)}</div>`);
    }
    if (preco.aviso) {
      linhas.push(`<div class="detalhe">${escapar(preco.aviso)}</div>`);
    }
    if (preco.atualizado_em) {
      linhas.push(`<div class="detalhe">Atualizado em ${escapar(formatarDataHora(preco.atualizado_em))}</div>`);
    }
    const cambio = rotuloCambio(preco.cambio);
    if (cambio) linhas.push(`<div class="detalhe">${escapar(cambio)}</div>`);
    linhas.push('<div class="detalhe">Preço de referência de mercado, não é garantia de venda.</div>');
    if (carta.links_brasil) {
      linhas.push(`<div class="detalhe">Preço no Brasil: <a href="${escapar(carta.links_brasil.liga)}" target="_blank" rel="noopener noreferrer">ver na LigaPokémon</a> · <a href="${escapar(carta.links_brasil.myp)}" target="_blank" rel="noopener noreferrer">ver na MYP Cards</a></div>`);
    }
    caixa.innerHTML = linhas.join("");
  } catch (erro) {
    _precosFisicos.delete(id);
    caixa.innerHTML = `<p class="detalhe">${escapar(erro.message || "Preço indisponível agora.")}</p>`;
  }
}

/* Liga os controles de todos os cartões físicos dentro de `raiz`.
   Atualiza o próprio cartão no lugar (sem redesenhar a grade) e avisa
   a página via aoMudar(id, item) pra ela atualizar resumos. */
function ligarControlesFisicos(raiz, aoMudar) {
  for (const cartao of raiz.querySelectorAll(".carta-fisica")) {
    const id = cartao.dataset.id;
    const refletir = (item) => {
      cartao.classList.toggle("tenho", item.qtd > 0);
      cartao.classList.toggle("nao-tenho", item.qtd === 0);
      cartao.querySelector("[data-fisica-qtd]").textContent = item.qtd;
      cartao.querySelector("[data-fisica-troca]").textContent = item.qtd_troca;
      const wish = cartao.querySelector('[data-fisica="wish"]');
      wish.classList.toggle("ativo", item.wish);
      wish.textContent = item.wish ? "❤️ Na wishlist" : "🤍 Wishlist";
      if (aoMudar) aoMudar(id, item);
    };
    for (const botao of cartao.querySelectorAll("button[data-fisica]")) {
      botao.addEventListener("click", () => {
        const atual = itemFisico(lerColecaoFisica(), id);
        const acao = botao.dataset.fisica;
        if (acao === "preco") { mostrarPrecoFisico(cartao, id); return; }
        if (acao === "mais") refletir(definirItemFisico(id, { qtd: atual.qtd + 1 }));
        else if (acao === "menos") refletir(definirItemFisico(id, { qtd: atual.qtd - 1 }));
        else if (acao === "troca-mais") {
          refletir(definirItemFisico(id, {
            qtd: Math.max(atual.qtd, atual.qtd_troca + 1),
            qtd_troca: atual.qtd_troca + 1,
          }));
        } else if (acao === "troca-menos") {
          refletir(definirItemFisico(id, { qtd_troca: atual.qtd_troca - 1 }));
        } else if (acao === "wish") {
          refletir(definirItemFisico(id, { wish: !atual.wish }));
        }
      });
    }
    for (const select of cartao.querySelectorAll("select[data-fisica]")) {
      select.addEventListener("change", () => {
        refletir(definirItemFisico(id, { [select.dataset.fisica]: select.value }));
      });
    }
  }
}
