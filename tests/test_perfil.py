"""Perfil, pontuação de raridade (não é dinheiro) e busca p/ adicionar."""
import pytest
from fastapi.testclient import TestClient

import backend.contas as contas
import backend.main as main

H = {"X-Cartas-Pocket": "1"}

EXPANSOES = [{"id": "A1", "nome": "Dominação Genética", "total_cartas": 4}]
CARTAS = [
    {"id": "A1-001", "numero": "001", "nome": "Bulbasaur",
     "raridade": "One Diamond", "pacotes": [], "imagem": None,
     "imagem_pequena": None, "imagem_original": False},
    {"id": "A1-002", "numero": "002", "nome": "Ivysaur",
     "raridade": "Two Diamond", "pacotes": [], "imagem": None,
     "imagem_pequena": None, "imagem_original": False},
    {"id": "A1-286", "numero": "286", "nome": "Mewtwo ex",
     "raridade": "Crown", "pacotes": [], "imagem": None,
     "imagem_pequena": None, "imagem_original": False},
    {"id": "A1-250", "numero": "250", "nome": "Charizard ex",
     "raridade": "Three Star", "pacotes": [], "imagem": None,
     "imagem_pequena": None, "imagem_original": False},
]


@pytest.fixture()
def cliente(tmp_path, monkeypatch):
    monkeypatch.setenv("CARTAS_POCKET_DB", str(tmp_path / "teste.db"))
    monkeypatch.setattr(main.cliente, "expansoes", lambda: (EXPANSOES, False))
    monkeypatch.setattr(main.cliente, "expansao", lambda set_id: (
        {"id": "A1", "nome": "Dominação Genética", "total_cartas": 4,
         "pacotes": [], "cartas": CARTAS}, False))
    return TestClient(main.app)


def cadastrar(cliente):
    r = cliente.post("/api/cadastrar", headers=H,
                     json={"email": "miguel@exemplo.com",
                           "senha": "senha-forte-123"})
    cliente.post("/api/entrar", headers=H,
                 json={"email": "miguel@exemplo.com",
                       "senha": "senha-forte-123"})
    return r


def test_paginas_perfil_e_adicionar(cliente):
    perfil = cliente.get("/perfil.html")
    assert perfil.status_code == 200 and "pontos de raridade" in perfil.text
    adicionar = cliente.get("/adicionar.html")
    assert adicionar.status_code == 200 and "Adicionar cartas" in adicionar.text
    assert 'capture="environment"' in adicionar.text


def test_pontuacao_deslogado_basico_sem_detalhe(cliente):
    r = cliente.post("/api/colecao/pontuacao", headers=H, json={"itens": {
        "A1-001": {"qtd": 3, "wish": False},
        "A1-286": {"qtd": 1, "wish": True},
        "lixo": {"qtd": 9, "wish": False},
    }})
    assert r.status_code == 200
    d = r.json()
    assert d["pontos"] == 3 * 10 + 1000
    assert d["pontos_unicas"] == 10 + 1000
    assert d["unicas"] == 2 and d["copias"] == 4 and d["wishlist"] == 1
    assert d["pct_completude"] == 50.0
    assert d["pesos"]["Crown"] == 1000 and d["pesos"]["One Diamond"] == 10
    assert "não é dinheiro" in d["aviso"]
    assert d["mais_raras_que_tenho"][0]["id"] == "A1-286"
    assert "detalhe_premium" not in d


def test_pontuacao_premium_tem_detalhe_e_faltantes(cliente):
    cadastrar(cliente)
    cliente.put("/api/colecao/A1-001", json={"qtd": 2}, headers=H)
    gratis = cliente.post("/api/colecao/pontuacao", headers=H,
                          json={"itens": {}}).json()
    assert gratis["pontos"] == 20 and "detalhe_premium" not in gratis
    uid = contas.autenticar("miguel@exemplo.com", "senha-forte-123")
    contas.ativar_premium(uid, 30)
    d = cliente.post("/api/colecao/pontuacao", headers=H,
                     json={"itens": {}}).json()
    detalhe = d["detalhe_premium"]
    assert detalhe["por_raridade"]["One Diamond"]["pontos"] == 20
    assert detalhe["por_expansao"]["Dominação Genética"]["copias"] == 2
    assert detalhe["pontos_repetidas"] == 10
    assert detalhe["faltantes_mais_raras"][0]["id"] == "A1-286"


def test_buscar_por_nome_codigo_e_numero(cliente):
    assert [c["id"] for c in cliente.get(
        "/api/buscar", params={"q": "mewtwo"}).json()["resultados"]] == ["A1-286"]
    assert cliente.get("/api/buscar", params={"q": "A1-001"}).json(
    )["resultados"][0]["nome"] == "Bulbasaur"
    assert cliente.get("/api/buscar", params={"q": "250"}).json(
    )["resultados"][0]["pontos"] == 600
    assert cliente.get("/api/buscar", params={"q": "x"}).json(
    )["resultados"] == []
