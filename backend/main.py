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
from collections import defaultdict, deque
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from backend import contas, fisicas, icones, pagamentos, social, trocas
from backend.tcgdex import ClienteTCGdex, TCGdexIndisponivel, id_valido

RAIZ = Path(__file__).resolve().parent.parent
FRONTEND = RAIZ / "frontend"
COOKIE_SESSAO = "cp_sessao"
COOKIE_OAUTH = "cp_oauth"  # state/nonce/verifier, 10 min, httpOnly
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
    "/api/entrar": (10, 300),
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
}
LIMITE_GERAL = (180, 60)
_hits: dict[str, deque] = defaultdict(deque)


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


def _rate_limit(request: Request) -> bool:
    # request.client.host é o IP real do visitante: o Procfile roda uvicorn
    # com --proxy-headers confiando no X-Forwarded-For do edge do Railway
    # (única entrada). Sem isso, o limite seria global para todo mundo.
    (limite, janela), balde = _limite_para(request.method, request.url.path)
    chave = f"{request.client.host if request.client else '?'}:{balde}"
    agora = time.monotonic()
    if len(_hits) > 10000:  # poda: chaves velhas não acumulam memória
        for velha in [k for k, f in _hits.items()
                      if not f or f[-1] < agora - 3600]:
            del _hits[velha]
    fila = _hits[chave]
    while fila and fila[0] < agora - janela:
        fila.popleft()
    if len(fila) >= limite:
        return False
    fila.append(agora)
    return True


# Trava progressiva por conta (além do limite por IP): credential stuffing
# distribuído encontra barreira mesmo trocando de IP. Chave = hash do
# e-mail digitado (vale exista ou não a conta: não vaza existência).
_falhas_login: dict[str, deque] = defaultdict(deque)
_bloqueio_login: dict[str, float] = {}


def _chave_conta(email: str) -> str:
    return hashlib.sha256(email.encode()).hexdigest()


def _login_bloqueado(email: str) -> bool:
    return _bloqueio_login.get(_chave_conta(email), 0) > time.monotonic()


def _registrar_falha_login(email: str) -> None:
    chave = _chave_conta(email)
    agora = time.monotonic()
    if len(_falhas_login) > 10000:
        for velha in [k for k, f in _falhas_login.items()
                      if not f or f[-1] < agora - 3600]:
            del _falhas_login[velha]
            _bloqueio_login.pop(velha, None)
    fila = _falhas_login[chave]
    while fila and fila[0] < agora - 900:
        fila.popleft()
    fila.append(agora)
    if len(fila) >= 10:  # 10 falhas/15min -> pausa de 5min p/ essa conta
        _bloqueio_login[chave] = agora + 300
        fila.clear()


def _limpar_falhas_login(email: str) -> None:
    chave = _chave_conta(email)
    _falhas_login.pop(chave, None)
    _bloqueio_login.pop(chave, None)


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
        if request.method in ("POST", "PUT", "DELETE") and \
                request.url.path != "/api/premium/webhook" and \
                request.headers.get("x-cartas-pocket") != "1":
            resposta = JSONResponse(status_code=403, content={"detail": "Pedido inválido."})
        else:
            resposta = await call_next(request)
    resposta.headers["Content-Security-Policy"] = (
        "default-src 'self'; img-src 'self' https://assets.tcgdex.net data:; "
        "style-src 'self'; script-src 'self'; connect-src 'self'; "
        "worker-src 'self'; manifest-src 'self'; object-src 'none'; "
        "base-uri 'self'; form-action 'self'; frame-ancestors 'none'"
    )
    resposta.headers["Permissions-Policy"] = \
        "camera=(self), microphone=(), geolocation=()"
    resposta.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    resposta.headers["Cross-Origin-Opener-Policy"] = "same-origin"
    resposta.headers["Cross-Origin-Resource-Policy"] = "same-origin"
    resposta.headers["X-Content-Type-Options"] = "nosniff"
    resposta.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    resposta.headers["X-Frame-Options"] = "DENY"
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


def _resposta_com_sessao(usuario_id: int, email: str) -> JSONResponse:
    resposta = JSONResponse({"ok": True, "email": email})
    resposta.set_cookie(
        COOKIE_SESSAO, contas.criar_sessao(usuario_id),
        max_age=contas.SESSAO_DIAS * 86400, httponly=True,
        samesite="lax", secure=HTTPS, path="/",
    )
    return resposta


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
def cadastrar(dados: Credenciais):
    email = dados.email.strip().lower()
    if not contas.email_valido(email):
        raise HTTPException(status_code=422, detail="E-mail inválido.")
    if not contas.senha_valida(dados.senha):
        raise HTTPException(status_code=422, detail="A senha precisa ter de 8 a 128 caracteres.")
    usuario_id = contas.criar_usuario(email, dados.senha)
    if usuario_id is None:
        # Genérico de propósito: não confirma se o e-mail já tem conta
        # (a enumeração completa só some com verificação de e-mail).
        raise HTTPException(
            status_code=409,
            detail="Não foi possível cadastrar com esses dados. "
                   "Se já tiver conta, tenta entrar.")
    return _resposta_com_sessao(usuario_id, email)


