"""Cliente TCGdex com cache em disco.

Regras:
- Nunca bate na TCGdex a cada visita: respostas ficam em JSON no disco
  (backend/data/cache/) com TTL (padrão 24h).
- Se a API cair e existir cache vencido, serve o cache velho (stale=True).
- Se não houver cache nenhum, levanta TCGdexIndisponivel — a API devolve
  erro honesto, sem inventar carta.

Fontes:
- REST pt-br: lista de expansões e cartas com nome/imagem em português.
  GET https://api.tcgdex.net/v2/pt-br/series/tcgp
  GET https://api.tcgdex.net/v2/pt-br/sets/{id}
- GraphQL: raridade e pacote (booster) de todas as cartas do set numa
  chamada só (a lista REST resumida não traz raridade).
  POST https://api.tcgdex.net/v2/graphql
"""
from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path

import httpx

BASE_REST = "https://api.tcgdex.net/v2/pt-br"
URL_GRAPHQL = "https://api.tcgdex.net/v2/graphql"
TTL_PADRAO = int(os.environ.get("TCGDEX_CACHE_TTL_SEGUNDOS", str(24 * 60 * 60)))
DIR_CACHE_PADRAO = Path(
    os.environ.get("CARTAS_POCKET_CACHE_DIR", Path(__file__).parent / "data" / "cache")
)

_ID_SEGURO = re.compile(r"^[A-Za-z0-9][A-Za-z0-9-]{0,19}$")


class TCGdexIndisponivel(Exception):
    """TCGdex fora do ar e sem cache para servir."""


def id_valido(set_id: str) -> bool:
    return bool(_ID_SEGURO.match(set_id or ""))


class ClienteTCGdex:
    def __init__(self, dir_cache: Path | None = None, ttl: int = TTL_PADRAO,
                 transporte: httpx.BaseTransport | None = None):
        self.dir_cache = Path(dir_cache) if dir_cache else DIR_CACHE_PADRAO
        self.ttl = ttl
        self._transporte = transporte

    # -- cache ---------------------------------------------------------
    def _arquivo(self, chave: str) -> Path:
        seguro = re.sub(r"[^A-Za-z0-9_-]", "_", chave)
        return self.dir_cache / f"{seguro}.json"

    def _ler_cache(self, chave: str) -> tuple[object, float] | None:
        arquivo = self._arquivo(chave)
        try:
            bruto = json.loads(arquivo.read_text(encoding="utf-8"))
            return bruto["dados"], float(bruto["buscado_em"])
        except (OSError, ValueError, KeyError, TypeError):
            return None

    def _gravar_cache(self, chave: str, dados: object) -> None:
        self.dir_cache.mkdir(parents=True, exist_ok=True)
        arquivo = self._arquivo(chave)
        temporario = arquivo.with_suffix(".tmp")
        temporario.write_text(
            json.dumps({"buscado_em": time.time(), "dados": dados}, ensure_ascii=False),
            encoding="utf-8",
        )
        temporario.replace(arquivo)  # troca atômica: nunca cache pela metade

    def _buscar(self, chave: str, requisicao) -> tuple[object, bool]:
        """Retorna (dados, stale). stale=True = cache vencido servido porque a API caiu."""
        cache = self._ler_cache(chave)
        if cache and (time.time() - cache[1]) < self.ttl:
            return cache[0], False
        try:
            dados = requisicao()
        except (httpx.HTTPError, httpx.InvalidURL, ValueError) as erro:
            if cache:
                return cache[0], True
            raise TCGdexIndisponivel(str(erro)) from erro
        self._gravar_cache(chave, dados)
        return dados, False

    def _http(self) -> httpx.Client:
        # Proxy explícito do ambiente, sem trust_env: um NO_PROXY malformado
        # já quebrou o httpx com InvalidURL, e sem proxy a rede pode não sair.
        proxy = os.environ.get("https_proxy") or os.environ.get("HTTPS_PROXY")
        return httpx.Client(timeout=20.0, transport=self._transporte, trust_env=False,
                            proxy=proxy if not self._transporte else None,
                            headers={"User-Agent": "CartasPocket/0.1 (fan app)"})

    # -- endpoints -----------------------------------------------------
    def expansoes(self) -> tuple[list[dict], bool]:
        def requisicao():
            with self._http() as cliente:
                resposta = cliente.get(f"{BASE_REST}/series/tcgp")
                resposta.raise_for_status()
                return resposta.json()

        bruto, stale = self._buscar("series-tcgp", requisicao)
        expansoes = []
        for s in bruto.get("sets", []):
            contagem = s.get("cardCount") or {}
            expansoes.append({
                "id": s.get("id"),
                "nome": s.get("name"),
                "simbolo": s.get("symbol"),
                "total_cartas": contagem.get("total") or 0,
                "oficiais": contagem.get("official") or 0,
            })
        return expansoes, stale

    def expansao(self, set_id: str) -> tuple[dict, bool]:
        if not id_valido(set_id):
            raise ValueError("id de expansão inválido")

        def requisicao_set():
            with self._http() as cliente:
                resposta = cliente.get(f"{BASE_REST}/sets/{set_id}")
                resposta.raise_for_status()
                return resposta.json()

        def requisicao_raridades():
            consulta = (
                '{ cards(filters:{id:"%s-*"}, pagination:{page:1, itemsPerPage:1000})'
                " { id rarity boosters { id name } } }" % set_id
            )
            with self._http() as cliente:
                resposta = cliente.post(URL_GRAPHQL, json={"query": consulta})
                resposta.raise_for_status()
                corpo = resposta.json()
                if corpo.get("errors"):
                    raise ValueError("GraphQL TCGdex retornou erro")
                return corpo["data"]["cards"]

        bruto, stale_set = self._buscar(f"set-{set_id}", requisicao_set)
        try:
            detalhes, stale_rar = self._buscar(f"raridades-{set_id}", requisicao_raridades)
        except TCGdexIndisponivel:
            detalhes, stale_rar = [], True  # sem raridade, mas cartas reais aparecem
        por_id = {d["id"]: d for d in detalhes if isinstance(d, dict) and d.get("id")}

        cartas = []
        for c in bruto.get("cards", []):
            detalhe = por_id.get(c.get("id"), {})
            imagem = c.get("image")
            cartas.append({
                "id": c.get("id"),
                "numero": c.get("localId"),
                "nome": c.get("name"),
                "raridade": detalhe.get("rarity"),
                "pacotes": [b.get("name") for b in detalhe.get("boosters") or []],
                # A TCGdex serve a imagem sem extensão; /high.webp é a versão grande.
                "imagem": f"{imagem}/high.webp" if imagem else None,
                "imagem_pequena": f"{imagem}/low.webp" if imagem else None,
            })
        contagem = bruto.get("cardCount") or {}
        resultado = {
            "id": bruto.get("id", set_id),
            "nome": bruto.get("name"),
            "lancamento": bruto.get("releaseDate"),
            "simbolo": bruto.get("symbol"),
            "total_cartas": contagem.get("total") or len(cartas),
            "pacotes": [b.get("name") for b in bruto.get("boosters") or []],
            "cartas": cartas,
        }
        return resultado, bool(stale_set or stale_rar)
