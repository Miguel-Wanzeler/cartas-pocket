"use strict";

/* Perfil: conta + plano + pontuação da coleção Pocket (raridade, não
   dinheiro) + valor de referência da coleção FÍSICA em R$ (separado,
   preço de mercado). Básico grátis pra todo mundo; detalhe (por
   raridade/expansão, faltantes mais raras, detalhe do valor físico)
   é Premium, igual às estatísticas dos Planos. */

function cartaoCarta(c, rotuloQtd) {
  const imagem = imagemCartaHTML(c);
  return `<article class="carta tenho">
    ${imagem}
    <div class="nome">${escapar(c.nome)}</div>
    <div class="detalhe">${escapar(c.id)} · ${escapar(rotuloRaridade(c.raridade))}</div>
    <div class="detalhe">${escapar(c.expansao || "")}${rotuloQtd ? " · " + escapar(rotuloQtd) : ""}</div>
    <div class="chip pessego">${formatarPontos(c.pontos)} pts</div>
  </article>`;
}

function tabelaPesos(pesos, pesoSem) {
  const ordem = ["One Diamond", "Two Diamond", "Three Diamond", "Four Diamond",
                 "One Star", "Two Star", "Three Star", "Crown", "None"];
  const linhas = ordem.filter((r) => r in pesos)
    .map((r) => `<tr><td>${escapar(rotuloRaridade(r))}</td><td><strong>${formatarPontos(pesos[r])} pts</strong> por cópia</td></tr>`)
    .join("");
  return `<details class="pesos"><summary>Como a pontuação é calculada?</summary>
    <p class="sub">Peso fixo por raridade, cada cópia conta. Sem raridade informada: ${formatarPontos(pesoSem)} pts. É uma régua nossa pra comparar coleções — carta digital do TCG Pocket não tem preço de mercado, então isto <strong>não é dinheiro</strong> nem valor de venda.</p>
    <table><thead><tr><th>Raridade</th><th>Pontos</th></tr></thead><tbody>${linhas}</tbody></table>
  </details>`;
}

/* Bloco da coleção física: valor total de referência, mais valiosas
   e câmbio rotulado. Se a API física falhar, o Perfil Pocket segue. */
function secaoFisicasHTML(valor) {
  const cabecalho = `<p class="secao-rotulo"><span class="chip pessego">Físicas · valor em R$</span></p>
    <h2>Valor da coleção física</h2>`;
  if (!valor) {
    return `<section class="painel">${cabecalho}
      <p class="sub">Valor de referência indisponível agora. Tuas cartas físicas continuam em <a href="/fisicas.html">Físicas</a>.</p>
    </section>`;
  }
  if (!valor.unicas) {
    return `<section class="painel">${cabecalho}
      <p class="sub">Nenhuma carta física marcada ainda. Marca o que tu tem no fichário em <a href="/fisicas.html">Físicas</a> e o valor de referência aparece aqui.</p>
    </section>`;
  }
  const cambio = rotuloCambio(valor.cambio);
  const maisValiosas = (valor.mais_valiosas || []).map((c) => `
    <article class="carta tenho">
      ${imagemCartaHTML(c)}
      <div class="nome">${escapar(c.nome || c.id)}</div>
      <div class="detalhe">${escapar(c.qtd)} cópia(s) · ${escapar(formatarBRL(c.preco_unitario_brl != null ? c.preco_unitario_brl : c.preco_brl))} cada</div>
      <div class="chip pessego">${escapar(formatarBRL(c.valor_brl != null ? c.valor_brl : c.total_brl))}</div>
    </article>`).join("");
  const detalhe = valor.detalhe_premium;
  let detalheHTML = "";
  if (detalhe && typeof detalhe === "object") {
    const tabelas = ["por_expansao", "por_condicao", "por_raridade"]
      .filter((chave) => detalhe[chave] && typeof detalhe[chave] === "object")
      .map((chave) => `<h3>${{ por_expansao: "Valor por expansão", por_condicao: "Valor por condição", por_raridade: "Valor por raridade" }[chave]}</h3>
        <table><thead><tr><th>${{ por_expansao: "Expansão", por_condicao: "Condição", por_raridade: "Raridade" }[chave]}</th><th>Valor</th></tr></thead><tbody>
        ${Object.entries(detalhe[chave]).map(([nome, v]) => {
          const total = (v && typeof v === "object")
            ? (v.total_brl != null ? v.total_brl : v.valor_brl) : v;
          return `<tr><td>${escapar(nome)}</td><td>${escapar(formatarBRL(total))}</td></tr>`;
        }).join("")}
        </tbody></table>`).join("");
    detalheHTML = `<h3>Detalhe Premium do valor 💀</h3>${tabelas ||
      '<p class="sub">Detalhe Premium ativo pra tua coleção física.</p>'}`;
  } else if (!valor.premium) {
    detalheHTML = `<p class="sub">No <strong>Premium</strong>: detalhe do valor físico por expansão e condição. <a href="/planos.html">Ver planos</a></p>`;
  }
  return `<section class="painel painel-valor">
    ${cabecalho}
    <div class="numero-grande">${escapar(formatarBRL(valor.total_brl))}</div>
    <p class="sub" style="margin:0">valor de referência · ${escapar(valor.unicas)} cartas únicas · ${escapar(valor.copias)} cópias${
      valor.sem_preco ? ` · ${escapar(valor.sem_preco)} carta(s) sem preço ainda, fora da conta` : ""}</p>
    ${cambio ? `<p class="sub">${escapar(cambio)}</p>` : ""}
    ${valor.aviso ? `<p class="sub">${escapar(valor.aviso)}</p>` : ""}
    ${maisValiosas ? `<h3>Mais valiosas</h3><div class="grade-cartas grade-raras">${maisValiosas}</div>` : ""}
    ${detalheHTML}
    <div class="acoes-conta">
      <a class="botao-secundario botao-link-grande" href="/fisicas.html">Minha coleção física</a>
      <a class="botao-secundario botao-link-grande" href="/trocas.html">Trocas</a>
    </div>
  </section>`;
}

