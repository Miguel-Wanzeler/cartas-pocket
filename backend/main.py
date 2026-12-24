"""Cartas Pocket — fan app de coleção do TCG Pocket.

Rode local:  uvicorn backend.main:app --reload --port 8000
(na raiz do repo; veja o README)

Contas: e-mail + senha (Argon2id), sessão em cookie httpOnly, coleção na
nuvem em SQLite. Deslogado, a coleção continua no localStorage.
Segurança no padrão JungleGG: rate limiting, headers completos, validação
de payload e mensagens que não vazam se o e-mail existe.
"""
from __future__ import annotations

import base64
import fnmatch
import hashlib
import hmac
import json
import os
import secrets
import time
import unicodedata
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, RedirectResponse
from pydantic import BaseModel, Field

from backend import (contas, correio, fisicas, icones, limites,
                     pagamentos,
                     protecao_conta as protecao, social, trocas)
from backend.tcgdex import ClienteTCGdex, TCGdexIndisponivel, id_valido

RAIZ = Path(__file__).resolve().parent.parent
FRONTEND = RAIZ / "frontend"
COOKIE_SESSAO = "cp_sessao"
COOKIE_OAUTH = "cp_oauth"  # state/nonce/verifier, 10 min, httpOnly
COOKIE_DESAFIO = "cp_desafio_2fa"  # desafio 2FA do login, 5 min
COOKIE_REAUTH = "cp_reautenticado"  # reauth Google p/ ação sensível, 10 min
# Cookie Secure: CARTAS_POCKET_HTTPS=1 ou ambiente Railway (HTTPS no edge)
# ligam automaticamente — não depende de lembrar da env manual em produção.
HTTPS = (os.environ.get("CARTAS_POCKET_HTTPS") == "1"
         or bool(os.environ.get("RAILWAY_ENVIRONMENT")
                 or os.environ.get("RAILWAY_PUBLIC_DOMAIN")))

# openapi_url=None: mapa da API não fica público em produção.
app = FastAPI(title="Cartas Pocket", docs_url=None, redoc_url=None,
              openapi_url=None)
cliente = ClienteTCGdex()
cliente_fisicas = fisicas.ClienteFisicas()

# Rate limiting em memória, por IP: (limite, janela em segundos).
# Login/cadastro bem mais restritos que a API geral.
LIMITES = {
    "/api/entrar": (20, 300),
    "/api/cadastrar": (10, 300),
    "/api/excluir-conta": (5, 300),
    "/api/trocar-senha": (5, 300),
    "/api/sair-de-tudo": (10, 300),
    "/api/auth/google": (20, 300),
    "/api/auth/google/callback": (20, 300),
    "/api/premium/assinar": (10, 300),
    "/api/premium/webhook": (60, 60),
    "/api/buscar": (60, 60),
    "/api/colecao/pontuacao": (30, 60),
    # Cartas físicas + trocas. Chave pode ter método ("POST /api/trocas")
    # e curinga de trecho (".../*/proposta") para rotas com id.
    "/api/fisicas/buscar": (60, 60),
    "/api/fisicas/valor": (30, 60),
    "PUT /api/fisicas/colecao": (120, 60),
    "/api/fisicas/colecao/mesclar": (20, 60),
    "POST /api/trocas": (20, 300),
    "DELETE /api/trocas/*": (30, 300),
    "POST /api/trocas/*/proposta": (30, 300),
    "POST /api/trocas/propostas/*/responder": (30, 300),
    # Conta/2FA/e-mail: restritos como login.
    "/api/esqueci-senha": (5, 300),
    "/api/redefinir-senha": (10, 300),
    "/api/confirmar-email": (10, 300),
    "/api/reenviar-confirmacao": (5, 300),
    "/api/entrar/2fa": (10, 300),
    "/api/2fa/iniciar": (5, 300),
    "/api/2fa/confirmar": (10, 300),
    "/api/2fa/desativar": (5, 300),
    "DELETE /api/sessoes/*": (20, 300),
    "/api/conta/exportar.json": (10, 300),
    # Ferramentas caras (enriquecem muitas cartas / batem na TCGdex).
    "/api/trocas/analisar": (20, 60),
    "/api/fisicas/deck": (10, 60),
    "/api/fisicas/historico": (20, 60),
    "/api/fisicas/pokedex": (20, 60),
    "/api/trocas/match": (30, 60),
    "/api/ficharios/publico/*": (60, 60),
    "POST /api/trocas/sacola": (20, 300),
    "POST /api/ficharios": (10, 300),
}
LIMITE_GERAL = (180, 60)


def _limite_para(metodo: str, caminho: str) -> tuple[tuple[int, int], str]:
    """(limite, janela) e a chave do balde. Ordem: método+caminho,
    caminho, método+curinga, curinga, geral."""
    for chave in (f"{metodo} {caminho}", caminho):
        if chave in LIMITES:
            return LIMITES[chave], chave
    for chave, limite in LIMITES.items():
        if "*" not in chave:
            continue
        metodo_chave, _, padrao = chave.rpartition(" ")
        if metodo_chave and metodo_chave != metodo:
            continue
        if fnmatch.fnmatchcase(caminho, padrao):
            return limite, chave
    return LIMITE_GERAL, "geral"


def _ip_real(request: Request) -> str:
    # No Railway, o edge sobrescreve X-Real-IP/X-Forwarded-For (cliente
    # não forja pela borda pública) e a própria Railway recomenda
    # X-Real-IP p/ rate limit. Fora do Railway, header é forjável:
    # vale o IP do socket (uvicorn --proxy-headers só atrás de proxy
    # confiável, ver Procfile/README).
    if os.environ.get("RAILWAY_ENVIRONMENT") or \
            os.environ.get("RAILWAY_PUBLIC_DOMAIN"):
        real = request.headers.get("x-real-ip", "").strip()
        if real:
            import ipaddress
            try:
                return str(ipaddress.ip_address(real))
            except ValueError:
                pass
    return request.client.host if request.client else "?"


def _rate_limit(request: Request) -> bool:
    # Persistente no SQLite (backend/limites.py): restart/deploy não
    # zera a trava e réplicas com o mesmo banco compartilham.
    (limite, janela), balde = _limite_para(request.method, request.url.path)
    return limites.permitir(f"{_ip_real(request)}:{balde}", limite, janela)


# Trava progressiva por conta+IP (backend/limites.py): errar a senha
# de outra pessoa não tranca a vítima (DoS), só pausa o IP atacante.
def _login_bloqueado(email: str, request: Request) -> bool:
    return limites.login_bloqueado(email, _ip_real(request))


def _registrar_falha_login(email: str, request: Request) -> None:
    limites.registrar_falha_login(email, _ip_real(request))


def _limpar_falhas_login(email: str, request: Request) -> None:
    limites.limpar_falhas_login(email, _ip_real(request))


class LimiteCorpoMiddleware:
    """Teto de tamanho do corpo (413): sem isto, o Starlette lê tudo em
    memória. Conta os bytes de verdade (Content-Length pode mentir/faltar)."""

    LIMITE = 1_000_000  # mesclar 5.000 itens cabe com folga

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope.get("method") not in (
                "POST", "PUT", "PATCH", "DELETE"):
            return await self.app(scope, receive, send)
        corpo, total, mais = b"", 0, True
        while mais:
            mensagem = await receive()
            if mensagem["type"] == "http.disconnect":
                return
            pedaco = mensagem.get("body", b"")
            total += len(pedaco)
            if total > self.LIMITE:
                resposta = JSONResponse(
                    status_code=413, content={"detail": "Pedido grande demais."})
                return await resposta(scope, receive, send)
            corpo += pedaco
            mais = mensagem.get("more_body", False)

        async def replay():
            return {"type": "http.request", "body": corpo, "more_body": False}

        return await self.app(scope, replay, send)


app.add_middleware(LimiteCorpoMiddleware)


@app.exception_handler(RequestValidationError)
async def validacao_sem_eco(request: Request, exc: RequestValidationError):
    # O 422 padrão do FastAPI ecoa o `input` — inclusive a senha digitada,
    # que pode parar em log/proxy. Devolve só tipo/campo/mensagem.
    erros = [{"type": e.get("type"), "loc": e.get("loc"), "msg": e.get("msg")}
             for e in exc.errors()]
    return JSONResponse(status_code=422, content={"detail": erros})


@app.middleware("http")
async def seguranca(request: Request, call_next):
    if request.url.path.startswith("/api/") and not _rate_limit(request):
        resposta = JSONResponse(status_code=429, content={
            "detail": "Muitas tentativas. Espera um pouco e tenta de novo."})
    else:
        # Mutações exigem header próprio: junto do SameSite=Lax, barra CSRF.
        # Defesa extra: Origin presente tem de ser o próprio host (ou
        # origem permitida por env, ex.: app Capacitor futuro).
        origem = request.headers.get("origin", "")
        permitidas = {o.strip() for o in os.environ.get(
            "CARTAS_POCKET_ORIGENS_PERMITIDAS", "").split(",") if o.strip()}
        origem_ok = (not origem or origem in permitidas or
                     origem.split("://", 1)[-1] ==
                     request.headers.get("host", ""))
        if request.method in ("POST", "PUT", "DELETE") and \
                request.url.path != "/api/premium/webhook" and \
                (request.headers.get("x-cartas-pocket") != "1"
                 or not origem_ok):
            resposta = JSONResponse(status_code=403, content={"detail": "Pedido inválido."})
        else:
            resposta = await call_next(request)
    resposta.headers["Content-Security-Policy"] = (
        "default-src 'self'; img-src 'self' https://assets.tcgdex.net https://images.pokemontcg.io data:; "
        "style-src 'self'; "
        "script-src 'self' https://static.cloudflareinsights.com/beacon.min.js; "
        "connect-src 'self' https://cloudflareinsights.com; "
        "worker-src 'self'; manifest-src 'self'; object-src 'none'; "
        "base-uri 'self'; form-action 'self'; frame-ancestors 'none'"
        + ("; upgrade-insecure-requests" if HTTPS else "")
    )
    resposta.headers["Permissions-Policy"] = \
        "camera=(self), microphone=(), geolocation=()"
    resposta.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    resposta.headers["Cross-Origin-Opener-Policy"] = "same-origin"
    resposta.headers["Cross-Origin-Resource-Policy"] = "same-origin"
    resposta.headers["X-Content-Type-Options"] = "nosniff"
    resposta.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    resposta.headers["X-Frame-Options"] = "DENY"
    resposta.headers["X-Permitted-Cross-Domain-Policies"] = "none"
    if request.url.path.startswith("/api/"):
        resposta.headers["Cache-Control"] = "no-store"
    return resposta


def _indisponivel() -> HTTPException:
    return HTTPException(
        status_code=503,
        detail="A TCGdex (fonte dos dados das cartas) está indisponível agora "
               "e ainda não há cache salvo. Tenta de novo em alguns minutos.",
    )


def _usuario(request: Request) -> dict:
    usuario = contas.usuario_da_sessao(request.cookies.get(COOKIE_SESSAO))
    if not usuario:
        raise HTTPException(status_code=401, detail="Entra na tua conta primeiro.")
    return usuario


def _exigir_email_verificado(usuario: dict) -> None:
    """Ação sensível (oferta/proposta/sacola/assinatura) exige e-mail
    verificado: cadastro manual sem confirmação pode ser e-mail de
    outra pessoa. Enquanto o envio não estiver configurado, conta
    manual fica sem essas ações (Google já vem verificado) — nada é
    simulado; ver docs/email.md."""
    if not usuario.get("email_verificado"):
        detalhe = (
            "Confirma teu e-mail antes disso: te enviamos um link de "
            "confirmação (confere a caixa de entrada e o spam) — ou "
            "reenvia a confirmação na tela de perfil. Sem confirmar, "
            "ofertas, propostas e assinatura ficam pausadas."
            if correio.configurado() else
            "Isso exige e-mail confirmado, e o envio de confirmação "
            "ainda não está configurado por aqui. Entra com Google "
            "(e-mail já verificado) ou espera a ativação do e-mail "
            "para confirmar pelo link/reenviar na tela de perfil — "
            "ofertas, propostas e assinatura ficam pausadas até lá.")
        raise HTTPException(status_code=403, detail=detalhe)


