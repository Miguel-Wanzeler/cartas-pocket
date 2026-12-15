"""Regressões da revisão de segurança 2026-12-15 (altos/médios/baixos)."""
import base64
import hashlib
import hmac
import time

import pytest
from fastapi.testclient import TestClient

import backend.contas as contas
import backend.correio as correio
import backend.extras as extras
import backend.fisicas as fisicas
import backend.limites as limites
import backend.main as main
import backend.pagamentos as pagamentos
from backend import protecao_conta as protecao
from tests.test_fisicas import H, transporte


@pytest.fixture()
def cliente(tmp_path, monkeypatch):
    monkeypatch.setenv("CARTAS_POCKET_DB", str(tmp_path / "teste.db"))
    monkeypatch.setenv("CARTAS_POCKET_SECRET", "segredo-teste-" + "x" * 40)
    for chave in ("MERCADO_PAGO_ACCESS_TOKEN", "MERCADO_PAGO_WEBHOOK_SECRET",
                  "MERCADO_PAGO_COLLECTOR_ID", "CARTAS_POCKET_BASE_URL",
                  "RESEND_API_KEY", "EMAIL_REMETENTE", "EMAIL_SMTP_HOST"):
        monkeypatch.delenv(chave, raising=False)
    monkeypatch.setattr(main, "cliente_fisicas", fisicas.ClienteFisicas(
        dir_cache=tmp_path / "cache", transporte=transporte()))
    return TestClient(main.app)


def conta(email, verificado=True):
    c = TestClient(main.app)
    r = c.post("/api/cadastrar", headers=H,
               json={"email": email, "senha": "senha-forte-123"})
    assert r.status_code == 200, r.text
    uid = contas.autenticar(email, "senha-forte-123")
    if verificado:
        protecao.marcar_email_verificado(uid)
    c.post("/api/entrar", headers=H,
           json={"email": email, "senha": "senha-forte-123"})
    return c, uid


def item_troca(c, carta_id="sv03.5-001", qtd=2):
    r = c.put("/api/fisicas/colecao", headers=H, json={
        "carta_id": carta_id, "condicao": "NM", "idioma": "pt",
        "qtd": qtd, "qtd_troca": qtd, "wish": False})
    assert r.status_code == 200, r.text


def publicar(c, carta_id="sv03.5-001", qtd=1):
    item_troca(c, carta_id)
    r = c.post("/api/trocas", headers=H,
               json={"carta_id": carta_id, "qtd": qtd})
    assert r.status_code == 200, r.text
    return r.json()["oferta"]


# -- alto 1: e-mail / verificação -------------------------------------------
def test_sem_email_verificado_sem_oferta_proposta_assinatura(cliente):
    dono, _ = conta("dono@exemplo.com")
    oferta = publicar(dono)
    eu, uid = conta("eu@exemplo.com", verificado=False)
    item_troca(eu, "sv03.5-002")
    r = eu.post("/api/trocas", headers=H, json={"carta_id": "sv03.5-002"})
    assert r.status_code == 403 and "confirm" in r.json()["detail"].lower()
    r = eu.post(f"/api/trocas/{oferta['id']}/proposta", headers=H, json={
        "oferece_carta_id": "sv03.5-002"})
    assert r.status_code == 403
    r = eu.post("/api/premium/assinar", headers=H, json={"plano": "mensal"})
    assert r.status_code == 403  # nem chega no "pagamento em breve"
    protecao.marcar_email_verificado(uid)
    r = eu.post("/api/premium/assinar", headers=H, json={"plano": "mensal"})
    assert r.status_code == 503  # verificado: gate passou, MP desligado


def test_correio_brevo_smtp_e_resend_configuraveis(cliente, monkeypatch):
    assert correio.configurado() is False
    monkeypatch.setenv("CARTAS_POCKET_BASE_URL", "https://exemplo.test")
    monkeypatch.setenv("EMAIL_REMETENTE", "cartas@exemplo.com")
    monkeypatch.setenv("EMAIL_SMTP_HOST", "smtp-relay.brevo.com")
    monkeypatch.setenv("EMAIL_SMTP_USUARIO", "login-brevo")
    monkeypatch.setenv("EMAIL_SMTP_SENHA", "chave-smtp")
    assert correio.configurado() is True and correio.provedor() == "smtp"
    monkeypatch.delenv("EMAIL_SMTP_HOST")
    monkeypatch.setenv("RESEND_API_KEY", "re_teste")
    assert correio.configurado() is True and correio.provedor() == "resend"
    monkeypatch.setenv("EMAIL_REMETENTE", "invalido")
    assert correio.configurado() is False