async function iniciar() {
  await iniciarColecaoFisica();
  const conteudo = document.getElementById("conteudo");
  const eu = usuarioAtual() || { logado: false, premium: false };
  try {
    const [dadosExp, pontos, valorFisico] = await Promise.all([
      buscarJSON("/api/expansoes"),
      enviarJSON("/api/colecao/pontuacao", "POST", { itens: lerColecao() }),
      buscarValorFisico().catch(() => null),
    ]);
    avisoCacheVencido(document.getElementById("aviso-cache"), dadosExp.cache_vencido);
    const colecao = lerColecao();

    const plano = eu.premium
      ? `<span class="chip pessego">Premium</span> <span class="sub">ativo até ${formatarData(eu.premium_ate)}</span>`
      : `<span class="chip">Grátis</span> <a href="/planos.html">conhecer o Premium</a>`;
    const conta = eu.logado ? `
      <section class="painel">
        <h2>Conta</h2>
        <p><strong>${escapar(eu.email)}</strong></p>
        <p>Plano atual: ${plano}</p>
        <div class="acoes-conta">
          <a class="botao-principal botao-link-grande" href="/planos.html">${eu.premium ? "Ver planos" : "Assinar Premium"}</a>
          <a class="botao-secundario botao-link-grande" href="/adicionar.html">＋ Adicionar cartas</a>
        </div>
        <div class="acoes-conta">
          <a class="botao-secundario botao-link-grande" href="/api/premium/exportar.csv">Exportar coleção (CSV)</a>
          <button type="button" class="botao-secundario" id="btn-sair">Sair</button>
          <button type="button" class="botao-secundario" id="btn-sair-tudo">Sair de todos os aparelhos</button>
        </div>
      </section>
      <section class="painel formulario-conta" id="seguranca">
        <h2>Segurança da conta</h2>
        <div id="seguranca-conteudo"><p class="sub">Carregando…</p></div>
      </section>
      <section class="painel formulario-conta" id="excluir">
        <h2>Excluir minha conta</h2>
        <p class="sub">Apaga conta, sessões, vínculos sociais e coleção da nuvem, sem volta.${eu.tem_senha ? " Confirma com a tua senha." : " Confirma digitando o e-mail e entrando de novo com o Google."}</p>
        <label>${eu.tem_senha ? "Senha" : "E-mail da conta"}
          <input type="${eu.tem_senha ? "password" : "email"}" id="confirmar-excluir" autocomplete="${eu.tem_senha ? "current-password" : "off"}">
        </label>
        <div class="acoes-conta"><button type="button" class="botao-perigo" id="btn-excluir">Excluir conta e dados</button></div>
      </section>`
    : `
      <section class="painel">
        <h2>Conta</h2>
        <p class="sub">Tu não tá logado: a coleção abaixo mora só neste navegador. Com conta, ela salva na nuvem e aparece em qualquer aparelho.</p>
        <p>Plano atual: ${plano}</p>
        <div class="acoes-conta">
          <a class="botao-principal botao-link-grande" href="/entrar.html">Entrar / criar conta</a>
          <a class="botao-secundario botao-link-grande" href="/planos.html">Ver planos</a>
        </div>
      </section>`;

    const linhasExp = [...dadosExp.expansoes].reverse().map((e) => {
      const r = resumoExpansao(colecao, e.id, e.total_cartas);
      return `<div class="linha-expansao">
        <a href="/expansao.html?id=${encodeURIComponent(e.id)}">${escapar(e.nome)}</a>
        <span><strong>${escapar(r.unicas)}/${escapar(e.total_cartas)}</strong> (${escapar(r.pct)}%) · ${escapar(r.copias)} cópias · ❤️ ${escapar(r.wishlist)}</span>
        <div class="barra"><div style="width:${escapar(r.pct)}%"></div></div>
      </div>`;
    }).join("");

    const detalhe = pontos.detalhe_premium;
    const secaoPremium = detalhe ? `
      <section class="painel">
        <h2>Detalhe Premium 💀</h2>
        <p class="sub">Pontos de cartas repetidas: <strong>${formatarPontos(detalhe.pontos_repetidas)} pts</strong></p>
        <h3>Pontos por raridade</h3>
        <table><thead><tr><th>Raridade</th><th>Únicas</th><th>Cópias</th><th>Pontos</th></tr></thead><tbody>
        ${Object.entries(detalhe.por_raridade).map(([nome, v]) =>
          `<tr><td>${escapar(rotuloRaridade(nome))}</td><td>${escapar(v.unicas)}</td><td>${escapar(v.copias)}</td><td>${formatarPontos(v.pontos)}</td></tr>`).join("")}
        </tbody></table>
        <h3>Pontos por expansão</h3>
        <table><thead><tr><th>Expansão</th><th>Únicas</th><th>Cópias</th><th>Pontos</th></tr></thead><tbody>
        ${Object.entries(detalhe.por_expansao).map(([nome, v]) =>
          `<tr><td>${escapar(nome)}</td><td>${escapar(v.unicas)}</td><td>${escapar(v.copias)}</td><td>${formatarPontos(v.pontos)}</td></tr>`).join("")}
        </tbody></table>
        <h3>Faltantes mais raras</h3>
        ${detalhe.faltantes_mais_raras.length
          ? `<div class="grade-cartas grade-raras">${detalhe.faltantes_mais_raras.map((c) => cartaoCarta(c)).join("")}</div>`
          : '<p class="sub">Nada faltando nas expansões que tu colecionas. 💀</p>'}
      </section>`
    : `
      <section class="painel">
        <h2>Detalhe da pontuação</h2>
        <p class="sub">No <strong>Premium</strong>: pontos por raridade e por expansão, as faltantes mais raras e wishlist ilimitada.</p>
        <div class="acoes-conta"><a class="botao-principal botao-link-grande" href="/planos.html">Ver planos Premium</a></div>
      </section>`;

    conteudo.innerHTML = `
      ${secaoFavoritoHTML(eu)}
      ${secaoFisicasHTML(valorFisico)}
      <section class="painel painel-pontos">
        <p class="secao-rotulo"><span class="chip">Pocket · pontuação</span></p>
        <div class="numero-grande">${formatarPontos(pontos.pontos)} <span>pts</span></div>
        <p class="sub" style="margin:0">pontuação da coleção · ${formatarPontos(pontos.pontos_unicas)} pts só das únicas</p>
        <p><strong>${escapar(pontos.unicas)}/${escapar(pontos.total_cartas)}</strong> cartas únicas (${escapar(pontos.pct_completude)}%) ·
           ${escapar(pontos.copias)} cópias no total · ❤️ ${escapar(pontos.wishlist)} na wishlist</p>
        <div class="barra"><div style="width:${escapar(pontos.pct_completude)}%"></div></div>
        <p class="sub">${escapar(pontos.aviso)}</p>
        ${tabelaPesos(pontos.pesos, pontos.peso_sem_raridade)}
      </section>
      <section class="painel">
        <h2>Cartas mais raras que tu tem</h2>
        ${pontos.mais_raras_que_tenho.length
          ? `<div class="grade-cartas grade-raras">${pontos.mais_raras_que_tenho.map((c) => cartaoCarta(c, c.qtd + (c.qtd > 1 ? " cópias" : " cópia"))).join("")}</div>`
          : '<p class="sub">Nenhuma carta marcada ainda. <a href="/adicionar.html">Adiciona a primeira</a>.</p>'}
      </section>
      ${secaoPremium}
      <section class="painel">
        <h2>Progresso por expansão</h2>
        ${linhasExp}
      </section>
      ${conta}`;

    const sair = document.getElementById("btn-sair");
    if (sair) sair.addEventListener("click", async () => {
      await enviarJSON("/api/sair", "POST", {}).catch(() => {});
      location.href = "/";
    });
    const sairTudo = document.getElementById("btn-sair-tudo");
    if (sairTudo) sairTudo.addEventListener("click", async () => {
      await enviarJSON("/api/sair-de-tudo", "POST", {}).catch(() => {});
      location.href = "/";
    });
    if (eu.logado) carregarSeguranca(eu).catch(() => {});
    ligarFavorito(eu);
    const excluir = document.getElementById("btn-excluir");
    if (excluir) excluir.addEventListener("click", async () => {
      const erro = document.getElementById("erro");
      erro.hidden = true;
      const confirmacao = document.getElementById("confirmar-excluir").value;
      try {
        await enviarJSON("/api/excluir-conta", "POST", eu.tem_senha
          ? { email: "", senha: confirmacao }
          : { email: confirmacao, senha: "" });
        location.href = "/";
      } catch (e) {
        if (e.reautenticacao) {
          location.href = "/api/auth/google?reauth=" +
            encodeURIComponent(e.reautenticacao);
          return;
        }
        erro.textContent = e.message;
        erro.hidden = false;
        erro.scrollIntoView({ behavior: "smooth" });
      }
    });
  } catch (erro) {
    conteudo.innerHTML = `<div class="erro">${escapar(erro.message)}</div>`;
  }
}

