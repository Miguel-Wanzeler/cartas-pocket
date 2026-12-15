# Login com Google — como ativar

Decisão do Miguel (15/12/2026): login social **só Google** (sem Apple).
O código já está pronto (OAuth 2.0/OIDC, PKCE, state/nonce, validação do
ID token via JWKS). Sem credenciais, o botão fica desabilitado com aviso
"em breve" e nada quebra. E-mail + senha continua funcionando sempre.

## Custo
Google: **grátis**. Não precisa cartão nem conta paga para OAuth.

## Passo a passo (Google Cloud Console)
1. Acesse https://console.cloud.google.com e crie um projeto (ex.: "Cartas Pocket").
2. Menu **APIs e serviços → Tela de consentimento OAuth**:
   - Tipo de usuário: **Externo**.
   - Nome do app: `Cartas Pocket`; e-mail de suporte: o teu.
   - Escopos: só `openid`, `email`, `profile` (não sensíveis).
   - Em **Usuários de teste**, adiciona teu e-mail enquanto estiver em teste.
   - Para abrir ao público, clica em **Publicar app** (com esses escopos
     básicos, normalmente não exige verificação longa do Google).
3. Menu **APIs e serviços → Credenciais → Criar credenciais →
   ID do cliente OAuth**:
   - Tipo: **Aplicativo da Web**.
   - **Origens JavaScript autorizadas**: `https://SEU-DOMINIO`
   - **URIs de redirecionamento autorizados** (exato, sem barra no fim):
     `https://SEU-DOMINIO/api/auth/google/callback`
   - Salva e copia **Client ID** e **Client Secret**.
4. No servidor (Railway → Variables), define:
   ```
   GOOGLE_CLIENT_ID=....apps.googleusercontent.com
   GOOGLE_CLIENT_SECRET=....
   CARTAS_POCKET_BASE_URL=https://SEU-DOMINIO
   CARTAS_POCKET_HTTPS=1
   ```
   (ou `GOOGLE_REDIRECT_URI=https://SEU-DOMINIO/api/auth/google/callback`)
5. Redeploy e testa: `/entrar.html` → botão **Continuar com Google** habilita.

## Ordem de ativação
1. Deploy com HTTPS e domínio definido (o redirect URI precisa ser HTTPS
   em produção; `http://localhost` só para teste local no console).
2. Criar credencial com o domínio final.
3. Variáveis no servidor + redeploy.
4. Testar com tua conta, depois publicar a tela de consentimento.

## Como a conta se comporta
- Google com e-mail verificado igual ao cadastro manual = **mesma conta**,
  coleção preservada (vínculo em `identidades`).
- E-mail novo = conta nova sem senha; coleção local do navegador é
  mesclada no primeiro login, igual ao login manual.
- Excluir conta apaga vínculo, sessões e coleção.
- Token do Google nunca vai para o navegador/localStorage; a sessão é o
  mesmo cookie httpOnly do login manual.
