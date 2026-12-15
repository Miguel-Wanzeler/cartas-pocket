"""Proteção de conta: tokens de e-mail, 2FA TOTP, sessões, contato
público e máscara de log (auditoria 15/12/2026, decisão JWT em
docs/seguranca-jwt-e-contas.md)."""
import base64
import time

import pytest
from fastapi.testclient import TestClient

import backend.contas as contas
import backend.correio as correio
import backend.logseguro as logseguro
import backend.main as main
import backend.protecao_conta as protecao

H = {"X-Cartas-Pocket": "1"}
SEGREDO = "segredo-de-teste-com-mais-de-32-caracteres!!"


@pytest.fixture()
def cliente(tmp_path, monkeypatch):
    monkeypatch.setenv("CARTAS_POCKET_DB", str(tmp_path / "teste.db"))
    monkeypatch.setenv("CARTAS_POCKET_SECRET", SEGREDO)
    for chave in ("RESEND_API_KEY", "EMAIL_SMTP_HOST", "EMAIL_REMETENTE",
                  "CARTAS_POCKET_BASE_URL", "MERCADO_PAGO_ACCESS_TOKEN",
                  "MERCADO_PAGO_WEBHOOK_SECRET"):
        monkeypatch.delenv(chave, raising=False)
    protecao.preparar()
    return TestClient(main.app)


def cadastrar(cliente, email="miguel@exemplo.com", senha="senha-forte-123"):
    r = cliente.post("/api/cadastrar", headers=H,
                     json={"email": email, "senha": senha})
    if r.status_code == 200:
        cliente.post("/api/entrar", headers=H,
                     json={"email": email, "senha": senha})
    return r


