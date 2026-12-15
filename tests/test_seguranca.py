"""Correções da avaliação de segurança 2026-12-15 (A1-A3, M1-M6, baixas)."""
import hashlib
import hmac
import time

import pytest
from fastapi.testclient import TestClient

import backend.contas as contas
import backend.main as main
import backend.pagamentos as pagamentos

H = {"X-Cartas-Pocket": "1"}


@pytest.fixture()
def cliente(tmp_path, monkeypatch):
    monkeypatch.setenv("CARTAS_POCKET_DB", str(tmp_path / "teste.db"))
    for chave in ("MERCADO_PAGO_ACCESS_TOKEN", "MERCADO_PAGO_WEBHOOK_SECRET",
                  "CARTAS_POCKET_BASE_URL", "MERCADO_PAGO_COLLECTOR_ID"):
        monkeypatch.delenv(chave, raising=False)
    return TestClient(main.app)


def cadastrar(cliente, email="miguel@exemplo.com", senha="senha-forte-123"):
    r = cliente.post("/api/cadastrar", headers=H,
                     json={"email": email, "senha": senha})
    if r.status_code == 200:
        cliente.post("/api/entrar", headers=H,
                     json={"email": email, "senha": senha})
    return r


def test_openapi_fechado_e_headers(cliente):
    assert cliente.get("/openapi.json").status_code == 404
    r = cliente.get("/api/saude")
    # câmera só do próprio site: foto p/ adicionar carta (leitura local)
    assert "camera=(self)" in r.headers["permissions-policy"]
    assert "object-src 'none'" in r.headers["content-security-policy"]
    txt = cliente.get("/.well-known/security.txt").text
    assert "Contact:" in txt and "Expires:" in txt


def test_422_nao_ecoa_senha(cliente):
    senha = "segredo-" + "x" * 200
    r = cliente.post("/api/cadastrar", headers=H,
                     json={"email": "a@exemplo.com", "senha": senha})
    assert r.status_code == 422
    assert senha not in r.text and "input" not in r.text


def test_corpo_grande_demais_413(cliente):
    r = cliente.post("/api/cadastrar", headers=H,
                     content=b'{"email":"a@exemplo.com","senha":"'
                     + b"x" * 1_100_000 + b'"}')
    assert r.status_code == 413


def test_cadastro_duplicado_mensagem_generica(cliente):
    r1 = cadastrar(cliente)
    cliente.post("/api/sair", headers=H, json={})
    r = cliente.post("/api/cadastrar", headers=H, json={
        "email": "miguel@exemplo.com", "senha": "outra-senha-123"})
    assert r.status_code == r1.status_code == 200
    assert r.json() == r1.json()  # idêntico: não enumera
    assert cliente.get("/api/eu").json()["logado"] is False


def test_trava_por_conta_no_login(cliente):
    cadastrar(cliente)
    cliente.post("/api/sair", headers=H, json={})
    for _ in range(10):
        r = cliente.post("/api/entrar", headers=H, json={
            "email": "miguel@exemplo.com", "senha": "errada-12345"})
        assert r.status_code == 401
    r = cliente.post("/api/entrar", headers=H, json={
        "email": "miguel@exemplo.com", "senha": "senha-forte-123"})
    assert r.status_code == 429


def test_trocar_senha_revoga_outras_sessoes(cliente):
    cadastrar(cliente)
    outro = TestClient(main.app)
    outro.post("/api/entrar", headers=H, json={
        "email": "miguel@exemplo.com", "senha": "senha-forte-123"})
    assert outro.get("/api/eu").json()["logado"] is True
    r = cliente.post("/api/trocar-senha", headers=H, json={
        "senha_atual": "senha-forte-123", "nova_senha": "outra-senha-456"})
    assert r.status_code == 200
    assert cliente.get("/api/eu").json()["logado"] is True  # sessão nova
    assert outro.get("/api/eu").json()["logado"] is False  # revogada
    assert contas.autenticar("miguel@exemplo.com", "senha-forte-123") is None
    assert contas.autenticar("miguel@exemplo.com", "outra-senha-456")


def test_sair_de_tudo(cliente):
    cadastrar(cliente)
    assert cliente.post("/api/sair-de-tudo", headers=H,
                        json={}).status_code == 200
    assert cliente.get("/api/eu").json()["logado"] is False


def test_pre_hijacking_vinculo_invalida_senha_e_sessao(cliente):
    cadastrar(cliente, email="vitima@exemplo.com", senha="senha-do-atacante")
    token = cliente.cookies.get("cp_sessao")
    assert contas.usuario_da_sessao(token)
    contas.vincular_ou_criar_social("google", "g-9", "vitima@exemplo.com")
    assert contas.autenticar("vitima@exemplo.com",
                             "senha-do-atacante") is None
    assert contas.usuario_da_sessao(token) is None


