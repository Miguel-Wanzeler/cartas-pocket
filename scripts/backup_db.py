"""Backup do SQLite (contas/coleções/trocas) com a API de backup do
próprio SQLite — consistente mesmo com o app no ar (WAL), sem copiar
arquivo pela metade.

Uso:
  .venv/bin/python scripts/backup_db.py [diretorio] [manter]
Padrão: diretorio = CARTAS_POCKET_BACKUP_DIR ou <pasta do banco>/backups,
manter = 14 backups mais recentes (os velhos são apagados).
Cada backup passa por PRAGMA integrity_check antes de valer.
Restauração e agendamento: docs/backup.md.
"""
import sqlite3
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from backend import contas  # noqa: E402


def fazer_backup(destino_dir: Path, manter: int = 14) -> Path:
    origem = contas.caminho_db()
    if not origem.exists():
        raise SystemExit(f"Banco não encontrado: {origem}")
    destino_dir.mkdir(parents=True, exist_ok=True)
    carimbo = time.strftime("%Y%m%d-%H%M%S")
    destino = destino_dir / f"cartas-pocket-{carimbo}.db"
    fonte = sqlite3.connect(f"file:{origem}?mode=ro", uri=True)
    try:
        alvo = sqlite3.connect(destino)
        try:
            fonte.backup(alvo)
            ok = alvo.execute("PRAGMA integrity_check").fetchone()[0]
        finally:
            alvo.close()
    finally:
        fonte.close()
    if ok != "ok":
        destino.unlink(missing_ok=True)
        raise SystemExit(f"Backup reprovado no integrity_check: {ok}")
    backups = sorted(destino_dir.glob("cartas-pocket-*.db"))
    for velho in backups[:-manter] if manter > 0 else []:
        velho.unlink(missing_ok=True)
    return destino


def main() -> int:
    import os
    padrao = os.environ.get("CARTAS_POCKET_BACKUP_DIR") or str(
        contas.caminho_db().parent / "backups")
    destino_dir = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(padrao)
    manter = int(sys.argv[2]) if len(sys.argv) > 2 else 14
    destino = fazer_backup(destino_dir, manter)
    print(f"Backup OK: {destino} ({destino.stat().st_size} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
