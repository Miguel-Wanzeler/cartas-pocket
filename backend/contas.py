"""Contas, sessões e coleção na nuvem (SQLite).

Senha: hash Argon2id (argon2-cffi), nunca texto puro.
Sessão: token aleatório no cookie httpOnly; no banco fica só o SHA-256 dele.
Banco: CARTAS_POCKET_DB ou backend/data/cartas-pocket.db (fora do git;
em produção, apontar para um volume persistente, ex.: Railway).
"""
from __future__ import annotations

import hashlib
import math
import os
import re
import secrets
import sqlite3
import threading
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
SESSAO_OCIOSA_DIAS = 14  # sem uso por 14 dias, a sessão morre antes
MAX_SESSOES = 10  # teto de dispositivos logados por conta

# Catálogo de temas: pra adicionar tema novo, entra uma linha aqui +
# bloco html[data-tema="<id>"] no CSS + id em frontend/js/tema.js.
# Pokébola é o tema oficial/padrão pra todo mundo, com cartas de
# fundo de vários Pokémon. Os demais temas são Premium (só Premium
# troca, escolha salva na conta; grátis pré-visualiza com aviso).
# Premium: fundo vira só cartas do Pokémon favorito escolhido.
TEMA_PADRAO = "pokebola"
TEMAS = [
    {"id": "pokebola", "nome": "Pokébola", "premium": False,
     "descricao": "O tema oficial: vermelho, branco e preto, com cartas de vários Pokémon de fundo."},
    {"id": "floresta", "nome": "Floresta de vidro", "premium": True,
     "descricao": "Verde-floresta escuro com vidro translúcido."},
    {"id": "clareira", "nome": "Clareira", "premium": True,
     "descricao": "A floresta de dia, clara e leve."},
    {"id": "energia", "nome": "Energia", "premium": True,
     "descricao": "Marinho com amarelo elétrico e Pokémon de fundo."},
]
TEMAS_IDS = {t["id"] for t in TEMAS}


def caminho_db() -> Path:
    env = os.environ.get("CARTAS_POCKET_DB")
    return Path(env) if env else RAIZ / "backend" / "data" / "cartas-pocket.db"


_preparados: set[str] = set()
_preparar_lock = threading.Lock()


def conectar() -> sqlite3.Connection:
    caminho = caminho_db()
    caminho.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(caminho, timeout=5)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 5000")
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA synchronous = NORMAL")
    # DDL/migrações uma vez por processo e caminho (não a cada conexão:
    # custo e contenção de escrita desnecessários sob concorrência).
    with _preparar_lock:
        if str(caminho) in _preparados:
            return conn
        _preparar(conn)
        _preparados.add(str(caminho))
    return conn


