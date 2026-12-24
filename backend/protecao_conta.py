"""Proteção de conta: confirmação/recuperação por e-mail, 2FA (TOTP),
sessões/dispositivos e regras anti-vazamento de contato.

Decisão de sessão (docs/seguranca-jwt-e-contas.md): continua o cookie
opaco httpOnly com SHA-256 no banco (revogável na hora) — JWT não
entra por moda num web/PWA same-site. Este módulo fecha os buracos
que faltavam em volta dele:

- Tokens de e-mail (confirmar conta / redefinir senha): aleatórios,
  guardados só como SHA-256, uso único, validade curta, um ativo por
  tipo; redefinir senha revoga todas as sessões.
- 2FA TOTP opcional (RFC 6238, SHA-1/6 dígitos/30s — o que os apps
  autenticadores esperam), segredo cifrado em repouso (Fernet, chave
  derivada de CARTAS_POCKET_SECRET), anti-replay por passo, códigos
  de recuperação de uso único guardados como hash. Sem a env do
  segredo, 2FA não liga (nada de segredo efêmero que quebra no
  restart e tranca o usuário fora).
- Desafio de login 2FA: cookie httpOnly curto (5 min), hash no banco,
  no máximo 5 tentativas — a senha certa sozinha não cria sessão.
- Sessões listáveis/revogáveis por dispositivo (criada/último uso/
  agente truncado), sem expor o token.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import os
import re
import secrets
import struct
import threading
import time
from urllib.parse import quote

from backend import contas

TTL_CONFIRMACAO = 24 * 3600
TTL_REDEFINICAO = 3600
TTL_DESAFIO_2FA = 300
MAX_TENTATIVAS_DESAFIO = 5
COOLDOWN_TOKEN = 60  # segundos entre emissões do mesmo tipo
# Teto ACUMULADO de falhas 2FA por conta (atravessa desafios novos):
# sem isto, pedir desafio novo zerava a trava e o chute era infinito.
MAX_FALHAS_2FA = 10
JANELA_FALHAS_2FA = 24 * 3600  # falhas mais velhas que 24h expiram
BLOQUEIO_2FA_SEGUNDOS = 1800  # 10 falhas acumuladas: 30 min sem 2FA
TTL_REAUTENTICACAO = 600  # reauth Google p/ ação sensível: 10 min

_preparados: set[str] = set()
_preparar_lock = threading.Lock()


class ProtecaoInvalida(Exception):
    """Regra violada (mensagem pronta para o usuário)."""


class ProtecaoIndisponivel(Exception):
    """Falta configuração no servidor (ex.: CARTAS_POCKET_SECRET)."""


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _conn():
    conn = contas.conectar()
    caminho = str(contas.caminho_db())
    with _preparar_lock:
        if caminho not in _preparados:
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS tokens_email (
                    token_hash TEXT PRIMARY KEY,
                    usuario_id INTEGER NOT NULL
                        REFERENCES usuarios(id) ON DELETE CASCADE,
                    tipo TEXT NOT NULL
                        CHECK (tipo IN ('confirmacao', 'redefinicao')),
                    expira_em INTEGER NOT NULL,
                    usado_em INTEGER,
                    criado_em INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS totp (
                    usuario_id INTEGER PRIMARY KEY
                        REFERENCES usuarios(id) ON DELETE CASCADE,
                    segredo_cifrado TEXT NOT NULL,
                    confirmado_em INTEGER,
                    ultimo_passo INTEGER NOT NULL DEFAULT 0
                );
                CREATE TABLE IF NOT EXISTS codigos_recuperacao (
                    codigo_hash TEXT PRIMARY KEY,
                    usuario_id INTEGER NOT NULL
                        REFERENCES usuarios(id) ON DELETE CASCADE,
                    usado_em INTEGER
                );
                CREATE TABLE IF NOT EXISTS desafios_2fa (
                    token_hash TEXT PRIMARY KEY,
                    usuario_id INTEGER NOT NULL
                        REFERENCES usuarios(id) ON DELETE CASCADE,
                    expira_em INTEGER NOT NULL,
                    tentativas INTEGER NOT NULL DEFAULT 0
                );
                CREATE TABLE IF NOT EXISTS falhas_2fa (
                    usuario_id INTEGER NOT NULL
                        REFERENCES usuarios(id) ON DELETE CASCADE,
                    ts INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS bloqueios_2fa (
                    usuario_id INTEGER PRIMARY KEY
                        REFERENCES usuarios(id) ON DELETE CASCADE,
                    ate INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS reautenticacoes (
                    token_hash TEXT PRIMARY KEY,
                    usuario_id INTEGER NOT NULL
                        REFERENCES usuarios(id) ON DELETE CASCADE,
                    acao TEXT NOT NULL,
                    expira_em INTEGER NOT NULL,
                    sessao_hash TEXT
                );
            """)
            # Colunas novas em tabelas existentes (migração aditiva).
            colunas_u = {c["name"] for c in
                         conn.execute("PRAGMA table_info(usuarios)")}
            if "email_verificado_em" not in colunas_u:
                conn.execute("ALTER TABLE usuarios ADD COLUMN "
                             "email_verificado_em INTEGER")
            colunas_r = {c["name"] for c in conn.execute(
                "PRAGMA table_info(reautenticacoes)")}
            if "sessao_hash" not in colunas_r:
                conn.execute("ALTER TABLE reautenticacoes ADD COLUMN "
                             "sessao_hash TEXT")
            colunas_s = {c["name"] for c in
                         conn.execute("PRAGMA table_info(sessoes)")}
            for coluna, tipo in (("criado_em", "INTEGER"),
                                 ("ultimo_uso_em", "INTEGER"),
                                 ("agente", "TEXT")):
                if coluna not in colunas_s:
                    conn.execute(
                        f"ALTER TABLE sessoes ADD COLUMN {coluna} {tipo}")
            conn.commit()
            _preparados.add(caminho)
    return conn


