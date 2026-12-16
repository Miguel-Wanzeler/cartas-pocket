"""Cartas físicas: catálogo TCGdex (pt, fallback en), preço e câmbio.

- Catálogo: GET https://api.tcgdex.net/v2/pt/sets lista TODAS as
  expansões, inclusive as do TCG Pocket (A1, B2...). As do Pocket são
  excluídas pelos ids da série tcgp (cacheados); sem essa lista, cai
  para o padrão de id do Pocket (letra+ dígito, ex.: A1a, P-A).
- Raridade da expansão: GraphQL da TCGdex (mesmo padrão do Pocket),
  uma chamada por set. A busca usa o REST (cards?name= / localId=),
  que faz substring em pt/en; o GraphQL só filtra por igualdade e só
  em inglês, então não serve para buscar por pedaço do nome.
- Preço: detalhe em inglês traz pricing.cardmarket (EUR, trend) e
  pricing.tcgplayer (USD, marketPrice por variante), com `updated`.
  Cache em disco de 24h, reusando o ClienteTCGdex (stale se cair).
- Câmbio: Frankfurter (api.frankfurter.dev, sem chave), cache 24h.
  Sem taxa real (API fora, sem cache e sem env CAMBIO_EUR_BRL /
  CAMBIO_USD_BRL), o BRL é null — nunca inventamos taxa.
- Coleção física no mesmo SQLite das contas (colecao_fisica), chave
  composta (usuário, carta, condição, idioma).
"""
from __future__ import annotations

import hashlib
import os
import re
import threading
import time
import unicodedata

import httpx

from backend import contas
from backend.tcgdex import (ClienteTCGdex, TCGdexIndisponivel,
                            URL_GRAPHQL, arte_expansao as _arte_expansao)

BASE_PT = "https://api.tcgdex.net/v2/pt"
BASE_EN = "https://api.tcgdex.net/v2/en"
BASE_POCKET = "https://api.tcgdex.net/v2/pt-br"
URL_CAMBIO = "https://api.frankfurter.dev/v2/rates"

CONDICOES = ("NM", "SP", "MP", "HP")
IDIOMAS = {"pt", "pt-br", "en", "en-us", "jp", "ja", "es", "fr", "de",
           "it", "ko", "zh", "zh-tw", "id", "th"}

_SET_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.-]{0,19}$")
_CARTA_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.]{0,19}-[A-Za-z0-9]{1,12}$")
_POCKET_RE = re.compile(r"^([A-Z]\d[a-z]?|P-A)$")

# Verificado em produção em 2026-12-15 (relatório de imagens): a fonte
# declara cartas mas retorna zero (vazias) ou retorna cartas sem
# nenhuma arte publicada (sem_arte). A lista principal esconde as
# vazias e as sem arte (com nota de quantas ficaram fora; a busca
# continua achando as cartas); a página da expansão continua
# acessível direto e o aviso lá é
# calculado das cartas reais. Rever na revisão semanal: quando a
# TCGdex publicar, tirar daqui.
_EXPANSOES_VAZIAS_FONTE = {"wp", "jumbo", "sp", "rc"}
_EXPANSOES_SEM_ARTE_FONTE = {
    # Cobertas pelo fallback pokemontcg.io (abaixo) saíram daqui em
    # 2026-12-15: galerias TG/GG, Shiny Vault, Dragon Majesty, EX
    # trainer kits, McDonald's 2011/12/16/19/21/22 e energias SV.
    "mep", "mfb", "30th-c",
    # Trainer kits: conferidos um a um em 2026-12-15 (pt+en
    # mesclados) — os 20 retornam cartas e nenhuma imagem, ex.
    # tk-xy-su 30/30 sem arte. Sem fallback de idioma que resolva:
    # a arte simplesmente não foi publicada na TCGdex.
    "tk-dp-m", "tk-dp-l", "tk-hs-r", "tk-hs-g",
    "tk-bw-e", "tk-bw-z", "tk-xy-sy", "tk-xy-n",
    "tk-xy-w", "tk-xy-b", "tk-xy-latia", "tk-xy-latio",
    "tk-xy-p", "tk-xy-su", "tk-sm-l", "tk-sm-r",
    # Auditoria completa 2026-12-15 (todas as 206 físicas): estas
    # também retornam 100% das cartas sem imagem na fonte.
    "cel25cc", "mee", "miscp", "bog", "ex5.5", "exu",
    "xya", "2014xy", "2015xy",
    "2017sm", "2018sm",
    "2023sv", "2024sv",
}


