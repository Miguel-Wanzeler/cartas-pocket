# Backup do banco (SQLite no volume do Railway)

O banco guarda contas, coleções, trocas e pagamentos processados.
Perder o volume sem backup = perder tudo. Três camadas:

## 1. Volume persistente (obrigatório)

No Railway: serviço → **Volumes** → montar em ex. `/data` e definir
`CARTAS_POCKET_DB=/data/cartas-pocket.db`. Sem isso, cada deploy
recomeça o banco do zero. Confirmar no painel que o volume existe e
que a variável aponta para dentro dele.

## 2. Backup consistente (script pronto)

```bash
.venv/bin/python scripts/backup_db.py            # <pasta do banco>/backups, mantém 14
.venv/bin/python scripts/backup_db.py /data/backups 30
```

Usa a API de backup do SQLite (consistente com o app no ar, WAL) e
confere `integrity_check` antes de aceitar o arquivo. Agendar:
- **Railway Cron** (serviço separado no mesmo projeto/volume) diário
  rodando o script; ou
- cron do sistema onde o banco estiver.
Backup dentro do mesmo volume protege de corrupção/erro humano, **não**
de perder o volume — por isso a camada 3.

## 3. Cópia fora do volume

Periodicamente (ex.: semanal), baixar o backup mais recente para fora
do Railway (PC do Miguel ou armazenamento dele). O arquivo contém
e-mails e hashes de senha: guardar como dado sensível, nunca em repo
público nem link aberto.

## Restauração (testar antes de precisar)

1. Parar o serviço (ou apontar para um banco de teste).
2. Copiar o backup para o caminho de `CARTAS_POCKET_DB`
   (apagar `-wal`/`-shm` antigos do lado).
3. Subir e conferir: `/api/saude`, login, coleção, trocas.
4. Teste de restauração recomendado a cada troca de rotina: restaurar
   num caminho temporário e rodar `PRAGMA integrity_check` + contar
   usuários/coleções.

## O que NÃO é backup

- Cache da TCGdex (`backend/data/cache/`): descartável, volta sozinho.
- Export CSV do usuário: é direito dele (LGPD), não substitui o banco.
