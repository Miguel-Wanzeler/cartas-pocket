from fastapi.testclient import TestClient
from backend.main import app
c = TestClient(app)
def test_sitemap_publico():
    r = c.get("/sitemap.xml"); assert r.status_code == 200
    assert "application/xml" in r.headers["content-type"]
    for p in ["/fisicas.html", "/trocas.html", "/planos.html"]:
        assert p in r.text
    for p in ["/entrar.html", "/perfil.html", "/colecao.html", "/api/"]:
        assert p not in r.text
def test_robots():
    r = c.get("/robots.txt"); assert r.status_code == 200
    assert "Sitemap:" in r.text and "/sitemap.xml" in r.text
    assert "Disallow: /api/" in r.text
