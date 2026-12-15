"""Cartas físicas + trocas: TCGdex/Frankfurter mockados (httpx),
DB temporário. Preços: carta 001 = Cardmarket 10 EUR (câmbio 6 =
R$ 60) e TCGplayer 20 USD (câmbio derivado 5 = R$ 100); carta 002 só
TCGplayer 10 USD = R$ 50; carta 003 sem preço na fonte."""
import httpx
import pytest
from fastapi.testclient import TestClient

import backend.contas as contas
import backend.fisicas as fisicas
import backend.main as main
from backend import protecao_conta as protecao

H = {"X-Cartas-Pocket": "1"}

SETS_PT = [
    {"id": "sv03.5", "name": "151",
     "logo": "https://assets.tcgdex.net/pt/sv/sv03.5/logo",
     "cardCount": {"total": 3, "official": 3}},
    {"id": "A1", "name": "Dominação Genética",
     "cardCount": {"total": 286, "official": 226}},  # Pocket: fora
]
SETS_EN = [
    {"id": "sv03.5", "name": "151", "cardCount": {"total": 3, "official": 3}},
    {"id": "me01", "name": "Mega Evolution",
     "cardCount": {"total": 2, "official": 2}},  # só en: fallback de nome
    {"id": "A1", "name": "Genetic Apex",
     "cardCount": {"total": 286, "official": 226}},
]
SET_PT = {"id": "sv03.5", "name": "151", "releaseDate": "2023-09-22",
          "cardCount": {"total": 3, "official": 3},
          "cards": [
              {"id": "sv03.5-001", "localId": "001", "name": "Bulbasaur",
               "image": "https://assets.tcgdex.net/pt/sv/sv03.5/001"},
              {"id": "sv03.5-002", "localId": "002", "name": "Ivysaur",
               "image": "https://assets.tcgdex.net/pt/sv/sv03.5/002"},
          ]}
SET_EN = {"id": "sv03.5", "name": "151", "releaseDate": "2023-09-22",
          "cardCount": {"total": 3, "official": 3},
          "cards": SET_PT["cards"] + [
              {"id": "sv03.5-003", "localId": "003", "name": "Venusaur ex",
               "image": "https://assets.tcgdex.net/en/sv/sv03.5/003"}]}
GQL = {"data": {"cards": [
    {"id": "sv03.5-001", "rarity": "Common"},
    {"id": "sv03.5-002", "rarity": "Uncommon"},
    {"id": "sv03.5-003", "rarity": "Double Rare"},
]}}
CARTAS_PT = {
    "sv03.5-001": {"id": "sv03.5-001", "localId": "001", "name": "Bulbasaur",
                   "rarity": "Common", "category": "Pokemon", "dexId": [1], "hp": 70,
                   "types": ["Grass"],
                   "image": "https://assets.tcgdex.net/pt/sv/sv03.5/001",
                   "set": {"id": "sv03.5", "name": "151"}},
    "sv03.5-002": {"id": "sv03.5-002", "localId": "002", "name": "Ivysaur",
                   "rarity": "Uncommon", "category": "Pokemon", "dexId": [2],
                   "image": "https://assets.tcgdex.net/pt/sv/sv03.5/002",
                   "set": {"id": "sv03.5", "name": "151"}},
    "sv03.5-003": {"id": "sv03.5-003", "localId": "003", "name": "Venusaur ex",
                   "rarity": "Double Rare",
                   "image": "https://assets.tcgdex.net/pt/sv/sv03.5/003",
                   "set": {"id": "sv03.5", "name": "151"}},
}
PRICING = {
    "sv03.5-001": {
        "cardmarket": {"updated": "2026-12-14T00:00:00.000Z", "unit": "EUR",
                       "trend": 10.0, "avg": 9.0},
        "tcgplayer": {"updated": "2026-12-14T00:00:00.000Z", "unit": "USD",
                      "normal": {"marketPrice": 20.0}}},
    "sv03.5-002": {
        "tcgplayer": {"updated": "2026-12-13T00:00:00.000Z", "unit": "USD",
                      "reverse-holofoil": {"marketPrice": 10.0}}},
    "sv03.5-003": {},
}
CAMBIO = [{"date": "2026-12-15", "base": "EUR", "quote": "BRL", "rate": 6.0},
          {"date": "2026-12-15", "base": "EUR", "quote": "USD", "rate": 1.2}]


