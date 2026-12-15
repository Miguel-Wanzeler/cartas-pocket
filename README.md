<div align="center">

# 🃏 Cartas Pocket

### Sua coleção física, o valor dela e suas trocas — tudo no bolso

**Site + app instalável (PWA) em português para colecionadores de cartas Pokémon físicas e do TCG Pocket.**

[![Status](https://img.shields.io/badge/status-online-brightgreen)](#)
[![Python](https://img.shields.io/badge/Python-FastAPI-3776AB?logo=python&logoColor=white)](#stack)
[![PWA](https://img.shields.io/badge/PWA-instalável-5A0FC8?logo=pwa&logoColor=white)](#instalar-como-app)
[![Railway](https://img.shields.io/badge/deploy-Railway-0B0D0E?logo=railway&logoColor=white)](#)
[![Cloudflare](https://img.shields.io/badge/analytics-Cloudflare-F38020?logo=cloudflare&logoColor=white)](#segurança-e-privacidade)

### [🌐 Abrir o Cartas Pocket](https://web-production-29ee2627.up.railway.app) · [⭐ Ver os planos](https://web-production-29ee2627.up.railway.app/planos.html)

<img src="docs/assets/cartas-fundo-corrigido-mobile.svg" alt="Cartas Pocket no celular, com o tema oficial e cartas ao fundo" width="320">

</div>

---

## O que é

O **Cartas Pocket** nasceu para responder, de forma simples e honesta, às perguntas de quem coleciona:

- **Quais cartas eu tenho — e quais faltam?**
- **Quanto vale minha coleção?**
- **Essa troca está justa?**
- **Quem tem a carta que eu procuro perto de mim?**
- **Vale abrir esse pacote do TCG Pocket?**

O foco principal é a **coleção física**: catálogo completo, preço de referência, fichário, wishlist e trocas entre colecionadores. A seção **Pocket** acompanha separadamente a coleção digital do TCG Pocket, com progresso por expansão e estimativa transparente para abertura de pacotes.

> **Projeto de fã, sem afiliação:** o Cartas Pocket não é afiliado à Nintendo, Creatures Inc., GAME FREAK inc. ou The Pokémon Company. Pokémon e os nomes das cartas pertencem aos respectivos donos. Dados e imagens das cartas: [TCGdex](https://tcgdex.dev).

## 📸 O produto

<table>
  <tr>
    <td align="center"><img src="docs/assets/cartas-fisicas-mobile.svg" alt="Catálogo de cartas físicas" width="240"><br><strong>Cartas físicas</strong><br>206 expansões no catálogo</td>
    <td align="center"><img src="docs/assets/cartas-trocas-mobile.svg" alt="Área de trocas entre colecionadores" width="240"><br><strong>Trocas</strong><br>Ofertas, propostas e negociação</td>
    <td align="center"><img src="docs/assets/cartas-ferramentas-mobile.svg" alt="Ferramentas do colecionador" width="240"><br><strong>Ferramentas</strong><br>Match, troca justa e histórico</td>
  </tr>
  <tr>
    <td align="center"><img src="docs/assets/cartas-favorito-gengar-mobile.svg" alt="Tema Premium com cartas do Pokémon favorito ao fundo" width="240"><br><strong>Premium personalizado</strong><br>Fundo só com seu favorito</td>
    <td align="center" colspan="2"><img src="docs/assets/cartas-desktop-home.svg" alt="Cartas Pocket no computador" width="520"><br><strong>Também no PC</strong><br>Layout amplo para organizar a coleção</td>
  </tr>
</table>

## ✨ Funcionalidades

### Coleção física

- **206 expansões físicas** no catálogo, da Coleção Básica às mais recentes.
- Busca por nome ou número, com imagens das cartas e fallback honesto quando a fonte não possui arte.
- Quantidade, condição (**NM, SP, MP ou HP**), idioma, wishlist e marcação **“tenho para troca”**.
- **Preço de referência internacional** por carta, com fonte e data, convertido para reais com câmbio rotulado.
- Valor total estimado da coleção e cartas mais valiosas no perfil.
- Links externos para consulta na LigaPokémon e na MYP Cards, sem scraping.

> O preço exibido é uma **referência internacional convertida**, não uma promessa de preço no mercado brasileiro. Quando a fonte não tem preço, o app mostra “sem preço ainda” — nunca inventa um valor.

### Trocas entre colecionadores

- Publicação de ofertas a partir das cartas marcadas para troca.
- Campo “procura”, busca pública e preço de referência ao lado de cada oferta.
- Propostas dentro do app e **sacola de negociação** com várias cartas dos dois lados.
- Aceitar ou recusar propostas sem expor e-mail ou telefone publicamente.
- Match por cidade/UF declarada — sem GPS e sem endereço.

### Ferramentas do colecionador

- **Entrada rápida** por código ou nome, inclusive em lote, com desfazer.
- **Analisador de troca justa:** compara os dois lados e mostra quanto falta para empatar.
- **Histórico de valor:** acompanha a evolução da coleção ao longo do tempo.
- **Fichário 3×3 compartilhável**, com páginas de nove cartas e checklist.
- **Pokédex de espécies:** progresso de espécies registradas.
- **Deck — quanto falta:** cole uma lista, cruze com sua coleção e envie os faltantes para a wishlist.
- **Match perto de você:** cruza sua wishlist com ofertas de outros colecionadores.

### TCG Pocket

- Expansões em português, com progresso `únicas/total` e percentual por expansão.
- Quantidade por carta, wishlist, busca e filtros por raridade e posse.
- **“Vale abrir esse pacote?”** com estimativa simples e transparente — rotulada como estimativa, não como probabilidade oficial do jogo.
- Pontuação da coleção Pocket com pesos abertos por raridade, sem fingir que carta digital tem preço de mercado.
- Adição rápida pelo celular, com foto como referência quando o navegador oferece suporte.

### Conta e sincronização

- Cadastro com e-mail e senha e coleção salva na nuvem.
- Sem login, a coleção continua no navegador; ao entrar pela primeira vez, ela é mesclada à conta sem perder cartas.
- Exportação da coleção em CSV.
- Perfil com progresso, valor físico, pontuação Pocket, ofertas, propostas e cidade/UF para trocas.
- Login com Google estruturado para ativação por configuração do ambiente.

## ⭐ Grátis e Premium

| Recurso | Grátis | Premium |
|---|:---:|:---:|
| Coleção física completa e valor total | ✅ | ✅ |
| Wishlist | até 100 | ilimitada |
| Ofertas de troca ativas | até 5 | ilimitadas |
| Match de troca | na sua cidade | Brasil todo |
| Histórico de valor | 30 dias | completo + alertas |
| Fichários compartilháveis | 1 | vários |
| Estatísticas avançadas | — | ✅ |
| Temas extras | pré-visualização | ✅ |
| Fundo só com cartas do Pokémon favorito | — | ✅ |

**Premium: R$ 9,90/mês ou R$ 79,90/ano.**

O tema oficial é o **Pokébola**, com cartas variadas ao fundo para todo mundo. No Premium, o colecionador escolhe temas extras e pode transformar o fundo em uma vitrine só do seu Pokémon favorito — escolheu Gengar, só cartas do Gengar. 💀

> A estrutura de pagamento com Mercado Pago está preparada; a cobrança só é ativada com as credenciais e a revisão comercial configuradas. Sem isso, o app avisa honestamente que o pagamento está “em breve”.

## 📱 Instalar como app

O Cartas Pocket é um **PWA instalável**: abre em tela cheia, com ícone próprio, sem precisar de loja de aplicativos.

- **Android (Chrome):** abra o site → menu ⋮ → **Instalar app**.
- **iPhone (Safari):** abra o site → **Compartilhar** → **Adicionar à Tela de Início**.

O service worker guarda apenas a estrutura visual do app. Coleção e respostas da API não ficam em cache; sem conexão, o app mostra um aviso em vez de apresentar dado velho como atual.

## 🛠️ Stack

- **Backend:** Python + FastAPI
- **Frontend:** HTML, CSS e JavaScript, responsivo para celular e PC
- **Banco:** SQLite com volume persistente em produção
- **Dados de cartas:** TCGdex, com cache e fallback entre português e inglês
- **Preços:** referências Cardmarket e TCGplayer via TCGdex, com câmbio rotulado
- **Deploy:** Railway
- **Analytics:** Cloudflare Web Analytics, sem cookies de rastreamento

## ▶️ Como rodar localmente

```bash
git clone https://github.com/Miguel-Wanzeler/cartas-pocket.git
cd cartas-pocket
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/uvicorn backend.main:app --reload --port 8000
```

Depois abra <http://127.0.0.1:8000>. Na primeira visita, os dados são buscados na TCGdex e guardados em cache local.

Para rodar os testes:

```bash
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m pytest -q
for f in frontend/js/*.js; do node --check "$f"; done
```

## 🔐 Segurança e privacidade

Segurança foi tratada como funcionalidade, não como enfeite:

- Senhas protegidas com **Argon2id**.
- Sessão opaca em cookie `httpOnly` e `SameSite=Lax`, revogável imediatamente.
- **2FA TOTP opcional** com códigos de recuperação.
- Sessões por dispositivo, com revogação individual e “sair de todos”.
- Rate limiting, trava progressiva de login e proteção anti-CSRF.
- Headers de segurança, CSP restritiva e OpenAPI público desligado.
- Nenhum segredo versionado; credenciais vivem apenas em variáveis de ambiente.
- Trocas sem exposição pública de e-mail ou telefone.
- Cadastro sem enumeração de e-mail; oferta/proposta/assinatura exigem e-mail confirmado (Google já vem verificado).
- Estorno/chargeback do Mercado Pago remove o Premium; conta só-Google exige reautenticação fresca para excluir conta/2FA.
- Privacidade e termos em pt-BR, pensados para a LGPD, com exportação e exclusão de conta.

A decisão de usar sessão opaca revogável em vez de JWT neste PWA está documentada no projeto: para web same-site, revogar na hora vale mais do que um token que continua válido até expirar.

## 🗺️ Roadmap

- [ ] Ativar login com Google em produção
- [ ] Ligar pagamentos Premium com Mercado Pago
- [ ] Ativar confirmação de e-mail e recuperação de senha (código pronto: [docs/email.md](docs/email.md))
- [ ] Melhorar reconhecimento de cartas pela câmera
- [ ] Alertas de preço e de match de troca
- [ ] Novos temas Premium
- [ ] Domínio próprio

## 🤝 Contribuindo

Achou um bug, uma carta sem imagem ou tem uma ideia para colecionadores? Abra uma issue contando o que aconteceu, em qual tela e, se puder, com uma captura. Pull requests são bem-vindos — mudanças entram por branch e revisão.

---

<div align="center">

Feito no Brasil para colecionadores. 🇧🇷

**[Abrir o Cartas Pocket](https://web-production-29ee2627.up.railway.app)**

</div>
