"""Ferramentas do colecionador: match perto, histórico de preço,
fichário compartilhável, sacola de negociação e alertas.

Mesmo SQLite das contas. Privacidade: localização é só cidade/UF
declarada pelo usuário (nunca GPS/endereço); listagens nunca expõem
e-mail. Histórico de preço começa quando o snapshot é tirado — sem
passado inventado.
"""
from __future__ import annotations

import hashlib
import re
import secrets
import threading
import time
import unicodedata
from datetime import date, timedelta

from backend import contas, fisicas

UFS = {"AC", "AL", "AP", "AM", "BA", "CE", "DF", "ES", "GO", "MA", "MT",
       "MS", "MG", "PA", "PB", "PR", "PE", "PI", "RJ", "RN", "RS", "RO",
       "RR", "SC", "SP", "SE", "TO"}
LIMITE_OFERTAS_GRATIS = 5
# Troca de cidade declarada: 1x a cada 30 dias. Sem isto, grátis
# "viajava" trocando a cidade pra ver match do Brasil todo.
COOLDOWN_CIDADE_SEGUNDOS = 30 * 86400
STATUS_SACOLA = ("pendente", "em_negociacao", "aceita", "recusada",
                 "encerrada")

_preparados: set[str] = set()
_preparar_lock = threading.Lock()


class ExtraInvalido(Exception):
    """Regra de negócio violada (mensagem pronta para o usuário)."""


class ExtraNaoEncontrado(Exception):
    pass


def normalizar(texto) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", str(texto or ""))
                   if not unicodedata.combining(c)).lower().strip()