# -- alto 2 + médio webhook: estorno, pedido congelado, coletor -------------
def _mp(monkeypatch, pagamento):
    monkeypatch.setenv("MERCADO_PAGO_ACCESS_TOKEN", "token-teste")
    monkeypatch.setenv("MERCADO_PAGO_WEBHOOK_SECRET", "segredo-webhook")
    monkeypatch.setenv("MERCADO_PAGO_COLLECTOR_ID", "123456")
    monkeypatch.setenv("CARTAS_POCKET_BASE_URL", "https://exemplo.test")
    pagamento.setdefault("collector_id", 123456)
    monkeypatch.setattr(pagamentos, "buscar_pagamento",
                        lambda pid: pagamento)


def _webhook(c, data_id):
    ts = str(int(time.time() * 1000))
    manifest = f"id:{data_id};request-id:req-1;ts:{ts};"
    v1 = hmac.new(b"segredo-webhook", manifest.encode(),
                  hashlib.sha256).hexdigest()
    return c.post("/api/premium/webhook",
                  json={"type": "payment", "data": {"id": data_id}},
                  headers={"x-signature": f"ts={ts},v1={v1}",
                           "x-request-id": "req-1"})


def test_estorno_e_chargeback_removem_premium_idempotente(cliente, monkeypatch):
    eu, uid = conta("eu@exemplo.com")
    pedido = contas.criar_pedido_premium(uid, "anual", 7990)
    base = {"transaction_amount": 79.90, "currency_id": "BRL",
            "external_reference": pedido}
    _mp(monkeypatch, {**base, "status": "approved"})
    assert _webhook(eu, "900").status_code == 200
    assert eu.get("/api/eu").json()["premium"] is True
    _mp(monkeypatch, {**base, "status": "refunded"})
    r = _webhook(eu, "900")
    assert r.status_code == 200 and r.json()["ja_revogado"] is False
    assert eu.get("/api/eu").json()["premium"] is False
    r = _webhook(eu, "900")  # repetido não debita de novo
    assert r.json()["ja_revogado"] is True
    assert eu.get("/api/eu").json()["premium"] is False
    # chargeback revertido pelo MP (approved de novo) recredita uma vez
    _mp(monkeypatch, {**base, "status": "approved"})
    assert _webhook(eu, "900").status_code == 200
    assert eu.get("/api/eu").json()["premium"] is True
    _mp(monkeypatch, {**base, "status": "charged_back"})
    assert _webhook(eu, "900").status_code == 200
    assert eu.get("/api/eu").json()["premium"] is False


def test_webhook_valor_do_pedido_congelado_e_cupom(cliente, monkeypatch):
    eu, uid = conta("eu@exemplo.com")
    # preço mudou depois do checkout: vale o congelado (R$ 5,00)
    pedido = contas.criar_pedido_premium(uid, "mensal", 500)
    _mp(monkeypatch, {"status": "approved", "transaction_amount": 5.00,
                      "currency_id": "BRL", "external_reference": pedido})
    assert _webhook(eu, "901").status_code == 200
    assert eu.get("/api/eu").json()["premium"] is True
    # desconto sem cupom não credita; com cupom do MP, sim
    pedido2 = contas.criar_pedido_premium(uid, "mensal", 990)
    _mp(monkeypatch, {"status": "approved", "transaction_amount": 8.90,
                      "currency_id": "BRL", "external_reference": pedido2})
    assert _webhook(eu, "902").status_code == 422
    _mp(monkeypatch, {"status": "approved", "transaction_amount": 8.90,
                      "coupon_amount": 1.00, "currency_id": "BRL",
                      "external_reference": pedido2})
    assert _webhook(eu, "902").status_code == 200
    # coletor errado não credita
    pedido3 = contas.criar_pedido_premium(uid, "mensal", 990)
    _mp(monkeypatch, {"status": "approved", "transaction_amount": 9.90,
                      "currency_id": "BRL", "collector_id": 999,
                      "external_reference": pedido3})
    assert _webhook(eu, "903").status_code == 422