iniciar();

/* Segurança: e-mail confirmado, 2FA TOTP, sessões/dispositivos e
   exportação completa. Tudo via API; segredo/códigos só aparecem
   uma vez, na tela, e nunca vão para localStorage. */
async function carregarSeguranca(eu) {
  const alvo = document.getElementById("seguranca-conteudo");
  if (!alvo) return;
  const dados = await buscarJSON("/api/conta/seguranca");
  const sessoes = (dados.sessoes || []).map((sessao) => `
    <div class="linha-expansao">
      <span>${sessao.atual ? "<strong>Este aparelho</strong>" : "Outro aparelho"}
        <span class="sub">${escapar(sessao.agente || "navegador desconhecido")}</span><br>
        <span class="sub">último uso: ${sessao.ultimo_uso_em
          ? escapar(formatarData(sessao.ultimo_uso_em)) : "—"}</span></span>
      ${sessao.atual ? "" : `<button type="button" class="botao-secundario"
        data-revogar="${escapar(sessao.id)}">Revogar</button>`}
    </div>`).join("");
  alvo.innerHTML = `
    <p>E-mail: <strong>${escapar(dados.email)}</strong> —
      ${dados.email_verificado ? "confirmado ✅"
        : dados.email_configurado
          ? 'não confirmado <button type="button" class="botao-secundario" id="btn-reenviar">Reenviar confirmação</button>'
          : "confirmação por e-mail em breve (envio ainda não configurado)"}</p>
    <p>Verificação em duas etapas (2FA): <strong>${dados.tem_2fa ? "ativa ✅" : "desativada"}</strong></p>
    <label>${eu.tem_senha
      ? (dados.tem_2fa ? "Senha + código para desativar" : "Senha para ativar o 2FA")
      : "Conta só com Google: vai pedir login Google de novo pra confirmar"}
      <input type="password" id="seg-senha" autocomplete="current-password"
        ${eu.tem_senha ? "" : "disabled placeholder='conta só com Google'"}>
    </label>
    <label>Código do autenticador
      <input type="text" id="seg-codigo" inputmode="numeric"
        autocomplete="one-time-code" maxlength="20">
    </label>
    <div class="acoes-conta">
      ${dados.tem_2fa
        ? '<button type="button" class="botao-secundario" id="btn-2fa-desativar">Desativar 2FA</button>'
        : '<button type="button" class="botao-secundario" id="btn-2fa-iniciar">Ativar 2FA</button>'}
      <a class="botao-secundario botao-link-grande" href="/api/conta/exportar.json">Exportar meus dados (JSON)</a>
    </div>
    <div id="seg-2fa-detalhe"></div>
    <p class="erro" id="seg-erro" hidden></p>
    <p class="aviso" id="seg-aviso" hidden></p>
    <h3>Aparelhos logados (${(dados.sessoes || []).length})</h3>
    ${sessoes || '<p class="sub">Nenhuma sessão ativa.</p>'}
    <div class="acoes-conta">
      <button type="button" class="botao-secundario" id="btn-revogar-outras">Revogar os outros aparelhos</button>
    </div>`;
  // Volta da reautenticação Google: avisa e deixa a ação a um clique
  // (excluir ainda pede o e-mail digitado; 2FA, o botão de novo).
  const params = new URLSearchParams(location.search);
  if (params.get("reautenticado")) {
    setTimeout(() => aviso(
      "Identidade confirmada com o Google ✅ Agora repete a ação " +
      "que tu queria fazer (vale por 10 minutos)."), 0);
  } else if (params.get("erro") === "reautenticacao") {
    setTimeout(() => erro(
      "Não deu para confirmar com o Google. Tenta de novo."), 0);
  }
  const erro = (msg) => {
    const el = document.getElementById("seg-erro");
    el.textContent = msg || ""; el.hidden = !msg;
  };
  const aviso = (msg) => {
    const el = document.getElementById("seg-aviso");
    el.textContent = msg || ""; el.hidden = !msg;
  };
  const senha = () => document.getElementById("seg-senha").value;
  const codigo = () => document.getElementById("seg-codigo").value.trim();
  const reenviar = document.getElementById("btn-reenviar");
  if (reenviar) reenviar.addEventListener("click", async () => {
    erro("");
    try {
      const r = await enviarJSON("/api/reenviar-confirmacao", "POST", {});
      aviso(r.detail || "E-mail enviado.");
    } catch (e) { erro(e.message); }
  });
  const iniciar = document.getElementById("btn-2fa-iniciar");
  if (iniciar) iniciar.addEventListener("click", async () => {
    erro("");
    try {
      const r = await enviarJSON("/api/2fa/iniciar", "POST",
        { senha: senha(), codigo: "" });
      document.getElementById("seg-2fa-detalhe").innerHTML = `
        <p class="sub">Adiciona esta chave no teu aplicativo autenticador
          (Google Authenticator, Authy…), depois digita o código de
          6 dígitos aqui em cima e confirma:</p>
        <p><code>${escapar(r.segredo)}</code></p>
        <p class="sub">Link para o app: <code>${escapar(r.otpauth)}</code></p>
        <div class="acoes-conta">
          <button type="button" class="botao-principal" id="btn-2fa-confirmar">Confirmar código e ativar</button>
        </div>`;
      document.getElementById("btn-2fa-confirmar")
        .addEventListener("click", async () => {
          erro("");
          try {
            const conf = await enviarJSON("/api/2fa/confirmar", "POST",
              { codigo: codigo(), senha: "" });
            document.getElementById("seg-2fa-detalhe").innerHTML = `
              <p><strong>2FA ativo! 💀</strong> ${escapar(conf.aviso || "")}</p>
              <p>${conf.codigos_recuperacao.map((c) =>
                `<code>${escapar(c)}</code>`).join("<br>")}</p>`;
            aviso("Guarda os códigos de recuperação antes de sair desta tela.");
          } catch (e) {
            if (e.reautenticacao) {
              location.href = "/api/auth/google?reauth=" +
                encodeURIComponent(e.reautenticacao);
              return;
            }
            erro(e.message);
          }
        });
    } catch (e) {
      if (e.reautenticacao) {
        location.href = "/api/auth/google?reauth=" +
          encodeURIComponent(e.reautenticacao);
        return;
      }
      erro(e.message);
    }
  });
  const desativar = document.getElementById("btn-2fa-desativar");
  if (desativar) desativar.addEventListener("click", async () => {
    erro("");
    try {
      await enviarJSON("/api/2fa/desativar", "POST",
        { senha: senha(), codigo: codigo() });
      aviso("2FA desativado.");
      carregarSeguranca(eu).catch(() => {});
    } catch (e) {
      if (e.reautenticacao) {
        location.href = "/api/auth/google?reauth=" +
          encodeURIComponent(e.reautenticacao);
        return;
      }
      erro(e.message);
    }
  });
  for (const botao of alvo.querySelectorAll("[data-revogar]")) {
    botao.addEventListener("click", async () => {
      erro("");
      try {
        await enviarJSON("/api/sessoes/" +
          encodeURIComponent(botao.dataset.revogar), "DELETE");
        carregarSeguranca(eu).catch(() => {});
      } catch (e) { erro(e.message); }
    });
  }
  document.getElementById("btn-revogar-outras")
    .addEventListener("click", async () => {
      erro("");
      try {
        await enviarJSON("/api/sessoes/revogar-outras", "POST", {});
        carregarSeguranca(eu).catch(() => {});
      } catch (e) { erro(e.message); }
    });
}


