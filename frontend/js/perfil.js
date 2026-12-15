"use strict";

/* Perfil: conta + plano + pontuação da coleção Pocket (raridade, não
   dinheiro) + valor de referência da coleção FÍSICA em R$ (separado,
   preço de mercado). Básico grátis pra todo mundo; detalhe (por
   raridade/expansão, faltantes mais raras, detalhe do valor físico)
   é Premium, igual às estatísticas dos Planos. */

function cartaoCarta(c, rotuloQtd) {
  const imagem = c.imagem_pequena
    ? `<img loading="lazy" src="${escapar(c.imagem_pequena)}" alt="Carta ${escapar(c.nome)}">`
    : '<div class="detalhe" style="padding:2rem 0">sem imagem</div>';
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
      <div class="detalhe">${c.qtd} cópia(s) · ${escapar(formatarBRL(c.preco_unitario_brl != null ? c.preco_unitario_brl : c.preco_brl))} cada</div>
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
    <p class="sub" style="margin:0">valor de referência · ${valor.unicas} cartas únicas · ${valor.copias} cópias${
      valor.sem_preco ? ` · ${valor.sem_preco} carta(s) sem preço ainda, fora da conta` : ""}</p>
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
      <section class="painel formulario-conta" id="excluir">
        <h2>Excluir minha conta</h2>
        <p class="sub">Apaga conta, sessões, vínculos sociais e coleção da nuvem, sem volta.${eu.tem_senha ? " Confirma com a tua senha." : " Confirma digitando o e-mail da conta."}</p>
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
        <span><strong>${r.unicas}/${e.total_cartas}</strong> (${r.pct}%) · ${r.copias} cópias · ❤️ ${r.wishlist}</span>
        <div class="barra"><div style="width:${r.pct}%"></div></div>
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
          `<tr><td>${escapar(rotuloRaridade(nome))}</td><td>${v.unicas}</td><td>${v.copias}</td><td>${formatarPontos(v.pontos)}</td></tr>`).join("")}
        </tbody></table>
        <h3>Pontos por expansão</h3>
        <table><thead><tr><th>Expansão</th><th>Únicas</th><th>Cópias</th><th>Pontos</th></tr></thead><tbody>
        ${Object.entries(detalhe.por_expansao).map(([nome, v]) =>
          `<tr><td>${escapar(nome)}</td><td>${v.unicas}</td><td>${v.copias}</td><td>${formatarPontos(v.pontos)}</td></tr>`).join("")}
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
      ${secaoFisicasHTML(valorFisico)}
      <section class="painel painel-pontos">
        <p class="secao-rotulo"><span class="chip">Pocket · pontuação</span></p>
        <div class="numero-grande">${formatarPontos(pontos.pontos)} <span>pts</span></div>
        <p class="sub" style="margin:0">pontuação da coleção · ${formatarPontos(pontos.pontos_unicas)} pts só das únicas</p>
        <p><strong>${pontos.unicas}/${pontos.total_cartas}</strong> cartas únicas (${pontos.pct_completude}%) ·
           ${pontos.copias} cópias no total · ❤️ ${pontos.wishlist} na wishlist</p>
        <div class="barra"><div style="width:${pontos.pct_completude}%"></div></div>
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
