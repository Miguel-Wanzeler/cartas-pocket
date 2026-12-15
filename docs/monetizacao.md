# Monetização — Grátis e Premium

Valores de trabalho (editáveis por env, sem mexer no código):
- **Grátis:** R$ 0 — coleção completa, quantidade, wishlist até 100 cartas
  (`WISHLIST_LIMITE_GRATIS`), "vale abrir esse pacote?", 1 conta na nuvem,
  login Google/e-mail, perfil com pontuação de coleção por raridade
  (carta digital não tem preço de mercado: pontos, nunca R$) e adicionar
  rápido pelo telefone (busca em todas as expansões, lote, foto com
  leitura de texto local quando o navegador suporta). O básico nunca
  entra em paywall.
- **Premium mensal:** R$ 9,90/mês (`PREMIUM_MENSAL_CENTAVOS=990`)
- **Premium anual:** R$ 79,90/ano (`PREMIUM_ANUAL_CENTAVOS=7990`, ~33% off)

## O que o Premium libera (já no código)
- Estatísticas avançadas: por raridade/expansão + faltantes mais raras
  (`GET /api/premium/estatisticas`) e o detalhe da pontuação no perfil
  (pontos por raridade/expansão, repetidas, faltantes mais raras)
- Wishlist ilimitada
- Exportar coleção em CSV (`GET /api/premium/exportar.csv`)
- Tema extra **Clareira** (identidade alternativa clara)
- Flag no usuário: `premium_ate` (epoch). Vencido = volta a grátis sozinho.

## Pagamento: Mercado Pago (estrutura pronta, nada cobrando ainda)
Sem credenciais, o botão **Assinar** mostra "pagamento em breve" e **não**
simula cobrança nem libera Premium. Ativação só por webhook confirmado
(pagamento `approved` consultado na API do Mercado Pago) ou pelo admin
local de teste: `.venv/bin/python scripts/premium_admin.py email 30`.

### Passo a passo para ativar
1. Conta Mercado Pago → https://www.mercadopago.com.br/developers →
   **Suas integrações → Criar aplicação** (checkout/preferências).
2. Copia o **Access Token de produção** (começa com `APP_USR-`).
3. Na aplicação, em **Webhooks**, cadastra a URL
   `https://SEU-DOMINIO/api/premium/webhook`, evento **Pagamentos**, e
   copia a **assinatura secreta** (secret) gerada.
4. Variáveis no servidor:
   ```
   MERCADO_PAGO_ACCESS_TOKEN=APP_USR-...
   MERCADO_PAGO_WEBHOOK_SECRET=...
   CARTAS_POCKET_BASE_URL=https://SEU-DOMINIO
   ```
   Sem `MERCADO_PAGO_COLLECTOR_ID` o pagamento fica desligado de
   propósito: o webhook confere que o recebedor é a tua conta.
   Estorno/chargeback no painel remove o Premium daquele pagamento
   automaticamente (webhook `refunded`/`charged_back`, idempotente).
   O valor conferido é o do pedido congelado no checkout (cupom do
   próprio MP é aceito; desconto sem cupom, não).
5. Testa primeiro com credenciais de **teste** (usuários de teste do
   Mercado Pago), confere o webhook ativando, só depois troca para produção.
6. Renovação: hoje é compra avulsa de 30/365 dias (sem débito recorrente
   automático). Assinatura recorrente do Mercado Pago é fase seguinte.

## Impostos e nota
Receber de verdade exige formalização: MEI costuma ser o caminho inicial
(limite anual próprio, DAS mensal, emissão de nota conforme município/
atividade). Taxas do Mercado Pago saem de cada venda. **Conversa com um
contador antes da primeira cobrança** — este documento não é orientação
fiscal.

## ⚠️ Alerta de marca (importante)
Cartas Pocket é fan app com cartas/marcas Pokémon. Grátis com aviso de
não-afiliação já tem risco tolerado na prática; **cobrar aumenta o risco**
de notificação/derrubada pela Nintendo/The Pokémon Company e de recusa em
lojas de app. Antes de cobrar de verdade:
- Revisar nome, logo e textos para não sugerir oficialidade.
- Considerar Premium como apoio ao app (recursos próprios: estatísticas,
  exportação, tema) — nunca venda de cartas/dados da franquia.
- Avaliar orientação jurídica se a receita crescer.
