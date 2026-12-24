"""Correções da revisão de segurança 2026-12-21 (itens 1 e 2).

1. Estorno/chargeback (total, parcial, repetido, antes do approved)
   revoga o Premium proporcionalmente, sem subtrair 2x.
2a. Trava de 2FA acumulada por conta (re-login não zera; sucesso zera).
2b. E-mail não confirmado não publica oferta/proposta nem assina.
2c. Conta só-Google exige reautenticação fresca p/ 2FA/excluir.
"""
import base64
import hashlib
import hmac
import json
import time

import pytest
from fastapi.testclient import TestClient

import backend.contas as contas
import backend.main as main
import backend.pagamentos as pagamentos
import backend.social as social
from backend import protecao_conta as protecao

H = {"X-Cartas-Pocket": "1"}
SEGREDO = "segredo-de-teste-com-mais-de-32-caracteres!!"
DIA = 86400


@pytest.fixture()
def cliente(tmp_path, monkeypatch):
    monkeypatch.setenv("CARTAS_POCKET_DB", str(tmp_path / "teste.db"))
    monkeypatch.setenv("CARTAS_POCKET_SECRET", SEGREDO)
    for chave in ("RESEND_API_KEY", "EMAIL_SMTP_HOST", "EMAIL_REMETENTE",
                  "MERCADO_PAGO_ACCESS_TOKEN",
                  "MERCADO_PAGO_WEBHOOK_SECRET",
                  "CARTAS_POCKET_BASE_URL", "GOOGLE_CLIENT_ID",
                  "GOOGLE_CLIENT_SECRET", "GOOGLE_REDIRECT_URI"):
        monkeypatch.delenv(chave, raising=False)
    protecao.preparar()
    return TestClient(main.app, follow_redirects=False)


def cadastrar(cliente, email="miguel@exemplo.com", verificado=True):
    cliente.post("/api/cadastrar", headers=H,
                 json={"email": email, "senha": "senha-forte-123"})
    uid = contas.autenticar(email, "senha-forte-123")
    if verificado and uid:
        protecao.marcar_email_verificado(uid)
    cliente.post("/api/entrar", headers=H,
                 json={"email": email, "senha": "senha-forte-123"})
    return uid


def premium_ate(uid):
    conn = contas.conectar()
    try:
        row = conn.execute(
            "SELECT premium_ate FROM usuarios WHERE id = ?",
            (uid,)).fetchone()
        return row["premium_ate"] if row else None
    finally:
        conn.close()


# -- 1. webhook: estorno/chargeback -------------------------------------------

def _configurar_mp(monkeypatch):
    monkeypatch.setenv("MERCADO_PAGO_ACCESS_TOKEN", "token-teste")
    monkeypatch.setenv("MERCADO_PAGO_WEBHOOK_SECRET", "segredo-webhook")
    monkeypatch.setenv("CARTAS_POCKET_BASE_URL", "https://exemplo.test")
    monkeypatch.setenv("MERCADO_PAGO_COLLECTOR_ID", "123456")


def _assinatura(data_id):
    ts = str(int(time.time() * 1000))
    manifest = f"id:{data_id};request-id:req-1;ts:{ts};"
    v1 = hmac.new(b"segredo-webhook", manifest.encode(),
                  hashlib.sha256).hexdigest()
    return {"x-signature": f"ts={ts},v1={v1}", "x-request-id": "req-1"}


def _webhook(cliente, monkeypatch, pid, pagamento):
    monkeypatch.setattr(pagamentos, "buscar_pagamento",
                        lambda _pid: pagamento)
    return cliente.post("/api/premium/webhook",
                        json={"type": "payment", "data": {"id": pid}},
                        headers=_assinatura(pid))


def _pagamento(uid, status="approved", plano="anual", valor=79.90,
               estornado=None):
    dados = {"status": status, "transaction_amount": valor,
             "currency_id": "BRL", "collector_id": 123456,
             "external_reference": f"{uid}:{plano}"}
    if estornado is not None:
        dados["transaction_amount_refunded"] = estornado
    return dados


