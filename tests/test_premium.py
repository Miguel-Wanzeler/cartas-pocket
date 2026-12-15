"""Premium: gating, expiração, wishlist, webhook Mercado Pago mockado."""
import hashlib
import hmac
import time

import pytest
from fastapi.testclient import TestClient

import backend.contas as contas
import backend.main as main
import backend.pagamentos as pagamentos
from backend import protecao_conta as protecao

H = {"X-Cartas-Pocket": "1"}


@pytest.fixture()
def cliente(tmp_path, monkeypatch):
    monkeypatch.setenv("CARTAS_POCKET_DB", str(tmp_path / "teste.db"))
    for chave in ("MERCADO_PAGO_ACCESS_TOKEN", "MERCADO_PAGO_WEBHOOK_SECRET",
                  "CARTAS_POCKET_BASE_URL", "PREMIUM_MENSAL_CENTAVOS",
                  "PREMIUM_ANUAL_CENTAVOS", "WISHLIST_LIMITE_GRATIS"):
        monkeypatch.delenv(chave, raising=False)
    return TestClient(main.app)


def cadastrar(cliente, email="miguel@exemplo.com"):
    r = cliente.post("/api/cadastrar", headers=H,
                     json={"email": email, "senha": "senha-forte-123"})
    uid = contas.autenticar(email, "senha-forte-123")
    if uid:
        protecao.marcar_email_verificado(uid)
    cliente.post("/api/entrar", headers=H,
                 json={"email": email, "senha": "senha-forte-123"})
    return r


def test_planos_renderizam_valores(cliente):
    dados = cliente.get("/api/planos").json()
    precos = {p["id"]: p["preco"] for p in dados["planos"]}
    assert precos == {"mensal": "R$ 9,90", "anual": "R$ 79,90"}
    assert dados["pagamento_configurado"] is False
    pagina = cliente.get("/planos.html")
    assert pagina.status_code == 200 and "Planos" in pagina.text


def test_assinar_sem_credencial_aviso_honesto(cliente):
    cadastrar(cliente)
    r = cliente.post("/api/premium/assinar", headers=H, json={"plano": "mensal"})
    assert r.status_code == 503
    assert "Pagamento em breve" in r.json()["detail"]
    assert cliente.get("/api/eu").json()["premium"] is False  # não liberou


def test_gating_e_expiracao(cliente):
    cadastrar(cliente)
    cliente.put("/api/colecao/A1-001", json={"qtd": 1}, headers=H)
    assert cliente.get("/api/premium/estatisticas").status_code == 403
    # exportar os próprios dados é direito (LGPD), não Premium
    assert cliente.get("/api/premium/exportar.csv").status_code == 200
    usuario_id = contas.autenticar("miguel@exemplo.com", "senha-forte-123")
    contas.ativar_premium(usuario_id, 30)
    assert cliente.get("/api/eu").json()["premium"] is True
    stats = cliente.get("/api/premium/estatisticas")
    assert stats.status_code == 200
    assert "por_raridade" in stats.json()
    csv = cliente.get("/api/premium/exportar.csv")
    assert csv.status_code == 200 and "A1-001" in csv.text
    # expirou: volta a ser grátis
    conn = contas.conectar()
    conn.execute("UPDATE usuarios SET premium_ate = ? WHERE id = ?",
                 (int(time.time()) - 10, usuario_id))
    conn.commit(); conn.close()
    assert cliente.get("/api/eu").json()["premium"] is False
    assert cliente.get("/api/premium/estatisticas").status_code == 403


def test_wishlist_limite_gratis_e_premium_ilimitada(cliente, monkeypatch):
    monkeypatch.setenv("WISHLIST_LIMITE_GRATIS", "2")
    cadastrar(cliente)
    for carta in ("A1-001", "A1-002"):
        assert cliente.put(f"/api/colecao/{carta}",
                           json={"qtd": 0, "wish": True}, headers=H).status_code == 200
    r = cliente.put("/api/colecao/A1-003", json={"qtd": 0, "wish": True}, headers=H)
    assert r.status_code == 403 and "Premium" in r.json()["detail"]
    usuario_id = contas.autenticar("miguel@exemplo.com", "senha-forte-123")
    contas.ativar_premium(usuario_id, 30)
    assert cliente.put("/api/colecao/A1-003",
                       json={"qtd": 0, "wish": True}, headers=H).status_code == 200


def _configurar_mp(monkeypatch):
    monkeypatch.setenv("MERCADO_PAGO_ACCESS_TOKEN", "token-teste")
    monkeypatch.setenv("MERCADO_PAGO_WEBHOOK_SECRET", "segredo-webhook")
    monkeypatch.setenv("CARTAS_POCKET_BASE_URL", "https://exemplo.test")
    monkeypatch.setenv("MERCADO_PAGO_COLLECTOR_ID", "123456")


def _assinatura(data_id, segredo="segredo-webhook", ts=None, req="req-1"):
    ts = ts or str(int(time.time() * 1000))  # MP assina com ts em ms, fresco
    manifest = f"id:{data_id};request-id:{req};ts:{ts};"
    v1 = hmac.new(segredo.encode(), manifest.encode(), hashlib.sha256).hexdigest()
    return {"x-signature": f"ts={ts},v1={v1}", "x-request-id": req}


def test_webhook_valido_ativa_e_invalido_recusa(cliente, monkeypatch):
    _configurar_mp(monkeypatch)
    cadastrar(cliente)
    usuario_id = contas.autenticar("miguel@exemplo.com", "senha-forte-123")
    monkeypatch.setattr(pagamentos, "buscar_pagamento", lambda pid: {
        "status": "approved", "transaction_amount": 9.90,
        "currency_id": "BRL", "collector_id": 123456,
        "external_reference": f"{usuario_id}:mensal",
    })
    corpo = {"type": "payment", "data": {"id": "12345"}}
    invalido = cliente.post("/api/premium/webhook", json=corpo,
                            headers=_assinatura("12345", segredo="errado"))
    assert invalido.status_code == 401
    assert cliente.get("/api/eu").json()["premium"] is False
    valido = cliente.post("/api/premium/webhook", json=corpo,
                          headers=_assinatura("12345"))
    assert valido.status_code == 200
    assert cliente.get("/api/eu").json()["premium"] is True


def test_webhook_pagamento_nao_aprovado_nao_libera(cliente, monkeypatch):
    _configurar_mp(monkeypatch)
    cadastrar(cliente)
    usuario_id = contas.autenticar("miguel@exemplo.com", "senha-forte-123")
    monkeypatch.setattr(pagamentos, "buscar_pagamento", lambda pid: {
        "status": "pending", "transaction_amount": 79.90,
        "currency_id": "BRL", "collector_id": 123456,
        "external_reference": f"{usuario_id}:anual"})
    r = cliente.post("/api/premium/webhook",
                     json={"type": "payment", "data": {"id": "999"}},
                     headers=_assinatura("999"))
    assert r.status_code == 200
    assert cliente.get("/api/eu").json()["premium"] is False
