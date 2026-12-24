"""Fotos e GIF da página do projeto, feitos com o app de verdade e dados inventados.

    python tools/fotografar.py telas                       docs/telas, menos a ata
    python tools/fotografar.py ata voce.wav outros.wav     docs/exemplo-de-ata.md e a foto dela
    python tools/fotografar.py gif fala.wav                docs/demo.gif

Nada aparece na sua tela: o Qt desenha na memória. Não usa microfone, atalho global nem os seus dados.
`ata` e `gif` transcrevem os WAV com o modelo instalado neste computador. O GIF pede o Pillow.
"""

from __future__ import annotations

import argparse
from contextlib import ExitStack
import datetime as dt
import json
import math
import multiprocessing
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile
import time
from unittest.mock import Mock, patch

os.environ['QT_QPA_PLATFORM'] = 'offscreen'
os.environ.setdefault('QT_SCALE_FACTOR', '1.5')
RAIZ = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(RAIZ), str(RAIZ / 'tests')]

import numpy as np  # noqa: E402
from PySide6.QtCore import QPoint, QPointF, QRectF, Qt  # noqa: E402
from PySide6.QtGui import (  # noqa: E402
    QColor,
    QFont,
    QImage,
    QPainter,
    QPen,
    QTextBlockFormat,
    QTextCharFormat,
    QTextCursor,
    QTextDocument,
)
from PySide6.QtWidgets import QApplication, QWidget  # noqa: E402

from voz_local import app as programa, theme  # noqa: E402
from voz_local.core import LocalStore, Settings  # noqa: E402
from voz_local.dictionary import Dictionary  # noqa: E402
from voz_local.native import Focus  # noqa: E402
from voz_local.overlay import HUD_CY, WIDTH, VoiceOverlay, ensure_local_fonts  # noqa: E402

TELAS = RAIZ / 'docs/telas'
RECADO = 'Oi, Ana! A entrega de quinta está confirmada para as três da tarde. Pode avisar o Ateliê Kiwi e separar as notas?'
TERMOS = (
    ('Ateliê Kiwi', ['atelier quiui', 'ateliê kiuí'], True, 14),
    ('Padaria do Bairro', [], True, 9),
    ('Thaís Nogueira', ['taís nogueira'], False, 6),
    ('Whisper', ['uísper'], False, 3),
    ('orçamento', [], False, 2),
)
DITADOS = (
    (1.1, 'Anota: ligar para o fornecedor às 10h e pedir o orçamento das caixas.'),
    (3, 'Bom dia! Recebi as fotos, ficaram ótimas. Vou montar o catálogo hoje à tarde.'),
    (26, 'Thaís, o pagamento da Padaria do Bairro caiu ontem. Pode dar baixa na planilha.'),
    (28, 'Ideia para o próximo mês: oficina de sábado, com vagas para dez pessoas.'),
    (51, 'Não precisa reenviar o contrato. A versão assinada já está na pasta.'),
)
ATAS = ('Alinhamento semanal', 'Conversa com a Padaria do Bairro', 'Oficina de sábado')
PASTA_NA_FOTO = r'C:\Users\Ana\Documents\Voz Local\Reuniões'


# O app, sem tocar no computador ----------------------------------------------------------


def esperar(app, pronto, limite=120.0) -> None:
    fim = time.perf_counter() + limite
    while not pronto():
        app.processEvents()
        time.sleep(0.004)
        if time.perf_counter() > fim:
            raise SystemExit('O app não chegou ao estado esperado a tempo.')


def abrir(app, preso: ExitStack, wav: Path, motor=None, **escolhas):
    """A janela de verdade. Teclado, campo de texto e microfone são trocados pelos dos testes."""
    from test_janela import FakeEngine, Keys

    casa = Path(preso.enter_context(tempfile.TemporaryDirectory(prefix='voz-local-foto-')))
    preso.enter_context(patch.dict(os.environ, VOZ_LOCAL_HOME=str(casa)))
    semear(casa)
    teclado = Mock(error='')
    teclado.focus.return_value = Focus(('campo',), True)
    teclado.start_watch.return_value = teclado.serial.return_value = 1
    teclado.modifiers_down.return_value = False
    teclado.insert.side_effect = lambda texto, *_: len(texto)
    trocas = {
        'Settings.load': Mock(return_value=Settings(meeting_folder=str(casa / 'atas'), **escolhas)),
        'Native': Mock(return_value=teclado),
        'Hotkeys': Keys,
        'devices': Mock(return_value=[]),
    }
    if motor is None:
        motor = FakeEngine()
        motor.final_text = RECADO
        trocas['EngineRunner'] = Mock(return_value=motor)
    for nome, valor in trocas.items():
        preso.enter_context(patch(f'voz_local.app.{nome}', valor))
    preso.enter_context(patch('voz_local.loopback.list_outputs', return_value=[]))
    preso.enter_context(patch('voz_local.calibracao._microfone', return_value=''))
    janela = programa.Window(app, wav)
    janela.tray.showMessage = Mock()
    preso.callback(janela.exit_app)
    janela.resize(940, 680)
    janela.show()
    esperar(app, lambda: janela.engine_ready)
    return janela, teclado