# Fallback de imagem (2026-12-15): onde a TCGdex não publicou a
# arte, a CDN pública do Pokémon TCG API (images.pokemontcg.io, a
# mesma que a API entrega no campo images) tem a carta em inglês.
# Mapa TCGdex -> pokemontcg.io conferido carta a carta (HEAD/GET
# parcial em todas as lacunas): ~699 cartas recuperadas, ex.
# Aquapolis 32/40, Skyridge 32/32, galerias 190/190, promos SM
# 67/67. Só entra onde a TCGdex não tem imagem; URL que falhar cai
# no placeholder honesto da tela. Sem chamada à API em runtime (a
# API foi descontinuada, sem cadastros novos e com desligamento
# anunciado para 2027-03-01; a CDN de imagens é hotlink direto).
# Arte continua © Nintendo/Creatures/GAME FREAK/TPC, igual à da
# TCGdex — fan app sem afiliação, crédito na Privacidade/Termos.
_MAPA_IMAGEM_FALLBACK = {
    "ecard2": "ecard2", "ecard3": "ecard3",
    "tk-ex-latia": "tk1a", "tk-ex-latio": "tk1b",
    "tk-ex-p": "tk2a", "tk-ex-m": "tk2b",
    "swsh9tg": "swsh9tg", "swsh10tg": "swsh10tg",
    "swsh11tg": "swsh11tg", "swsh12tg": "swsh12tg",
    "swsh12.5gg": "swsh12pt5gg", "swsh4.5sv": "swsh45sv",
    "sm7.5": "sm75", "sve": "sve",
    "2011bw": "mcd11", "2012bw": "mcd12", "2016xy": "mcd16",
    "2019sm": "mcd19", "2021swsh": "mcd21", "2022swsh": "mcd22",
    "smp": "smp", "svp": "svp", "swshp": "swshp",
    "xyp": "xyp", "bwp": "bwp",
}
# Prefixos cuja numeração mantém zeros à esquerda na CDN (TG01,
# GG01, SV001); nos demais, H01 -> H1 e 085 -> 85.
_NUMERO_COM_PADDING = re.compile(r"^(TG|GG|SV)\d+$")
_NUMERO_CARTA = re.compile(r"^([A-Za-z]*)0*(\d+)$")


def imagem_fallback(set_id: str, local_id) -> tuple[str | None, str | None]:
    """(grande, pequena) na CDN pokemontcg.io ou (None, None).

    Só para expansões do mapa validado; variante com letra no fim
    (ex.: Aquapolis 50a/50b) não existe lá e fica sem fallback."""
    destino = _MAPA_IMAGEM_FALLBACK.get(set_id or "")
    numero = str(local_id or "").strip()
    if not destino or not numero:
        return None, None
    if not _NUMERO_COM_PADDING.match(numero):
        m = _NUMERO_CARTA.match(numero)
        if not m:
            return None, None
        numero = f"{m.group(1)}{int(m.group(2))}"
    base = f"https://images.pokemontcg.io/{destino}/{numero}"
    return f"{base}_hires.png", f"{base}.png"


class FisicaNaoEncontrada(Exception):
    """Expansão/carta não existe na TCGdex (ou é do Pocket)."""


def set_id_valido(set_id: str) -> bool:
    return bool(_SET_RE.match(set_id or "")) and ".." not in set_id \
        and not set_id.endswith((".", "-"))


def carta_id_valido(carta_id: str) -> bool:
    if not _CARTA_RE.match(carta_id or "") or ".." in carta_id:
        return False
    return not carta_id.rsplit("-", 1)[0].endswith(".")


def condicao_valida(condicao: str) -> bool:
    return (condicao or "").strip().upper() in CONDICOES


def idioma_valido(idioma: str) -> bool:
    return (idioma or "").strip().lower() in IDIOMAS


def _normalizar(texto) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", str(texto or ""))
                   if not unicodedata.combining(c)).lower().strip()


def _numero(valor):
    try:
        numero = float(valor)
    except (TypeError, ValueError):
        return None
    return numero if numero > 0 else None