def codigo_atual(segredo_base32):
    segredo = base64.b32decode(segredo_base32)
    return protecao._codigo_totp(segredo, int(time.time()) // 30)


# -- tokens de e-mail -------------------------------------------------------
def test_token_confirmacao_uso_unico_e_hash_no_banco(cliente):
    cadastrar(cliente)
    uid = contas.autenticar("miguel@exemplo.com", "senha-forte-123")
    assert protecao.email_verificado(uid) is False
    token = protecao.emitir_token(uid, "confirmacao")
    conn = contas.conectar()
    hashes = [r[0] for r in conn.execute(
        "SELECT token_hash FROM tokens_email")]
    conn.close()
    assert token not in hashes  # só o SHA-256 fica guardado
    assert protecao.confirmar_email(token) is True
    assert protecao.email_verificado(uid) is True
    assert protecao.confirmar_email(token) is False  # uso único


def test_redefinir_senha_revoga_sessoes(cliente):
    cadastrar(cliente)
    token_sessao = cliente.cookies.get("cp_sessao")
    uid = contas.autenticar("miguel@exemplo.com", "senha-forte-123")
    token = protecao.emitir_token(uid, "redefinicao")
    assert protecao.redefinir_senha(token, "nova-senha-4567") is True
    assert contas.usuario_da_sessao(token_sessao) is None
    assert contas.autenticar("miguel@exemplo.com", "senha-forte-123") is None
    assert contas.autenticar("miguel@exemplo.com", "nova-senha-4567") == uid
    assert protecao.redefinir_senha(token, "outra-senha-789") is False


def test_token_cooldown_e_expiracao(cliente, monkeypatch):
    cadastrar(cliente)
    uid = contas.autenticar("miguel@exemplo.com", "senha-forte-123")
    protecao.emitir_token(uid, "redefinicao")
    with pytest.raises(protecao.ProtecaoInvalida):
        protecao.emitir_token(uid, "redefinicao")
    conn = contas.conectar()
    conn.execute("UPDATE tokens_email SET criado_em = criado_em - 120, "
                 "expira_em = expira_em - 7200")
    conn.commit()
    conn.close()
    token = protecao.emitir_token(uid, "redefinicao")  # novo invalida velho
    conn = contas.conectar()
    conn.execute("UPDATE tokens_email SET expira_em = ? WHERE usado_em "
                 "IS NULL", (int(time.time()) - 1,))
    conn.commit()
    conn.close()
    assert protecao.redefinir_senha(token, "nova-senha-4567") is False


# -- 2FA ----------------------------------------------------------------------
def test_2fa_fluxo_completo_e_anti_replay(cliente):
    cadastrar(cliente)
    uid = contas.autenticar("miguel@exemplo.com", "senha-forte-123")
    dados = protecao.iniciar_2fa(uid, "miguel@exemplo.com")
    assert protecao.tem_2fa(uid) is False  # pendente não bloqueia login
    with pytest.raises(protecao.ProtecaoInvalida):
        protecao.confirmar_2fa(uid, "000000")
    codigos = protecao.confirmar_2fa(uid, codigo_atual(dados["segredo"]))
    assert len(codigos) == 10 and protecao.tem_2fa(uid) is True
    # Mesmo código TOTP de novo: anti-replay barra.
    assert protecao.verificar_2fa(
        uid, codigo_atual(dados["segredo"])) is False
    # Código de recuperação: uma vez só.
    assert protecao.verificar_2fa(uid, codigos[0]) is True
    assert protecao.verificar_2fa(uid, codigos[0]) is False
    protecao.desativar_2fa(uid)
    assert protecao.tem_2fa(uid) is False


def test_2fa_sem_segredo_do_servidor_nao_liga(cliente, monkeypatch):
    cadastrar(cliente)
    uid = contas.autenticar("miguel@exemplo.com", "senha-forte-123")
    monkeypatch.delenv("CARTAS_POCKET_SECRET")
    with pytest.raises(protecao.ProtecaoIndisponivel):
        protecao.iniciar_2fa(uid, "miguel@exemplo.com")


def test_desafio_2fa_limita_tentativas(cliente):
    cadastrar(cliente)
    uid = contas.autenticar("miguel@exemplo.com", "senha-forte-123")
    dados = protecao.iniciar_2fa(uid, "miguel@exemplo.com")
    protecao.confirmar_2fa(uid, codigo_atual(dados["segredo"]))
    desafio = protecao.criar_desafio(uid)
    for _ in range(protecao.MAX_TENTATIVAS_DESAFIO):
        assert protecao.responder_desafio(desafio, "000000") is None
    # Desafio morto: nem o código certo entra mais.
    proximo = protecao._codigo_totp(
        base64.b32decode(dados["segredo"]), int(time.time()) // 30 + 1)
    assert protecao.responder_desafio(desafio, proximo) is None


# -- sessões / contato / log / senha -------------------------------------------
def test_listar_e_revogar_sessoes(cliente):
    cadastrar(cliente)
    uid = contas.autenticar("miguel@exemplo.com", "senha-forte-123")
    outra = contas.criar_sessao(uid, agente="Teste/1.0")
    sessoes = protecao.listar_sessoes(uid, cliente.cookies.get("cp_sessao"))
    assert len(sessoes) == 2
    assert sum(1 for s in sessoes if s["atual"]) == 1
    alvo = [s for s in sessoes if not s["atual"]][0]
    assert alvo["agente"] == "Teste/1.0"
    assert protecao.revogar_sessao(uid, alvo["id"]) is True
    assert contas.usuario_da_sessao(outra) is None
    # Revogar sessão de outra conta não funciona.
    assert protecao.revogar_sessao(99999, sessoes[0]["id"]) is False


def test_contato_em_texto_publico():
    assert protecao.contem_contato("me chama no 11 98765-4321")
    assert protecao.contem_contato("email: alguem@exemplo.com")
    assert protecao.contem_contato("+55 21 97654 3210")
    assert not protecao.contem_contato("procuro Charizard ex da 151")
    assert not protecao.contem_contato("carta 123/456, pago diferença")


def test_mascara_log():
    linha = 'GET /api/auth/google/callback?code=abc123&state=xyz HTTP/1.1'
    limpa = logseguro.mascarar(linha)
    assert "abc123" not in limpa and "xyz" not in limpa
    assert "code=***" in limpa
    assert "t=***" in logseguro.mascarar("GET /fichario.html?t=segredo1")
    assert "segredo1" not in logseguro.mascarar(
        "GET /api/ficharios/publico/segredo1 HTTP/1.1")


def test_senha_forte():
    assert protecao.senha_forte("senha-forte-123", "miguel@exemplo.com")
    assert not protecao.senha_forte("curta123", "miguel@exemplo.com")
    assert not protecao.senha_forte("pokemon123", "miguel@exemplo.com")
    assert not protecao.senha_forte("miguelzinho", "miguelzinho@exemplo.com")


def test_correio_sem_configuracao_nao_envia(cliente):
    assert correio.configurado() is False
    with pytest.raises(correio.CorreioIndisponivel):
        correio.enviar("a@exemplo.com", "oi", "texto")
    assert correio.link_token("redefinir", "abc") is None


# -- endpoints ------------------------------------------------------------------
def test_login_com_2fa_exige_codigo(cliente):
    cadastrar(cliente)
    uid = contas.autenticar("miguel@exemplo.com", "senha-forte-123")
    dados = protecao.iniciar_2fa(uid, "miguel@exemplo.com")
    protecao.confirmar_2fa(uid, codigo_atual(dados["segredo"]))
    cliente.post("/api/sair", headers=H, json={})
    r = cliente.post("/api/entrar", headers=H, json={
        "email": "miguel@exemplo.com", "senha": "senha-forte-123"})
    assert r.status_code == 200 and r.json()["precisa_2fa"] is True
    assert cliente.get("/api/eu").json()["logado"] is False  # sem sessão ainda
    assert cliente.post("/api/entrar/2fa", headers=H,
                        json={"codigo": "000000"}).status_code == 401
    proximo = protecao._codigo_totp(
        base64.b32decode(dados["segredo"]), int(time.time()) // 30 + 1)
    r = cliente.post("/api/entrar/2fa", headers=H, json={"codigo": proximo})
    assert r.status_code == 200
    assert cliente.get("/api/eu").json()["logado"] is True


def test_esqueci_senha_generico_sem_provedor(cliente):
    cadastrar(cliente)
    for email in ("miguel@exemplo.com", "ninguem@exemplo.com"):
        r = cliente.post("/api/esqueci-senha", headers=H,
                         json={"email": email})
        assert r.status_code == 200
        assert "nenhum link foi enviado" in r.json()["detail"]
    assert cliente.get("/api/conta/status").json() == {
        "email_configurado": False, "email_provedor": None}


def test_fluxo_redefinir_e_confirmar_via_endpoint(cliente, monkeypatch):
    cadastrar(cliente)
    uid = contas.autenticar("miguel@exemplo.com", "senha-forte-123")
    token = protecao.emitir_token(uid, "confirmacao")
    assert cliente.post("/api/confirmar-email", headers=H,
                        json={"token": token}).status_code == 200
    assert cliente.get("/api/eu").json()["email_verificado"] is True
    conn = contas.conectar()
    conn.execute("UPDATE tokens_email SET criado_em = criado_em - 120")
    conn.commit(); conn.close()
    token = protecao.emitir_token(uid, "redefinicao")
    r = cliente.post("/api/redefinir-senha", headers=H, json={
        "token": token, "nova_senha": "curta"})
    assert r.status_code == 422  # política nova, token não queimado
    r = cliente.post("/api/redefinir-senha", headers=H, json={
        "token": token, "nova_senha": "nova-senha-4567"})
    assert r.status_code == 200
    assert cliente.get("/api/eu").json()["logado"] is False  # revogou


def test_seguranca_sessoes_e_exportacao(cliente):
    cadastrar(cliente)
    outra = TestClient(main.app)
    outra.post("/api/entrar", headers=H, json={
        "email": "miguel@exemplo.com", "senha": "senha-forte-123"})
    dados = cliente.get("/api/conta/seguranca").json()
    assert dados["tem_2fa"] is False and len(dados["sessoes"]) == 2
    alvo = [s for s in dados["sessoes"] if not s["atual"]][0]
    assert cliente.delete(f"/api/sessoes/{alvo['id']}",
                          headers=H).status_code == 200
    assert outra.get("/api/eu").json()["logado"] is False
    exportado = cliente.get("/api/conta/exportar.json").json()
    assert exportado["email"] == "miguel@exemplo.com"
    assert "colecao_fisica" in exportado and "trocas" in exportado


def test_oferta_publica_sem_contato(cliente):
    cadastrar(cliente)
    protecao.marcar_email_verificado(
        contas.autenticar("miguel@exemplo.com", "senha-forte-123"))
    cliente.put("/api/fisicas/colecao", headers=H, json={
        "carta_id": "sv03-125", "condicao": "NM", "idioma": "pt",
        "qtd": 2, "qtd_troca": 1, "wish": False})
    r = cliente.post("/api/trocas", headers=H, json={
        "carta_id": "sv03-125", "qtd": 1, "condicao": "NM",
        "idioma": "pt", "procura_texto": "me chama 11 98765-4321"})
    assert r.status_code == 422
    r = cliente.post("/api/trocas", headers=H, json={
        "carta_id": "sv03-125", "qtd": 1, "condicao": "NM",
        "idioma": "pt", "procura_texto": "procuro Charizard ex"})
    assert r.status_code == 200
    ofertas = cliente.get("/api/trocas").json()["ofertas"]
    assert ofertas and "miguel@exemplo.com" not in str(ofertas)


def test_origin_estranha_barrada(cliente):
    r = cliente.post("/api/entrar", headers={
        **H, "Origin": "https://site-malicioso.example"},
        json={"email": "a@exemplo.com", "senha": "senha-forte-123"})
    assert r.status_code == 403


def test_cidade_sem_contato(cliente):
    cadastrar(cliente)
    r = cliente.put("/api/perfil/local", headers=H,
                    json={"cidade": "11 98765-4321", "uf": "SP"})
    assert r.status_code == 422
    r = cliente.put("/api/perfil/local", headers=H,
                    json={"cidade": "São Paulo", "uf": "SP"})
    assert r.status_code == 200
