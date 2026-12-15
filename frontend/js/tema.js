"use strict";
/* Temas visuais (catálogo Premium). Roda no <head>, antes do CSS
   pintar, pra não piscar o verde padrão.
   - Tema SALVO (cp-tema, localStorage): cache da escolha Premium da
     conta; comum.js sincroniza com /api/eu (outro dispositivo pega
     de lá). Só Premium troca de tema de verdade.
   - PRÉ-VISUALIZAÇÃO (?tema= ou botão Pré-visualizar nos Planos):
     mora em sessionStorage, persiste navegando nesta sessão com
     aviso na tela, mas não salva como escolha. ?tema=floresta sai
     da pré-visualização e volta ao tema salvo/padrão.
   Tema novo: id aqui + bloco no CSS + linha no catálogo do backend. */
(function () {
  var TEMAS = ["clareira", "energia", "pokebola"];
  function aplicar(tema) {
    if (tema && TEMAS.indexOf(tema) !== -1) {
      document.documentElement.dataset.tema = tema;
    } else {
      delete document.documentElement.dataset.tema;
    }
  }
  try {
    var pedido = new URLSearchParams(location.search).get("tema");
    if (pedido === "floresta") {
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
    try {
      aplicar(new URLSearchParams(location.search).get("tema"));
    } catch (e2) {}
  }
})();
