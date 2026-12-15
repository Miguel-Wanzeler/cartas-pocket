# Cartas Pocket 💀

Fan app gratuito para acompanhar a coleção do TCG Pocket: expansões em
português, quantidade por carta, wishlist, progresso por expansão
(ex.: 127/286, 44,4%) e o cálculo **“vale abrir esse pacote?”**.

Inspirado no fluxo de apps de coleção como o QDex (catálogo em português,
quantidade, wishlist, progresso com %), com visual e textos próprios.

> **Não-afiliação:** Cartas Pocket não é afiliado à Nintendo, Creatures Inc.,
> GAME FREAK inc. ou The Pokémon Company. Pokémon e os nomes das cartas são
> marcas dos seus respectivos donos. Dados e imagens: [TCGdex](https://tcgdex.dev)
> (`api.tcgdex.net`, grátis e sem chave).

## Como rodar local

```bash
cd cartas-pocket
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/uvicorn backend.main:app --reload --port 8000
```

Abre http://127.0.0.1:8000 — a primeira visita busca os dados na TCGdex e
salva cache em `backend/data/cache/` (TTL de 24h; ajustável com a variável
`TCGDEX_CACHE_TTL_SEGUNDOS`).

Testes:

```bash
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m pytest -q
for f in frontend/js/*.js; do node --check "$f"; done
```

## O que tem (MVP)

- **Expansões** (`/`): todas as expansões Pocket em pt-BR, com progresso em
  destaque (`únicas/total` + %), cópias e wishlist por expansão.
- **Expansão** (`/expansao.html?id=A1`): grade de cartas com imagem, número,
  raridade e pacote; busca por nome ou número; filtro por raridade e por
  tenho/falta/wishlist; botões **+/−** de quantidade e **❤️ wishlist**.
- **Vale abrir esse pacote?**: o que falta por raridade e uma estimativa
  simples e transparente de chance de carta nova
  (`1 − (tenho/total)⁵`), rotulada como estimativa — **não** é a
  probabilidade oficial do jogo, que sorteia por raridade e pacote.
- **Minha coleção** (`/colecao.html`): progresso geral e por expansão,
  total de cópias e wishlist.
- **Conta (e-mail + senha ou Google)**: login social Google pronto para
  ativar com credenciais ([docs/login-social.md](docs/login-social.md));
  mesmo e-mail verificado = mesma conta e coleção.
- **Planos** (`/planos.html`): Grátis completo e Premium R$ 9,90/mês ou
  R$ 79,90/ano (estatísticas avançadas, wishlist ilimitada, CSV, tema
  Clareira). Pagamento Mercado Pago estruturado, sem cobrar ainda
  ([docs/monetizacao.md](docs/monetizacao.md)).
- **Conta (e-mail + senha)**: coleção na nuvem (SQLite), sincronizada entre
  aparelhos. Deslogado, continua no `localStorage`; no primeiro login a
  coleção local é mesclada na conta sem perder nada (maior quantidade,
  wishlist OU). Exclusão de conta e dados em `/entrar.html`.

## Arquitetura

```
backend/
  main.py     FastAPI: expansões, contas, coleção na nuvem, páginas, segurança
  contas.py   usuários/sessões/coleção em SQLite, senha Argon2id
  tcgdex.py   cliente TCGdex com cache em disco (JSON, TTL, troca atômica)
frontend/
  index.html / expansao.html / colecao.html
  css/style.css        tema escuro mobile-first, estilo JungleGG
  js/comum.js          coleção (nuvem/localStorage), conta, utilidades
  entrar.html / privacidade.html / termos.html / security.txt
  js/home.js / expansao.js / colecao.js
tests/test_backend.py  pytest com TCGdex mockada (httpx.MockTransport)
```

Detalhe dos dados: a lista REST pt-BR da TCGdex traz nome/imagem em
português, mas não raridade; raridade e pacote vêm de uma consulta GraphQL
única por expansão e são juntados pelo id da carta. Se a TCGdex cair, o
backend serve o último cache (marcado como vencido na tela); sem cache
nenhum, responde 503 com mensagem honesta — nunca inventa carta.

Observação de 15/12/2026: a expansão **Lenda do Oceano Prateado** (lançamento
15/12 às 22h de Brasília) ainda não estava na TCGdex; ela aparece sozinha
na lista quando a TCGdex publicar o set, sem mudar código.

## Segurança (padrão JungleGG)

Senha com hash **Argon2id**, sessão em cookie `httpOnly` + `SameSite=Lax`
(no banco fica só o SHA-256 do token; `Secure` automático no Railway ou com
`CARTAS_POCKET_HTTPS=1`), rate limiting em memória por IP real do visitante
(uvicorn `--proxy-headers` atrás do edge do Railway — **só** use
`--forwarded-allow-ips='*'` onde um proxy confiável é a única entrada) +
trava progressiva por conta no login, headers completos (CSP, HSTS,
COOP/CORP, nosniff, Referrer-Policy, Permissions-Policy, frame-ancestors),
mutações exigindo header próprio (anti-CSRF), teto de corpo (1 MB), 422 sem
ecoar a senha, OpenAPI desligado, validação de e-mail/senha/payload, escape
consistente no frontend, `.env.example` sem segredos, dependências pinadas +
CI (pytest + pip-audit) + Dependabot semanal, privacidade/termos pt-BR
(LGPD) e `security.txt`. Banco em `CARTAS_POCKET_DB` (fora do git; em
produção, volume persistente), SQLite em WAL com busy_timeout.

Login Google vinculando a conta manual **invalida a senha antiga e as
sessões** (cadastro manual não verifica e-mail — anti pré-sequestro).
Webhook do Mercado Pago é **idempotente por payment_id**, confere
valor/moeda/coletor e o frescor da assinatura. Troca de senha e "sair de
todos os aparelhos" revogam sessões; exclusão de conta só-social exige
digitar o e-mail. Exportar a coleção em CSV é de qualquer conta (LGPD).

**Sessão sem JWT (decisão registrada):** cookie opaco httpOnly com hash
no banco e revogação imediata é mais seguro que JWT neste web/PWA
same-site — motivos e caminho futuro em
`docs/seguranca-jwt-e-contas.md`. Junto entraram: confirmação de e-mail
e recuperação de senha (estrutura pronta, liga com provedor por env —
Resend ou SMTP; sem credencial nada é enviado), 2FA TOTP opcional com
códigos de recuperação (segredo cifrado; exige `CARTAS_POCKET_SECRET`
forte), sessões por dispositivo revogáveis, senha nova com 10+
caracteres, rate limit pelo `X-Real-IP` do edge Railway, log sem
segredo na query string e texto público de troca sem e-mail/telefone.

**Checklist Railway:** `CARTAS_POCKET_DB` em volume persistente (+ backup
`scripts/backup_db.py`, ver `docs/backup.md`), `CARTAS_POCKET_HTTPS=1`
(redundante, mas explícito), `CARTAS_POCKET_SECRET` forte (2FA + cookie
OAuth estável). Antes de ligar Google/Mercado Pago/e-mail: credenciais
só por env, base URL HTTPS.

## Fase 2 (anotado, não feito)

- **Scanner por câmera** para reconhecer a carta e marcar na coleção.
- **Valor da coleção em R$** — carta do Pocket é digital e não tem preço de
  mercado; só faria sentido com fonte de preço real (ex.: carta física
  equivalente). Nada de valor inventado.
- Página por carta para SEO, wishlist compartilhável por link.
- Deploy (Railway, igual JungleGG) e repositório no GitHub — dependem de
  aprovação do Miguel.

## App instalável (PWA)

O Cartas Pocket já nasce app: visual verde-floresta de vidro, símbolo próprio de carta + folha
(sem mascote) — identidade em `docs/identidade-visual.md`, barra inferior estilo app (Expansões, Coleção, Conta),
`manifest.webmanifest`, ícones 192/512 + maskable e service worker que
cacheia só o shell — API e coleção nunca vão pro cache; offline, o app
mostra aviso honesto em vez de dado velho.

Instalar depois do deploy (precisa HTTPS):

- **Android (Chrome):** abrir o site → menu ⋮ → **Instalar app** (ou o
  botão "Instalar agora" na home quando o navegador oferecer).
- **iPhone (Safari):** abrir o site → **Compartilhar** → **Adicionar à
  Tela de Início**. Abre em tela cheia, com ícone próprio.

Caminho futuro lojas: empacotar o PWA (ex.: TWA no Android) para Play
Store/App Store. Alertas: conta de desenvolvedor tem custo (Google uma
vez, Apple anual) e app de fã usando cartas/marcas Pokémon pode ser
recusado na revisão por marca registrada — por isso o PWA instalável,
grátis e sem loja, é o caminho principal.
