"""Demonstração do HUD instalado: roteiro de 26 s, sem microfone, sem modelo e sem inserção.

O mesmo roteiro alimenta a janela ao vivo (bandeja > Ver demonstração do HUD) e a prévia da
aba Configurações, com o mesmo componente que aparece durante o ditado.
"""

from __future__ import annotations
import math
import sys
from PySide6.QtCore import Qt, QTimer, QRectF
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QApplication, QCheckBox, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget
from .overlay import HEIGHT, WIDTH, VoiceOverlay
from .streaming import StreamingPreview

DURATION = 26.0
PHRASE = [
    (1.4, 'Bom dia'),
    (2.0, 'Bom dia, Ana.'),
    (2.6, 'Bom dia, Ana. Pode conferir'),
    (3.2, 'Bom dia, Ana. Pode confirmar a entrega'),
    (3.8, 'Bom dia, Ana. Pode confirmar a entrega de quinta'),
    (4.4, 'Bom dia, Ana. Pode confirmar a entrega de quinta'),
    (5.0, 'Bom dia, Ana. Pode confirmar a entrega de quinta às 15h na Padaria'),
    (5.6, 'Bom dia, Ana. Pode confirmar a entrega de quinta às 15h na Padaria do Barro'),
    (6.2, 'Bom dia, Ana. Pode confirmar a entrega de quinta às 15h na Padaria do Bairro?'),
    (6.8, 'Bom dia, Ana. Pode confirmar a entrega de quinta às 15h na Padaria do Bairro?'),
    (7.4, 'Bom dia, Ana. Pode confirmar a entrega de quinta às 15h na Padaria do Bairro? Não autorizei'),
    (
        8.0,
        'Bom dia, Ana. Pode confirmar a entrega de quinta às 15h na Padaria do Bairro? Não autorizei o valor de R$ 1.500',
    ),
    (
        8.6,
        'Bom dia, Ana. Pode confirmar a entrega de quinta às 15h na Padaria do Bairro? Não autorizei o valor de R$ 1.500,00 ainda.',
    ),
    (
        9.0,
        'Bom dia, Ana. Pode confirmar a entrega de quinta às 15h na Padaria do Bairro? Não autorizei o valor de R$ 1.500,00 ainda.',
    ),
]
SECOND = [(11.9, 'Manda o link'), (12.5, 'Manda o link do')]
THIRD = [
    (14.1, 'Responde pro cliente'),
    (14.7, 'Responde pro cliente que a proposta'),
    (15.3, 'Responde pro cliente que a proposta sai amanhã'),
]
FOURTH = [
    (20.6, 'Anota'),
    (21.2, 'Anota: ligar para o fornecedor'),
    (21.8, 'Anota: ligar para o fornecedor às 10h'),
]
EVENTS = [
    (0.0, 'listening', ''),
    (9.2, 'processing', ''),
    (10.3, 'done', 'Inserido'),
    (11.2, 'listening', ''),
    (12.8, 'cancelled', ''),
    (13.4, 'listening', ''),
    (15.6, 'processing', ''),
    (16.7, 'error', 'Falha local: o motor reiniciou. O áudio fica para tentar de novo.'),
    (20.2, 'listening', ''),
    (22.0, 'processing', ''),
    (22.6, 'notice', 'Não encontrei campo de texto para colar. Texto copiado: cole com Ctrl+V.'),
]
CAPTIONS = [
    (0.0, 0.9, 'Ouvindo: silêncio'),
    (0.9, 3.6, 'Ouvindo: voz média, texto chegando ao vivo'),
    (3.6, 4.3, 'Pausa'),
    (4.3, 6.4, 'Voz alta: a coroa cresce e os anéis aceleram'),
    (6.4, 7.0, 'Pausa'),
    (7.0, 9.2, 'Voz baixa'),
    (9.2, 10.3, 'Processando: só a transcrição final será inserida'),
    (10.3, 11.2, 'Pronto: texto inserido'),
    (11.2, 12.8, 'Novo ditado'),
    (12.8, 13.4, 'Esc: cancelado'),
    (13.4, 15.6, 'Novo ditado'),
    (15.6, 16.7, 'Processando'),
    (16.7, 20.2, 'Erro: a cor muda por 2,5 s'),
    (20.2, 22.0, 'Mãos livres, sem campo de texto aberto'),
    (22.0, 22.6, 'Processando'),
    (22.6, 26.0, 'Sem onde colar: o texto vai para a área de transferência'),
]
# (início, fim, nível médio) dos trechos com fala.
SPEECH = [
    (0.9, 3.6, 0.48),
    (4.3, 6.4, 0.92),
    (7.0, 9.2, 0.26),
    (11.4, 12.8, 0.55),
    (13.6, 15.6, 0.62),
    (20.4, 22.0, 0.7),
]


def level_at(t: float) -> float:
    """Envelope de fala sintético: sílabas a ~4,5 Hz com variação lenta, determinístico."""
    for start, end, base in SPEECH:
        if start <= t < end:
            edge = min(1.0, (t - start) / 0.15, (end - t) / 0.15)
            syllable = abs(math.sin(2 * math.pi * 4.3 * t + 1.7 * math.sin(2 * math.pi * 0.9 * t))) ** 0.7
            wobble = 0.85 + 0.15 * math.sin(2 * math.pi * 1.3 * t + 0.5)
            return max(0.02, min(1.0, base * edge * (0.45 + 0.65 * syllable) * wobble))
    return 0.03


def caption_at(t: float) -> str:
    return next((text for start, end, text in CAPTIONS if start <= t < end), '')