def _exigir_reautenticacao(usuario: dict, acao: str,
                           request: Request) -> None:
    """Conta só-Google: ação sensível exige login Google fresco
    (reautenticação de até 10 min), não só a sessão aberta — sessão
    roubada não apaga a conta nem ativa 2FA do atacante."""
    if usuario["tem_senha"]:
        return
    if protecao.reautenticacao_valida(
            request.cookies.get(COOKIE_REAUTH), usuario["id"], acao,
            request.cookies.get(COOKIE_SESSAO)):
        return
    raise HTTPException(
        status_code=401,
        detail="Por segurança, confirma que é tu entrando de novo "
               "com o Google antes disso.",
        headers={"X-Reautenticacao": acao})


def _agente(request: Request | None) -> str:
    return request.headers.get("user-agent", "")[:160] if request else ""


def _resposta_com_sessao(usuario_id: int, email: str,
                         request: Request | None = None) -> JSONResponse:
    resposta = JSONResponse({"ok": True, "email": email})
    resposta.set_cookie(
        COOKIE_SESSAO, contas.criar_sessao(usuario_id, _agente(request)),
        max_age=contas.SESSAO_DIAS * 86400, httponly=True,
        samesite="lax", secure=HTTPS, path="/",
    )
    return resposta


def _resposta_login(usuario_id: int, email: str,
                    request: Request) -> JSONResponse:
    """Senha/Google certos: com 2FA ativo, ainda NÃO cria sessão —
    emite desafio curto em cookie httpOnly p/ o código."""
    if protecao.tem_2fa(usuario_id):
        restante = protecao.bloqueio_2fa_restante(usuario_id)
        if restante > 0:
            # Senha certa não emite desafio novo nem zera a trava.
            raise HTTPException(
                status_code=429,
                detail="Muitas tentativas de código 2FA nesta conta. "
                       f"Espera {max(1, restante // 60)} min e tenta "
                       "de novo.",
                headers={"Retry-After": str(restante)})
        resposta = JSONResponse(
            {"ok": True, "email": email, "precisa_2fa": True})
        resposta.set_cookie(
            COOKIE_DESAFIO, protecao.criar_desafio(usuario_id),
            max_age=protecao.TTL_DESAFIO_2FA, httponly=True,
            samesite="lax", secure=HTTPS, path="/api/entrar")
        return resposta
    return _resposta_com_sessao(usuario_id, email, request)


def _confirmar_senha(usuario: dict, senha: str,
                     request: Request) -> None:
    """Reautenticação de ação sensível, com a mesma trava progressiva
    do login (sessão roubada não vira oráculo de senha)."""
    if _login_bloqueado(usuario["email"], request):
        raise HTTPException(
            status_code=429,
            detail="Muitas tentativas para essa conta. Espera alguns "
                   "minutos e tenta de novo.")
    if contas.autenticar(usuario["email"], senha) != usuario["id"]:
        _registrar_falha_login(usuario["email"], request)
        raise HTTPException(status_code=401, detail="Senha incorreta.")


def _enviar_email_token(usuario_id: int, email: str, tipo: str) -> None:
    """Confirmação/recuperação: só com provedor configurado por env;
    sem ele, nada é enviado nem simulado. Falha é silenciosa."""
    if not correio.configurado():
        return
    try:
        token = protecao.emitir_token(usuario_id, tipo)
    except protecao.ProtecaoInvalida:
        return  # cooldown: já saiu um e-mail há pouco
    if tipo == "confirmacao":
        link = correio.link_token("confirmar", token)
        assunto = "Confirma teu e-mail — Cartas Pocket"
        texto = ("Oi! Confirma teu e-mail no Cartas Pocket abrindo "
                 f"este link (vale 24h):\n{link}\n\n"
                 "Se não foi tu, ignora esta mensagem.")
    else:
        link = correio.link_token("redefinir", token)
        assunto = "Redefinir tua senha — Cartas Pocket"
        texto = ("Oi! Para criar uma senha nova no Cartas Pocket, abre "
                 f"este link (vale 1h, uso único):\n{link}\n\n"
                 "Se não foi tu, ignora — tua senha continua a mesma.")
    if link:
        correio.enviar_async(email, assunto, texto)


class Credenciais(BaseModel):
    email: str = Field(max_length=254)
    senha: str = Field(max_length=128)


class ItemColecao(BaseModel):
    qtd: int = Field(ge=0, le=999)
    wish: bool = False


class ColecaoInteira(BaseModel):
    itens: dict[str, ItemColecao] = Field(max_length=5000)


@app.get("/api/saude")
def saude():
    return {"ok": True, "app": "Cartas Pocket"}


@app.post("/api/cadastrar")
def cadastrar(dados: Credenciais, request: Request):
    email = dados.email.strip().lower()
    if not contas.email_valido(email):
        raise HTTPException(status_code=422, detail="E-mail inválido.")
    if not protecao.senha_forte(dados.senha, email):
        raise HTTPException(
            status_code=422,
            detail="A senha precisa ter de 10 a 128 caracteres e não "
                   "pode ser uma senha comum nem o teu e-mail.")
    usuario_id = contas.criar_usuario(email, dados.senha)
    if usuario_id is not None:
        _enviar_email_token(usuario_id, email, "confirmacao")
    elif correio.configurado():
        # Já tinha conta: avisa a dona pelo e-mail (sem revelar nada
        # na resposta). Quem cadastrou e-mail alheio não ganha sessão
        # nem ações sensíveis sem confirmar; a dona recupera pelo
        # "esqueci minha senha", que revoga sessões do impostor.
        correio.enviar_async(
            email, "Tentativa de cadastro — Cartas Pocket",
            "Oi! Alguém tentou cadastrar este e-mail no Cartas "
            "Pocket, mas ele já tem conta. Se foi tu, é só entrar "
            "(ou usar 'Esqueci minha senha'). Se não foi tu, ignora "
            "— nenhuma conta nova foi criada.")
    # Resposta SEMPRE igual, exista ou não a conta, e sem sessão:
    # cadastro não enumera e-mail. Entra depois com a senha.
    return {"ok": True,
            "detail": "Se o e-mail estiver livre, a conta foi criada. "
                      + ("Te enviamos um link de confirmação — "
                         "confirma o e-mail e entra com tua senha. "
                         if correio.configurado() else
                         "Entra com tua senha; a confirmação de "
                         "e-mail ainda está sendo ativada por aqui. ")
                      + "Se já tiver conta, entra ou usa "
                        "\"Esqueci minha senha\"."}


@app.post("/api/entrar")
def entrar(dados: Credenciais, request: Request):
    email = dados.email.strip().lower()
    if _login_bloqueado(email, request):
        raise HTTPException(
            status_code=429,
            detail="Muitas tentativas para essa conta. Espera alguns "
                   "minutos e tenta de novo.")
    usuario_id = contas.autenticar(email, dados.senha) if contas.email_valido(email) else None
    if usuario_id is None:
        _registrar_falha_login(email, request)
        # Mesma mensagem exista ou não a conta.
        raise HTTPException(status_code=401, detail="E-mail ou senha incorretos.")
    _limpar_falhas_login(email, request)
    return _resposta_login(usuario_id, email, request)


class TrocarSenha(BaseModel):
    senha_atual: str = Field(max_length=128)
    nova_senha: str = Field(max_length=128)


@app.post("/api/trocar-senha")
def trocar_senha(dados: TrocarSenha, request: Request):
    usuario = _usuario(request)
    if not usuario["tem_senha"]:
        raise HTTPException(
            status_code=422,
            detail="Conta só com Google não tem senha para trocar.")
    _confirmar_senha(usuario, dados.senha_atual, request)
    if not protecao.senha_forte(dados.nova_senha, usuario["email"]):
        raise HTTPException(
            status_code=422,
            detail="A nova senha precisa ter de 10 a 128 caracteres e "
                   "não pode ser uma senha comum nem o teu e-mail.")
    contas.trocar_senha(usuario["id"], dados.nova_senha)  # revoga sessões
    return _resposta_com_sessao(usuario["id"], usuario["email"], request)


@app.post("/api/sair-de-tudo")
def sair_de_tudo(request: Request):
    usuario = _usuario(request)
    contas.encerrar_todas_sessoes(usuario["id"])
    resposta = JSONResponse({"ok": True})
    resposta.delete_cookie(COOKIE_SESSAO, path="/")
    return resposta


@app.post("/api/sair")
def sair(request: Request):
    contas.encerrar_sessao(request.cookies.get(COOKIE_SESSAO))
    resposta = JSONResponse({"ok": True})
    resposta.delete_cookie(COOKIE_SESSAO, path="/")
    return resposta


@app.get("/api/eu")
def eu(request: Request):
    usuario = contas.usuario_da_sessao(request.cookies.get(COOKIE_SESSAO))
    return {"logado": bool(usuario),
            "email": usuario["email"] if usuario else None,
            "tem_senha": usuario["tem_senha"] if usuario else None,
            "premium": usuario["premium"] if usuario else False,
            "premium_ate": usuario["premium_ate"] if usuario else None,
            "email_verificado": bool(usuario and
                                     usuario.get("email_verificado")),
            "tem_2fa": bool(usuario and protecao.tem_2fa(usuario["id"])),
            "tema": (usuario.get("tema") if usuario else None),
            # Tema ativo: salvo só vale com Premium; vencido volta ao
            # padrão mas a escolha fica guardada pra renovação.
            "tema_ativo": ((usuario.get("tema") or contas.TEMA_PADRAO)
                           if usuario and usuario["premium"]
                           else contas.TEMA_PADRAO),
            "favorito": ({"nome": usuario.get("favorito_nome"),
                          "imagem": usuario.get("favorito_imagem")}
                         if usuario and usuario["premium"]
                         and usuario.get("favorito_nome")
                         else None)}


class FavoritoPedido(BaseModel):
    nome: str = Field(max_length=80)
    imagem: str = Field(max_length=300)


@app.put("/api/favorito")
def definir_favorito(request: Request, dados: FavoritoPedido):
    """Pokémon favorito de fundo/perfil — recurso Premium."""
    usuario = _exigir_premium(request)
    nome = dados.nome.strip()
    imagem = dados.imagem.strip()
    if not nome or not imagem.startswith("https://assets.tcgdex.net/"):
        raise HTTPException(status_code=422,
                            detail="Escolhe um Pokémon da busca.")
    contas.definir_favorito(usuario["id"], nome, imagem)
    return {"ok": True, "favorito": {"nome": nome, "imagem": imagem}}


@app.get("/api/temas")
def temas(request: Request):
    usuario = contas.usuario_da_sessao(request.cookies.get(COOKIE_SESSAO))
    return {"temas": contas.TEMAS,
            "premium": bool(usuario and usuario["premium"]),
            "tema": (usuario.get("tema") if usuario else None),
            "tema_ativo": ((usuario.get("tema") or contas.TEMA_PADRAO)
                           if usuario and usuario["premium"]
                           else contas.TEMA_PADRAO)}


class TemaPedido(BaseModel):
    tema: str = Field(max_length=40)


@app.put("/api/tema")
def definir_tema(request: Request, dados: TemaPedido):
    """Trocar de tema é Premium; escolha salva na conta. Voltar ao
    padrão oficial (Pokébola) qualquer conta logada pode."""
    usuario = _usuario(request)
    tema = dados.tema.strip().lower()
    if tema not in contas.TEMAS_IDS:
        raise HTTPException(status_code=422, detail="Tema desconhecido.")
    if tema != contas.TEMA_PADRAO and not usuario["premium"]:
        raise HTTPException(
            status_code=403,
            detail="Temas extras são Premium. Vê os planos em /planos.html")
    contas.definir_tema(usuario["id"], None if tema == contas.TEMA_PADRAO else tema)
    return {"ok": True, "tema": tema, "tema_ativo": tema}


