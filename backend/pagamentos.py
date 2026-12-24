"""Premium + Mercado Pago (estrutura pronta, sem cobrar sem credencial).

Valores de trabalho, editáveis por env:
  PREMIUM_MENSAL_CENTAVOS=990   (R$ 9,90/mês)
  PREMIUM_ANUAL_CENTAVOS=7990   (R$ 79,90/ano)
Pagamento só ativa com MERCADO_PAGO_ACCESS_TOKEN +
MERCADO_PAGO_WEBHOOK_SECRET + CARTAS_POCKET_BASE_URL (HTTPS). O id
do recebedor é conferido no webhook: vem de
MERCADO_PAGO_COLLECTOR_ID se definida, senão é descoberto na API do
MP com o access token — sem id, nada credita. O valor é congelado num pedido no checkout; o webhook
confere contra o pedido, não contra o preço atual do plano.
Sem isso, "Assinar" responde pagamento em breve — nada é simulado
e premium nunca é liberado pelo botão.
"""
from __future__ import annotations

import hashlib
import hmac
import os
import re
import time
from urllib.parse import quote, urlparse

import httpx

PLANOS = {
    "mensal": {"dias": 30, "env": "PREMIUM_MENSAL_CENTAVOS", "padrao": 990,
               "rotulo": "Premium mensal", "periodo": "/mês"},
    "anual": {"dias": 365, "env": "PREMIUM_ANUAL_CENTAVOS", "padrao": 7990,
              "rotulo": "Premium anual", "periodo": "/ano"},
}
MP_API = "https://api.mercadopago.com"


class PagamentoIndisponivel(Exception):
    pass


class WebhookInvalido(Exception):
    pass


def preco_centavos(plano: str) -> int:
    info = PLANOS[plano]
    try:
        return max(100, int(os.environ.get(info["env"], info["padrao"])))
    except ValueError:
        return info["padrao"]


def planos_publicos() -> list[dict]:
    return [{
        "id": plano, "rotulo": info["rotulo"], "periodo": info["periodo"],
        "preco_centavos": preco_centavos(plano),
        "preco": f"R$ {preco_centavos(plano) / 100:,.2f}".replace(",", "X")
                 .replace(".", ",").replace("X", "."),
        "dias": info["dias"],
    } for plano, info in PLANOS.items()]


_coletor_cache: dict = {}


def _coletor(token: str) -> str:
    """Id do recebedor: env se definida, senão descobre na API do MP
    com o próprio access token (GET /users/me) e cacheia. Sem id,
    pagamento não libera — a conferência de coletor nunca é pulada."""
    env = os.environ.get("MERCADO_PAGO_COLLECTOR_ID", "").strip()
    if env:
        return env
    if _coletor_cache.get("token") == token:
        return _coletor_cache.get("id", "")
    try:
        r = httpx.get(f"{MP_API}/users/me",
                      headers={"Authorization": f"Bearer {token}"},
                      timeout=10)
        r.raise_for_status()
        coletor = str(r.json().get("id") or "")
    except Exception:
        return ""
    if coletor:
        _coletor_cache.update(token=token, id=coletor)
    return coletor


def _cfg() -> dict | None:
    token = os.environ.get("MERCADO_PAGO_ACCESS_TOKEN", "").strip()
    segredo = os.environ.get("MERCADO_PAGO_WEBHOOK_SECRET", "").strip()
    base = os.environ.get("CARTAS_POCKET_BASE_URL", "").strip().rstrip("/")
    if not (token and segredo and base.startswith("https://")):
        return None
    coletor = _coletor(token)
    if not coletor:
        return None
    return {"token": token, "segredo": segredo, "base": base,
            "coletor": coletor}


def configurado() -> bool:
    return _cfg() is not None


_HOST_CHECKOUT_RE = re.compile(
    r"^(?:[a-z0-9-]+\.)?mercadopago\.(?:com\.br|com|com\.mx|"
    r"com\.ar|com\.co|com\.pe|com\.uy|cl)$")


def url_checkout_valida(url) -> bool:
    """Redirect de checkout só para host oficial do Mercado Pago em
    HTTPS — resposta adulterada da API não manda o usuário para
    phishing com a nossa cara."""
    try:
        partes = urlparse(str(url or ""))
    except ValueError:
        return False
    return (partes.scheme == "https"
            and bool(_HOST_CHECKOUT_RE.match(partes.hostname or ""))
            and not partes.username and not partes.password)


