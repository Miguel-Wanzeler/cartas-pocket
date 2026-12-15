"""Login com Google (OAuth 2.0 / OpenID Connect).

Authorization code flow com PKCE (S256), state e nonce. O ID token é
validado de verdade: assinatura via JWKS do Google, iss, aud, exp e nonce.
Credenciais só por variáveis de ambiente — sem elas, o recurso fica
desligado e a tela mostra o botão desabilitado ("em breve").

Env:
  GOOGLE_CLIENT_ID / GOOGLE_CLIENT_SECRET  credencial OAuth (Google Cloud)
  GOOGLE_REDIRECT_URI  ex.: https://seu-dominio/api/auth/google/callback
                       (ou CARTAS_POCKET_BASE_URL=https://seu-dominio)
"""
from __future__ import annotations

import base64
import hashlib
import os
import secrets
from urllib.parse import urlencode

import httpx
import jwt
from jwt import PyJWKClient

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
JWKS_URL = "https://www.googleapis.com/oauth2/v3/certs"
ISSUERS = ("https://accounts.google.com", "accounts.google.com")
ESCOPOS = "openid email"  # só sub/e-mail são usados; profile é desnecessário


class SocialIndisponivel(Exception):
    """Credenciais do Google não configuradas."""


class SocialInvalido(Exception):
    """Callback/token inválido — nunca detalhar o motivo para o cliente."""


def configuracao() -> dict | None:
    client_id = os.environ.get("GOOGLE_CLIENT_ID", "").strip()
    client_secret = os.environ.get("GOOGLE_CLIENT_SECRET", "").strip()
    redirect = os.environ.get("GOOGLE_REDIRECT_URI", "").strip()
    if not redirect:
        base = os.environ.get("CARTAS_POCKET_BASE_URL", "").strip().rstrip("/")
        if base:
            redirect = f"{base}/api/auth/google/callback"
    if not (client_id and client_secret and redirect):
        return None
    # Redirect http só em desenvolvimento local; em produção, o code do
    # Google não pode trafegar/retornar sem TLS.
    if not (redirect.startswith("https://")
            or redirect.startswith("http://localhost")
            or redirect.startswith("http://127.0.0.1")):
        return None
    return {"client_id": client_id, "client_secret": client_secret,
            "redirect_uri": redirect}


def configurado() -> bool:
    return configuracao() is not None


def _b64url(dados: bytes) -> str:
    return base64.urlsafe_b64encode(dados).rstrip(b"=").decode()


def iniciar(reautenticar: bool = False) -> tuple[str, dict]:
    """Retorna (URL de autorização, dados p/ guardar no cookie httpOnly).
    reautenticar=True força login fresco no Google (prompt=login +
    max_age=0): sessão Google antiga não conta como prova."""
    cfg = configuracao()
    if not cfg:
        raise SocialIndisponivel
    verifier = secrets.token_urlsafe(48)
    dados = {
        "state": secrets.token_urlsafe(32),
        "nonce": secrets.token_urlsafe(32),
        "verifier": verifier,
    }
    params = {
        "client_id": cfg["client_id"],
        "redirect_uri": cfg["redirect_uri"],
        "response_type": "code",
        "scope": ESCOPOS,
        "state": dados["state"],
        "nonce": dados["nonce"],
        "code_challenge": _b64url(hashlib.sha256(verifier.encode()).digest()),
        "code_challenge_method": "S256",
        "access_type": "online",
        "prompt": "login" if reautenticar else "select_account",
    }
    if reautenticar:
        params["max_age"] = "0"
    return f"{AUTH_URL}?{urlencode(params)}", dados


def trocar_codigo(code: str, verifier: str) -> str:
    """Troca o code pelo ID token no endpoint do Google (mockável em teste)."""
    cfg = configuracao()
    if not cfg:
        raise SocialIndisponivel
    try:
        r = httpx.post(TOKEN_URL, timeout=10, data={
            "code": code,
            "client_id": cfg["client_id"],
            "client_secret": cfg["client_secret"],
            "redirect_uri": cfg["redirect_uri"],
            "grant_type": "authorization_code",
            "code_verifier": verifier,
        })
        r.raise_for_status()
        id_token = r.json().get("id_token")
    except (httpx.HTTPError, ValueError) as exc:
        raise SocialInvalido from exc
    if not id_token:
        raise SocialInvalido
    return id_token


_jwks = PyJWKClient(JWKS_URL, cache_keys=True)


def validar_id_token(id_token: str, nonce_esperado: str) -> dict:
    """Valida assinatura (JWKS), iss, aud, exp e nonce. Retorna as claims."""
    cfg = configuracao()
    if not cfg:
        raise SocialIndisponivel
    try:
        chave = _jwks.get_signing_key_from_jwt(id_token).key
        claims = jwt.decode(
            id_token, chave, algorithms=["RS256"],
            audience=cfg["client_id"], issuer=list(ISSUERS),
            options={"require": ["exp", "iat", "sub", "aud", "iss"]},
        )
    except jwt.PyJWTError as exc:
        raise SocialInvalido from exc
    if not secrets.compare_digest(str(claims.get("nonce", "")), nonce_esperado):
        raise SocialInvalido
    if not claims.get("sub"):
        raise SocialInvalido
    return claims


def concluir(code: str, state: str, guardado: dict | None) -> dict:
    """Valida state, troca o code e devolve {sub, email, email_verificado}."""
    if not guardado or not code or not state:
        raise SocialInvalido
    if not secrets.compare_digest(state, str(guardado.get("state", ""))):
        raise SocialInvalido
    id_token = trocar_codigo(code, str(guardado.get("verifier", "")))
    claims = validar_id_token(id_token, str(guardado.get("nonce", "")))
    if guardado.get("reautenticar"):
        # max_age=0 pede auth_time fresco; confere de verdade (5 min).
        import time as _time
        auth_time = claims.get("auth_time")
        if not isinstance(auth_time, (int, float)) or \
                _time.time() - auth_time > 300:
            raise SocialInvalido
    email = str(claims.get("email", "")).strip().lower()
    verificado = claims.get("email_verified") is True or \
        claims.get("email_verified") == "true"
    if not email or not verificado:
        # Sem e-mail verificado não vinculamos nem criamos conta:
        # evita tomar a conta de outra pessoa pelo e-mail.
        raise SocialInvalido
    return {"sub": str(claims["sub"]), "email": email}
