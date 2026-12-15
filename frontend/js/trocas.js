"use strict";

/* Trocas de cartas físicas: ofertas públicas, publicar repetidas da
   coleção (qtd_troca), proposta com carta oferecida e minhas
   ofertas/propostas. Sem pagamento no app e sem contato público —
   a mensagem da proposta é privada entre os dois colecionadores. */

let timerOfertas = null;
let timerProposta = null;
let ofertaAlvo = null;        // oferta aberta no modal
let cartaOferecida = null;    // {id, nome} escolhida no modal

function mostrarMensagem(id, mensagem) {
  const el = document.getElementById(id);
  el.textContent = mensagem || "";
  el.hidden = !mensagem;
}

function logado() {
  const eu = usuarioAtual();
  return !!(eu && eu.logado);
}

function rotuloStatus(status) {
  const texto = String(status || "pendente").toLowerCase();
  if (texto.includes("aceit")) return "aceita ✅";
  if (texto.includes("recus") || texto.includes("rejeit")) return "recusada";
  if (texto.includes("cancel")) return "cancelada";
  return "pendente ⏳";
}

function estaPendente(status) {
  return !status || /pend/i.test(String(status));
}

/* A API manda a carta aninhada (oferta.carta) e procura_texto;
   normaliza pra um formato só aqui na tela. */
function normalizarOferta(oferta) {
  const carta = oferta.carta || {};
  return Object.assign({}, oferta, {
    nome: oferta.nome || carta.nome,
    numero: oferta.numero || carta.numero,
    expansao: oferta.expansao || carta.expansao,
    imagem_pequena: oferta.imagem_pequena || carta.imagem_pequena,
    preco_brl: oferta.preco_brl != null ? oferta.preco_brl : carta.preco_ref_brl,
    procura: oferta.procura || oferta.procura_texto || "",
  });
}

function cartaoOfertaHTML(ofertaBruta) {
  const oferta = normalizarOferta(ofertaBruta);
  const preco = oferta.preco_brl != null
    ? `<span class="chip pessego">${escapar(formatarBRL(oferta.preco_brl))} ref.</span>`
    : '<span class="chip">sem preço ainda</span>';
  return `<article class="carta oferta" data-oferta="${escapar(oferta.id)}">
    ${imagemCartaHTML({ imagem_pequena: oferta.imagem_pequena, nome: oferta.nome, id: oferta.carta_id })}
    <div class="nome">${escapar(oferta.nome || oferta.carta_id)}</div>
    <div class="detalhe">#${escapar(oferta.numero || "—")} · ${escapar(oferta.expansao || "")}</div>
    <div class="detalhe">${escapar(oferta.qtd)} cópia(s) · ${escapar(rotuloCondicao(oferta.condicao))} · ${escapar(rotuloIdioma(oferta.idioma))}</div>
    ${oferta.procura ? `<div class="procura">Procura: ${escapar(oferta.procura)}</div>` : ""}
    <div class="linha-chips">${preco}${oferta.dono_premium ? '<span class="chip pessego">💀 Premium</span>' : ""}${oferta.minha ? '<span class="chip">minha oferta</span>' : ""}</div>
    ${oferta.criado_em ? `<div class="detalhe">Publicada em ${escapar(formatarDataHora(oferta.criado_em))}</div>` : ""}
    ${oferta.minha
      ? '<button type="button" class="botao-wish" data-acao="excluir">Excluir oferta</button>'
      : '<button type="button" class="botao-preco" data-acao="interesse">Tenho interesse ⇄</button>'}
  </article>`;
}

async function carregarOfertas(termo) {
  const alvo = document.getElementById("ofertas");
  try {
    const url = "/api/trocas" + (termo && termo.trim()
      ? "?q=" + encodeURIComponent(termo.trim()) : "");
    const dados = await buscarJSON(url);
    const ofertas = dados.ofertas || [];
    if (!ofertas.length) {
      alvo.innerHTML = `<section class="painel"><p class="sub" style="margin:0">${
        termo && termo.trim()
          ? "Nenhuma oferta com esse termo. Tenta outro nome ou limpa a busca."
          : "Nenhuma oferta publicada ainda. Marca uma repetida pra troca na coleção física e publica a primeira aqui embaixo. 💀"
      }</p></section>`;
      return;
    }
    alvo.innerHTML = '<div class="grade-cartas grade-ofertas">'
      + ofertas.map(cartaoOfertaHTML).join("") + "</div>";
    for (const botao of alvo.querySelectorAll("[data-acao]")) {
      botao.addEventListener("click", () => {
        const id = botao.closest(".oferta").dataset.oferta;
        const oferta = normalizarOferta(ofertas.find((o) => String(o.id) === String(id)) || {});
        if (botao.dataset.acao === "interesse") abrirProposta(oferta);
        else if (botao.dataset.acao === "excluir") excluirOferta(id);
      });
    }
  } catch (erro) {
    alvo.innerHTML = `<div class="erro">${escapar(erro.message)}</div>`;
  }
}

