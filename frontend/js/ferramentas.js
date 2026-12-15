"use strict";
/* Ferramentas: entrada rápida, match, analisador, histórico,
   fichário, sacola, Pokédex e deck. Tudo sobre a coleção física. */
const $ = (id) => document.getElementById(id);
const _historicoEntrada = []; // {id, anterior} pra desfazer
const _lados = { a: [], b: [] };
let _deckFaltantes = [];

function mostrarErro(mensagem) {
  const el = $("erro");
  el.textContent = mensagem || "";
  el.hidden = !mensagem;
}

/* ---------- 1. Entrada rápida ---------- */
async function resolverCarta(termo) {
  const limpo = termo.trim();
  if (!limpo) return null;
  const dados = await buscarJSON(
    "/api/fisicas/buscar?q=" + encodeURIComponent(limpo) + "&limite=10");
  const resultados = dados.resultados || [];
  return resultados.find((c) => c.id.toLowerCase() === limpo.toLowerCase())
    || resultados[0] || null;
}

async function adicionarRapido(termo) {
  const carta = await resolverCarta(termo);
  if (!carta) return { termo, ok: false, detalhe: "não achei essa carta" };
  const anterior = itemFisico(lerColecaoFisica(), carta.id);
  const item = definirItemFisico(carta.id, { qtd: anterior.qtd + 1 });
  _historicoEntrada.push({ id: carta.id, anterior });
  $("entrada-desfazer").disabled = false;
  return { termo, ok: true, carta, qtd: item.qtd };
}

function desenharEntrada(resultados) {
  $("entrada-resultado").innerHTML = "<ul class='lista-simples'>" +
    resultados.map((r) => r.ok
      ? `<li>✅ ${escapar(r.carta.nome || r.carta.id)} (${escapar(r.carta.id)}) — agora ×${escapar(r.qtd)}</li>`
      : `<li>❌ ${escapar(r.termo)} — ${escapar(r.detalhe)}</li>`).join("") +
    "</ul>";
}

$("entrada-rapida").addEventListener("keydown", async (evento) => {
  if (evento.key !== "Enter") return;
  evento.preventDefault();
  const termo = evento.target.value;
  evento.target.value = "";
  try { desenharEntrada([await adicionarRapido(termo)]); }
  catch (e) { mostrarErro(e.message); }
  evento.target.focus();
});

$("entrada-lote-btn").addEventListener("click", async () => {
  const linhas = $("entrada-lote").value.split("\n").map((l) => l.trim()).filter(Boolean);
  const resultados = [];
  for (const linha of linhas.slice(0, 100)) {
    try { resultados.push(await adicionarRapido(linha)); }
    catch (e) { resultados.push({ termo: linha, ok: false, detalhe: e.message }); }
  }
  desenharEntrada(resultados);
});

$("entrada-desfazer").addEventListener("click", () => {
  const ultimo = _historicoEntrada.pop();
  if (!ultimo) return;
  definirItemFisico(ultimo.id, ultimo.anterior);
  $("entrada-desfazer").disabled = !_historicoEntrada.length;
  desenharEntrada([{ termo: ultimo.id, ok: false, detalhe: "desfeito" }]);
});

/* ---------- 2. Match perto de você ---------- */
async function carregarMatch() {
  const alvo = $("match-resultado");
  try {
    const local = await buscarJSON("/api/perfil/local");
    $("cidade").value = local.cidade || "";
    $("uf").value = local.uf || "";
    const dados = await buscarJSON("/api/trocas/match");
    const lista = (dados.matches || []).map((m) => `
      <li>${imagemCartaHTML(m.carta)} <strong>${escapar(m.carta.nome || m.carta_id)}</strong>
      ×${escapar(m.qtd)} · ${escapar(m.condicao)} · ${m.cidade ? escapar(m.cidade) + (m.uf ? "/" + escapar(m.uf) : "") : (m.uf ? escapar(m.uf) : "local não declarado")}
      ${m.dono_premium ? "💀 Premium · " : ""}${m.perto ? "📍 perto de você" : ""} · oferta #${escapar(m.oferta_id)}
      ${m.carta.preco_ref_brl != null ? "· ref. " + escapar(formatarBRL(m.carta.preco_ref_brl)) : ""}
      <a href="/trocas.html">propor troca</a></li>`).join("");
    alvo.innerHTML = `
      ${dados.matches.length ? `<p class="sub">🔔 ${escapar(dados.matches.length)} match(es) com tua wishlist:</p><ul class="lista-simples">${lista}</ul>`
        : '<p class="sub">Nenhum match agora. Marca cartas na wishlist e publica tuas repetidas pra aumentar a chance.</p>'}
      ${dados.fora_da_cidade ? `<p class="sub">${escapar(dados.fora_da_cidade)} match(es) fora da tua cidade — <a href="/planos.html">Premium vê o Brasil todo</a>.</p>` : ""}
      <p class="detalhe">${escapar(dados.aviso || "")}</p>`;
  } catch (e) {
    alvo.innerHTML = `<p class="sub">${escapar(e.message)} <a href="/entrar.html">Entrar</a></p>`;
  }
}