def criar_checkout(usuario_id: int, email: str, plano: str) -> str:
    """Cria preferência no Mercado Pago e devolve a URL de checkout.
    O pedido (plano+valor) fica congelado no banco e o id dele é o
    external_reference: mudança de preço depois não rejeita nem
    barateia pagamento já iniciado."""
    from backend import contas
    cfg = _cfg()
    if not cfg or plano not in PLANOS:
        raise PagamentoIndisponivel
    info = PLANOS[plano]
    valor = preco_centavos(plano)
    pedido_id = contas.criar_pedido_premium(usuario_id, plano, valor)
    try:
        r = httpx.post(
            f"{MP_API}/checkout/preferences", timeout=15,
            headers={"Authorization": f"Bearer {cfg['token']}"},
            json={
                "items": [{
                    "title": f"Cartas Pocket {info['rotulo']}",
                    "quantity": 1,
                    "unit_price": valor / 100,
                    "currency_id": "BRL",
                }],
                "payer": {"email": email},
                "external_reference": pedido_id,
                "notification_url": f"{cfg['base']}/api/premium/webhook",
                "back_urls": {
                    "success": f"{cfg['base']}/planos.html?pagamento=ok",
                    "pending": f"{cfg['base']}/planos.html?pagamento=pendente",
                    "failure": f"{cfg['base']}/planos.html?pagamento=falhou",
                },
                "auto_return": "approved",
            })
        r.raise_for_status()
        url = r.json().get("init_point")
    except (httpx.HTTPError, ValueError) as exc:
        raise PagamentoIndisponivel from exc
    if not url_checkout_valida(url):
        raise PagamentoIndisponivel
    return url


def validar_assinatura_webhook(headers, data_id: str) -> None:
    """x-signature do Mercado Pago: ts=...,v1=HMAC_SHA256(manifest)."""
    cfg = _cfg()
    if not cfg:
        raise PagamentoIndisponivel
    assinatura = headers.get("x-signature", "")
    partes = dict(p.split("=", 1) for p in assinatura.split(",") if "=" in p)
    ts, v1 = partes.get("ts", ""), partes.get("v1", "")
    request_id = headers.get("x-request-id", "")
    if not (ts and v1 and data_id):
        raise WebhookInvalido
    manifest = f"id:{data_id};request-id:{request_id};ts:{ts};"
    esperado = hmac.new(cfg["segredo"].encode(), manifest.encode(),
                        hashlib.sha256).hexdigest()
    if not hmac.compare_digest(esperado, v1):
        raise WebhookInvalido
    # Frescor: assinatura capturada não pode ser reapresentada depois.
    # O MP assina cada entrega (ts em ms); janela generosa p/ relógio.
    try:
        ts_segundos = int(ts) / 1000 if len(ts) > 10 else int(ts)
    except ValueError:
        raise WebhookInvalido
    if abs(time.time() - ts_segundos) > 600:
        raise WebhookInvalido


def conferir_pagamento(pagamento: dict, plano: str,
                       valor_esperado_centavos: int | None = None) -> int:
    """Confere valor/moeda/coletor contra o PEDIDO congelado (ou o
    preço atual, só p/ referência legada). Tolerância segura: aceita
    pagamento maior (não prejudica) e diferença coberta por cupom do
    próprio Mercado Pago (coupon_amount) ou de até 1 centavo de
    arredondamento — desconto arbitrário sem cupom não credita.
    Retorna o valor pago em centavos."""
    esperado = (valor_esperado_centavos if valor_esperado_centavos
                is not None else preco_centavos(plano))
    try:
        valor_centavos = round(float(pagamento.get("transaction_amount")) * 100)
        cupom_centavos = round(
            float(pagamento.get("coupon_amount") or 0) * 100)
    except (TypeError, ValueError):
        raise WebhookInvalido
    if valor_centavos + max(0, cupom_centavos) < esperado - 1:
        raise WebhookInvalido
    if pagamento.get("currency_id") != "BRL":
        # Moeda ausente não passa: pagamento nosso é BRL do checkout.
        raise WebhookInvalido
    token = os.environ.get("MERCADO_PAGO_ACCESS_TOKEN", "").strip()
    coletor = _coletor(token) if token else ""
    if not coletor or str(pagamento.get("collector_id") or "") != coletor:
        raise WebhookInvalido
    return valor_centavos


def buscar_pagamento(pagamento_id: str) -> dict:
    """Consulta o pagamento no Mercado Pago (mockável em teste)."""
    cfg = _cfg()
    if not cfg:
        raise PagamentoIndisponivel
    try:
        r = httpx.get(f"{MP_API}/v1/payments/{quote(str(pagamento_id), safe='')}",
                      timeout=15,
                      headers={"Authorization": f"Bearer {cfg['token']}"})
        r.raise_for_status()
        return r.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise WebhookInvalido from exc


def valor_estornado_centavos(pagamento: dict,
                             valor_total_centavos: int) -> int:
    """transaction_amount_refunded acumulado do MP, em centavos.
    Ausente/zero = nenhum estorno parcial registrado. Estorno maior
    que o valor do pagamento é divergência (não revoga além)."""
    bruto = pagamento.get("transaction_amount_refunded")
    if bruto is None:
        return 0
    try:
        centavos = round(float(bruto) * 100)
    except (TypeError, ValueError):
        raise WebhookInvalido
    if centavos < 0 or centavos > valor_total_centavos + 1:
        raise WebhookInvalido
    return min(centavos, valor_total_centavos)