def transporte(cambio_ok=True):
    def handler(request: httpx.Request) -> httpx.Response:
        caminho = request.url.path
        if request.url.host == "api.frankfurter.dev":
            if not cambio_ok:
                raise httpx.ConnectError("sem câmbio", request=request)
            return httpx.Response(200, json=CAMBIO)
        if caminho == "/v2/pt/sets":
            return httpx.Response(200, json=SETS_PT)
        if caminho == "/v2/en/sets":
            return httpx.Response(200, json=SETS_EN)
        if caminho == "/v2/pt-br/series/tcgp":
            return httpx.Response(200, json={"id": "tcgp", "sets": [
                {"id": "A1", "name": "Dominação Genética"}]})
        if caminho == "/v2/pt/sets/sv03.5":
            return httpx.Response(200, json=SET_PT)
        if caminho == "/v2/en/sets/sv03.5":
            return httpx.Response(200, json=SET_EN)
        if caminho == "/v2/graphql":
            return httpx.Response(200, json=GQL)
        if caminho in ("/v2/pt/cards", "/v2/en/cards"):
            params = dict(request.url.params)
            if "localId" in params:
                numero = params["localId"].removeprefix("eq:")
                return httpx.Response(200, json=[
                    {"id": c["id"], "localId": c["localId"],
                     "name": c["name"], "image": c["image"]}
                    for c in CARTAS_PT.values() if c["localId"] == numero])
            termo = (params.get("name") or "").lower()
            achadas = [{"id": c["id"], "localId": c["localId"],
                        "name": c["name"], "image": c["image"]}
                       for c in CARTAS_PT.values()
                       if termo in c["name"].lower()]
            if "saur" in termo:  # Pocket não pode vazar na busca física
                achadas.append({"id": "A1-001", "localId": "001",
                                "name": "Bulbasaur", "image": None})
            return httpx.Response(200, json=achadas)
        for idioma in ("pt", "en"):
            prefixo = f"/v2/{idioma}/cards/"
            if caminho.startswith(prefixo):
                carta_id = caminho[len(prefixo):]
                if carta_id not in CARTAS_PT:
                    return httpx.Response(404, json={})
                carta = dict(CARTAS_PT[carta_id])
                if idioma == "en":
                    carta["pricing"] = PRICING[carta_id]
                return httpx.Response(200, json=carta)
        return httpx.Response(404, json={})
    return httpx.MockTransport(handler)


@pytest.fixture()
def cliente(tmp_path, monkeypatch):
    monkeypatch.setenv("CARTAS_POCKET_DB", str(tmp_path / "teste.db"))
    monkeypatch.delenv("CAMBIO_EUR_BRL", raising=False)
    monkeypatch.delenv("CAMBIO_USD_BRL", raising=False)
    monkeypatch.setattr(main, "cliente_fisicas", fisicas.ClienteFisicas(
        dir_cache=tmp_path / "cache", transporte=transporte()))
    return TestClient(main.app)


def cadastrar(email="a@exemplo.com"):
    cliente = TestClient(main.app)
    r = cliente.post("/api/cadastrar", headers=H,
                     json={"email": email, "senha": "senha-forte-123"})
    assert r.status_code == 200, r.text
    uid = contas.autenticar(email, "senha-forte-123")
    protecao.marcar_email_verificado(uid)
    cliente.post("/api/entrar", headers=H,
                 json={"email": email, "senha": "senha-forte-123"})
    return cliente


