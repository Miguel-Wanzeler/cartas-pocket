"""Imagens: sem URL inventada, fallback pt->en na tela, expansões
vazias/sem arte rotuladas e placeholder completo (relatório
2026-12-15: B2a 131/131 URLs 404)."""
from pathlib import Path

import httpx

import backend.fisicas as fisicas

RAIZ = Path(__file__).resolve().parent.parent


def _js(nome):
    return (RAIZ / "frontend" / "js" / nome).read_text(encoding="utf-8")


def test_expansoes_vazias_e_sem_arte_rotuladas(tmp_path):
    def handler(request):
        caminho = request.url.path
        if caminho == "/v2/pt-br/series/tcgp":
            return httpx.Response(200, json={"sets": [{"id": "A1"}]})
        if caminho in ("/v2/pt/sets", "/v2/en/sets"):
            return httpx.Response(200, json=[
                {"id": "jumbo", "name": "Jumbo cards",
                 "cardCount": {"total": 160, "official": 160}},
                {"id": "mep", "name": "MEP Black Star Promos",
                 "cardCount": {"total": 119, "official": 119}},
                {"id": "tk-xy-su", "name": "XY trainer Kit (Suicune)",
                 "cardCount": {"total": 30, "official": 30}},
                {"id": "sv03.5", "name": "151",
                 "cardCount": {"total": 207, "official": 165}},
            ])
        return httpx.Response(404, json={})

    cliente = fisicas.ClienteFisicas(
        dir_cache=tmp_path, transporte=httpx.MockTransport(handler))
    expansoes, _ = cliente.expansoes()
    arte = {e["id"]: e["arte"] for e in expansoes}
    assert arte == {"jumbo": "vazia", "mep": "sem_arte",
                    "tk-xy-su": "sem_arte", "sv03.5": None}


def test_expansao_fisica_sem_imagem_aviso_honesto(tmp_path):
    def handler(request):
        caminho = request.url.path
        if caminho == "/v2/pt-br/series/tcgp":
            return httpx.Response(200, json={"sets": [{"id": "A1"}]})
        if caminho in ("/v2/pt/sets/mep", "/v2/en/sets/mep"):
            return httpx.Response(200, json={
                "id": "mep", "name": "MEP Black Star Promos",
                "cardCount": {"total": 2, "official": 2},
                "cards": [
                    {"id": "mep-001", "localId": "001", "name": "Pikachu"},
                    {"id": "mep-002", "localId": "002", "name": "Eevee",
                     "image": "https://assets.tcgdex.net/en/me/mep/002"},
                ]})
        if caminho == "/v2/graphql":
            return httpx.Response(200, json={"data": {"cards": []}})
        return httpx.Response(404, json={})

    cliente = fisicas.ClienteFisicas(
        dir_cache=tmp_path, transporte=httpx.MockTransport(handler))
    expansao, _ = cliente.expansao("mep")
    assert expansao["cartas"][0]["imagem"] is None
    assert expansao["sem_imagem"] == 1 and expansao["aviso_dados"]


def test_frontend_fallback_idioma_e_placeholder_completo():
    comum = _js("comum.js")
    # Arte pt 404 tenta en antes do placeholder, uma vez só.
    assert "tentouEn" in comum
    assert "https://assets.tcgdex.net/en/" in comum
    # Favorito no perfil entra no placeholder, não ícone quebrado.
    assert ".favorito-perfil" in comum and ".resultados-favorito" in comum
    perfil = _js("perfil.js")
    assert "imagem ainda não publicada" in perfil
    assert "imagemCartaHTML(c)" in perfil  # cartão do perfil padronizado
    ferramentas = _js("ferramentas.js")
    # Pokédex usa o mesmo placeholder das grades.
    assert "imagemCartaHTML({ nome: e.nome" in ferramentas
    fisicas_js = _js("fisicas.js")
    # Lista principal esconde vazia e 100% sem arte, com nota honesta;
    # página direta mantém o aviso calculado das cartas reais.
    assert 'e.arte !== "vazia" && e.arte !== "sem_arte"' in fisicas_js
    assert "sem arte publicada na fonte" in fisicas_js
    assert "aviso_dados" in _js("fisica-expansao.js")
    # Sitemap também não anuncia expansão sem arte.
    main_py = (RAIZ / "backend" / "main.py").read_text(encoding="utf-8")
    assert 'exp.get("arte") not in ("vazia", "sem_arte")' in main_py


def test_simbolo_e_logo_ganham_png_e_sem_arte_completo():
    from backend.tcgdex import arte_expansao
    # Sem extensão o symbol da TCGdex é 404; com .png responde.
    assert arte_expansao("https://assets.tcgdex.net/univ/base/base2/symbol") \
        == "https://assets.tcgdex.net/univ/base/base2/symbol.png"
    assert arte_expansao("https://assets.tcgdex.net/en/base/base1/logo.png") \
        == "https://assets.tcgdex.net/en/base/base1/logo.png"
    assert arte_expansao(None) is None
    # Auditoria 2026-12-15: 50 físicas 100% sem arte na TCGdex;
    # 18 saíram com o fallback pokemontcg.io validado, restam 32.
    assert len(fisicas._EXPANSOES_SEM_ARTE_FONTE) == 32
    assert len(fisicas._EXPANSOES_VAZIAS_FONTE) == 4
    assert {"tk-xy-su", "cel25cc", "2024sv", "bog"} \
        <= fisicas._EXPANSOES_SEM_ARTE_FONTE
    # Lista física: símbolo que falha cai pro logo.
    assert "data-fallback" in _js("fisicas.js")


def test_fallback_pokemontcg_so_onde_tcgdex_falta():
    f = fisicas.imagem_fallback
    # Mapeadas e conferidas na CDN (2026-12-15).
    assert f("ecard3", "H01") == (
        "https://images.pokemontcg.io/ecard3/H1_hires.png",
        "https://images.pokemontcg.io/ecard3/H1.png")
    assert f("tk-ex-latia", "1")[0].endswith("/tk1a/1_hires.png")
    assert f("swsh9tg", "TG01")[0].endswith("/swsh9tg/TG01_hires.png")
    assert f("swsh12.5gg", "GG01")[0].endswith("/swsh12pt5gg/GG01_hires.png")
    assert f("swsh4.5sv", "SV001")[0].endswith("/swsh45sv/SV001_hires.png")
    assert f("svp", "085")[0].endswith("/svp/85_hires.png")
    assert f("smp", "SM125")[0].endswith("/smp/SM125_hires.png")
    # Fora do mapa ou variante inexistente lá: sem URL inventada.
    assert f("tk-xy-su", "1") == (None, None)
    assert f("ecard2", "50a") == (None, None)
    assert f("mep", "001") == (None, None)
    assert f("ecard3", "") == (None, None)
    # Cobertas pelo fallback voltam pra lista principal.
    for set_id in ("swsh9tg", "swsh12.5gg", "tk-ex-latia", "2011bw"):
        assert set_id not in fisicas._EXPANSOES_SEM_ARTE_FONTE
    # CSP libera só a CDN do fallback além da TCGdex.
    main_py = (RAIZ / "backend" / "main.py").read_text(encoding="utf-8")
    assert "https://images.pokemontcg.io" in main_py