def _conn():
    conn = contas.conectar()
    caminho = str(contas.caminho_db())
    with _preparar_lock:
        if caminho not in _preparados:
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS perfil_local (
                    usuario_id INTEGER PRIMARY KEY
                        REFERENCES usuarios(id) ON DELETE CASCADE,
                    cidade TEXT NOT NULL DEFAULT '',
                    uf TEXT NOT NULL DEFAULT ''
                );
                CREATE TABLE IF NOT EXISTS historico_precos (
                    carta_id TEXT NOT NULL,
                    dia TEXT NOT NULL,
                    brl REAL NOT NULL,
                    fonte TEXT,
                    PRIMARY KEY (carta_id, dia)
                );
                CREATE TABLE IF NOT EXISTS alertas_preco (
                    id INTEGER PRIMARY KEY,
                    usuario_id INTEGER NOT NULL
                        REFERENCES usuarios(id) ON DELETE CASCADE,
                    carta_id TEXT NOT NULL,
                    alvo_brl REAL NOT NULL,
                    direcao TEXT NOT NULL DEFAULT 'abaixo'
                        CHECK (direcao IN ('abaixo', 'acima')),
                    criado_em INTEGER NOT NULL,
                    UNIQUE (usuario_id, carta_id, direcao)
                );
                CREATE TABLE IF NOT EXISTS ficharios (
                    id INTEGER PRIMARY KEY,
                    token TEXT NOT NULL UNIQUE,
                    usuario_id INTEGER NOT NULL
                        REFERENCES usuarios(id) ON DELETE CASCADE,
                    titulo TEXT NOT NULL DEFAULT 'Meu fichário',
                    expansao_id TEXT NOT NULL,
                    publico INTEGER NOT NULL DEFAULT 1,
                    criado_em INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS sacolas (
                    id INTEGER PRIMARY KEY,
                    de_usuario INTEGER NOT NULL
                        REFERENCES usuarios(id) ON DELETE CASCADE,
                    dono_id INTEGER NOT NULL
                        REFERENCES usuarios(id) ON DELETE CASCADE,
                    mensagem TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'pendente',
                    criado_em INTEGER NOT NULL,
                    atualizado_em INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS sacola_itens (
                    sacola_id INTEGER NOT NULL
                        REFERENCES sacolas(id) ON DELETE CASCADE,
                    lado TEXT NOT NULL CHECK (lado IN ('quero', 'ofereco')),
                    carta_id TEXT NOT NULL,
                    qtd INTEGER NOT NULL DEFAULT 1,
                    oferta_id INTEGER,
                    PRIMARY KEY (sacola_id, lado, carta_id)
                );
            """)
            colunas_local = {c["name"] for c in conn.execute(
                "PRAGMA table_info(perfil_local)")}
            if "atualizado_em" not in colunas_local:
                conn.execute("ALTER TABLE perfil_local ADD COLUMN "
                             "atualizado_em INTEGER")
            colunas_f = {c["name"] for c in conn.execute(
                "PRAGMA table_info(ficharios)")}
            if "token_eh_hash" not in colunas_f:
                conn.execute("ALTER TABLE ficharios ADD COLUMN "
                             "token_eh_hash INTEGER NOT NULL DEFAULT 0")
            # Migração: token de fichário antigo em texto puro vira
            # SHA-256 no banco (link antigo continua funcionando: a
            # consulta pública hasheia o token apresentado).
            for r in conn.execute(
                    "SELECT id, token FROM ficharios "
                    "WHERE token_eh_hash = 0").fetchall():
                conn.execute(
                    "UPDATE ficharios SET token = ?, token_eh_hash = 1 "
                    "WHERE id = ?",
                    (hashlib.sha256(r["token"].encode()).hexdigest(),
                     r["id"]))
            conn.commit()
            _preparados.add(caminho)
    return conn


def _premium_conn(conn, usuario_id: int) -> bool:
    row = conn.execute("SELECT premium_ate FROM usuarios WHERE id = ?",
                       (usuario_id,)).fetchone()
    return bool(row and row["premium_ate"]
                and row["premium_ate"] > int(time.time()))


# -- cidade/UF + match ---------------------------------------------------
def definir_local(usuario_id: int, cidade: str, uf: str) -> dict:
    cidade = " ".join(str(cidade or "").split())[:60]
    # Cidade/UF aparece para outros colecionadores no match: só nome
    # de cidade de verdade, nunca contato/endereço disfarçado.
    if cidade and not re.fullmatch(r"[A-Za-zÀ-ÿ' .-]+", cidade):
        raise ExtraInvalido(
            "Cidade inválida: escreve só o nome da cidade (sem "
            "número, e-mail, telefone ou endereço).")
    uf = str(uf or "").strip().upper()
    if uf and uf not in UFS:
        raise ExtraInvalido("UF inválida. Usa a sigla do estado, ex.: RJ.")
    if cidade and not uf:
        raise ExtraInvalido("Escolhe também o estado (UF) da tua cidade.")
    conn = _conn()
    try:
        atual = conn.execute(
            "SELECT cidade, uf, atualizado_em FROM perfil_local "
            "WHERE usuario_id = ?", (usuario_id,)).fetchone()
        if atual and (atual["cidade"], atual["uf"]) == (cidade, uf):
            return {"cidade": cidade, "uf": uf}
        agora = int(time.time())
        if atual and atual["atualizado_em"] and \
                agora - atual["atualizado_em"] < COOLDOWN_CIDADE_SEGUNDOS:
            dias = (COOLDOWN_CIDADE_SEGUNDOS
                    - (agora - atual["atualizado_em"])) // 86400 + 1
            raise ExtraInvalido(
                "Cidade declarada só muda a cada 30 dias (pra match "
                f"perto ser de verdade). Tenta de novo em {dias} dia(s) "
                "ou confere se digitou certo.")
        conn.execute(
            "INSERT INTO perfil_local (usuario_id, cidade, uf, "
            "atualizado_em) VALUES (?, ?, ?, ?) "
            "ON CONFLICT(usuario_id) DO UPDATE SET cidade = excluded.cidade, "
            "uf = excluded.uf, atualizado_em = excluded.atualizado_em",
            (usuario_id, cidade, uf, agora))
        conn.commit()
        return {"cidade": cidade, "uf": uf}
    finally:
        conn.close()


def ler_local(usuario_id: int) -> dict:
    conn = _conn()
    try:
        row = conn.execute(
            "SELECT cidade, uf FROM perfil_local WHERE usuario_id = ?",
            (usuario_id,)).fetchone()
        return {"cidade": row["cidade"] if row else "",
                "uf": row["uf"] if row else ""}
    finally:
        conn.close()


def matches(usuario_id: int) -> dict:
    """Ofertas ativas de outros com carta da minha wishlist física.
    Grátis: só mesma cidade/UF declarada. Premium: Brasil todo.
    Sem cidade declarada, grátis não tem como filtrar perto — avisa."""
    fisicas.ler_colecao(usuario_id)  # garante tabela da coleção
    from backend import trocas
    trocas.listar_ativas(1)  # garante tabela de ofertas
    conn = _conn()
    try:
        premium = _premium_conn(conn, usuario_id)
        local = conn.execute(
            "SELECT cidade, uf FROM perfil_local WHERE usuario_id = ?",
            (usuario_id,)).fetchone()
        cidade = local["cidade"] if local else ""
        uf = local["uf"] if local else ""
        rows = conn.execute("""
            SELECT o.*, pl.cidade AS dono_cidade, pl.uf AS dono_uf,
                   (u.premium_ate IS NOT NULL AND u.premium_ate > ?)
                       AS dono_premium,
                   ROW_NUMBER() OVER (
                       PARTITION BY o.usuario_id
                       ORDER BY o.criado_em DESC, o.id DESC) AS posicao
            FROM ofertas o
            JOIN usuarios u ON u.id = o.usuario_id
            JOIN colecao_fisica cf
              ON cf.carta_id = o.carta_id AND cf.usuario_id = ?
             AND cf.wish = 1
            LEFT JOIN perfil_local pl ON pl.usuario_id = o.usuario_id
            WHERE o.ativo = 1 AND o.usuario_id != ?
            ORDER BY o.criado_em DESC, o.id DESC LIMIT 200
        """, (int(time.time()), usuario_id, usuario_id)).fetchall()
        rows = [r for r in rows if r["dono_premium"]
                or r["posicao"] <= LIMITE_OFERTAS_GRATIS][:100]
        resultado, fora = [], 0
        for r in rows:
            perto = bool(cidade and uf and r["dono_uf"] == uf
                         and normalizar(r["dono_cidade"]) == normalizar(cidade))
            mesmo_estado = bool(uf and r["dono_uf"] == uf)
            if not premium and not perto:
                fora += 1
                continue
            resultado.append({
                "oferta_id": r["id"], "carta_id": r["carta_id"],
                "qtd": r["qtd"], "condicao": r["condicao"],
                "idioma": r["idioma"], "procura_texto": r["procura_texto"],
                "criado_em": r["criado_em"],
                # Cidade exata só quando é a MESMA do usuário (perto);
                # senão só a UF — localização alheia não vira vitrine.
                "cidade": (r["dono_cidade"] or "") if perto else "",
                "uf": r["dono_uf"] or "",
                "dono_premium": bool(r["dono_premium"]),
                "perto": perto, "mesmo_estado": mesmo_estado,
            })
        return {"matches": resultado, "premium": premium,
                "minha_cidade": cidade, "minha_uf": uf,
                "fora_da_cidade": fora if not premium else 0,
                "aviso": ("Match = oferta ativa de outra pessoa com carta "
                          "da tua wishlist. Localização é só cidade/UF "
                          "declarada, nunca GPS nem endereço."
                          + ("" if premium else
                             " No grátis, só mesma cidade; Premium vê o "
                             "Brasil todo."))}
    finally:
        conn.close()


# -- histórico de preço ----------------------------------------------------
def registrar_snapshot(precos: dict, dia: str | None = None) -> int:
    """precos: {carta_id: (brl, fonte)}. Um registro por carta/dia;
    repetir no mesmo dia atualiza (preço do dia é o último lido)."""
    dia = dia or date.today().isoformat()
    conn = _conn()
    try:
        gravados = 0
        for carta_id, (brl, fonte) in precos.items():
            if brl is None or not fisicas.carta_id_valido(carta_id):
                continue
            conn.execute(
                "INSERT INTO historico_precos (carta_id, dia, brl, fonte) "
                "VALUES (?, ?, ?, ?) ON CONFLICT(carta_id, dia) DO UPDATE "
                "SET brl = excluded.brl, fonte = excluded.fonte",
                (carta_id, dia, float(brl), fonte))
            gravados += 1
        conn.commit()
        return gravados
    finally:
        conn.close()


def historico_colecao(usuario_id: int, quantidades: dict,
                      premium: bool) -> dict:
    """Valor da coleção por dia a partir dos snapshots guardados.
    Grátis: últimos 30 dias + variação 7/30. Premium: tudo + alertas.
    Dia sem snapshot de uma carta usa o último preço conhecido dela
    até aquele dia (nunca preço futuro nem inventado)."""
    conn = _conn()
    try:
        carta_ids = [c for c, q in quantidades.items() if q > 0]
        if not carta_ids:
            return {"serie": [], "variacao_7d": None, "variacao_30d": None,
                    "altas": [], "baixas": [], "premium": premium,
                    "aviso": "Coleção física vazia: sem histórico ainda."}
        marcas = ",".join("?" * len(carta_ids))
        rows = conn.execute(
            f"SELECT carta_id, dia, brl FROM historico_precos "
            f"WHERE carta_id IN ({marcas}) ORDER BY dia, carta_id",
            carta_ids).fetchall()
        por_carta: dict[str, list] = {}
        dias = set()
        for r in rows:
            por_carta.setdefault(r["carta_id"], []).append((r["dia"], r["brl"]))
            dias.add(r["dia"])
        dias = sorted(dias)
        if not premium and dias:
            limite = (date.fromisoformat(dias[-1])
                      - timedelta(days=30)).isoformat()
            dias = [d for d in dias if d >= limite]
        serie = []
        for dia in dias:
            total, com_preco = 0.0, 0
            for carta_id, qtd in quantidades.items():
                preco = None
                for d, brl in por_carta.get(carta_id, []):
                    if d <= dia:
                        preco = brl
                    else:
                        break
                if preco is not None:
                    total += preco * qtd
                    com_preco += 1
            serie.append({"dia": dia, "total_brl": round(total, 2),
                          "cartas_com_preco": com_preco})
        def variacao(dias_atras: int):
            if len(serie) < 2:
                return None
            alvo = (date.fromisoformat(serie[-1]["dia"])
                    - timedelta(days=dias_atras)).isoformat()
            anteriores = [s for s in serie if s["dia"] <= alvo]
            if not anteriores:
                return None
            antes, agora = anteriores[-1]["total_brl"], serie[-1]["total_brl"]
            if not antes:
                return None
            return {"de": antes, "para": agora,
                    "diferenca_brl": round(agora - antes, 2),
                    "pct": round((agora - antes) / antes * 100, 2),
                    "desde": anteriores[-1]["dia"]}
        movimentos = []
        for carta_id, pontos in por_carta.items():
            if not premium and dias:
                # Altas/baixas do grátis só dentro dos 30 dias que ele
                # vê — movimento antigo é detalhe Premium.
                limite_mov = (date.fromisoformat(dias[-1])
                              - timedelta(days=30)).isoformat()
                pontos = [pt for pt in pontos if pt[0] >= limite_mov]
            if len(pontos) >= 2 and pontos[0][1]:
                de, para = pontos[0][1], pontos[-1][1]
                movimentos.append({
                    "carta_id": carta_id, "de_brl": de, "para_brl": para,
                    "pct": round((para - de) / de * 100, 2),
                    "desde": pontos[0][0], "ate": pontos[-1][0]})
        movimentos.sort(key=lambda m: -abs(m["pct"]))
        return {
            "serie": serie,
            "variacao_7d": variacao(7), "variacao_30d": variacao(30),
            "altas": [m for m in movimentos if m["pct"] > 0][:5],
            "baixas": [m for m in movimentos if m["pct"] < 0][:5],
            "premium": premium,
            "aviso": ("Histórico começa no primeiro snapshot guardado "
                      "(sem passado inventado). Preço de referência "
                      "internacional convertido."
                      + ("" if premium else
                         " Grátis vê 30 dias; Premium vê tudo e cria "
                         "alertas de preço.")),
        }
    finally:
        conn.close()


# -- alertas de preço (premium) ---------------------------------------------
def criar_alerta(usuario_id: int, carta_id: str, alvo_brl: float,
                 direcao: str) -> dict:
    if not fisicas.carta_id_valido(carta_id):
        raise ExtraInvalido("Id de carta inválido.")
    if direcao not in ("abaixo", "acima") or not (0 < alvo_brl <= 1_000_000):
        raise ExtraInvalido("Alerta inválido: alvo em R$ e direção "
                            "abaixo/acima.")
    conn = _conn()
    try:
        if not _premium_conn(conn, usuario_id):
            raise ExtraInvalido("Alertas de preço são Premium — vê em "
                                "/planos.html")
        cur = conn.execute(
            "INSERT INTO alertas_preco (usuario_id, carta_id, alvo_brl, "
            "direcao, criado_em) VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT(usuario_id, carta_id, direcao) DO UPDATE "
            "SET alvo_brl = excluded.alvo_brl",
            (usuario_id, carta_id, float(alvo_brl), direcao,
             int(time.time())))
        conn.commit()
        return {"id": cur.lastrowid, "carta_id": carta_id,
                "alvo_brl": float(alvo_brl), "direcao": direcao}
    finally:
        conn.close()


def listar_alertas(usuario_id: int, precos_atuais: dict) -> list[dict]:
    conn = _conn()
    try:
        rows = conn.execute(
            "SELECT * FROM alertas_preco WHERE usuario_id = ? "
            "ORDER BY criado_em DESC", (usuario_id,)).fetchall()
        resultado = []
        for r in rows:
            atual = precos_atuais.get(r["carta_id"])
            disparou = atual is not None and (
                atual <= r["alvo_brl"] if r["direcao"] == "abaixo"
                else atual >= r["alvo_brl"])
            resultado.append({"id": r["id"], "carta_id": r["carta_id"],
                              "alvo_brl": r["alvo_brl"],
                              "direcao": r["direcao"],
                              "preco_atual_brl": atual,
                              "disparou": bool(disparou)})
        return resultado
    finally:
        conn.close()


def remover_alerta(usuario_id: int, alerta_id: int) -> None:
    conn = _conn()
    try:
        cur = conn.execute(
            "DELETE FROM alertas_preco WHERE id = ? AND usuario_id = ?",
            (alerta_id, usuario_id))
        conn.commit()
        if cur.rowcount == 0:
            raise ExtraNaoEncontrado
    finally:
        conn.close()


# -- fichário compartilhável --------------------------------------------------
def criar_fichario(usuario_id: int, titulo: str, expansao_id: str) -> dict:
    if not fisicas.set_id_valido(expansao_id):
        raise ExtraInvalido("Id de expansão inválido.")
    titulo = " ".join(str(titulo or "").split())[:80] or "Meu fichário"
    conn = _conn()
    try:
        premium = _premium_conn(conn, usuario_id)
        existentes = conn.execute(
            "SELECT COUNT(*) AS n FROM ficharios WHERE usuario_id = ?",
            (usuario_id,)).fetchone()["n"]
        if not premium and existentes >= 1:
            raise ExtraInvalido(
                "Plano grátis tem 1 fichário compartilhável. Premium "
                "libera vários — vê em /planos.html")
        # Token forte, guardado só como SHA-256. A URL usa fragmento
        # (#t=): não vai pro servidor nem pra log de acesso.
        token = secrets.token_urlsafe(24)
        cur = conn.execute(
            "INSERT INTO ficharios (token, token_eh_hash, usuario_id, "
            "titulo, expansao_id, publico, criado_em) "
            "VALUES (?, 1, ?, ?, ?, 1, ?)",
            (hashlib.sha256(token.encode()).hexdigest(), usuario_id,
             titulo, expansao_id, int(time.time())))
        conn.commit()
        return {"id": cur.lastrowid, "token": token, "titulo": titulo,
                "expansao_id": expansao_id,
                "url": f"/fichario.html#t={token}"}
    finally:
        conn.close()


def meus_ficharios(usuario_id: int) -> list[dict]:
    conn = _conn()
    try:
        # Sem token/url: no banco só há o hash, o link aparece uma vez
        # na criação (perdeu, apaga e cria outro).
        return [{"id": r["id"], "titulo": r["titulo"],
                 "expansao_id": r["expansao_id"], "publico": bool(r["publico"])}
                for r in conn.execute(
                    "SELECT * FROM ficharios WHERE usuario_id = ? "
                    "ORDER BY criado_em DESC", (usuario_id,)).fetchall()]
    finally:
        conn.close()


def fichario_publico(token: str) -> dict:
    """Sem e-mail do dono: só título, expansão e o que ele tem dela."""
    fisicas.ler_colecao(0)
    conn = _conn()
    try:
        token_hash = hashlib.sha256(
            str(token or "")[:128].encode()).hexdigest()
        row = conn.execute(
            "SELECT * FROM ficharios WHERE token = ? AND publico = 1",
            (token_hash,)).fetchone()
        if not row:
            raise ExtraNaoEncontrado
        if not _premium_conn(conn, row["usuario_id"]):
            # Premium expirou: só o fichário mais recente continua
            # público (grátis = 1); os outros voltam se renovar.
            mais_recente = conn.execute(
                "SELECT id FROM ficharios WHERE usuario_id = ? "
                "ORDER BY criado_em DESC, id DESC LIMIT 1",
                (row["usuario_id"],)).fetchone()
            if not mais_recente or mais_recente["id"] != row["id"]:
                raise ExtraNaoEncontrado
        itens = conn.execute(
            "SELECT carta_id, SUM(qtd) AS qtd, MAX(wish) AS wish, "
            "SUM(qtd_troca) AS qtd_troca FROM colecao_fisica "
            "WHERE usuario_id = ? AND carta_id LIKE ? GROUP BY carta_id",
            (row["usuario_id"], row["expansao_id"] + "-%")).fetchall()
        return {"titulo": row["titulo"], "expansao_id": row["expansao_id"],
                "itens": {r["carta_id"]: {"qtd": r["qtd"],
                                          "wish": bool(r["wish"]),
                                          "qtd_troca": r["qtd_troca"]}
                          for r in itens}}
    finally:
        conn.close()


def remover_fichario(usuario_id: int, fichario_id: int) -> None:
    conn = _conn()
    try:
        cur = conn.execute(
            "DELETE FROM ficharios WHERE id = ? AND usuario_id = ?",
            (fichario_id, usuario_id))
        conn.commit()
        if cur.rowcount == 0:
            raise ExtraNaoEncontrado
    finally:
        conn.close()


# -- sacola de negociação -------------------------------------------------------
def criar_sacola(usuario_id: int, oferta_ids: list, ofereco: list,
                 mensagem: str) -> dict:
    """Várias cartas da mesma pessoa numa proposta só. oferta_ids são
    ofertas ativas de um único dono; ofereco = [{carta_id, qtd}]."""
    from backend import trocas
    trocas.listar_ativas(1)
    oferta_ids = list(dict.fromkeys(int(i) for i in oferta_ids))[:20]
    if not oferta_ids:
        raise ExtraInvalido("Escolhe pelo menos uma oferta pra sacola.")
    if not ofereco:
        raise ExtraInvalido("Escolhe pelo menos uma carta pra oferecer.")
    conn = _conn()
    try:
        conn.execute("BEGIN IMMEDIATE")
        marcas = ",".join("?" * len(oferta_ids))
        ofertas = conn.execute(
            f"SELECT * FROM ofertas WHERE id IN ({marcas}) AND ativo = 1",
            oferta_ids).fetchall()
        # Erro GENÉRICO idêntico p/ oferta inexistente/removida, donos
        # diferentes, própria oferta e sacola já aberta: a resposta
        # não pode virar oráculo de vínculo entre ofertas/donos.
        generico = ExtraInvalido(
            "Não deu pra montar essa sacola com essas ofertas. "
            "Confere se são ofertas ativas de uma pessoa só e se tu "
            "já não tem uma sacola aberta com ela.")
        if len(ofertas) != len(oferta_ids):
            conn.rollback()
            raise generico
        donos = {o["usuario_id"] for o in ofertas}
        if len(donos) != 1:
            conn.rollback()
            raise generico
        dono_id = donos.pop()
        if dono_id == usuario_id:
            conn.rollback()
            raise generico
        # Oferta fora do limite grátis do dono (Premium expirado)
        # também não entra.
        from backend import trocas as _trocas
        if any(not _trocas._dentro_do_limite_conn(conn, o)
               for o in ofertas):
            conn.rollback()
            raise generico
        pendente = conn.execute(
            "SELECT id FROM sacolas WHERE de_usuario = ? AND dono_id = ? "
            "AND status IN ('pendente', 'em_negociacao')",
            (usuario_id, dono_id)).fetchone()
        if pendente:
            conn.rollback()
            raise generico
        agora = int(time.time())
        cur = conn.execute(
            "INSERT INTO sacolas (de_usuario, dono_id, mensagem, status, "
            "criado_em, atualizado_em) VALUES (?, ?, ?, 'pendente', ?, ?)",
            (usuario_id, dono_id, mensagem, agora, agora))
        sacola_id = cur.lastrowid
        for o in ofertas:
            conn.execute(
                "INSERT OR REPLACE INTO sacola_itens (sacola_id, lado, "
                "carta_id, qtd, oferta_id) VALUES (?, 'quero', ?, ?, ?)",
                (sacola_id, o["carta_id"], o["qtd"], o["id"]))
        for item in ofereco[:20]:
            carta_id = str(item.get("carta_id") or "")
            if not fisicas.carta_id_valido(carta_id):
                conn.rollback()
                raise ExtraInvalido("Id de carta inválido na sacola.")
            conn.execute(
                "INSERT OR REPLACE INTO sacola_itens (sacola_id, lado, "
                "carta_id, qtd, oferta_id) VALUES (?, 'ofereco', ?, ?, NULL)",
                (sacola_id, carta_id,
                 max(1, min(99, int(item.get("qtd") or 1)))))
        conn.commit()
        return {"id": sacola_id, "status": "pendente"}
    finally:
        conn.close()


def _sacola_dict(conn, row, usuario_id: int) -> dict:
    itens = conn.execute(
        "SELECT lado, carta_id, qtd, oferta_id FROM sacola_itens "
        "WHERE sacola_id = ?", (row["id"],)).fetchall()
    return {
        "id": row["id"], "status": row["status"],
        "mensagem": row["mensagem"], "criado_em": row["criado_em"],
        "atualizado_em": row["atualizado_em"],
        "recebida": row["dono_id"] == usuario_id,
        "quero": [{"carta_id": i["carta_id"], "qtd": i["qtd"],
                   "oferta_id": i["oferta_id"]}
                  for i in itens if i["lado"] == "quero"],
        "ofereco": [{"carta_id": i["carta_id"], "qtd": i["qtd"]}
                    for i in itens if i["lado"] == "ofereco"],
    }


def minhas_sacolas(usuario_id: int) -> list[dict]:
    conn = _conn()
    try:
        rows = conn.execute(
            "SELECT * FROM sacolas WHERE de_usuario = ? OR dono_id = ? "
            "ORDER BY atualizado_em DESC, id DESC LIMIT 50",
            (usuario_id, usuario_id)).fetchall()
        return [_sacola_dict(conn, r, usuario_id) for r in rows]
    finally:
        conn.close()


def responder_sacola(usuario_id: int, sacola_id: int, status: str) -> dict:
    """Dono responde (em_negociacao/aceita/recusada); quem propôs pode
    encerrar. Aceitar registra o acordo, não move cartas."""
    if status not in STATUS_SACOLA or status == "pendente":
        raise ExtraInvalido("Status inválido pra sacola.")
    conn = _conn()
    try:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT * FROM sacolas WHERE id = ?",
                           (sacola_id,)).fetchone()
        if not row or usuario_id not in (row["de_usuario"], row["dono_id"]):
            conn.rollback()
            raise ExtraNaoEncontrado
        if row["status"] in ("aceita", "recusada", "encerrada"):
            conn.rollback()
            raise ExtraInvalido("Essa sacola já foi encerrada.")
        if status != "encerrada" and row["dono_id"] != usuario_id:
            conn.rollback()
            raise ExtraInvalido("Só quem recebeu a sacola responde; tu "
                                "pode encerrar a tua proposta.")
        conn.execute(
            "UPDATE sacolas SET status = ?, atualizado_em = ? WHERE id = ?",
            (status, int(time.time()), sacola_id))
        conn.commit()
        return {"id": sacola_id, "status": status}
    finally:
        conn.close()


def limpar_usuario(conn, usuario_id: int) -> None:
    """Chamado na exclusão de conta (tabelas podem não existir)."""
    tabelas = {r["name"] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()}
    if "sacolas" in tabelas:
        conn.execute(
            "DELETE FROM sacolas WHERE de_usuario = ? OR dono_id = ?",
            (usuario_id, usuario_id))
    for tabela in ("perfil_local", "alertas_preco", "ficharios"):
        if tabela in tabelas:
            conn.execute(f"DELETE FROM {tabela} WHERE usuario_id = ?",
                         (usuario_id,))
