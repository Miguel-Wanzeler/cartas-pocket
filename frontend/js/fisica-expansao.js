"use strict";

/* Expansão física: grade com qtd +/-, condição, idioma, wishlist,
   qtd pra troca e preço de referência ao tocar (ver comum.js). */

const setIdFisico = new URLSearchParams(location.search).get("id") || "";
let expansaoFisica = null;

function normalizarTexto(texto) {
  return String(texto || "").normalize("NFD")
    .replace(/[\u0300-\u036f]/g, "").toLowerCase();
}

function desenharResumoExpansao() {
  const alvo = document.getElementById("resumo");
  if (!expansaoFisica) return;
  const colecao = lerColecaoFisica();
  let unicas = 0, copias = 0, wishlist = 0, paraTroca = 0;
  for (const carta of expansaoFisica.cartas) {
    const item = itemFisico(colecao, carta.id);
    if (item.qtd > 0) { unicas += 1; copias += item.qtd; }
    if (item.wish) wishlist += 1;
    paraTroca += item.qtd_troca;
  }
  const total = expansaoFisica.total_cartas || expansaoFisica.cartas.length;
  const pct = percentual(unicas, total);
  alvo.innerHTML = `<section class="painel">
    <p style="margin:.2rem 0"><span class="numero-grande">${escapar(unicas)}/${escapar(total)}</span>
      <strong>(${escapar(pct)}%)</strong> · faltam <strong>${Math.max(0, total - unicas)}</strong> ·
      ${escapar(copias)} cópias · ❤️ ${escapar(wishlist)} na wishlist · ⇄ ${paraTroca} pra troca</p>
    <div class="barra"><div style="width:${escapar(pct)}%"></div></div>
    ${paraTroca ? '<p class="sub" style="margin:.6rem 0 0">Tem repetida marcada: <a href="/trocas.html">publica pra troca</a>.</p>' : ""}
  </section>`;
}

function desenharCartasFisicas() {
  const colecao = lerColecaoFisica();
  const busca = normalizarTexto(document.getElementById("busca").value.trim());
  const filtro = document.getElementById("filtro-colecao").value;
  const visiveis = expansaoFisica.cartas.filter((c) => {
    if (busca && !normalizarTexto(c.nome).includes(busca)
        && !String(c.numero || "").toLowerCase().includes(busca)
        && !normalizarTexto(c.id).includes(busca)) return false;
    const item = itemFisico(colecao, c.id);
    if (filtro === "tenho" && item.qtd === 0) return false;
    if (filtro === "falta" && item.qtd > 0) return false;
    if (filtro === "wishlist" && !item.wish) return false;
    if (filtro === "troca" && item.qtd_troca === 0) return false;
    return true;
  });
  document.getElementById("contador").textContent =
    `Mostrando ${escapar(visiveis.length)} de ${escapar(expansaoFisica.cartas.length)} cartas`;
  const conteudo = document.getElementById("conteudo");
  conteudo.innerHTML = visiveis.length
    ? '<div class="grade-cartas">' + visiveis.map((c) =>
        cartaoFisicoHTML(c, colecao)).join("") + "</div>"
    : '<p class="sub">Nenhuma carta com esse filtro.</p>';
  ligarControlesFisicos(conteudo, () => desenharResumoExpansao());
}

async function iniciar() {
  await iniciarColecaoFisica();
  const conteudo = document.getElementById("conteudo");
  if (!setIdFisico) {
    conteudo.innerHTML = '<div class="erro">Faltou o id da expansão na URL. <a href="/fisicas.html">Volta pra lista de expansões físicas</a>.</div>';
    return;
  }
  try {
    expansaoFisica = await buscarJSON(
      "/api/fisicas/expansoes/" + encodeURIComponent(setIdFisico));
    expansaoFisica.cartas = expansaoFisica.cartas || [];
    avisoCacheVencido(document.getElementById("aviso-cache"),
      expansaoFisica.cache_vencido);
    if (expansaoFisica.aviso_dados) {
      const aviso = document.getElementById("aviso-cache");
      aviso.textContent = expansaoFisica.aviso_dados;
      aviso.hidden = false;
    }
    if (!expansaoFisica.cartas.length) {
      conteudo.innerHTML = '<div class="erro">A fonte de dados ainda não publicou as cartas desta expansão. Volta daqui a pouco.</div>';
      document.getElementById("subtitulo").textContent = "";
      return;
    }
    document.title = `${expansaoFisica.nome || expansaoFisica.id} (física) — Cartas Pocket`;
    document.getElementById("titulo").textContent = expansaoFisica.nome || expansaoFisica.id;
    document.getElementById("subtitulo").textContent =
      `${escapar(expansaoFisica.id)} · ${expansaoFisica.total_cartas || expansaoFisica.cartas.length} cartas físicas. ` +
      "Usa +/− pra marcar quantas tu tem, ajusta condição e idioma, ❤️ pra wishlist, ⇄ pra repetida de troca e toca em preço pra ver a referência.";
    for (const id of ["busca", "filtro-colecao"]) {
      document.getElementById(id).addEventListener("input", desenharCartasFisicas);
    }
    desenharResumoExpansao();
    desenharCartasFisicas();
  } catch (erro) {
    conteudo.innerHTML = `<div class="erro">${escapar(erro.message)}</div>`;
    document.getElementById("subtitulo").textContent = "";
  }
}

iniciar();