def test_estorno_total_revoga_e_repetido_nao_subtrai_2x(cliente, monkeypatch):
    _configurar_mp(monkeypatch)
    uid = cadastrar(cliente)
    r = _webhook(cliente, monkeypatch, "p1", _pagamento(uid))
    assert r.status_code == 200 and r.json()["status"] == "approved"
    ate = premium_ate(uid)
    assert ate > time.time() + 364 * DIA

    r = _webhook(cliente, monkeypatch, "p1",
                 _pagamento(uid, status="refunded", estornado=79.90))
    assert r.status_code == 200 and r.json()["status"] == "refunded"
    assert cliente.get("/api/eu").json()["premium"] is False

    # Repetição do webhook: não debita de novo nem ressuscita.
    r = _webhook(cliente, monkeypatch, "p1",
                 _pagamento(uid, status="refunded", estornado=79.90))
    assert r.status_code == 200 and r.json()["ja_revogado"] is True
    assert cliente.get("/api/eu").json()["premium"] is False

    # Approved tardio do mesmo payment_id NÃO credita de volta.
    r = _webhook(cliente, monkeypatch, "p1", _pagamento(uid))
    assert r.status_code == 200
    assert cliente.get("/api/eu").json()["premium"] is False


def test_chargeback_revoga_sem_campo_de_estorno(cliente, monkeypatch):
    _configurar_mp(monkeypatch)
    uid = cadastrar(cliente)
    _webhook(cliente, monkeypatch, "p2", _pagamento(uid))
    assert cliente.get("/api/eu").json()["premium"] is True
    r = _webhook(cliente, monkeypatch, "p2",
                 _pagamento(uid, status="charged_back"))
    assert r.status_code == 200 and r.json()["status"] == "charged_back"
    assert cliente.get("/api/eu").json()["premium"] is False


def test_estorno_parcial_proporcional_e_acumulado(cliente, monkeypatch):
    _configurar_mp(monkeypatch)
    uid = cadastrar(cliente)
    _webhook(cliente, monkeypatch, "p3", _pagamento(uid))
    ate_inicial = premium_ate(uid)

    # Metade estornada (status continua approved): ceil(365/2)=183 dias.
    r = _webhook(cliente, monkeypatch, "p3",
                 _pagamento(uid, estornado=39.95))
    assert r.status_code == 200
    assert r.json()["valor_revogado_centavos"] == 3995
    assert premium_ate(uid) == ate_inicial - 183 * DIA

    # Mesmo webhook de novo: delta zero.
    r = _webhook(cliente, monkeypatch, "p3",
                 _pagamento(uid, estornado=39.95))
    assert r.json()["ja_revogado"] is True
    assert premium_ate(uid) == ate_inicial - 183 * DIA

    # Acumulado sobe p/ 75%: alvo ceil(365*0,75)=274, delta 91.
    r = _webhook(cliente, monkeypatch, "p3",
                 _pagamento(uid, estornado=59.93))
    assert premium_ate(uid) == ate_inicial - 274 * DIA
    assert cliente.get("/api/eu").json()["premium"] is True


def test_estorno_antes_do_approved_nao_credita(cliente, monkeypatch):
    _configurar_mp(monkeypatch)
    uid = cadastrar(cliente)
    r = _webhook(cliente, monkeypatch, "p4",
                 _pagamento(uid, status="refunded", estornado=79.90))
    assert r.status_code == 200
    r = _webhook(cliente, monkeypatch, "p4", _pagamento(uid))
    assert r.status_code == 200
    assert cliente.get("/api/eu").json()["premium"] is False
    assert premium_ate(uid) is None


def test_estorno_parcial_antes_do_approved_credita_so_liquido(
        cliente, monkeypatch):
    _configurar_mp(monkeypatch)
    uid = cadastrar(cliente)
    _webhook(cliente, monkeypatch, "p5",
             _pagamento(uid, status="refunded", estornado=39.95))
    assert cliente.get("/api/eu").json()["premium"] is False
    _webhook(cliente, monkeypatch, "p5", _pagamento(uid, estornado=39.95))
    ate = premium_ate(uid)
    # 365 - 183 = 182 dias líquidos.
    assert time.time() + 181 * DIA < ate < time.time() + 183 * DIA


def test_estorno_maior_que_pagamento_e_moeda_ausente_recusam(
        cliente, monkeypatch):
    _configurar_mp(monkeypatch)
    uid = cadastrar(cliente)
    _webhook(cliente, monkeypatch, "p6", _pagamento(uid))
    r = _webhook(cliente, monkeypatch, "p6",
                 _pagamento(uid, estornado=200.00))
    assert r.status_code == 422
    sem_moeda = _pagamento(uid, status="refunded")
    del sem_moeda["currency_id"]
    r = _webhook(cliente, monkeypatch, "p6", sem_moeda)
    assert r.status_code == 422
    assert cliente.get("/api/eu").json()["premium"] is True


def test_webhook_conta_inexistente_200_ignorado(cliente, monkeypatch):
    _configurar_mp(monkeypatch)
    cadastrar(cliente)
    r = _webhook(cliente, monkeypatch, "p7",
                 _pagamento(99999, status="refunded", estornado=79.90))
    assert r.status_code == 200
    assert r.json()["ignorado"] == "usuario_inexistente"