$("salvar-local").addEventListener("click", async () => {
  try {
    await enviarJSON("/api/perfil/local", "PUT",
      { cidade: $("cidade").value, uf: $("uf").value });
    carregarMatch();
  } catch (e) { mostrarErro(e.message); }
});

/* ---------- 3. Analisador de troca justa ---------- */
function ligarBuscaLado(lado) {
  let timer = null;
  $("busca-" + lado).addEventListener("input", (evento) => {
    clearTimeout(timer);
    const termo = evento.target.value.trim();
    if (termo.length < 2) { $("resultados-" + lado).innerHTML = ""; return; }
    timer = setTimeout(async () => {
      try {
        const dados = await buscarJSON(
          "/api/fisicas/buscar?q=" + encodeURIComponent(termo) + "&limite=8");
        $("resultados-" + lado).innerHTML = (dados.resultados || []).map((c) =>
          `<button type="button" class="botao-secundario" data-lado="${lado}" data-id="${escapar(c.id)}" data-nome="${escapar(c.nome || c.id)}">+ ${escapar(c.nome || c.id)} (${escapar(c.id)})</button>`).join(" ");
        $("resultados-" + lado).querySelectorAll("button").forEach((btn) => {
          btn.addEventListener("click", () => {
            const existente = _lados[lado].find((i) => i.carta_id === btn.dataset.id);
            if (existente) existente.qtd += 1;
            else _lados[lado].push({ carta_id: btn.dataset.id, nome: btn.dataset.nome, qtd: 1 });
            desenharLado(lado);
          });
        });
      } catch (e) { mostrarErro(e.message); }
    }, 300);
  });
}

function desenharLado(lado) {
  $("lado-" + lado).innerHTML = _lados[lado].map((i, indice) =>
    `<li>${escapar(i.nome)} ×${escapar(i.qtd)} <button type="button" class="botao-link" data-remover="${lado}:${escapar(indice)}">remover</button></li>`).join("")
    || '<li class="detalhe">Nenhuma carta ainda.</li>';
  $("lado-" + lado).querySelectorAll("[data-remover]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const [l, indice] = btn.dataset.remover.split(":");
      _lados[l].splice(Number(indice), 1);
      desenharLado(l);
    });
  });
}

$("analisar").addEventListener("click", async () => {
  try {
    const dados = await enviarJSON("/api/trocas/analisar", "POST", {
      lado_a: _lados.a.map(({ carta_id, qtd }) => ({ carta_id, qtd })),
      lado_b: _lados.b.map(({ carta_id, qtd }) => ({ carta_id, qtd })),
    });
    const pct = Math.max(0, Math.min(100, dados.medidor_pct_a));
    $("analise-resultado").innerHTML = `
      <div class="medidor" role="img" aria-label="Lado A vale ${escapar(pct)}% do lado maior">
        <div class="medidor-a" style="width:${escapar(pct)}%"></div>
      </div>
      <p><strong>Lado A:</strong> ${escapar(formatarBRL(dados.lado_a.total_brl))}
         · <strong>Lado B:</strong> ${escapar(formatarBRL(dados.lado_b.total_brl))}</p>
      <p>${dados.justa ? "⚖️ Troca justa (diferença até 10%)."
        : dados.lado_menor
          ? `Falta ${escapar(formatarBRL(dados.falta_para_empatar_brl))} pro lado ${dados.lado_menor.toUpperCase()} empatar.`
          : "Empate perfeito."}</p>
      <p class="detalhe">${escapar(dados.aviso)}</p>`;
  } catch (e) { mostrarErro(e.message); }
});