def semear(casa: Path) -> None:
    """Dicionário, histórico e atas de uma pessoa que não existe."""
    dicionario = Dictionary()
    for termo, grafias, favorito, usos in TERMOS:
        dicionario.add(termo, grafias, favorito).uses = usos
    dicionario.save()
    agora = dt.datetime.now(dt.timezone.utc)
    guardar = LocalStore()
    for horas, texto in reversed(DITADOS):
        guardar.add(texto, texto, {'audio_seconds': len(texto) / 14}, Settings(history_enabled=True))
    registros = json.loads((casa / 'history.json').read_text(encoding='utf-8'))
    for registro, (horas, _) in zip(registros, reversed(DITADOS), strict=True):
        registro['at'] = (agora - dt.timedelta(hours=horas)).isoformat()
    (casa / 'history.json').write_text(json.dumps(registros), encoding='utf-8')
    (casa / 'atas').mkdir()
    for dias, nome in enumerate(ATAS):
        quando = dt.datetime.now() - dt.timedelta(days=2 * dias + 1)
        ata = casa / 'atas' / f'{quando:%Y-%m-%d} {10 + dias}h00 - {nome}.md'
        ata.write_text(f'# {nome}\n', encoding='utf-8')
        os.utime(ata, (quando.timestamp(),) * 2)


def salvar(imagem, nome: str) -> None:
    TELAS.mkdir(parents=True, exist_ok=True)
    destino = TELAS / f'{nome}.png'
    imagem.save(str(destino))
    print(f'{destino.relative_to(RAIZ)}  {imagem.width()} x {imagem.height()}')


# Fotos ------------------------------------------------------------------------------------


def telas(app) -> None:
    from voz_local.audio import write_wav

    with ExitStack() as preso:
        wav = Path(preso.enter_context(tempfile.TemporaryDirectory())) / 'fala.wav'
        write_wav(wav, (0.2 * np.sin(np.arange(16000 * 2) / 12)).astype(np.float32))
        w, _ = abrir(
            app,
            preso,
            wav,
            device='cuda',
            compute_type='float16',
            model_path=str(wav.parent / 'large-v3-turbo'),
            history_enabled=True,
        )
        fotografar = lambda nome, alvo=w: (app.processEvents(), salvar(alvo.grab(), nome))

        w.next_preview = float('inf')
        w.on_press()
        esperar(app, lambda: w.state == 'recording')
        w.stop()
        esperar(app, lambda: w.state == 'idle' and w.text)
        fotografar('ditado')

        w.tabs.setCurrentWidget(w.dict_tabs)
        w.dict_sort.setCurrentIndex(w.dict_sort.findData('used'))
        fotografar('dicionario')

        w.tabs.setCurrentWidget(w.meetings_page)
        w.meet_title.setText('Alinhamento semanal')
        w.meet_folder.setText(PASTA_NA_FOTO)
        fotografar('reunioes')

        w.tabs.setCurrentWidget(w.history_tabs)
        w.refresh_history()
        fotografar('historico')

        w.tabs.setCurrentWidget(w.settings_page)
        fotografar('configuracoes')

        w.tabs.setCurrentIndex(0)
        w.calibrar_voz()
        calibracao = w.calibracao_dialog
        calibracao.resize(780, 620)
        fotografar('calibrar-voz', calibracao)
        calibracao.close()
    indicadores()


def fonte(tamanho: int, peso=QFont.Weight.Normal) -> QFont:
    letra = QFont('Segoe UI Variable Text')
    letra.setPixelSize(tamanho)
    letra.setWeight(peso)
    return letra


