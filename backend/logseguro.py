"""Filtro de log: query string com segredo não vai para o log.

O access log do uvicorn grava a URL inteira — callback do Google
(?code=&state=), token de fichário (?t=) e afins parariam no log do
Railway em texto puro. Este filtro mascara os valores de parâmetros
sensíveis em qualquer registro antes de ele ser escrito.
Uso: uvicorn --log-config backend/log-config.json (ver Procfile).
"""
from __future__ import annotations

import logging
import re

_PARAM_SENSIVEL = re.compile(
    r"([?&](?:code|state|token|t|access_token|refresh_token|senha|"
    r"password|secret)=)[^&\s\"']+",
    re.IGNORECASE)


_CAMINHO_TOKEN = re.compile(r"(/api/ficharios/publico/)[^/\s\"']+")


def mascarar(texto: str) -> str:
    return _CAMINHO_TOKEN.sub(r"\1***", _PARAM_SENSIVEL.sub(r"\1***", texto))


class FiltroSegredos(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        try:
            mensagem = record.getMessage()
        except Exception:
            return True
        limpa = mascarar(mensagem)
        if limpa != mensagem:
            record.msg = limpa
            record.args = ()
        return True
