"use strict";

async function iniciar() {
  await iniciarColecao();
  const conteudo = document.getElementById("conteudo");
  try {
    const dados = await buscarJSON("/api/expansoes");
    avisoCacheVencido(document.getElementById("aviso-cache"), dados.cache_vencido);
    const colecao = lerColecao();
    const expansoes = [...dados.expansoes].reverse(); // mais nova primeiro
    conteudo.innerHTML = '<div class="grade-expansoes">' + expansoes.map((e) => {
      const r = resumoExpansao(colecao, e.id, e.total_cartas);
      return `<a class="expansao" href="/expansao.html?id=${encodeURIComponent(e.id)}">
        <h2>${escapar(e.nome)}</h2>
        <div class="meta">${escapar(e.id)} · ${e.total_cartas} cartas</div>
        <div class="progresso-destaque">${r.unicas}/${e.total_cartas} <span>(${r.pct}%)</span></div>
        <div class="barra"><div style="width:${r.pct}%"></div></div>
        <div class="barra-texto">${r.copias} cópias na coleção${r.wishlist ? ` · ❤️ ${r.wishlist} na wishlist` : ""}</div>
      </a>`;
    }).join("") + "</div>";
  } catch (erro) {
    conteudo.innerHTML = `<div class="erro">${escapar(erro.message)}</div>`;
  }
}

iniciar();