def indicadores() -> None:
    """Os modelos de indicador, cada um desenhado pelo próprio app no meio de uma fala."""
    from voz_local.hud_catalog import STYLES
    from voz_local.indicator import EdgeIndicator

    colunas, largura, altura, vao, legenda = 4, 300, 226, 16, 36
    fotos = [(nome.split(' (')[0], estilo) for estilo, nome in STYLES.items()] + [('Barrinha na borda', '')]
    linhas = math.ceil(len(fotos) / colunas)
    tela = QImage(
        2 * (colunas * (largura + vao) + vao),
        2 * (linhas * (altura + vao) + vao),
        QImage.Format.Format_ARGB32,
    )
    tela.setDevicePixelRatio(2)
    tela.fill(QColor(theme.GROUND))
    p = QPainter(tela)
    p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing)
    agora = [0.0]
    for i, (nome, estilo) in enumerate(fotos):
        x, y = vao + i % colunas * (largura + vao), vao + i // colunas * (altura + vao)
        p.setPen(QPen(QColor(theme.LINE), 1))
        p.setBrush(QColor(theme.SURFACE))
        p.drawRoundedRect(QRectF(x, y, largura, altura), 14, 14)
        if estilo:
            agora[0] = 0.0
            hud = VoiceOverlay(clock=lambda: agora[0], show_live_text=False)
            hud.embedded, hud.reduce_motion = True, False
            hud.configure(style=estilo, visual=Settings.visual_tema, position='baixo')
            hud.set_state('listening')
            for passo in range(46):  # o desenho tem inércia: precisa ouvir um pouco antes da foto
                agora[0] = passo / 30
                hud.set_level(0.62 + 0.3 * math.sin(passo / 2.3))
                hud._tick()
            hud.timer.stop()
            p.save()
            p.setClipRect(QRectF(x + 1, y + 1, largura - 2, altura - 2))
            p.translate(x + largura / 2 - WIDTH / 2, y + (altura - legenda) / 2 - HUD_CY)
            hud._paint(p)
            p.restore()
        else:
            barrinha = EdgeIndicator('right')
            barrinha.configure(style=Settings.hud_style)
            barrinha.set_state('recording')
            canto = QPointF(x + largura - barrinha.width(), y + (altura - legenda - barrinha.height()) / 2)
            foto = QImage(barrinha.size() * 2, QImage.Format.Format_ARGB32_Premultiplied)
            foto.setDevicePixelRatio(2)
            foto.fill(Qt.GlobalColor.transparent)
            barrinha.render(foto, QPoint(), renderFlags=QWidget.RenderFlag.DrawChildren)
            p.drawImage(canto, foto)
        p.setPen(QColor(theme.T2))
        p.setFont(fonte(14, QFont.Weight.DemiBold))
        p.drawText(QRectF(x, y + altura - legenda, largura, 24), Qt.AlignmentFlag.AlignCenter, nome)
    p.end()
    salvar(tela, 'indicadores')


# Ata --------------------------------------------------------------------------------------


def ata(app, voce: Path, outros: Path) -> None:
    """Dois WAV no lugar dos dois canais da gravação. Transcrição, separação e texto são os do app."""
    from voz_local import meeting
    from voz_local.audio import read_wav
    from voz_local.engines import EngineRunner

    settings, motor = Settings(), EngineRunner()
    with tempfile.TemporaryDirectory() as temp:
        sessao = Path(temp) / 'sessao'
        sessao.mkdir()
        canais = [read_wav(voce), read_wav(outros)]
        tamanho = max(map(len, canais))
        for nome, audio in zip(('mic.pcm', 'sistema-0.pcm'), canais, strict=True):
            inteiro = (np.clip(audio, -1, 1) * 32767).astype('<i2')
            (sessao / nome).write_bytes(np.pad(inteiro, (0, tamanho - len(inteiro))).tobytes())
        (sessao / 'sessao.json').write_text(
            json.dumps(
                {
                    'title': 'Alinhamento semanal',
                    'platform': 'Google Meet',
                    'started': '2026-12-22T10:00:00',
                    'type': 'alinhamento',
                    'trim_tail': True,
                }
            ),
            encoding='utf-8',
        )
        try:
            inicio = time.perf_counter()
            motor.run(None, settings, warm=True)
            pronto = time.perf_counter()
            trabalho = meeting.MeetingTranscriber(
                sessao, motor, lambda: settings, lambda: '', lambda texto: texto, lambda: True
            )
            feita = trabalho.finish(Path(temp) / 'atas')
        finally:
            motor.close()
        print(
            f'{settings.device}: modelo aberto em {pronto - inicio:.1f} s, '
            f'{tamanho / 16000:.0f} s de reunião em {time.perf_counter() - pronto:.1f} s'
        )
        shutil.copyfile(feita, RAIZ / 'docs/exemplo-de-ata.md')
    foto_da_ata()