/* ---------- 4. Histórico / portfólio ---------- */
async function carregarHistorico() {
  const alvo = $("historico-resultado");
  try {
    const dados = await buscarJSON("/api/fisicas/historico");
    const variacao = (v, rotulo) => v
      ? `<li>${rotulo}: ${v.diferenca_brl >= 0 ? "📈" : "📉"} ${escapar(formatarBRL(Math.abs(v.diferenca_brl)))} (${v.pct >= 0 ? "+" : ""}${escapar(v.pct)}%) desde ${escapar(v.desde)}</li>` : "";
    const serie = (dados.serie || []).slice(-14).map((s) =>
      `<li>${escapar(s.dia)} — ${escapar(formatarBRL(s.total_brl))}</li>`).join("");
    const movimentos = [...(dados.altas || []), ...(dados.baixas || [])].map((m) =>
      `<li>${m.pct >= 0 ? "📈" : "📉"} ${escapar((m.carta && m.carta.nome) || m.carta_id)}: ${m.pct >= 0 ? "+" : ""}${escapar(m.pct)}% (${escapar(formatarBRL(m.de_brl))} → ${escapar(formatarBRL(m.para_brl))})</li>`).join("");
    const alertas = (dados.alertas || []).map((a) =>
      `<li>${a.disparou ? "🔔" : "⏳"} ${escapar(a.carta_id)} ${a.direcao === "abaixo" ? "≤" : "≥"} ${escapar(formatarBRL(a.alvo_brl))}${a.preco_atual_brl != null ? " · agora " + escapar(formatarBRL(a.preco_atual_brl)) : ""}</li>`).join("");
    alvo.innerHTML = `
      ${dados.serie.length ? `<ul class="lista-simples">${variacao(dados.variacao_7d, "7 dias")}${variacao(dados.variacao_30d, "30 dias")}</ul>
      <h3>Valor por dia</h3><ul class="lista-simples">${serie}</ul>
      ${movimentos ? `<h3>Maiores movimentos</h3><ul class="lista-simples">${movimentos}</ul>` : ""}
      ${alertas ? `<h3>Alertas de preço</h3><ul class="lista-simples">${alertas}</ul>` : ""}`
      : '<p class="sub">Primeiro snapshot guardado hoje. Volta amanhã pra ver subiu/caiu — sem passado inventado.</p>'}
      <p class="detalhe">${escapar(dados.aviso || "")}</p>`;
  } catch (e) {
    alvo.innerHTML = `<p class="sub">${escapar(e.message)} <a href="/entrar.html">Entrar</a></p>`;
  }
}

/* ---------- 5. Fichário ---------- */
async function carregarFicharios() {
  try {
    const dados = await buscarJSON("/api/ficharios/meus");
    $("ficharios-meus").innerHTML = (dados.ficharios || []).map((f) =>
      `<p>📒 ${escapar(f.titulo)} (${escapar(f.expansao_id)}) — o link só aparece na criação (guardamos só o hash); perdeu, apaga e cria outro.</p>`).join("")
      || '<p class="sub">Nenhum fichário ainda.</p>';
  } catch (e) { $("ficharios-meus").innerHTML = `<p class="sub">${escapar(e.message)}</p>`; }
}

$("fichario-criar").addEventListener("click", async () => {
  try {
    const r = await enviarJSON("/api/ficharios", "POST", {
      titulo: $("fichario-titulo").value || "Meu fichário",
      expansao_id: $("fichario-expansao").value.trim(),
    });
    const link = location.origin + r.fichario.url;
    $("ficharios-meus").innerHTML =
      `<p>📒 Fichário criado! Copia o link agora (ele só aparece aqui):<br>` +
      `<a href="${escapar(r.fichario.url)}">${escapar(link)}</a></p>`;
  } catch (e) { mostrarErro(e.message); }
});

/* ---------- 6. Sacola ---------- */
async function carregarSacolas() {
  const alvo = $("sacolas-minhas");
  try {
    const dados = await buscarJSON("/api/trocas/sacolas");
    alvo.innerHTML = (dados.sacolas || []).map((s) => `
      <div class="proposta">
        <strong>Sacola #${escapar(s.id)}</strong> · ${s.recebida ? "recebida" : "enviada"} · status: ${escapar(s.status)}
        <div class="detalhe">Quer: ${s.quero.map((i) => escapar((i.carta && i.carta.nome) || i.carta_id) + " ×" + i.qtd).join(", ")}</div>
        <div class="detalhe">Oferece: ${s.ofereco.map((i) => escapar((i.carta && i.carta.nome) || i.carta_id) + " ×" + i.qtd).join(", ")}</div>
        ${s.mensagem ? `<p class="mensagem-proposta">${escapar(s.mensagem)}</p>` : ""}
        ${["pendente", "em_negociacao"].includes(s.status) ? `
          ${s.recebida ? `<button type="button" class="botao-secundario" data-sacola="${escapar(s.id)}:em_negociacao">Negociando</button>
          <button type="button" class="botao-principal" data-sacola="${escapar(s.id)}:aceita">Aceitar</button>
          <button type="button" class="botao-secundario" data-sacola="${escapar(s.id)}:recusada">Recusar</button>` : ""}
          <button type="button" class="botao-link" data-sacola="${escapar(s.id)}:encerrada">Encerrar</button>` : ""}
      </div>`).join("") || '<p class="sub">Nenhuma sacola ainda.</p>';
    alvo.querySelectorAll("[data-sacola]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const [id, status] = btn.dataset.sacola.split(":");
        try {
          await enviarJSON(`/api/trocas/sacolas/${id}/responder`, "POST", { status });
          carregarSacolas();
        } catch (e) { mostrarErro(e.message); }
      });
    });
  } catch (e) { alvo.innerHTML = `<p class="sub">${escapar(e.message)}</p>`; }
}

