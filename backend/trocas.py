"""Trocas de cartas físicas entre usuários (DB, mesmo SQLite).

Sem contato público: a listagem nunca expõe e-mail (nem id do dono);
proposta é só carta + quantidade + mensagem dentro do app. Publicar
exige a carta marcada para troca (qtd_troca > 0) na coleção física,
e a soma das ofertas ativas não passa do qtd_troca marcado.
Excluir a conta apaga ofertas/propostas (FK ON DELETE CASCADE +
limpeza explícita em contas.excluir_usuario).
"""
from __future__ import annotations

import threading
import time

from backend import contas, fisicas

_preparados: set[str] = set()
_preparar_lock = threading.Lock()


class TrocaInvalida(Exception):
    """Regra de negócio violada (mensagem pronta para o usuário)."""


class TrocaNaoEncontrada(Exception):
    """Oferta/proposta inexistente ou de outra pessoa (não vaza)."""


def _conn():
    conn = contas.conectar()
    caminho = str(contas.caminho_db())
    with _preparar_lock:
        if caminho not in _preparados:
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS ofertas (
                    id INTEGER PRIMARY KEY,
                    usuario_id INTEGER NOT NULL
                        REFERENCES usuarios(id) ON DELETE CASCADE,
                    carta_id TEXT NOT NULL,
                    qtd INTEGER NOT NULL DEFAULT 1,
                    condicao TEXT NOT NULL DEFAULT 'NM',
                    idioma TEXT NOT NULL DEFAULT 'pt',
                    procura_texto TEXT NOT NULL DEFAULT '',
                    ativo INTEGER NOT NULL DEFAULT 1,
                    criado_em INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS propostas (
                    id INTEGER PRIMARY KEY,
                    oferta_id INTEGER NOT NULL
                        REFERENCES ofertas(id) ON DELETE CASCADE,
                    de_usuario INTEGER NOT NULL
                        REFERENCES usuarios(id) ON DELETE CASCADE,
                    oferece_carta_id TEXT NOT NULL,
                    oferece_qtd INTEGER NOT NULL DEFAULT 1,
                    mensagem TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'pendente'
                        CHECK (status IN ('pendente', 'aceita', 'recusada')),
                    criado_em INTEGER NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_ofertas_ativas
                    ON ofertas (ativo, criado_em);
                CREATE INDEX IF NOT EXISTS idx_propostas_oferta
                    ON propostas (oferta_id);
            """)
            conn.commit()
            _preparados.add(caminho)
    return conn


def _oferta(row, usuario_id: int | None = None) -> dict:
    chaves = row.keys()
    return {"id": row["id"], "carta_id": row["carta_id"], "qtd": row["qtd"],
            "condicao": row["condicao"], "idioma": row["idioma"],
            "procura_texto": row["procura_texto"],
            "ativo": bool(row["ativo"]), "criado_em": row["criado_em"],
            # Selo Premium anunciado nos planos: dono Premium aparece.
            "dono_premium": bool(row["dono_premium"])
            if "dono_premium" in chaves else False,
            "minha": usuario_id is not None and row["usuario_id"] == usuario_id}


def _dentro_do_limite_conn(conn, oferta) -> bool:
    """Premium expirou: só as 5 ofertas ativas mais recentes do dono
    continuam públicas/respondíveis (excesso volta se renovar —
    nada é apagado)."""
    from backend import extras
    if fisicas._premium_conn(conn, oferta["usuario_id"]):
        return True
    posicao = conn.execute(
        "SELECT COUNT(*) AS n FROM ofertas WHERE usuario_id = ? "
        "AND ativo = 1 AND (criado_em > ? OR (criado_em = ? AND id > ?))",
        (oferta["usuario_id"], oferta["criado_em"],
         oferta["criado_em"], oferta["id"])).fetchone()["n"]
    return posicao < extras.LIMITE_OFERTAS_GRATIS


def publicar(usuario_id: int, carta_id: str, qtd: int, condicao: str,
             idioma: str, procura_texto: str) -> dict:
    # Garante a tabela da coleção física antes de consultar.
    fisicas.ler_colecao(usuario_id)
    conn = _conn()
    try:
        conn.execute("BEGIN IMMEDIATE")
        item = conn.execute(
            "SELECT qtd_troca FROM colecao_fisica WHERE usuario_id = ? "
            "AND carta_id = ? AND condicao = ? AND idioma = ?",
            (usuario_id, carta_id, condicao, idioma)).fetchone()
        if not item or item["qtd_troca"] <= 0:
            conn.rollback()
            raise TrocaInvalida(
                "Marca essa carta para troca na tua coleção física "
                "(qtd. para troca maior que zero) antes de publicar.")
        ja_ofertado = conn.execute(
            "SELECT COALESCE(SUM(qtd), 0) AS n FROM ofertas "
            "WHERE usuario_id = ? AND carta_id = ? AND condicao = ? "
            "AND idioma = ? AND ativo = 1",
            (usuario_id, carta_id, condicao, idioma)).fetchone()["n"]
        if ja_ofertado + qtd > item["qtd_troca"]:
            conn.rollback()
            raise TrocaInvalida(
                f"Tu marcou {item['qtd_troca']} para troca e já tem "
                f"{ja_ofertado} em ofertas ativas dessa carta.")
        # Plano grátis: até 5 ofertas ativas; Premium ilimitado.
        from backend import extras
        if not fisicas._premium_conn(conn, usuario_id):
            ativas = conn.execute(
                "SELECT COUNT(*) AS n FROM ofertas WHERE usuario_id = ? "
                "AND ativo = 1", (usuario_id,)).fetchone()["n"]
            if ativas >= extras.LIMITE_OFERTAS_GRATIS:
                conn.rollback()
                raise TrocaInvalida(
                    f"Plano grátis tem até {extras.LIMITE_OFERTAS_GRATIS} "
                    "ofertas ativas. Remove uma ou vê o Premium em "
                    "/planos.html")
        cur = conn.execute(
            "INSERT INTO ofertas (usuario_id, carta_id, qtd, condicao, "
            "idioma, procura_texto, ativo, criado_em) "
            "VALUES (?, ?, ?, ?, ?, ?, 1, ?)",
            (usuario_id, carta_id, qtd, condicao, idioma, procura_texto,
             int(time.time())))
        oferta_id = cur.lastrowid
        conn.commit()
        row = conn.execute("SELECT * FROM ofertas WHERE id = ?",
                           (oferta_id,)).fetchone()
        return _oferta(row, usuario_id)
    finally:
        conn.close()


def listar_ativas(limite: int = 100) -> list[dict]:
    conn = _conn()
    try:
        rows = conn.execute("""
            SELECT o.*,
                   (u.premium_ate IS NOT NULL AND u.premium_ate > ?)
                       AS dono_premium,
                   ROW_NUMBER() OVER (
                       PARTITION BY o.usuario_id
                       ORDER BY o.criado_em DESC, o.id DESC) AS posicao
            FROM ofertas o JOIN usuarios u ON u.id = o.usuario_id
            WHERE o.ativo = 1
            ORDER BY o.criado_em DESC, o.id DESC LIMIT 500
        """, (int(time.time()),)).fetchall()
        from backend import extras
        visiveis = [dict(r) for r in rows
                    if r["dono_premium"]
                    or r["posicao"] <= extras.LIMITE_OFERTAS_GRATIS]
        return visiveis[:max(1, min(200, limite))]
    finally:
        conn.close()


def remover(usuario_id: int, oferta_id: int) -> None:
    """Remove de verdade do circuito: some da listagem, propostas
    pendentes são recusadas e sacolas abertas com ela encerram —
    oferta removida não continua respondível nem negociável.
    Oferta de outra pessoa = não encontrada."""
    conn = _conn()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cur = conn.execute(
            "UPDATE ofertas SET ativo = 0 WHERE id = ? AND usuario_id = ?",
            (oferta_id, usuario_id))
        if cur.rowcount == 0:
            conn.rollback()
            raise TrocaNaoEncontrada
        conn.execute(
            "UPDATE propostas SET status = 'recusada' "
            "WHERE oferta_id = ? AND status = 'pendente'", (oferta_id,))
        tabelas = {r["name"] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'")}
        if "sacolas" in tabelas and "sacola_itens" in tabelas:
            conn.execute(
                "UPDATE sacolas SET status = 'encerrada', "
                "atualizado_em = ? WHERE status IN "
                "('pendente', 'em_negociacao') AND id IN "
                "(SELECT sacola_id FROM sacola_itens WHERE oferta_id = ?)",
                (int(time.time()), oferta_id))
        conn.commit()
    finally:
        conn.close()


def propor(usuario_id: int, oferta_id: int, oferece_carta_id: str,
           oferece_qtd: int, mensagem: str) -> dict:
    conn = _conn()
    try:
        conn.execute("BEGIN IMMEDIATE")
        oferta = conn.execute(
            "SELECT * FROM ofertas WHERE id = ? AND ativo = 1",
            (oferta_id,)).fetchone()
        if not oferta or not _dentro_do_limite_conn(conn, oferta):
            conn.rollback()
            raise TrocaNaoEncontrada
        if oferta["usuario_id"] == usuario_id:
            conn.rollback()
            raise TrocaInvalida("Não dá para propor na tua própria oferta.")
        pendente = conn.execute(
            "SELECT id FROM propostas WHERE oferta_id = ? "
            "AND de_usuario = ? AND status = 'pendente'",
            (oferta_id, usuario_id)).fetchone()
        if pendente:
            conn.rollback()
            raise TrocaInvalida(
                "Tu já tem uma proposta pendente nessa oferta.")
        cur = conn.execute(
            "INSERT INTO propostas (oferta_id, de_usuario, "
            "oferece_carta_id, oferece_qtd, mensagem, status, criado_em) "
            "VALUES (?, ?, ?, ?, ?, 'pendente', ?)",
            (oferta_id, usuario_id, oferece_carta_id, oferece_qtd,
             mensagem, int(time.time())))
        proposta_id = cur.lastrowid
        conn.commit()
        return {"id": proposta_id, "oferta_id": oferta_id,
                "oferece_carta_id": oferece_carta_id,
                "oferece_qtd": oferece_qtd, "mensagem": mensagem,
                "status": "pendente"}
    finally:
        conn.close()


def _proposta(row, prefixo_oferta: bool = True) -> dict:
    proposta = {"id": row["id"], "oferta_id": row["oferta_id"],
                "oferece_carta_id": row["oferece_carta_id"],
                "oferece_qtd": row["oferece_qtd"],
                "mensagem": row["mensagem"], "status": row["status"],
                "criado_em": row["criado_em"]}
    if prefixo_oferta:
        proposta["oferta_carta_id"] = row["oferta_carta_id"]
        proposta["oferta_condicao"] = row["oferta_condicao"]
        proposta["oferta_idioma"] = row["oferta_idioma"]
        proposta["oferta_ativa"] = bool(row["oferta_ativa"])
        if "de_premium" in row.keys():
            proposta["de_premium"] = bool(row["de_premium"])
    return proposta


def minhas(usuario_id: int) -> dict:
    conn = _conn()
    try:
        # Removida não volta nem na área privada. Excesso pós-expiração
        # aparece pro dono (marcado) pra ele poder remover/renovar.
        ofertas = []
        for r in conn.execute(
                "SELECT o.*, (u.premium_ate IS NOT NULL AND "
                "u.premium_ate > ?) AS dono_premium FROM ofertas o "
                "JOIN usuarios u ON u.id = o.usuario_id "
                "WHERE o.usuario_id = ? AND o.ativo = 1 "
                "ORDER BY o.criado_em DESC, o.id DESC",
                (int(time.time()), usuario_id)).fetchall():
            oferta = _oferta(r, usuario_id)
            oferta["dentro_do_limite"] = _dentro_do_limite_conn(conn, r)
            ofertas.append(oferta)
        recebidas = [_proposta(r) for r in conn.execute(
            "SELECT p.*, o.carta_id AS oferta_carta_id, "
            "(SELECT premium_ate IS NOT NULL AND premium_ate > "
            f"{int(time.time())} FROM usuarios WHERE id = p.de_usuario) "
            "AS de_premium, "
            "o.condicao AS oferta_condicao, o.idioma AS oferta_idioma, "
            "o.ativo AS oferta_ativa FROM propostas p "
            "JOIN ofertas o ON o.id = p.oferta_id "
            "WHERE o.usuario_id = ? AND o.ativo = 1 "
            "ORDER BY p.criado_em DESC, p.id DESC",
            (usuario_id,)).fetchall()]
        enviadas = [_proposta(r) for r in conn.execute(
            "SELECT p.*, o.carta_id AS oferta_carta_id, "
            "o.condicao AS oferta_condicao, o.idioma AS oferta_idioma, "
            "o.ativo AS oferta_ativa FROM propostas p "
            "JOIN ofertas o ON o.id = p.oferta_id "
            "WHERE p.de_usuario = ? AND o.ativo = 1 "
            "ORDER BY p.criado_em DESC, p.id DESC",
            (usuario_id,)).fetchall()]
        return {"ofertas": ofertas, "propostas_recebidas": recebidas,
                "propostas_enviadas": enviadas}
    finally:
        conn.close()


def responder(usuario_id: int, proposta_id: int, aceitar: bool) -> dict:
    """Só o dono da oferta responde, e só proposta pendente. Aceitar
    não move cartas nem expõe contato: é o registro do acordo."""
    conn = _conn()
    try:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT p.*, o.usuario_id AS dono, o.ativo AS oferta_ativa, "
            "o.criado_em AS oferta_criado_em FROM propostas p "
            "JOIN ofertas o ON o.id = p.oferta_id WHERE p.id = ?",
            (proposta_id,)).fetchone()
        if not row or row["dono"] != usuario_id or not row["oferta_ativa"]:
            conn.rollback()
            raise TrocaNaoEncontrada
        oferta_ref = {"usuario_id": row["dono"],
                      "criado_em": row["oferta_criado_em"],
                      "id": row["oferta_id"]}
        if not _dentro_do_limite_conn(conn, oferta_ref):
            conn.rollback()
            raise TrocaNaoEncontrada
        if row["status"] != "pendente":
            conn.rollback()
            raise TrocaInvalida("Essa proposta já foi respondida.")
        status = "aceita" if aceitar else "recusada"
        conn.execute("UPDATE propostas SET status = ? WHERE id = ?",
                     (status, proposta_id))
        conn.commit()
        return {"id": proposta_id, "oferta_id": row["oferta_id"],
                "status": status}
    finally:
        conn.close()