def preparar() -> None:
    """Garante tabelas/colunas (chamado na subida e nos testes)."""
    _conn().close()


# -- política de senha ---------------------------------------------------
_SENHAS_COMUNS = {
    "12345678", "123456789", "1234567890", "senha123", "password",
    "password1", "qwerty123", "11111111", "00000000", "abc12345",
    "pokemon123", "pikachu123", "charizard", "minecraft", "futebol123",
    "brasil123", "amor1234", "deus1234", "admin123", "letmein123",
}


def senha_forte(senha: str, email: str = "") -> bool:
    """Para senha NOVA (cadastro/troca/redefinição): 10–128, fora da
    lista de comuns e diferente da parte local do e-mail. Senha antiga
    continua entrando (login não usa isto)."""
    if not (10 <= len(senha or "") <= 128):
        return False
    normalizada = senha.strip().lower()
    if normalizada in _SENHAS_COMUNS:
        return False
    local = (email or "").split("@")[0].strip().lower()
    return not (local and normalizada == local)


# -- contato em texto público ---------------------------------------------
_EMAIL_TEXTO_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
# Telefone BR: (11) 98765-4321, 11 98765 4321, +55..., ou 10-11 dígitos
# seguidos. Carta "123/456" e preço não casam (poucos dígitos).
_TELEFONE_RE = re.compile(
    r"(?:\+?55[\s.-]?)?(?:\(?\d{2}\)?[\s.-]?)?9?\d{4}[\s.-]\d{4}\b"
    r"|\b\d{10,11}\b")


def contem_contato(texto: str) -> bool:
    """E-mail/telefone em texto que vai ficar PÚBLICO (procura da
    oferta, título de fichário): barra antes de publicar. Mensagem
    privada de proposta não usa isto — lá o contato é escolha dos dois."""
    texto = str(texto or "")
    return bool(_EMAIL_TEXTO_RE.search(texto)
                or _TELEFONE_RE.search(texto))