def test_catalogo_sem_pocket_e_fallback_en(cliente):
    dados = cliente.get("/api/fisicas/expansoes").json()
    ids = [e["id"] for e in dados["expansoes"]]
    assert ids == ["sv03.5", "me01"]  # A1 (Pocket) fora
    assert dados["expansoes"][0]["nome"] == "151"
    assert dados["expansoes"][1]["nome"] == "Mega Evolution"
    assert dados["expansoes"][1]["idioma_nome"] == "en"

    expansao = cliente.get("/api/fisicas/expansoes/sv03.5").json()
    assert [c["nome"] for c in expansao["cartas"]] == [
        "Bulbasaur", "Ivysaur", "Venusaur ex"]  # 003 só existia no en
    assert expansao["cartas"][0]["raridade"] == "Common"
    assert expansao["cartas"][2]["raridade"] == "Double Rare"
    assert expansao["cartas"][0]["imagem"].endswith("/high.webp")
    assert cliente.get("/api/fisicas/expansoes/A1").status_code == 404
    assert cliente.get("/api/fisicas/expansoes/..%2Fetc").status_code in (404, 422)
    assert cliente.get("/api/fisicas/expansoes/zzz9").status_code == 404


def test_buscar_nome_numero_e_limite(cliente):
    dados = cliente.get("/api/fisicas/buscar", params={"q": "saur"}).json()
    assert [c["id"] for c in dados["resultados"]] == [
        "sv03.5-001", "sv03.5-002", "sv03.5-003"]  # sem A1-001 do Pocket
    assert dados["resultados"][0]["expansao"] == "151"
    assert "raridade" in dados["aviso"]
    numero = cliente.get("/api/fisicas/buscar", params={"q": "002"}).json()
    assert [c["id"] for c in numero["resultados"]] == ["sv03.5-002"]
    limitado = cliente.get("/api/fisicas/buscar",
                           params={"q": "saur", "limite": 2}).json()
    assert len(limitado["resultados"]) == 2 and limitado["truncado"] is True
    assert cliente.get("/api/fisicas/buscar",
                       params={"q": "x"}).json()["resultados"] == []


def test_carta_preco_e_cambio(cliente):
    carta = cliente.get("/api/fisicas/carta/sv03.5-001").json()
    preco = carta["preco"]
    assert carta["nome"] == "Bulbasaur" and carta["raridade"] == "Common"
    assert preco["cardmarket_eur"] == 10.0
    assert preco["tcgplayer_usd"] == 20.0
    assert preco["brl_cardmarket"] == 60.0   # 10 EUR × 6
    assert preco["brl_tcgplayer"] == 100.0   # 20 USD × 5 (derivado)
    assert preco["brl_estimado"] == 60.0     # primário: Cardmarket
    assert "Cardmarket" in preco["fonte"]
    assert preco["atualizado_em"].startswith("2026-12-14")
    assert preco["cambio"]["eur_brl"]["taxa"] == 6.0
    assert preco["cambio"]["usd_brl"]["taxa"] == 5.0
    assert preco["cambio"]["eur_brl"]["data"] == "2026-12-15"
    assert "Frankfurter" in preco["cambio"]["eur_brl"]["fonte"]
    assert "LigaPokémon" in preco["aviso"]

    so_usd = cliente.get("/api/fisicas/carta/sv03.5-002").json()["preco"]
    assert so_usd["cardmarket_eur"] is None
    assert so_usd["brl_estimado"] == 50.0
    assert so_usd["tcgplayer_variante"] == "reverse-holofoil"

    sem = cliente.get("/api/fisicas/carta/sv03.5-003").json()["preco"]
    assert sem["brl_estimado"] is None and sem["fonte"] is None
    assert cliente.get("/api/fisicas/carta/A1-001").status_code == 404
    assert cliente.get("/api/fisicas/carta/sv03.5-999").status_code == 404