@app.post("/api/excluir-conta")
def excluir_conta(request: Request, dados: Credenciais):
    usuario = _usuario(request)
    if usuario["tem_senha"]:
        _confirmar_senha(usuario, dados.senha, request)
    else:
        # Conta só-Google: digitar o e-mail (que /api/eu entrega) não
        # prova nada. Exige reautenticação Google fresca + o e-mail.
        _exigir_reautenticacao(usuario, "excluir-conta", request)
        if dados.email.strip().lower() != usuario["email"]:
            raise HTTPException(
                status_code=401,
                detail="Para excluir, digita o e-mail da conta para "
                       "confirmar.")
    contas.excluir_usuario(usuario["id"])
    resposta = JSONResponse({"ok": True})
    resposta.delete_cookie(COOKIE_SESSAO, path="/")
    return resposta



# -- confirmação/recuperação de e-mail, 2FA e sessões -------------------
class EmailPedido(BaseModel):
    email: str = Field(max_length=254)


class TokenSenha(BaseModel):
    token: str = Field(max_length=200)
    nova_senha: str = Field(max_length=128)


class TokenPedido(BaseModel):
    token: str = Field(max_length=200)


class CodigoPedido(BaseModel):
    codigo: str = Field(max_length=32)
    senha: str = Field(default="", max_length=128)


@app.get("/api/conta/status")
def conta_status():
    """O que a tela pode oferecer sem prometer o que não há."""
    return {"email_configurado": correio.configurado(),
            "email_provedor": correio.provedor() if correio.configurado() else None}


@app.post("/api/esqueci-senha")
def esqueci_senha(dados: EmailPedido):
    # Resposta SEMPRE genérica: não revela se o e-mail tem conta, se
    # é só-Google ou se o provedor está configurado.
    email = dados.email.strip().lower()
    if contas.email_valido(email):
        usuario = protecao.usuario_por_email(email)
        if usuario and usuario["tem_senha"]:
            _enviar_email_token(usuario["id"], email, "redefinicao")
    if not correio.configurado():
        # Honesto p/ todo mundo (não revela conta): nada foi enviado.
        return {"ok": True,
                "detail": "A recuperação por e-mail ainda não está "
                          "configurada por aqui — nenhum link foi "
                          "enviado. Se tua conta é com Google, entra "
                          "pelo botão do Google."}
    return {"ok": True,
            "detail": "Se houver uma conta com esse e-mail, enviamos "
                      "um link para criar uma senha nova."}


@app.post("/api/redefinir-senha")
def redefinir_senha(dados: TokenSenha):
    if not protecao.senha_forte(dados.nova_senha):
        raise HTTPException(
            status_code=422,
            detail="A nova senha precisa ter de 10 a 128 caracteres e "
                   "não pode ser uma senha comum.")
    if not protecao.redefinir_senha(dados.token, dados.nova_senha):
        raise HTTPException(
            status_code=422,
            detail="Link inválido ou vencido. Pede um novo em "
                   "\"Esqueci minha senha\".")
    return {"ok": True}


@app.post("/api/confirmar-email")
def confirmar_email(dados: TokenPedido):
    if not protecao.confirmar_email(dados.token):
        raise HTTPException(
            status_code=422,
            detail="Link inválido ou vencido. Entra na conta e pede "
                   "um novo e-mail de confirmação.")
    return {"ok": True}


@app.post("/api/reenviar-confirmacao")
def reenviar_confirmacao(request: Request):
    usuario = _usuario(request)
    if usuario.get("email_verificado"):
        return {"ok": True, "detail": "Teu e-mail já está confirmado."}
    if not correio.configurado():
        raise HTTPException(
            status_code=503,
            detail="Envio de e-mail ainda não configurado por aqui.")
    try:
        token = protecao.emitir_token(usuario["id"], "confirmacao")
    except protecao.ProtecaoInvalida as erro:
        raise HTTPException(status_code=429, detail=str(erro))
    link = correio.link_token("confirmar", token)
    correio.enviar_async(
        usuario["email"], "Confirma teu e-mail — Cartas Pocket",
        "Oi! Confirma teu e-mail no Cartas Pocket abrindo este link "
        f"(vale 24h):\n{link}\n\nSe não foi tu, ignora esta mensagem.")
    return {"ok": True, "detail": "E-mail de confirmação enviado."}


@app.post("/api/entrar/2fa")
def entrar_2fa(dados: CodigoPedido, request: Request):
    dono = protecao.usuario_do_desafio(
        request.cookies.get(COOKIE_DESAFIO) or "")
    if dono is not None:
        restante = protecao.bloqueio_2fa_restante(dono)
        if restante > 0:
            raise HTTPException(
                status_code=429,
                detail="Muitas tentativas de código 2FA nesta conta. "
                       f"Espera {max(1, restante // 60)} min e tenta "
                       "de novo.",
                headers={"Retry-After": str(restante)})
    usuario_id = protecao.responder_desafio(
        request.cookies.get(COOKIE_DESAFIO) or "", dados.codigo)
    if usuario_id is None:
        raise HTTPException(
            status_code=401,
            detail="Código inválido ou desafio vencido. Entra de novo "
                   "e tenta o código atual do autenticador.")
    usuario = protecao.usuario_por_email_por_id(usuario_id)
    resposta = _resposta_com_sessao(usuario_id, usuario["email"], request)
    resposta.delete_cookie(COOKIE_DESAFIO, path="/api/entrar")
    return resposta


@app.get("/api/conta/seguranca")
def conta_seguranca(request: Request):
    usuario = _usuario(request)
    return {
        "email": usuario["email"],
        "email_verificado": bool(usuario.get("email_verificado")),
        "email_configurado": correio.configurado(),
        "tem_senha": usuario["tem_senha"],
        "tem_2fa": protecao.tem_2fa(usuario["id"]),
        "sessoes": protecao.listar_sessoes(
            usuario["id"], request.cookies.get(COOKIE_SESSAO)),
    }


def _exigir_2fa_livre(usuario_id: int) -> None:
    restante = protecao.bloqueio_2fa_restante(usuario_id)
    if restante > 0:
        raise HTTPException(
            status_code=429,
            detail="Muitas tentativas de código 2FA nesta conta. "
                   f"Espera {max(1, restante // 60)} min e tenta "
                   "de novo.",
            headers={"Retry-After": str(restante)})


@app.post("/api/2fa/iniciar")
def dois_fa_iniciar(dados: CodigoPedido, request: Request):
    usuario = _usuario(request)
    if usuario["tem_senha"]:
        _confirmar_senha(usuario, dados.senha, request)
    else:
        _exigir_reautenticacao(usuario, "2fa", request)
    try:
        return protecao.iniciar_2fa(usuario["id"], usuario["email"])
    except protecao.ProtecaoIndisponivel as erro:
        raise HTTPException(status_code=503, detail=str(erro))
    except protecao.ProtecaoInvalida as erro:
        raise HTTPException(status_code=409, detail=str(erro))


@app.post("/api/2fa/confirmar")
def dois_fa_confirmar(dados: CodigoPedido, request: Request):
    usuario = _usuario(request)
    _exigir_2fa_livre(usuario["id"])
    if not usuario["tem_senha"]:
        _exigir_reautenticacao(usuario, "2fa", request)
    try:
        codigos = protecao.confirmar_2fa(
            usuario["id"], dados.codigo,
            request.cookies.get(COOKIE_SESSAO))
    except protecao.ProtecaoInvalida as erro:
        raise HTTPException(status_code=422, detail=str(erro))
    return {"ok": True, "codigos_recuperacao": codigos,
            "aviso": "Guarda os códigos de recuperação num lugar "
                     "seguro: eles só aparecem agora e cada um vale "
                     "uma vez."}


@app.post("/api/2fa/desativar")
def dois_fa_desativar(dados: CodigoPedido, request: Request):
    usuario = _usuario(request)
    _exigir_2fa_livre(usuario["id"])
    if usuario["tem_senha"]:
        _confirmar_senha(usuario, dados.senha, request)
    else:
        _exigir_reautenticacao(usuario, "2fa", request)
    if not protecao.verificar_2fa(usuario["id"], dados.codigo):
        raise HTTPException(
            status_code=401,
            detail="Código do autenticador não confere.")
    protecao.desativar_2fa(usuario["id"],
                           request.cookies.get(COOKIE_SESSAO))
    return {"ok": True}


@app.get("/api/sessoes")
def sessoes_listar(request: Request):
    usuario = _usuario(request)
    return {"sessoes": protecao.listar_sessoes(
        usuario["id"], request.cookies.get(COOKIE_SESSAO))}


@app.delete("/api/sessoes/{sessao_id}")
def sessoes_revogar(sessao_id: str, request: Request):
    usuario = _usuario(request)
    if not protecao.revogar_sessao(usuario["id"], sessao_id):
        raise HTTPException(status_code=404,
                            detail="Sessão não encontrada.")
    return {"ok": True}


@app.post("/api/sessoes/revogar-outras")
def sessoes_revogar_outras(request: Request):
    usuario = _usuario(request)
    revogadas = protecao.revogar_outras_sessoes(
        usuario["id"], request.cookies.get(COOKIE_SESSAO) or "")
    return {"ok": True, "revogadas": revogadas}


@app.get("/api/conta/exportar.json")
def exportar_dados(request: Request):
    """Portabilidade LGPD completa: tudo que a conta guarda, num JSON.
    (O CSV continua sendo a coleção Pocket em planilha.)"""
    usuario = _usuario(request)
    dados = {
        "email": usuario["email"],
        "email_verificado": bool(usuario.get("email_verificado")),
        "premium_ate": usuario["premium_ate"],
        "colecao_pocket": contas.ler_colecao(usuario["id"]),
        "colecao_fisica": fisicas.ler_colecao(usuario["id"]),
        "trocas": trocas.minhas(usuario["id"]),
    }
    try:
        from backend import extras as _extras
        dados["cidade_uf"] = _extras.ler_local(usuario["id"])
        dados["ficharios"] = _extras.meus_ficharios(usuario["id"])
        dados["sacolas"] = _extras.minhas_sacolas(usuario["id"])
    except Exception:
        pass
    resposta = JSONResponse(dados)
    resposta.headers["Content-Disposition"] = \
        'attachment; filename="cartas-pocket-meus-dados.json"'
    return resposta


@app.get("/api/auth/google/status")
def google_status():
    return {"google": social.configurado()}


# Cookie do fluxo OAuth assinado (HMAC): state/nonce/verifier não podem
# ser forjados/alterados pelo cliente. Segredo de env ou efêmero do
# processo (o fluxo dura 10 min; com várias réplicas, defina a env).
_SEGREDO_OAUTH = (os.environ.get("CARTAS_POCKET_SECRET", "").strip()
                  or secrets.token_urlsafe(32)).encode()


def _assinar_oauth(dados: dict) -> str:
    bruto = base64.urlsafe_b64encode(json.dumps(dados).encode()).decode()
    assinatura = hmac.new(_SEGREDO_OAUTH, bruto.encode(),
                          hashlib.sha256).hexdigest()
    return f"{bruto}.{assinatura}"


def _ler_oauth(cookie: str | None) -> dict | None:
    if not cookie or "." not in cookie:
        return None
    bruto, assinatura = cookie.rsplit(".", 1)
    esperado = hmac.new(_SEGREDO_OAUTH, bruto.encode(),
                        hashlib.sha256).hexdigest()
    if not hmac.compare_digest(esperado, assinatura):
        return None
    try:
        dados = json.loads(base64.urlsafe_b64decode(bruto))
    except (ValueError, TypeError):
        return None
    return dados if isinstance(dados, dict) else None


