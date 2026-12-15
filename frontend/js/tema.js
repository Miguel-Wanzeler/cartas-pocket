"use strict";
/* Temas visuais. Roda no <head>, antes do CSS pintar, pra não piscar.
   - PADRÃO OFICIAL: Pokébola, pra todo mundo, cartas de vários
     Pokémon de fundo. Premium: fundo só com cartas do favorito.
   - Tema SALVO (cp-tema, localStorage): cache da escolha Premium da
     conta; comum.js sincroniza com /api/eu (outro dispositivo pega
     de lá). Só Premium troca de tema de verdade.
   - PRÉ-VISUALIZAÇÃO (?tema= ou botão Pré-visualizar nos Planos):
     mora em sessionStorage, persiste navegando nesta sessão com
     aviso na tela, mas não salva como escolha. ?tema=pokebola sai
     da pré-visualização e volta ao tema salvo/padrão.
   Tema novo: id aqui + bloco no CSS + linha no catálogo do backend. */
(function () {
  var PADRAO = "pokebola";
  var TEMAS = ["floresta", "clareira", "energia", "pokebola"];
  function aplicar(tema) {
    document.documentElement.dataset.tema =
      (tema && TEMAS.indexOf(tema) !== -1) ? tema : PADRAO;
  }
  try {
    var pedido = new URLSearchParams(location.search).get("tema");
    if (pedido === PADRAO) {
      sessionStorage.removeItem("cp-tema-preview");
    } else if (pedido && TEMAS.indexOf(pedido) !== -1) {
      sessionStorage.setItem("cp-tema-preview", pedido);
    }
    var preview = sessionStorage.getItem("cp-tema-preview");
    if (preview && TEMAS.indexOf(preview) !== -1) {
      aplicar(preview);
      document.documentElement.dataset.temaPreview = preview;
      return;
    }
    aplicar(localStorage.getItem("cp-tema"));
  } catch (e) {
    aplicar(null);
  }
})();
