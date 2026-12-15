"""Admin local (teste): ativa Premium para um e-mail, sem pagamento.

Uso: .venv/bin/python scripts/premium_admin.py email@exemplo.com 30
Só roda onde o banco está (servidor). Não exponha isto na web.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from backend import contas  # noqa: E402


def main() -> int:
    if len(sys.argv) != 3:
        print(__doc__)
        return 2
    email, dias = sys.argv[1].strip().lower(), int(sys.argv[2])
    conn = contas.conectar()
    try:
        row = conn.execute("SELECT id FROM usuarios WHERE email = ?",
                           (email,)).fetchone()
    finally:
        conn.close()
    if not row:
        print(f"Conta não encontrada: {email}")
        return 1
    ate = contas.ativar_premium(row["id"], dias)
    print(f"Premium ativo para {email} por +{dias} dias (premium_ate={ate})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