def test_revogacao_nao_rouba_dias_de_outra_compra(cliente, monkeypatch):
    _configurar_mp(monkeypatch)
    uid = cadastrar(cliente)
    _webhook(cliente, monkeypatch, "p8", _pagamento(uid))  # anual
    _webhook(cliente, monkeypatch, "p9",
             _pagamento(uid, plano="mensal", valor=9.90))  # +30 dias
    ate = premium_ate(uid)
    _webhook(cliente, monkeypatch, "p8",
             _pagamento(uid, status="refunded", estornado=79.90))
    # Só os 365 do anual saem; os 30 do mensal ficam.
    assert premium_ate(uid) == ate - 365 * DIA
    assert cliente.get("/api/eu").json()["premium"] is True


# -- 2a. trava de 2FA por conta -------------------------------------------------

def _codigo(segredo_base32, passo_extra=0):
    segredo = base64.b32decode(segredo_base32)
    return protecao._codigo_totp(
        segredo, int(time.time()) // 30 + passo_extra)


def _ligar_2fa(uid):
    dados = protecao.iniciar_2fa(uid, "miguel@exemplo.com")
    protecao.confirmar_2fa(uid, _codigo(dados["segredo"]))
    return dados["segredo"]


def test_trava_2fa_acumula_entre_desafios_e_relogin(cliente):
    uid = cadastrar(cliente)
    _ligar_2fa(uid)
    # 5 erros matam o 1º desafio; re-login emite outro, mas a conta
    # continua contando: mais 5 = 10 acumulados -> trava de 30 min.
    for _ in range(2):
        desafio = protecao.criar_desafio(uid)
        for _ in range(5):
            assert protecao.responder_desafio(desafio, "000000") is None
    assert protecao.bloqueio_2fa_restante(uid) > 25 * 60

    # Senha certa NÃO emite desafio novo nem zera: 429 + Retry-After.
    cliente.post("/api/sair", headers=H, json={})
    r = cliente.post("/api/entrar", headers=H, json={
        "email": "miguel@exemplo.com", "senha": "senha-forte-123"})
    assert r.status_code == 429
    assert int(r.headers["retry-after"]) > 25 * 60
    assert protecao.bloqueio_2fa_restante(uid) > 25 * 60
    with pytest.raises(protecao.ProtecaoInvalida):
        protecao.criar_desafio(uid)


def test_sucesso_2fa_zera_contador(cliente):
    uid = cadastrar(cliente)
    segredo = _ligar_2fa(uid)
    desafio = protecao.criar_desafio(uid)
    for _ in range(5):
        assert protecao.responder_desafio(desafio, "000000") is None
    # Sucesso (código do passo seguinte, anti-replay) limpa as falhas:
    # outros 5 erros depois NÃO travam (seriam 10 sem o reset).
    desafio = protecao.criar_desafio(uid)
    assert protecao.responder_desafio(
        desafio, _codigo(segredo, passo_extra=1)) == uid
    desafio = protecao.criar_desafio(uid)
    for _ in range(5):
        assert protecao.responder_desafio(desafio, "000000") is None
    assert protecao.bloqueio_2fa_restante(uid) == 0


# -- 2b. e-mail não confirmado ---------------------------------------------------

def test_email_nao_confirmado_nao_publica_nem_assina(cliente):
    cadastrar(cliente, verificado=False)
    # Login/coleção/leitura continuam livres.
    assert cliente.get("/api/eu").json()["logado"] is True
    assert cliente.put("/api/colecao/A1-001", headers=H,
                       json={"qtd": 1}).status_code == 200

    r = cliente.post("/api/trocas", headers=H, json={
        "carta_id": "sv03-125", "qtd": 1, "procura_texto": "procuro X"})
    assert r.status_code == 403 and "e-mail confirmado" in \
        r.json()["detail"]
    r = cliente.post("/api/trocas/1/proposta", headers=H, json={
        "oferece_carta_id": "sv03-126"})
    assert r.status_code == 403
    r = cliente.post("/api/trocas/sacola", headers=H, json={
        "oferta_ids": [1], "ofereco": []})
    assert r.status_code == 403
    r = cliente.post("/api/premium/assinar", headers=H,
                     json={"plano": "mensal"})
    assert r.status_code == 403 and "perfil" in r.json()["detail"]


def test_email_confirmado_publica_propoe_e_assina(cliente):
    dono = TestClient(main.app, follow_redirects=False)
    cadastrar(dono, email="dono@exemplo.com")
    dono.put("/api/fisicas/colecao", headers=H, json={
        "carta_id": "sv03-125", "condicao": "NM", "idioma": "pt",
        "qtd": 2, "qtd_troca": 1, "wish": False})
    r = dono.post("/api/trocas", headers=H, json={
        "carta_id": "sv03-125", "qtd": 1,
        "procura_texto": "procuro Charizard ex"})
    assert r.status_code == 200, r.text
    oferta_id = r.json()["oferta"]["id"]

    uid = cadastrar(cliente, verificado=False)
    r = cliente.post(f"/api/trocas/{oferta_id}/proposta", headers=H,
                     json={"oferece_carta_id": "sv03-126"})
    assert r.status_code == 403
    protecao.marcar_email_verificado(uid)
    r = cliente.post(f"/api/trocas/{oferta_id}/proposta", headers=H,
                     json={"oferece_carta_id": "sv03-126"})
    assert r.status_code == 200, r.text
    # Assinar verificado passa do 403 (sem credencial MP: 503 honesto).
    r = cliente.post("/api/premium/assinar", headers=H,
                     json={"plano": "mensal"})
    assert r.status_code == 503


# -- 2c. reautenticação Google ---------------------------------------------------

def _google(cliente, monkeypatch, claims):
    monkeypatch.setenv("GOOGLE_CLIENT_ID",
                       "cliente-teste.apps.googleusercontent.com")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "segredo-teste")
    monkeypatch.setenv("GOOGLE_REDIRECT_URI",
                       "https://exemplo.test/api/auth/google/callback")
    monkeypatch.setattr(social, "trocar_codigo",
                        lambda code, verifier: "id-token")
    monkeypatch.setattr(social, "validar_id_token",
                        lambda token, nonce: claims)