async function excluirOferta(id) {
  mostrarMensagem("erro", "");
  try {
    await enviarJSON("/api/trocas/" + encodeURIComponent(id), "DELETE");
    mostrarMensagem("aviso", "Oferta excluída.");
    await Promise.all([carregarOfertas(document.getElementById("busca").value),
                       carregarMinhas()]);
  } catch (erro) {
    mostrarMensagem("erro", erro.message);
  }
}

/* Publicar: só cartas da coleção física marcadas pra troca. Nome e
   imagem vêm da API da carta; se uma falhar, mostra o código. */
async function desenharPublicar() {
  const alvo = document.getElementById("publicar");
  if (!logado()) {
    alvo.innerHTML = `<section class="painel">
      <p class="sub">Pra publicar e propor troca precisa de conta — assim a oferta fica ligada a ti e as propostas chegam no teu perfil.</p>
      <div class="acoes-conta"><a class="botao-principal botao-link-grande" href="/entrar.html">Entrar / criar conta</a></div>
    </section>`;
    return;
  }
  const colecao = lerColecaoFisica();
  const marcadas = Object.entries(colecao)
    .filter(([, item]) => normalizarItemFisico(item).qtd_troca > 0);
  if (!marcadas.length) {
    alvo.innerHTML = `<section class="painel">
      <p class="sub" style="margin:0">Nenhuma repetida marcada pra troca ainda. Vai em
      <a href="/fisicas.html">Físicas</a>, acha a carta repetida e sobe o contador
      <strong>“Pra troca”</strong> — ela aparece aqui pronta pra publicar.</p>
    </section>`;
    return;
  }
  alvo.innerHTML = '<p class="sub">Carregando tuas repetidas…</p>';
  const cartas = await Promise.all(marcadas.slice(0, 60).map(async ([id, item]) => {
    let carta = { id, nome: id };
    try {
      carta = await buscarJSON("/api/fisicas/carta/" + encodeURIComponent(id));
    } catch (e) { /* mostra o código, publicar continua possível */ }
    return { carta, item: normalizarItemFisico(item) };
  }));
  alvo.innerHTML = (marcadas.length > 60
      ? '<p class="sub">Mostrando as primeiras 60 marcadas pra troca.</p>' : "")
    + '<div class="grade-cartas grade-ofertas">' + cartas.map(({ carta, item }) => `
    <article class="carta oferta" data-publicar="${escapar(carta.id)}">
      ${imagemCartaHTML(carta)}
      <div class="nome">${escapar(carta.nome || carta.id)}</div>
      <div class="detalhe">#${escapar(carta.numero || "—")}${carta.expansao ? " · " + escapar(carta.expansao) : ""}</div>
      <div class="detalhe">${escapar(item.qtd_troca)} pra troca · ${escapar(rotuloCondicao(item.condicao))} · ${escapar(rotuloIdioma(item.idioma))}</div>
      <label class="rotulo-campo">O que tu procura em troca? (opcional)
        <input type="text" maxlength="200" placeholder="Ex.: qualquer ex da mesma expansão" data-procura>
      </label>
      <button type="button" class="botao-preco" data-publicar-btn>Publicar oferta</button>
    </article>`).join("") + "</div>";
  for (const botao of alvo.querySelectorAll("[data-publicar-btn]")) {
    botao.addEventListener("click", async () => {
      const cartao = botao.closest("[data-publicar]");
      const id = cartao.dataset.publicar;
      const item = itemFisico(lerColecaoFisica(), id);
      botao.disabled = true;
      mostrarMensagem("erro", "");
      try {
        await enviarJSON("/api/trocas", "POST", {
          carta_id: id,
          qtd: item.qtd_troca,
          condicao: item.condicao,
          idioma: item.idioma,
          procura_texto: cartao.querySelector("[data-procura]").value.trim(),
        });
        mostrarMensagem("aviso", "Oferta publicada! Ela já aparece nas ofertas da comunidade.");
        await Promise.all([carregarOfertas(document.getElementById("busca").value),
                           carregarMinhas()]);
      } catch (erro) {
        mostrarMensagem("erro", erro.message);
        botao.disabled = false;
      }
    });
  }
}