class DemoPlayer:
    """Aplica o roteiro ao VoiceOverlay real conforme o tempo t avança."""

    def __init__(self, overlay: VoiceOverlay) -> None:
        self.overlay = overlay
        self.reset()

    def reset(self) -> None:
        self.done_events = 0
        self.done_text = 0
        self.preview = StreamingPreview()
        self.queue = sorted(PHRASE + SECOND + THIRD + FOURTH)
        if self.overlay.state != 'hidden':
            self.overlay.set_state('hidden')

    def update(self, t: float) -> None:
        o = self.overlay
        while self.done_events < len(EVENTS) and EVENTS[self.done_events][0] <= t:
            _, state, message = EVENTS[self.done_events]
            if not o.can_enter(state):
                o.set_state('hidden')
            if state == 'listening':
                self.preview.reset()
            o.set_state(state, message)
            self.done_events += 1
        while self.done_text < len(self.queue) and self.queue[self.done_text][0] <= t:
            if o.state in ('listening', 'processing'):
                self.preview.feed(self.queue[self.done_text][1])
                stable, tentative = self.preview.stable, self.preview.tentative
                if o.state == 'processing':
                    stable, tentative = (stable + ' ' + tentative).strip(), ''
                o.set_preview(stable, tentative)
            self.done_text += 1
        o.set_level(level_at(t) if o.state == 'listening' else 0)


class DemoWindow(QWidget):
    """Janela pequena com legenda; o orbe aparece no lugar de sempre, sem roubar foco."""

    def __init__(
        self, show_live_text: bool = True, palette: str = 'ciano', appearance: dict | None = None
    ) -> None:
        super().__init__()
        self.setWindowTitle('Voz Local | Demonstração do HUD de voz')
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)
        lay = QVBoxLayout(self)
        intro = QLabel(
            'Demonstração local do HUD instalado. Sem microfone, sem modelo e sem inserir texto em lugar nenhum.'
        )
        intro.setWordWrap(True)
        lay.addWidget(intro)
        self.caption = QLabel('')
        self.caption.setStyleSheet('font-size:18px;font-weight:600;padding:8px 0;')
        lay.addWidget(self.caption)
        self.clock_label = QLabel('')
        lay.addWidget(self.clock_label)
        row = QHBoxLayout()
        lay.addLayout(row)
        self.loop = QCheckBox('Repetir sempre')
        self.loop.setChecked(True)
        row.addWidget(self.loop)
        again = QPushButton('Recomeçar')
        again.clicked.connect(self.restart)
        row.addWidget(again)
        close = QPushButton('Fechar')
        close.clicked.connect(self.close)
        row.addWidget(close)
        self.resize(460, 170)
        self.overlay = VoiceOverlay(show_live_text=show_live_text, palette=palette)
        if appearance:
            self.overlay.configure(**appearance)
        self.player = DemoPlayer(self.overlay)
        self.timer = QTimer(self)
        self.timer.setInterval(16)
        self.timer.timeout.connect(self.step)
        self.t0 = 0.0

    def restart(self) -> None:
        self.player.reset()
        self.t0 = self.overlay.clock()
        self.timer.start()
        self.step()

    def showEvent(self, event) -> None:
        screen = QApplication.primaryScreen().availableGeometry()
        self.move(screen.center().x() - self.width() // 2, screen.top() + 80)
        super().showEvent(event)
        if not self.timer.isActive():
            self.restart()

    def step(self) -> None:
        t = self.overlay.clock() - self.t0
        if t >= DURATION:
            if self.loop.isChecked():
                self.restart()
                return
            self.timer.stop()
            self.caption.setText('Fim. Clique em Recomeçar para ver de novo.')
            return
        self.player.update(t)
        self.caption.setText(caption_at(t))
        self.clock_label.setText(f'{t:4.1f} s de {DURATION:.0f} s  •  estado: {self.overlay.state}')

    def closeEvent(self, event) -> None:
        self.timer.stop()
        if self.overlay.state != 'hidden':
            self.overlay.set_state('hidden')
        self.overlay.close()
        super().closeEvent(event)


class HudPreview(QWidget):
    """Pré-visualização ao vivo nas Configurações: o mesmo HUD rodando o roteiro da demonstração."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setMinimumHeight(240)
        self.overlay = VoiceOverlay()
        self.overlay.embedded = True
        self.player = DemoPlayer(self.overlay)
        self.t0 = self.overlay.clock()
        self.timer = QTimer(self)
        self.timer.setInterval(16)
        self.timer.timeout.connect(self.step)
        self.timer.start()

    def configure(self, **appearance) -> None:
        self.overlay.configure(**appearance)
        self.update()

    def step(self) -> None:
        if not self.isVisible():
            return
        t = self.overlay.clock() - self.t0
        if t >= DURATION:
            self.player.reset()
            self.t0 = self.overlay.clock()
            t = 0.0
        self.player.update(t)
        if self.overlay.state != 'hidden':
            self.overlay._tick()
        self.update()

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor('#1B1F26'))
        p.drawRoundedRect(QRectF(self.rect()), 10, 10)
        if self.overlay.state != 'hidden':
            scale = min(self.width() / WIDTH, self.height() / HEIGHT)
            p.translate((self.width() - WIDTH * scale) / 2, (self.height() - HEIGHT * scale) / 2)
            p.scale(scale, scale)
            self.overlay._paint(p)
        p.end()


def main() -> int:
    from .core import install_offline_guard

    install_offline_guard()
    app = QApplication.instance() or QApplication(sys.argv[:1])
    app.setApplicationName('Voz Local')
    window = DemoWindow()
    window.show()
    return app.exec()


if __name__ == '__main__':
    raise SystemExit(main())
