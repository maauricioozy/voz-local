"""Selo de gravação da reunião: pílula por cima de tudo, com tempo e botão de parar.

Também pergunta "A reunião acabou?" com contagem e sugere gravar quando uma chamada começa.
Não rouba o foco: clicar nos botões não tira o cursor do Zoom ou do Meet. Arrastar muda de
lugar e a posição fica salva.
"""

from __future__ import annotations
from PySide6.QtCore import QPoint, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QGuiApplication, QPainter
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QWidget

# Gravando é vermelho em qualquer programa. O branco por cima dele tem contraste para texto.
GRAFITE, GRAVANDO, GRAVANDO_FORTE = '#1B1B1B', '#D92D20', '#B42318'


class RecPill(QWidget):
    stop_clicked = Signal()
    keep_clicked = Signal()
    record_clicked = Signal()
    dismiss_clicked = Signal()
    open_clicked = Signal()
    moved = Signal(float, float)

    def __init__(self, x: float = 0.5, y: float = 0.0) -> None:
        super().__init__()
        self.setWindowFlags(
            Qt.WindowType.Tool
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setObjectName('recpill')
        self.rel = (min(1.0, max(0.0, float(x))), min(1.0, max(0.0, float(y))))
        self.mode = 'hidden'
        self.drag: QPoint | None = None
        self.dragged = False
        self.blink = True
        lay = QHBoxLayout(self)
        lay.setContentsMargins(14, 6, 6, 6)
        lay.setSpacing(10)
        self.dot = QLabel('●')
        self.text = QLabel('')
        self.primary = QPushButton('')
        self.secondary = QPushButton('')
        for b in (self.primary, self.secondary):
            b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
        lay.addWidget(self.dot)
        lay.addWidget(self.text)
        lay.addWidget(self.secondary)
        lay.addWidget(self.primary)
        self.setStyleSheet(
            'QLabel{color:#FFFFFF;font-size:13px;background:transparent;}'
            f'QLabel#dot{{color:{GRAVANDO};}}'
            'QPushButton{color:#FFFFFF;background:rgba(255,255,255,.12);border:none;border-radius:11px;padding:4px 12px;font-size:12px;}'
            'QPushButton:hover{background:rgba(255,255,255,.22);}'
            f'QPushButton#main{{background:{GRAVANDO};}}'
            f'QPushButton#main:hover{{background:{GRAVANDO_FORTE};}}'
        )
        self.dot.setObjectName('dot')
        self.primary.setObjectName('main')
        self.primary.clicked.connect(self._primary)
        self.secondary.clicked.connect(self._secondary)
        self.timer = QTimer(self)
        self.timer.setInterval(600)
        self.timer.timeout.connect(self._blink)
        self.hide_timer = QTimer(self)
        self.hide_timer.setSingleShot(True)
        self.hide_timer.timeout.connect(self._suggestion_expired)

    # Estados ---------------------------------------------------------------
    def show_recording(self, elapsed: str) -> None:
        if self.mode != 'recording':
            self.mode = 'recording'
            self.hide_timer.stop()
            self.primary.setText('Parar')
            self.secondary.hide()
            self.dot.setText('●')
            self.timer.start()
        self.text.setText('Gravando reunião · ' + elapsed)
        self._reveal()

    def show_asking(self, seconds: int, reason: str) -> None:
        if self.mode != 'asking':
            self.mode = 'asking'
            self.hide_timer.stop()
            self.primary.setText('Parar agora')
            self.secondary.setText('Continuar gravando')
            self.secondary.show()
            self.timer.start()
        self.text.setText(reason + ' Parando em ' + str(seconds) + ' s')
        self._reveal()

    def show_suggestion(self, label: str, seconds: int = 45) -> None:
        self.mode = 'suggest'
        self.timer.stop()
        self.dot.setText('●')
        self.dot.setStyleSheet('color:#FFFFFF;')
        self.text.setText(label + ' em chamada. Gravar a reunião?')
        self.primary.setText('Gravar')
        self.secondary.setText('Agora não')
        self.secondary.show()
        self.hide_timer.start(seconds * 1000)
        self._reveal()

    def clear(self) -> None:
        self.mode = 'hidden'
        self.timer.stop()
        self.hide_timer.stop()
        self.dot.setStyleSheet('')
        self.hide()

    # Interno ---------------------------------------------------------------
    def _primary(self) -> None:
        if self.mode in ('recording', 'asking'):
            self.stop_clicked.emit()
        elif self.mode == 'suggest':
            self.clear()
            self.record_clicked.emit()

    def _secondary(self) -> None:
        if self.mode == 'asking':
            self.keep_clicked.emit()
        elif self.mode == 'suggest':
            self.clear()
            self.dismiss_clicked.emit()

    def _suggestion_expired(self) -> None:
        if self.mode == 'suggest':
            self.clear()

    def _blink(self) -> None:
        self.blink = not self.blink
        self.dot.setStyleSheet(f'color:{GRAVANDO if self.blink else "rgba(217,45,32,.25)"};')

    def _reveal(self) -> None:
        self.adjustSize()
        self.place()
        if not self.isVisible():
            self.show()
        self.raise_()

    def place(self) -> None:
        screen = QGuiApplication.primaryScreen()
        if screen is None:
            return
        area = screen.availableGeometry()
        x = int(area.left() + self.rel[0] * (area.width() - self.width()))
        y = int(area.top() + 8 + self.rel[1] * (area.height() - self.height() - 16))
        self.move(x, y)

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(QColor(255, 255, 255, 40))
        p.setBrush(QColor(GRAFITE))
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        p.drawRoundedRect(r, r.height() / 2, r.height() / 2)
        p.end()

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.drag = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            self.dragged = False

    def mouseMoveEvent(self, event) -> None:
        if self.drag is not None:
            self.dragged = True
            self.move(event.globalPosition().toPoint() - self.drag)

    def mouseReleaseEvent(self, event) -> None:
        if self.drag is None:
            return
        self.drag = None
        screen = QGuiApplication.primaryScreen()
        if self.dragged and screen is not None:
            area = screen.availableGeometry()
            fx = (self.x() - area.left()) / max(1, area.width() - self.width())
            fy = (self.y() - area.top() - 8) / max(1, area.height() - self.height() - 16)
            self.rel = (min(1.0, max(0.0, fx)), min(1.0, max(0.0, fy)))
            self.place()
            self.moved.emit(*self.rel)
        elif not self.dragged:
            self.open_clicked.emit()