@app.get("/api/auth/google")
def google_iniciar(request: Request, reauth: str = ""):
    """Login normal ou reautenticação (reauth=excluir-conta|2fa, só
    logado): força login fresco no Google e amarra à conta/ação."""
    reautenticar = reauth in protecao.ACOES_REAUTENTICACAO
    usuario = None
    if reautenticar:
        usuario = contas.usuario_da_sessao(
            request.cookies.get(COOKIE_SESSAO))
        if not usuario:
            return RedirectResponse("/entrar.html?erro=social",
                                    status_code=302)
    try:
        url, dados = social.iniciar(reautenticar=reautenticar)
    except social.SocialIndisponivel:
        return RedirectResponse("/entrar.html?social=indisponivel", status_code=302)
    if reautenticar:
        dados["reautenticar"] = True
        dados["reauth_acao"] = reauth
        dados["reauth_usuario_id"] = usuario["id"]
        # State amarrado à sessão atual: callback em outra sessão
        # (cookie roubado/trocado) não emite a prova.
        dados["reauth_sessao_hash"] = hashlib.sha256(
            (request.cookies.get(COOKIE_SESSAO) or "").encode()
        ).hexdigest()
    resposta = RedirectResponse(url, status_code=302)
    resposta.set_cookie(
        COOKIE_OAUTH, _assinar_oauth(dados), max_age=600, httponly=True,
        samesite="lax", secure=HTTPS, path="/api/auth/google",
    )
    return resposta


@app.get("/api/auth/google/callback")
def google_callback(request: Request, code: str = "", state: str = ""):
    guardado = _ler_oauth(request.cookies.get(COOKIE_OAUTH))
    try:
        identidade = social.concluir(code, state, guardado)
    except (social.SocialInvalido, social.SocialIndisponivel):
        resposta = RedirectResponse("/entrar.html?erro=social", status_code=302)
        resposta.delete_cookie(COOKIE_OAUTH, path="/api/auth/google")
        return resposta
    if guardado and guardado.get("reautenticar"):
        # Reautenticação: tem de ser a MESMA conta logada e a MESMA
        # identidade Google vinculada. Não cria sessão nova de login;
        # emite prova curta amarrada à ação e volta pro perfil.
        usuario = contas.usuario_da_sessao(
            request.cookies.get(COOKIE_SESSAO))
        acao = str(guardado.get("reauth_acao") or "")
        sessao_hash = hashlib.sha256(
            (request.cookies.get(COOKIE_SESSAO) or "").encode()
        ).hexdigest()
        if (not usuario
                or usuario["id"] != guardado.get("reauth_usuario_id")
                or not hmac.compare_digest(
                    sessao_hash,
                    str(guardado.get("reauth_sessao_hash") or ""))
                or acao not in protecao.ACOES_REAUTENTICACAO
                or not contas.identidade_confere(
                    usuario["id"], "google", identidade["sub"])):
            resposta = RedirectResponse(
                "/perfil.html?erro=reautenticacao", status_code=302)
            resposta.delete_cookie(COOKIE_OAUTH, path="/api/auth/google")
            return resposta
        resposta = RedirectResponse(
            f"/perfil.html?reautenticado={acao}", status_code=302)
        resposta.set_cookie(
            COOKIE_REAUTH,
            protecao.criar_reautenticacao(
                usuario["id"], acao,
                request.cookies.get(COOKIE_SESSAO)),
            max_age=protecao.TTL_REAUTENTICACAO, httponly=True,
            samesite="lax", secure=HTTPS, path="/api")
        resposta.delete_cookie(COOKIE_OAUTH, path="/api/auth/google")
        return resposta
    usuario_id = contas.vincular_ou_criar_social(
        "google", identidade["sub"], identidade["email"])
    if protecao.tem_2fa(usuario_id):
        if protecao.bloqueio_2fa_restante(usuario_id) > 0:
            resposta = RedirectResponse(
                "/entrar.html?erro=2fa-bloqueado", status_code=302)
            resposta.delete_cookie(COOKIE_OAUTH, path="/api/auth/google")
            return resposta
        # Google certo não pula o 2FA que o usuário ligou.
        resposta = RedirectResponse("/entrar.html?2fa=1", status_code=302)
        resposta.set_cookie(
            COOKIE_DESAFIO, protecao.criar_desafio(usuario_id),
            max_age=protecao.TTL_DESAFIO_2FA, httponly=True,
            samesite="lax", secure=HTTPS, path="/api/entrar")
        resposta.delete_cookie(COOKIE_OAUTH, path="/api/auth/google")
        return resposta
    resposta = RedirectResponse("/colecao.html", status_code=302)
    resposta.set_cookie(
        COOKIE_SESSAO, contas.criar_sessao(usuario_id, _agente(request)),
        max_age=contas.SESSAO_DIAS * 86400, httponly=True,
        samesite="lax", secure=HTTPS, path="/",
    )
    resposta.delete_cookie(COOKIE_OAUTH, path="/api/auth/google")
    return resposta


@app.get("/api/colecao")
def obter_colecao(request: Request):
    return {"itens": contas.ler_colecao(_usuario(request)["id"])}


@app.put("/api/colecao/{carta_id}")
def salvar_carta(carta_id: str, item: ItemColecao, request: Request):
    if not contas.CARTA_RE.match(carta_id):
        raise HTTPException(status_code=422, detail="Id de carta inválido.")
    try:
        contas.salvar_item(_usuario(request)["id"], carta_id, item.qtd, item.wish)
    except contas.LimiteWishlist:
        raise HTTPException(
            status_code=403,
            detail=f"Wishlist do plano grátis cheia ({contas.limite_wishlist()} "
                   "cartas). No Premium ela é ilimitada — vê em /planos.html")
    return {"ok": True}


@app.post("/api/colecao/mesclar")
def mesclar(dados: ColecaoInteira, request: Request):
    """Migração da coleção local para a conta, sem perder nada."""
    itens = {k: {"qtd": v.qtd, "wish": v.wish} for k, v in dados.itens.items()}
    return {"itens": contas.mesclar_colecao(_usuario(request)["id"], itens)}



class Assinatura(BaseModel):
    plano: str = Field(max_length=16)


def _exigir_premium(request: Request) -> dict:
    usuario = _usuario(request)
    if not usuario["premium"]:
        raise HTTPException(
            status_code=403,
            detail="Recurso Premium. Vê os planos em /planos.html")
    return usuario


@app.get("/api/planos")
def planos(request: Request):
    usuario = contas.usuario_da_sessao(request.cookies.get(COOKIE_SESSAO))
    return {
        "planos": pagamentos.planos_publicos(),
        "pagamento_configurado": pagamentos.configurado(),
        "logado": bool(usuario),
        "premium": bool(usuario and usuario["premium"]),
        "premium_ate": usuario["premium_ate"] if usuario else None,
        "wishlist_limite_gratis": contas.limite_wishlist(),
    }


@app.post("/api/premium/assinar")
def assinar(dados: Assinatura, request: Request):
    usuario = _usuario(request)
    _exigir_email_verificado(usuario)
    if dados.plano not in pagamentos.PLANOS:
        raise HTTPException(status_code=422, detail="Plano inválido.")
    try:
        url = pagamentos.criar_checkout(usuario["id"], usuario["email"],
                                        dados.plano)
    except pagamentos.PagamentoIndisponivel:
        # Sem credencial: aviso honesto, sem simular cobrança nem liberar.
        raise HTTPException(
            status_code=503,
            detail="Pagamento em breve — ainda estamos configurando o "
                   "Mercado Pago. Nada foi cobrado.")
    return {"checkout": url}


@app.post("/api/premium/webhook")
async def premium_webhook(request: Request):
    try:
        corpo = await request.json()
    except ValueError:
        corpo = {}
    data_id = str((corpo.get("data") or {}).get("id")
                  or request.query_params.get("data.id") or "")
    try:
        pagamentos.validar_assinatura_webhook(request.headers, data_id)
    except pagamentos.PagamentoIndisponivel:
        raise HTTPException(status_code=503, detail="Pagamento não configurado.")
    except pagamentos.WebhookInvalido:
        raise HTTPException(status_code=401, detail="Assinatura inválida.")
    if corpo.get("type") not in (None, "payment"):
        return {"ok": True, "ignorado": True}
    try:
        pagamento = pagamentos.buscar_pagamento(data_id)
    except pagamentos.WebhookInvalido:
        raise HTTPException(status_code=502, detail="Não deu para confirmar.")
    status = pagamento.get("status")
    if status not in ("approved", "refunded", "charged_back"):
        return {"ok": True, "status": status}
    referencia = str(pagamento.get("external_reference") or "")
    pedido = contas.obter_pedido_premium(referencia)
    if pedido:
        usuario_id = pedido["usuario_id"]
        plano = pedido["plano"]
        valor_esperado = pedido["valor_centavos"]
    else:
        # Referência legada "usuario:plano" (checkout anterior ao
        # pedido congelado): confere contra o preço atual.
        try:
            usuario_id_txt, plano = referencia.split(":", 1)
            usuario_id = int(usuario_id_txt)
            valor_esperado = None
        except ValueError:
            raise HTTPException(status_code=422, detail="Referência inválida.")
    if plano not in pagamentos.PLANOS:
        raise HTTPException(status_code=422, detail="Referência inválida.")
    dias = pagamentos.PLANOS[plano]["dias"]
    try:
        # Valor/moeda/coletor têm de bater com o pedido congelado
        # (tolerância só p/ cupom do MP / 1 centavo).
        valor_centavos = pagamentos.conferir_pagamento(
            pagamento, plano, valor_esperado)
    except pagamentos.WebhookInvalido:
        raise HTTPException(status_code=422, detail="Pagamento divergente.")
    try:
        estornado = pagamentos.valor_estornado_centavos(
            pagamento, valor_centavos)
    except pagamentos.WebhookInvalido:
        raise HTTPException(status_code=422,
                            detail="Pagamento divergente.")
    if status in ("refunded", "charged_back"):
        # Estorno/chargeback REMOVE o Premium deste pagamento,
        # idempotente e proporcional ao acumulado estornado
        # (sem valor parcial registrado = total).
        resultado = contas.revogar_pagamento(
            data_id, usuario_id, plano, dias, valor_centavos,
            estornado or None)
        resposta = {"ok": True, "status": status,
                    "premium_ate": resultado["premium_ate"],
                    "ja_revogado": resultado["ja_revogado"],
                    "valor_revogado_centavos":
                        resultado["valor_revogado_centavos"]}
        if not resultado["usuario_existe"]:
            resposta["ignorado"] = "usuario_inexistente"
        return resposta
    # approved: idempotente — replay do mesmo payment_id não credita
    # 2x, e approved tardio de pagamento já estornado não credita.
    resultado = contas.processar_pagamento(
        data_id, usuario_id, plano, dias, valor_centavos)
    if estornado > 0:
        # Estorno parcial: status continua approved no MP, com
        # transaction_amount_refunded acumulado. Revoga a fração.
        revogacao = contas.revogar_pagamento(
            data_id, usuario_id, plano, dias, valor_centavos, estornado)
        resposta = {"ok": True, "status": status,
                    "premium_ate": revogacao["premium_ate"],
                    "ja_processado": resultado["ja_processado"],
                    "ja_revogado": revogacao["ja_revogado"],
                    "valor_revogado_centavos":
                        revogacao["valor_revogado_centavos"]}
        if not revogacao["usuario_existe"]:
            resposta["ignorado"] = "usuario_inexistente"
        return resposta
    if not resultado["usuario_existe"]:
        # Conta apagada entre checkout e webhook: registra e encerra
        # (200 para o MP parar de retentar; estorno é manual).
        return {"ok": True, "status": status,
                "ignorado": "usuario_inexistente"}
    return {"ok": True, "status": status,
            "premium_ate": resultado["premium_ate"],
            "ja_processado": resultado["ja_processado"]}


_RANK_RARIDADE = {
    "Crown": 100, "Three Star": 90, "Two Star": 80, "One Star": 70,
    "Four Diamond": 60, "Three Diamond": 50, "Two Diamond": 40,
    "One Diamond": 30,
}


def _cartas_das_expansoes_presentes(colecao: dict) -> dict:
    """Detalhes (nome/raridade) só das expansões presentes na coleção."""
    detalhes = {}
    for set_id in sorted({c.split("-")[0] for c in colecao}):
        if not id_valido(set_id):
            continue
        try:
            expansao, _ = cliente.expansao(set_id)
        except TCGdexIndisponivel:
            continue
        for carta in expansao["cartas"]:
            detalhes[carta["id"]] = {**carta, "expansao": expansao["nome"]}
    return detalhes