# -- tokens de e-mail ------------------------------------------------------
def emitir_token(usuario_id: int, tipo: str) -> str:
    """Token em claro (vai só no link do e-mail). Invalida o anterior
    do mesmo tipo; cooldown evita flood de e-mail."""
    if tipo not in ("confirmacao", "redefinicao"):
        raise ValueError("tipo de token inválido")
    agora = int(time.time())
    ttl = TTL_CONFIRMACAO if tipo == "confirmacao" else TTL_REDEFINICAO
    conn = _conn()
    try:
        ultimo = conn.execute(
            "SELECT MAX(criado_em) AS m FROM tokens_email "
            "WHERE usuario_id = ? AND tipo = ?",
            (usuario_id, tipo)).fetchone()["m"]
        if ultimo and agora - ultimo < COOLDOWN_TOKEN:
            raise ProtecaoInvalida(
                "Acabamos de enviar um e-mail. Espera um minuto e "
                "confere a caixa de entrada (e o spam).")
        conn.execute(
            "UPDATE tokens_email SET usado_em = ? WHERE usuario_id = ? "
            "AND tipo = ? AND usado_em IS NULL",
            (agora, usuario_id, tipo))
        token = secrets.token_urlsafe(32)
        conn.execute(
            "INSERT INTO tokens_email (token_hash, usuario_id, tipo, "
            "expira_em, usado_em, criado_em) VALUES (?, ?, ?, ?, NULL, ?)",
            (_hash(token), usuario_id, tipo, agora + ttl, agora))
        conn.commit()
        return token
    finally:
        conn.close()


def _consumir_token(token: str, tipo: str) -> int | None:
    """Uso único atômico: marca usado e devolve o usuário, ou None."""
    if not token or len(token) > 200:
        return None
    agora = int(time.time())
    conn = _conn()
    try:
        cur = conn.execute(
            "UPDATE tokens_email SET usado_em = ? WHERE token_hash = ? "
            "AND tipo = ? AND usado_em IS NULL AND expira_em > ?",
            (agora, _hash(token), tipo, agora))
        if cur.rowcount == 0:
            conn.commit()
            return None
        row = conn.execute(
            "SELECT usuario_id FROM tokens_email WHERE token_hash = ?",
            (_hash(token),)).fetchone()
        conn.commit()
        return row["usuario_id"] if row else None
    finally:
        conn.close()


def email_verificado(usuario_id: int) -> bool:
    conn = _conn()
    try:
        row = conn.execute(
            "SELECT email_verificado_em FROM usuarios WHERE id = ?",
            (usuario_id,)).fetchone()
        return bool(row and row["email_verificado_em"])
    finally:
        conn.close()


def marcar_email_verificado(usuario_id: int) -> None:
    conn = _conn()
    try:
        conn.execute(
            "UPDATE usuarios SET email_verificado_em = "
            "COALESCE(email_verificado_em, ?) WHERE id = ?",
            (int(time.time()), usuario_id))
        conn.commit()
    finally:
        conn.close()


def confirmar_email(token: str) -> bool:
    usuario_id = _consumir_token(token, "confirmacao")
    if usuario_id is None:
        return False
    marcar_email_verificado(usuario_id)
    return True


def redefinir_senha(token: str, nova_senha: str) -> bool:
    """Consome o token, troca a senha (revoga TODAS as sessões) e
    marca o e-mail verificado — quem clicou provou ser dono dele."""
    usuario_id = _consumir_token(token, "redefinicao")
    if usuario_id is None:
        return False
    contas.trocar_senha(usuario_id, nova_senha)
    marcar_email_verificado(usuario_id)
    conn = _conn()
    try:  # outros tokens pendentes morrem junto
        conn.execute(
            "UPDATE tokens_email SET usado_em = ? WHERE usuario_id = ? "
            "AND usado_em IS NULL", (int(time.time()), usuario_id))
        conn.commit()
    finally:
        conn.close()
    return True


def usuario_por_email(email: str) -> dict | None:
    conn = _conn()
    try:
        row = conn.execute(
            "SELECT id, email, senha_hash IS NOT NULL AS tem_senha "
            "FROM usuarios WHERE email = ?",
            ((email or "").strip().lower(),)).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


def usuario_por_email_por_id(usuario_id: int) -> dict | None:
    conn = _conn()
    try:
        row = conn.execute(
            "SELECT id, email FROM usuarios WHERE id = ?",
            (usuario_id,)).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


