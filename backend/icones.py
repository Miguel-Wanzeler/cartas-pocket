"""Gera os ícones PNG do PWA na subida do servidor (só stdlib).

Os PNGs não vão para o GitHub (push de snapshot é só texto); em produção
eles nascem aqui: fundo vermelho/preto do tema oficial Pokébola,
carta branca inclinada, folha e losango de raridade, sem mascote.
O ícone dentro do app troca de cor com o tema (logo-<tema>.svg);
o da tela inicial é o oficial.
"""
from __future__ import annotations

import math
import struct
import zlib
from pathlib import Path

TAMANHOS = {
    "icon-192.png": 192,
    "icon-512.png": 512,
    "icon-maskable-512.png": 512,
    "apple-touch-icon.png": 180,
}


def _png(largura: int, altura: int, linhas: list[bytes]) -> bytes:
    def chunk(tipo: bytes, dados: bytes) -> bytes:
        return (struct.pack(">I", len(dados)) + tipo + dados
                + struct.pack(">I", zlib.crc32(tipo + dados) & 0xFFFFFFFF))

    bruto = b"".join(b"\x00" + linha for linha in linhas)
    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", largura, altura, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(bruto, 9))
            + chunk(b"IEND", b""))


def _mistura(a: tuple, b: tuple, t: float) -> tuple:
    return tuple(round(a[i] + (b[i] - a[i]) * t) for i in range(3))


def _desenhar(tamanho: int) -> bytes:
    mata = (20, 21, 25)       # #141519 preto do tema oficial
    floresta = (193, 39, 29)  # #C1271D vermelho oficial
    clareira = (255, 255, 255)  # carta branca
    broto = (255, 179, 171)   # #FFB3AB
    folha = (227, 53, 44)     # #E3352C
    linhas = []
    for y in range(tamanho):
        linha = bytearray()
        v = y / tamanho
        for x in range(tamanho):
            u = x / tamanho
            cor = _mistura(mata, floresta, (u + v) / 2)
            # carta clara inclinada (retângulo rotacionado no centro)
            cx, cy = u - 0.5, v - 0.52
            ang = math.radians(-10)
            rx = cx * math.cos(ang) - cy * math.sin(ang)
            ry = cx * math.sin(ang) + cy * math.cos(ang)
            if abs(rx) < 0.21 and abs(ry) < 0.30:
                cor = _mistura(clareira, broto, (ry + 0.30) / 0.60)
                # folha: elipse inclinada dentro da carta
                lx, ly = rx - 0.02, ry + 0.05
                la = math.radians(35)
                ex = lx * math.cos(la) - ly * math.sin(la)
                ey = lx * math.sin(la) + ly * math.cos(la)
                if (ex / 0.13) ** 2 + (ey / 0.055) ** 2 < 1:
                    cor = folha
                # losango de raridade abaixo da folha
                if abs(rx) + abs(ry - 0.18) < 0.055:
                    cor = floresta
            linha += bytes(cor)
        linhas.append(bytes(linha))
    return _png(tamanho, tamanho, linhas)


def gerar_icones(pasta: Path) -> None:
    pasta.mkdir(parents=True, exist_ok=True)
    for nome, tamanho in TAMANHOS.items():
        destino = pasta / nome
        destino.write_bytes(_desenhar(tamanho))
