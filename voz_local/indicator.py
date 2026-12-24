"""Pílula na borda da tela que mostra que o Voz Local está ativo.

Fica na borda direita, esquerda ou de baixo; arrastar muda de lugar e a posição é salva.
Clique abre o app, botão direito mostra o menu da bandeja. Não aceita foco de teclado.
"""

from __future__ import annotations
import math
import time
from PySide6.QtCore import QPoint, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QCursor, QGuiApplication, QPainter, QPainterPath, QPen, QRadialGradient
from PySide6.QtWidgets import QToolTip, QWidget
from .hud_catalog import JADE

# Cores padrão até o app passar a aparência escolhida; 'processing' usa o tom claro.
DEFAULT_PALETTE = {tom: QColor(cor) for tom, cor in JADE.items()}
COLORS = {
    'idle': DEFAULT_PALETTE['accent'],
    'recording': DEFAULT_PALETTE['accent'],
    'processing': DEFAULT_PALETTE['light'],
    'meeting': DEFAULT_PALETTE['accent'],
}
# Cápsula grafite, a mesma tinta do HUD encaixado: o HUD nasce dela sem troca de cor.
CAPSULE = QColor(20, 20, 22, 238)
# Repouso discreto: pílula fina, escura e translúcida,
# com contorno na cor do app; no hover abre em 0,12 s para a cápsula sólida com o símbolo do modelo.
RESTING_FILL = QColor(0, 0, 0, 128)
RESTING_BORDER_ALPHA = 150
HOVER_SECONDS = 0.12
READY_THICKNESS, READY_LENGTH = 30.0, 50.0
TIPS = {
    'idle': 'Voz Local ativo. Clique para abrir.',
    'recording': 'Gravando o ditado.',
    'processing': 'Transcrevendo no computador.',
    'meeting': 'Gravando a reunião localmente.',
}
SIDES = ('right', 'left', 'bottom')
BAR_THICKNESS, BAR_LENGTH = 8.0, 40.0
# Centro da cápsula a partir da borda da tela (3 px de folga + meia largura): onde o HUD se ancora.
DOCK_INSET = 3 + BAR_THICKNESS / 2


def _bezier_y(x: float, x1: float, y1: float, x2: float, y2: float) -> float:
    """Curva de Bézier cúbica de (0,0) a (1,1): acha t pelo x (bisseção) e devolve o y."""
    if x <= 0:
        return 0.0
    if x >= 1:
        return 1.0
    lo, hi = 0.0, 1.0
    for _ in range(30):
        t = (lo + hi) / 2
        bx = 3 * (1 - t) ** 2 * t * x1 + 3 * (1 - t) * t * t * x2 + t**3
        lo, hi = (t, hi) if bx < x else (lo, t)
    t = (lo + hi) / 2
    return 3 * (1 - t) ** 2 * t * y1 + 3 * (1 - t) * t * t * y2 + t**3


def snap_ease(x: float) -> float:
    """Arranque rápido e chegada macia, a curva das transições curtas da barra."""
    return _bezier_y(x, 0.05, 0.6, 0.4, 0.95)


