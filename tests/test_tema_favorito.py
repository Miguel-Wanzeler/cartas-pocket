"""Tema Pokébola + Pokémon favorito Premium."""
import pytest
from fastapi.testclient import TestClient
import backend.main as main
from backend import contas

@pytest.fixture()
def cliente(tmp_path, monkeypatch):
    monkeypatch.setenv("CARTAS_POCKET_DB", str(tmp_path / "teste.db"))
    return TestClient(main.app)

H = {"X-Cartas-Pocket": "1"}

def _cliente(c, email, premium=False):
    r = c.post("/api/cadastrar", json={"email": email, "senha": "senha-forte-123"}, headers=H)
    assert r.status_code in (200, 201), r.text
    c.post("/api/entrar", json={"email": email, "senha": "senha-forte-123"},
           headers=H)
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
    # tema oficial/padrão COM fundo variado: cartas de vários Pokémon
    trecho = css.split("Tema Pokébola")[1].split("Tema Energia")[0]
    assert trecho.count("assets.tcgdex.net") >= 6
    # Premium com favorito: fundo do tema sai, só cartas dele
    assert "body.favorito-ativo::before" in css
    comum = open("frontend/js/comum.js").read()
    assert "/api/fisicas/buscar?q=" in comum  # várias cartas do favorito
    assert "favorito-ativo" in comum
    planos = open("frontend/js/planos.js").read()
    assert "carregarTemas" in planos
    comum = open("frontend/js/comum.js").read()
    assert "desenharFavorito" in comum

def test_tema_energia_no_css_e_planos():
    # Energia morava só numa branch: ?tema=energia caía no verde padrão
    css = open("frontend/css/style.css").read()
    assert 'data-tema="energia"' in css
    assert css.count("assets.tcgdex.net") >= 9  # fundo variado + Energia
    planos = open("frontend/js/planos.js").read()
    assert "data-tema-escolher" in planos
    # header Pokébola legível: nada de "Pocket" preto sobre vermelho
    assert 'header .logo span{color:#17181c}' not in css

def test_tema_persiste_na_navegacao():
    # Bug: ?tema=pokebola pintava só aquela página; navegar voltava ao verde
    tema = open("frontend/js/tema.js").read()
    assert 'JSON.stringify({ tema: pedido, desde: Date.now() })' in tema  # preview com prazo
    assert 'localStorage.getItem("cp-tema")' in tema          # páginas seguintes leem
    assert '"pokebola"' in tema and '"energia"' in tema and '"clareira"' in tema
    import glob
    for pagina in glob.glob("frontend/*.html"):
        html = open(pagina).read()
        assert "/js/tema.js" in html, pagina
        # no head, antes do CSS: sem flash verde
        assert html.index("/js/tema.js") < html.index("/css/style.css"), pagina
    planos = open("frontend/js/planos.js").read()
    assert 'localStorage.setItem("cp-tema", tema)' in planos  # botão salva igual
    sw = open("frontend/sw.js").read()
    assert "/js/tema.js" in sw


def test_tema_so_premium_troca_e_salva_na_conta(cliente):
    gratis = _cliente(cliente, "tema-gratis@teste.dev")
    # padrão oficial é Pokébola pra todo mundo
    assert gratis.get("/api/eu").json()["tema_ativo"] == "pokebola"
    r = gratis.put("/api/tema", json={"tema": "floresta"}, headers=H)
    assert r.status_code == 403
    # voltar ao padrão oficial grátis pode
    assert gratis.put("/api/tema", json={"tema": "pokebola"},
                      headers=H).status_code == 200

def test_tema_premium_salva_e_aparece_no_eu(cliente):
    c = _cliente(cliente, "tema-premium@teste.dev", premium=True)
    r = c.put("/api/tema", json={"tema": "energia"}, headers=H)
    assert r.status_code == 200, r.text
    eu = c.get("/api/eu").json()
    assert eu["tema"] == "energia" and eu["tema_ativo"] == "energia"
    temas = c.get("/api/temas").json()
    assert [t["id"] for t in temas["temas"]] == \
        ["pokebola", "floresta", "clareira", "energia"]
    assert c.put("/api/tema", json={"tema": "inventado"},
                 headers=H).status_code == 422

def test_tema_vencido_volta_ao_padrao_mas_guarda_escolha(cliente):
    c = _cliente(cliente, "tema-vencido@teste.dev", premium=True)
    assert c.put("/api/tema", json={"tema": "energia"},
                 headers=H).status_code == 200
    conn = contas.conectar()
    conn.execute("UPDATE usuarios SET premium_ate = 1 WHERE email = ?",
                 ("tema-vencido@teste.dev",)); conn.commit(); conn.close()
    eu = c.get("/api/eu").json()
    assert eu["tema"] == "energia" and eu["tema_ativo"] == "pokebola"

def test_icone_muda_de_cor_com_o_tema():
    import os
    for tema in ("pokebola", "energia", "floresta", "clareira"):
        caminho = f"frontend/img/logo-{tema}.svg"
        assert os.path.exists(caminho), caminho
    # oficial vermelho, energia amarelo/marinho, floresta verde, clareira claro
    assert "#c1271d" in open("frontend/img/logo-pokebola.svg").read()
    assert "#ffd23f" in open("frontend/img/logo-energia.svg").read()
    assert "#122e20" in open("frontend/img/logo-floresta.svg").read()
    tema = open("frontend/js/tema.js").read()
    assert "aplicarTemaVisual" in tema
    assert '"/img/logo-" + tema + ".svg"' in tema  # logo + favicon
    assert 'meta[name="theme-color"]' in tema
    # troca sem recarregar (conta/planos) repinta ícone também
    assert "aplicarTemaVisual(eu.tema)" in open("frontend/js/comum.js").read()
    assert "aplicarTemaVisual(tema)" in open("frontend/js/planos.js").read()
    sw = open("frontend/sw.js").read()
    for tema_nome in ("pokebola", "energia", "floresta", "clareira"):
        assert f"/img/logo-{tema_nome}.svg" in sw

def test_cartas_de_fundo_em_todos_os_temas():
    css = open("frontend/css/style.css").read()
    for tema in ("pokebola", "energia", "floresta", "clareira"):
        bloco = css.split(f'html[data-tema="{tema}"] body::before')[1].split("}")[0]
        assert bloco.count("assets.tcgdex.net") >= 6, tema
