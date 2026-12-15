"use strict";

async function iniciar() {
  await iniciarColecao();
  const conteudo = document.getElementById("conteudo");
  try {
    const dados = await buscarJSON("/api/expansoes");
    avisoCacheVencido(document.getElementById("aviso-cache"), dados.cache_vencido);
    const colecao = lerColecao();
    let unicas = 0, copias = 0, wishlist = 0, totalGeral = 0;
    const linhas = [...dados.expansoes].reverse().map((e) => {
      const r = resumoExpansao(colecao, e.id, e.total_cartas);
      unicas += r.unicas; copias += r.copias; wishlist += r.wishlist; totalGeral += e.total_cartas;
      return `<tr>
        <td><a href="/expansao.html?id=${encodeURIComponent(e.id)}" style="color:#d95f26">${escapar(e.nome)}</a></td>
        <td><strong>${r.unicas}/${e.total_cartas}</strong></td>
        <td>${r.pct}%</td>
        <td>${r.copias}</td>
        <td>${r.wishlist || "—"}</td>
      </tr>`;
    }).join("");
    const pctGeral = percentual(unicas, totalGeral);
    conteudo.innerHTML = `
      <section class="painel">
        <div class="numero-grande">${unicas}/${totalGeral} <span style="font-size:1.1rem">(${pctGeral}%)</span></div>
        <p class="sub" style="margin:0">cartas únicas na coleção · ${copias} cópias no total · ❤️ ${wishlist} na wishlist</p>
        <div class="barra"><div style="width:${pctGeral}%"></div></div>
      </section>
      <section class="painel">
        <h2>Progresso por expansão</h2>
        <table><thead><tr><th>Expansão</th><th>Progresso</th><th>%</th><th>Cópias</th><th>Wishlist</th></tr></thead>
        <tbody>${linhas}</tbody></table>
      </section>`;
  } catch (erro) {
    conteudo.innerHTML = `<div class="erro">${escapar(erro.message)}</div>`;
  }
}

iniciar();
