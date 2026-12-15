"use strict";
/* Fichário público 3×3: bolso vazio = falta. Sem contato do dono. */
let _faltantes = [];

async function iniciar() {
  // Token no fragmento (#t=, não vai pra log); ?t= antigo ainda aceito.
  const token = new URLSearchParams(location.hash.replace(/^#/, "")).get("t")
    || new URLSearchParams(location.search).get("t") || "";
  if (token) history.replaceState(null, "", location.pathname);
  const erro = document.getElementById("erro");
  try {
    const dados = await buscarJSON(
      "/api/ficharios/publico/" + encodeURIComponent(token));
    document.getElementById("titulo").textContent = dados.titulo;
    const cartas = dados.expansao.cartas || [];
    const itens = dados.itens || {};
    const tenho = cartas.filter((c) => (itens[c.id] || {}).qtd > 0).length;
    document.getElementById("resumo").textContent =
      `${dados.expansao.nome || dados.expansao_id}: ${tenho}/${cartas.length} cartas no fichário. Bolso vazio é o que falta.`;
    _faltantes = cartas.filter((c) => !((itens[c.id] || {}).qtd > 0));
    const paginas = [];
    for (let i = 0; i < cartas.length; i += 9) {
      const bolsos = cartas.slice(i, i + 9).map((carta) => {
        const item = itens[carta.id] || { qtd: 0, wish: false, qtd_troca: 0 };
        if (!(item.qtd > 0)) {
          return `<div class="bolso vazio"><div class="detalhe">#${escapar(carta.numero || "—")}</div><div class="nome">${escapar(carta.nome || carta.id)}</div><div class="detalhe">falta${item.wish ? " · ❤️ wishlist" : ""}</div></div>`;
        }
        return `<div class="bolso tenho">${imagemCartaHTML(carta)}<div class="nome">${escapar(carta.nome || carta.id)}</div><div class="detalhe">#${escapar(carta.numero || "—")} · ×${escapar(item.qtd)}${item.qtd_troca ? ` · ⇄ ${escapar(item.qtd_troca)} pra troca` : ""}</div></div>`;
      }).join("");
      paginas.push(`<section class="pagina-fichario"><h2 class="titulo-secao">Página ${i / 9 + 1}</h2><div class="grade-fichario">${bolsos}</div></section>`);
    }
    document.getElementById("paginas").innerHTML =
      paginas.join("") || '<p class="sub">Expansão sem cartas na fonte ainda.</p>';
  } catch (e) {
    erro.textContent = e.message;
    erro.hidden = false;
    document.getElementById("resumo").textContent = "";
  }
}

document.getElementById("copiar-checklist").addEventListener("click", async () => {
  const texto = _faltantes.map((c) => `[ ] #${c.numero || "—"} ${c.nome || c.id}`).join("\n");
  try {
    await navigator.clipboard.writeText(texto || "Nada faltando. 💀");
    mostrarErroFlutuante("Checklist copiada.");
  } catch (e) { mostrarErroFlutuante("Não deu pra copiar neste navegador."); }
});
document.getElementById("imprimir").addEventListener("click", () => window.print());
iniciar();
