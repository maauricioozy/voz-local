"""Sinal transitório de prévia. Não grava estilo ou formatação no destino."""

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor, QPainter, QPen, QGuiApplication
from PySide6.QtWidgets import QWidget

from .hud_catalog import JADE


class Sublinhado(QWidget):
    def __init__(self):
        super().__init__(
            None,
            Qt.WindowType.Tool
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.WindowDoesNotAcceptFocus
            | Qt.WindowType.WindowTransparentForInput,
        )
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.timeout = QTimer(self)
        self.timeout.setSingleShot(True)
        self.timeout.timeout.connect(self.hide)

    def posicionar(self, rect):
        """GetBoundingRectangles retorna pixels físicos. Qt mantém a origem de cada monitor."""
        if rect:
            x, y, w, h = rect
            for tela in QGuiApplication.screens():
                area, fator = tela.geometry(), tela.devicePixelRatio()
                a = area.x() + round((x - area.x()) / fator)
                b = area.y() + round((y + h - area.y()) / fator) - 2
                largura = round(w / fator)
                if 3 <= largura <= area.width() and 6 <= h / fator <= 140 and area.contains(a, b):
                    self.setGeometry(a, b, min(largura, area.right() - a + 1), 3)
                    self.show()
                    # Não deixar uma marca flutuando se a janela for movida ou rolada.
                    self.timeout.start(750)
                    return
        self.hide()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        pen = QPen(QColor(JADE['accent']))
        pen.setWidthF(1.4)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setDashPattern([1, 2.2])
        p.setPen(pen)
        p.drawLine(1, 1, self.width() - 1, 1)
        p.end()
