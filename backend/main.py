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
import hashlib
import hmac
import json
import os
import secrets
import time
from collections import defaultdict, deque
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from backend import contas, icones, pagamentos, social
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
}
LIMITE_GERAL = (180, 60)
_hits: dict[str, deque] = defaultdict(deque)


def _rate_limit(request: Request) -> bool:
    # request.client.host é o IP real do visitante: o Procfile roda uvicorn
    # com --proxy-headers confiando no X-Forwarded-For do edge do Railway
    # (única entrada). Sem isso, o limite seria global para todo mundo.
    caminho = request.url.path
    limite, janela = LIMITES.get(caminho, LIMITE_GERAL)
    chave = f"{request.client.host if request.client else '?'}:{caminho if caminho in LIMITES else 'geral'}"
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
        "camera=(), microphone=(), geolocation=()"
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


PAGINAS = {
    "/": "index.html",
    "/expansao.html": "expansao.html",
    "/colecao.html": "colecao.html",
    "/entrar.html": "entrar.html",
    "/planos.html": "planos.html",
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
