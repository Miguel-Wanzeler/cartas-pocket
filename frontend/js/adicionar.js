"use strict";

/* Adicionar pelo telefone: busca em todas as expansões + toque no ＋,
   marcação em lote e foto com leitura de texto LOCAL quando o navegador
   suporta (TextDetector). Sem suporte, aviso honesto e busca manual —
   nada de OCR de CDN (quebraria CSP/offline) nem promessa perfeita. */

let resultados = [];
let timer = null;

function desenhar() {
  const colecao = lerColecao();
  const conteudo = document.getElementById("conteudo");
  document.getElementById("acoes-lote").hidden = !resultados.length;
  document.getElementById("contador").textContent = resultados.length
    ? `${escapar(resultados.length)} carta(s) encontrada(s) — toca no ＋ pra somar na coleção.`
    : "";
  if (!resultados.length) {
    conteudo.innerHTML = '<p class="sub">Nada encontrado com esse termo. Tenta o nome, o código (A1-001) ou só o número.</p>';
    return;
  }
  conteudo.innerHTML = '<div class="grade-cartas">' + resultados.map((c) => {
    const item = itemDaCarta(colecao, c.id);
    const imagem = c.imagem_pequena
      ? `<img loading="lazy" src="${escapar(c.imagem_pequena)}" alt="Carta ${escapar(c.nome)}" onerror="this.outerHTML='<div class=\\'detalhe\\' style=\\'padding:2rem 0\\'>sem imagem</div>'">`
      : '<div class="detalhe" style="padding:2rem 0">sem imagem</div>';
    return `<article class="carta ${item.qtd > 0 ? "tenho" : "nao-tenho"}" data-id="${escapar(c.id)}">
      ${imagem}
      <div class="nome">${escapar(c.nome)}</div>
      <div class="detalhe">${escapar(c.id)} · ${escapar(rotuloRaridade(c.raridade))}</div>
      <div class="detalhe">${escapar(c.expansao || "")} · ${formatarPontos(c.pontos)} pts</div>
      <div class="quantidade" role="group" aria-label="Quantidade que tenho de ${escapar(c.nome)}">
        <button type="button" class="qtd-btn" data-acao="menos" aria-label="Diminuir quantidade">−</button>
        <span class="qtd-valor">${escapar(item.qtd)}</span>
        <button type="button" class="qtd-btn" data-acao="mais" aria-label="Adicionar uma cópia">＋</button>
      </div>
      <button type="button" class="botao-wish ${item.wish ? "ativo" : ""}" data-acao="wish">
        ${item.wish ? "❤️ Na wishlist" : "🤍 Wishlist"}
      </button>
    </article>`;
  }).join("") + "</div>";

  for (const botao of conteudo.querySelectorAll("[data-acao]")) {
    botao.addEventListener("click", () => {
      const id = botao.closest(".carta").dataset.id;
      const atual = itemDaCarta(lerColecao(), id);
      if (botao.dataset.acao === "mais") definirQuantidade(id, atual.qtd + 1);
      else if (botao.dataset.acao === "menos") definirQuantidade(id, atual.qtd - 1);
      else if (botao.dataset.acao === "wish") alternarWishlist(id);
      desenhar();
    });
  }
}

async function buscar(termo) {
  const conteudo = document.getElementById("conteudo");
  if (termo.trim().length < 2) {
    resultados = [];
    document.getElementById("acoes-lote").hidden = true;
    document.getElementById("contador").textContent = "";
    conteudo.innerHTML = '<p class="sub">Digita pelo menos 2 letras pra buscar.</p>';
    return;
  }
  conteudo.innerHTML = '<p class="sub">Buscando em todas as expansões…</p>';
  try {
    const dados = await buscarJSON("/api/buscar?q=" + encodeURIComponent(termo.trim()));
    resultados = dados.resultados;
    desenhar();
    if (dados.truncado) {
      document.getElementById("contador").textContent +=
        " Mostrando as primeiras — refina a busca pra ver o resto.";
    }
  } catch (erro) {
    conteudo.innerHTML = `<div class="erro">${escapar(erro.message)}</div>`;
  }
}

/* Foto: TextDetector (leitura de texto embutida, ex.: Chrome no Android)
   roda 100% no aparelho. iPhone/Safari não tem: aviso honesto. */
async function lerFoto(arquivo) {
  const status = document.getElementById("foto-status");
  const previa = document.getElementById("foto-previa");
  status.hidden = false;
  const leitor = new FileReader();
  leitor.onload = () => { previa.src = leitor.result; previa.hidden = false; };
  leitor.readAsDataURL(arquivo);
  if (!("TextDetector" in window)) {
    status.textContent = "Este navegador não tem leitura de texto embutida (no iPhone, por exemplo, não tem) — a foto ficou só de referência aqui. Busca pelo nome ou número da carta na caixa acima, é rapidinho.";
    return;
  }
  status.textContent = "Lendo o texto da foto no teu aparelho…";
  try {
    const bitmap = await createImageBitmap(arquivo);
    const blocos = await new window.TextDetector().detect(bitmap);
    const texto = blocos.map((b) => b.rawValue || "").join(" ");
    // Código da carta (A1-001) primeiro; senão, a palavra mais longa lida.
    const codigo = texto.match(/[A-Za-z][A-Za-z0-9]{0,3}\s*[-–]\s*\d{1,3}/);
    const palavras = texto.match(/[A-Za-zÀ-ÿ]{3,}/g) || [];
    const termo = codigo
      ? codigo[0].replace(/\s+/g, "").replace("–", "-")
      : palavras.sort((a, b) => b.length - a.length)[0];
    if (!termo) {
      status.textContent = "Não consegui ler nome nem número nessa foto. Tenta mais perto/sem brilho, ou busca manual acima.";
      return;
    }
    status.textContent = `Li “${termo}” da foto — confere se é a carta certa antes de marcar.`;
    document.getElementById("busca").value = termo;
    buscar(termo);
  } catch (e) {
    status.textContent = "A leitura da foto falhou neste aparelho. Busca pelo nome ou número acima.";
  }
}

async function iniciar() {
  await iniciarColecao();
  const busca = document.getElementById("busca");
  busca.addEventListener("input", () => {
    clearTimeout(timer);
    timer = setTimeout(() => buscar(busca.value), 300);
  });
  document.getElementById("btn-lote").addEventListener("click", () => {
    const colecao = lerColecao();
    for (const c of resultados) {
      definirQuantidade(c.id, itemDaCarta(colecao, c.id).qtd + 1);
    }
    const aviso = document.getElementById("aviso-lote");
    aviso.textContent = `＋1 em ${escapar(resultados.length)} carta(s). Confere no Perfil como ficou a pontuação. 💀`;
    aviso.hidden = false;
    desenhar();
  });
  document.getElementById("foto").addEventListener("change", (e) => {
    if (e.target.files && e.target.files[0]) lerFoto(e.target.files[0]);
  });
  if (!("TextDetector" in window)) {
    document.getElementById("foto-texto").innerHTML =
      "Neste navegador não há leitura de texto embutida (no iPhone, por exemplo, não tem), então a foto serve de referência e tu busca pelo nome/número — continua rapidinho. Num Chrome de Android com leitura embutida, a foto já preenche a busca, sem sair do aparelho.";
  }
}

iniciar();