def test_cambio_fallback_env_e_sem_taxa_brl_null(cliente, tmp_path,
                                                 monkeypatch):
    monkeypatch.setattr(main, "cliente_fisicas", fisicas.ClienteFisicas(
        dir_cache=tmp_path / "cache2", transporte=transporte(cambio_ok=False)))
    monkeypatch.setenv("CAMBIO_EUR_BRL", "7,00")
    monkeypatch.setenv("CAMBIO_USD_BRL", "5.50")
    preco = cliente.get("/api/fisicas/carta/sv03.5-001").json()["preco"]
    assert preco["brl_estimado"] == 70.0
    assert "CAMBIO_EUR_BRL" in preco["cambio"]["eur_brl"]["fonte"]

    monkeypatch.delenv("CAMBIO_EUR_BRL")
    monkeypatch.delenv("CAMBIO_USD_BRL")
    monkeypatch.setattr(main, "cliente_fisicas", fisicas.ClienteFisicas(
        dir_cache=tmp_path / "cache3", transporte=transporte(cambio_ok=False)))
    preco = cliente.get("/api/fisicas/carta/sv03.5-001").json()["preco"]
    assert preco["cardmarket_eur"] == 10.0   # preço existe…
    assert preco["brl_estimado"] is None     # …mas sem taxa, BRL é null
    assert preco["cambio"]["eur_brl"] is None


def test_colecao_fisica_validacao_e_wishlist(cliente, monkeypatch):
    assert cliente.get("/api/fisicas/colecao").status_code == 401
    eu = cadastrar()
    base = {"carta_id": "sv03.5-001", "condicao": "NM", "idioma": "pt",
            "qtd": 3, "qtd_troca": 1, "wish": False}
    assert eu.put("/api/fisicas/colecao", headers=H, json=base).status_code == 200
    assert eu.put("/api/fisicas/colecao", headers=H,
                  json={**base, "condicao": "XX"}).status_code == 422
    assert eu.put("/api/fisicas/colecao", headers=H,
                  json={**base, "qtd_troca": 9}).status_code == 422
    assert eu.put("/api/fisicas/colecao", headers=H,
                  json={**base, "carta_id": "../etc"}).status_code == 422
    itens = eu.get("/api/fisicas/colecao").json()["itens"]
    assert itens == [{**base, "wish": False}]

    monkeypatch.setenv("WISHLIST_LIMITE_GRATIS", "1")
    eu.put("/api/fisicas/colecao", headers=H,
           json={**base, "qtd": 0, "qtd_troca": 0, "wish": True})
    cheia = eu.put("/api/fisicas/colecao", headers=H, json={
        "carta_id": "sv03.5-002", "condicao": "NM", "idioma": "pt",
        "qtd": 0, "qtd_troca": 0, "wish": True})
    assert cheia.status_code == 403
    uid = contas.autenticar("a@exemplo.com", "senha-forte-123")
    contas.ativar_premium(uid, 30)
    assert eu.put("/api/fisicas/colecao", headers=H, json={
        "carta_id": "sv03.5-002", "condicao": "NM", "idioma": "pt",
        "qtd": 0, "qtd_troca": 0, "wish": True}).status_code == 200


def test_mesclar_colecao_fisica(cliente):
    eu = cadastrar()
    eu.put("/api/fisicas/colecao", headers=H, json={
        "carta_id": "sv03.5-001", "condicao": "NM", "idioma": "pt",
        "qtd": 2, "qtd_troca": 1, "wish": False})
    dados = eu.post("/api/fisicas/colecao/mesclar", headers=H, json={"itens": [
        {"carta_id": "sv03.5-001", "condicao": "NM", "idioma": "pt",
         "qtd": 5, "qtd_troca": 2, "wish": True},
        {"carta_id": "sv03.5-002", "condicao": "SP", "idioma": "en",
         "qtd": 1, "qtd_troca": 1, "wish": False},
        {"carta_id": "lixo", "condicao": "NM", "idioma": "pt", "qtd": 1},
    ]}).json()
    assert dados["ignorados"] == 1
    por_id = {i["carta_id"]: i for i in dados["itens"]}
    assert por_id["sv03.5-001"]["qtd"] == 5       # maior
    assert por_id["sv03.5-001"]["qtd_troca"] == 2
    assert por_id["sv03.5-001"]["wish"] is True   # OU
    assert por_id["sv03.5-002"]["condicao"] == "SP"
    # Mesclar de novo com menos não reduz nada.
    dados = eu.post("/api/fisicas/colecao/mesclar", headers=H, json={"itens": [
        {"carta_id": "sv03.5-001", "condicao": "NM", "idioma": "pt",
         "qtd": 1, "qtd_troca": 0, "wish": False}]}).json()
    assert dados["itens"][0]["qtd"] == 5 and dados["itens"][0]["wish"] is True