# Pontuação de coleção: cartas do TCG Pocket são digitais, sem preço de
# mercado — isto NÃO é dinheiro. Peso transparente por raridade, mostrado
# na tela do perfil; cada cópia conta.
PESOS_RARIDADE = {
    "One Diamond": 10, "Two Diamond": 20, "Three Diamond": 40,
    "Four Diamond": 80, "One Star": 150, "Two Star": 300,
    "Three Star": 600, "Crown": 1000, "None": 5,
}
PESO_SEM_RARIDADE = 5


def _peso(raridade) -> int:
    return PESOS_RARIDADE.get(raridade or "", PESO_SEM_RARIDADE)


def _normalizar(texto) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", str(texto or ""))
                   if not unicodedata.combining(c)).lower().strip()


def _resumo_pontuacao(colecao: dict, premium: bool) -> dict:
    detalhes = _cartas_das_expansoes_presentes(colecao)
    try:
        expansoes, _ = cliente.expansoes()
    except TCGdexIndisponivel:
        expansoes = []
    total_geral = sum(e.get("total_cartas") or 0 for e in expansoes)
    unicas = copias = wishlist = pontos = pontos_unicas = 0
    por_raridade: dict[str, dict] = {}
    por_expansao: dict[str, dict] = {}
    tenho = []
    for carta_id, item in colecao.items():
        qtd = max(0, int(item.get("qtd") or 0))
        wish = bool(item.get("wish"))
        if wish:
            wishlist += 1
        if not qtd:
            continue
        detalhe = detalhes.get(carta_id, {})
        raridade = detalhe.get("raridade")
        peso = _peso(raridade)
        unicas += 1; copias += qtd
        pontos += peso * qtd; pontos_unicas += peso
        tenho.append({
            "id": carta_id, "nome": detalhe.get("nome") or carta_id,
            "numero": detalhe.get("numero"), "raridade": raridade,
            "expansao": detalhe.get("expansao") or carta_id.split("-")[0],
            "imagem_pequena": detalhe.get("imagem_pequena"),
            "qtd": qtd, "pontos": peso,
            "rank": _RANK_RARIDADE.get(raridade or "", 0)})
        for mapa, chave in ((por_raridade, raridade or "Sem raridade"),
                            (por_expansao, detalhe.get("expansao")
                             or carta_id.split("-")[0])):
            linha = mapa.setdefault(chave, {"unicas": 0, "copias": 0,
                                            "wishlist": 0, "pontos": 0})
            linha["unicas"] += 1; linha["copias"] += qtd
            linha["pontos"] += peso * qtd
    for carta_id, item in colecao.items():
        if item.get("wish"):
            detalhe = detalhes.get(carta_id, {})
            for mapa, chave in ((por_raridade, detalhe.get("raridade") or "Sem raridade"),
                                (por_expansao, detalhe.get("expansao")
                                 or carta_id.split("-")[0])):
                mapa.setdefault(chave, {"unicas": 0, "copias": 0,
                                        "wishlist": 0, "pontos": 0})["wishlist"] += 1
    tenho.sort(key=lambda c: (-c["rank"], -c["pontos"], c["nome"]))
    resultado = {
        "pontos": pontos, "pontos_unicas": pontos_unicas,
        "unicas": unicas, "copias": copias, "wishlist": wishlist,
        "total_cartas": total_geral,
        "pct_completude": round(unicas / total_geral * 1000) / 10 if total_geral else 0,
        "pesos": PESOS_RARIDADE, "peso_sem_raridade": PESO_SEM_RARIDADE,
        "mais_raras_que_tenho": tenho[:5],
        "premium": premium,
        "aviso": "Pontuação de coleção por raridade — carta digital do "
                 "TCG Pocket não tem preço de mercado; isto não é dinheiro.",
    }
    if premium:
        faltantes = []
        for carta_id, detalhe in detalhes.items():
            if colecao.get(carta_id, {}).get("qtd", 0) <= 0:
                faltantes.append({
                    "id": carta_id, "nome": detalhe.get("nome") or carta_id,
                    "numero": detalhe.get("numero"),
                    "raridade": detalhe.get("raridade"),
                    "expansao": detalhe.get("expansao"),
                    "imagem_pequena": detalhe.get("imagem_pequena"),
                    "pontos": _peso(detalhe.get("raridade")),
                    "rank": _RANK_RARIDADE.get(detalhe.get("raridade") or "", 0)})
        faltantes.sort(key=lambda c: (-c["rank"], -c["pontos"], c["nome"]))
        resultado["detalhe_premium"] = {
            "por_raridade": por_raridade, "por_expansao": por_expansao,
            "mais_raras_que_tenho": tenho[:20],
            "faltantes_mais_raras": faltantes[:20],
            "pontos_repetidas": pontos - pontos_unicas,
        }
    return resultado


@app.post("/api/colecao/pontuacao")
def pontuacao(dados: ColecaoInteira, request: Request):
    """Resumo/pontuação p/ perfil: logado usa a coleção da conta;
    deslogado, a coleção local enviada. Detalhe só p/ Premium."""
    usuario = contas.usuario_da_sessao(request.cookies.get(COOKIE_SESSAO))
    if usuario:
        colecao = contas.ler_colecao(usuario["id"])
        premium = bool(usuario["premium"])
    else:
        colecao = {k: {"qtd": v.qtd, "wish": v.wish}
                   for k, v in dados.itens.items()
                   if contas.CARTA_RE.match(k)}
        premium = False
    return _resumo_pontuacao(colecao, premium)


@app.get("/api/buscar")
def buscar(q: str = "", limite: int = 60):
    """Busca rápida em todas as expansões (adicionar pelo telefone):
    nome sem acento, id (A1-001) ou número. Dados do cache da TCGdex."""
    termo = _normalizar(q)[:60]
    if len(termo) < 2:
        return {"resultados": [], "termo": q}
    limite = max(1, min(120, limite))
    try:
        expansoes, _ = cliente.expansoes()
    except TCGdexIndisponivel:
        raise _indisponivel()
    resultados = []
    for e in expansoes:
        try:
            expansao, _ = cliente.expansao(e["id"])
        except TCGdexIndisponivel:
            continue
        for c in expansao["cartas"]:
            if (termo in _normalizar(c.get("nome"))
                    or termo in _normalizar(c.get("id"))
                    or termo == str(c.get("numero") or "")):
                resultados.append({**c, "expansao": expansao["nome"],
                                   "expansao_id": expansao["id"],
                                   "pontos": _peso(c.get("raridade"))})
                if len(resultados) >= limite:
                    return {"resultados": resultados, "termo": q,
                            "truncado": True}
    return {"resultados": resultados, "termo": q, "truncado": False}


@app.get("/api/premium/estatisticas")
def estatisticas(request: Request):
    usuario = _exigir_premium(request)
    colecao = contas.ler_colecao(usuario["id"])
    detalhes = _cartas_das_expansoes_presentes(colecao)
    por_raridade: dict[str, dict] = {}
    por_expansao: dict[str, dict] = {}
    for carta_id, item in colecao.items():
        detalhe = detalhes.get(carta_id, {})
        raridade = detalhe.get("raridade") or "Sem raridade"
        expansao = detalhe.get("expansao") or carta_id.split("-")[0]
        for mapa, chave in ((por_raridade, raridade), (por_expansao, expansao)):
            linha = mapa.setdefault(chave, {"unicas": 0, "copias": 0, "wishlist": 0})
            linha["unicas"] += 1 if item["qtd"] > 0 else 0
            linha["copias"] += item["qtd"]
            linha["wishlist"] += 1 if item["wish"] else 0
    # Faltantes mais raras nas expansões que o usuário já coleciona.
    faltantes = []
    for carta_id, detalhe in detalhes.items():
        if colecao.get(carta_id, {}).get("qtd", 0) <= 0:
            faltantes.append({
                "id": carta_id, "nome": detalhe.get("nome"),
                "raridade": detalhe.get("raridade"),
                "expansao": detalhe.get("expansao"),
                "rank": _RANK_RARIDADE.get(detalhe.get("raridade") or "", 0),
            })
    faltantes.sort(key=lambda c: -c["rank"])
    return {
        "por_raridade": por_raridade,
        "por_expansao": por_expansao,
        "faltantes_mais_raras": faltantes[:20],
        "premium_ate": usuario["premium_ate"],
    }


@app.get("/api/premium/exportar.csv")
def exportar_csv(request: Request):
    # Exportar os próprios dados é direito (LGPD), não recurso Premium:
    # qualquer conta logada exporta. A rota mantém o nome por compat.
    usuario = _usuario(request)
    colecao = contas.ler_colecao(usuario["id"])
    detalhes = _cartas_das_expansoes_presentes(colecao)

    def campo(valor) -> str:
        texto = str(valor if valor is not None else "")
        # CSV injection: célula começando com = + - @ vira fórmula na
        # planilha; prefixo ' neutraliza (nome vem de fonte externa).
        if texto.lstrip()[:1] in ("=", "+", "-", "@", "\t", "\r"):
            texto = "'" + texto
        return '"' + texto.replace('"', '""') + '"'

    linhas = ["carta_id,nome,expansao,raridade,quantidade,wishlist"]
    for carta_id in sorted(colecao):
        item = colecao[carta_id]
        detalhe = detalhes.get(carta_id, {})
        linhas.append(",".join([
            campo(carta_id), campo(detalhe.get("nome")),
            campo(detalhe.get("expansao")), campo(detalhe.get("raridade")),
            str(item["qtd"]), "sim" if item["wish"] else "nao",
        ]))
    return PlainTextResponse(
        "\n".join(linhas) + "\n", media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition":
                 'attachment; filename="cartas-pocket-colecao.csv"'})


@app.get("/api/expansoes")
def listar_expansoes():
    try:
        expansoes, stale = cliente.expansoes()
    except TCGdexIndisponivel:
        raise _indisponivel()
    return {"expansoes": expansoes, "cache_vencido": stale,
            "fonte": "TCGdex (api.tcgdex.net), dados em pt-BR"}


@app.get("/api/expansoes/{set_id}")
def detalhe_expansao(set_id: str):
    if not id_valido(set_id):
        raise HTTPException(status_code=422, detail="Id de expansão inválido.")
    try:
        expansao, stale = cliente.expansao(set_id)
    except TCGdexIndisponivel:
        raise _indisponivel()
    expansao = dict(expansao)
    expansao["cache_vencido"] = stale
    expansao["fonte"] = "TCGdex (api.tcgdex.net), dados em pt-BR"
    return expansao


# -- Cartas físicas + trocas ------------------------------------------
# Catálogo/preço/câmbio em backend/fisicas.py; ofertas/propostas em
# backend/trocas.py. Preço é referência internacional convertida
# (Cardmarket EUR / TCGplayer USD), nunca LigaPokémon.


def _fisica_ou_erro(funcao):
    try:
        return funcao()
    except fisicas.FisicaNaoEncontrada:
        raise HTTPException(status_code=404, detail="Não encontrado.")
    except TCGdexIndisponivel:
        raise _indisponivel()


@app.get("/api/fisicas/expansoes")
def fisicas_expansoes():
    expansoes, stale = _fisica_ou_erro(cliente_fisicas.expansoes)
    return {"expansoes": expansoes, "cache_vencido": stale,
            "fonte": "TCGdex (api.tcgdex.net), expansões físicas em pt, "
                     "nome em inglês quando o pt ainda não tem"}


@app.get("/api/fisicas/expansoes/{set_id}")
def fisicas_expansao(set_id: str):
    if not fisicas.set_id_valido(set_id):
        raise HTTPException(status_code=422, detail="Id de expansão inválido.")
    expansao, stale = _fisica_ou_erro(lambda: cliente_fisicas.expansao(set_id))
    expansao = dict(expansao)
    expansao["cache_vencido"] = stale
    expansao["fonte"] = "TCGdex (api.tcgdex.net), pt com fallback en"
    return expansao


