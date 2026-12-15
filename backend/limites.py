"""Rate limit e trava de login persistentes (SQLite, mesmo banco).

Antes era memória do processo: restart/deploy zerava tudo e várias
réplicas não compartilhavam a trava. Agora fica no banco.

Trava de login é por conta+IP: quem erra 10x em 15 min pausa 5 min
DAQUELE IP — atacante não tranca a vítima fora da própria conta
(DoS de trava) errando a senha dela de outro lugar. Credential
stuffing distribuído continua barrado pelo limite por IP, Argon2id,
senha forte e 2FA opcional.
"""
from __future__ import annotations

import hashlib
import threading
import time

from backend import contas

_preparados: set[str] = set()
_preparar_lock = threading.Lock()

MAX_FALHAS_LOGIN = 10
JANELA_FALHAS_LOGIN = 900
BLOQUEIO_LOGIN_SEGUNDOS = 300


def _conn():
    conn = contas.conectar()
    caminho = str(contas.caminho_db())
    with _preparar_lock:
        if caminho not in _preparados:
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS rate_limit_hits (
                    chave TEXT NOT NULL,
                    ts REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_rate_chave_ts
                    ON rate_limit_hits (chave, ts);
                CREATE TABLE IF NOT EXISTS falhas_login (
                    chave TEXT NOT NULL,
                    ts REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_falhas_login
                    ON falhas_login (chave, ts);
                CREATE TABLE IF NOT EXISTS bloqueios_login (
                    chave TEXT PRIMARY KEY,
                    ate REAL NOT NULL
                );
            """)
            conn.commit()
            _preparados.add(caminho)
    return conn


def _chave(*partes: str) -> str:
    return hashlib.sha256("|".join(partes).encode()).hexdigest()


def permitir(chave: str, limite: int, janela: int) -> bool:
    """True se cabe no limite (e registra o hit)."""
    agora = time.time()
    conn = _conn()
    try:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute(
            "DELETE FROM rate_limit_hits WHERE chave = ? AND ts < ?",
            (chave, agora - janela))
        n = conn.execute(
            "SELECT COUNT(*) AS n FROM rate_limit_hits WHERE chave = ?",
            (chave,)).fetchone()["n"]
        if n >= limite:
            conn.commit()
            return False
        conn.execute(
            "INSERT INTO rate_limit_hits (chave, ts) VALUES (?, ?)",
            (chave, agora))
        # Poda global ocasional: hits velhos de outras chaves.
        if hash(chave) % 50 == 0:
            conn.execute(
                "DELETE FROM rate_limit_hits WHERE ts < ?",
                (agora - 3600,))
        conn.commit()
        return True
    finally:
        conn.close()


def login_bloqueado(email: str, ip: str) -> bool:
    conn = _conn()
    try:
        row = conn.execute(
            "SELECT ate FROM bloqueios_login WHERE chave = ?",
            (_chave(email.lower(), ip),)).fetchone()
        return bool(row and row["ate"] > time.time())
    finally:
        conn.close()


def registrar_falha_login(email: str, ip: str) -> None:
    chave = _chave(email.lower(), ip)
    agora = time.time()
    conn = _conn()
    try:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute(
            "INSERT INTO falhas_login (chave, ts) VALUES (?, ?)",
            (chave, agora))
        conn.execute(
            "DELETE FROM falhas_login WHERE chave = ? AND ts < ?",
            (chave, agora - JANELA_FALHAS_LOGIN))
        n = conn.execute(
            "SELECT COUNT(*) AS n FROM falhas_login WHERE chave = ?",
            (chave,)).fetchone()["n"]
        if n >= MAX_FALHAS_LOGIN:
            conn.execute(
                "INSERT INTO bloqueios_login (chave, ate) VALUES (?, ?) "
                "ON CONFLICT(chave) DO UPDATE SET ate = excluded.ate",
                (chave, agora + BLOQUEIO_LOGIN_SEGUNDOS))
            conn.execute(
                "DELETE FROM falhas_login WHERE chave = ?", (chave,))
        conn.commit()
    finally:
        conn.close()


def limpar_falhas_login(email: str, ip: str) -> None:
    chave = _chave(email.lower(), ip)
    conn = _conn()
    try:
        conn.execute("DELETE FROM falhas_login WHERE chave = ?", (chave,))
        conn.execute("DELETE FROM bloqueios_login WHERE chave = ?", (chave,))
        conn.commit()
    finally:
        conn.close()