class ClienteFisicas(ClienteTCGdex):
    """Catálogo + preço + câmbio, com o cache em disco do Pocket."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Memo de 1h: sem isto, câmbio/ids-Pocket fora do ar (sem cache
        # em disco) seriam tentados de novo a cada carta de um valor
        # ou listagem de trocas.
        self._memo_cambio: tuple[float, dict] | None = None
        self._memo_ids_pocket: tuple[float, set, bool] | None = None

    # -- fontes brutas -------------------------------------------------
    def _get_json(self, url: str, params: dict | None = None):
        with self._http() as cliente:
            resposta = cliente.get(url, params=params)
            if resposta.status_code == 404:
                return None  # não existe: distinto de "API fora do ar"
            resposta.raise_for_status()
            return resposta.json()

    def _ids_pocket(self) -> tuple[set, bool]:
        if self._memo_ids_pocket and \
                time.time() - self._memo_ids_pocket[0] < 3600:
            return set(self._memo_ids_pocket[1]), self._memo_ids_pocket[2]
        resultado = self._ids_pocket_sem_memo()
        self._memo_ids_pocket = (time.time(), set(resultado[0]), resultado[1])
        return resultado

    def _ids_pocket_sem_memo(self) -> tuple[set, bool]:
        def requisicao():
            bruto = self._get_json(f"{BASE_POCKET}/series/tcgp")
            return [s.get("id") for s in (bruto or {}).get("sets", [])
                    if s.get("id")]
        try:
            ids, stale = self._buscar("fisica-ids-pocket", requisicao,
                                      validar=bool)
            return set(ids), stale
        except TCGdexIndisponivel:
            return set(), True  # fallback: padrão de id em _eh_pocket

    def _eh_pocket(self, set_id: str, ids_pocket: set) -> bool:
        return set_id in ids_pocket or bool(_POCKET_RE.match(set_id or ""))

    # -- expansões -----------------------------------------------------
    def expansoes(self) -> tuple[list[dict], bool]:
        listas, stale = {}, False
        for idioma, base in (("pt", BASE_PT), ("en", BASE_EN)):
            try:
                bruto, stale_idioma = self._buscar(
                    f"fisica-sets-{idioma}",
                    lambda base=base: self._get_json(f"{base}/sets"),
                    validar=lambda d: isinstance(d, list) and bool(d))
                listas[idioma] = bruto
                stale = stale or stale_idioma
            except TCGdexIndisponivel:
                listas[idioma] = []
        if not listas["pt"] and not listas["en"]:
            raise TCGdexIndisponivel("lista de expansões físicas indisponível")
        ids_pocket, stale_pocket = self._ids_pocket()
        por_id: dict[str, dict] = {}
        ordem: list[str] = []
        # Inglês primeiro (base), português por cima: nome/logo em pt
        # quando existem, inglês como fallback nas expansões novas.
        for idioma in ("en", "pt"):
            for s in listas[idioma]:
                set_id = s.get("id")
                if not set_id or self._eh_pocket(set_id, ids_pocket):
                    continue
                if set_id not in por_id:
                    por_id[set_id] = {}
                    ordem.append(set_id)
                atual = por_id[set_id]
                contagem = s.get("cardCount") or {}
                atual.update({
                    "id": set_id,
                    "nome": (s.get("name") or "").strip() or atual.get("nome"),
                    "idioma_nome": idioma if s.get("name") else atual.get("idioma_nome"),
                    "logo": _arte_expansao(s.get("logo")) or atual.get("logo"),
                    "simbolo": _arte_expansao(s.get("symbol")) or atual.get("simbolo"),
                    "total_cartas": max(contagem.get("total") or 0,
                                        atual.get("total_cartas") or 0),
                    "oficiais": max(contagem.get("official") or 0,
                                    atual.get("oficiais") or 0),
                    "arte": ("vazia" if set_id in _EXPANSOES_VAZIAS_FONTE
                             else "sem_arte"
                             if set_id in _EXPANSOES_SEM_ARTE_FONTE else None),
                })
        # Ordem da fonte (cronológica): pt manda; só-en entram no fim.
        ordem_pt = [s.get("id") for s in listas["pt"]
                    if s.get("id") in por_id]
        resto = [i for i in ordem if i not in set(ordem_pt)]
        return [por_id[i] for i in ordem_pt + resto], bool(stale or stale_pocket)

    def expansao(self, set_id: str) -> tuple[dict, bool]:
        if not set_id_valido(set_id):
            raise ValueError("id de expansão inválido")
        ids_pocket, _ = self._ids_pocket()
        if self._eh_pocket(set_id, ids_pocket):
            raise FisicaNaoEncontrada("expansão do TCG Pocket, não física")
        brutos, stale = {}, False
        for idioma, base in (("pt", BASE_PT), ("en", BASE_EN)):
            try:
                bruto, stale_idioma = self._buscar(
                    f"fisica-set-{set_id}-{idioma}",
                    lambda base=base: self._get_json(f"{base}/sets/{set_id}"),
                    validar=lambda d: isinstance(d, dict) and bool(d.get("cards")),
                    ttl_curto=lambda d: 3600 if not d.get("cards") else self.ttl)
                brutos[idioma] = bruto or {}
                stale = stale or stale_idioma
            except TCGdexIndisponivel:
                brutos[idioma] = None
        if brutos["pt"] is None and brutos["en"] is None:
            raise TCGdexIndisponivel("expansão física indisponível")
        if not brutos["pt"] and not brutos["en"]:
            raise FisicaNaoEncontrada("expansão não encontrada na TCGdex")
        pt, en = brutos["pt"] or {}, brutos["en"] or {}
        por_id: dict[str, dict] = {}
        for c in en.get("cards") or []:
            por_id[c.get("id")] = dict(c)
        for c in pt.get("cards") or []:
            base_carta = por_id.get(c.get("id"), {})
            por_id[c.get("id")] = {**base_carta,
                                   **{k: v for k, v in c.items() if v}}
        raridades, stale_rar = self._raridades(set_id)
        cartas = []
        for c in sorted(por_id.values(),
                        key=lambda c: (str(c.get("localId") or ""),
                                       str(c.get("id")))):
            imagem = c.get("image")
            grande, pequena = (f"{imagem}/high.webp", f"{imagem}/low.webp") \
                if imagem else imagem_fallback(set_id, c.get("localId"))
            cartas.append({
                "id": c.get("id"),
                "numero": c.get("localId"),
                "nome": c.get("name"),
                "raridade": raridades.get(c.get("id")),
                "imagem": grande,
                "imagem_pequena": pequena,
            })
        contagem_pt, contagem_en = pt.get("cardCount") or {}, en.get("cardCount") or {}
        resultado = {
            "id": pt.get("id") or en.get("id") or set_id,
            "nome": (pt.get("name") or en.get("name") or "").strip() or None,
            "idioma_nome": "pt" if pt.get("name") else "en",
            "lancamento": pt.get("releaseDate") or en.get("releaseDate"),
            "logo": _arte_expansao(pt.get("logo") or en.get("logo")),
            "simbolo": _arte_expansao(pt.get("symbol") or en.get("symbol")),
            "total_cartas": max(contagem_pt.get("total") or 0,
                                contagem_en.get("total") or 0, len(cartas)),
            "oficiais": max(contagem_pt.get("official") or 0,
                            contagem_en.get("official") or 0),
            "cartas": cartas,
            "sem_imagem": sum(1 for c in cartas if not c["imagem"]),
            "aviso_dados": (
                "Ainda não há imagem publicada de "
                f"{sum(1 for c in cartas if not c['imagem'])} carta(s) "
                "desta expansão; elas aparecem assim que forem publicadas."
                if any(not c["imagem"] for c in cartas) else None),
        }
        return resultado, bool(stale or stale_rar)

    def _raridades(self, set_id: str) -> tuple[dict, bool]:
        def requisicao():
            consulta = (
                '{ cards(filters:{id:"%s-*"}, pagination:{page:1, itemsPerPage:1000})'
                " { id rarity } }" % set_id
            )
            with self._http() as cliente:
                resposta = cliente.post(URL_GRAPHQL, json={"query": consulta})
                resposta.raise_for_status()
                corpo = resposta.json()
                if corpo.get("errors"):
                    raise ValueError("GraphQL TCGdex retornou erro")
                return corpo["data"]["cards"]
        try:
            detalhes, stale = self._buscar(f"fisica-raridades-{set_id}",
                                           requisicao)
        except TCGdexIndisponivel:
            return {}, True  # sem raridade, mas as cartas reais aparecem
        return {d["id"]: d.get("rarity") for d in detalhes
                if isinstance(d, dict) and d.get("id")}, stale

    # -- busca ---------------------------------------------------------
    def buscar(self, q: str, limite: int = 60) -> tuple[list[dict], bool, bool]:
        """(resultados, truncado, stale). Nome (substring pt/en) ou
        número exato (localId) ou id completo da carta. A lista breve
        da TCGdex não traz raridade — ela vem no detalhe/expansão."""
        termo = _normalizar(q)[:60]
        # Operadores do filtro REST (* | :) fora: "name=*" listaria tudo.
        termo_api = re.sub(r"[*|:]", " ", str(q or "")).strip()[:60]
        limite = max(1, min(120, limite))
        if len(termo) < 2 or not termo_api:
            return [], False, False
        chave = "fisica-busca-" + hashlib.sha256(
            f"{termo}|{limite}".encode()).hexdigest()[:24]

        def requisicao():
            achadas: dict[str, dict] = {}
            if carta_id_valido(termo_api):
                for base in (BASE_PT, BASE_EN):
                    carta = self._get_json(f"{base}/cards/{termo_api}")
                    if carta:
                        achadas[carta["id"]] = {**achadas.get(carta["id"], {}),
                                                **{k: v for k, v in carta.items()
                                                   if v and k != "pricing"}}
                return list(achadas.values())
            consultas = []
            for base in (BASE_EN, BASE_PT):  # pt por cima no nome
                consultas.append((base, {"name": termo_api,
                                         "pagination:page": 1,
                                         "pagination:itemsPerPage": limite}))
            if re.fullmatch(r"[A-Za-z0-9]{1,12}", termo_api):
                consultas.append((BASE_PT, {"localId": f"eq:{termo_api}",
                                            "pagination:page": 1,
                                            "pagination:itemsPerPage": limite}))
            erros = 0
            for base, params in consultas:
                try:
                    bruto = self._get_json(f"{base}/cards", params=params)
                except (httpx.HTTPError, ValueError):
                    erros += 1
                    continue
                for c in bruto or []:
                    if isinstance(c, dict) and c.get("id"):
                        achadas[c["id"]] = {**achadas.get(c["id"], {}),
                                            **{k: v for k, v in c.items() if v}}
            if erros == len(consultas):
                raise ValueError("busca TCGdex indisponível")
            return list(achadas.values())

        brutos, stale = self._buscar(
            chave, requisicao,
            ttl_curto=lambda d: 3600 if not d else self.ttl)
        ids_pocket, _ = self._ids_pocket()
        try:
            expansoes, _ = self.expansoes()
            nome_expansao = {e["id"]: e["nome"] for e in expansoes}
        except TCGdexIndisponivel:
            nome_expansao = {}
        resultados = []
        for c in brutos:
            carta_id = c.get("id") or ""
            set_id = carta_id.rsplit("-", 1)[0] if "-" in carta_id else ""
            if self._eh_pocket(set_id, ids_pocket):
                continue
            imagem = c.get("image")
            grande, pequena = (f"{imagem}/high.webp", f"{imagem}/low.webp") \
                if imagem else imagem_fallback(set_id, c.get("localId"))
            resultados.append({
                "id": carta_id,
                "numero": c.get("localId"),
                "nome": c.get("name"),
                "raridade": c.get("rarity"),
                "imagem": grande,
                "imagem_pequena": pequena,
                "expansao_id": set_id or None,
                "expansao": nome_expansao.get(set_id) or set_id or None,
            })
        # Com imagem primeiro: promo sem arte na fonte não abre a busca.
        resultados.sort(key=lambda c: (not c["imagem"],))
        truncado = len(resultados) > limite
        return resultados[:limite], truncado, stale

    # -- câmbio --------------------------------------------------------
    def cambio(self) -> dict:
        """{eur_brl: {taxa, fonte, data}|None, usd_brl: ..., cache_vencido}.
        Frankfurter v2 (sem chave); fallback env; sem taxa = None."""
        if self._memo_cambio and time.time() - self._memo_cambio[0] < 3600:
            return dict(self._memo_cambio[1])
        resultado = self._cambio_sem_memo()
        self._memo_cambio = (time.time(), dict(resultado))
        return resultado

    def _cambio_sem_memo(self) -> dict:
        def requisicao():
            bruto = self._get_json(URL_CAMBIO, params={
                "base": "EUR", "quotes": "BRL,USD"})
            taxas = {}
            if isinstance(bruto, list):  # v2: [{date, base, quote, rate}]
                for linha in bruto:
                    if isinstance(linha, dict) and linha.get("base") == "EUR":
                        taxas[linha.get("quote")] = {
                            "taxa": _numero(linha.get("rate")),
                            "data": linha.get("date")}
            elif isinstance(bruto, dict):  # v1: {date, rates:{BRL, USD}}
                for moeda, taxa in (bruto.get("rates") or {}).items():
                    taxas[moeda] = {"taxa": _numero(taxa),
                                    "data": bruto.get("date")}
            eur_brl = (taxas.get("BRL") or {}).get("taxa")
            eur_usd = (taxas.get("USD") or {}).get("taxa")
            if not eur_brl:
                raise ValueError("Frankfurter sem EUR/BRL")
            resultado = {"eur_brl": {"taxa": eur_brl,
                                     "data": taxas["BRL"].get("data"),
                                     "fonte": "Frankfurter (api.frankfurter.dev)"},
                         "usd_brl": None}
            if eur_usd:
                # USD/BRL derivado das duas taxas EUR da mesma fonte.
                resultado["usd_brl"] = {
                    "taxa": round(eur_brl / eur_usd, 6),
                    "data": taxas["USD"].get("data") or taxas["BRL"].get("data"),
                    "fonte": "Frankfurter (api.frankfurter.dev), "
                             "derivado de EUR/BRL ÷ EUR/USD"}
            return resultado

        try:
            dados, stale = self._buscar("fisica-cambio-v1", requisicao,
                                        validar=lambda d: bool(
                                            (d.get("eur_brl") or {}).get("taxa")))
        except TCGdexIndisponivel:
            dados, stale = {"eur_brl": None, "usd_brl": None}, False
        resultado = {"eur_brl": dados.get("eur_brl"),
                     "usd_brl": dados.get("usd_brl"),
                     "cache_vencido": stale}
        for campo, env in (("eur_brl", "CAMBIO_EUR_BRL"),
                           ("usd_brl", "CAMBIO_USD_BRL")):
            if not resultado[campo]:
                taxa_env = _numero((os.environ.get(env) or "")
                                   .strip().replace(",", "."))
                if taxa_env:
                    resultado[campo] = {
                        "taxa": taxa_env, "data": None,
                        "fonte": f"variável de ambiente {env} (manual)"}
        return resultado

    # -- carta + preço ---------------------------------------------------
    def carta(self, carta_id: str) -> tuple[dict, bool]:
        if not carta_id_valido(carta_id):
            raise ValueError("id de carta inválido")
        set_id = carta_id.rsplit("-", 1)[0]
        ids_pocket, _ = self._ids_pocket()
        if self._eh_pocket(set_id, ids_pocket):
            raise FisicaNaoEncontrada("carta do TCG Pocket, não física")
        brutos, stale = {}, False
        for idioma, base in (("pt", BASE_PT), ("en", BASE_EN)):
            try:
                bruto, stale_idioma = self._buscar(
                    f"fisica-carta-{carta_id}-{idioma}",
                    lambda base=base: self._get_json(f"{base}/cards/{carta_id}"),
                    validar=lambda d: isinstance(d, dict) and bool(d.get("id")))
                brutos[idioma] = bruto or {}
                stale = stale or stale_idioma
            except TCGdexIndisponivel:
                brutos[idioma] = None
        if brutos["pt"] is None and brutos["en"] is None:
            raise TCGdexIndisponivel("carta física indisponível")
        if not brutos["pt"] and not brutos["en"]:
            raise FisicaNaoEncontrada("carta não encontrada na TCGdex")
        pt, en = brutos["pt"] or {}, brutos["en"] or {}
        base = {**en, **{k: v for k, v in pt.items() if v and k != "pricing"}}
        pricing = en.get("pricing") or pt.get("pricing") or {}
        imagem = base.get("image")
        grande, pequena = (f"{imagem}/high.webp", f"{imagem}/low.webp") \
            if imagem else imagem_fallback(set_id, base.get("localId"))
        expansao = base.get("set") or {}
        resultado = {
            "id": base.get("id", carta_id),
            "nome": base.get("name"),
            "numero": base.get("localId"),
            "raridade": base.get("rarity"),
            "categoria": base.get("category"),
            "dex_id": base.get("dexId") or [],
            "hp": base.get("hp"),
            "tipos": base.get("types") or [],
            "ilustrador": base.get("illustrator"),
            "imagem": grande,
            "imagem_pequena": pequena,
            "expansao_id": expansao.get("id") or set_id,
            "expansao": expansao.get("name") or set_id,
            "preco": self._preco(pricing),
        }
        return resultado, stale

    def _preco(self, pricing: dict) -> dict:
        cardmarket = pricing.get("cardmarket") or {}
        tcgplayer = pricing.get("tcgplayer") or {}
        eur = _numero(cardmarket.get("trend")) or _numero(cardmarket.get("avg"))
        eur_campo = "trend" if _numero(cardmarket.get("trend")) else (
            "avg" if eur else None)
        usd, variante = None, None
        for nome_variante in ("normal", "holofoil", "reverse-holofoil",
                              "1st-edition", "unlimited"):
            dados = tcgplayer.get(nome_variante)
            if isinstance(dados, dict) and _numero(dados.get("marketPrice")):
                usd, variante = _numero(dados["marketPrice"]), nome_variante
                break
        if usd is None:  # qualquer outra variante com marketPrice
            for nome_variante, dados in tcgplayer.items():
                if isinstance(dados, dict) and _numero(dados.get("marketPrice")):
                    usd, variante = _numero(dados["marketPrice"]), nome_variante
                    break
        cambio = self.cambio()
        taxa_eur = (cambio["eur_brl"] or {}).get("taxa")
        taxa_usd = (cambio["usd_brl"] or {}).get("taxa")
        brl_cardmarket = round(eur * taxa_eur, 2) if eur and taxa_eur else None
        brl_tcgplayer = round(usd * taxa_usd, 2) if usd and taxa_usd else None
        if brl_cardmarket is not None:
            brl, fonte_brl = brl_cardmarket, "Cardmarket (EUR) × câmbio EUR/BRL"
            atualizado = cardmarket.get("updated")
        elif brl_tcgplayer is not None:
            brl, fonte_brl = brl_tcgplayer, "TCGplayer (USD) × câmbio USD/BRL"
            atualizado = tcgplayer.get("updated")
        else:
            brl, fonte_brl, atualizado = None, None, (
                cardmarket.get("updated") or tcgplayer.get("updated"))
        fontes = []
        if eur:
            fontes.append(f"Cardmarket {eur_campo} (EUR)")
        if usd:
            fontes.append(f"TCGplayer marketPrice {variante} (USD)")
        return {
            "cardmarket_eur": eur,
            "cardmarket_campo": eur_campo,
            "cardmarket_atualizado_em": cardmarket.get("updated"),
            "tcgplayer_usd": usd,
            "tcgplayer_variante": variante,
            "tcgplayer_atualizado_em": tcgplayer.get("updated"),
            "fonte": " + ".join(fontes) if fontes else None,
            "atualizado_em": atualizado,
            "brl_estimado": brl,
            "brl_fonte": fonte_brl,
            "brl_cardmarket": brl_cardmarket,
            "brl_tcgplayer": brl_tcgplayer,
            "cambio": cambio,
            "aviso": "Referência internacional (NM) convertida pelo câmbio; "
                     "não é preço da LigaPokémon nem do mercado brasileiro.",
        }


# -- coleção física (DB) -------------------------------------------------
_preparados: set[str] = set()
_preparar_lock = threading.Lock()


def _conn():
    conn = contas.conectar()
    caminho = str(contas.caminho_db())
    with _preparar_lock:
        if caminho not in _preparados:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS colecao_fisica (
                    usuario_id INTEGER NOT NULL
                        REFERENCES usuarios(id) ON DELETE CASCADE,
                    carta_id TEXT NOT NULL,
                    condicao TEXT NOT NULL DEFAULT 'NM',
                    idioma TEXT NOT NULL DEFAULT 'pt',
                    qtd INTEGER NOT NULL DEFAULT 0,
                    qtd_troca INTEGER NOT NULL DEFAULT 0,
                    wish INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY (usuario_id, carta_id, condicao, idioma)
                )""")
            conn.commit()
            _preparados.add(caminho)
    return conn