@app.get("/api/fisicas/buscar")
def fisicas_buscar(q: str = "", limite: int = 60):
    resultados, truncado, stale = _fisica_ou_erro(
        lambda: cliente_fisicas.buscar(q, limite))
    return {"resultados": resultados, "termo": q, "truncado": truncado,
            "limite": max(1, min(120, limite)), "cache_vencido": stale,
            "aviso": "Busca na TCGdex por nome (pt/en, pedaço do nome) "
                     "ou número exato; a lista breve não traz raridade "
                     "— ela vem no detalhe da expansão/carta."}


@app.get("/api/fisicas/carta/{carta_id}")
def fisicas_carta(carta_id: str):
    if not fisicas.carta_id_valido(carta_id):
        raise HTTPException(status_code=422, detail="Id de carta inválido.")
    carta, stale = _fisica_ou_erro(lambda: cliente_fisicas.carta(carta_id))
    carta = dict(carta)
    carta["cache_vencido"] = stale
    carta["links_brasil"] = _links_brasil(carta.get("nome"),
                                          carta.get("numero"))
    return carta


class ItemFisica(BaseModel):
    carta_id: str = Field(max_length=40)
    condicao: str = Field(default="NM", max_length=8)
    idioma: str = Field(default="pt", max_length=8)
    qtd: int = Field(default=0, ge=0, le=999)
    qtd_troca: int = Field(default=0, ge=0, le=999)
    wish: bool = False


class ColecaoFisicaMesclar(BaseModel):
    itens: list[ItemFisica] = Field(max_length=5000)


def _validar_item_fisica(item: ItemFisica) -> tuple[str, str, str]:
    condicao = item.condicao.strip().upper()
    idioma = item.idioma.strip().lower()
    if not fisicas.carta_id_valido(item.carta_id):
        raise HTTPException(status_code=422, detail="Id de carta inválido.")
    if condicao not in fisicas.CONDICOES:
        raise HTTPException(
            status_code=422,
            detail="Condição inválida: usa NM, SP, MP ou HP.")
    if idioma not in fisicas.IDIOMAS:
        raise HTTPException(status_code=422, detail="Idioma inválido.")
    if item.qtd_troca > item.qtd:
        raise HTTPException(
            status_code=422,
            detail="Quantidade para troca não pode passar da quantidade.")
    return item.carta_id, condicao, idioma


@app.get("/api/fisicas/colecao")
def fisicas_colecao(request: Request):
    return {"itens": fisicas.ler_colecao(_usuario(request)["id"])}


@app.put("/api/fisicas/colecao")
def fisicas_salvar_item(item: ItemFisica, request: Request):
    carta_id, condicao, idioma = _validar_item_fisica(item)
    try:
        fisicas.salvar_item(_usuario(request)["id"], carta_id, condicao,
                            idioma, item.qtd, item.qtd_troca, item.wish)
    except contas.LimiteWishlist:
        raise HTTPException(
            status_code=403,
            detail=f"Wishlist do plano grátis cheia ({contas.limite_wishlist()} "
                   "cartas). No Premium ela é ilimitada — vê em /planos.html")
    return {"ok": True}


@app.post("/api/fisicas/colecao/mesclar")
def fisicas_mesclar(dados: ColecaoFisicaMesclar, request: Request):
    """Migração da coleção física local para a conta, sem perder nada:
    maior qtd/qtd_troca, wish é OU. Item inválido é ignorado e contado."""
    itens, ignorados = fisicas.mesclar_colecao(
        _usuario(request)["id"], [i.model_dump() for i in dados.itens])
    return {"itens": itens, "ignorados": ignorados}


class ValorFisica(BaseModel):
    itens: list[ItemFisica] = Field(default_factory=list, max_length=1000)


@app.post("/api/fisicas/valor")
def fisicas_valor(dados: ValorFisica, request: Request):
    """Valor estimado da coleção física. Logado usa a conta; deslogado,
    os itens enviados. Condição NÃO altera o preço: é referência NM
    internacional convertida pelo câmbio, não LigaPokémon. Detalhe
    por expansão/condição só no Premium."""
    usuario = contas.usuario_da_sessao(request.cookies.get(COOKIE_SESSAO))
    if usuario:
        itens = fisicas.ler_colecao(usuario["id"])
        premium = bool(usuario["premium"])
    else:
        itens = [i.model_dump() for i in dados.itens]
        premium = False
    detalhes: dict[str, dict | None] = {}

    def detalhe(carta_id: str):
        if carta_id not in detalhes:
            try:
                detalhes[carta_id], _ = cliente_fisicas.carta(carta_id)
            except (fisicas.FisicaNaoEncontrada, TCGdexIndisponivel,
                    ValueError):
                detalhes[carta_id] = None
        return detalhes[carta_id]

    total = 0.0
    copias = ignorados = 0
    sem_preco_ids: set[str] = set()
    sem_preco_copias = 0
    linhas = []
    por_expansao: dict[str, dict] = {}
    por_condicao: dict[str, dict] = {}
    for item in itens:
        carta_id = str(item.get("carta_id") or "")
        qtd = max(0, min(999, int(item.get("qtd") or 0)))
        if not qtd:
            continue
        if not fisicas.carta_id_valido(carta_id):
            ignorados += 1
            continue
        condicao = str(item.get("condicao") or "NM").strip().upper()
        if condicao not in fisicas.CONDICOES:
            condicao = "NM"
        idioma = str(item.get("idioma") or "pt").strip().lower()
        copias += qtd
        carta = detalhe(carta_id)
        preco = (carta or {}).get("preco") or {}
        unitario = preco.get("brl_estimado")
        if unitario is None:
            sem_preco_ids.add(carta_id)
            sem_preco_copias += qtd
            valor_linha = None
        else:
            valor_linha = round(unitario * qtd, 2)
            total += valor_linha
            linhas.append({
                "id": carta_id, "nome": carta.get("nome") or carta_id,
                "numero": carta.get("numero"),
                "raridade": carta.get("raridade"),
                "expansao": carta.get("expansao"),
                "expansao_id": carta.get("expansao_id"),
                "imagem_pequena": carta.get("imagem_pequena"),
                "condicao": condicao, "idioma": idioma, "qtd": qtd,
                "preco_unitario_brl": unitario,
                "valor_brl": valor_linha,
                "preco_fonte": preco.get("brl_fonte"),
            })
        if premium:
            expansao = (carta or {}).get("expansao") or carta_id.rsplit("-", 1)[0]
            for mapa, chave in ((por_expansao, expansao),
                                (por_condicao, condicao)):
                linha = mapa.setdefault(chave, {"valor_brl": 0.0,
                                                "copias": 0, "unicas": set()})
                linha["valor_brl"] = round(
                    linha["valor_brl"] + (valor_linha or 0), 2)
                linha["copias"] += qtd
                linha["unicas"].add(carta_id)
    linhas.sort(key=lambda l: -l["valor_brl"])
    cambio = cliente_fisicas.cambio()
    resultado = {
        "total_brl": round(total, 2),
        "copias": copias,
        "unicas": len({str(i.get("carta_id")) for i in itens
                       if int(i.get("qtd") or 0) > 0
                       and fisicas.carta_id_valido(str(i.get("carta_id") or ""))}),
        "sem_preco": len(sem_preco_ids),
        "sem_preco_copias": sem_preco_copias,
        "ignorados": ignorados,
        "mais_valiosas": linhas[:5],
        "cambio": cambio,
        "premium": premium,
        "aviso": "Valor de referência NM internacional (Cardmarket EUR / "
                 "TCGplayer USD) convertida pelo câmbio; a condição da "
                 "carta não altera o preço e isto não é preço da "
                 "LigaPokémon nem do mercado brasileiro.",
    }
    if premium:
        for mapa in (por_expansao, por_condicao):
            for linha in mapa.values():
                linha["unicas"] = len(linha["unicas"])
        resultado["detalhe_premium"] = {
            "por_expansao": por_expansao,
            "por_condicao": por_condicao,
            "mais_valiosas": linhas[:20],
        }
    return resultado


def _enriquecer_cartas(carta_ids) -> dict:
    """Nome/imagem/preço de referência por carta (cache 24h); falha da
    fonte vira nome = id e preço null, nunca derruba a listagem."""
    enriquecidas = {}
    for carta_id in dict.fromkeys(carta_ids):
        try:
            carta, _ = cliente_fisicas.carta(carta_id)
            enriquecidas[carta_id] = {
                "nome": carta.get("nome") or carta_id,
                "numero": carta.get("numero"),
                "raridade": carta.get("raridade"),
                "expansao": carta.get("expansao"),
                "expansao_id": carta.get("expansao_id"),
                "imagem": carta.get("imagem"),
                "imagem_pequena": carta.get("imagem_pequena"),
                "preco_ref_brl": (carta.get("preco") or {}).get("brl_estimado"),
                "preco_fonte": (carta.get("preco") or {}).get("brl_fonte"),
            }
        except (fisicas.FisicaNaoEncontrada, TCGdexIndisponivel, ValueError):
            enriquecidas[carta_id] = {
                "nome": carta_id, "numero": None, "raridade": None,
                "expansao": None, "expansao_id": None, "imagem": None,
                "imagem_pequena": None, "preco_ref_brl": None,
                "preco_fonte": None}
    return enriquecidas


class OfertaTroca(BaseModel):
    carta_id: str = Field(max_length=40)
    qtd: int = Field(default=1, ge=1, le=999)
    condicao: str = Field(default="NM", max_length=8)
    idioma: str = Field(default="pt", max_length=8)
    procura_texto: str = Field(default="", max_length=280)


class PropostaTroca(BaseModel):
    oferece_carta_id: str = Field(max_length=40)
    oferece_qtd: int = Field(default=1, ge=1, le=999)
    mensagem: str = Field(default="", max_length=500)


class ResponderProposta(BaseModel):
    aceitar: bool | None = None
    status: str | None = Field(default=None, max_length=16)


def _texto_limpo(texto: str) -> str:
    return "".join(c for c in texto if c >= " " or c == "\n").strip()


@app.get("/api/trocas")
def trocas_listar(request: Request, q: str = "", limite: int = 50):
    """Ofertas ativas públicas, sem e-mail nem contato do dono."""
    usuario = contas.usuario_da_sessao(request.cookies.get(COOKIE_SESSAO))
    ofertas = trocas.listar_ativas(limite=200)
    cartas = _enriquecer_cartas([o["carta_id"] for o in ofertas])
    termo = _normalizar(q)[:60]
    resultado = []
    for oferta in ofertas:
        carta = cartas[oferta["carta_id"]]
        if termo and termo not in _normalizar(
                f"{carta['nome']} {oferta['carta_id']} "
                f"{oferta['procura_texto']}"):
            continue
        resultado.append({
            "id": oferta["id"], "carta_id": oferta["carta_id"],
            "qtd": oferta["qtd"], "condicao": oferta["condicao"],
            "idioma": oferta["idioma"],
            "procura_texto": oferta["procura_texto"],
            "criado_em": oferta["criado_em"],
            "minha": bool(usuario and usuario["id"] == oferta["usuario_id"]),
            "dono_premium": bool(oferta.get("dono_premium")),
            "carta": carta,
        })
        if len(resultado) >= max(1, min(100, limite)):
            break
    return {"ofertas": resultado, "termo": q,
            "aviso": "Preço de referência internacional convertido; "
                     "sem contato público — proposta só dentro do app."}


@app.post("/api/trocas")
def trocas_publicar(dados: OfertaTroca, request: Request):
    usuario = _usuario(request)
    _exigir_email_verificado(usuario)
    item = ItemFisica(carta_id=dados.carta_id, condicao=dados.condicao,
                      idioma=dados.idioma, qtd=dados.qtd,
                      qtd_troca=dados.qtd)
    carta_id, condicao, idioma = _validar_item_fisica(item)
    if protecao.contem_contato(dados.procura_texto):
        raise HTTPException(
            status_code=422,
            detail="A oferta é pública: não coloca e-mail nem telefone "
                   "no texto. Contato só na mensagem privada da "
                   "proposta, se tu quiser.")
    try:
        oferta = trocas.publicar(
            usuario["id"], carta_id, dados.qtd, condicao, idioma,
            _texto_limpo(dados.procura_texto))
    except trocas.TrocaInvalida as erro:
        raise HTTPException(status_code=422, detail=str(erro))
    oferta["carta"] = _enriquecer_cartas([carta_id])[carta_id]
    return {"oferta": oferta}


