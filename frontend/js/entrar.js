"use strict";

function mostrarErro(mensagem) {
  const el = document.getElementById("erro");
  el.textContent = mensagem;
  el.hidden = !mensagem;
}

function mostrarAviso(mensagem) {
  const el = document.getElementById("aviso");
  el.textContent = mensagem;
  el.hidden = !mensagem;
}

function mostrar2FA() {
  const secao = document.getElementById("secao-2fa");
  secao.hidden = false;
  secao.scrollIntoView({ behavior: "smooth" });
  document.getElementById("codigo-2fa").focus();
}

async function acao(url) {
  mostrarErro("");
  const email = document.getElementById("email").value.trim();
  const senha = document.getElementById("senha").value;
  try {
    const dados = await enviarJSON(url, "POST", { email, senha });
    if (dados && dados.precisa_2fa) { mostrar2FA(); return; }
    // A migração da coleção local acontece ao carregar a próxima página.
    location.href = "/colecao.html";
  } catch (erro) {
    mostrarErro(erro.message);
  }
}

document.getElementById("btn-entrar").addEventListener("click", () => acao("/api/entrar"));
document.getElementById("btn-cadastrar").addEventListener("click", async () => {
  // Cadastro responde genérico e NÃO loga direto (não enumera e-mail):
  // mostra o aviso e a pessoa confirma o e-mail / entra com a senha.
  mostrarErro(""); mostrarAviso("");
  const email = document.getElementById("email").value.trim();
  const senha = document.getElementById("senha").value;
  try {
    const dados = await enviarJSON("/api/cadastrar", "POST", { email, senha });
    mostrarAviso(dados.detail || "Conta criada. Entra com tua senha.");
  } catch (erro) { mostrarErro(erro.message); }
});
document.getElementById("senha").addEventListener("keydown", (e) => {
  if (e.key === "Enter") acao("/api/entrar");
});

let _temSenha = true;
document.getElementById("btn-excluir").addEventListener("click", async () => {
  mostrarErro("");
  const confirmacao = document.getElementById("senha-excluir").value;
  try {
    // Com senha: confirma com a senha. Só-social: digita o e-mail da conta.
    await enviarJSON("/api/excluir-conta", "POST", _temSenha
      ? { email: "", senha: confirmacao }
      : { email: confirmacao, senha: "" });
    location.href = "/";
  } catch (erro) {
    if (erro.reautenticacao) {
      location.href = "/api/auth/google?reauth=" +
        encodeURIComponent(erro.reautenticacao);
      return;
    }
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
        _temSenha = false;
        const campo = document.getElementById("senha-excluir");
        campo.type = "email";
        campo.autocomplete = "off";
        campo.closest("label").childNodes[0].textContent =
          "Digita o e-mail da conta (vai pedir login Google de novo) ";
      }
    } catch { /* mantém o campo de senha visível */ }
  }
})();

// Login com Google: botão só habilita quando o servidor tem credenciais.
(async () => {
  const params = new URLSearchParams(location.search);
  if (params.get("erro") === "social") {
    mostrarErro("Não deu para entrar com o Google. Tenta de novo ou usa e-mail e senha.");
  } else if (params.get("erro") === "2fa-bloqueado") {
    mostrarErro("Muitas tentativas de código 2FA nesta conta. Espera o bloqueio passar (até 30 min) e tenta de novo.");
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

document.getElementById("btn-2fa").addEventListener("click", async () => {
  mostrarErro("");
  try {
    await enviarJSON("/api/entrar/2fa", "POST",
      { codigo: document.getElementById("codigo-2fa").value.trim() });
    location.href = "/colecao.html";
  } catch (erro) { mostrarErro(erro.message); }
});

document.getElementById("btn-esqueci").addEventListener("click", async () => {
  mostrarErro(""); mostrarAviso("");
  const email = document.getElementById("email").value.trim();
  if (!email) { mostrarErro("Digita teu e-mail aqui em cima primeiro."); return; }
  try {
    const dados = await enviarJSON("/api/esqueci-senha", "POST", { email });
    mostrarAviso(dados.detail || "Se houver conta, enviamos o link.");
  } catch (erro) { mostrarErro(erro.message); }
});

// Links de e-mail chegam no fragmento (#confirmar=... / #redefinir=...),
// que não vai para o servidor nem para log. Limpa da barra ao ler.
(async () => {
  const params = new URLSearchParams(location.search);
  if (params.get("2fa") === "1") mostrar2FA();
  const hash = new URLSearchParams(location.hash.replace(/^#/, ""));
  const confirmar = hash.get("confirmar");
  const redefinir = hash.get("redefinir");
  if (confirmar || redefinir) {
    history.replaceState(null, "", location.pathname + location.search);
  }
  if (confirmar) {
    try {
      await enviarJSON("/api/confirmar-email", "POST", { token: confirmar });
      mostrarAviso("E-mail confirmado! 💀");
    } catch (erro) { mostrarErro(erro.message); }
  }
  if (redefinir) {
    const secao = document.getElementById("secao-redefinir");
    secao.hidden = false;
    secao.scrollIntoView({ behavior: "smooth" });
    document.getElementById("btn-redefinir")
      .addEventListener("click", async () => {
        mostrarErro("");
        try {
          await enviarJSON("/api/redefinir-senha", "POST", {
            token: redefinir,
            nova_senha: document.getElementById("senha-nova").value,
          });
          secao.hidden = true;
          mostrarAviso("Senha nova salva. Entra com ela aqui em cima.");
        } catch (erro) { mostrarErro(erro.message); }
      });
  }
  try {
    const status = await (await fetch("/api/conta/status")).json();
    if (!status.email_configurado) {
      document.getElementById("esqueci-aviso").textContent =
        "(recuperação por e-mail em breve — ainda estamos configurando o envio)";
    }
  } catch { /* mantém o botão; o servidor responde genérico */ }
})();
