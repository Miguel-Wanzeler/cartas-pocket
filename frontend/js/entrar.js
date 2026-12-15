"use strict";

function mostrarErro(mensagem) {
  const el = document.getElementById("erro");
  el.textContent = mensagem;
  el.hidden = !mensagem;
}

async function acao(url) {
  mostrarErro("");
  const email = document.getElementById("email").value.trim();
  const senha = document.getElementById("senha").value;
  try {
    await enviarJSON(url, "POST", { email, senha });
    // A migração da coleção local acontece ao carregar a próxima página.
    location.href = "/colecao.html";
  } catch (erro) {
    mostrarErro(erro.message);
  }
}

document.getElementById("btn-entrar").addEventListener("click", () => acao("/api/entrar"));
document.getElementById("btn-cadastrar").addEventListener("click", () => acao("/api/cadastrar"));
document.getElementById("senha").addEventListener("keydown", (e) => {
  if (e.key === "Enter") acao("/api/entrar");
});

document.getElementById("btn-excluir").addEventListener("click", async () => {
  mostrarErro("");
  try {
    await enviarJSON("/api/excluir-conta", "POST", {
      email: "", senha: document.getElementById("senha-excluir").value,
    });
    location.href = "/";
  } catch (erro) {
    mostrarErro(erro.message);
  }
});

(async () => {
  await iniciarColecao();
  if (_usuario) {
    document.getElementById("excluir").hidden = false;
    try {
      const eu = await (await fetch("/api/eu")).json();
      if (eu.tem_senha === false) {
        document.getElementById("senha-excluir").closest("label").hidden = true;
      }
    } catch { /* mantém o campo de senha visível */ }
  }
})();

// Login com Google: botão só habilita quando o servidor tem credenciais.
(async () => {
  const params = new URLSearchParams(location.search);
  if (params.get("erro") === "social") {
    mostrarErro("Não deu para entrar com o Google. Tenta de novo ou usa e-mail e senha.");
  } else if (params.get("social") === "indisponivel") {
    mostrarErro("Login com Google ainda não está configurado por aqui.");
  }
  try {
    const r = await fetch("/api/auth/google/status");
    const dados = await r.json();
    if (dados.google) {
      const btn = document.getElementById("btn-google");
      btn.disabled = false;
      document.getElementById("social-aviso").hidden = true;
      btn.addEventListener("click", () => { location.href = "/api/auth/google"; });
    }
  } catch { /* sem rede: botão fica desabilitado com o aviso */ }
})();
