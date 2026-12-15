"""Contas, coleção na nuvem e segurança."""
import pytest
from fastapi.testclient import TestClient

import backend.main as main

H = {"X-Cartas-Pocket": "1"}


@pytest.fixture()
def cliente(tmp_path, monkeypatch):
    monkeypatch.setenv("CARTAS_POCKET_DB", str(tmp_path / "teste.db"))
    return TestClient(main.app)


def cadastrar(cliente, email="miguel@exemplo.com", senha="senha-forte-123"):
    r = cliente.post("/api/cadastrar", json={"email": email, "senha": senha}, headers=H)
    if r.status_code == 200:  # cadastro não loga: entra em seguida
        cliente.post("/api/entrar", json={"email": email, "senha": senha},
                     headers=H)
    return r


def test_cadastro_login_logout(cliente):
    r = cadastrar(cliente)
    assert r.status_code == 200
    assert "set-cookie" not in r.headers  # cadastro não cria sessão
    eu = cliente.get("/api/eu").json()  # helper já entrou em seguida
    assert eu["logado"] is True and eu["email"] == "miguel@exemplo.com"
    assert eu["tem_senha"] is True and eu["premium"] is False
    assert cliente.post("/api/sair", json={}, headers=H).status_code == 200
    assert cliente.get("/api/eu").json()["logado"] is False
    r = cliente.post("/api/entrar", json={"email": "miguel@exemplo.com",
                                          "senha": "senha-forte-123"}, headers=H)
    assert r.status_code == 200


def test_senha_errada_e_email_inexistente_mesma_mensagem(cliente):
    cadastrar(cliente)
    cliente.post("/api/sair", json={}, headers=H)
    errada = cliente.post("/api/entrar", json={"email": "miguel@exemplo.com",
                                               "senha": "outra-senha-123"}, headers=H)
    inexistente = cliente.post("/api/entrar", json={"email": "ninguem@exemplo.com",
                                                    "senha": "outra-senha-123"}, headers=H)
    assert errada.status_code == inexistente.status_code == 401
    assert errada.json() == inexistente.json()


def test_validacao_e_duplicado(cliente):
    assert cliente.post("/api/cadastrar", json={"email": "sem-arroba",
                                                "senha": "senha-forte-123"},
                        headers=H).status_code == 422
    assert cliente.post("/api/cadastrar", json={"email": "a@b.com", "senha": "curta"},
                        headers=H).status_code == 422
    assert cadastrar(cliente).status_code == 200
    # duplicado: mesma resposta genérica, sem enumerar e-mail
    r = cliente.post("/api/cadastrar", headers=H, json={
        "email": "miguel@exemplo.com", "senha": "outra-senha-123"})
    assert r.status_code == 200 and "já tem conta" not in r.json()["detail"]


def test_colecao_isolada_por_usuario(cliente):
    cadastrar(cliente, "um@exemplo.com")
    cliente.put("/api/colecao/A1-001", json={"qtd": 3, "wish": True}, headers=H)
    cliente.post("/api/sair", json={}, headers=H)
    cadastrar(cliente, "dois@exemplo.com")
    assert cliente.get("/api/colecao").json()["itens"] == {}
    cliente.post("/api/sair", json={}, headers=H)
    cliente.post("/api/entrar", json={"email": "um@exemplo.com",
                                      "senha": "senha-forte-123"}, headers=H)
    assert cliente.get("/api/colecao").json()["itens"] == {
        "A1-001": {"qtd": 3, "wish": True}}


def test_colecao_exige_login_e_valida(cliente):
    assert cliente.get("/api/colecao").status_code == 401
    cadastrar(cliente)
    assert cliente.put("/api/colecao/id ruim!", json={"qtd": 1},
                       headers=H).status_code == 422
    assert cliente.put("/api/colecao/A1-001", json={"qtd": 10000},
                       headers=H).status_code == 422
    # mutação sem header próprio = CSRF barrado
    assert cliente.put("/api/colecao/A1-001", json={"qtd": 1}).status_code == 403


def test_migracao_local_para_nuvem_sem_perder(cliente):
    cadastrar(cliente)
    cliente.put("/api/colecao/A1-001", json={"qtd": 1, "wish": False}, headers=H)
    r = cliente.post("/api/colecao/mesclar", headers=H, json={"itens": {
        "A1-001": {"qtd": 5, "wish": True},    # maior qtd vence, wish OU
        "A1-002": {"qtd": 2, "wish": False},
        "id ruim": {"qtd": 9, "wish": True},    # inválido é ignorado
    }})
    assert r.json()["itens"] == {
        "A1-001": {"qtd": 5, "wish": True},
        "A1-002": {"qtd": 2, "wish": False},
    }


def test_rate_limit_login(cliente):
    for _ in range(10):
        cliente.post("/api/entrar", json={"email": "x@exemplo.com",
                                          "senha": "senha-errada-123"}, headers=H)
    r = cliente.post("/api/entrar", json={"email": "x@exemplo.com",
                                          "senha": "senha-errada-123"}, headers=H)
    assert r.status_code == 429


def test_headers_seguranca(cliente):
    r = cliente.get("/")
    assert "frame-ancestors 'none'" in r.headers["content-security-policy"]
    assert r.headers["strict-transport-security"].startswith("max-age=")
    assert r.headers["cross-origin-opener-policy"] == "same-origin"
    assert r.headers["cross-origin-resource-policy"] == "same-origin"
    assert r.headers["x-content-type-options"] == "nosniff"
    assert cliente.get("/api/saude").headers["cache-control"] == "no-store"


def test_excluir_conta_apaga_tudo(cliente):
    cadastrar(cliente)
    cliente.put("/api/colecao/A1-001", json={"qtd": 2}, headers=H)
    assert cliente.post("/api/excluir-conta", headers=H,
                        json={"email": "", "senha": "errada-12345"}).status_code == 401
    assert cliente.post("/api/excluir-conta", headers=H,
                        json={"email": "", "senha": "senha-forte-123"}).status_code == 200
    assert cliente.get("/api/eu").json()["logado"] is False
    # e-mail liberado para cadastro novo, coleção vazia
    assert cadastrar(cliente).status_code == 200
    assert cliente.get("/api/colecao").json()["itens"] == {}


def test_paginas_conta_e_legais(cliente):
    for rota in ("/entrar.html", "/privacidade.html", "/termos.html",
                 "/.well-known/security.txt"):
        assert cliente.get(rota).status_code == 200, rota
