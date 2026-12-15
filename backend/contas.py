"""Contas, sessões e coleção na nuvem (SQLite).

Senha: hash Argon2id (argon2-cffi), nunca texto puro.
Sessão: token aleatório no cookie httpOnly; no banco fica só o SHA-256 dele.
Banco: CARTAS_POCKET_DB ou backend/data/cartas-pocket.db (fora do git;
em produção, apontar para um volume persistente, ex.: Railway).
"""
from __future__ import annotations

import hashlib
import os
import re
import secrets
import sqlite3
import time
from pathlib import Path

from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError

RAIZ = Path(__file__).resolve().parent.parent
_hasher = PasswordHasher()
# Hash descartável para gastar o mesmo tempo quando o e-mail não existe
# (não vazar, pelo tempo de resposta, se a conta existe).
_HASH_DUMMY = _hasher.hash("senha-que-nao-existe-123")

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
CARTA_RE = re.compile(r"^[A-Za-z0-9]{1,8}-[A-Za-z0-9]{1,8}$")
SESSAO_DIAS = 30


def caminho_db() -> Path:
    env = os.environ.get("CARTAS_POCKET_DB")
    return Path(env) if env else RAIZ / "backend" / "data" / "cartas-pocket.db"


def conectar() -> sqlite3.Connection:
    caminho = caminho_db()
    caminho.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(caminho)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS usuarios (
            id INTEGER PRIMARY KEY,
            email TEXT NOT NULL UNIQUE,
            senha_hash TEXT,  -- NULL = conta só social (Google)
            premium_ate INTEGER,  -- epoch; NULL/vencido = grátis
            criado_em INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS sessoes (
            token_hash TEXT PRIMARY KEY,
            usuario_id INTEGER NOT NULL REFERENCES usuarios(id) ON DELETE CASCADE,
            expira_em INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS identidades (
            provedor TEXT NOT NULL,
            sub TEXT NOT NULL,
            usuario_id INTEGER NOT NULL REFERENCES usuarios(id) ON DELETE CASCADE,
            email TEXT NOT NULL,
            criado_em INTEGER NOT NULL,
            PRIMARY KEY (provedor, sub)
        );
        CREATE TABLE IF NOT EXISTS colecao (
            usuario_id INTEGER NOT NULL REFERENCES usuarios(id) ON DELETE CASCADE,
            carta_id TEXT NOT NULL,
            qtd INTEGER NOT NULL DEFAULT 0,
            wish INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (usuario_id, carta_id)
        );
        """
    )
    # Migração: bancos antigos tinham senha_hash NOT NULL; conta social
    # precisa de NULL. Reconstrói a tabela uma vez, sem perder dados.
    colunas = conn.execute("PRAGMA table_info(usuarios)").fetchall()
    if any(c["name"] == "senha_hash" and c["notnull"] for c in colunas):
        conn.executescript("""
            PRAGMA foreign_keys = OFF;
            ALTER TABLE usuarios RENAME TO usuarios_antiga;
            CREATE TABLE usuarios (
                id INTEGER PRIMARY KEY,
                email TEXT NOT NULL UNIQUE,
                senha_hash TEXT,
                premium_ate INTEGER,
                criado_em INTEGER NOT NULL
            );
            INSERT INTO usuarios (id, email, senha_hash, criado_em)
                SELECT id, email, senha_hash, criado_em FROM usuarios_antiga;
            DROP TABLE usuarios_antiga;
            PRAGMA foreign_keys = ON;
        """)
        conn.commit()
    # Migração: premium_ate em bancos anteriores ao Premium.
    colunas = conn.execute("PRAGMA table_info(usuarios)").fetchall()
    if not any(c["name"] == "premium_ate" for c in colunas):
        conn.execute("ALTER TABLE usuarios ADD COLUMN premium_ate INTEGER")
        conn.commit()
    return conn


def email_valido(email: str) -> bool:
    return bool(email) and len(email) <= 254 and bool(EMAIL_RE.match(email))


def senha_valida(senha: str) -> bool:
    return 8 <= len(senha or "") <= 128


def criar_usuario(email: str, senha: str) -> int | None:
    """Retorna o id, ou None se o e-mail já tiver conta."""
    conn = conectar()
    try:
        cur = conn.execute(
            "INSERT INTO usuarios (email, senha_hash, criado_em) VALUES (?, ?, ?)",
            (email.lower(), _hasher.hash(senha), int(time.time())),
        )
        conn.commit()
        return cur.lastrowid
    except sqlite3.IntegrityError:
        return None
    finally:
        conn.close()


def autenticar(email: str, senha: str) -> int | None:
    conn = conectar()
    try:
        row = conn.execute(
            "SELECT id, senha_hash FROM usuarios WHERE email = ?", (email.lower(),)
        ).fetchone()
    finally:
        conn.close()
    try:
        _hasher.verify(row["senha_hash"] if row and row["senha_hash"] else _HASH_DUMMY, senha)
    except VerifyMismatchError:
        return None
    return row["id"] if row and row["senha_hash"] else None


def criar_sessao(usuario_id: int) -> str:
    token = secrets.token_urlsafe(32)
    conn = conectar()
    try:
        conn.execute(
            "INSERT INTO sessoes (token_hash, usuario_id, expira_em) VALUES (?, ?, ?)",
            (hashlib.sha256(token.encode()).hexdigest(), usuario_id,
             int(time.time()) + SESSAO_DIAS * 86400),
        )
        conn.commit()
    finally:
        conn.close()
    return token


def usuario_da_sessao(token: str | None) -> dict | None:
    if not token:
        return None
    conn = conectar()
    try:
        row = conn.execute(
            "SELECT u.id, u.email, u.senha_hash IS NOT NULL AS tem_senha, u.premium_ate FROM sessoes s JOIN usuarios u ON u.id = s.usuario_id "
            "WHERE s.token_hash = ? AND s.expira_em > ?",
            (hashlib.sha256(token.encode()).hexdigest(), int(time.time())),
        ).fetchone()
        if not row:
            return None
        usuario = dict(row)
        usuario["tem_senha"] = bool(usuario["tem_senha"])
        usuario["premium"] = bool(usuario["premium_ate"]
                                   and usuario["premium_ate"] > int(time.time()))
        return usuario
    finally:
        conn.close()


def encerrar_sessao(token: str | None) -> None:
    if not token:
        return
    conn = conectar()
    try:
        conn.execute("DELETE FROM sessoes WHERE token_hash = ?",
                     (hashlib.sha256(token.encode()).hexdigest(),))
        conn.commit()
    finally:
        conn.close()


def excluir_usuario(usuario_id: int) -> None:
    conn = conectar()
    try:
        conn.execute("DELETE FROM identidades WHERE usuario_id = ?", (usuario_id,))
        conn.execute("DELETE FROM colecao WHERE usuario_id = ?", (usuario_id,))
        conn.execute("DELETE FROM sessoes WHERE usuario_id = ?", (usuario_id,))
        conn.execute("DELETE FROM usuarios WHERE id = ?", (usuario_id,))
        conn.commit()
    finally:
        conn.close()


def ler_colecao(usuario_id: int) -> dict:
    conn = conectar()
    try:
        rows = conn.execute(
            "SELECT carta_id, qtd, wish FROM colecao WHERE usuario_id = ?",
            (usuario_id,),
        ).fetchall()
        return {r["carta_id"]: {"qtd": r["qtd"], "wish": bool(r["wish"])} for r in rows}
    finally:
        conn.close()


class LimiteWishlist(Exception):
    """Plano grátis atingiu o limite generoso de wishlist."""


def limite_wishlist() -> int:
    try:
        return max(1, int(os.environ.get("WISHLIST_LIMITE_GRATIS", "100")))
    except ValueError:
        return 100


def eh_premium(usuario_id: int) -> bool:
    conn = conectar()
    try:
        row = conn.execute("SELECT premium_ate FROM usuarios WHERE id = ?",
                           (usuario_id,)).fetchone()
        return bool(row and row["premium_ate"]
                    and row["premium_ate"] > int(time.time()))
    finally:
        conn.close()


def ativar_premium(usuario_id: int, dias: int) -> int:
    """Só webhook confirmado ou admin local chamam isto. Soma ao prazo atual."""
    conn = conectar()
    try:
        row = conn.execute("SELECT premium_ate FROM usuarios WHERE id = ?",
                           (usuario_id,)).fetchone()
        base = max(int(time.time()), row["premium_ate"] or 0) if row else int(time.time())
        ate = base + dias * 86400
        conn.execute("UPDATE usuarios SET premium_ate = ? WHERE id = ?",
                     (ate, usuario_id))
        conn.commit()
        return ate
    finally:
        conn.close()


def salvar_item(usuario_id: int, carta_id: str, qtd: int, wish: bool) -> None:
    conn = conectar()
    try:
        if wish and not eh_premium(usuario_id):
            atual = conn.execute(
                "SELECT wish FROM colecao WHERE usuario_id = ? AND carta_id = ?",
                (usuario_id, carta_id)).fetchone()
            if not (atual and atual["wish"]):
                total = conn.execute(
                    "SELECT COUNT(*) AS n FROM colecao "
                    "WHERE usuario_id = ? AND wish = 1",
                    (usuario_id,)).fetchone()["n"]
                if total >= limite_wishlist():
                    raise LimiteWishlist
        if qtd <= 0 and not wish:
            conn.execute("DELETE FROM colecao WHERE usuario_id = ? AND carta_id = ?",
                         (usuario_id, carta_id))
        else:
            conn.execute(
                "INSERT INTO colecao (usuario_id, carta_id, qtd, wish) VALUES (?, ?, ?, ?) "
                "ON CONFLICT(usuario_id, carta_id) DO UPDATE SET qtd = excluded.qtd, wish = excluded.wish",
                (usuario_id, carta_id, qtd, int(wish)),
            )
        conn.commit()
    finally:
        conn.close()


def mesclar_colecao(usuario_id: int, itens: dict) -> dict:
    """Migração local→nuvem sem perder nada: qtd fica a maior, wish é OU."""
    atual = ler_colecao(usuario_id)
    for carta_id, item in itens.items():
        if not CARTA_RE.match(carta_id):
            continue
        qtd = max(0, min(999, int(item.get("qtd") or 0)))
        wish = bool(item.get("wish"))
        existente = atual.get(carta_id, {"qtd": 0, "wish": False})
        try:
            salvar_item(usuario_id, carta_id, max(qtd, existente["qtd"]),
                        wish or existente["wish"])
        except LimiteWishlist:
            salvar_item(usuario_id, carta_id, max(qtd, existente["qtd"]),
                        existente["wish"])
    return ler_colecao(usuario_id)


def vincular_ou_criar_social(provedor: str, sub: str, email: str) -> int:
    """Login social: identidade conhecida entra; e-mail (já verificado pelo
    provedor) de conta manual vincula na MESMA conta; senão cria conta
    nova sem senha. Nunca duplica coleção."""
    email = email.lower()
    conn = conectar()
    try:
        row = conn.execute(
            "SELECT usuario_id FROM identidades WHERE provedor = ? AND sub = ?",
            (provedor, sub)).fetchone()
        if row:
            return row["usuario_id"]
        row = conn.execute("SELECT id FROM usuarios WHERE email = ?",
                           (email,)).fetchone()
        if row:
            usuario_id = row["id"]
        else:
            cur = conn.execute(
                "INSERT INTO usuarios (email, senha_hash, criado_em) "
                "VALUES (?, NULL, ?)", (email, int(time.time())))
            usuario_id = cur.lastrowid
        conn.execute(
            "INSERT INTO identidades (provedor, sub, usuario_id, email, criado_em) "
            "VALUES (?, ?, ?, ?, ?)",
            (provedor, sub, usuario_id, email, int(time.time())))
        conn.commit()
        return usuario_id
    finally:
        conn.close()