# -- TOTP (2FA) --------------------------------------------------------------
def _fernet():
    segredo = os.environ.get("CARTAS_POCKET_SECRET", "").strip()
    if len(segredo) < 32:
        raise ProtecaoIndisponivel(
            "2FA precisa de CARTAS_POCKET_SECRET forte (32+ caracteres) "
            "no servidor — sem ele o segredo do autenticador não pode "
            "ficar guardado com segurança.")
    from cryptography.fernet import Fernet
    chave = base64.urlsafe_b64encode(
        hashlib.sha256(segredo.encode()).digest())
    return Fernet(chave)


def tem_2fa(usuario_id: int) -> bool:
    conn = _conn()
    try:
        row = conn.execute(
            "SELECT confirmado_em FROM totp WHERE usuario_id = ?",
            (usuario_id,)).fetchone()
        return bool(row and row["confirmado_em"])
    finally:
        conn.close()


def _codigo_totp(segredo: bytes, passo: int) -> str:
    digest = hmac.new(segredo, struct.pack(">Q", passo),
                      hashlib.sha1).digest()
    desloc = digest[-1] & 0x0F
    valor = struct.unpack(">I", digest[desloc:desloc + 4])[0] & 0x7FFFFFFF
    return f"{valor % 1_000_000:06d}"


def iniciar_2fa(usuario_id: int, email: str) -> dict:
    """Gera segredo pendente (só ativa ao confirmar com um código).
    Devolve o segredo em base32 + URI otpauth uma única vez."""
    if tem_2fa(usuario_id):
        raise ProtecaoInvalida(
            "2FA já está ativo. Desativa o atual antes de gerar outro.")
    fernet = _fernet()
    segredo = secrets.token_bytes(20)
    base32 = base64.b32encode(segredo).decode().rstrip("=")
    conn = _conn()
    try:
        conn.execute(
            "INSERT INTO totp (usuario_id, segredo_cifrado, "
            "confirmado_em, ultimo_passo) VALUES (?, ?, NULL, 0) "
            "ON CONFLICT(usuario_id) DO UPDATE SET "
            "segredo_cifrado = excluded.segredo_cifrado, "
            "confirmado_em = NULL, ultimo_passo = 0",
            (usuario_id, fernet.encrypt(segredo).decode()))
        conn.commit()
    finally:
        conn.close()
    rotulo = quote(f"Cartas Pocket:{email}")
    return {"segredo": base32,
            "otpauth": f"otpauth://totp/{rotulo}?secret={base32}"
                       "&issuer=Cartas%20Pocket&digits=6&period=30"}


def _verificar_totp_conn(conn, usuario_id: int, codigo: str) -> bool:
    row = conn.execute(
        "SELECT segredo_cifrado, confirmado_em, ultimo_passo FROM totp "
        "WHERE usuario_id = ?", (usuario_id,)).fetchone()
    if not row:
        return False
    try:
        segredo = _fernet().decrypt(row["segredo_cifrado"].encode())
    except Exception:
        return False
    codigo = re.sub(r"\D", "", str(codigo or ""))
    if len(codigo) != 6:
        return False
    passo_atual = int(time.time()) // 30
    for passo in (passo_atual - 1, passo_atual, passo_atual + 1):
        if passo <= row["ultimo_passo"]:
            continue  # anti-replay: código já usado não entra de novo
        if hmac.compare_digest(_codigo_totp(segredo, passo), codigo):
            conn.execute(
                "UPDATE totp SET ultimo_passo = ? WHERE usuario_id = ?",
                (passo, usuario_id))
            return True
    return False


def _2fa_bloqueado_conn(conn, usuario_id: int) -> bool:
    row = conn.execute(
        "SELECT ate FROM bloqueios_2fa WHERE usuario_id = ?",
        (usuario_id,)).fetchone()
    return bool(row and row["ate"] > int(time.time()))


def _registrar_falha_2fa_conn(conn, usuario_id: int) -> None:
    agora = int(time.time())
    conn.execute("INSERT INTO falhas_2fa (usuario_id, ts) VALUES (?, ?)",
                 (usuario_id, agora))
    conn.execute("DELETE FROM falhas_2fa WHERE usuario_id = ? AND ts < ?",
                 (usuario_id, agora - JANELA_FALHAS_2FA))
    n = conn.execute(
        "SELECT COUNT(*) AS n FROM falhas_2fa WHERE usuario_id = ?",
        (usuario_id,)).fetchone()["n"]
    if n >= MAX_FALHAS_2FA:
        conn.execute(
            "INSERT INTO bloqueios_2fa (usuario_id, ate) VALUES (?, ?) "
            "ON CONFLICT(usuario_id) DO UPDATE SET ate = excluded.ate",
            (usuario_id, agora + BLOQUEIO_2FA_SEGUNDOS))
        conn.execute("DELETE FROM falhas_2fa WHERE usuario_id = ?",
                     (usuario_id,))


