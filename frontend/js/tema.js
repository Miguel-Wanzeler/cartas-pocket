"use strict";
/* Temas visuais. Roda no <head>, antes do CSS pintar, pra não piscar.
   - PADRÃO OFICIAL: Pokébola, pra todo mundo, cartas de vários
     Pokémon de fundo. Premium: fundo só com cartas do favorito.
   - Ícone/logo, favicon e theme-color mudam de cor com o tema.
   - Tema SALVO (cp-tema, localStorage): cache da escolha Premium da
     conta; comum.js sincroniza com /api/eu (outro dispositivo pega
     de lá). Só Premium troca de tema de verdade.
   - PRÉ-VISUALIZAÇÃO (?tema= ou botão Pré-visualizar nos Planos):
     mora em sessionStorage, persiste navegando nesta sessão com
     aviso na tela, mas não salva como escolha. ?tema=pokebola sai
     da pré-visualização e volta ao tema salvo/padrão.
   Tema novo: id aqui + bloco no CSS + linha no catálogo do backend
   + logo-<tema>.svg em /img/. */
(function () {
  var PADRAO = "pokebola";
  var TEMAS = ["floresta", "clareira", "energia", "pokebola"];
  var COR_TEMA = {
    pokebola: "#c1271d",   // vermelho oficial
    energia: "#0a1a3a",    // marinho (acento amarelo elétrico)
    floresta: "#0b2117",   // verde-floresta
    clareira: "#dce8c6",   // claro
  };
  function valido(tema) {
    return (tema && TEMAS.indexOf(tema) !== -1) ? tema : PADRAO;
  }
  /* Pinta tudo que depende do tema: dataset, theme-color, favicon
     e todo <img> do logo (cabeçalho, hero, instalar). Chamável de
     novo quando comum.js/planos.js trocam o tema sem recarregar. */
  function aplicarVisual(tema) {
    tema = valido(tema);
    document.documentElement.dataset.tema = tema;
    var meta = document.querySelector('meta[name="theme-color"]');
    if (meta) meta.setAttribute("content", COR_TEMA[tema]);
    var icone = document.querySelector('link[rel="icon"]');
    if (icone) {
      icone.setAttribute("href", "/img/logo-" + tema + ".svg");
      icone.setAttribute("type", "image/svg+xml");
      icone.removeAttribute("sizes");
    }
    document.querySelectorAll('img[src*="/img/logo"]').forEach(function (img) {
      img.src = "/img/logo-" + tema + ".svg";
    });
    return tema;
  }
  window.aplicarTemaVisual = aplicarVisual;
  try {
    var pedido = new URLSearchParams(location.search).get("tema");
    if (pedido === PADRAO) {
      sessionStorage.removeItem("cp-tema-preview");
    } else if (pedido && TEMAS.indexOf(pedido) !== -1) {
      sessionStorage.setItem("cp-tema-preview",
        JSON.stringify({ tema: pedido, desde: Date.now() }));
    }
    var preview = null;
    try {
      var guardado = JSON.parse(sessionStorage.getItem("cp-tema-preview"));
      // Pré-visualização vale 60s; vencida, volta ao tema salvo/padrão.
      if (guardado && Date.now() - guardado.desde <= 60000) {
        preview = guardado.tema;
      } else {
        sessionStorage.removeItem("cp-tema-preview");
      }
    } catch (e) { sessionStorage.removeItem("cp-tema-preview"); }
    var inicial = (preview && TEMAS.indexOf(preview) !== -1)
      ? preview : localStorage.getItem("cp-tema");
    if (preview && TEMAS.indexOf(preview) !== -1) {
      document.documentElement.dataset.temaPreview = preview;
    }
    aplicarVisual(inicial);
    /* Logo do corpo ainda não existe no <head>: repinta ao montar. */
    document.addEventListener("DOMContentLoaded", function () {
      aplicarVisual(document.documentElement.dataset.tema);
    });
  } catch (e) {
    aplicarVisual(null);
  }
})();