def test_pagamento_sem_collector_id_fica_desligado(cliente, monkeypatch):
    monkeypatch.setenv("MERCADO_PAGO_ACCESS_TOKEN", "token")
    monkeypatch.setenv("MERCADO_PAGO_WEBHOOK_SECRET", "segredo")
    monkeypatch.setenv("CARTAS_POCKET_BASE_URL", "https://exemplo.test")
    assert pagamentos.configurado() is False


def test_checkout_redirect_so_host_mercadopago(cliente, monkeypatch):
    assert pagamentos.url_checkout_valida(
        "https://www.mercadopago.com.br/checkout/v1/redirect?pref_id=1")
    assert not pagamentos.url_checkout_valida(
        "https://mercadopago.com.br.phishing.example/checkout")
    assert not pagamentos.url_checkout_valida(
        "http://www.mercadopago.com.br/checkout")
    eu, uid = conta("eu@exemplo.com")
    _mp(monkeypatch, {})
    capturado = {}

    class Resp:
        def raise_for_status(self):
            pass

        def json(self):
            return {"init_point": "https://phishing.example/pagar"}

    def post_falso(url, **kw):
        capturado.update(kw["json"])
        return Resp()

    monkeypatch.setattr(pagamentos.httpx, "post", post_falso)
    with pytest.raises(pagamentos.PagamentoIndisponivel):
        pagamentos.criar_checkout(uid, "eu@exemplo.com", "mensal")
    # external_reference é o pedido congelado, não "uid:plano"
    assert contas.obter_pedido_premium(capturado["external_reference"])


# -- médios: troca de senha / 2FA --------------------------------------------
def test_troca_senha_invalida_reset_e_desafio_2fa(cliente):
    eu, uid = conta("eu@exemplo.com")
    token_reset = protecao.emitir_token(uid, "redefinicao")
    desafio = protecao.criar_desafio(uid)
    r = eu.post("/api/trocar-senha", headers=H, json={
        "senha_atual": "senha-forte-123", "nova_senha": "nova-senha-4567"})
    assert r.status_code == 200
    assert protecao.redefinir_senha(token_reset, "outra-senha-789") is False
    conn = contas.conectar()
    restantes = conn.execute(
        "SELECT COUNT(*) FROM desafios_2fa WHERE usuario_id = ?",
        (uid,)).fetchone()[0]
    conn.close()
    assert restantes == 0 and desafio