def test_valor_deslogado_e_premium(cliente):
    dados = cliente.post("/api/fisicas/valor", headers=H, json={"itens": [
        {"carta_id": "sv03.5-001", "condicao": "HP", "idioma": "pt", "qtd": 2},
        {"carta_id": "sv03.5-002", "condicao": "NM", "idioma": "en", "qtd": 1},
        {"carta_id": "sv03.5-003", "condicao": "NM", "idioma": "pt", "qtd": 3},
    ]}).json()
    assert dados["total_brl"] == 170.0  # 2×60 + 50; condição não altera
    assert dados["copias"] == 6 and dados["unicas"] == 3
    assert dados["sem_preco"] == 1 and dados["sem_preco_copias"] == 3
    assert dados["mais_valiosas"][0]["id"] == "sv03.5-001"
    assert dados["mais_valiosas"][0]["valor_brl"] == 120.0
    assert "não altera" in dados["aviso"] and "LigaPokémon" in dados["aviso"]
    assert "detalhe_premium" not in dados

    eu = cadastrar()
    eu.put("/api/fisicas/colecao", headers=H, json={
        "carta_id": "sv03.5-001", "condicao": "SP", "idioma": "pt",
        "qtd": 1, "qtd_troca": 0, "wish": False})
    gratis = eu.post("/api/fisicas/valor", headers=H, json={"itens": [
        {"carta_id": "sv03.5-002", "qtd": 99}]}).json()
    assert gratis["total_brl"] == 60.0  # logado usa a conta, ignora envio
    assert "detalhe_premium" not in gratis
    uid = contas.autenticar("a@exemplo.com", "senha-forte-123")
    contas.ativar_premium(uid, 30)
    premium = eu.post("/api/fisicas/valor", headers=H,
                      json={"itens": []}).json()
    detalhe = premium["detalhe_premium"]
    assert detalhe["por_expansao"]["151"]["valor_brl"] == 60.0
    assert detalhe["por_condicao"]["SP"]["copias"] == 1


