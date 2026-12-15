"""Ferramentas: match, analisador, histórico, fichário, sacola,
Pokédex, deck, links Brasil e limites dos planos.
Reusa o mock TCGdex de test_fisicas (001=R$60, 002=R$50, 003=sem preço)."""
import pytest
from fastapi.testclient import TestClient

import backend.contas as contas
import backend.extras as extras
import backend.fisicas as fisicas
import backend.main as main
from backend import protecao_conta as protecao
from tests.test_fisicas import H, transporte


@pytest.fixture()
def cliente(tmp_path, monkeypatch):
    monkeypatch.setenv("CARTAS_POCKET_DB", str(tmp_path / "teste.db"))
    monkeypatch.delenv("CAMBIO_EUR_BRL", raising=False)
    monkeypatch.delenv("CAMBIO_USD_BRL", raising=False)
    monkeypatch.setattr(main, "cliente_fisicas", fisicas.ClienteFisicas(
        dir_cache=tmp_path / "cache", transporte=transporte()))
    return TestClient(main.app)


def cadastrar(email):
    c = TestClient(main.app)
    r = c.post("/api/cadastrar", headers=H,
               json={"email": email, "senha": "senha-forte-123"})
    assert r.status_code == 200, r.text
    uid = contas.autenticar(email, "senha-forte-123")
    protecao.marcar_email_verificado(uid)  # simula confirmação feita
    c.post("/api/entrar", headers=H,
           json={"email": email, "senha": "senha-forte-123"})
    return c


def item(c, carta_id, qtd=1, qtd_troca=0, wish=False):
    r = c.put("/api/fisicas/colecao", headers=H, json={
        "carta_id": carta_id, "condicao": "NM", "idioma": "pt",
        "qtd": qtd, "qtd_troca": qtd_troca, "wish": wish})
    assert r.status_code == 200, r.text


def premium(email):
    conn = contas.conectar()
    uid = conn.execute("SELECT id FROM usuarios WHERE email = ?",
                       (email,)).fetchone()["id"]
    conn.close()
    contas.ativar_premium(uid, 30)
    return uid


def test_paginas_e_links_brasil(cliente):
    assert cliente.get("/ferramentas.html").status_code == 200
    assert cliente.get("/fichario.html").status_code == 200
    carta = cliente.get("/api/fisicas/carta/sv03.5-001").json()
    assert "ligapokemon.com.br" in carta["links_brasil"]["liga"]
    assert "mypcards.com" in carta["links_brasil"]["myp"]
    assert "Bulbasaur" in carta["links_brasil"]["liga"]


def test_match_cidade_gratis_e_brasil_premium(cliente):
    dono = cadastrar("dono@exemplo.com")
    item(dono, "sv03.5-001", qtd=2, qtd_troca=1)
    assert dono.put("/api/perfil/local", headers=H,
                    json={"cidade": "Niterói", "uf": "RJ"}).status_code == 200
    oferta = dono.post("/api/trocas", headers=H, json={
        "carta_id": "sv03.5-001", "qtd": 1}).json()["oferta"]

    eu = cadastrar("eu@exemplo.com")
    item(eu, "sv03.5-001", qtd=0, wish=True)
    # Sem cidade: grátis não vê match, mas sabe que existe fora.
    dados = eu.get("/api/trocas/match").json()
    assert dados["matches"] == [] and dados["fora_da_cidade"] == 1
    # Mesma cidade (sem acento/caixa): match perto.
    eu.put("/api/perfil/local", headers=H,
           json={"cidade": "niteroi", "uf": "rj"})
    dados = eu.get("/api/trocas/match").json()
    assert [m["oferta_id"] for m in dados["matches"]] == [oferta["id"]]
    assert dados["matches"][0]["perto"] is True
    assert "email" not in str(dados)
    # Troca de cidade tem cooldown de 30 dias (anti "viagem" grátis).
    r = eu.put("/api/perfil/local", headers=H,
               json={"cidade": "São Paulo", "uf": "SP"})
    assert r.status_code == 422 and "30 dias" in r.json()["detail"]
    conn = contas.conectar()
    conn.execute("UPDATE perfil_local SET atualizado_em = "
                 "atualizado_em - 31 * 86400")
    conn.commit(); conn.close()
    # Outra cidade + premium: Brasil todo.
    eu.put("/api/perfil/local", headers=H,
           json={"cidade": "São Paulo", "uf": "SP"})
    assert eu.get("/api/trocas/match").json()["matches"] == []
    premium("eu@exemplo.com")
    dados = eu.get("/api/trocas/match").json()
    assert len(dados["matches"]) == 1 and dados["matches"][0]["perto"] is False
    assert dados["matches"][0]["cidade"] == ""  # só UF fora da cidade
    assert dados["matches"][0]["uf"] == "RJ"
    assert eu.put("/api/perfil/local", headers=H,
                  json={"cidade": "X", "uf": "ZZ"}).status_code == 422


