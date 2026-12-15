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
import json
import os
import time
from collections import defaultdict, deque
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from backend import contas, icones, pagamentos, social
from backend.tcgdex import ClienteTCGdex, TCGdexIndisponivel, id_valido

RAIZ = Path(__file__).resolve().parent.parent
FRONTEND = RAIZ / "frontend"
COOKIE_SESSAO = "cp_sessao"
COOKIE_OAUTH = "cp_oauth"  # state/nonce/verifier, 10 min, httpOnly
# Em produção (HTTPS) defina CARTAS_POCKET_HTTPS=1 para o cookie sair Secure.
HTTPS = os.environ.get("CARTAS_POCKET_HTTPS") == "1"

app = FastAPI(title="Cartas Pocket", docs_url=None, redoc_url=None)
cliente = ClienteTCGdex()

# Rate limiting em memória, por IP: (limite, janela em segundos).
# Login/cadastro bem mais restritos que a API geral.
LIMITES = {
    "/api/entrar": (10, 300),
    "/api/cadastrar": (10, 300),
    "/api/excluir-conta": (5, 300),
    "/api/auth/google": (20, 300),
    "/api/auth/google/callback": (20, 300),
    "/api/premium/assinar": (10, 300),
    "/api/premium/webhook": (60, 60),
}
LIMITE_GERAL = (180, 60)
_hits: dict[str, deque] = defaultdict(deque)


def _rate_limit(request: Request) -> bool:
    caminho = request.url.path
    limite, janela = LIMITES.get(caminho, LIMITE_GERAL)
    chave = f"{request.client.host if request.client else '?'}:{caminho if caminho in LIMITES else 'geral'}"
    agora = time.monotonic()
    fila = _hits[chave]
    while fila and fila[0] < agora - janela:
        fila.popleft()
    if len(fila) >= limite:
        return False
    fila.append(agora)
    return True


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
        "worker-src 'self'; manifest-src 'self'; "
        "base-uri 'self'; form-action 'self'; frame-ancestors 'none'"
    )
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
        raise HTTPException(status_code=409, detail="Esse e-mail já tem conta. Tenta entrar.")
    return _resposta_com_sessao(usuario_id, email)


@app.post("/api/entrar")
def entrar(dados: Credenciais):
    email = dados.email.strip().lower()
    usuario_id = contas.autenticar(email, dados.senha) if contas.email_valido(email) else None
    if usuario_id is None:
        # Mesma mensagem exista ou não a conta.
        raise HTTPException(status_code=401, detail="E-mail ou senha incorretos.")
    return _resposta_com_sessao(usuario_id, email)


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
    if usuario["tem_senha"] and \
            contas.autenticar(usuario["email"], dados.senha) != usuario["id"]:
        raise HTTPException(status_code=401, detail="Senha incorreta.")
    contas.excluir_usuario(usuario["id"])
    resposta = JSONResponse({"ok": True})
    resposta.delete_cookie(COOKIE_SESSAO, path="/")
    return resposta


@app.get("/api/auth/google/status")
def google_status():
    return {"google": social.configurado()}


@app.get("/api/auth/google")
def google_iniciar():
    try:
        url, dados = social.iniciar()
    except social.SocialIndisponivel:
        return RedirectResponse("/entrar.html?social=indisponivel", status_code=302)
    resposta = RedirectResponse(url, status_code=302)
    bruto = base64.urlsafe_b64encode(json.dumps(dados).encode()).decode()
    resposta.set_cookie(
        COOKIE_OAUTH, bruto, max_age=600, httponly=True,
        samesite="lax", secure=HTTPS, path="/api/auth/google",
    )
    return resposta


@app.get("/api/auth/google/callback")
def google_callback(request: Request, code: str = "", state: str = ""):
    bruto = request.cookies.get(COOKIE_OAUTH)
    try:
        guardado = json.loads(base64.urlsafe_b64decode(bruto)) if bruto else None
    except (ValueError, TypeError):
        guardado = None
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
    ate = contas.ativar_premium(usuario_id, dias)
    return {"ok": True, "premium_ate": ate}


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
    usuario = _exigir_premium(request)
    colecao = contas.ler_colecao(usuario["id"])
    detalhes = _cartas_das_expansoes_presentes(colecao)

    def campo(valor) -> str:
        texto = str(valor if valor is not None else "")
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
