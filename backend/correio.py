"""Envio de e-mail transacional (confirmação/recuperação), via env.

Sem credencial configurada, nada é enviado e nada é simulado: os
endpoints respondem genérico e a tela avisa que está "em breve".
Duas vias gratuitas, sem dependência nova (passo a passo completo
em docs/email.md — o que cadastrar, onde colar cada variável):
- Resend (HTTPS): RESEND_API_KEY + EMAIL_REMETENTE (domínio
  verificado no Resend).
- SMTP genérico: EMAIL_SMTP_HOST (+ PORTA/USUARIO/SENHA/SSL) +
  EMAIL_REMETENTE — Brevo (smtp-relay.brevo.com:587, remetente
  verificado), SES etc.

CARTAS_POCKET_BASE_URL (HTTPS) monta o link; o token vai no fragmento
(#...) da URL, que o navegador não manda ao servidor — não para em
log de acesso. Nunca logar corpo/link/token.
"""
from __future__ import annotations

import os
import re
import smtplib
import ssl
import threading
from email.message import EmailMessage

import httpx


class CorreioIndisponivel(Exception):
    pass


def _remetente() -> str:
    return os.environ.get("EMAIL_REMETENTE", "").strip()


_REMETENTE_RE = re.compile(r"^[^@\s<>]+@[^@\s<>]+\.[^@\s<>]+$")


def provedor() -> str | None:
    """'resend', 'smtp' ou None — p/ status honesto na tela/doc."""
    if os.environ.get("RESEND_API_KEY", "").strip():
        return "resend"
    if os.environ.get("EMAIL_SMTP_HOST", "").strip():
        return "smtp"
    return None


def configurado() -> bool:
    # Remetente precisa ser e-mail válido e a base URL, HTTPS (link
    # com token nunca sai em http). Sem isso: desligado, sem simular.
    if not _REMETENTE_RE.match(_remetente()) or not base_url():
        return False
    return provedor() is not None


def base_url() -> str | None:
    base = os.environ.get("CARTAS_POCKET_BASE_URL", "").strip().rstrip("/")
    if base.startswith("https://") or base.startswith(
            ("http://localhost", "http://127.0.0.1")):
        return base
    return None


def link_token(acao: str, token: str) -> str | None:
    base = base_url()
    if not base:
        return None
    return f"{base}/entrar.html#{acao}={token}"


def enviar(para: str, assunto: str, texto: str) -> bool:
    """True se o provedor aceitou. Levanta CorreioIndisponivel sem
    configuração; falha do provedor vira False (sem detalhe p/ fora)."""
    if not configurado():
        raise CorreioIndisponivel
    chave_resend = os.environ.get("RESEND_API_KEY", "").strip()
    try:
        if chave_resend:
            r = httpx.post(
                "https://api.resend.com/emails", timeout=10,
                headers={"Authorization": f"Bearer {chave_resend}"},
                json={"from": _remetente(), "to": [para],
                      "subject": assunto, "text": texto})
            return r.status_code in (200, 201)
        return _enviar_smtp(para, assunto, texto)
    except (httpx.HTTPError, OSError, smtplib.SMTPException):
        return False


def _enviar_smtp(para: str, assunto: str, texto: str) -> bool:
    host = os.environ.get("EMAIL_SMTP_HOST", "").strip()
    porta = int(os.environ.get("EMAIL_SMTP_PORTA", "587"))
    usuario = os.environ.get("EMAIL_SMTP_USUARIO", "").strip()
    senha = os.environ.get("EMAIL_SMTP_SENHA", "")
    mensagem = EmailMessage()
    mensagem["From"] = _remetente()
    mensagem["To"] = para
    mensagem["Subject"] = assunto
    mensagem.set_content(texto)
    contexto = ssl.create_default_context()
    if os.environ.get("EMAIL_SMTP_SSL") == "1" or porta == 465:
        with smtplib.SMTP_SSL(host, porta, timeout=10,
                              context=contexto) as smtp:
            if usuario:
                smtp.login(usuario, senha)
            smtp.send_message(mensagem)
    else:
        with smtplib.SMTP(host, porta, timeout=10) as smtp:
            smtp.starttls(context=contexto)
            if usuario:
                smtp.login(usuario, senha)
            smtp.send_message(mensagem)
    return True


def enviar_async(para: str, assunto: str, texto: str) -> None:
    """Thread separada: o tempo de resposta do endpoint não revela se
    a conta existe nem trava no provedor. Falha é silenciosa de
    propósito (o usuário pode pedir de novo)."""
    def _trabalho():
        try:
            enviar(para, assunto, texto)
        except CorreioIndisponivel:
            pass
    threading.Thread(target=_trabalho, daemon=True).start()