def foto_da_ata() -> None:
    papel = QTextDocument()
    papel.setDefaultFont(fonte(15))
    papel.setDocumentMargin(38)
    papel.setMarkdown((RAIZ / 'docs/exemplo-de-ata.md').read_text(encoding='utf-8'))
    papel.setTextWidth(940)
    cursor = QTextCursor(papel)
    bloco = papel.begin()
    while bloco.isValid():
        lista, titulo = bloco.textList(), bloco.blockFormat().headingLevel()
        espaco = QTextBlockFormat()
        espaco.setBottomMargin(16 if titulo else 5 if lista else 11)
        ultimo_da_lista = lista and not bloco.next().textList()
        if ultimo_da_lista:
            espaco.setBottomMargin(22)
        cursor.setPosition(bloco.position())
        cursor.mergeBlockFormat(espaco)
        pinta(cursor, 0, bloco.length() - 1, theme.T1 if titulo else theme.T3 if lista else theme.T2)
        fala = re.match(r'(\[[\d:]+\]) ([^:]+:)', bloco.text())
        if fala and not lista:
            pinta(cursor, fala.start(1), fala.end(1), theme.T3, QFont.Weight.Normal)
            pinta(cursor, fala.start(2), fala.end(2), theme.ACCENT_INK, QFont.Weight.DemiBold)
        bloco = bloco.next()
    tela = QImage(1410, math.ceil(papel.size().height() * 1.5), QImage.Format.Format_ARGB32)
    tela.setDevicePixelRatio(1.5)
    tela.fill(QColor(theme.SHEET))
    p = QPainter(tela)
    papel.drawContents(p)
    p.end()
    salvar(tela, 'ata')


def pinta(cursor: QTextCursor, de: int, ate: int, cor: str, peso=None) -> None:
    inicio = cursor.block().position()
    cursor.setPosition(inicio + de)
    cursor.setPosition(inicio + ate, QTextCursor.MoveMode.KeepAnchor)
    letra = QTextCharFormat()
    letra.setForeground(QColor(cor))
    if peso:
        letra.setFontWeight(peso)
    cursor.mergeCharFormat(letra)
    cursor.setPosition(inicio)


# GIF --------------------------------------------------------------------------------------

LADO, ALTO, QUADROS = 960, 540, 20


def gif(app, wav: Path) -> None:
    """Grava o app em tempo real: o WAV faz a vez do microfone, e o texto entra na hora em que ele escreve."""
    quadros, escrito = [], []
    with ExitStack() as preso:
        w, teclado = abrir(app, preso, wav, motor='de verdade', hud_position='baixo')
        teclado.insert.side_effect = lambda texto, *_: (escrito.append(texto), len(texto))[1]
        duracao = len(programa.read_wav(wav)) / 16000
        comeco = proximo = time.perf_counter()
        fim = soltou = entrou = None
        while fim is None or time.perf_counter() < fim:
            app.processEvents()
            agora = time.perf_counter()
            if w.state == 'idle' and agora - comeco > 0.7 and soltou is None:
                w.on_press()
                apertou = time.perf_counter()
            if soltou is None and w.state == 'recording' and agora - apertou > duracao:
                w.on_release()
                soltou = agora
            if escrito and entrou is None:
                entrou = agora
                fim = agora + 2.6
            if agora >= proximo:
                proximo += 1 / QUADROS
                orbe = w.overlay.grab().toImage() if w.overlay.state != 'hidden' else None
                quadros.append(
                    (orbe, soltou is None and w.state == 'recording', escrito[0] if escrito else '')
                )
            time.sleep(0.002)
        print(
            f'{w.settings.device}: {duracao:.1f} s de fala, texto {entrou - soltou:.2f} s depois de soltar\n{escrito[0]}'
        )
    montar_gif([desenhar(*quadro) for quadro in quadros])