def bloqueio_2fa_restante(usuario_id: int) -> int:
    """Segundos restantes da trava de 2FA da conta (0 = livre).
    Persistente no banco: sobrevive a restart, troca de IP e
    re-login; senha certa NÃO zera — só sucesso no 2FA limpa."""
    conn = _conn()
    try:
        row = conn.execute(
            "SELECT ate FROM bloqueios_2fa WHERE usuario_id = ?",
            (usuario_id,)).fetchone()
        if not row:
            return 0
        return max(0, row["ate"] - int(time.time()))
    finally:
        conn.close()


def _limpar_falhas_2fa_conn(conn, usuario_id: int) -> None:
    conn.execute("DELETE FROM falhas_2fa WHERE usuario_id = ?",
                 (usuario_id,))
    conn.execute("DELETE FROM bloqueios_2fa WHERE usuario_id = ?",
                 (usuario_id,))


def confirmar_2fa(usuario_id: int, codigo: str,
                  token_sessao_atual: str | None = None) -> list[str]:
    """Ativa o 2FA pendente e devolve 10 códigos de recuperação
    (mostrados uma vez; no banco ficam só os hashes)."""
    conn = _conn()
    try:
        row = conn.execute(
            "SELECT confirmado_em FROM totp WHERE usuario_id = ?",
            (usuario_id,)).fetchone()
        if not row or row["confirmado_em"]:
            raise ProtecaoInvalida("Nenhum 2FA pendente para confirmar.")
        if _2fa_bloqueado_conn(conn, usuario_id):
            raise ProtecaoInvalida(
                "Muitas tentativas de código. Espera alguns minutos.")
        if not _verificar_totp_conn(conn, usuario_id, codigo):
            _registrar_falha_2fa_conn(conn, usuario_id)
            conn.commit()
            raise ProtecaoInvalida(
                "Código não confere. Confere o relógio do celular e "
                "tenta o código atual do autenticador.")
        conn.execute(
            "UPDATE totp SET confirmado_em = ? WHERE usuario_id = ?",
            (int(time.time()), usuario_id))
        conn.execute("DELETE FROM codigos_recuperacao "
                     "WHERE usuario_id = ?", (usuario_id,))
        codigos = []
        for _ in range(10):
            codigo_rec = "-".join(
                secrets.token_hex(2).upper() for _ in range(3))
            codigos.append(codigo_rec)
            conn.execute(
                "INSERT INTO codigos_recuperacao (codigo_hash, "
                "usuario_id, usado_em) VALUES (?, ?, NULL)",
                (_hash(codigo_rec.replace("-", "")), usuario_id))
        _limpar_falhas_2fa_conn(conn, usuario_id)
        # Ativar 2FA revoga as OUTRAS sessões: sessão antiga/roubada
        # não continua dentro depois que o dono ligou a proteção.
        if token_sessao_atual:
            conn.execute(
                "DELETE FROM sessoes WHERE usuario_id = ? AND "
                "token_hash != ?", (usuario_id, _hash(token_sessao_atual)))
        else:
            conn.execute("DELETE FROM sessoes WHERE usuario_id = ?",
                         (usuario_id,))
        conn.commit()
        return codigos
    finally:
        conn.close()