function secaoFavoritoHTML(eu) {
  if (!eu.premium) {
    return `<section class="painel">
      <p class="secao-rotulo"><span class="chip">Premium</span></p>
      <h2>🔒 Pokémon favorito de fundo</h2>
      <p class="sub">No Premium, tu escolhe teu Pokémon favorito e o fundo do app vira só cartas dele — ex.: Gengar, só Gengar nas bordas.</p>
      <div class="acoes-conta"><a class="botao-principal botao-link-grande" href="/planos.html">Desbloquear no Premium</a></div>
    </section>`;
  }
  const fav = eu.favorito;
  return `<section class="painel">
    <p class="secao-rotulo"><span class="chip pessego">Premium</span></p>
    <h2>Pokémon favorito</h2>
    ${fav ? `<div class="favorito-perfil">${fav.imagem ? `<img src="${escapar(fav.imagem)}" alt="Carta do ${escapar(fav.nome)}">` : `<div class="detalhe sem-imagem">${escapar(fav.nome)}<br><span>imagem ainda não publicada</span></div>`}
      <div><strong>${escapar(fav.nome)}</strong>
      <p class="sub">Aparecendo de fundo no app e no teu perfil. Busca outro pra trocar.</p></div></div>`
      : '<p class="sub">Busca teu Pokémon favorito: o fundo vira só cartas dele, no app inteiro e aqui no perfil.</p>'}
    <div class="ferramentas">
      <input id="favorito-busca" type="search" placeholder="Buscar Pokémon… ex.: Charizard" autocomplete="off">
    </div>
    <div class="resultados-favorito" id="favorito-resultados"></div>
    <p class="erro" id="favorito-erro" hidden></p>
  </section>`;
}