def _premium_conn(conn, usuario_id: int) -> bool:
    row = conn.execute("SELECT premium_ate FROM usuarios WHERE id = ?",
                       (usuario_id,)).fetchone()
    return bool(row and row["premium_ate"]
                and row["premium_ate"] > int(time.time()))


def _linha(row) -> dict:
    return {"carta_id": row["carta_id"], "condicao": row["condicao"],
            "idioma": row["idioma"], "qtd": row["qtd"],
            "qtd_troca": row["qtd_troca"], "wish": bool(row["wish"])}


def ler_colecao(usuario_id: int) -> list[dict]:
    conn = _conn()
    try:
        rows = conn.execute(
            "SELECT * FROM colecao_fisica WHERE usuario_id = ? "
            "ORDER BY carta_id, condicao, idioma", (usuario_id,)).fetchall()
        return [_linha(r) for r in rows]
    finally:
        conn.close()


def _gravar_conn(conn, usuario_id, carta_id, condicao, idioma,
                 qtd, qtd_troca, wish) -> None:
    if qtd <= 0 and not wish:
        conn.execute(
            "DELETE FROM colecao_fisica WHERE usuario_id = ? AND carta_id = ? "
            "AND condicao = ? AND idioma = ?",
            (usuario_id, carta_id, condicao, idioma))
    else:
        conn.execute(
            "INSERT INTO colecao_fisica (usuario_id, carta_id, condicao, "
            "idioma, qtd, qtd_troca, wish) VALUES (?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(usuario_id, carta_id, condicao, idioma) DO UPDATE "
            "SET qtd = excluded.qtd, qtd_troca = excluded.qtd_troca, "
            "wish = excluded.wish",
            (usuario_id, carta_id, condicao, idioma, qtd, qtd_troca,
             int(wish)))


