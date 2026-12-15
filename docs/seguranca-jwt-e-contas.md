# Sessão: cookie opaco ou JWT? (decisão 15/12/2026)

Pedido do Miguel: reavaliar com JWT e todas as melhorias para proteger
os usuários. Avaliação honesta abaixo — **a decisão é manter o cookie
opaco atual** e fechar os buracos em volta dele (confirmação de
e-mail, recuperação de senha, 2FA, sessões por dispositivo). JWT fica
documentado como caminho se um dia houver app nativo/API pública.

## O que existe hoje

- Token aleatório de 256 bits (`secrets.token_urlsafe(32)`) num cookie
  `httpOnly` + `SameSite=Lax` + `Secure` (automático no Railway).
- No banco fica **só o SHA-256** do token, com expiração (30 dias,
  + ociosidade máxima) — vazamento do banco não entrega sessão.
- Revogação **imediata e real**: trocar senha, "sair de tudo", excluir
  conta, revogar um dispositivo e o vínculo Google apagam linhas da
  tabela `sessoes` e a sessão morre na hora.
- JavaScript nunca vê o token (httpOnly): XSS não rouba a sessão
  (e o CSP `script-src 'self'` + escape consistente reduzem o XSS).
- CSRF barrado por `SameSite=Lax` + header próprio obrigatório nas
  mutações + checagem de `Origin` quando presente.

## O que JWT traria (e o que custaria)

JWT "de verdade" para sessão web seria: access token curto (5–15 min)
+ refresh token rotativo com detecção de reuso, guardados onde?
- Em `localStorage`: qualquer XSS rouba os dois — **pior** que hoje.
- Em cookie httpOnly: volta a ser cookie, mas o access token válido
  **não revoga** antes de expirar (trocar senha/sair de tudo não mata
  o access já emitido), a menos que se consulte uma denylist no banco
  a cada pedido — aí é uma sessão opaca com passos extras.
- Refresh rotativo com detecção de reuso é bom, mas exige guardar o
  refresh (hash) no banco do mesmo jeito que hoje guardamos a sessão.
- Ganhos reais do JWT: validar sem ir ao banco (escala com muitas
  réplicas/serviços) e cliente nativo/API de terceiros com
  `Authorization: Bearer`. Hoje é **uma** instância Railway com SQLite
  e cliente web/PWA same-site: ir ao banco é uma consulta indexada
  barata, e não há terceiro consumindo a API.

Trocar por JWT aqui seria trocar revogação imediata e simplicidade
por moda, com risco novo (alg confusion, chave de assinatura,
expiração mal configurada, token em log/URL). **Não vale.**

## Quando revisitar

- App nativo de verdade (lojas) ou API pública/parceiros: aí sim,
  access JWT curto (RS256/EdDSA, `iss`/`aud`/`exp` validados, chave
  fora do código) + refresh rotativo com hash no banco e detecção de
  reuso (reuso = revoga a família inteira), refresh só em cookie
  httpOnly (web) ou armazenamento seguro do sistema (nativo).
- Várias réplicas sem banco compartilhado de sessão: primeiro passo
  seria Postgres, não JWT.

## Melhorias que entraram junto (15/12/2026)

- **Confirmação de e-mail + recuperação de senha** (`backend/correio.py`
  + `backend/protecao_conta.py`): estrutura pronta, liga com env de
  provedor (Resend ou SMTP). Sem credencial, nada é enviado/simulado.
  Token de uso único, hash no banco, validade curta, link com token
  no fragmento `#` (não vai para log), resposta sempre genérica
  (não revela se o e-mail tem conta), redefinir revoga as sessões.
- **2FA TOTP opcional** com códigos de recuperação; segredo cifrado
  em repouso (exige `CARTAS_POCKET_SECRET` forte). Login com 2FA
  passa por desafio curto com limite de tentativas — inclusive o
  login Google.
- **Sessões/dispositivos**: lista com criação/último uso/agente,
  revogar um ou todos os outros; teto de sessões por conta;
  expiração por ociosidade além dos 30 dias absolutos.
- **Senha**: Argon2id (m=64 MiB, t=3, p=4 — acima do mínimo OWASP),
  rehash automático se os parâmetros subirem; senha nova com 10+
  caracteres e fora de lista de comuns; trava progressiva por conta
  também nas confirmações de senha (trocar/excluir/desativar 2FA).
- **Rate limit por IP real**: no Railway usa `X-Real-IP` (o edge
  sobrescreve; recomendação da própria Railway), com fallback para o
  IP do socket/`X-Forwarded-For` do uvicorn fora dela.
- **Logs sem segredo**: filtro mascara `code/state/token/t=` da query
  string no access log (`backend/logseguro.py` + `log-config.json`).
- **Trocas**: texto público (procura/título) não pode conter
  e-mail/telefone; contato só na mensagem privada, por escolha.
- **Backup**: `scripts/backup_db.py` + `docs/backup.md`.

## Pendências que dependem do Miguel

1. Provedor de e-mail (conta Resend ou SMTP) + domínio/remetente
   verificado (SPF/DKIM) para ligar confirmação/recuperação.
2. `CARTAS_POCKET_SECRET` forte no Railway (liga 2FA e estabiliza o
   cookie OAuth entre réplicas/restarts).
3. Google OAuth e Mercado Pago: credenciais por env (docs próprias).
4. Volume persistente + rotina de backup fora do volume (docs/backup.md).