def desenhar(orbe, apertado: bool, texto: str) -> QImage:
    """O campo de mensagem é desenhado para a demonstração. O indicador e o texto são do app."""
    tela = QImage(LADO, ALTO, QImage.Format.Format_RGB888)
    tela.fill(QColor('#EBEBE8'))
    p = QPainter(tela)
    p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing)
    p.setPen(QPen(QColor(theme.EDGE), 1))
    p.setBrush(QColor(theme.SHEET))
    p.drawRoundedRect(QRectF(130, 30, 700, 190), 14, 14)
    p.setPen(QColor(theme.T3))
    p.setFont(fonte(17))
    p.drawText(QPointF(160, 68), 'Para:')
    p.setPen(QColor(theme.T1))
    p.setFont(fonte(17, QFont.Weight.DemiBold))
    p.drawText(QPointF(206, 68), 'Ana')
    p.setPen(QPen(QColor(theme.LINE), 1))
    p.drawLine(QPointF(160, 88), QPointF(800, 88))
    p.setPen(QColor(theme.T1))
    p.setFont(fonte(22))
    caixa = QRectF(160, 106, 640, 104)
    quebra = Qt.TextFlag.TextWordWrap
    p.drawText(caixa, quebra, texto)
    if not texto:
        p.setPen(QPen(QColor(theme.ACCENT), 2))
        p.drawLine(QPointF(161, 110), QPointF(161, 136))
    if orbe is not None:
        alto = orbe.height() * LADO * 0.66 / orbe.width()
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        p.drawImage(QRectF(LADO * 0.17, ALTO - alto - 4, LADO * 0.66, alto), orbe)
    for i, tecla in enumerate(('Ctrl', 'Alt')):
        teclinha = QRectF(130 + i * 94, 238 + 2 * apertado, 76 - 14 * i, 36)
        p.setPen(QPen(QColor(theme.ACCENT if apertado else theme.EDGE), 1.5))
        p.setBrush(QColor(theme.WASH if apertado else theme.SHEET))
        p.drawRoundedRect(teclinha, 8, 8)
        p.setPen(QColor(theme.ACCENT_INK if apertado else theme.T1))
        p.setFont(fonte(16, QFont.Weight.DemiBold))
        p.drawText(teclinha, Qt.AlignmentFlag.AlignCenter, tecla)
    p.setFont(fonte(16))
    p.setPen(QColor(theme.T3))
    p.drawText(QPointF(210, 262), '+')
    p.drawText(QPointF(302, 262), 'segurando' if apertado else '')
    p.end()
    return tela


def montar_gif(telas: list[QImage]) -> None:
    from PIL import Image

    fotos = [
        Image.frombuffer('RGB', (LADO, ALTO), bytes(t.constBits()), 'raw', 'RGB', t.bytesPerLine(), 1)
        for t in telas
    ]
    # O fim volta ao começo aos poucos, para a repetição não dar tranco.
    fotos += [Image.blend(fotos[-1], fotos[0], (i + 1) / 7) for i in range(6)]
    # Uma paleta só para o filme todo, tirada de quadros espalhados: sem isso a cor pisca.
    escolhidas = fotos[:: max(1, len(fotos) // 24)]
    amostra = Image.new('RGB', (LADO, ALTO * len(escolhidas)))
    for i, foto in enumerate(escolhidas):
        amostra.paste(foto, (0, i * ALTO))
    paleta = amostra.quantize(255, method=Image.Quantize.MEDIANCUT)
    fotos = [f.quantize(palette=paleta, dither=Image.Dither.NONE) for f in fotos]
    destino = RAIZ / 'docs/demo.gif'
    fotos[0].save(
        destino, save_all=True, append_images=fotos[1:], duration=round(1000 / QUADROS), loop=0, optimize=True
    )
    print(f'{destino.relative_to(RAIZ)}  {len(fotos) / QUADROS:.1f} s, {destino.stat().st_size / 1e6:.1f} MB')


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument('o_que', choices=['telas', 'indicadores', 'ata', 'foto-da-ata', 'gif'])
    parser.add_argument('wav', nargs='*', type=Path)
    args = parser.parse_args()
    app = QApplication([])
    app.setQuitOnLastWindowClosed(False)
    app.setStyle('Fusion')
    ensure_local_fonts()
    theme.apply(app)
    if args.o_que in ('telas', 'indicadores', 'foto-da-ata'):
        {'telas': lambda: telas(app), 'indicadores': indicadores, 'foto-da-ata': foto_da_ata}[args.o_que]()
    elif args.o_que == 'ata' and len(args.wav) == 2:
        ata(app, *args.wav)
    elif args.o_que == 'gif' and len(args.wav) == 1:
        gif(app, *args.wav)
    else:
        parser.error('faltou o WAV: "ata voce.wav outros.wav" ou "gif fala.wav"')


if __name__ == '__main__':
    multiprocessing.freeze_support()
    main()