def _preparar(conn: sqlite3.Connection) -> None:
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
        CREATE TABLE IF NOT EXISTS pagamentos_processados (
            -- Idempotência do webhook: cada payment_id credita uma vez só
            -- e estorno/chargeback revoga uma vez só (status alterna
            -- creditado/revogado sem creditar/debitar em dobro).
            pagamento_id TEXT PRIMARY KEY,
            usuario_id INTEGER NOT NULL,
            plano TEXT NOT NULL,
            valor_centavos INTEGER NOT NULL,
            processado_em INTEGER NOT NULL,
            dias INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'creditado',
            revogado_em INTEGER,
            dias_creditados INTEGER NOT NULL DEFAULT 0,
            dias_revogados INTEGER NOT NULL DEFAULT 0,
            valor_revogado_centavos INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS pedidos_premium (
            -- Pedido congelado no checkout: o webhook confere o valor
            -- contra ESTE preço (não o preço atual do plano, que pode
            -- ter mudado entre checkout e pagamento).
            id TEXT PRIMARY KEY,
            usuario_id INTEGER NOT NULL
                REFERENCES usuarios(id) ON DELETE CASCADE,
            plano TEXT NOT NULL,
            valor_centavos INTEGER NOT NULL,
            criado_em INTEGER NOT NULL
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
    if not any(c["name"] == "email_verificado_em" for c in colunas):
        conn.execute("ALTER TABLE usuarios ADD COLUMN "
                     "email_verificado_em INTEGER")
    # Pokémon favorito (Premium): nome + imagem da carta escolhida.
    for coluna in ("favorito_nome", "favorito_imagem", "tema"):
        if not any(c["name"] == coluna for c in colunas):
            conn.execute(f"ALTER TABLE usuarios ADD COLUMN {coluna} TEXT")
    # Sessões por dispositivo (criação/último uso/agente truncado).
    colunas_s = {c["name"] for c in
                 conn.execute("PRAGMA table_info(sessoes)").fetchall()}
    for coluna, tipo in (("criado_em", "INTEGER"),
                         ("ultimo_uso_em", "INTEGER"),
                         ("agente", "TEXT")):
        if coluna not in colunas_s:
            conn.execute(f"ALTER TABLE sessoes ADD COLUMN {coluna} {tipo}")
    colunas_p = {c["name"] for c in conn.execute(
        "PRAGMA table_info(pagamentos_processados)").fetchall()}
    for coluna, tipo in (("dias", "INTEGER NOT NULL DEFAULT 0"),
                         ("status", "TEXT NOT NULL DEFAULT 'creditado'"),
                         ("revogado_em", "INTEGER"),
                         ("dias_creditados",
                          "INTEGER NOT NULL DEFAULT 0"),
                         ("dias_revogados",
                          "INTEGER NOT NULL DEFAULT 0"),
                         ("valor_revogado_centavos",
                          "INTEGER NOT NULL DEFAULT 0")):
        if coluna not in colunas_p:
            conn.execute(
                f"ALTER TABLE pagamentos_processados ADD COLUMN {coluna} {tipo}")
    # Backfill de linhas anteriores às colunas proporcionais: crédito
    # antigo creditou `dias`; revogação antiga foi total.
    conn.execute(
        "UPDATE pagamentos_processados SET dias_creditados = dias "
        "WHERE status = 'creditado' AND dias_creditados = 0")
    conn.execute(
        "UPDATE pagamentos_processados SET dias_revogados = dias, "
        "valor_revogado_centavos = valor_centavos "
        "WHERE status = 'revogado' AND valor_revogado_centavos = 0")
    conn.commit()


def email_valido(email: str) -> bool:
    return bool(email) and len(email) <= 254 and bool(EMAIL_RE.match(email))


def senha_valida(senha: str) -> bool:
    return 8 <= len(senha or "") <= 128


def criar_usuario(email: str, senha: str) -> int | None:
    """Retorna o id, ou None se o e-mail já tiver conta."""
    # Hash ANTES de tentar inserir: e-mail já cadastrado gasta o mesmo
    # tempo que cadastro novo (resposta genérica não vaza por timing).
    senha_hash = _hasher.hash(senha)
    conn = conectar()
    try:
        cur = conn.execute(
            "INSERT INTO usuarios (email, senha_hash, criado_em) VALUES (?, ?, ?)",
            (email.lower(), senha_hash, int(time.time())),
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
    if not (row and row["senha_hash"]):
        return None
    if _hasher.check_needs_rehash(row["senha_hash"]):
        # Parâmetros do Argon2id subiram: regrava o hash no login bom.
        conn = conectar()
        try:
            conn.execute("UPDATE usuarios SET senha_hash = ? WHERE id = ?",
                         (_hasher.hash(senha), row["id"]))
            conn.commit()
        finally:
            conn.close()
    return row["id"]


def criar_sessao(usuario_id: int, agente: str = "") -> str:
    token = secrets.token_urlsafe(32)
    conn = conectar()
    try:
        agora = int(time.time())
        conn.execute(
            "INSERT INTO sessoes (token_hash, usuario_id, expira_em, "
            "criado_em, ultimo_uso_em, agente) VALUES (?, ?, ?, ?, ?, ?)",
            (hashlib.sha256(token.encode()).hexdigest(), usuario_id,
             agora + SESSAO_DIAS * 86400, agora, agora,
             str(agente or "")[:160]),
        )
        # Teto de dispositivos: as mais antigas caem.
        conn.execute(
            "DELETE FROM sessoes WHERE usuario_id = ? AND token_hash NOT IN "
            "(SELECT token_hash FROM sessoes WHERE usuario_id = ? "
            "ORDER BY COALESCE(ultimo_uso_em, criado_em, 0) DESC, "
            "expira_em DESC LIMIT ?)",
            (usuario_id, usuario_id, MAX_SESSOES))
        conn.commit()
    finally:
        conn.close()
    return token


def usuario_da_sessao(token: str | None) -> dict | None:
    if not token:
        return None
    conn = conectar()
    try:
        agora = int(time.time())
        token_hash = hashlib.sha256(token.encode()).hexdigest()
        row = conn.execute(
            "SELECT u.id, u.email, u.senha_hash IS NOT NULL AS tem_senha, "
            "u.premium_ate, u.email_verificado_em, u.favorito_nome, " 
            "u.favorito_imagem, u.tema, s.ultimo_uso_em "
            "FROM sessoes s JOIN usuarios u ON u.id = s.usuario_id "
            "WHERE s.token_hash = ? AND s.expira_em > ?",
            (token_hash, agora),
        ).fetchone()
        if not row:
            return None
        if row["ultimo_uso_em"] and \
                row["ultimo_uso_em"] < agora - SESSAO_OCIOSA_DIAS * 86400:
            conn.execute("DELETE FROM sessoes WHERE token_hash = ?",
                         (token_hash,))
            conn.commit()
            return None
        if not row["ultimo_uso_em"] or row["ultimo_uso_em"] < agora - 3600:
            # Último uso no máximo 1x/hora (sem escrita a cada pedido).
            conn.execute("UPDATE sessoes SET ultimo_uso_em = ? "
                         "WHERE token_hash = ?", (agora, token_hash))
            conn.commit()
        usuario = dict(row)
        usuario.pop("ultimo_uso_em", None)
        usuario["email_verificado"] = bool(usuario.pop(
            "email_verificado_em", None))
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
        # Cartas físicas/trocas (tabelas criadas sob demanda pelos
        # módulos fisicas/trocas): apaga explícito, além do CASCADE.
        tabelas = {r["name"] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()}
        if "propostas" in tabelas and "ofertas" in tabelas:
            conn.execute(
                "DELETE FROM propostas WHERE de_usuario = ? OR oferta_id IN "
                "(SELECT id FROM ofertas WHERE usuario_id = ?)",
                (usuario_id, usuario_id))
        if "ofertas" in tabelas:
            conn.execute("DELETE FROM ofertas WHERE usuario_id = ?",
                         (usuario_id,))
        if "colecao_fisica" in tabelas:
            conn.execute("DELETE FROM colecao_fisica WHERE usuario_id = ?",
                         (usuario_id,))
        try:
            from backend import extras
            extras.limpar_usuario(conn, usuario_id)
        except Exception:
            pass
        try:
            from backend import protecao_conta
            protecao_conta.limpar_usuario(conn, usuario_id)
        except Exception:
            pass
        # Pagamento/pedido não sobrevive à exclusão da conta (LGPD).
        for tabela in ("pagamentos_processados", "pedidos_premium"):
            if tabela in tabelas:
                conn.execute(
                    f"DELETE FROM {tabela} WHERE usuario_id = ?", (usuario_id,))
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


def _ativar_premium_conn(conn, usuario_id: int, dias: int) -> int | None:
    """Soma dias ao prazo atual; None se o usuário não existe."""
    row = conn.execute("SELECT premium_ate FROM usuarios WHERE id = ?",
                       (usuario_id,)).fetchone()
    if not row:
        return None
    ate = max(int(time.time()), row["premium_ate"] or 0) + dias * 86400
    conn.execute("UPDATE usuarios SET premium_ate = ? WHERE id = ?",
                 (ate, usuario_id))
    return ate


def ativar_premium(usuario_id: int, dias: int) -> int:
    """Admin local/testes. Webhook usa processar_pagamento (idempotente)."""
    conn = conectar()
    try:
        ate = _ativar_premium_conn(conn, usuario_id, dias)
        conn.commit()
        return ate if ate is not None else int(time.time()) + dias * 86400
    finally:
        conn.close()


def criar_pedido_premium(usuario_id: int, plano: str,
                          valor_centavos: int) -> str:
    """Congela plano+valor do checkout; o id (aleatório) vira o
    external_reference no Mercado Pago."""
    pedido_id = secrets.token_urlsafe(24)
    conn = conectar()
    try:
        conn.execute(
            "INSERT INTO pedidos_premium (id, usuario_id, plano, "
            "valor_centavos, criado_em) VALUES (?, ?, ?, ?, ?)",
            (pedido_id, usuario_id, plano, int(valor_centavos),
             int(time.time())))
        conn.commit()
        return pedido_id
    finally:
        conn.close()


def obter_pedido_premium(pedido_id: str) -> dict | None:
    conn = conectar()
    try:
        row = conn.execute(
            "SELECT * FROM pedidos_premium WHERE id = ?",
            (str(pedido_id or "")[:128],)).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


def processar_pagamento(pagamento_id: str, usuario_id: int, plano: str,
                        dias: int, valor_centavos: int) -> dict:
    """Credita Premium uma única vez por payment_id, na mesma transação
    do registro — retentativa/replay do webhook não credita de novo.

    Estorno/chargeback registrado ANTES do approved não é desfeito por
    um approved tardio do mesmo payment_id: total não credita nada;
    parcial credita só os dias líquidos (dias - dias_revogados).
    Retorna {premium_ate, ja_processado, usuario_existe, revogado}.
    """
    conn = conectar()
    try:
        conn.execute("BEGIN IMMEDIATE")
        existente = conn.execute(
            "SELECT * FROM pagamentos_processados "
            "WHERE pagamento_id = ?", (str(pagamento_id),)).fetchone()
        usuario = conn.execute(
            "SELECT premium_ate FROM usuarios WHERE id = ?",
            (usuario_id,)).fetchone()
        if existente:
            if existente["usuario_id"] != usuario_id:
                # payment_id já amarrado a outra conta: nunca credita
                # esta (referência adulterada/replay cruzado).
                conn.commit()
                return {"premium_ate": usuario["premium_ate"]
                        if usuario else None,
                        "ja_processado": True,
                        "usuario_existe": bool(usuario),
                        "revogado": existente["status"] == "revogado"}
            if existente["dias_creditados"] > 0:
                conn.commit()
                return {"premium_ate": usuario["premium_ate"]
                        if usuario else None,
                        "ja_processado": True,
                        "usuario_existe": bool(usuario),
                        "revogado": existente["status"] == "revogado"}
            # Registro prévio sem crédito = estorno chegou antes.
            dias_liquidos = max(
                0, (existente["dias"] or dias)
                - (existente["dias_revogados"] or 0))
            if (existente["valor_revogado_centavos"] or 0) >= \
                    (existente["valor_centavos"] or valor_centavos) \
                    or dias_liquidos == 0:
                conn.commit()
                return {"premium_ate": usuario["premium_ate"]
                        if usuario else None,
                        "ja_processado": True,
                        "usuario_existe": bool(usuario),
                        "revogado": True}
            conn.execute(
                "UPDATE pagamentos_processados SET dias_creditados = dias "
                "WHERE pagamento_id = ?", (str(pagamento_id),))
            ate = _ativar_premium_conn(conn, usuario_id, dias_liquidos)
            conn.commit()
            return {"premium_ate": ate, "ja_processado": False,
                    "usuario_existe": ate is not None, "revogado": False}
        conn.execute(
            "INSERT INTO pagamentos_processados "
            "(pagamento_id, usuario_id, plano, valor_centavos, "
            "processado_em, dias, status, dias_creditados) VALUES "
            "(?, ?, ?, ?, ?, ?, 'creditado', ?)",
            (str(pagamento_id), usuario_id, plano, valor_centavos,
             int(time.time()), dias, dias))
        ate = _ativar_premium_conn(conn, usuario_id, dias)
        conn.commit()
        return {"premium_ate": ate, "ja_processado": False,
                "usuario_existe": ate is not None, "revogado": False}
    finally:
        conn.close()


def revogar_pagamento(pagamento_id: str, usuario_id: int, plano: str,
                      dias: int, valor_centavos: int,
                      valor_revogado_centavos: int | None = None) -> dict:
    """Estorno/chargeback revoga o Premium DESTE pagamento, de forma
    idempotente e proporcional.

    valor_revogado_centavos é o ACUMULADO estornado no MP (None =
    total). Dias a revogar no acumulado:
    ceil(dias * valor_revogado_acumulado / valor_total); só o delta
    contra o já revogado é subtraído de premium_ate (piso: agora —
    premium já vencido continua vencido, e não se subtrai além dos
    dias creditados por este pagamento). Webhook repetido não
    subtrai 2x. Estorno antes do approved grava a revogação sem
    creditar/subtrair, e o approved tardio não credita (total) ou
    credita só o líquido (parcial). Conta inexistente: registra e
    devolve usuario_existe=False (webhook responde 200 ignorado).
    """
    conn = conectar()
    try:
        conn.execute("BEGIN IMMEDIATE")
        existente = conn.execute(
            "SELECT * FROM pagamentos_processados "
            "WHERE pagamento_id = ?", (str(pagamento_id),)).fetchone()
        usuario = conn.execute(
            "SELECT premium_ate FROM usuarios WHERE id = ?",
            (usuario_id,)).fetchone()
        if existente and existente["usuario_id"] != usuario_id:
            conn.commit()
            return {"premium_ate": usuario["premium_ate"]
                    if usuario else None,
                    "ja_revogado": True,
                    "usuario_existe": bool(usuario),
                    "dias_revogados": existente["dias_revogados"] or 0,
                    "valor_revogado_centavos":
                        existente["valor_revogado_centavos"] or 0}
        valor_total = (existente["valor_centavos"] if existente
                       else valor_centavos) or valor_centavos
        dias_total = (existente["dias"] if existente else dias) or dias
        if valor_revogado_centavos is None:
            acumulado = valor_total
        else:
            # Acumulado nunca regride nem passa do valor do pagamento.
            acumulado = max(
                existente["valor_revogado_centavos"] or 0
                if existente else 0,
                min(int(valor_revogado_centavos), valor_total))
        alvo_dias = (dias_total if acumulado >= valor_total else
                     math.ceil(dias_total * acumulado / valor_total))
        ja_dias = existente["dias_revogados"] or 0 if existente else 0
        delta = max(0, alvo_dias - ja_dias)
        status = ("revogado" if acumulado >= valor_total
                  else "parcialmente_revogado")
        agora = int(time.time())
        novo_ate = usuario["premium_ate"] if usuario else None
        if existente:
            if delta == 0 and (existente["valor_revogado_centavos"]
                               or 0) >= acumulado:
                conn.commit()
                return {"premium_ate": novo_ate, "ja_revogado": True,
                        "usuario_existe": bool(usuario),
                        "dias_revogados": ja_dias,
                        "valor_revogado_centavos": acumulado}
            conn.execute(
                "UPDATE pagamentos_processados SET status = ?, "
                "revogado_em = ?, dias_revogados = ?, "
                "valor_revogado_centavos = ? WHERE pagamento_id = ?",
                (status, agora, alvo_dias, acumulado,
                 str(pagamento_id)))
            if delta and usuario and existente["dias_creditados"] > 0:
                atual = usuario["premium_ate"] or 0
                if atual > agora:
                    novo_ate = atual - delta * 86400
                    if novo_ate <= agora:
                        novo_ate = None  # piso: agora, sem residual
                    conn.execute(
                        "UPDATE usuarios SET premium_ate = ? "
                        "WHERE id = ?", (novo_ate, usuario_id))
                # premium_ate já vencido: fica vencido como está.
        else:
            conn.execute(
                "INSERT INTO pagamentos_processados "
                "(pagamento_id, usuario_id, plano, valor_centavos, "
                "processado_em, dias, status, revogado_em, "
                "dias_creditados, dias_revogados, "
                "valor_revogado_centavos) VALUES "
                "(?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?)",
                (str(pagamento_id), usuario_id, plano, valor_centavos,
                 agora, dias, status, agora, alvo_dias, acumulado))
        conn.commit()
        return {"premium_ate": novo_ate, "ja_revogado": delta == 0,
                "usuario_existe": bool(usuario),
                "dias_revogados": alvo_dias,
                "valor_revogado_centavos": acumulado}
    finally:
        conn.close()

def trocar_senha(usuario_id: int, nova_senha: str) -> None:
    """Troca a senha e revoga TODAS as sessões (quem chamou emite uma
    nova). Token de redefinição/confirmação pendente, desafio 2FA e
    reautenticação Google também morrem: link antigo não troca a
    senha de novo depois da troca."""
    conn = conectar()
    try:
        conn.execute("UPDATE usuarios SET senha_hash = ? WHERE id = ?",
                     (_hasher.hash(nova_senha), usuario_id))
        conn.execute("DELETE FROM sessoes WHERE usuario_id = ?", (usuario_id,))
        tabelas = {r["name"] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'")}
        for tabela in ("tokens_email", "desafios_2fa", "reautenticacoes"):
            if tabela in tabelas:
                conn.execute(
                    f"DELETE FROM {tabela} WHERE usuario_id = ?",
                    (usuario_id,))
        conn.commit()
    finally:
        conn.close()


def encerrar_todas_sessoes(usuario_id: int) -> None:
    """'Sair de todos os aparelhos'."""
    conn = conectar()
    try:
        conn.execute("DELETE FROM sessoes WHERE usuario_id = ?", (usuario_id,))
        conn.commit()
    finally:
        conn.close()


def _premium_conn(conn, usuario_id: int) -> bool:
    row = conn.execute("SELECT premium_ate FROM usuarios WHERE id = ?",
                       (usuario_id,)).fetchone()
    return bool(row and row["premium_ate"]
                and row["premium_ate"] > int(time.time()))


def _gravar_item_conn(conn, usuario_id: int, carta_id: str, qtd: int,
                      wish: bool) -> None:
    if qtd <= 0 and not wish:
        conn.execute("DELETE FROM colecao WHERE usuario_id = ? AND carta_id = ?",
                     (usuario_id, carta_id))
    else:
        conn.execute(
            "INSERT INTO colecao (usuario_id, carta_id, qtd, wish) VALUES (?, ?, ?, ?) "
            "ON CONFLICT(usuario_id, carta_id) DO UPDATE SET qtd = excluded.qtd, wish = excluded.wish",
            (usuario_id, carta_id, qtd, int(wish)),
        )


def salvar_item(usuario_id: int, carta_id: str, qtd: int, wish: bool) -> None:
    conn = conectar()
    try:
        if wish and not _premium_conn(conn, usuario_id):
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
        _gravar_item_conn(conn, usuario_id, carta_id, qtd, wish)
        conn.commit()
    finally:
        conn.close()


def mesclar_colecao(usuario_id: int, itens: dict) -> dict:
    """Migração local→nuvem sem perder nada: qtd fica a maior, wish é OU.
    Uma conexão e uma transação para o lote inteiro (antes: uma conexão +
    checagem de premium por item — amplificação de IO por requisição)."""
    conn = conectar()
    try:
        atual = {r["carta_id"]: {"qtd": r["qtd"], "wish": bool(r["wish"])}
                 for r in conn.execute(
                     "SELECT carta_id, qtd, wish FROM colecao "
                     "WHERE usuario_id = ?", (usuario_id,)).fetchall()}
        premium = _premium_conn(conn, usuario_id)
        limite = limite_wishlist()
        total_wish = sum(1 for i in atual.values() if i["wish"])
        for carta_id, item in itens.items():
            if not CARTA_RE.match(carta_id):
                continue
            qtd = max(0, min(999, int(item.get("qtd") or 0)))
            existente = atual.get(carta_id, {"qtd": 0, "wish": False})
            wish = bool(item.get("wish")) or existente["wish"]
            if wish and not existente["wish"] and not premium \
                    and total_wish >= limite:
                wish = False  # wishlist grátis cheia: mantém a qtd
            if wish and not existente["wish"]:
                total_wish += 1
            nova_qtd = max(qtd, existente["qtd"])
            _gravar_item_conn(conn, usuario_id, carta_id, nova_qtd, wish)
            atual[carta_id] = {"qtd": nova_qtd, "wish": wish}
        conn.commit()
        return {k: v for k, v in atual.items() if v["qtd"] > 0 or v["wish"]}
    finally:
        conn.close()


def vincular_ou_criar_social(provedor: str, sub: str, email: str) -> int:
    """Login social: identidade conhecida entra; e-mail (já verificado pelo
    provedor) de conta manual vincula na MESMA conta; senão cria conta
    nova sem senha. Nunca duplica coleção.

    Anti pré-sequestro: o cadastro manual NÃO verifica o e-mail, então a
    conta manual pode ter sido criada por outra pessoa com senha dela.
    Ao vincular o social (e-mail verificado pelo provedor), a senha
    antiga é invalidada e as sessões existentes são encerradas — quem
    provou ser dono do e-mail é o login social."""
    email = email.lower()
    conn = conectar()
    try:
        row = conn.execute(
            "SELECT usuario_id FROM identidades WHERE provedor = ? AND sub = ?",
            (provedor, sub)).fetchone()
        if row:
            # Identidade conhecida: o provedor verificou o e-mail —
            # conta antiga (anterior à coluna) também nasce confirmada.
            conn.execute(
                "UPDATE usuarios SET email_verificado_em = "
                "COALESCE(email_verificado_em, ?) WHERE id = ?",
                (int(time.time()), row["usuario_id"]))
            conn.commit()
            return row["usuario_id"]
        row = conn.execute(
            "SELECT id, senha_hash FROM usuarios WHERE email = ?",
            (email,)).fetchone()
        if row:
            usuario_id = row["id"]
            if row["senha_hash"] is not None:
                conn.execute(
                    "UPDATE usuarios SET senha_hash = NULL WHERE id = ?",
                    (usuario_id,))
                conn.execute("DELETE FROM sessoes WHERE usuario_id = ?",
                             (usuario_id,))
        else:
            cur = conn.execute(
                "INSERT INTO usuarios (email, senha_hash, criado_em) "
                "VALUES (?, NULL, ?)", (email, int(time.time())))
            usuario_id = cur.lastrowid
        conn.execute(
            "INSERT INTO identidades (provedor, sub, usuario_id, email, criado_em) "
            "VALUES (?, ?, ?, ?, ?)",
            (provedor, sub, usuario_id, email, int(time.time())))
        # O provedor já verificou o e-mail: conta nasce confirmada.
        conn.execute(
            "UPDATE usuarios SET email_verificado_em = "
            "COALESCE(email_verificado_em, ?) WHERE id = ?",
            (int(time.time()), usuario_id))
        conn.commit()
        return usuario_id
    finally:
        conn.close()


def definir_favorito(usuario_id: int, nome: str | None,
                     imagem: str | None) -> None:
    conn = conectar()
    try:
        conn.execute(
            "UPDATE usuarios SET favorito_nome = ?, favorito_imagem = ? "
            "WHERE id = ?", (nome, imagem, usuario_id))
        conn.commit()
    finally:
        conn.close()


def definir_tema(usuario_id: int, tema: str | None) -> None:
    conn = conectar()
    try:
        conn.execute("UPDATE usuarios SET tema = ? WHERE id = ?",
                     (tema, usuario_id))
        conn.commit()
    finally:
        conn.close()


def identidade_confere(usuario_id: int, provedor: str, sub: str) -> bool:
    """A identidade social é mesmo desta conta? (reautenticação)."""
    conn = conectar()
    try:
        row = conn.execute(
            "SELECT 1 FROM identidades WHERE usuario_id = ? AND "
            "provedor = ? AND sub = ?",
            (usuario_id, provedor, sub)).fetchone()
        return bool(row)
    finally:
        conn.close()
