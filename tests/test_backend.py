"""Testes do backend com a TCGdex mockada (httpx.MockTransport)."""
import json
import time

import httpx
import pytest
from fastapi.testclient import TestClient

import backend.main as main
from backend.tcgdex import ClienteTCGdex, TCGdexIndisponivel, id_valido

SERIE = {
    "id": "tcgp",
    "sets": [
        {"id": "A1", "name": "Dominação Genética",
         "cardCount": {"official": 226, "total": 286}},
        {"id": "B2a", "name": "Paldean Wonders",
         "cardCount": {"official": 93, "total": 93}},
    ],
}
SET_A1 = {
    "id": "A1", "name": "Dominação Genética", "releaseDate": "2024-10-30",
    "cardCount": {"official": 226, "total": 286},
    "boosters": [{"id": "boo_A1-mewtwo", "name": "Mewtwo"}],
    "cards": [
        {"id": "A1-001", "localId": "001", "name": "Bulbasaur",
         "image": "https://assets.tcgdex.net/pt-br/tcgp/A1/001"},
        {"id": "A1-286", "localId": "286", "name": "Mew ex",
         "image": "https://assets.tcgdex.net/pt-br/tcgp/A1/286"},
    ],
}
GQL = {"data": {"cards": [
    {"id": "A1-001", "rarity": "One Diamond",
     "boosters": [{"id": "boo_A1-mewtwo", "name": "Mewtwo"}]},
    {"id": "A1-286", "rarity": "Crown", "boosters": []},
]}}


def transporte_ok(contador):
    def handler(request: httpx.Request) -> httpx.Response:
        contador.append(str(request.url))
        if request.url.path.endswith("/series/tcgp"):
            return httpx.Response(200, json=SERIE)
        if request.url.path.endswith("/sets/A1"):
            return httpx.Response(200, json=SET_A1)
        if request.url.path.endswith("/graphql"):
            return httpx.Response(200, json=GQL)
        return httpx.Response(404, json={})
    return httpx.MockTransport(handler)


def transporte_fora_do_ar(request: httpx.Request) -> httpx.Response:
    raise httpx.ConnectError("sem rede", request=request)


def test_expansoes_e_cache(tmp_path):
    chamadas = []
    cliente = ClienteTCGdex(dir_cache=tmp_path, transporte=transporte_ok(chamadas))
    expansoes, stale = cliente.expansoes()
    assert not stale
    assert [e["id"] for e in expansoes] == ["A1", "B2a"]
    assert expansoes[0]["total_cartas"] == 286
    # Segunda leitura vem do cache: nenhuma chamada nova à TCGdex.
    cliente.expansoes()
    assert len(chamadas) == 2  # pt-br + en (total real)


def test_expansao_junta_raridade_e_pacote(tmp_path):
    cliente = ClienteTCGdex(dir_cache=tmp_path, transporte=transporte_ok([]))
    expansao, stale = cliente.expansao("A1")
    assert not stale
    assert expansao["nome"] == "Dominação Genética"
    bulbasaur, mew = expansao["cartas"]
    assert bulbasaur["raridade"] == "One Diamond"
    assert bulbasaur["pacotes"] == ["Mewtwo"]
    assert bulbasaur["imagem"].endswith("/high.webp")
    assert mew["raridade"] == "Crown"


def test_cache_vencido_quando_api_cai(tmp_path):
    cliente = ClienteTCGdex(dir_cache=tmp_path, ttl=0,
                            transporte=transporte_ok([]))
    cliente.expansoes()  # grava cache
    cliente_fora = ClienteTCGdex(
        dir_cache=tmp_path, ttl=0,
        transporte=httpx.MockTransport(transporte_fora_do_ar))
    expansoes, stale = cliente_fora.expansoes()
    assert stale is True
    assert expansoes[0]["nome"] == "Dominação Genética"


def test_sem_cache_e_sem_api_levanta(tmp_path):
    cliente = ClienteTCGdex(
        dir_cache=tmp_path,
        transporte=httpx.MockTransport(transporte_fora_do_ar))
    with pytest.raises(TCGdexIndisponivel):
        cliente.expansoes()


def test_cache_corrompido_e_ignorado(tmp_path):
    (tmp_path / "series-tcgp-v2.json").write_text("{quebrado", encoding="utf-8")
    cliente = ClienteTCGdex(dir_cache=tmp_path, transporte=transporte_ok([]))
    expansoes, stale = cliente.expansoes()
    assert not stale and len(expansoes) == 2


def test_id_valido():
    assert id_valido("A1") and id_valido("B2a") and id_valido("P-A")
    assert not id_valido("../etc") and not id_valido("") and not id_valido("A1/001")