function ligarFavorito(eu) {
  const input = document.getElementById("favorito-busca");
  if (!input || !eu.premium) return;
  const alvo = document.getElementById("favorito-resultados");
  const erro = document.getElementById("favorito-erro");
  let timer;
  input.addEventListener("input", () => {
    clearTimeout(timer);
    const q = input.value.trim();
    if (q.length < 2) { alvo.innerHTML = ""; return; }
    timer = setTimeout(async () => {
      try {
        const dados = await buscarJSON(
          "/api/fisicas/buscar?q=" + encodeURIComponent(q) + "&limite=24");
        const vistos = new Set();
        const cartas = (dados.resultados || []).filter((c) => {
          if (!c.imagem || vistos.has(c.nome)) return false;
          vistos.add(c.nome); return true;
        }).slice(0, 12);
        alvo.innerHTML = cartas.map((c) => `
          <button type="button" data-nome="${escapar(c.nome)}" data-imagem="${escapar(c.imagem)}">
            <img loading="lazy" src="${escapar(c.imagem_pequena || c.imagem)}" data-fallback="${escapar(c.imagem)}" alt="Carta ${escapar(c.nome)}">
            ${escapar(c.nome)}
          </button>`).join("") ||
          '<p class="sub">Nenhum Pokémon com imagem nessa busca.</p>';
        alvo.querySelectorAll("button").forEach((btn) => {
          btn.addEventListener("click", async () => {
            erro.hidden = true;
            try {
              const r = await enviarJSON("/api/favorito", "PUT",
                { nome: btn.dataset.nome, imagem: btn.dataset.imagem });
              localStorage.setItem("cp-favorito", JSON.stringify(r.favorito));
              desenharFavorito(r.favorito);
              location.reload();
            } catch (e) {
              erro.textContent = e.message; erro.hidden = false;
            }
          });
        });
      } catch (e) {
        erro.textContent = e.message; erro.hidden = false;
      }
    }, 350);
  });
}
