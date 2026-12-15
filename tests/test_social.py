"""Login com Google (provedor mockado): state, token, vínculo, conta nova."""
import json

import pytest
from fastapi.testclient import TestClient

import backend.main as main
import backend.social as social

H = {"X-Cartas-Pocket": "1"}
ENV = {
    "GOOGLE_CLIENT_ID": "cliente-teste.apps.googleusercontent.com",
    "GOOGLE_CLIENT_SECRET": "segredo-teste",
    "GOOGLE_REDIRECT_URI": "https://exemplo.test/api/auth/google/callback",
}


@pytest.fixture()
def cliente(tmp_path, monkeypatch):
    monkeypatch.setenv("CARTAS_POCKET_DB", str(tmp_path / "teste.db"))
    for chave in ENV:
        monkeypatch.delenv(chave, raising=False)
    monkeypatch.delenv("CARTAS_POCKET_BASE_URL", raising=False)
    return TestClient(main.app, follow_redirects=False)


@pytest.fixture()
def google(cliente, monkeypatch):
    for chave, valor in ENV.items():
        monkeypatch.setenv(chave, valor)
    return cliente


def mock_provedor(monkeypatch, claims):
    monkeypatch.setattr(social, "trocar_codigo", lambda code, verifier: "id-token")
    monkeypatch.setattr(social, "validar_id_token",
                        lambda token, nonce: claims)


def iniciar_e_callback(cliente, reauth=""):
    r = cliente.get("/api/auth/google",
                    params={"reauth": reauth} if reauth else None)
    assert r.status_code == 302
    assert r.headers["location"].startswith("https://accounts.google.com/")
    assert "code_challenge_method=S256" in r.headers["location"]
    import base64
    # cookie OAuth assinado: payload.assinatura
    guardado = json.loads(base64.urlsafe_b64decode(
        cliente.cookies.get("cp_oauth").rsplit(".", 1)[0]))
    return cliente.get("/api/auth/google/callback",
                       params={"code": "codigo", "state": guardado["state"]})


def test_sem_credenciais_botao_desabilitado(cliente):
    assert cliente.get("/api/auth/google/status").json() == {"google": False}
    r = cliente.get("/api/auth/google")
    assert r.status_code == 302
    assert "social=indisponivel" in r.headers["location"]
    pagina = cliente.get("/entrar.html").text
    assert 'id="btn-google"' in pagina and "disabled" in pagina
    assert "Continuar com Google" in pagina
    assert "Apple" not in pagina


def test_conta_nova_social(google, monkeypatch):
    mock_provedor(monkeypatch, {"sub": "g-1", "email": "novo@exemplo.com",
                                "email_verified": True})
    r = iniciar_e_callback(google)
    assert r.status_code == 302 and r.headers["location"] == "/colecao.html"
    assert "HttpOnly" in r.headers["set-cookie"]
    eu = google.get("/api/eu").json()
    assert eu["logado"] is True and eu["email"] == "novo@exemplo.com"
    assert eu["tem_senha"] is False and eu["premium"] is False
    # segundo login social cai na mesma conta
    google.post("/api/sair", json={}, headers=H)
    assert iniciar_e_callback(google).status_code == 302
    assert google.get("/api/eu").json()["email"] == "novo@exemplo.com"


def test_vinculo_por_email_mesma_conta_e_colecao(google, monkeypatch):
    google.post("/api/cadastrar", headers=H,
                json={"email": "miguel@exemplo.com", "senha": "senha-forte-123"})
    google.post("/api/entrar", headers=H,
                json={"email": "miguel@exemplo.com", "senha": "senha-forte-123"})
    google.put("/api/colecao/A1-001", json={"qtd": 2}, headers=H)
    google.post("/api/sair", json={}, headers=H)
    mock_provedor(monkeypatch, {"sub": "g-2", "email": "miguel@exemplo.com",
                                "email_verified": True})
    assert iniciar_e_callback(google).status_code == 302
    eu = google.get("/api/eu").json()
    # anti pré-sequestro: vincular social invalida a senha manual antiga
    assert eu["email"] == "miguel@exemplo.com" and eu["tem_senha"] is False
    assert google.get("/api/colecao").json()["itens"] == {
        "A1-001": {"qtd": 2, "wish": False}}


def test_state_invalido_recusa(google, monkeypatch):
    mock_provedor(monkeypatch, {"sub": "g-3", "email": "x@exemplo.com",
                                "email_verified": True})
    google.get("/api/auth/google")
    r = google.get("/api/auth/google/callback",
                   params={"code": "codigo", "state": "state-errado"})
    assert "erro=social" in r.headers["location"]
    assert google.get("/api/eu").json()["logado"] is False


def test_token_invalido_recusa(google, monkeypatch):
    monkeypatch.setattr(social, "trocar_codigo", lambda code, verifier: "ruim")

    def invalido(token, nonce):
        raise social.SocialInvalido
    monkeypatch.setattr(social, "validar_id_token", invalido)
    r = iniciar_e_callback(google)
    assert "erro=social" in r.headers["location"]
    assert google.get("/api/eu").json()["logado"] is False


def test_email_nao_verificado_recusa(google, monkeypatch):
    mock_provedor(monkeypatch, {"sub": "g-4", "email": "x@exemplo.com",
                                "email_verified": False})
    r = iniciar_e_callback(google)
    assert "erro=social" in r.headers["location"]
    assert google.get("/api/eu").json()["logado"] is False


def test_excluir_conta_social_apaga_vinculo(google, monkeypatch):
    mock_provedor(monkeypatch, {"sub": "g-5", "email": "social@exemplo.com",
                                "email_verified": True})
    iniciar_e_callback(google)
    google.put("/api/colecao/A1-001", json={"qtd": 1}, headers=H)
    # sessão roubada + e-mail digitado NÃO apaga: exige reauth Google
    r = google.post("/api/excluir-conta", headers=H,
                    json={"email": "social@exemplo.com", "senha": ""})
    assert r.status_code == 401
    assert r.headers.get("x-reautenticacao") == "excluir-conta"
    import time as _time
    mock_provedor(monkeypatch, {
        "sub": "g-5", "email": "social@exemplo.com",
        "email_verified": True, "auth_time": int(_time.time())})
    r = iniciar_e_callback(google, reauth="excluir-conta")
    assert r.status_code == 302
    assert "reautenticado=excluir-conta" in r.headers["location"]
    r = google.post("/api/excluir-conta", headers=H,
                    json={"email": "social@exemplo.com", "senha": ""})
    assert r.status_code == 200
    assert google.get("/api/eu").json()["logado"] is False
    # login social de novo cria conta nova e vazia (vínculo apagado)
    iniciar_e_callback(google)
    assert google.get("/api/colecao").json()["itens"] == {}