@app.post("/api/entrar")
def entrar(dados: Credenciais):
    email = dados.email.strip().lower()
    if _login_bloqueado(email):
        raise HTTPException(
            status_code=429,
            detail="Muitas tentativas para essa conta. Espera alguns "
                   "minutos e tenta de novo.")
    usuario_id = contas.autenticar(email, dados.senha) if contas.email_valido(email) else None
    if usuario_id is None:
        _registrar_falha_login(email)
        # Mesma mensagem exista ou não a conta.
        raise HTTPException(status_code=401, detail="E-mail ou senha incorretos.")
    _limpar_falhas_login(email)
    return _resposta_com_sessao(usuario_id, email)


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
    if contas.autenticar(usuario["email"], dados.senha_atual) != usuario["id"]:
        raise HTTPException(status_code=401, detail="Senha atual incorreta.")
    if not contas.senha_valida(dados.nova_senha):
        raise HTTPException(
            status_code=422,
            detail="A nova senha precisa ter de 8 a 128 caracteres.")
    contas.trocar_senha(usuario["id"], dados.nova_senha)  # revoga sessões
    return _resposta_com_sessao(usuario["id"], usuario["email"])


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
            "premium_ate": usuario["premium_ate"] if usuario else None}


@app.post("/api/excluir-conta")
def excluir_conta(request: Request, dados: Credenciais):
    usuario = _usuario(request)
    if usuario["tem_senha"]:
        if contas.autenticar(usuario["email"], dados.senha) != usuario["id"]:
            raise HTTPException(status_code=401, detail="Senha incorreta.")
    elif dados.email.strip().lower() != usuario["email"]:
        # Conta só-social: reconfirma digitando o e-mail da conta —
        # sessão roubada sozinha não apaga a conta num clique.
        raise HTTPException(
            status_code=401,
            detail="Para excluir, digita o e-mail da conta para confirmar.")
    contas.excluir_usuario(usuario["id"])
    resposta = JSONResponse({"ok": True})
    resposta.delete_cookie(COOKIE_SESSAO, path="/")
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
def google_iniciar():
    try:
        url, dados = social.iniciar()
    except social.SocialIndisponivel:
        return RedirectResponse("/entrar.html?social=indisponivel", status_code=302)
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
    usuario_id = contas.vincular_ou_criar_social(
        "google", identidade["sub"], identidade["email"])
    resposta = RedirectResponse("/colecao.html", status_code=302)
    resposta.set_cookie(
        COOKIE_SESSAO, contas.criar_sessao(usuario_id),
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
    if pagamento.get("status") != "approved":
        return {"ok": True, "status": pagamento.get("status")}
    referencia = str(pagamento.get("external_reference") or "")
    try:
        usuario_id_txt, plano = referencia.split(":", 1)
        usuario_id = int(usuario_id_txt)
        dias = pagamentos.PLANOS[plano]["dias"]
    except (ValueError, KeyError):
        raise HTTPException(status_code=422, detail="Referência inválida.")
    try:
        # Valor/moeda/coletor têm de bater com o plano vendido.
        valor_centavos = pagamentos.conferir_pagamento(pagamento, plano)
    except pagamentos.WebhookInvalido:
        raise HTTPException(status_code=422, detail="Pagamento divergente.")
    # Idempotente: retentativa/replay do mesmo payment_id não credita 2x.
    resultado = contas.processar_pagamento(
        data_id, usuario_id, plano, dias, valor_centavos)
    if not resultado["usuario_existe"]:
        # Conta apagada entre checkout e webhook: registra e encerra
        # (200 para o MP parar de retentar; estorno é manual).
        return {"ok": True, "ignorado": "usuario_inexistente"}
    return {"ok": True, "premium_ate": resultado["premium_ate"],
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
    item = ItemFisica(carta_id=dados.carta_id, condicao=dados.condicao,
                      idioma=dados.idioma, qtd=dados.qtd,
                      qtd_troca=dados.qtd)
    carta_id, condicao, idioma = _validar_item_fisica(item)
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


app.mount("/css", StaticFiles(directory=FRONTEND / "css"), name="css")
app.mount("/js", StaticFiles(directory=FRONTEND / "js"), name="js")
icones.gerar_icones(FRONTEND / "icons")  # PNGs fora do git, nascem na subida
app.mount("/icons", StaticFiles(directory=FRONTEND / "icons"), name="icons")
app.mount("/img", StaticFiles(directory=FRONTEND / "img"), name="img")


@app.exception_handler(404)
async def nao_encontrado(request: Request, exc):
    if request.url.path.startswith("/api/"):
        return JSONResponse(status_code=404, content={"detail": "Não encontrado."})
    return FileResponse(FRONTEND / "index.html", status_code=404)
