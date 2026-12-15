"use strict";

function mostrar(id, mensagem) {
  const el = document.getElementById(id);
  el.textContent = mensagem;
  el.hidden = !mensagem;
}

async function assinar(plano) {
  mostrar("erro", "");
  try {
    const dados = await enviarJSON("/api/premium/assinar", "POST", { plano });
    // Redirect só p/ host oficial do Mercado Pago (defesa extra: o
    // servidor já valida, aqui ninguém manda o usuário p/ phishing).
    const url = new URL(dados.checkout || "", location.origin);
    if (url.protocol === "https:" &&
        /(^|\.)mercadopago\.(com\.br|com)$/.test(url.hostname)) {
      location.href = url.href;
    } else {
      mostrar("erro", "Checkout inválido. Tenta de novo daqui a pouco.");
    }
  } catch (erro) {
    mostrar("erro", erro.message);
  }
}

/* Catálogo de temas: só Premium troca de tema de verdade (escolha
   salva na conta, vale em todo dispositivo). Grátis pré-visualiza
   com aviso; a pré-visualização não salva como escolha. */
async function aplicarTema(tema) {
  try {
    await enviarJSON("/api/tema", "PUT", { tema });
    try { sessionStorage.removeItem("cp-tema-preview"); } catch (e) {}
    aplicarTemaVisual(tema);
    if (tema && tema !== "pokebola") {
      localStorage.setItem("cp-tema", tema);
    } else {
      localStorage.removeItem("cp-tema");
    }
    mostrar("aviso", "Tema salvo na tua conta. 💀");
    carregarTemas();
  } catch (erro) {
    mostrar("erro", erro.message);
  }
}

async function carregarTemas() {
  const alvo = document.getElementById("temas");
  if (!alvo) return;
  try {
    const dados = await buscarJSON("/api/temas");
    const cartoes = dados.temas.map((t) => {
      const ativo = dados.tema_ativo === t.id;
      const acao = dados.premium
        ? `<button type="button" class="botao-secundario" data-tema-escolher="${escapar(t.id)}" ${ativo ? "disabled" : ""}>${ativo ? "Tema atual" : "Usar " + escapar(t.nome)}</button>`
        : (t.premium
          ? `<a class="botao-secundario botao-link-grande" href="/planos.html?tema=${escapar(t.id)}">Pré-visualizar</a>`
          : '<span class="sub">Tema padrão</span>');
      return `<div class="tema-cartao">
        <strong>${escapar(t.nome)}${t.premium ? " · Premium" : ""}</strong>
        <p class="sub">${escapar(t.descricao)}</p>${acao}</div>`;
    }).join("");
    alvo.innerHTML = `<h2>Temas</h2>
      <p class="sub">${dados.premium
        ? "Escolhe teu tema: fica salvo na conta e vale em todas as páginas e dispositivos. Novos temas entram no catálogo com o tempo."
        : "O tema oficial é a Pokébola. Premium troca de tema quando quiser, com a escolha salva na conta — e novos temas entram no catálogo com o tempo. Pré-visualiza por 60 segundos aí:"}</p>
      <div class="temas-grade">${cartoes}</div>
      <p class="sub">E no <a href="/perfil.html">Perfil</a>, Premium escolhe o Pokémon favorito de fundo.</p>`;
    alvo.querySelectorAll("[data-tema-escolher]").forEach((btn) => {
      btn.addEventListener("click", () => aplicarTema(btn.dataset.temaEscolher));
    });
  } catch (erro) {
    alvo.innerHTML = `<p class="sub">${escapar(erro.message)}</p>`;
  }
}

async function carregarEstatisticas() {
  const alvo = document.getElementById("estatisticas");
  if (!alvo) return;
  try {
    const dados = await buscarJSON("/api/premium/estatisticas");
    const raridades = Object.entries(dados.por_raridade)
      .map(([nome, v]) => `<tr><td>${escapar(nome)}</td><td>${escapar(v.unicas)}</td><td>${escapar(v.copias)}</td></tr>`)
      .join("");
    const faltantes = dados.faltantes_mais_raras
      .map((c) => `<li>${escapar(c.nome || c.id)} — ${escapar(c.raridade || "")} (${escapar(c.expansao || "")})</li>`)
      .join("");
    alvo.innerHTML = `
      <h2>Estatísticas avançadas</h2>
      <table><thead><tr><th>Raridade</th><th>Únicas</th><th>Cópias</th></tr></thead>
      <tbody>${raridades || '<tr><td colspan="3">Coleção vazia por enquanto.</td></tr>'}</tbody></table>
      <h3>Faltantes mais raras</h3>
      <ul>${faltantes || "<li>Nada faltando nas expansões que tu colecionas. 💀</li>"}</ul>
      <p><a class="botao-link" href="/api/premium/exportar.csv">Exportar coleção (CSV)</a></p>
`;
  } catch (erro) {
    alvo.innerHTML = `<p class="sub">${escapar(erro.message)}</p>`;
  }
}