def paint_glyph(p: QPainter, style: str, accent: QColor, light: QColor, r: float, h: float) -> None:
    """Símbolo parado do modelo do HUD, centrado na origem: r é meia largura útil, h meio comprimento (eixo y)."""
    pen = QPen(accent)
    pen.setWidthF(max(1.1, r * 0.3))
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.setPen(pen)
    if style in ('ondas', 'respiro', 'fluxo'):
        if style == 'ondas':
            sizes = (0.4, 0.85, 0.55, 1.0, 0.5)
        elif style == 'respiro':
            sizes = tuple(0.25 + 0.75 * math.exp(-(((i - 3) / 1.5) ** 2)) for i in range(7))
        else:
            sizes = tuple(0.15 + 0.85 * max(0.0, 1 - (i - 4.5) ** 2 / 20) for i in range(10))
        n = len(sizes)
        span = h * {'ondas': 0.62, 'respiro': 0.72, 'fluxo': 0.8}[style]
        for i, size in enumerate(sizes):
            y = -span + i * 2 * span / (n - 1)
            w = r * size
            p.drawLine(QPointF(-w, y), QPointF(w, y))
    elif style == 'reator':
        # Anel segmentado em três arcos e centro aceso, como o reator do HUD.
        ring = QRectF(-r, -r, 2 * r, 2 * r)
        pen.setWidthF(max(1.1, r * 0.26))
        pen.setCapStyle(Qt.PenCapStyle.FlatCap)
        p.setPen(pen)
        for start in (90, 210, 330):
            p.drawArc(ring, int((start + 14) * 16), int(92 * 16))
        glow = QRadialGradient(QPointF(0, 0), r * 0.62)
        core = QColor(light)
        glow.setColorAt(0, core)
        edge = QColor(accent)
        edge.setAlpha(0)
        glow.setColorAt(1, edge)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(glow)
        p.drawEllipse(QPointF(0, 0), r * 0.62, r * 0.62)
        p.setBrush(light)
        p.drawEllipse(QPointF(0, 0), r * 0.3, r * 0.3)
    elif style == 'minimal':
        pen.setWidthF(max(1.1, r * 0.24))
        p.setPen(pen)
        p.drawEllipse(QPointF(0, 0), r * 0.92, r * 0.92)
    elif style == 'perola':
        g = QRadialGradient(QPointF(-r * 0.35, -r * 0.4), r * 1.15)
        g.setColorAt(0, light)
        g.setColorAt(1, accent)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(g)
        p.drawEllipse(QPointF(0, 0), r * 0.95, r * 0.95)
    elif style == 'foco':
        w, y, l = r * 0.95, r * 1.45, r * 0.55
        for sx in (-1, 1):
            for sy in (-1, 1):
                path = QPainterPath(QPointF(sx * w, sy * (y - l)))
                path.lineTo(sx * w, sy * y)
                path.lineTo(sx * (w - l), sy * y)
                p.drawPath(path)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(light)
        p.drawEllipse(QPointF(0, 0), r * 0.22, r * 0.22)
    elif style in ('linha', 'seda'):
        waves = ((0.62, 0.0, 255),) if style == 'linha' else ((0.7, 0.0, 255), (0.5, 2.0, 140))
        for amp, phase, alpha in waves:
            c = QColor(accent)
            c.setAlpha(alpha)
            pen.setColor(c)
            p.setPen(pen)
            path = QPainterPath()
            for i in range(29):
                y = -h * 0.72 + i * 1.44 * h / 28
                x = amp * r * math.sin(i / 28 * 2 * math.pi + phase)
                path.moveTo(x, y) if i == 0 else path.lineTo(x, y)
            p.drawPath(path)
    elif style == 'matriz':
        p.setPen(Qt.PenStyle.NoPen)
        rows = 6
        span = h * 0.62
        for row in range(rows):
            for col in (-1, 1):
                c = QColor(accent)
                c.setAlpha(255 if (row + (col > 0)) % 2 == 0 else 110)
                p.setBrush(c)
                p.drawEllipse(QPointF(col * r * 0.48, -span + row * 2 * span / (rows - 1)), r * 0.2, r * 0.2)
    elif style == 'duna':
        path = QPainterPath(QPointF(0, -h * 0.7))
        path.cubicTo(QPointF(r * 1.15, -h * 0.3), QPointF(r * 0.6, h * 0.4), QPointF(0, h * 0.7))
        path.cubicTo(QPointF(-r * 0.7, h * 0.3), QPointF(-r * 0.95, -h * 0.45), QPointF(0, -h * 0.7))
        g = QRadialGradient(QPointF(0, 0), h * 0.7)
        g.setColorAt(0, light)
        g.setColorAt(1, accent)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(g)
        p.drawPath(path)


