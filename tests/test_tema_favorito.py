"""Tema Pokébola + Pokémon favorito Premium."""
import pytest
from fastapi.testclient import TestClient
import backend.main as main
from backend import contas

@pytest.fixture()
def cliente(tmp_path, monkeypatch):
    monkeypatch.setenv("CARTAS_POCKET_DB", str(tmp_path / "teste.db"))
    main._hits.clear()
    return TestClient(main.app)

H = {"X-Cartas-Pocket": "1"}

def _cliente(c, email, premium=False):
    r = c.post("/api/cadastrar", json={"email": email, "senha": "senha-forte-123"}, headers=H)
    assert r.status_code in (200, 201), r.text
    if premium:
        # concede premium direto no banco de teste
        import sqlite3, time, os
        conn = contas.conectar()
        conn.execute("UPDATE usuarios SET premium_ate=? WHERE email=?",
                     (int(time.time()) + 86400, email)); conn.commit(); conn.close()
    return c

def test_favorito_exige_premium(cliente):
    c = _cliente(cliente, "fav-gratis@teste.dev")
    r = c.put("/api/favorito", json={"nome": "Pikachu",
        "imagem": "https://assets.tcgdex.net/en/base/basep/1/high.webp"}, headers=H)
    assert r.status_code == 403

def test_favorito_premium_salva_e_aparece_no_eu(cliente):
    c = _cliente(cliente, "fav-premium@teste.dev", premium=True)
    r = c.put("/api/favorito", json={"nome": "Charizard",
        "imagem": "https://assets.tcgdex.net/en/base/base1/4/high.webp"}, headers=H)
    assert r.status_code == 200, r.text
    eu = c.get("/api/eu").json()
    assert eu["favorito"]["nome"] == "Charizard"

def test_favorito_rejeita_imagem_fora_da_tcgdex(cliente):
    c = _cliente(cliente, "fav-xss@teste.dev", premium=True)
    r = c.put("/api/favorito", json={"nome": "X",
        "imagem": "https://evil.example/x.png"}, headers=H)
    assert r.status_code == 422

def test_tema_pokebola_no_css_e_planos():
    css = open("frontend/css/style.css").read()
    assert 'data-tema="pokebola"' in css
    assert "assets.tcgdex.net" in css  # Pokémon de fundo
    planos = open("frontend/js/planos.js").read()
    assert "tema-pokebola" in planos
    comum = open("frontend/js/comum.js").read()
    assert '"tema"' in comum and "desenharFavorito" in comum

def test_tema_energia_no_css_e_planos():
    # Energia morava só numa branch: ?tema=energia caía no verde padrão
    css = open("frontend/css/style.css").read()
    assert 'data-tema="energia"' in css
    assert css.count("assets.tcgdex.net") >= 6  # artes nos dois temas
    planos = open("frontend/js/planos.js").read()
    assert "tema-energia" in planos
    # header Pokébola legível: nada de "Pocket" preto sobre vermelho
    assert 'header .logo span{color:#17181c}' not in css
