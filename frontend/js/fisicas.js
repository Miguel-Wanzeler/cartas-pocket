"use strict";

/* Físicas: busca em todas as expansões físicas + lista de expansões.
   Coleção física é separada da Pocket (ver comum.js). */

let timerBusca = null;

async function desenharResumo() {
  const alvo = document.getElementById("resumo");
  const colecao = lerColecaoFisica();
  const r = resumoFisicas(colecao);
  if (!r.unicas && !r.wishlist) {
    alvo.innerHTML = `<section class="painel">
      <h2>Tua coleção física tá vazia por aqui</h2>
      <p class="sub">Busca uma carta acima ou abre uma expansão e marca com + o que tu tem no fichário. Repetida? Marca "pra troca" e publica em <a href="/trocas.html">Trocas</a>.</p>
    </section>`;
    return;
  }
  alvo.innerHTML = `<section class="painel">
    <p style="margin:.2rem 0"><span class="numero-grande">${escapar(r.unicas)}</span>
      <strong>cartas únicas</strong> · ${escapar(r.copias)} cópias · ❤️ ${escapar(r.wishlist)} na wishlist ·
      ⇄ ${escapar(r.paraTroca)} pra troca</p>
    <p class="sub" id="resumo-valor" style="margin:0">Calculando valor de referência…</p>
    <div class="acoes-conta">
      <a class="botao-secundario botao-link-grande" href="/trocas.html">Publicar repetidas pra troca</a>
      <a class="botao-secundario botao-link-grande" href="/perfil.html">Ver valor no Perfil</a>
    </div>
  </section>`;
  try {
    const valor = await buscarValorFisico();
    const linha = document.getElementById("resumo-valor");
    if (!linha) return;
    const cambio = rotuloCambio(valor.cambio);
    linha.textContent =
      `Valor de referência da coleção: ${formatarBRL(valor.total_brl)}` +
      (valor.sem_preco ? ` (${escapar(valor.sem_preco)} carta(s) ainda sem preço, fora da conta)` : "") +
      (cambio ? ` · ${cambio}` : "");
  } catch (e) {
    const linha = document.getElementById("resumo-valor");
    if (linha) linha.textContent = "Valor de referência indisponível agora.";
  }
}

async function buscar(termo) {
  const resultados = document.getElementById("resultados");
  const contador = document.getElementById("contador");
  if (termo.trim().length < 2) {
    resultados.innerHTML = "";
    contador.textContent = termo.trim()
      ? "Digita pelo menos 2 letras pra buscar." : "";
    return;
  }
  resultados.innerHTML = '<p class="sub">Buscando nas expansões físicas…</p>';
  try {
    const dados = await buscarJSON(
      "/api/fisicas/buscar?q=" + encodeURIComponent(termo.trim()) + "&limite=60");
    const cartas = dados.resultados || [];
    contador.textContent = cartas.length
      ? `${escapar(cartas.length)} carta(s) encontrada(s)${dados.truncado ? " — mostrando as primeiras, refina a busca pra ver o resto" : ""}.`
      : "Nada encontrado com esse termo. Tenta o nome ou o código da carta.";
    resultados.innerHTML = cartas.length
      ? '<div class="grade-cartas">' + cartas.map((c) =>
          cartaoFisicoHTML(c, lerColecaoFisica(), { mostrarExpansao: true })).join("") + "</div>"
      : "";
    ligarControlesFisicos(resultados, () => desenharResumo());
  } catch (erro) {
    contador.textContent = "";
    resultados.innerHTML = `<div class="erro">${escapar(erro.message)}</div>`;
  }
}

function progressoExpansaoFisica(colecao, expansaoId, total) {
  let unicas = 0, copias = 0, wishlist = 0, paraTroca = 0;
  for (const [id, item] of Object.entries(colecao)) {
    if (!id.startsWith(expansaoId + "-")) continue;
    const normal = normalizarItemFisico(item);
    if (normal.qtd > 0) { unicas += 1; copias += normal.qtd; }
    if (normal.wish) wishlist += 1;
    paraTroca += normal.qtd_troca;
  }
  return { unicas, copias, wishlist, paraTroca, pct: percentual(unicas, total) };
}

async function iniciar() {
  await iniciarColecaoFisica();
  desenharResumo();
  const busca = document.getElementById("busca");
  busca.addEventListener("input", () => {
    clearTimeout(timerBusca);
    timerBusca = setTimeout(() => buscar(busca.value), 300);
  });
  const conteudo = document.getElementById("conteudo");
  try {
    const dados = await buscarJSON("/api/fisicas/expansoes");
    avisoCacheVencido(document.getElementById("aviso-cache"), dados.cache_vencido);
    const colecao = lerColecaoFisica();
    // Expansão vazia na fonte ou 100% sem arte publicada (ex.:
    // trainer kits) não entra na lista principal — grade só de
    // placeholder não ajuda ninguém. Página direta continua
    // existindo com aviso honesto e a busca acha as cartas.
    const todas = dados.expansoes || [];
    const semArte = todas.filter((e) => e.arte === "sem_arte").length;
    const expansoes = [...todas]
      .filter((e) => e.arte !== "vazia" && e.arte !== "sem_arte")
      .reverse(); // mais nova primeiro
    if (!expansoes.length) {
      conteudo.innerHTML = '<p class="sub">Nenhuma expansão física publicada pela fonte ainda. Volta daqui a pouco.</p>';
      return;
    }
    conteudo.innerHTML = '<div class="grade-expansoes">' + expansoes.map((e) => {
      const r = progressoExpansaoFisica(colecao, e.id, e.total_cartas);
      const artes = [e.simbolo, e.logo].filter((u) => u && /^https?:\/\//.test(u));
      const simbolo = artes.length
        ? `<img class="simbolo-expansao" loading="lazy" src="${escapar(artes[0])}"${artes[1] ? ` data-fallback="${escapar(artes[1])}"` : ""} alt="">`
        : (e.simbolo ? `<span class="chip">${escapar(e.simbolo)}</span>` : "");
      const progresso = r.unicas || r.wishlist
        ? `<div class="progresso-destaque">${escapar(r.unicas)}/${escapar(e.total_cartas)} <span>(${escapar(r.pct)}%)</span></div>
           <div class="barra"><div style="width:${escapar(r.pct)}%"></div></div>
           <div class="barra-texto">${escapar(r.copias)} cópias na coleção${r.wishlist ? ` · ❤️ ${escapar(r.wishlist)} na wishlist` : ""}${r.paraTroca ? ` · ⇄ ${escapar(r.paraTroca)} pra troca` : ""}</div>`
        : '<div class="barra-texto">Toca pra abrir e marcar tuas cartas.</div>';
      return `<a class="expansao" href="/fisica-expansao.html?id=${encodeURIComponent(e.id)}">
        ${simbolo}
        <h2>${escapar(e.nome)}</h2>
        <div class="meta">${escapar(e.id)} · ${escapar(e.total_cartas)} cartas</div>
        ${progresso}
      </a>`;
    }).join("") + "</div>" + (semArte
      ? `<p class="sub">${escapar(semArte)} expansão(ões) sem arte publicada na fonte (trainer kits, promos e galerias) ficaram fora desta lista — a busca acima continua achando as cartas delas.</p>`
      : "");
  } catch (erro) {
    conteudo.innerHTML = `<div class="erro">${escapar(erro.message)}</div>`;
  }
}

iniciar();