@app.delete("/api/trocas/{oferta_id}")
def trocas_remover(oferta_id: int, request: Request):
    usuario = _usuario(request)
    try:
        trocas.remover(usuario["id"], oferta_id)
    except trocas.TrocaNaoEncontrada:
        raise HTTPException(status_code=404, detail="Oferta não encontrada.")
    return {"ok": True}


@app.post("/api/trocas/{oferta_id}/proposta")
def trocas_propor(oferta_id: int, dados: PropostaTroca, request: Request):
    usuario = _usuario(request)
    _exigir_email_verificado(usuario)
    if not fisicas.carta_id_valido(dados.oferece_carta_id):
        raise HTTPException(status_code=422, detail="Id de carta inválido.")
    try:
        proposta = trocas.propor(
            usuario["id"], oferta_id, dados.oferece_carta_id,
            dados.oferece_qtd, _texto_limpo(dados.mensagem))
    except trocas.TrocaNaoEncontrada:
        raise HTTPException(status_code=404, detail="Oferta não encontrada.")
    except trocas.TrocaInvalida as erro:
        # Própria oferta e duplicada são conflito, não erro de formato.
        raise HTTPException(status_code=409, detail=str(erro))
    return {"proposta": proposta}


@app.get("/api/trocas/minhas")
def trocas_minhas(request: Request):
    usuario = _usuario(request)
    dados = trocas.minhas(usuario["id"])
    cartas = _enriquecer_cartas(
        [o["carta_id"] for o in dados["ofertas"]]
        + [p["oferece_carta_id"] for p in
           dados["propostas_recebidas"] + dados["propostas_enviadas"]])
    for oferta in dados["ofertas"]:
        oferta["carta"] = cartas[oferta["carta_id"]]
    for proposta in dados["propostas_recebidas"] + dados["propostas_enviadas"]:
        proposta["oferece_carta"] = cartas[proposta["oferece_carta_id"]]
    return dados


@app.post("/api/trocas/propostas/{proposta_id}/responder")
def trocas_responder(proposta_id: int, dados: ResponderProposta,
                     request: Request):
    usuario = _usuario(request)
    _exigir_email_verificado(usuario)
    if dados.aceitar is not None:
        aceitar = dados.aceitar
    elif dados.status in ("aceita", "recusada"):
        aceitar = dados.status == "aceita"
    else:
        raise HTTPException(
            status_code=422,
            detail="Responde com aceitar=true/false ou status aceita/recusada.")
    try:
        return {"proposta": trocas.responder(usuario["id"], proposta_id,
                                              aceitar)}
    except trocas.TrocaNaoEncontrada:
        raise HTTPException(status_code=404,
                            detail="Proposta não encontrada.")
    except trocas.TrocaInvalida as erro:
        raise HTTPException(status_code=409, detail=str(erro))


# -- ferramentas do colecionador (extras) -----------------------------------
from backend import extras as _extras_mod  # noqa: E402
from urllib.parse import quote_plus as _quote_plus  # noqa: E402


def _links_brasil(nome, numero):
    termo = _quote_plus(f"{nome or ''} {numero or ''}".strip())
    return {
        "liga": f"https://www.ligapokemon.com.br/?view=cards/search&card={termo}",
        "myp": f"https://mypcards.com/pokemon/produtos?busca={termo}",
        "aviso": "Links de busca nos sites brasileiros (sem scraping): "
                 "confere lá o preço pedido no Brasil, por condição/idioma.",
    }


class LocalPerfil(BaseModel):
    cidade: str = Field(default="", max_length=60)
    uf: str = Field(default="", max_length=2)


@app.get("/api/perfil/local")
def perfil_local(request: Request):
    return _extras_mod.ler_local(_usuario(request)["id"])


@app.put("/api/perfil/local")
def perfil_local_salvar(dados: LocalPerfil, request: Request):
    try:
        return _extras_mod.definir_local(_usuario(request)["id"],
                                         dados.cidade, dados.uf)
    except _extras_mod.ExtraInvalido as erro:
        raise HTTPException(status_code=422, detail=str(erro))


@app.get("/api/trocas/match")
def trocas_match(request: Request):
    usuario = _usuario(request)
    dados = _extras_mod.matches(usuario["id"])
    cartas = _enriquecer_cartas([m["carta_id"] for m in dados["matches"]])
    for m in dados["matches"]:
        m["carta"] = cartas[m["carta_id"]]
    return dados


class LadoTroca(BaseModel):
    carta_id: str = Field(max_length=40)
    qtd: int = Field(default=1, ge=1, le=99)


class AnaliseTroca(BaseModel):
    lado_a: list[LadoTroca] = Field(max_length=30)
    lado_b: list[LadoTroca] = Field(max_length=30)


@app.post("/api/trocas/analisar")
def trocas_analisar(dados: AnaliseTroca):
    """Analisador de troca justa: soma a referência dos dois lados."""
    def somar(lado):
        cartas = _enriquecer_cartas([i.carta_id for i in lado])
        total, sem_preco, linhas = 0.0, 0, []
        for item in lado:
            if not fisicas.carta_id_valido(item.carta_id):
                raise HTTPException(status_code=422,
                                    detail="Id de carta inválido.")
            carta = cartas[item.carta_id]
            preco = carta["preco_ref_brl"]
            if preco is None:
                sem_preco += 1
            else:
                total += preco * item.qtd
            linhas.append({"carta_id": item.carta_id, "qtd": item.qtd,
                           "carta": carta,
                           "valor_brl": round(preco * item.qtd, 2)
                           if preco is not None else None})
        return round(total, 2), sem_preco, linhas
    total_a, sem_a, linhas_a = somar(dados.lado_a)
    total_b, sem_b, linhas_b = somar(dados.lado_b)
    diferenca = round(total_a - total_b, 2)
    maior = max(total_a, total_b)
    return {
        "lado_a": {"total_brl": total_a, "itens": linhas_a,
                   "sem_preco": sem_a},
        "lado_b": {"total_brl": total_b, "itens": linhas_b,
                   "sem_preco": sem_b},
        "diferenca_brl": diferenca,
        "falta_para_empatar_brl": abs(diferenca),
        "lado_menor": "a" if diferenca < 0 else ("b" if diferenca > 0 else None),
        "medidor_pct_a": round(total_a / maior * 100, 1) if maior else 50,
        "justa": maior > 0 and abs(diferenca) <= maior * 0.1,
        "aviso": "Preço de referência internacional (NM) convertido pelo "
                 "câmbio — não é LigaPokémon nem mercado brasileiro. "
                 "Condição/idioma mudam o valor real: combina entre vocês.",
    }


@app.get("/api/fisicas/historico")
def fisicas_historico(request: Request):
    usuario = _usuario(request)
    itens = fisicas.ler_colecao(usuario["id"])
    quantidades: dict[str, int] = {}
    for item in itens:
        if item["qtd"] > 0:
            quantidades[item["carta_id"]] = \
                quantidades.get(item["carta_id"], 0) + item["qtd"]
    # Snapshot de hoje das cartas que ele tem (começa agora).
    cartas = _enriquecer_cartas(list(quantidades))
    _extras_mod.registrar_snapshot(
        {cid: (c["preco_ref_brl"], c["preco_fonte"])
         for cid, c in cartas.items()})
    dados = _extras_mod.historico_colecao(usuario["id"], quantidades,
                                          bool(usuario["premium"]))
    for movimento in dados["altas"] + dados["baixas"]:
        movimento["carta"] = cartas.get(movimento["carta_id"])
    dados["alertas"] = _extras_mod.listar_alertas(
        usuario["id"],
        {cid: c["preco_ref_brl"] for cid, c in cartas.items()}) \
        if usuario["premium"] else []
    return dados


class AlertaPreco(BaseModel):
    carta_id: str = Field(max_length=40)
    alvo_brl: float = Field(gt=0, le=1_000_000)
    direcao: str = Field(default="abaixo", max_length=8)


@app.post("/api/fisicas/alertas")
def alertas_criar(dados: AlertaPreco, request: Request):
    usuario = _usuario(request)
    try:
        return {"alerta": _extras_mod.criar_alerta(
            usuario["id"], dados.carta_id, dados.alvo_brl, dados.direcao)}
    except _extras_mod.ExtraInvalido as erro:
        raise HTTPException(status_code=403, detail=str(erro))


@app.delete("/api/fisicas/alertas/{alerta_id}")
def alertas_remover(alerta_id: int, request: Request):
    try:
        _extras_mod.remover_alerta(_usuario(request)["id"], alerta_id)
    except _extras_mod.ExtraNaoEncontrado:
        raise HTTPException(status_code=404, detail="Alerta não encontrado.")
    return {"ok": True}


class NovoFichario(BaseModel):
    titulo: str = Field(default="Meu fichário", max_length=80)
    expansao_id: str = Field(max_length=20)


@app.post("/api/ficharios")
def ficharios_criar(dados: NovoFichario, request: Request):
    usuario = _usuario(request)
    if protecao.contem_contato(dados.titulo):
        raise HTTPException(
            status_code=422,
            detail="O título do fichário é público para quem tem o "
                   "link: não coloca e-mail nem telefone nele.")
    try:
        return {"fichario": _extras_mod.criar_fichario(
            usuario["id"], dados.titulo, dados.expansao_id)}
    except _extras_mod.ExtraInvalido as erro:
        raise HTTPException(status_code=403, detail=str(erro))


@app.get("/api/ficharios/meus")
def ficharios_meus(request: Request):
    return {"ficharios": _extras_mod.meus_ficharios(_usuario(request)["id"])}


@app.delete("/api/ficharios/{fichario_id}")
def ficharios_remover(fichario_id: int, request: Request):
    try:
        _extras_mod.remover_fichario(_usuario(request)["id"], fichario_id)
    except _extras_mod.ExtraNaoEncontrado:
        raise HTTPException(status_code=404, detail="Fichário não encontrado.")
    return {"ok": True}


@app.get("/api/ficharios/publico/{token}")
def ficharios_publico(token: str):
    try:
        dados = _extras_mod.fichario_publico(token)
    except _extras_mod.ExtraNaoEncontrado:
        raise HTTPException(status_code=404, detail="Fichário não encontrado.")
    expansao, stale = _fisica_ou_erro(
        lambda: cliente_fisicas.expansao(dados["expansao_id"]))
    dados["expansao"] = expansao
    dados["cache_vencido"] = stale
    return dados


class NovaSacola(BaseModel):
    oferta_ids: list[int] = Field(max_length=20)
    ofereco: list[LadoTroca] = Field(max_length=20)
    mensagem: str = Field(default="", max_length=500)


@app.post("/api/trocas/sacola")
def sacola_criar(dados: NovaSacola, request: Request):
    usuario = _usuario(request)
    _exigir_email_verificado(usuario)
    try:
        return {"sacola": _extras_mod.criar_sacola(
            usuario["id"], dados.oferta_ids,
            [i.model_dump() for i in dados.ofereco],
            _texto_limpo(dados.mensagem))}
    except _extras_mod.ExtraNaoEncontrado:
        raise HTTPException(status_code=404, detail="Oferta não encontrada.")
    except _extras_mod.ExtraInvalido as erro:
        raise HTTPException(status_code=409, detail=str(erro))


@app.get("/api/trocas/sacolas")
def sacolas_minhas(request: Request):
    usuario = _usuario(request)
    sacolas = _extras_mod.minhas_sacolas(usuario["id"])
    cartas = _enriquecer_cartas(
        [i["carta_id"] for s in sacolas for i in s["quero"] + s["ofereco"]])
    for s in sacolas:
        for item in s["quero"] + s["ofereco"]:
            item["carta"] = cartas[item["carta_id"]]
    return {"sacolas": sacolas}


class ResponderSacola(BaseModel):
    status: str = Field(max_length=16)