def verificar_2fa(usuario_id: int, codigo: str) -> bool:
    """Código do autenticador OU código de recuperação (uso único).
    Falhas acumulam POR CONTA atravessando desafios/re-logins/IPs:
    10 erros (janela de 24h) bloqueiam a verificação por 30 min;
    sucesso zera o contador."""
    conn = _conn()
    try:
        if _2fa_bloqueado_conn(conn, usuario_id):
            return False
        if _verificar_totp_conn(conn, usuario_id, codigo):
            _limpar_falhas_2fa_conn(conn, usuario_id)
            conn.commit()
            return True
        limpo = re.sub(r"[^A-Za-z0-9]", "", str(codigo or "")).upper()
        if len(limpo) == 12:
            cur = conn.execute(
                "UPDATE codigos_recuperacao SET usado_em = ? WHERE "
                "codigo_hash = ? AND usuario_id = ? AND usado_em IS NULL",
                (int(time.time()), _hash(limpo), usuario_id))
            if cur.rowcount > 0:
                _limpar_falhas_2fa_conn(conn, usuario_id)
                conn.commit()
                return True
        _registrar_falha_2fa_conn(conn, usuario_id)
        conn.commit()
        return False
    finally:
        conn.close()


def desativar_2fa(usuario_id: int,
                  token_sessao_atual: str | None = None) -> None:
    conn = _conn()
    try:
        conn.execute("DELETE FROM totp WHERE usuario_id = ?",
                     (usuario_id,))
        # Mudar a postura de segurança revoga as outras sessões.
        if token_sessao_atual:
            conn.execute(
                "DELETE FROM sessoes WHERE usuario_id = ? AND "
                "token_hash != ?", (usuario_id, _hash(token_sessao_atual)))
        conn.execute("DELETE FROM codigos_recuperacao "
                     "WHERE usuario_id = ?", (usuario_id,))
        conn.execute("DELETE FROM desafios_2fa WHERE usuario_id = ?",
                     (usuario_id,))
        conn.commit()
    finally:
        conn.close()


# -- desafio de login 2FA ------------------------------------------------------
def criar_desafio(usuario_id: int) -> str:
    if bloqueio_2fa_restante(usuario_id) > 0:
        raise ProtecaoInvalida(
            "Muitas tentativas de código 2FA nesta conta. "
            "Espera o bloqueio passar e tenta de novo.")
    token = secrets.token_urlsafe(32)
    conn = _conn()
    try:
        conn.execute(
            "DELETE FROM desafios_2fa WHERE usuario_id = ? OR "
            "expira_em <= ?", (usuario_id, int(time.time())))
        conn.execute(
            "INSERT INTO desafios_2fa (token_hash, usuario_id, "
            "expira_em, tentativas) VALUES (?, ?, ?, 0)",
            (_hash(token), usuario_id, int(time.time()) + TTL_DESAFIO_2FA))
        conn.commit()
        return token
    finally:
        conn.close()


def usuario_do_desafio(token: str) -> int | None:
    """Dono de um desafio 2FA ainda válido (p/ checar a trava)."""
    if not token:
        return None
    conn = _conn()
    try:
        row = conn.execute(
            "SELECT usuario_id FROM desafios_2fa "
            "WHERE token_hash = ? AND expira_em > ?",
            (_hash(token), int(time.time()))).fetchone()
        return row["usuario_id"] if row else None
    finally:
        conn.close()


def responder_desafio(token: str, codigo: str) -> int | None:
    """Devolve o usuario_id se o código confere; None se não (e conta
    a tentativa — 5 erros matam o desafio)."""
    if not token:
        return None
    conn = _conn()
    try:
        row = conn.execute(
            "SELECT usuario_id, expira_em, tentativas FROM desafios_2fa "
            "WHERE token_hash = ?", (_hash(token),)).fetchone()
        if not row or row["expira_em"] <= int(time.time()):
            return None
        usuario_id = row["usuario_id"]
    finally:
        conn.close()
    if verificar_2fa(usuario_id, codigo):
        conn = _conn()
        try:
            conn.execute("DELETE FROM desafios_2fa WHERE token_hash = ?",
                         (_hash(token),))
            conn.commit()
        finally:
            conn.close()
        return usuario_id
    conn = _conn()
    try:
        conn.execute(
            "UPDATE desafios_2fa SET tentativas = tentativas + 1 "
            "WHERE token_hash = ?", (_hash(token),))
        conn.execute(
            "DELETE FROM desafios_2fa WHERE token_hash = ? AND "
            "tentativas >= ?", (_hash(token), MAX_TENTATIVAS_DESAFIO))
        conn.commit()
    finally:
        conn.close()
    return None