def _wish_distintas_conn(conn, usuario_id: int) -> set:
    return {r["carta_id"] for r in conn.execute(
        "SELECT DISTINCT carta_id FROM colecao_fisica "
        "WHERE usuario_id = ? AND wish = 1", (usuario_id,)).fetchall()}


def salvar_item(usuario_id: int, carta_id: str, condicao: str, idioma: str,
                qtd: int, qtd_troca: int, wish: bool) -> None:
    """Levanta contas.LimiteWishlist se o plano grátis estourou
    (conta cartas distintas na wishlist, reaproveitando o limite)."""
    conn = _conn()
    try:
        if wish and not _premium_conn(conn, usuario_id):
            desejadas = _wish_distintas_conn(conn, usuario_id)
            if carta_id not in desejadas \
                    and len(desejadas) >= contas.limite_wishlist():
                raise contas.LimiteWishlist
        _gravar_conn(conn, usuario_id, carta_id, condicao, idioma,
                     qtd, min(qtd_troca, qtd), wish)
        conn.commit()
    finally:
        conn.close()


def mesclar_colecao(usuario_id: int, itens: list[dict]) -> tuple[list[dict], int]:
    """Local → conta sem perder nada: qtd/qtd_troca ficam as maiores,
    wish é OU. Item inválido é ignorado (contado), não derruba o lote.
    Retorna (coleção completa, ignorados)."""
    conn = _conn()
    try:
        atual = {(r["carta_id"], r["condicao"], r["idioma"]): _linha(r)
                 for r in conn.execute(
                     "SELECT * FROM colecao_fisica WHERE usuario_id = ?",
                     (usuario_id,)).fetchall()}
        premium = _premium_conn(conn, usuario_id)
        limite = contas.limite_wishlist()
        desejadas = {k[0] for k, v in atual.items() if v["wish"]}
        ignorados = 0
        for item in itens:
            carta_id = str(item.get("carta_id") or "")
            condicao = str(item.get("condicao") or "NM").strip().upper()
            idioma = str(item.get("idioma") or "pt").strip().lower()
            if not carta_id_valido(carta_id) \
                    or condicao not in CONDICOES or idioma not in IDIOMAS:
                ignorados += 1
                continue
            qtd = max(0, min(999, int(item.get("qtd") or 0)))
            qtd_troca = max(0, min(qtd, int(item.get("qtd_troca") or 0)))
            existente = atual.get((carta_id, condicao, idioma),
                                  {"qtd": 0, "qtd_troca": 0, "wish": False})
            wish = bool(item.get("wish")) or existente["wish"]
            if wish and carta_id not in desejadas and not premium \
                    and len(desejadas) >= limite:
                wish = existente["wish"]  # wishlist grátis cheia: mantém qtd
            if wish:
                desejadas.add(carta_id)
            nova = {"carta_id": carta_id, "condicao": condicao,
                    "idioma": idioma,
                    "qtd": max(qtd, existente["qtd"]),
                    "qtd_troca": max(qtd_troca, existente["qtd_troca"]),
                    "wish": wish}
            nova["qtd_troca"] = min(nova["qtd_troca"], nova["qtd"])
            _gravar_conn(conn, usuario_id, carta_id, condicao, idioma,
                         nova["qtd"], nova["qtd_troca"], wish)
            if nova["qtd"] > 0 or wish:
                atual[(carta_id, condicao, idioma)] = nova
            else:
                atual.pop((carta_id, condicao, idioma), None)
        conn.commit()
        return sorted(atual.values(),
                      key=lambda i: (i["carta_id"], i["condicao"],
                                     i["idioma"])), ignorados
    finally:
        conn.close()