def test_cookie_oauth_assinado():
    valor = main._assinar_oauth({"state": "abc"})
    assert main._ler_oauth(valor) == {"state": "abc"}
    assert main._ler_oauth(valor[:-2] + "00") is None
    assert main._ler_oauth("eyJzdGF0ZSI6ICJhYmMifQ==") is None  # sem assinatura


def _mp(cliente, monkeypatch, pagamento):
    monkeypatch.setenv("MERCADO_PAGO_ACCESS_TOKEN", "token-teste")
    monkeypatch.setenv("MERCADO_PAGO_WEBHOOK_SECRET", "segredo-webhook")
    monkeypatch.setenv("CARTAS_POCKET_BASE_URL", "https://exemplo.test")
    monkeypatch.setenv("MERCADO_PAGO_COLLECTOR_ID", "123456")
    pagamento.setdefault("collector_id", 123456)
    monkeypatch.setattr(pagamentos, "buscar_pagamento",
                        lambda pid: pagamento)


def _assinatura(data_id, ts=None):
    ts = ts or str(int(time.time() * 1000))
    manifest = f"id:{data_id};request-id:req-1;ts:{ts};"
    v1 = hmac.new(b"segredo-webhook", manifest.encode(),
                  hashlib.sha256).hexdigest()
    return {"x-signature": f"ts={ts},v1={v1}", "x-request-id": "req-1"}


def test_webhook_idempotente_e_confere_valor(cliente, monkeypatch):
    cadastrar(cliente)
    uid = contas.autenticar("miguel@exemplo.com", "senha-forte-123")
    _mp(cliente, monkeypatch, {
        "status": "approved", "transaction_amount": 9.90,
        "currency_id": "BRL", "external_reference": f"{uid}:mensal"})
    corpo = {"type": "payment", "data": {"id": "555"}}
    r1 = cliente.post("/api/premium/webhook", json=corpo,
                      headers=_assinatura("555"))
    assert r1.status_code == 200 and r1.json()["ja_processado"] is False
    r2 = cliente.post("/api/premium/webhook", json=corpo,
                      headers=_assinatura("555"))  # replay/retentativa
    assert r2.status_code == 200 and r2.json()["ja_processado"] is True
    assert r2.json()["premium_ate"] == r1.json()["premium_ate"]  # não somou

    _mp(cliente, monkeypatch, {
        "status": "approved", "transaction_amount": 0.01,
        "currency_id": "BRL", "external_reference": f"{uid}:anual"})
    r3 = cliente.post("/api/premium/webhook",
                      json={"type": "payment", "data": {"id": "556"}},
                      headers=_assinatura("556"))
    assert r3.status_code == 422  # valor divergente do plano

    velha = str(int((time.time() - 3600) * 1000))
    r4 = cliente.post("/api/premium/webhook", json=corpo,
                      headers=_assinatura("555", ts=velha))
    assert r4.status_code == 401  # assinatura velha não reapresenta


def test_webhook_usuario_inexistente_nao_inventa_premium(cliente, monkeypatch):
    _mp(cliente, monkeypatch, {
        "status": "approved", "transaction_amount": 9.90,
        "currency_id": "BRL", "external_reference": "99999:mensal"})
    r = cliente.post("/api/premium/webhook",
                     json={"type": "payment", "data": {"id": "777"}},
                     headers=_assinatura("777"))
    assert r.status_code == 200
    assert r.json()["ignorado"] == "usuario_inexistente"


def test_csv_injection_neutralizado(cliente, monkeypatch):
    cadastrar(cliente)
    cliente.put("/api/colecao/A1-001", headers=H, json={"qtd": 1})
    monkeypatch.setattr(main, "_cartas_das_expansoes_presentes",
                        lambda colecao: {"A1-001": {
                            "nome": "=2+5", "expansao": "@cmd",
                            "raridade": "-1"}})
    texto = cliente.get("/api/premium/exportar.csv").text
    assert "'=2+5" in texto and "'@cmd" in texto and "'-1" in texto


def test_sqlite_wal_e_mesclar_em_lote(cliente, monkeypatch):
    conn = contas.conectar()
    assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    conn.close()
    monkeypatch.setenv("WISHLIST_LIMITE_GRATIS", "2")
    cadastrar(cliente)
    itens = {f"A1-{i:03d}": {"qtd": 1, "wish": True} for i in range(50)}
    r = cliente.post("/api/colecao/mesclar", headers=H, json={"itens": itens})
    assert r.status_code == 200
    salvos = r.json()["itens"]
    assert len(salvos) == 50
    assert sum(1 for i in salvos.values() if i["wish"]) == 2  # limite grátis