$("sacola-criar").addEventListener("click", async () => {
  const oferta_ids = $("sacola-ofertas").value.split(/[,\s]+/).filter(Boolean).map(Number);
  const ofereco = $("sacola-ofereco").value.split(/[,\s]+/).filter(Boolean)
    .map((carta_id) => ({ carta_id, qtd: 1 }));
  try {
    await enviarJSON("/api/trocas/sacola", "POST",
      { oferta_ids, ofereco, mensagem: "" });
    carregarSacolas();
  } catch (e) { mostrarErro(e.message); }
});

/* ---------- 7. Pokédex ---------- */
async function carregarPokedex() {
  const alvo = $("pokedex-resultado");
  try {
    const dados = await buscarJSON("/api/fisicas/pokedex");
    alvo.innerHTML = `
      <div class="numero-grande">${escapar(dados.registradas)}<span class="periodo">/${escapar(dados.total_referencia)} espécies (${escapar(dados.pct)}%)</span></div>
      <div class="barra"><div class="barra-preenchida" style="width:${Math.min(100, dados.pct)}%"></div></div>
      <div class="grade-raras">${(dados.especies || []).slice(0, 60).map((e) =>
        `<div class="bolso tenho">${e.imagem_pequena ? `<img loading="lazy" src="${escapar(e.imagem_pequena)}" alt="${escapar(e.nome || "")}">` : ""}<div class="detalhe">#${escapar(e.dex)} ${escapar(e.nome || "")}</div></div>`).join("")}</div>
      <p class="detalhe">${escapar(dados.aviso || "")}</p>`;
  } catch (e) { alvo.innerHTML = `<p class="sub">${escapar(e.message)} <a href="/entrar.html">Entrar</a></p>`; }
}

/* ---------- 8. Deck ---------- */
$("deck-analisar").addEventListener("click", async () => {
  try {
    const dados = await enviarJSON("/api/fisicas/deck", "POST",
      { texto: $("deck-texto").value });
    _deckFaltantes = dados.linhas.filter((l) => l.faltam > 0 && l.carta_id)
      .map((l) => l.carta_id);
    $("deck-wishlist").disabled = !_deckFaltantes.length;
    $("deck-resultado").innerHTML = `
      <p><strong>Faltam ${escapar(dados.faltam_total)} carta(s)</strong> · custo de referência pra completar: ${escapar(formatarBRL(dados.custo_faltante_brl))}</p>
      <ul class="lista-simples">${dados.linhas.map((l) => `<li>${l.reconhecida ? (l.faltam ? "❌" : "✅") : "❓"} ${escapar(l.nome)} ×${escapar(l.qtd)} — tenho ${escapar(l.tenho)}, faltam ${escapar(l.faltam)}${l.custo_faltante_brl != null && l.faltam ? " · " + escapar(formatarBRL(l.custo_faltante_brl)) : ""}${l.reconhecida ? "" : " (não reconhecida)"}</li>`).join("")}</ul>
      <p class="detalhe">${escapar(dados.aviso || "")}</p>`;
  } catch (e) { mostrarErro(e.message); }
});

$("deck-wishlist").addEventListener("click", async () => {
  try {
    const dados = await enviarJSON("/api/fisicas/deck/wishlist", "POST",
      { carta_ids: _deckFaltantes });
    mostrarErroFlutuante(`${escapar(dados.adicionadas)} carta(s) na wishlist.`);
  } catch (e) { mostrarErro(e.message); }
});

async function iniciar() {
  await iniciarColecaoFisica();
  desenharLado("a"); desenharLado("b");
  ligarBuscaLado("a"); ligarBuscaLado("b");
  carregarMatch(); carregarHistorico(); carregarFicharios();
  carregarSacolas(); carregarPokedex();
}
iniciar();