def paint_capsule(
    p: QPainter,
    rect: QRectF,
    style: str,
    palette: dict,
    *,
    vertical: bool = True,
    glyph: float = 1.0,
    border: float = 1.0,
    fill: QColor | None = None,
) -> None:
    """Cápsula grafite com o símbolo do modelo. O HUD encaixado reusa este desenho no 1º quadro."""
    radius = min(rect.width(), rect.height()) / 2
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(fill if fill is not None else CAPSULE)
    p.drawRoundedRect(rect, radius, radius)
    if border > 0:
        edge = QColor(palette['accent'])
        edge.setAlpha(int(110 * border))
        pen = QPen(edge)
        pen.setWidthF(1)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(rect.adjusted(0.5, 0.5, -0.5, -0.5), radius - 0.5, radius - 0.5)
    if glyph <= 0:
        return
    cross, length = (rect.width(), rect.height()) if vertical else (rect.height(), rect.width())
    p.save()
    p.setOpacity(p.opacity() * glyph)
    p.translate(rect.center())
    if not vertical:
        p.rotate(90)
    # Símbolo do tamanho de um ícone (~16 px na cápsula aberta de 30 px), centrado.
    paint_glyph(
        p,
        style,
        QColor(palette['accent']),
        QColor(palette['light']),
        cross * 0.26,
        min(length / 2 - 4, cross * 0.62),
    )
    p.restore()