@app.post("/api/trocas/sacolas/{sacola_id}/responder")
def sacola_responder(sacola_id: int, dados: ResponderSacola,
                     request: Request):
    usuario = _usuario(request)
    _exigir_email_verificado(usuario)
    try:
        return {"sacola": _extras_mod.responder_sacola(
            usuario["id"], sacola_id, dados.status)}
    except _extras_mod.ExtraNaoEncontrado:
        raise HTTPException(status_code=404, detail="Sacola não encontrada.")
    except _extras_mod.ExtraInvalido as erro:
        raise HTTPException(status_code=409, detail=str(erro))


@app.get("/api/fisicas/pokedex")
def fisicas_pokedex(request: Request):
    """Espécies registradas: 1 carta física de cada espécie (dexId da
    TCGdex) já conta. Total de referência: 1025 espécies conhecidas."""
    usuario = _usuario(request)
    itens = fisicas.ler_colecao(usuario["id"])
    carta_ids = sorted({i["carta_id"] for i in itens if i["qtd"] > 0})
    especies: dict[int, dict] = {}
    sem_dex = 0
    for carta_id in carta_ids[:500]:
        try:
            carta, _ = cliente_fisicas.carta(carta_id)
        except (fisicas.FisicaNaoEncontrada, TCGdexIndisponivel, ValueError):
            continue
        if carta.get("categoria") != "Pokemon" or not carta.get("dex_id"):
            sem_dex += 1
            continue
        for dex in carta["dex_id"]:
            especies.setdefault(int(dex), {
                "dex": int(dex), "nome": carta.get("nome"),
                "carta_id": carta_id,
                "imagem_pequena": carta.get("imagem_pequena")})
    ordenadas = [especies[d] for d in sorted(especies)]
    return {"registradas": len(ordenadas), "total_referencia": 1025,
            "pct": round(len(ordenadas) / 1025 * 100, 1),
            "especies": ordenadas, "cartas_sem_especie": sem_dex,
            "aviso": "Uma carta física de cada espécie já registra. "
                     "Total de referência: 1025 espécies conhecidas; "
                     "treinador/energia não contam."}


class DeckTexto(BaseModel):
    texto: str = Field(max_length=20000)


def _parse_deck(texto: str) -> list[dict]:
    """Linhas tipo PTCGL: '4 Charizard ex OBF 125' ou '4 Charizard ex
    sv03-125' ou 'Charizard ex x4'. Cabeçalhos são ignorados."""
    import re as _re
    linhas = []
    for bruta in str(texto or "").splitlines():
        linha = bruta.strip()
        if not linha or linha.lower().startswith(
                ("pokémon:", "pokemon:", "treinador:", "trainer:",
                 "energia:", "energy:", "total de cartas", "total cards")):
            continue
        linha = _re.sub(r"\s+", " ", linha)
        qtd, resto = 1, linha
        m = _re.match(r"^(\d{1,2})\s+(.+)$", linha)
        if m:
            qtd, resto = int(m.group(1)), m.group(2)
        m = _re.search(r"\s[xX](\d{1,2})$", resto)
        if m:
            qtd, resto = int(m.group(1)), resto[:m.start()].strip()
        carta_id = None
        m = _re.search(r"\b([A-Za-z][A-Za-z0-9.]{1,19}-[A-Za-z0-9]{1,12})\b",
                       resto)
        if m and fisicas.carta_id_valido(m.group(1)):
            carta_id = m.group(1)
            nome = resto.replace(m.group(1), "").strip(" -")
        else:
            # 'Nome SET 125' (código PTCGL) ou só 'Nome 125'
            m = _re.match(r"^(.+?)\s+([A-Za-z]{2,5})\s+(\d{1,4})$", resto)
            if m:
                nome, numero = m.group(1), m.group(3)
            else:
                m = _re.match(r"^(.+?)\s+(\d{1,4})$", resto)
                nome, numero = (m.group(1), m.group(2)) if m else (resto, None)
            linhas.append({"qtd": qtd, "nome": nome, "numero": numero,
                           "carta_id": None})
            continue
        linhas.append({"qtd": qtd, "nome": nome, "numero": None,
                       "carta_id": carta_id})
    return linhas[:200]


@app.post("/api/fisicas/deck")
def fisicas_deck(dados: DeckTexto, request: Request):
    """Quanto falta pra montar o deck: cruza com a coleção física."""
    usuario = contas.usuario_da_sessao(request.cookies.get(COOKIE_SESSAO))
    colecao: dict[str, int] = {}
    if usuario:
        for item in fisicas.ler_colecao(usuario["id"]):
            colecao[item["carta_id"]] = colecao.get(item["carta_id"], 0) \
                + item["qtd"]
    resultado, custo_faltante, faltam_total = [], 0.0, 0
    for linha in _parse_deck(dados.texto):
        carta_id, carta = linha["carta_id"], None
        if not carta_id:
            try:
                achadas, _, _ = cliente_fisicas.buscar(linha["nome"], 30)
            except TCGdexIndisponivel:
                achadas = []
            candidatas = [c for c in achadas
                          if _normalizar(c["nome"] or "")
                          == _normalizar(linha["nome"])] or achadas
            if linha["numero"]:
                por_numero = [c for c in candidatas
                              if str(c["numero"]).lstrip("0")
                              == linha["numero"].lstrip("0")]
                candidatas = por_numero or candidatas
            if candidatas:
                carta_id = candidatas[0]["id"]
        if carta_id:
            carta = _enriquecer_cartas([carta_id])[carta_id]
        tenho = colecao.get(carta_id, 0) if carta_id else 0
        faltam = max(0, linha["qtd"] - tenho)
        preco = (carta or {}).get("preco_ref_brl")
        custo = round(preco * faltam, 2) if preco is not None else None
        if custo:
            custo_faltante += custo
        faltam_total += faltam
        resultado.append({**linha, "carta_id": carta_id, "carta": carta,
                          "tenho": tenho, "faltam": faltam,
                          "custo_faltante_brl": custo,
                          "reconhecida": bool(carta_id)})
    return {"linhas": resultado, "faltam_total": faltam_total,
            "custo_faltante_brl": round(custo_faltante, 2),
            "logado": bool(usuario),
            "aviso": "Custo = preço de referência internacional convertido "
                     "× o que falta; não é preço brasileiro. Linha não "
                     "reconhecida fica marcada — confere nome/número."}


class DeckWishlist(BaseModel):
    carta_ids: list[str] = Field(max_length=200)


@app.post("/api/fisicas/deck/wishlist")
def deck_para_wishlist(dados: DeckWishlist, request: Request):
    usuario = _usuario(request)
    atuais = {i["carta_id"]: i for i in fisicas.ler_colecao(usuario["id"])}
    adicionadas, ignoradas = 0, 0
    for carta_id in dict.fromkeys(dados.carta_ids):
        if not fisicas.carta_id_valido(carta_id):
            ignoradas += 1
            continue
        item = atuais.get(carta_id, {"qtd": 0, "qtd_troca": 0,
                                     "condicao": "NM", "idioma": "pt"})
        try:
            fisicas.salvar_item(usuario["id"], carta_id, item["condicao"],
                                item["idioma"], item["qtd"],
                                item["qtd_troca"], True)
            adicionadas += 1
        except contas.LimiteWishlist:
            ignoradas += 1
    return {"adicionadas": adicionadas, "ignoradas": ignoradas,
            "aviso": "Wishlist do grátis tem limite de "
                     f"{contas.limite_wishlist()} cartas."}


PAGINAS = {
    "/": "index.html",
    "/expansao.html": "expansao.html",
    "/colecao.html": "colecao.html",
    "/entrar.html": "entrar.html",
    "/planos.html": "planos.html",
    "/perfil.html": "perfil.html",
    "/adicionar.html": "adicionar.html",
    "/fisicas.html": "fisicas.html",
    "/fisica-expansao.html": "fisica-expansao.html",
    "/trocas.html": "trocas.html",
    "/ferramentas.html": "ferramentas.html",
    "/fichario.html": "fichario.html",
    "/privacidade.html": "privacidade.html",
    "/termos.html": "termos.html",
    "/offline.html": "offline.html",
}


def _pagina(nome: str):
    def handler():
        return FileResponse(FRONTEND / nome)
    return handler


for _rota, _arquivo in PAGINAS.items():
    app.get(_rota)(_pagina(_arquivo))


# Sitemap/robots: só páginas públicas (sem login, perfil, coleção ou API).
_PAGINAS_PUBLICAS = ["/", "/fisicas.html", "/trocas.html", "/planos.html",
                     "/ferramentas.html", "/privacidade.html", "/termos.html"]


def _base_publica(request: Request) -> str:
    base = os.environ.get("CARTAS_POCKET_BASE_URL", "").strip().rstrip("/")
    if base.startswith("https://"):
        return base
    return str(request.base_url).rstrip("/")


@app.get("/sitemap.xml")
def sitemap(request: Request):
    from urllib.parse import quote
    from xml.sax.saxutils import escape as _xml_escape
    base = _base_publica(request)
    caminhos = list(_PAGINAS_PUBLICAS)
    try:
        for exp in cliente.expansoes()[0]:
            if exp.get("id"):
                caminhos.append("/expansao.html?id=" + quote(str(exp["id"])))
    except Exception:
        pass
    try:
        for exp in cliente_fisicas.expansoes()[0]:
            if exp.get("id") and exp.get("arte") not in ("vazia", "sem_arte"):
                caminhos.append("/fisica-expansao.html?id=" + quote(str(exp["id"])))
    except Exception:
        pass
    urls = "".join(
        f"<url><loc>{_xml_escape(base + c)}</loc></url>" for c in caminhos)
    xml = ('<?xml version="1.0" encoding="UTF-8"?>'
           '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
           + urls + "</urlset>")
    return PlainTextResponse(xml, media_type="application/xml")


@app.get("/robots.txt")
def robots(request: Request):
    linhas = ["User-agent: *", "Allow: /", "Disallow: /api/",
              "Disallow: /entrar.html", "Disallow: /perfil.html",
              "Disallow: /colecao.html", "Disallow: /adicionar.html",
              "Disallow: /fichario.html", "Disallow: /offline.html",
              f"Sitemap: {_base_publica(request)}/sitemap.xml", ""]
    return PlainTextResponse("\n".join(linhas), media_type="text/plain")


@app.get("/.well-known/security.txt")
def security_txt():
    return FileResponse(FRONTEND / "security.txt", media_type="text/plain")


@app.get("/manifest.webmanifest")
def manifest():
    return FileResponse(FRONTEND / "manifest.webmanifest",
                        media_type="application/manifest+json")


@app.get("/sw.js")
def service_worker():
    # Service worker precisa sair da raiz e sem cache velho preso.
    resposta = FileResponse(FRONTEND / "sw.js", media_type="text/javascript")
    resposta.headers["Cache-Control"] = "no-cache"
    resposta.headers["Service-Worker-Allowed"] = "/"
    return resposta


icones.gerar_icones(FRONTEND / "icons")  # PNGs fora do git, nascem na subida

# Estáticos por ALLOWLIST (pasta + extensão + nome simples): arquivo
# novo/jogado na pasta (backup, .env, dump) nunca é servido por engano.
_ESTATICOS = {
    "css": {".css"},
    "js": {".js"},
    "icons": {".png"},
    "img": {".svg", ".png", ".jpg", ".jpeg", ".webp"},
}
import re as _re_estatico  # noqa: E402
_NOME_ESTATICO_RE = _re_estatico.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")


@app.get("/{pasta}/{arquivo}")
def estatico(pasta: str, arquivo: str):
    extensoes = _ESTATICOS.get(pasta)
    if (not extensoes or not _NOME_ESTATICO_RE.match(arquivo)
            or ".." in arquivo
            or Path(arquivo).suffix.lower() not in extensoes):
        raise HTTPException(status_code=404, detail="Não encontrado.")
    caminho = FRONTEND / pasta / arquivo
    if not caminho.is_file():
        raise HTTPException(status_code=404, detail="Não encontrado.")
    return FileResponse(caminho)


@app.exception_handler(404)
async def nao_encontrado(request: Request, exc):
    if request.url.path.startswith("/api/"):
        return JSONResponse(status_code=404, content={"detail": "Não encontrado."})
    return FileResponse(FRONTEND / "index.html", status_code=404)
