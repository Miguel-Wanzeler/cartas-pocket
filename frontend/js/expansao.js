"use strict";

const setId = new URLSearchParams(location.search).get("id") || "";
let expansao = null;

function normalizar(texto) {
  return String(texto || "").normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase();
}

function desenharValeAbrir() {
  const painel = document.getElementById("vale-abrir");
  const corpo = document.getElementById("vale-abrir-corpo");
  const colecao = lerColecao();
  const cartas = expansao.cartas;
  const faltam = cartas.filter((c) => itemDaCarta(colecao, c.id).qtd === 0);
  const r = resumoExpansao(colecao, expansao.id, cartas.length);

  const porRaridade = new Map();
  for (const c of cartas) {
    const chave = c.raridade || "Não informada";
    if (!porRaridade.has(chave)) porRaridade.set(chave, { total: 0, faltam: 0 });
    const linha = porRaridade.get(chave);
    linha.total += 1;
    if (itemDaCarta(colecao, c.id).qtd === 0) linha.faltam += 1;
  }
  const linhas = [...porRaridade.entries()]
    .sort((a, b) => b[1].faltam - a[1].faltam)
    .map(([raridade, v]) => `<tr><td>${escapar(rotuloRaridade(raridade))}</td><td>${escapar(v.faltam)} de ${escapar(v.total)} faltando</td></tr>`)
    .join("");

  // Estimativa simples e transparente: se cada carta do pacote fosse sorteada
  // uniformemente entre as cartas da expansão, a chance de pelo menos 1 nova
  // num pacote de 5 seria 1 - (tenho/total)^5. O jogo real sorteia por
  // raridade/pacote, então isto é só uma leitura grosseira, não a
  // probabilidade oficial.
  const fracaoTenho = cartas.length ? (cartas.length - faltam.length) / cartas.length : 0;
  const chanceNova = Math.round((1 - Math.pow(fracaoTenho, 5)) * 100);

  let leitura;
  if (faltam.length === 0) leitura = "Expansão completa! 🎉 Abrir mais pacote aqui é só por cópia extra.";
  else if (chanceNova >= 70) leitura = "Vale abrir: a maior parte do que sair tende a ser carta nova pra ti.";
  else if (chanceNova >= 35) leitura = "Meio-termo: ainda sai carta nova, mas repetida já aparece bastante.";
  else leitura = "Pouco vale: quase tudo que sair tende a ser repetida. Guarda a ampulheta pra outra expansão.";

  corpo.innerHTML = `
    <p style="margin:.2rem 0"><span class="numero-grande">${escapar(r.unicas)}/${escapar(cartas.length)}</span>
      <strong>(${escapar(r.pct)}%)</strong> · faltam <strong>${escapar(faltam.length)}</strong> cartas ·
      ${escapar(r.copias)} cópias · ❤️ ${escapar(r.wishlist)} na wishlist</p>
    <div class="barra"><div style="width:${escapar(r.pct)}%"></div></div>
    <p><strong>${leitura}</strong></p>
    <p class="sub">Estimativa simples (não é a probabilidade oficial do jogo, que sorteia por raridade e pacote):
      tratando cada carta como sorteio uniforme entre as ${escapar(cartas.length)} da expansão,
      a chance de pelo menos 1 carta nova num pacote de 5 seria de ~<strong>${escapar(chanceNova)}%</strong>
      — conta: 1 − (${cartas.length - faltam.length}/${escapar(cartas.length)})⁵.</p>
    <table><thead><tr><th>Raridade</th><th>O que falta</th></tr></thead><tbody>${linhas}</tbody></table>`;
  painel.hidden = false;
}