@pytest.fixture()
def api(tmp_path, monkeypatch):
    monkeypatch.setattr(
        main, "cliente",
        ClienteTCGdex(dir_cache=tmp_path, transporte=transporte_ok([])))
    return TestClient(main.app)


def test_endpoints(api):
    assert api.get("/api/saude").json()["ok"] is True
    dados = api.get("/api/expansoes").json()
    assert dados["expansoes"][0]["nome"] == "Dominação Genética"
    detalhe = api.get("/api/expansoes/A1").json()
    assert detalhe["cartas"][0]["nome"] == "Bulbasaur"
    assert detalhe["cartas"][0]["raridade"] == "One Diamond"
    assert api.get("/api/expansoes/..%2Fetc").status_code in (404, 422)


def test_home_tem_aviso_nao_afiliacao(api):
    html = api.get("/").text
    assert "sem afiliação" in html
    assert "Cartas Pocket" in html


def test_api_fora_do_ar_sem_cache_da_503(tmp_path, monkeypatch):
    monkeypatch.setattr(
        main, "cliente",
        ClienteTCGdex(dir_cache=tmp_path,
                      transporte=httpx.MockTransport(transporte_fora_do_ar)))
    resposta = TestClient(main.app, raise_server_exceptions=False).get("/api/expansoes")
    assert resposta.status_code == 503
    assert "indisponível" in resposta.json()["detail"]


def test_pwa_manifest_service_worker_e_icones():
    cliente = TestClient(main.app)
    manifesto = cliente.get("/manifest.webmanifest")
    assert manifesto.status_code == 200
    assert "application/manifest+json" in manifesto.headers["content-type"]
    dados = manifesto.json()
    assert dados["name"] == "Cartas Pocket"
    assert dados["display"] == "standalone"
    assert dados["theme_color"] == "#c1271d"  # tema oficial Pokébola
    tamanhos = {i["sizes"] for i in dados["icons"]}
    assert {"192x192", "512x512"} <= tamanhos
    assert any(i.get("purpose") == "maskable" for i in dados["icons"])

    sw = cliente.get("/sw.js")
    assert sw.status_code == 200
    assert "javascript" in sw.headers["content-type"]
    assert sw.headers["service-worker-allowed"] == "/"
    assert "/api/" in sw.text  # API fora do cache, de propósito
    assert "worker-src 'self'" in sw.headers["content-security-policy"]
    assert "manifest-src 'self'" in sw.headers["content-security-policy"]

    for caminho in ("/icons/icon-192.png", "/icons/icon-512.png",
                    "/icons/icon-maskable-512.png", "/icons/apple-touch-icon.png",
                    "/img/logo.svg", "/offline.html"):
        assert cliente.get(caminho).status_code == 200, caminho

    home = cliente.get("/")
    assert 'rel="manifest"' in home.text
    assert "apple-mobile-web-app-capable" in home.text
    assert "barra-app" in home.text


def test_expansao_nova_cai_para_ingles_e_nao_cacheia_vazio(tmp_path):
    """pt-br com 0 cartas (A4a/B1a/B2) ou parcial sem imagem (B2a):
    a lista completa vem do inglês, com imagem."""
    def handler(request):
        caminho = request.url.path
        if caminho.endswith("/pt-br/sets/B2"):
            return httpx.Response(200, json={
                "id": "B2", "name": "Desfile Onírico",
                "cardCount": {"official": 155, "total": 155}, "cards": []})
        if caminho.endswith("/en/sets/B2"):
            return httpx.Response(200, json={
                "id": "B2", "name": "Fantastical Parade",
                "cardCount": {"official": 155, "total": 2},
                "cards": [
                    {"id": "B2-001", "localId": "001", "name": "Ledyba",
                     "image": "https://assets.tcgdex.net/en/tcgp/B2/001"},
                    {"id": "B2-002", "localId": "002", "name": "Ledian"}]})
        if caminho.endswith("/graphql"):
            return httpx.Response(200, json={"data": {"cards": []}})
        return httpx.Response(404, json={})
    cliente = ClienteTCGdex(dir_cache=tmp_path,
                            transporte=httpx.MockTransport(handler))
    expansao, _ = cliente.expansao("B2")
    assert expansao["nome"] == "Desfile Onírico"  # nome da expansão em pt
    assert [c["nome"] for c in expansao["cartas"]] == ["Ledyba", "Ledian"]
    assert expansao["cartas"][0]["imagem"].endswith("/high.webp")
    # Sem imagem na fonte: nenhuma URL inventada (B2a gerava 131
    # URLs 404) + aviso honesto; tela mostra placeholder.
    assert expansao["cartas"][1]["imagem"] is None
    assert expansao["cartas"][1]["imagem_pequena"] is None
    assert expansao["sem_imagem"] == 1 and expansao["aviso_dados"]