def test_analisador_troca_justa(cliente):
    r = cliente.post("/api/trocas/analisar", headers=H, json={
        "lado_a": [{"carta_id": "sv03.5-001", "qtd": 1}],
        "lado_b": [{"carta_id": "sv03.5-002", "qtd": 1},
                   {"carta_id": "sv03.5-003", "qtd": 1}]})
    dados = r.json()
    assert dados["lado_a"]["total_brl"] == 60.0
    assert dados["lado_b"]["total_brl"] == 50.0
    assert dados["lado_b"]["sem_preco"] == 1
    assert dados["falta_para_empatar_brl"] == 10.0
    assert dados["lado_menor"] == "b" and dados["justa"] is False
    assert "internacional" in dados["aviso"]


def test_historico_snapshot_e_alertas(cliente):
    eu = cadastrar("hist@exemplo.com")
    item(eu, "sv03.5-001", qtd=2)
    extras.registrar_snapshot({"sv03.5-001": (50.0, "teste")},
                              dia="2026-12-01")
    dados = eu.get("/api/fisicas/historico").json()  # snapshot de hoje: 60
    assert dados["serie"][0] == {"dia": "2026-12-01", "total_brl": 100.0,
                                 "cartas_com_preco": 1}
    assert dados["serie"][-1]["total_brl"] == 120.0
    assert dados["altas"][0]["pct"] == 20.0
    # Alerta é premium.
    r = eu.post("/api/fisicas/alertas", headers=H, json={
        "carta_id": "sv03.5-001", "alvo_brl": 70, "direcao": "abaixo"})
    assert r.status_code == 403
    premium("hist@exemplo.com")
    r = eu.post("/api/fisicas/alertas", headers=H, json={
        "carta_id": "sv03.5-001", "alvo_brl": 70, "direcao": "abaixo"})
    assert r.status_code == 200, r.text
    dados = eu.get("/api/fisicas/historico").json()
    assert dados["alertas"][0]["disparou"] is True  # 60 <= 70


def test_fichario_publico_e_limite(cliente):
    eu = cadastrar("ficha@exemplo.com")
    item(eu, "sv03.5-001", qtd=1, qtd_troca=1)
    r = eu.post("/api/ficharios", headers=H, json={
        "titulo": "Meu 151", "expansao_id": "sv03.5"})
    assert r.status_code == 200, r.text
    token = r.json()["fichario"]["token"]
    publico = cliente.get(f"/api/ficharios/publico/{token}").json()
    assert publico["titulo"] == "Meu 151"
    assert publico["itens"]["sv03.5-001"]["qtd"] == 1
    assert len(publico["expansao"]["cartas"]) == 3
    assert "ficha@exemplo.com" not in str(publico)
    # Grátis: só 1.
    r = eu.post("/api/ficharios", headers=H, json={
        "titulo": "Outro", "expansao_id": "sv03.5"})
    assert r.status_code == 403
    premium("ficha@exemplo.com")
    assert eu.post("/api/ficharios", headers=H, json={
        "titulo": "Outro", "expansao_id": "sv03.5"}).status_code == 200
    assert cliente.get("/api/ficharios/publico/nao-existe").status_code == 404


