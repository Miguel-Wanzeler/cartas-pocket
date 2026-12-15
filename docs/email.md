# E-mail transacional — como ativar (grátis)

Confirmação de cadastro e "esqueci minha senha" só funcionam com um
provedor configurado por variável de ambiente. **Sem provedor, nada
é enviado e nada é simulado** — a tela avisa e as ações sensíveis
(publicar oferta, propor, sacola, assinar Premium) ficam pausadas
para conta manual sem e-mail confirmado. Conta com Google já vem
verificada e não depende disto.

Escolhe **uma** das duas vias gratuitas:

## Via A — Brevo (SMTP, mais simples, sem domínio próprio)

Plano grátis: 300 e-mails/dia. Dá pra verificar um remetente único
(teu e-mail) sem ter domínio.

1. Cria conta em https://www.brevo.com (grátis, sem cartão).
2. **Senders & IP → Senders → Add a sender**: cadastra o e-mail que
   vai aparecer como remetente (ex.: teu Gmail) e confirma pelo link
   que chega nele.
3. **SMTP & API → SMTP**: anota o **login** (algo como
   `xxxx@smtp-brevo.com`) e gera uma **SMTP key** (botão
   *Generate a new SMTP key*) — copia na hora, ela não aparece de novo.
4. No Railway → serviço → **Variables**, cadastra:

   ```
   EMAIL_REMETENTE=<o e-mail verificado no passo 2>
   EMAIL_SMTP_HOST=smtp-relay.brevo.com
   EMAIL_SMTP_PORTA=587
   EMAIL_SMTP_USUARIO=<login do passo 3>
   EMAIL_SMTP_SENHA=<SMTP key do passo 3>
   CARTAS_POCKET_BASE_URL=https://<teu-domínio-no-railway>
   ```

5. Redeploy. Testa: cadastra uma conta nova com outro e-mail teu e
   confere se o link de confirmação chega (olha o spam também).
   `/api/conta/status` deve responder `email_configurado: true`.

## Via B — Resend (API HTTPS, precisa de domínio)

Plano grátis: 3.000 e-mails/mês, mas o remetente precisa ser de um
**domínio verificado** (registros DNS SPF/DKIM). Sem domínio, só
envia para o e-mail da própria conta Resend — não serve pro público.

1. Cria conta em https://resend.com e adiciona teu domínio em
   **Domains**, colando os registros DNS que ele mostrar.
2. **API Keys → Create API Key** (permissão de envio).
3. No Railway → **Variables**:

   ```
   RESEND_API_KEY=<chave do passo 2>
   EMAIL_REMETENTE=Cartas Pocket <nao-responda@teu-dominio>
   CARTAS_POCKET_BASE_URL=https://<teu-domínio-no-railway>
   ```

   (Se `EMAIL_REMETENTE` tiver nome + `<e-mail>`, a validação atual
   espera só o e-mail puro — usa só `nao-responda@teu-dominio`.)
4. Redeploy e testa igual à via A.

## Regras que o código já impõe

- Token de confirmação vale 24h; de redefinição, 1h, uso único,
  guardado só como hash; link vai no fragmento `#` da URL (não para
  em log).
- Trocar/redefinir a senha invalida tokens pendentes e sessões.
- Cadastro responde sempre igual (não enumera e-mail); se o e-mail
  já tinha conta, a dona recebe aviso por e-mail.
- Sem provedor: "esqueci minha senha" avisa que nenhum link foi
  enviado (não finge envio).