# -- sessões / dispositivos ------------------------------------------------------
def listar_sessoes(usuario_id: int, token_atual: str | None) -> list[dict]:
    """Sessões ativas sem expor token: o id é o hash (não serve como
    credencial — o servidor hasheia de novo o que chega no cookie)."""
    conn = _conn()
    try:
        rows = conn.execute(
            "SELECT token_hash, expira_em, criado_em, ultimo_uso_em, "
            "agente FROM sessoes WHERE usuario_id = ? AND expira_em > ? "
            "ORDER BY COALESCE(ultimo_uso_em, criado_em, 0) DESC",
            (usuario_id, int(time.time()))).fetchall()
        atual = _hash(token_atual) if token_atual else None
        return [{"id": r["token_hash"], "expira_em": r["expira_em"],
                 "criado_em": r["criado_em"],
                 "ultimo_uso_em": r["ultimo_uso_em"],
                 "agente": r["agente"] or "",
                 "atual": r["token_hash"] == atual} for r in rows]
    finally:
        conn.close()


def revogar_sessao(usuario_id: int, sessao_id: str) -> bool:
    conn = _conn()
    try:
        cur = conn.execute(
            "DELETE FROM sessoes WHERE token_hash = ? AND usuario_id = ?",
            (str(sessao_id or "")[:128], usuario_id))
        conn.commit()
        return cur.rowcount > 0
    finally:
        conn.close()


def revogar_outras_sessoes(usuario_id: int, token_atual: str) -> int:
    conn = _conn()
    try:
        cur = conn.execute(
            "DELETE FROM sessoes WHERE usuario_id = ? AND token_hash != ?",
            (usuario_id, _hash(token_atual or "")))
        conn.commit()
        return cur.rowcount
    finally:
        conn.close()


def limpar_usuario(conn, usuario_id: int) -> None:
    """Exclusão de conta: além do CASCADE, apaga explícito (tabelas
    podem não existir em banco antigo)."""
    tabelas = {r["name"] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table'")}
    for tabela in ("tokens_email", "totp", "codigos_recuperacao",
                   "desafios_2fa", "falhas_2fa", "bloqueios_2fa",
                   "reautenticacoes"):
        if tabela in tabelas:
            conn.execute(f"DELETE FROM {tabela} WHERE usuario_id = ?",
                         (usuario_id,))


# -- reautenticação (conta só-Google, ação sensível) ------------------------
ACOES_REAUTENTICACAO = ("excluir-conta", "2fa")


def criar_reautenticacao(usuario_id: int, acao: str,
                         token_sessao: str | None = None) -> str:
    """Prova fresca (login Google repetido) válida 10 min, amarrada à
    conta, à ação E à sessão atual. Cookie httpOnly guarda o token;
    banco, só os hashes."""
    if acao not in ACOES_REAUTENTICACAO:
        raise ValueError("ação de reautenticação inválida")
    token = secrets.token_urlsafe(32)
    conn = _conn()
    try:
        conn.execute(
            "DELETE FROM reautenticacoes WHERE usuario_id = ? OR "
            "expira_em <= ?", (usuario_id, int(time.time())))
        conn.execute(
            "INSERT INTO reautenticacoes (token_hash, usuario_id, acao, "
            "expira_em, sessao_hash) VALUES (?, ?, ?, ?, ?)",
            (_hash(token), usuario_id, acao,
             int(time.time()) + TTL_REAUTENTICACAO,
             _hash(token_sessao) if token_sessao else None))
        conn.commit()
        return token
    finally:
        conn.close()


def reautenticacao_valida(token: str | None, usuario_id: int,
                          acao: str,
                          token_sessao: str | None = None) -> bool:
    if not token:
        return False
    conn = _conn()
    try:
        row = conn.execute(
            "SELECT sessao_hash FROM reautenticacoes WHERE "
            "token_hash = ? AND usuario_id = ? AND acao = ? AND "
            "expira_em > ?",
            (_hash(token), usuario_id, acao, int(time.time()))).fetchone()
        if not row:
            return False
        if token_sessao:
            # Prova vale só na sessão que reautenticou.
            return bool(row["sessao_hash"]) and hmac.compare_digest(
                row["sessao_hash"], _hash(token_sessao))
        return True
    finally:
        conn.close()