def _callback(cliente, reauth=""):
    r = cliente.get("/api/auth/google",
                    params={"reauth": reauth} if reauth else None)
    assert r.status_code == 302
    if reauth:
        assert "prompt=login" in r.headers["location"]
        assert "max_age=0" in r.headers["location"]
    guardado = json.loads(base64.urlsafe_b64decode(
        cliente.cookies.get("cp_oauth").rsplit(".", 1)[0]))
    return cliente.get("/api/auth/google/callback",
                       params={"code": "codigo",
                               "state": guardado["state"]})


def test_so_google_2fa_e_excluir_exigem_reauth(cliente, monkeypatch):
    claims = {"sub": "g-rev", "email": "social@exemplo.com",
              "email_verified": True}
    _google(cliente, monkeypatch, claims)
    _callback(cliente)
    eu = cliente.get("/api/eu").json()
    assert eu["logado"] is True and eu["tem_senha"] is False
    # E-mail verificado pelo Google conta como confirmado.
    assert eu["email_verificado"] is True

    # Sessão sozinha não inicia 2FA nem exclui (nem digitando e-mail).
    r = cliente.post("/api/2fa/iniciar", headers=H,
                     json={"codigo": "", "senha": ""})
    assert r.status_code == 401
    assert r.headers.get("x-reautenticacao") == "2fa"
    r = cliente.post("/api/excluir-conta", headers=H, json={
        "email": "social@exemplo.com", "senha": ""})
    assert r.status_code == 401
    assert r.headers.get("x-reautenticacao") == "excluir-conta"

    # Reauth fresca (auth_time recente, mesmo sub) libera o 2FA.
    claims["auth_time"] = int(time.time())
    r = _callback(cliente, reauth="2fa")
    assert "reautenticado=2fa" in r.headers["location"]
    r = cliente.post("/api/2fa/iniciar", headers=H,
                     json={"codigo": "", "senha": ""})
    assert r.status_code == 200, r.text
    # ...mas a prova é da ação 2fa: excluir continua exigindo a dele.
    r = cliente.post("/api/excluir-conta", headers=H, json={
        "email": "social@exemplo.com", "senha": ""})
    assert r.status_code == 401


def test_reauth_outro_sub_ou_outra_sessao_recusa(cliente, monkeypatch):
    claims = {"sub": "g-dono", "email": "dono@exemplo.com",
              "email_verified": True, "auth_time": int(time.time())}
    _google(cliente, monkeypatch, claims)
    _callback(cliente)
    # Outra identidade Google não reautentica esta conta.
    claims.update(sub="g-outro", email="outro@exemplo.com")
    r = _callback(cliente, reauth="excluir-conta")
    assert "erro=reautenticacao" in r.headers["location"]
    r = cliente.post("/api/excluir-conta", headers=H, json={
        "email": "dono@exemplo.com", "senha": ""})
    assert r.status_code == 401