def test_sacola_fluxo_e_status(cliente):
    dono = cadastrar("sacola-dono@exemplo.com")
    item(dono, "sv03.5-001", qtd=2, qtd_troca=1)
    item(dono, "sv03.5-002", qtd=2, qtd_troca=1)
    o1 = dono.post("/api/trocas", headers=H,
                   json={"carta_id": "sv03.5-001", "qtd": 1}).json()["oferta"]
    o2 = dono.post("/api/trocas", headers=H,
                   json={"carta_id": "sv03.5-002", "qtd": 1}).json()["oferta"]
    eu = cadastrar("sacola-eu@exemplo.com")
    r = eu.post("/api/trocas/sacola", headers=H, json={
        "oferta_ids": [o1["id"], o2["id"]],
        "ofereco": [{"carta_id": "sv03.5-003", "qtd": 1}],
        "mensagem": "topa as duas?"})
    assert r.status_code == 200, r.text
    sacola_id = r.json()["sacola"]["id"]
    # Duplicada aberta com a mesma pessoa: conflito.
    assert eu.post("/api/trocas/sacola", headers=H, json={
        "oferta_ids": [o1["id"]],
        "ofereco": [{"carta_id": "sv03.5-003", "qtd": 1}]}).status_code == 409
    recebidas = dono.get("/api/trocas/sacolas").json()["sacolas"]
    assert recebidas[0]["recebida"] is True
    assert len(recebidas[0]["quero"]) == 2
    # Quem propôs não aceita a própria sacola.
    assert eu.post(f"/api/trocas/sacolas/{sacola_id}/responder",
                   headers=H, json={"status": "aceita"}).status_code == 409
    r = dono.post(f"/api/trocas/sacolas/{sacola_id}/responder",
                  headers=H, json={"status": "em_negociacao"})
    assert r.json()["sacola"]["status"] == "em_negociacao"
    r = dono.post(f"/api/trocas/sacolas/{sacola_id}/responder",
                  headers=H, json={"status": "aceita"})
    assert r.json()["sacola"]["status"] == "aceita"


def test_limite_ofertas_gratis(cliente):
    eu = cadastrar("limite@exemplo.com")
    for i in range(6):
        carta_id = f"sv03.5-00{(i % 3) + 1}"
        item(eu, carta_id, qtd=10, qtd_troca=10)
    # 5 ofertas ativas ok (republicando a mesma carta com qtd menor)
    for _ in range(5):
        r = eu.post("/api/trocas", headers=H,
                    json={"carta_id": "sv03.5-001", "qtd": 1})
        assert r.status_code == 200, r.text
    r = eu.post("/api/trocas", headers=H,
                json={"carta_id": "sv03.5-001", "qtd": 1})
    assert r.status_code == 422 and "5 ofertas" in r.json()["detail"]
    premium("limite@exemplo.com")
    assert eu.post("/api/trocas", headers=H,
                   json={"carta_id": "sv03.5-001", "qtd": 1}).status_code == 200


def test_pokedex_especies(cliente):
    eu = cadastrar("dex@exemplo.com")
    item(eu, "sv03.5-001", qtd=3)
    item(eu, "sv03.5-002", qtd=1)
    dados = eu.get("/api/fisicas/pokedex").json()
    assert dados["registradas"] == 2
    assert [e["dex"] for e in dados["especies"]] == [1, 2]
    assert dados["total_referencia"] == 1025


def test_deck_quanto_falta_e_wishlist(cliente):
    eu = cadastrar("deck@exemplo.com")
    item(eu, "sv03.5-001", qtd=2)
    texto = ("Pokémon: 7\n4 Bulbasaur MEW 1\n2 Ivysaur sv03.5-002\n"
             "1 Carta Inexistente XYZ 999\n")
    dados = eu.post("/api/fisicas/deck", headers=H,
                    json={"texto": texto}).json()
    linhas = {l["nome"]: l for l in dados["linhas"]}
    assert linhas["Bulbasaur"]["tenho"] == 2
    assert linhas["Bulbasaur"]["faltam"] == 2
    assert linhas["Bulbasaur"]["custo_faltante_brl"] == 120.0
    assert linhas["Ivysaur"]["faltam"] == 2
    assert dados["custo_faltante_brl"] == 220.0
    r = eu.post("/api/fisicas/deck/wishlist", headers=H,
                json={"carta_ids": ["sv03.5-001", "sv03.5-002"]})
    assert r.json()["adicionadas"] == 2
    colecao = eu.get("/api/fisicas/colecao").json()["itens"]
    assert all(i["wish"] for i in colecao)


def test_excluir_conta_limpa_extras(cliente):
    eu = cadastrar("some@exemplo.com")
    eu.put("/api/perfil/local", headers=H,
           json={"cidade": "Rio de Janeiro", "uf": "RJ"})
    eu.post("/api/ficharios", headers=H,
            json={"titulo": "X", "expansao_id": "sv03.5"})
    r = eu.post("/api/excluir-conta", headers=H,
                json={"email": "some@exemplo.com", "senha": "senha-forte-123"})
    assert r.status_code == 200, r.text
    conn = contas.conectar()
    for tabela in ("perfil_local", "ficharios"):
        assert conn.execute(
            f"SELECT COUNT(*) AS n FROM {tabela}").fetchone()["n"] == 0
    conn.close()
