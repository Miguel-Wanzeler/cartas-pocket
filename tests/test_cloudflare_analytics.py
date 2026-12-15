"""Cloudflare Web Analytics: beacon em todas as páginas + CSP sem wildcard."""
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import backend.main as main

RAIZ = Path(__file__).resolve().parent.parent
SNIPPET = (
    "<!-- Cloudflare Web Analytics -->"
    "<script defer src='https://static.cloudflareinsights.com/beacon.min.js' "
    "data-cf-beacon='{\"token\": \"b46cae673f094b97972b31346b4e87b3\"}'></script>"
)


@pytest.fixture()
def cliente(tmp_path, monkeypatch):
    monkeypatch.setenv("CARTAS_POCKET_DB", str(tmp_path / "teste.db"))
    main._hits.clear()
    return TestClient(main.app)


def test_beacon_em_todas_as_paginas_html():
    paginas = sorted((RAIZ / "frontend").glob("*.html"))
    assert paginas, "nenhuma página HTML encontrada"
    for pagina in paginas:
        html = pagina.read_text(encoding="utf-8")
        assert html.count(SNIPPET) == 1, pagina.name


def test_csp_libera_so_o_beacon(cliente):
    csp = cliente.get("/api/saude").headers["content-security-policy"]
    assert ("script-src 'self' "
            "https://static.cloudflareinsights.com/beacon.min.js") in csp
    assert "connect-src 'self' https://cloudflareinsights.com" in csp
    # Sem wildcard: nada de liberar o domínio inteiro no script-src.
    assert "script-src 'self' https://static.cloudflareinsights.com;" not in csp
    assert "*.cloudflareinsights.com" not in csp


def test_privacidade_menciona_analytics_sem_cookies():
    html = (RAIZ / "frontend" / "privacidade.html").read_text(encoding="utf-8")
    assert "Cloudflare Web Analytics" in html
    assert "não usa cookies" in html