function linhaPropostaHTML(proposta, recebida) {
  const oferece = proposta.oferece_carta || {};
  const ofereceNome = proposta.oferece_nome || oferece.nome
    || proposta.oferece_carta_id;
  const ofereceImagem = proposta.oferece_imagem || oferece.imagem_pequena;
  const imagem = ofereceImagem
    ? `<img loading="lazy" src="${escapar(ofereceImagem)}" alt="Carta oferecida ${escapar(ofereceNome || "")}">`
    : "";
  const acoes = recebida && estaPendente(proposta.status)
    ? `<div class="acoes-conta">
         <button type="button" class="botao-principal" data-responder="aceitar" data-proposta="${escapar(proposta.id)}">Aceitar troca</button>
         <button type="button" class="botao-secundario" data-responder="recusar" data-proposta="${escapar(proposta.id)}">Recusar</button>
       </div>`
    : "";
  return `<article class="proposta">
    ${imagem}
    <div>
      <strong>${escapar(ofereceNome || "Carta oferecida")}</strong>
      <span class="chip">${escapar(rotuloStatus(proposta.status))}</span>
      <div class="detalhe">${proposta.oferece_qtd || 1} cópia(s) oferecida(s)${proposta.oferta_carta_id ? " pela carta " + escapar(proposta.oferta_carta_id) : ""}${proposta.criado_em ? " · " + escapar(formatarDataHora(proposta.criado_em)) : ""}</div>
      ${proposta.mensagem ? `<p class="mensagem-proposta">“${escapar(proposta.mensagem)}”</p>` : ""}
      ${acoes}
    </div>
  </article>`;
}

async function carregarMinhas() {
  const alvo = document.getElementById("minhas");
  if (!logado()) {
    alvo.innerHTML = '<p class="sub">Entra na tua conta pra ver tuas ofertas e as propostas recebidas/enviadas.</p>';
    return;
  }
  try {
    const dados = await buscarJSON("/api/trocas/minhas");
    const ofertas = dados.ofertas || [];
    const recebidas = dados.propostas_recebidas || dados.recebidas || [];
    const enviadas = dados.propostas_enviadas || dados.enviadas || [];
    alvo.innerHTML = `
      <section class="painel">
        <h3>Minhas ofertas publicadas (${escapar(ofertas.length)})</h3>
        ${ofertas.length
          ? '<div class="grade-cartas grade-ofertas">' + ofertas.map(cartaoOfertaHTML).join("") + "</div>"
          : '<p class="sub">Nenhuma oferta tua no ar. Publica uma repetida aqui em cima.</p>'}
      </section>
      <section class="painel">
        <h3>Propostas recebidas (${escapar(recebidas.length)})</h3>
        ${recebidas.length
          ? recebidas.map((p) => linhaPropostaHTML(p, true)).join("")
          : '<p class="sub">Ninguém propôs troca nas tuas ofertas ainda.</p>'}
      </section>
      <section class="painel">
        <h3>Propostas que eu enviei (${escapar(enviadas.length)})</h3>
        ${enviadas.length
          ? enviadas.map((p) => linhaPropostaHTML(p, false)).join("")
          : '<p class="sub">Tu ainda não propôs nenhuma troca. Acha uma oferta aqui em cima e toca em “Tenho interesse”.</p>'}
      </section>`;
    for (const botao of alvo.querySelectorAll('[data-acao="excluir"]')) {
      botao.addEventListener("click", () =>
        excluirOferta(botao.closest(".oferta").dataset.oferta));
    }
    for (const botao of alvo.querySelectorAll("[data-responder]")) {
      botao.addEventListener("click", async () => {
        botao.disabled = true;
        mostrarMensagem("erro", "");
        try {
          await enviarJSON(
            "/api/trocas/propostas/" + encodeURIComponent(botao.dataset.proposta)
              + "/responder",
            "POST", { aceitar: botao.dataset.responder === "aceitar" });
          mostrarMensagem("aviso", botao.dataset.responder === "aceitar"
            ? "Troca aceita! Combinem a entrega entre vocês — presencial em lugar público é o mais seguro."
            : "Proposta recusada.");
          await carregarMinhas();
        } catch (erro) {
          mostrarMensagem("erro", erro.message);
          botao.disabled = false;
        }
      });
    }
  } catch (erro) {
    alvo.innerHTML = `<div class="erro">${escapar(erro.message)}</div>`;
  }
}

/* ---- Modal de proposta ---- */

