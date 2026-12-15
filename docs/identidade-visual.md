# Identidade visual — Cartas Pocket

Identidade própria do Cartas Pocket, criada em 15/12/2026. Direção: **floresta de vidro** — verde-floresta escuro, painéis translúcidos e um símbolo de carta + folha. Não copia a referência do Pinterest, Pokémon nem QDex: sem mascote, sem arte de carta como logo, sem marca de terceiros no nome ou no símbolo.

## Nome visual

**Cartas Pocket — floresta de vidro.** A coleção mora numa clareira escura: fundo de mata à noite, cartões como vidro fosco sobre a folhagem, e o brilho claro só onde importa (botão principal, progresso, item ativo).

## Símbolo / logo

Arquivo: `frontend/img/logo.svg` (original, desenhado para o projeto).

- Duas cartas sobrepostas, a da frente em verde-claro com **folha** desenhada dentro e **losango de raridade** embaixo; brilho de quatro pontas no canto.
- Usos: ícone do app (192/512/maskable/apple-touch, fundo verde-floresta), topo das telas, login, estado vazio/offline e cartão de instalação.
- Área de respiro: pelo menos 12% do tamanho do símbolo em volta. Tamanho mínimo: 24px.
- Não rotacionar além da inclinação já desenhada, não trocar as cores, não colocar sobre fundo claro sem o círculo/painel de vidro, não adicionar mascote nem texto dentro do símbolo.

## Paleta fechada

| Nome | Hex | Uso |
|---|---|---|
| Mata Fechada | `#07160F` | fundo mais escuro, fim do gradiente |
| Verde-Floresta | `#0B2117` | fundo principal, theme-color |
| Clareira | `#122E20` | gradiente do fundo, texto sobre verde-claro |
| Vidro Fundo | `#1B3A29` | cartões translúcidos (com alfa) |
| Vidro Alto | `#2A4A36` | cartões translúcidos, folha do símbolo |
| Broto | `#A9BE8E` | acento, fim do gradiente do botão, destaques |
| Luz da Clareira | `#DCE8C6` | início do gradiente do botão, bordas de vidro |
| Névoa | `#F3F6EF` | texto principal |
| Névoa Baixa | `#C7D3C2` | texto secundário |
| Sombra da Mata | `#9DB3A0` | texto suave, rodapé |

Quase só verdes. Vermelho só para erro/exclusão e wishlist ativa (`#E58A7D` sobre fundo escuro avermelhado). Nenhuma cor nova sem entrar nesta tabela.

## Fundo e padrão decorativo

- Camadas: gradiente diagonal Mata Fechada → Verde-Floresta → Clareira, brilhos radiais verdes suaves, **folhagem própria** (elipses de folha desfocadas nas bordas, em CSS) e vinheta.
- Padrão reutilizável: folha simples + losango + brilho de quatro pontas. Em posts/vídeos, repetir esses três elementos nas bordas, nunca no centro do conteúdo.
- Sem foto externa de floresta e sem arte de carta como fundo.

## Tipografia

- **Títulos:** serifada elegante do sistema — Georgia / Iowan Old Style / Palatino / serif. Sem baixar fonte de terceiro.
- **Interface:** sans limpa do sistema (system-ui). Números de progresso em serifada, grandes.
- Título nunca em caixa alta; frase curta, tom direto em pt-BR.

## Componentes

- **Botão principal:** pílula larga, gradiente Luz da Clareira → Broto, texto Clareira, sombra difusa.
- **Botão secundário:** pílula de vidro escuro, borda clara fina, texto Névoa.
- **Chip:** pílula pequena de vidro escuro; chip de destaque usa o gradiente claro.
- **Cartão/painel:** vidro translúcido (`backdrop-filter: blur`), cantos 24–32px, borda clara 18–30% de opacidade, brilho diagonal discreto, sombra difusa.
- **Carta da coleção:** arte em destaque sobre o painel de vidro, nome em sans forte, raridade/pacote em Névoa Baixa, quantidade em botões circulares de vidro.
- **Barra inferior:** flutuante, vidro escuro borrado, pílula; item ativo no gradiente claro com texto Clareira. Itens: Expansões 🃏 · Coleção ◆ · Conta ●.
- **Progresso:** barra fina escura com preenchimento Broto → Luz da Clareira e número serifado grande (`0/286 (0%)`).

## Do / Don't

**Faça:** fundo escuro em camadas, vidro com borda clara, um único acento claro por tela, margens generosas, símbolo sempre igual, aviso de não-afiliação visível.

**Não faça:** mascote ou gato, cores fora da paleta (nada de marinho/pêssego da versão anterior), fundo branco chapado, cartão opaco sem vidro, logo de Pokémon/QDex ou arte de carta como identidade, fonte baixada sem licença, texto pequeno sobre folhagem.

## Vídeos e posts futuros

- Capa/thumb: fundo Verde-Floresta com folhagem nas bordas, símbolo no canto, título serifado em Névoa e um número grande em Broto (ex.: `286 cartas`, `0% → 100%`).
- Legenda queimada em sans branca com sombra; selo/losango ◆ como marcador de raridade.
- Fim do vídeo: símbolo + “Cartas Pocket” em serifada sobre vidro, sem prometer link clicável onde não há.
- Posts: mesmo fundo e componentes; print do app sempre dentro de painel de vidro, nunca colado sobre fundo claro.