async function iniciar() {
  await iniciarColecao();
  const conteudo = document.getElementById("conteudo");
  const params = new URLSearchParams(location.search);
  if (params.get("pagamento") === "ok") {
    mostrar("aviso", "Pagamento aprovado no Mercado Pago — o Premium ativa assim que a confirmação chegar (geralmente em segundos). Atualiza a página daqui a pouco.");
  } else if (params.get("pagamento")) {
    mostrar("aviso", "Pagamento não concluído. Nada foi liberado nem cobrado por aqui.");
  }
  try {
    const dados = await buscarJSON("/api/planos");
    const cartoes = dados.planos.map((p) => `
      <section class="painel plano">
        <h2>${escapar(p.rotulo)}</h2>
        <div class="numero-grande">${escapar(p.preco)}<span class="periodo">${escapar(p.periodo)}</span></div>
        <ul>
          <li>Detalhe da pontuação Pocket: pontos por raridade e por expansão</li>
          <li>Faltantes mais raras da tua coleção</li>
          <li>Detalhe do valor da coleção física: por expansão e por condição, além do total</li>
          <li>Match de troca no Brasil todo (grátis: só tua cidade)</li>
          <li>Histórico de preço longo + alertas de preço</li>
          <li>Ofertas de troca ilimitadas (grátis: até 5 ativas)</li>
          <li>Fichários compartilháveis ilimitados (grátis: 1)</li>
          <li>Selo Premium no perfil de trocas</li>
          <li>Wishlist ilimitada (grátis: até ${escapar(dados.wishlist_limite_gratis)})</li>
          <li>Catálogo de temas Premium (Floresta de vidro, Clareira, Energia e os próximos): troca quando quiser, escolha salva na conta + fundo só com cartas do teu Pokémon favorito</li>
        </ul>
        ${dados.premium
          ? '<p class="sub">Premium ativo na tua conta. 💀</p>'
          : dados.logado
            ? `<button type="button" class="botao-principal" data-assinar="${escapar(p.id)}">Assinar</button>`
            : '<a class="botao-principal botao-link-grande" href="/entrar.html">Entrar para assinar</a>'}
        ${dados.pagamento_configurado ? "" : '<p class="sub">Pagamento em breve — ainda estamos configurando o Mercado Pago.</p>'}
      </section>`).join("");
    conteudo.innerHTML = `
      <section class="painel plano">
        <h2>Grátis</h2>
        <div class="numero-grande">R$ 0</div>
        <ul>
          <li>Coleção Pocket completa com quantidade por carta</li>
          <li>Coleção física completa: condição, idioma, wishlist e repetidas pra troca</li>
          <li>Preço de referência das físicas e valor total da coleção física em R$</li>
          <li>Trocas com outros colecionadores, até 5 ofertas ativas (sem pagamento no app)</li>
          <li>Entrada rápida, analisador de troca justa, match na tua cidade</li>
          <li>Histórico de 30 dias, Pokédex de espécies, quanto falta pro deck</li>
          <li>1 fichário compartilhável 3×3</li>
          <li>Wishlist até ${escapar(dados.wishlist_limite_gratis)} cartas</li>
          <li>“Vale abrir esse pacote?”</li>
          <li>Perfil com pontuação Pocket por raridade</li>
          <li>Adicionar rápido pelo telefone, em lote</li>
          <li>1 conta, coleção na nuvem, login com Google ou e-mail</li>
          <li>Exportar tua coleção em CSV</li>
          <li>Tema oficial Pokébola (temas extras são Premium, com pré-visualização)</li>
        </ul>
      </section>
      ${cartoes}
      ${dados.premium ? '<section class="painel" id="estatisticas"><p class="sub">Carregando estatísticas…</p></section>' : ""}`;
    conteudo.querySelectorAll("[data-assinar]").forEach((btn) => {
      btn.addEventListener("click", () => assinar(btn.dataset.assinar));
    });
    carregarTemas();
    if (dados.premium) carregarEstatisticas();
  } catch (erro) {
    conteudo.innerHTML = `<div class="erro">${escapar(erro.message)}</div>`;
  }
}

iniciar();