def _codigo(segredo_base32, desloc=0):
    segredo = base64.b32decode(segredo_base32)
    return protecao._codigo_totp(segredo, int(time.time()) // 30 + desloc)


def test_ativar_2fa_revoga_outras_sessoes(cliente):
    eu, uid = conta("eu@exemplo.com")
    outro = TestClient(main.app)
    outro.post("/api/entrar", headers=H,
               json={"email": "eu@exemplo.com", "senha": "senha-forte-123"})
    assert outro.get("/api/eu").json()["logado"] is True
    r = eu.post("/api/2fa/iniciar", headers=H,
                json={"senha": "senha-forte-123", "codigo": ""})
    assert r.status_code == 200, r.text
    r = eu.post("/api/2fa/confirmar", headers=H,
                json={"codigo": _codigo(r.json()["segredo"]), "senha": ""})
    assert r.status_code == 200, r.text
    assert eu.get("/api/eu").json()["logado"] is True
    assert outro.get("/api/eu").json()["logado"] is False


def test_2fa_teto_acumulado_de_falhas(cliente):
    _, uid = conta("eu@exemplo.com")
    dados = protecao.iniciar_2fa(uid, "eu@exemplo.com")
    protecao.confirmar_2fa(uid, _codigo(dados["segredo"]))
    for _ in range(protecao.MAX_FALHAS_2FA):
        assert protecao.verificar_2fa(uid, "000000") is False
    # mesmo o código certo (próximo passo) fica bloqueado um tempo
    assert protecao.verificar_2fa(
        uid, _codigo(dados["segredo"], desloc=1)) is False


def test_conta_so_google_2fa_exige_reautenticacao(cliente):
    uid = contas.vincular_ou_criar_social(
        "google", "g-reauth", "social@exemplo.com")
    c = TestClient(main.app)
    c.cookies.set("cp_sessao", contas.criar_sessao(uid))
    r = c.post("/api/2fa/iniciar", headers=H, json={"senha": "", "codigo": ""})
    assert r.status_code == 401
    assert r.headers.get("x-reautenticacao") == "2fa"


# -- baixos -------------------------------------------------------------------
def test_rate_limit_persistente_e_trava_conta_ip(cliente):
    assert limites.permitir("chave-teste", 2, 60) is True
    assert limites.permitir("chave-teste", 2, 60) is True
    assert limites.permitir("chave-teste", 2, 60) is False  # no banco
    for _ in range(limites.MAX_FALHAS_LOGIN):
        limites.registrar_falha_login("vitima@exemplo.com", "1.2.3.4")
    assert limites.login_bloqueado("vitima@exemplo.com", "1.2.3.4")
    assert not limites.login_bloqueado("vitima@exemplo.com", "5.6.7.8")


def test_oferta_removida_nao_responde_nem_aparece(cliente):
    dono, _ = conta("dono@exemplo.com")
    oferta = publicar(dono)
    eu, _ = conta("eu@exemplo.com")
    item_troca(eu, "sv03.5-002")
    proposta = eu.post(f"/api/trocas/{oferta['id']}/proposta", headers=H,
                       json={"oferece_carta_id": "sv03.5-002"}
                       ).json()["proposta"]
    assert dono.delete(f"/api/trocas/{oferta['id']}",
                       headers=H).status_code == 200
    r = dono.post(f"/api/trocas/propostas/{proposta['id']}/responder",
                  headers=H, json={"aceitar": True})
    assert r.status_code == 404
    minhas = dono.get("/api/trocas/minhas").json()
    assert minhas["ofertas"] == [] and minhas["propostas_recebidas"] == []
    assert eu.get("/api/trocas/minhas").json()["propostas_enviadas"] == []


def test_fichario_token_hash_e_fragmento(cliente):
    eu, uid = conta("eu@exemplo.com")
    item_troca(eu)
    r = eu.post("/api/ficharios", headers=H,
                json={"titulo": "Meu fichário", "expansao_id": "sv03.5"})
    assert r.status_code == 200, r.text
    fichario = r.json()["fichario"]
    assert fichario["url"].startswith("/fichario.html#t=")
    conn = contas.conectar()
    guardado = conn.execute("SELECT token FROM ficharios").fetchone()[0]
    conn.close()
    assert guardado != fichario["token"]
    assert guardado == hashlib.sha256(
        fichario["token"].encode()).hexdigest()
    meus = eu.get("/api/ficharios/meus").json()["ficharios"]
    assert meus and "token" not in meus[0] and "url" not in meus[0]
    publico = cliente.get(f"/api/ficharios/publico/{fichario['token']}")
    assert publico.status_code == 200


def test_sacola_erro_generico_sem_oraculo(cliente):
    dono1, _ = conta("dono1@exemplo.com")
    oferta1 = publicar(dono1)
    dono2, _ = conta("dono2@exemplo.com")
    oferta2 = publicar(dono2, "sv03.5-002")
    eu, _ = conta("eu@exemplo.com")
    ofereco = [{"carta_id": "sv03.5-003", "qtd": 1}]
    respostas = [
        eu.post("/api/trocas/sacola", headers=H, json={
            "oferta_ids": [oferta1["id"], oferta2["id"]],
            "ofereco": ofereco}),                      # donos diferentes
        eu.post("/api/trocas/sacola", headers=H, json={
            "oferta_ids": [999999], "ofereco": ofereco}),  # inexistente
    ]
    minha = publicar(eu, "sv03.5-003")
    respostas.append(eu.post("/api/trocas/sacola", headers=H, json={
        "oferta_ids": [minha["id"]], "ofereco": ofereco}))  # própria
    assert len({(r.status_code, r.json()["detail"])
                for r in respostas}) == 1


def test_historico_gratis_altas_so_30_dias(cliente):
    extras.registrar_snapshot({"sv03.5-001": (10.0, "teste")},
                              dia="2020-01-01")
    extras.registrar_snapshot({"sv03.5-001": (100.0, "teste")},
                              dia="2020-03-01")
    extras.registrar_snapshot({"sv03.5-001": (110.0, "teste")},
                              dia="2020-03-20")
    gratis = extras.historico_colecao(1, {"sv03.5-001": 1}, premium=False)
    assert gratis["altas"] and gratis["altas"][0]["desde"] >= "2020-02-19"
    premium = extras.historico_colecao(1, {"sv03.5-001": 1}, premium=True)
    assert premium["altas"][0]["desde"] == "2020-01-01"


def test_pagamento_some_na_exclusao_da_conta(cliente):
    _, uid = conta("eu@exemplo.com")
    contas.processar_pagamento("pay-1", uid, "mensal", 30, 990)
    contas.criar_pedido_premium(uid, "mensal", 990)
    contas.excluir_usuario(uid)
    conn = contas.conectar()
    for tabela in ("pagamentos_processados", "pedidos_premium"):
        n = conn.execute(f"SELECT COUNT(*) FROM {tabela}").fetchone()[0]
        assert n == 0, tabela
    conn.close()


def test_limites_gratis_valem_apos_premium_expirar(cliente):
    dono, uid = conta("dono@exemplo.com")
    contas.ativar_premium(uid, 30)
    ofertas = []
    for i in range(6):
        ofertas.append(publicar(dono, f"sv03.5-00{i % 3 + 1}"))
    assert len(cliente.get("/api/trocas").json()["ofertas"]) == 6
    assert cliente.get("/api/trocas").json()["ofertas"][0][
        "dono_premium"] is True  # selo Premium existe
    conn = contas.conectar()
    conn.execute("UPDATE usuarios SET premium_ate = ? WHERE id = ?",
                 (int(time.time()) - 10, uid))
    conn.commit(); conn.close()
    visiveis = cliente.get("/api/trocas").json()["ofertas"]
    assert len(visiveis) == 5
    assert visiveis[0]["dono_premium"] is False
    eu, _ = conta("eu@exemplo.com")
    item_troca(eu, "sv03.5-002")
    antiga = min(ofertas, key=lambda o: o["id"])
    r = eu.post(f"/api/trocas/{antiga['id']}/proposta", headers=H,
                json={"oferece_carta_id": "sv03.5-002"})
    assert r.status_code == 404  # excesso fora do circuito


def test_estaticos_allowlist(cliente):
    assert cliente.get("/js/comum.js").status_code == 200
    assert cliente.get("/css/style.css").status_code == 200
    assert cliente.get("/img/logo.svg").status_code == 200
    assert cliente.get("/js/segredo.txt").status_code == 404
    assert cliente.get("/backend/main.py").status_code == 404
    assert cliente.get("/css/../backend/main.py").status_code == 404
    assert cliente.get("/js/nao-existe.js").status_code == 404


def test_frontend_escape_e_preview_curto():
    trocas_js = open("frontend/js/trocas.js").read()
    assert "escapar(oferta.qtd)" in trocas_js
    tema_js = open("frontend/js/tema.js").read()
    assert "60000" in tema_js  # preview expira em 60s
    planos_js = open("frontend/js/planos.js").read()
    assert "mercadopago" in planos_js  # redirect validado no front também


def test_fichario_e_favorito_apos_expirar(cliente):
    eu, uid = conta("eu@exemplo.com")
    contas.ativar_premium(uid, 30)
    item_troca(eu)
    tokens = []
    for titulo in ("Um", "Dois"):
        r = eu.post("/api/ficharios", headers=H, json={
            "titulo": titulo, "expansao_id": "sv03.5"})
        tokens.append(r.json()["fichario"]["token"])
    eu.put("/api/favorito", headers=H, json={
        "nome": "Pikachu",
        "imagem": "https://assets.tcgdex.net/en/base/basep/1/high.webp"})
    assert eu.get("/api/eu").json()["favorito"]["nome"] == "Pikachu"
    conn = contas.conectar()
    conn.execute("UPDATE usuarios SET premium_ate = ? WHERE id = ?",
                 (int(time.time()) - 10, uid))
    conn.commit(); conn.close()
    # grátis = 1 fichário público (o mais recente); favorito some
    assert cliente.get(
        f"/api/ficharios/publico/{tokens[0]}").status_code == 404
    assert cliente.get(
        f"/api/ficharios/publico/{tokens[1]}").status_code == 200
    assert eu.get("/api/eu").json()["favorito"] is None