def test_trocas_fluxo_completo_e_permissoes(cliente):
    assert cliente.post("/api/trocas", headers=H, json={
        "carta_id": "sv03.5-001"}).status_code == 401
    ana = cadastrar("ana@exemplo.com")
    beto = cadastrar("beto@exemplo.com")

    # Sem marcar para troca na coleção, não publica.
    assert ana.post("/api/trocas", headers=H, json={
        "carta_id": "sv03.5-001", "qtd": 1}).status_code == 422
    ana.put("/api/fisicas/colecao", headers=H, json={
        "carta_id": "sv03.5-001", "condicao": "NM", "idioma": "pt",
        "qtd": 2, "qtd_troca": 1, "wish": False})
    # Não oferta mais do que marcou para troca.
    assert ana.post("/api/trocas", headers=H, json={
        "carta_id": "sv03.5-001", "qtd": 2}).status_code == 422
    r = ana.post("/api/trocas", headers=H, json={
        "carta_id": "sv03.5-001", "qtd": 1,
        "procura_texto": "procuro Ivysaur"})
    assert r.status_code == 200, r.text
    oferta = r.json()["oferta"]
    assert oferta["carta"]["nome"] == "Bulbasaur"
    assert oferta["carta"]["preco_ref_brl"] == 60.0

    publica = cliente.get("/api/trocas", params={"q": "bulbasaur"})
    assert [o["id"] for o in publica.json()["ofertas"]] == [oferta["id"]]
    assert "ana@exemplo.com" not in publica.text  # sem contato público
    assert cliente.get("/api/trocas", params={"q": "ivysaur"}
                       ).json()["ofertas"][0]["id"] == oferta["id"]

    # Própria oferta não recebe proposta do dono; duplicada é conflito.
    assert ana.post(f"/api/trocas/{oferta['id']}/proposta", headers=H, json={
        "oferece_carta_id": "sv03.5-002"}).status_code == 409
    r = beto.post(f"/api/trocas/{oferta['id']}/proposta", headers=H, json={
        "oferece_carta_id": "sv03.5-002", "oferece_qtd": 1,
        "mensagem": "troco pelo Ivysaur"})
    assert r.status_code == 200, r.text
    proposta = r.json()["proposta"]
    assert beto.post(f"/api/trocas/{oferta['id']}/proposta", headers=H, json={
        "oferece_carta_id": "sv03.5-003"}).status_code == 409

    minhas_ana = ana.get("/api/trocas/minhas").json()
    assert [p["id"] for p in minhas_ana["propostas_recebidas"]] == [proposta["id"]]
    assert minhas_ana["propostas_recebidas"][0]["oferece_carta"]["nome"] == "Ivysaur"
    minhas_beto = beto.get("/api/trocas/minhas").json()
    assert [p["id"] for p in minhas_beto["propostas_enviadas"]] == [proposta["id"]]
    assert "ana@exemplo.com" not in str(minhas_beto)

    # Só o dono da oferta responde; responder de novo é conflito.
    assert beto.post(f"/api/trocas/propostas/{proposta['id']}/responder",
                     headers=H, json={"aceitar": True}).status_code == 404
    r = ana.post(f"/api/trocas/propostas/{proposta['id']}/responder",
                 headers=H, json={"aceitar": True})
    assert r.json()["proposta"]["status"] == "aceita"
    assert ana.post(f"/api/trocas/propostas/{proposta['id']}/responder",
                    headers=H, json={"status": "recusada"}).status_code == 409

    # Remover: só a própria; some da listagem pública.
    assert beto.delete(f"/api/trocas/{oferta['id']}",
                       headers=H).status_code == 404
    assert ana.delete(f"/api/trocas/{oferta['id']}",
                      headers=H).status_code == 200
    assert cliente.get("/api/trocas").json()["ofertas"] == []
    assert beto.post(f"/api/trocas/{oferta['id']}/proposta", headers=H, json={
        "oferece_carta_id": "sv03.5-003"}).status_code == 404


def test_excluir_conta_apaga_fisicas_e_trocas(cliente):
    ana = cadastrar("ana@exemplo.com")
    beto = cadastrar("beto@exemplo.com")
    ana.put("/api/fisicas/colecao", headers=H, json={
        "carta_id": "sv03.5-001", "condicao": "NM", "idioma": "pt",
        "qtd": 1, "qtd_troca": 1, "wish": False})
    oferta = ana.post("/api/trocas", headers=H, json={
        "carta_id": "sv03.5-001", "qtd": 1}).json()["oferta"]
    beto.post(f"/api/trocas/{oferta['id']}/proposta", headers=H,
              json={"oferece_carta_id": "sv03.5-002"})

    r = ana.post("/api/excluir-conta", headers=H, json={
        "email": "ana@exemplo.com", "senha": "senha-forte-123"})
    assert r.status_code == 200, r.text
    assert cliente.get("/api/trocas").json()["ofertas"] == []
    minhas_beto = beto.get("/api/trocas/minhas").json()
    assert minhas_beto["propostas_enviadas"] == []
    conn = contas.conectar()
    try:
        for tabela in ("colecao_fisica", "ofertas", "propostas"):
            n = conn.execute(f"SELECT COUNT(*) AS n FROM {tabela}").fetchone()["n"]
            assert n == 0, tabela
    finally:
        conn.close()


def test_rate_limit_rotas_com_id(cliente):
    limite, balde = main._limite_para("POST", "/api/trocas/7/proposta")
    assert limite == (30, 300) and "proposta" in balde
    limite, _ = main._limite_para("POST", "/api/trocas/propostas/7/responder")
    assert limite == (30, 300)
    limite, _ = main._limite_para("POST", "/api/trocas")
    assert limite == (20, 300)
    limite, balde = main._limite_para("GET", "/api/trocas")
    assert balde == "geral"  # leitura pública no limite geral