function desenharCartas() {
  const colecao = lerColecao();
  const busca = normalizar(document.getElementById("busca").value.trim());
  const raridade = document.getElementById("filtro-raridade").value;
  const filtroColecao = document.getElementById("filtro-colecao").value;

  const visiveis = expansao.cartas.filter((c) => {
    if (busca && !normalizar(c.nome).includes(busca)
        && !String(c.numero || "").includes(busca)
        && !normalizar(c.id).includes(busca)) return false;
    if (raridade && c.raridade !== raridade) return false;
    const item = itemDaCarta(colecao, c.id);
    if (filtroColecao === "tenho" && item.qtd === 0) return false;
    if (filtroColecao === "falta" && item.qtd > 0) return false;
    if (filtroColecao === "wishlist" && !item.wish) return false;
    return true;
  });

  document.getElementById("contador").textContent =
    `Mostrando ${escapar(visiveis.length)} de ${escapar(expansao.cartas.length)} cartas`;

  document.getElementById("conteudo").innerHTML =
    '<div class="grade-cartas">' + visiveis.map((c) => {
      const item = itemDaCarta(colecao, c.id);
      const tenho = item.qtd > 0;
      const imagem = c.imagem_pequena
        ? `<img loading="lazy" src="${escapar(c.imagem_pequena)}" alt="Carta ${escapar(c.nome)}" onerror="this.outerHTML='<div class=\'detalhe\' style=\'padding:2rem 0\'>imagem ainda não publicada</div>'">`
        : '<div class="detalhe" style="padding:2rem 0">sem imagem</div>';
      return `<article class="carta ${tenho ? "tenho" : "nao-tenho"}" data-id="${escapar(c.id)}">
        ${imagem}
        <div class="nome">${escapar(c.nome)}</div>
        <div class="detalhe">#${escapar(c.numero)} · ${escapar(rotuloRaridade(c.raridade))}</div>
        ${c.pacotes && c.pacotes.length ? `<div class="detalhe">Pacote: ${escapar(c.pacotes.join(", "))}</div>` : ""}
        <div class="quantidade" role="group" aria-label="Quantidade que tenho de ${escapar(c.nome)}">
          <button type="button" class="qtd-btn" data-acao="menos" aria-label="Diminuir quantidade">−</button>
          <span class="qtd-valor">${escapar(item.qtd)}</span>
          <button type="button" class="qtd-btn" data-acao="mais" aria-label="Aumentar quantidade">+</button>
        </div>
        <button type="button" class="botao-wish ${item.wish ? "ativo" : ""}" data-acao="wish">
          ${item.wish ? "❤️ Na wishlist" : "🤍 Wishlist"}
        </button>
      </article>`;
    }).join("") + "</div>";

  for (const botao of document.querySelectorAll("[data-acao]")) {
    botao.addEventListener("click", () => {
      const id = botao.closest(".carta").dataset.id;
      const atual = itemDaCarta(lerColecao(), id);
      if (botao.dataset.acao === "mais") definirQuantidade(id, atual.qtd + 1);
      else if (botao.dataset.acao === "menos") definirQuantidade(id, atual.qtd - 1);
      else if (botao.dataset.acao === "wish") alternarWishlist(id);
      desenharCartas();
      desenharValeAbrir();
    });
  }
}

async function iniciar() {
  await iniciarColecao();
  const conteudo = document.getElementById("conteudo");
  if (!setId) {
    conteudo.innerHTML = '<div class="erro">Faltou o id da expansão na URL. <a href="/" >Volta pra lista de expansões</a>.</div>';
    return;
  }
  try {
    expansao = await buscarJSON("/api/expansoes/" + encodeURIComponent(setId));
    avisoCacheVencido(document.getElementById("aviso-cache"), expansao.cache_vencido);
    if (expansao.aviso_dados) {
      const aviso = document.getElementById("aviso-cache");
      aviso.textContent = expansao.aviso_dados;
      aviso.hidden = false;
    }
    if (!expansao.cartas.length) {
      conteudo.innerHTML = '<div class="erro">A fonte de dados ainda não publicou as cartas desta expansão. Volta daqui a pouco.</div>';
      return;
    }
    document.title = `${expansao.nome} — Cartas Pocket`;
    document.getElementById("titulo").textContent = expansao.nome;
    const pacotes = expansao.pacotes && expansao.pacotes.length
      ? ` · pacotes: ${expansao.pacotes.join(", ")}` : "";
    document.getElementById("subtitulo").textContent =
      `${expansao.id} · ${expansao.cartas.length} cartas${pacotes}. Usa +/− pra marcar quantas tu tem e ❤️ pra wishlist.`;

    const select = document.getElementById("filtro-raridade");
    const raridades = [...new Set(expansao.cartas.map((c) => c.raridade).filter(Boolean))];
    for (const r of raridades) {
      const opcao = document.createElement("option");
      opcao.value = r;
      opcao.textContent = rotuloRaridade(r);
      select.appendChild(opcao);
    }
    for (const id of ["busca", "filtro-raridade", "filtro-colecao"]) {
      document.getElementById(id).addEventListener("input", desenharCartas);
    }
    desenharCartas();
    desenharValeAbrir();
  } catch (erro) {
    conteudo.innerHTML = `<div class="erro">${escapar(erro.message)}</div>`;
    document.getElementById("subtitulo").textContent = "";
  }
}

iniciar();
