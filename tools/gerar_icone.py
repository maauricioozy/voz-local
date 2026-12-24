"""Gera os recursos do instalador a partir do desenho vetorial do Voz Local."""

from pathlib import Path
import struct

from PySide6.QtCore import QBuffer, QIODevice, Qt
from PySide6.QtGui import QImage, QPainter
from PySide6.QtSvg import QSvgRenderer


ASSETS = Path(__file__).resolve().parents[1] / 'assets'
TAMANHOS = (16, 20, 24, 28, 30, 32, 36, 40, 44, 48, 60, 64, 72, 80, 96, 128, 256)


def renderizar(svg, tamanho):
    lado = tamanho * 4
    tela = QImage(lado, lado, QImage.Format.Format_ARGB32_Premultiplied)
    tela.fill(Qt.GlobalColor.transparent)
    with QPainter(tela) as pincel:
        svg.render(pincel)
    imagem = tela.scaled(
        tamanho, tamanho, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation
    )
    buffer = QBuffer()
    if not buffer.open(QIODevice.OpenModeFlag.WriteOnly) or not imagem.save(buffer, 'PNG'):
        raise OSError('Não foi possível gerar o PNG.')
    return bytes(buffer.data())


def gerar(destino=ASSETS):
    svg = QSvgRenderer(str(ASSETS / 'voz-local.svg'))
    if not svg.isValid():
        raise ValueError('SVG inválido.')
    # Diretório do ICO. Cada escala tem seu próprio PNG com transparência.
    cabecalho = bytearray(struct.pack('<HHH', 0, 1, len(TAMANHOS)))
    imagens = bytearray()
    inicio = 6 + 16 * len(TAMANHOS)
    for tamanho in TAMANHOS:
        png = renderizar(svg, tamanho)
        lado = tamanho % 256  # 0 representa 256 no formato ICO
        cabecalho.extend(struct.pack('<BBBBHHII', lado, lado, 0, 0, 1, 32, len(png), inicio + len(imagens)))
        imagens.extend(png)
        if tamanho == 256:
            (destino / 'voz-local.png').write_bytes(png)
    (destino / 'voz-local.ico').write_bytes(cabecalho + imagens)


if __name__ == '__main__':
    gerar()
