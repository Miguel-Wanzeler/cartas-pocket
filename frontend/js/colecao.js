"use strict";

/* Coleção: física (valor em R$) e Pocket (progresso) em seções
   separadas e rotuladas — uma não mistura com a outra. */

async function desenharFisicas() {
  const alvo = document.getElementById("conteudo-fisicas");
  const colecao = lerColecaoFisica();
  const r = resumoFisicas(colecao);
  alvo.innerHTML = `<section class="painel">
    <div class="numero-grande">${escapar(r.unicas)} <span style="font-size:1.1rem">cartas físicas únicas</span></div>
    <p class="sub" style="margin:0">${escapar(r.copias)} cópias no total · ❤️ ${escapar(r.wishlist)} na wishlist · ⇄ ${escapar(r.paraTroca)} pra troca</p>
    <p class="sub" id="colecao-valor-fisico">${r.unicas ? "Calculando valor de referência…" : "Nenhuma carta física marcada ainda."}</p>
    <div class="acoes-conta">
      <a class="botao-secundario botao-link-grande" href="/fisicas.html">Abrir coleção física</a>
      <a class="botao-secundario botao-link-grande" href="/trocas.html">Trocas</a>
    </div>
  </section>`;
  if (!r.unicas) return;
  try {
    const valor = await buscarValorFisico();
    const linha = document.getElementById("colecao-valor-fisico");
    if (!linha) return;
    const cambio = rotuloCambio(valor.cambio);
    linha.textContent = `Valor de referência: ${formatarBRL(valor.total_brl)}` +
      (valor.sem_preco ? ` (${valor.sem_preco} sem preço ainda, fora da conta)` : "") +
      (cambio ? ` · ${cambio}` : "");
  } catch (e) {
    const linha = document.getElementById("colecao-valor-fisico");
    if (linha) linha.textContent = "Valor de referência indisponível agora.";
  }
}

async function iniciar() {
  await iniciarColecaoFisica();
  desenharFisicas();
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
        <td><strong>${escapar(r.unicas)}/${escapar(e.total_cartas)}</strong></td>
        <td>${escapar(r.pct)}%</td>
        <td>${escapar(r.copias)}</td>
        <td>${r.wishlist || "—"}</td>
      </tr>`;
    }).join("");
    const pctGeral = percentual(unicas, totalGeral);
    conteudo.innerHTML = `
      <section class="painel">
        <div class="numero-grande">${escapar(unicas)}/${escapar(totalGeral)} <span style="font-size:1.1rem">(${escapar(pctGeral)}%)</span></div>
        <p class="sub" style="margin:0">cartas únicas na coleção · ${escapar(copias)} cópias no total · ❤️ ${escapar(wishlist)} na wishlist</p>
        <div class="barra"><div style="width:${escapar(pctGeral)}%"></div></div>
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
