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
    return {"id": row["id"], "carta_id": row["carta_id"], "qtd": row["qtd"],
            "condicao": row["condicao"], "idioma": row["idioma"],
            "procura_texto": row["procura_texto"],
            "ativo": bool(row["ativo"]), "criado_em": row["criado_em"],
            "minha": usuario_id is not None and row["usuario_id"] == usuario_id}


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
        rows = conn.execute(
            "SELECT * FROM ofertas WHERE ativo = 1 "
            "ORDER BY criado_em DESC, id DESC LIMIT ?",
            (max(1, min(200, limite)),)).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def remover(usuario_id: int, oferta_id: int) -> None:
    """Soft delete: some da listagem pública, propostas ficam no
    histórico do dono. Oferta de outra pessoa = não encontrada."""
    conn = _conn()
    try:
        cur = conn.execute(
            "UPDATE ofertas SET ativo = 0 WHERE id = ? AND usuario_id = ?",
            (oferta_id, usuario_id))
        conn.commit()
        if cur.rowcount == 0:
            raise TrocaNaoEncontrada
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
        if not oferta:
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
    return proposta


def minhas(usuario_id: int) -> dict:
    conn = _conn()
    try:
        ofertas = [_oferta(r, usuario_id) for r in conn.execute(
            "SELECT * FROM ofertas WHERE usuario_id = ? "
            "ORDER BY criado_em DESC, id DESC", (usuario_id,)).fetchall()]
        recebidas = [_proposta(r) for r in conn.execute(
            "SELECT p.*, o.carta_id AS oferta_carta_id, "
            "o.condicao AS oferta_condicao, o.idioma AS oferta_idioma, "
            "o.ativo AS oferta_ativa FROM propostas p "
            "JOIN ofertas o ON o.id = p.oferta_id "
            "WHERE o.usuario_id = ? ORDER BY p.criado_em DESC, p.id DESC",
            (usuario_id,)).fetchall()]
        enviadas = [_proposta(r) for r in conn.execute(
            "SELECT p.*, o.carta_id AS oferta_carta_id, "
            "o.condicao AS oferta_condicao, o.idioma AS oferta_idioma, "
            "o.ativo AS oferta_ativa FROM propostas p "
            "JOIN ofertas o ON o.id = p.oferta_id "
            "WHERE p.de_usuario = ? ORDER BY p.criado_em DESC, p.id DESC",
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
            "SELECT p.*, o.usuario_id AS dono FROM propostas p "
            "JOIN ofertas o ON o.id = p.oferta_id WHERE p.id = ?",
            (proposta_id,)).fetchone()
        if not row or row["dono"] != usuario_id:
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