function abrirProposta(oferta) {
  if (!logado()) {
    mostrarMensagem("aviso", "");
    mostrarMensagem("erro",
      "Pra propor troca precisa estar logado — entra na tua conta e volta aqui.");
    document.getElementById("erro").scrollIntoView({ behavior: "smooth" });
    return;
  }
  ofertaAlvo = oferta;
  cartaOferecida = null;
  document.getElementById("modal-oferta").innerHTML = `
    <p class="sub" style="margin:.2rem 0">Tu quer: <strong>${escapar(oferta.nome || oferta.carta_id)}</strong>
    (#${escapar(oferta.numero || "—")} · ${escapar(oferta.expansao || "")}) ·
    ${escapar(rotuloCondicao(oferta.condicao))} · ${escapar(rotuloIdioma(oferta.idioma))}
    ${oferta.preco_brl != null ? " · " + escapar(formatarBRL(oferta.preco_brl)) + " de referência" : " · sem preço ainda"}</p>
    ${oferta.procura ? `<p class="sub">Quem publicou procura: ${escapar(oferta.procura)}</p>` : ""}`;
  document.getElementById("proposta-busca").value = "";
  document.getElementById("proposta-resultados").innerHTML = "";
  document.getElementById("proposta-escolhida").textContent =
    "Nenhuma carta escolhida ainda.";
  document.getElementById("proposta-qtd").value = "1";
  document.getElementById("proposta-mensagem").value = "";
  mostrarMensagem("modal-erro", "");
  const modal = document.getElementById("modal-proposta");
  if (typeof modal.showModal === "function") modal.showModal();
  else modal.setAttribute("open", "");
  document.getElementById("proposta-busca").focus();
}

function fecharProposta() {
  const modal = document.getElementById("modal-proposta");
  if (typeof modal.close === "function" && modal.open) modal.close();
  else modal.removeAttribute("open");
}

async function buscarCartaOferecida(termo) {
  const alvo = document.getElementById("proposta-resultados");
  if (termo.trim().length < 2) { alvo.innerHTML = ""; return; }
  alvo.innerHTML = '<p class="sub">Buscando…</p>';
  try {
    const dados = await buscarJSON(
      "/api/fisicas/buscar?q=" + encodeURIComponent(termo.trim()) + "&limite=12");
    const cartas = dados.resultados || [];
    alvo.innerHTML = cartas.length
      ? cartas.map((c) => `<button type="button" class="resultado-proposta" data-carta="${escapar(c.id)}">
          ${c.imagem_pequena ? `<img loading="lazy" src="${escapar(c.imagem_pequena)}" alt="">` : ""}
          <span><strong>${escapar(c.nome || c.id)}</strong>
          <small>#${escapar(c.numero || "—")} · ${escapar(c.expansao || "")}</small></span>
        </button>`).join("")
      : '<p class="sub">Nada encontrado com esse termo.</p>';
    for (const botao of alvo.querySelectorAll("[data-carta]")) {
      botao.addEventListener("click", () => {
        const carta = cartas.find((c) => String(c.id) === botao.dataset.carta);
        cartaOferecida = carta;
        document.getElementById("proposta-escolhida").textContent =
          `Tu oferece: ${carta.nome || carta.id} (#${carta.numero || "—"} · ${carta.expansao || ""})`;
        alvo.innerHTML = "";
      });
    }
  } catch (erro) {
    alvo.innerHTML = `<p class="sub">${escapar(erro.message)}</p>`;
  }
}

async function enviarProposta() {
  if (!ofertaAlvo) return;
  if (!cartaOferecida) {
    mostrarMensagem("modal-erro",
      "Escolhe a carta que tu oferece na busca aqui em cima.");
    return;
  }
  const qtd = Math.max(1, Math.min(99,
    parseInt(document.getElementById("proposta-qtd").value, 10) || 1));
  const botao = document.getElementById("proposta-enviar");
  botao.disabled = true;
  mostrarMensagem("modal-erro", "");
  try {
    await enviarJSON(
      "/api/trocas/" + encodeURIComponent(ofertaAlvo.id) + "/proposta",
      "POST", {
        oferece_carta_id: cartaOferecida.id,
        oferece_qtd: qtd,
        mensagem: document.getElementById("proposta-mensagem").value.trim(),
      });
    fecharProposta();
    mostrarMensagem("erro", "");
    mostrarMensagem("aviso",
      "Proposta enviada! Acompanha a resposta em “Minhas ofertas e propostas”.");
    await carregarMinhas();
  } catch (erro) {
    mostrarMensagem("modal-erro", erro.message);
  } finally {
    botao.disabled = false;
  }
}

async function iniciar() {
  await iniciarColecaoFisica();
  const busca = document.getElementById("busca");
  busca.addEventListener("input", () => {
    clearTimeout(timerOfertas);
    timerOfertas = setTimeout(() => carregarOfertas(busca.value), 300);
  });
  document.getElementById("proposta-busca").addEventListener("input", (e) => {
    clearTimeout(timerProposta);
    timerProposta = setTimeout(() => buscarCartaOferecida(e.target.value), 300);
  });
  document.getElementById("proposta-enviar")
    .addEventListener("click", enviarProposta);
  document.getElementById("proposta-cancelar")
    .addEventListener("click", fecharProposta);
  await Promise.all([carregarOfertas(""), desenharPublicar(), carregarMinhas()]);
}

iniciar();