class EdgeIndicator(QWidget):
    clicked = Signal()
    menu = Signal(QPoint)
    moved = Signal(str, float)

    def __init__(self, side: str = 'right', position: float = 0.5) -> None:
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
        self.setMouseTracking(True)
        self.side = side if side in SIDES else 'right'
        self.position = min(0.95, max(0.05, float(position)))
        self.state = 'idle'
        self.style_name = ''
        self.tips = dict(TIPS)
        self.palette = dict(DEFAULT_PALETTE)
        self.hover = 0.0
        self.hover_from = 0.0
        self.hover_at = time.perf_counter()
        self.hovering = False
        self.drag: QPoint | None = None
        self.dragged = False
        self.target_screen = None
        self.started = time.perf_counter()
        self.timer = QTimer(self)
        self.timer.setInterval(33)
        self.timer.timeout.connect(self._tick)
        self.place()

    def vertical(self) -> bool:
        return self.side in ('left', 'right')

    def place(self) -> None:
        screen = (
            self.target_screen
            if self.target_screen in QGuiApplication.screens()
            else QGuiApplication.primaryScreen()
        )
        if screen is None:
            return
        area = screen.availableGeometry()
        if self.vertical():
            self.resize(40, 84)
            x = area.right() - self.width() + 1 if self.side == 'right' else area.left()
            y = int(area.top() + self.position * area.height() - self.height() / 2)
        else:
            self.resize(84, 40)
            x = int(area.left() + self.position * area.width() - self.width() / 2)
            y = area.bottom() - self.height() + 1
        self.move(x, y)

    def set_target_screen(self, screen) -> None:
        if screen == self.target_screen:
            return
        self.target_screen = screen
        self.place()

    def set_state(self, state: str) -> None:
        if state == self.state:
            return
        self.state = state if state in COLORS else 'idle'
        self.started = time.perf_counter()
        self.setToolTip(self.tips[self.state])
        self._sync_timer()
        self.update()

    def configure(
        self, *, style: str | None = None, colors: dict | None = None, dica: str | None = None
    ) -> None:
        """Aparência do HUD: a barrinha vira miniatura do modelo, na cor da paleta."""
        if style is not None:
            self.style_name = style
        if dica is not None:
            self.tips['idle'] = dica
            self.setToolTip(self.tips[self.state])
        if colors is not None:
            self.palette = {k: QColor(colors.get(k, DEFAULT_PALETTE[k])) for k in DEFAULT_PALETTE}
        self.update()

    def openness(self) -> float:
        # Gravando ou transcrevendo com a barrinha à vista, ela fica aberta.
        return 1.0 if self.state != 'idle' else self.hover

    def bar_rect(self) -> QRectF:
        o = self.openness()
        thick = BAR_THICKNESS + (READY_THICKNESS - BAR_THICKNESS) * o
        length = BAR_LENGTH + (READY_LENGTH - BAR_LENGTH) * o
        if self.vertical():
            x = self.width() - thick - 3 if self.side == 'right' else 3
            return QRectF(x, (self.height() - length) / 2, thick, length)
        return QRectF((self.width() - length) / 2, self.height() - thick - 3, length, thick)

    def anchor_global(self) -> QPointF:
        return QPointF(self.mapToGlobal(QPoint(0, 0))) + self.bar_rect().center()

    def _sync_timer(self) -> None:
        goal = 1.0 if self.hovering else 0.0
        busy = self.state != 'idle' or self.hover != goal
        if busy and not self.timer.isActive():
            self.timer.start()
        elif not busy:
            self.timer.stop()

    def _set_hovering(self, on: bool) -> None:
        if on == self.hovering:
            return
        self.hovering = on
        self.hover_from = self.hover
        self.hover_at = time.perf_counter()
        self.timer.setInterval(16)
        self._sync_timer()

    def _tick(self) -> None:
        goal = 1.0 if self.hovering else 0.0
        x = (time.perf_counter() - self.hover_at) / HOVER_SECONDS
        self.hover = goal if x >= 1 else self.hover_from + (goal - self.hover_from) * snap_ease(x)
        self._sync_timer()
        self.update()

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = self.bar_rect()
        palette = dict(self.palette)
        o = self.openness()
        if self.state == 'processing':
            palette['accent'] = palette['light']
        if self.state != 'idle':
            t = time.perf_counter() - self.started
            pulse = 0.5 + 0.5 * math.sin(t * (7 if self.state == 'recording' else 4))
            glow = QColor(palette['accent'])
            glow.setAlpha(int(80 * pulse))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(glow)
            r = min(rect.width(), rect.height()) / 2 + 2
            p.drawRoundedRect(rect.adjusted(-2, -2, 2, 2), r, r)
        # Repouso: pílula translúcida com contorno na cor do app; aberta: cápsula sólida com o símbolo.
        fill = QColor(*[round(a + (b - a) * o) for a, b in zip(RESTING_FILL.getRgb(), CAPSULE.getRgb())])
        border = (RESTING_BORDER_ALPHA + (110 - RESTING_BORDER_ALPHA) * o) / 110
        paint_capsule(
            p,
            rect,
            self.style_name or 'reator',
            palette,
            vertical=self.vertical(),
            glyph=o,
            border=border,
            fill=fill,
        )
        if self.state == 'meeting':
            # Ponto branco na ponta da cápsula: reunião gravando, sem cobrir o símbolo.
            tip = (
                QPointF(rect.center().x(), rect.top() + 4)
                if self.vertical()
                else QPointF(rect.right() - 4, rect.center().y())
            )
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(255, 255, 255, 235))
            p.drawEllipse(tip, 1.8, 1.8)
        p.end()

    def enterEvent(self, event) -> None:
        self._set_hovering(True)
        QToolTip.showText(QCursor.pos(), self.tips[self.state], self)

    def leaveEvent(self, event) -> None:
        self._set_hovering(False)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.RightButton:
            self.menu.emit(event.globalPosition().toPoint())
            return
        self.drag = event.globalPosition().toPoint()
        self.dragged = False

    def mouseMoveEvent(self, event) -> None:
        if self.drag is None:
            return
        now = event.globalPosition().toPoint()
        if (now - self.drag).manhattanLength() > 6:
            self.dragged = True
        if self.dragged:
            self.move(now - QPoint(self.width() // 2, self.height() // 2))

    def mouseReleaseEvent(self, event) -> None:
        if self.drag is None:
            return
        self.drag = None
        if not self.dragged:
            self.clicked.emit()
            return
        # Encaixa na borda mais próxima (direita, esquerda ou embaixo) e salva.
        self.target_screen = (
            QGuiApplication.screenAt(event.globalPosition().toPoint()) or QGuiApplication.primaryScreen()
        )
        area = self.target_screen.availableGeometry()
        c = self.geometry().center()
        distances = {
            'left': c.x() - area.left(),
            'right': area.right() - c.x(),
            'bottom': area.bottom() - c.y(),
        }
        self.side = min(distances, key=distances.get)
        if self.vertical():
            self.position = min(0.95, max(0.05, (c.y() - area.top()) / max(1, area.height())))
        else:
            self.position = min(0.95, max(0.05, (c.x() - area.left()) / max(1, area.width())))
        self.place()
        self.moved.emit(self.side, round(self.position, 4))
