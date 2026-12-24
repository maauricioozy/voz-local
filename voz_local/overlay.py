"""HUD de voz em QPainter vetorial: sem OpenGL, rede ou captura de conteúdo.

Centro tipo reator, anéis segmentados girando em sentidos opostos, coroa de barras
radiais que segue o espectro real da voz, partículas em órbita e painel de texto
opaco abaixo. A janela não aceita foco nem cliques: o campo de quem dita continua ativo.
"""

from __future__ import annotations
import math
import os
from pathlib import Path
import time
import numpy as np
from PySide6.QtCore import Qt, QTimer, QRectF, QPointF, Signal
from PySide6.QtGui import (
    QColor,
    QCursor,
    QFont,
    QFontDatabase,
    QFontMetricsF,
    QGuiApplication,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QRadialGradient,
    QTextLayout,
    QTextOption,
)
from PySide6.QtWidgets import QWidget
from .hud_catalog import JADE, STYLES, MOTION_STYLES, STAGE_SIZES, DOCK_SIZES
from .motion_styles import paint_motion_style


STATES = {'hidden', 'listening', 'processing', 'done', 'notice', 'cancelled', 'error'}
TRANSITIONS = {
    'hidden': {'listening', 'error', 'notice'},
    'listening': {'processing', 'cancelled', 'error', 'hidden'},
    'processing': {'done', 'notice', 'cancelled', 'error', 'hidden'},
    'done': {'hidden', 'listening', 'error'},
    'notice': {'hidden', 'listening', 'error'},
    'cancelled': {'hidden', 'listening', 'error'},
    'error': {'hidden', 'listening'},
}
DOCK_OPEN_SECONDS = 0.22
DURATIONS = {'done': 0.420, 'notice': 3.2, 'cancelled': 0.260, 'error': 2.5}
WIDTH, HUD_CY, PANEL_TOP, HEIGHT = 640, 104, 206, 310
BANDS = 32
SIZE = 0.86  # HUD um pouco menor que a área desenhada: chama atenção sem cobrir a tela
# Jade é a cor do ícone do app. Erro sempre em vermelho, em qualquer visual.
PALETTES = {
    'ciano': {'accent': QColor('#2EC8F0'), 'light': QColor('#A6EEFF'), 'strong': QColor('#1683A8')},
    'jade': {tom: QColor(cor) for tom, cor in JADE.items()},
    'verde': {'accent': QColor('#2EE59D'), 'light': QColor('#A8FFD9'), 'strong': QColor('#14A36B')},
    'roxo': {'accent': QColor('#9B6BFF'), 'light': QColor('#D2BFFF'), 'strong': QColor('#6A3FD6')},
    'ambar': {'accent': QColor('#FFB020'), 'light': QColor('#FFDB8A'), 'strong': QColor('#C47F00')},
    'branco': {'accent': QColor('#DDE6F0'), 'light': QColor('#FFFFFF'), 'strong': QColor('#8C9AAB')},
    'error': {'accent': QColor('#E5484D'), 'light': QColor('#FF8A8D'), 'strong': QColor('#A3262B')},
}
PALETTE_LABELS = {
    'ciano': 'Ciano',
    'jade': 'Jade (a cor do app)',
    'verde': 'Verde neon',
    'roxo': 'Roxo',
    'ambar': 'Âmbar',
    'branco': 'Branco gelo',
    'custom': 'Personalizada',
}
SIZES = {'pequeno': 0.70, 'medio': 0.86, 'grande': 1.0}
INTENSITIES = {'sutil': 0.6, 'normal': 1.0, 'intensa': 1.45}
POSITIONS = {
    'baixo': 'Embaixo, perto da barra de tarefas',
    'cima': 'Em cima, no topo da tela',
    'indicador': 'Na barrinha da borda',
}


def custom_palette(hex_color: str) -> dict:
    """Uma cor escolhida vira o trio de destaque, claro e forte."""
    base = QColor(hex_color)
    if not base.isValid():
        return PALETTES['ciano']
    return {'accent': base, 'light': base.lighter(155), 'strong': base.darker(150)}


def resolve_palette(name: str, custom: str, visual: str) -> dict:
    """Cores da aparência escolhida, fora de erro. A barrinha da borda usa a mesma conta do HUD."""
    if visual == 'grafite':
        return PALETTES['jade']
    if name == 'custom':
        return custom_palette(custom)
    return PALETTES.get(name, PALETTES['jade'])


def rms_level(rms: float) -> float:
    if not math.isfinite(rms) or rms <= 0:
        return 0.0
    return min(1.0, max(0.0, (20 * math.log10(rms) + 50) / 38))


def ensure_local_fonts() -> None:
    # O plugin offscreen do Qt no Windows não enumera as fontes do sistema.
    if os.name == 'nt' and 'Segoe UI Variable' not in QFontDatabase.families():
        fonts = Path(os.environ.get('WINDIR', 'C:/Windows')) / 'Fonts'
        for name in ('SegUIVar.ttf', 'segoeui.ttf', 'seguisym.ttf'):
            path = fonts / name
            if path.is_file():
                QFontDatabase.addApplicationFont(str(path))


def ease_out(x: float) -> float:
    x = min(1.0, max(0.0, x))
    return 1 - (1 - x) ** 3


def ease_in_out(x: float) -> float:
    x = min(1.0, max(0.0, x))
    return x * x * (3 - 2 * x)


_WINDOWS: dict[int, np.ndarray] = {}


def spectrum_bands(audio, bands: int = BANDS, rate: int = 16000) -> np.ndarray:
    """Energia 0 a 1 em faixas logarítmicas de 90 Hz a 7 kHz, a partir do áudio mais recente."""
    data = np.asarray(audio if audio is not None else [], dtype=np.float32)[-1024:]
    if len(data) < 64:
        return np.zeros(bands, np.float32)
    window = _WINDOWS.get(len(data))
    if window is None:
        window = _WINDOWS[len(data)] = np.hanning(len(data)).astype(np.float32)
    mag = np.abs(np.fft.rfft(data * window)) / (len(data) / 4)
    freqs = np.fft.rfftfreq(len(data), 1 / rate)
    edges = np.geomspace(90, 7000, bands + 1)
    idx = np.clip(np.searchsorted(freqs, edges), 1, len(mag) - 1)
    out = np.array([mag[a : max(a + 1, b)].max() for a, b in zip(idx[:-1], idx[1:])], dtype=np.float32)
    db = 20 * np.log10(np.maximum(out, 1e-7))
    return np.clip((db + 62) / 44, 0, 1).astype(np.float32)


def synthetic_bands(t: float, level: float, bands: int = BANDS) -> np.ndarray:
    """Espectro plausível quando não há áudio (demonstração e folha): formantes que se movem."""
    i = np.arange(bands, dtype=np.float32) / bands
    shape = (
        0.55 * np.exp(-(((i - 0.18 - 0.06 * math.sin(t * 2.3)) / 0.16) ** 2))
        + 0.45 * np.exp(-(((i - 0.45 - 0.08 * math.sin(t * 1.7 + 1)) / 0.14) ** 2))
        + 0.18 * np.exp(-(((i - 0.75) / 0.2) ** 2))
    )
    flutter = 0.75 + 0.25 * np.sin(t * 17 + i * 23) * np.sin(t * 5.3 + i * 7)
    return np.clip(level * (0.25 + 0.95 * shape) * flutter, 0, 1).astype(np.float32)


class VoiceOverlay(QWidget):
    """Estados explícitos; prévia é texto desenhado, nunca entrada de teclado.

    Cada mudança de estado parte dos valores que estão na tela (escala, opacidade,
    brilho), então não há salto entre estados. O relógio é injetável para a
    demonstração gravada quadro a quadro.
    """

    state_changed = Signal(str)
    visual = 'classico'  # 'grafite' = grafite, branco e jade; 'classico' = a cor escolhida pela pessoa

    def __init__(self, *, show_live_text: bool = True, clock=None, palette: str = 'ciano') -> None:
        super().__init__()
        ensure_local_fonts()
        self.setWindowFlags(
            Qt.WindowType.Tool
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.WindowDoesNotAcceptFocus
            | Qt.WindowType.WindowTransparentForInput
        )
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.resize(WIDTH, HEIGHT)
        self.clock = clock or (lambda: time.perf_counter())
        self.state = 'hidden'
        self.show_live_text = show_live_text
        self.stable = ''
        self.tentative = ''
        self.message = ''
        self.final_text = ''
        self.done_hold = DURATIONS['done']
        self.level = 0.0
        self.target_level = 0.0
        self.phase = 0.0
        self.speed = 0.2
        self.level_source = None
        self.spectrum_source = None
        self.bands = np.zeros(BANDS, np.float32)
        self.rot = [0.0, 0.0, 0.0]
        self.sweep = 0.0
        rng = np.random.default_rng(7)
        self.particles = [
            (float(a), float(r), float(s), float(z))
            for a, r, s, z in zip(
                rng.uniform(0, 360, 22),
                rng.uniform(58, 96, 22),
                rng.uniform(-40, 60, 22),
                rng.uniform(0.6, 1.8, 22),
            )
        ]
        self.style_name = 'reator'
        self.size_factor = SIZE
        self.intensity = 1.0
        self.position = 'baixo'
        self.custom_color = '#2EC8F0'
        self.embedded = False  # pré-visualização dentro do app: sem janela própria
        self.dock_side = 'left'
        self.dock_anchor = None
        self.dock_point = QPointF(20, 220)
        self.dock_origin = 0.0
        self.reduce_motion = False
        if os.name == 'nt':
            try:
                import ctypes

                enabled = ctypes.c_int(1)
                if ctypes.windll.user32.SystemParametersInfoW(0x1042, 0, ctypes.byref(enabled), 0):
                    self.reduce_motion = not bool(enabled.value)
            except Exception:
                pass
        self.set_palette(palette)
        self.fps = 60
        self.detail = 1.0
        self.frame_times = []
        self.started = self.clock()
        self.last_tick = self.started
        self.frozen_elapsed = None
        self.shown = {'scale': 0.7, 'alpha': 0.0, 'box': 0.0, 'ring': 0.0, 'glow': 0.0}
        self.origin = dict(self.shown)
        self.activity_origin = 0.0
        self.timer = QTimer(self)
        self.timer.setTimerType(Qt.TimerType.PreciseTimer)
        self.timer.setInterval(16)
        self.timer.timeout.connect(self._tick)
        self.font = QFont('Segoe UI Variable')
        self.font.setPixelSize(16)
        self._layout_cache = None

    def set_palette(self, name: str) -> None:
        self.palette_name = name if name in PALETTE_LABELS else 'jade'
        self.update()

    def configure(
        self,
        *,
        style: str | None = None,
        palette: str | None = None,
        color: str | None = None,
        size: str | None = None,
        intensity: str | None = None,
        position: str | None = None,
        visual: str | None = None,
    ) -> None:
        """Aparência escolhida nas Configurações; valores desconhecidos voltam ao padrão."""
        if style is not None:
            self.style_name = style if style in STYLES else 'reator'
        if color is not None and QColor(color).isValid():
            self.custom_color = color
        if palette is not None:
            self.set_palette(palette)
        if visual is not None:
            self.visual = visual if visual in ('grafite', 'classico') else 'grafite'
        if size is not None:
            self.size_factor = SIZES.get(size, SIZE)
        if intensity is not None:
            self.intensity = INTENSITIES.get(intensity, 1.0)
        if position is not None:
            self.position = position if position in POSITIONS else 'baixo'
        self.update()

    def ink(self, alpha: int) -> QColor:
        return QColor(18, 18, 18, alpha) if self.visual == 'grafite' else QColor(22, 22, 24, alpha)

    def paper_tone(self, alpha: int = 255) -> QColor:
        return QColor(230, 230, 230, alpha) if self.visual == 'grafite' else QColor(235, 237, 240, alpha)

    def colors(self) -> dict:
        if self.state == 'error':
            return PALETTES['error']
        return resolve_palette(self.palette_name, self.custom_color, self.visual)

    def position_on_cursor_screen(self) -> None:
        if self.position == 'indicador':
            self.position_at_dock()
            return
        screen = getattr(self, 'target_screen', None)
        if screen not in QGuiApplication.screens():
            screen = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
        if screen:
            # Colado na barra de tarefas (ou no topo) para não cobrir o texto que está sendo escrito.
            area = screen.availableGeometry()
            y = area.top() + 8 if self.position == 'cima' else area.bottom() - 16 - self.height()
            self.move(area.center().x() - self.width() // 2, y)

    def set_target_screen(self, screen) -> None:
        if screen == getattr(self, 'target_screen', None):
            return
        self.target_screen = screen
        if not self.embedded and self.state != 'hidden':
            self.position_on_cursor_screen()

    def set_dock(self, side: str, anchor=None) -> None:
        selected = side if side in ('left', 'right', 'bottom') else 'left'
        point = QPointF(anchor) if anchor is not None else None
        if selected == self.dock_side and point == self.dock_anchor:
            return
        self.dock_side = selected
        self.dock_anchor = point
        if self.position == 'indicador' and self.state != 'hidden' and not self.embedded:
            self.position_at_dock()

    def position_at_dock(self) -> None:
        screen = (
            QGuiApplication.screenAt(self.dock_anchor.toPoint()) if self.dock_anchor is not None else None
        ) or QGuiApplication.primaryScreen()
        if not screen:
            return
        area = screen.availableGeometry()
        from .indicator import BAR_LENGTH, DOCK_INSET

        anchor = self.dock_anchor or (
            QPointF(area.left() + DOCK_INSET, area.center().y())
            if self.dock_side == 'left'
            else QPointF(area.right() - DOCK_INSET + 1, area.center().y())
            if self.dock_side == 'right'
            else QPointF(area.center().x(), area.bottom() - DOCK_INSET + 1)
        )
        x = (
            area.left()
            if self.dock_side == 'left'
            else area.right() - WIDTH + 1
            if self.dock_side == 'right'
            else round(anchor.x() - WIDTH / 2)
        )
        # Reserve espaço acima da base da barra para a cápsula vertical inteira.
        length = (
            DOCK_SIZES[self.style_name][1]
            if self.style_name in MOTION_STYLES
            else 220
            if self.style_name == 'ondas'
            else 224
        )
        dock_y = (
            max(HUD_CY, length * self.size_factor - BAR_LENGTH / 2 + 8)
            if self.dock_side != 'bottom'
            else HUD_CY
        )
        y = round(anchor.y() - dock_y)
        x = max(area.left(), min(x, area.right() - WIDTH + 1))
        y = max(area.top(), min(y, area.bottom() - HEIGHT + 1))
        self.move(x, y)
        self.dock_point = QPointF(anchor.x() - x, anchor.y() - y)

    def dock_progress(self, elapsed: float) -> float:
        if self.state == 'hidden':
            return 0.0
        if self.reduce_motion:
            return 1.0
        if self.state == 'cancelled':
            return self.dock_origin * (1 - ease_in_out(elapsed / DURATIONS['cancelled']))
        # Abertura curta, arranque rápido e chegada macia (mesma curva do hover da barrinha).
        from .indicator import snap_ease

        opened = self.dock_origin + (1 - self.dock_origin) * snap_ease(elapsed / DOCK_OPEN_SECONDS)
        duration = self.done_hold if self.state == 'done' else DURATIONS.get(self.state)
        if duration is not None:
            opened *= 1 - ease_in_out((elapsed - (duration - 0.20)) / 0.20)
        return min(1.0, max(0.0, opened))

    def dock_rect(self, elapsed: float) -> QRectF:
        from .indicator import BAR_LENGTH, BAR_THICKNESS

        # A cápsula mantém o tamanho entre estados; só a abertura e as barras se movem.
        progress = self.dock_progress(elapsed)
        s = self.size_factor
        start_w, start_h = (
            (BAR_LENGTH, BAR_THICKNESS) if self.dock_side == 'bottom' else (BAR_THICKNESS, BAR_LENGTH)
        )
        c = self.dock_point
        vertical = self.dock_side != 'bottom'
        if self.style_name in MOTION_STYLES:
            dw, dh = DOCK_SIZES[self.style_name]
            if not vertical:
                dw, dh = dh, dw
            target_w = dw * s
            target_h = min(dh * s, max(BAR_LENGTH, c.y() + start_h / 2 - 3))
            if dw == dh:
                target_w = target_h
        elif self.style_name != 'ondas':
            diameter = min(224 * s, max(BAR_LENGTH, c.y() + start_h / 2 - 3))
            target_w = target_h = diameter
        else:
            target_w, target_h = (
                (64 * s, min(220 * s, max(BAR_LENGTH, c.y() + BAR_LENGTH / 2 - 3)))
                if vertical
                else (220 * s, 64 * s)
            )
        w = start_w + (target_w - start_w) * progress
        h = start_h + (target_h - start_h) * progress
        x = (
            c.x() - BAR_THICKNESS / 2
            if self.dock_side == 'left'
            else c.x() + BAR_THICKNESS / 2 - w
            if self.dock_side == 'right'
            else c.x() - w / 2
        )
        # A base permanece no mesmo ponto; o comprimento cresce somente para cima.
        y = c.y() + start_h / 2 - h
        return QRectF(x, y, w, h)

    def can_enter(self, state: str) -> bool:
        return state == self.state or state in TRANSITIONS[self.state]

    def set_state(self, state: str, message: str = '') -> None:
        if state not in STATES:
            raise ValueError('Estado desconhecido do orbe: ' + state)
        if state != self.state and state not in TRANSITIONS[self.state]:
            raise ValueError('Transição inválida do orbe: ' + self.state + ' -> ' + state)
        was = self.state
        self.activity_origin = self.motion_activity() if was != 'hidden' else 0.0
        self.dock_origin = self.dock_progress(self._elapsed()) if was != 'hidden' else 0.0
        if was == 'hidden' or state == 'hidden':
            self.shown = {
                'scale': 0.97 if self.style_name in MOTION_STYLES else 0.7,
                'alpha': 0.0,
                'box': 0.0,
                'ring': 0.0,
                'glow': 0.0,
            }
        self.origin = dict(self.shown)
        self.state = state
        self.message = message
        self.started = self.clock()
        self.last_tick = self.started
        self.frozen_elapsed = None
        self._layout_cache = None
        if state == 'hidden':
            self.timer.stop()
            if not self.embedded:
                self.hide()
            self.state_changed.emit(state)
            return
        if state == 'listening':
            self.stable = ''
            self.tentative = ''
            self.final_text = ''
            self.level = 0
            self.target_level = 0
            self.bands[:] = 0
        if state == 'done':
            self.done_hold = 1.6 if self.show_live_text and self.final_text else DURATIONS['done']
        if not self.embedded:
            if was == 'hidden':
                self.position_on_cursor_screen()
            self.show()
            self.timer.start()
        self._tick()
        self.state_changed.emit(self.state)

    def set_final(self, text: str) -> None:
        """Texto inserido, exibido no painel somente quando a opção de texto está ligada."""
        self.final_text = (text or '').strip()
        self._layout_cache = None
        self.update()

    def set_preview(self, stable: str, tentative: str) -> None:
        self.stable = stable
        self.tentative = tentative
        self.update()

    def set_level(self, level: float) -> None:
        self.target_level = min(1.0, max(0.0, level)) if math.isfinite(level) else 0.0

    def set_rms(self, rms: float) -> None:
        self.set_level(rms_level(rms))

    def set_level_source(self, source) -> None:
        """Função sem bloqueio que devolve o RMS atual; lida a cada quadro."""
        self.level_source = source

    def set_spectrum_source(self, source) -> None:
        """Função sem bloqueio que devolve os últimos ~64 ms de áudio a 16 kHz."""
        self.spectrum_source = source

    def set_show_live_text(self, enabled: bool) -> None:
        self.show_live_text = bool(enabled)
        if self.state == 'done':
            self.done_hold = 1.6 if self.show_live_text and self.final_text else DURATIONS['done']
        self.update()

    def _elapsed(self) -> float:
        return self.frozen_elapsed if self.frozen_elapsed is not None else self.clock() - self.started

    def freeze_frame(self, elapsed: float = 0.3, level: float = 0, phase: float = 0) -> None:
        """Renderização determinística para folha de aprovação e testes fora da tela."""
        self.timer.stop()
        self.frozen_elapsed = elapsed
        self.level = self.target_level = min(1, max(0, level))
        self.phase = phase
        self.bands = synthetic_bands(phase, self.level)
        self.rot = [phase * 70, -phase * 45, phase * 12]
        self.sweep = phase * 400
        if self.state == 'listening' and elapsed >= 0.22:
            self.origin = self._targets(elapsed)
        self.shown = self._values(elapsed)
        self.update()

    def _tick(self) -> None:
        if self.state == 'hidden':
            return
        now = self.clock()
        dt = min(0.1, max(0, now - self.last_tick))
        self.last_tick = now
        if self.level_source is not None and self.state == 'listening':
            try:
                self.set_rms(float(self.level_source()))
            except Exception:
                self.set_level(0)
        target = self.target_level if self.state == 'listening' else 0
        if self.style_name == 'fluxo':
            # Acompanhar o ataque de uma sílaba sem arrastar a anterior.
            tau = 0.038 if target > self.level else 0.158
        else:
            tau = 0.060 if target > self.level else 0.250
        self.level += (target - self.level) * (1 - math.exp(-dt / tau))
        fresh = None
        if self.state == 'listening' and self.spectrum_source is not None:
            try:
                audio = self.spectrum_source()
                if audio is not None:
                    fresh = spectrum_bands(audio)
            except Exception:
                fresh = None
        if fresh is None:
            fresh = synthetic_bands(self.phase, self.level if self.state == 'listening' else 0)
        rise = 1 - math.exp(-dt / 0.035)
        fall = 1 - math.exp(-dt / 0.16)
        self.bands += (fresh - self.bands) * np.where(fresh > self.bands, rise, fall).astype(np.float32)
        goal = {
            'listening': 0.25 + 1.6 * self.level,
            'processing': 2.2,
            'done': 1.0,
            'notice': 0.35,
            'cancelled': 0.4,
            'error': 0.3,
        }.get(self.state, 0.25)
        self.speed += (goal - self.speed) * (1 - math.exp(-dt / 0.25))
        self.phase += dt
        k = self.intensity
        self.rot[0] += dt * (35 + 140 * self.speed) * k
        self.rot[1] -= dt * (22 + 80 * self.speed) * k
        self.rot[2] += dt * (8 + 10 * self.speed) * k
        if self.state == 'processing':
            self.sweep += dt * 420
        self.particles = [(a + dt * s * (0.6 + self.speed), r, s, z) for a, r, s, z in self.particles]
        elapsed = self._elapsed()
        duration = self.done_hold if self.state == 'done' else DURATIONS.get(self.state)
        if duration is not None and elapsed >= duration:
            self.set_state('hidden')
            return
        self.shown = self._values(elapsed)
        if self.isVisible():
            self.update()
        if self.fps == 60 and len(self.frame_times) >= 30 and float(np.percentile(self.frame_times, 95)) >= 6:
            # Plano B: 30 quadros por segundo e menos barras.
            self.fps = 30
            self.detail = 0.6
            self.timer.setInterval(33)

    def _targets(self, elapsed: float) -> dict:
        if self.style_name in MOTION_STYLES:
            # A placa mantém escala e posição; a voz atua apenas na forma interna.
            alpha = 1.0
            if self.state == 'hidden':
                alpha = 0.0
            elif self.state == 'cancelled':
                alpha = self.origin['alpha'] * (1 - ease_in_out(elapsed / DURATIONS['cancelled']))
            elif self.state in DURATIONS:
                duration = self.done_hold if self.state == 'done' else DURATIONS[self.state]
                alpha = 1 - ease_in_out((elapsed - (duration - 0.167)) / 0.167)
            return {'scale': 1.0, 'alpha': alpha, 'box': alpha, 'ring': 0.0, 'glow': 0.0}
        L = self.level
        if self.state == 'listening':
            return {'scale': 1 + 0.12 * L, 'alpha': 1.0, 'box': 1.0, 'ring': 0.0, 'glow': 0.35 + 0.65 * L}
        if self.state == 'processing':
            pulse = 0.5 + 0.5 * math.sin(2 * math.pi * elapsed - math.pi / 2)
            return {
                'scale': 0.90 + 0.015 * pulse,
                'alpha': 1.0,
                'box': 1.0,
                'ring': 0.0,
                'glow': 0.35 + 0.35 * pulse,
            }
        if self.state == 'done':
            box = min(1, max(0, (self.done_hold - elapsed) / (0.25 if self.final_text else 0.08)))
            return {
                'scale': 1
                + 0.10 * math.sin(math.pi * min(1, elapsed / 0.18))
                - 0.25 * ease_in_out((elapsed - 0.18) / 0.24),
                'alpha': max(0, 1 - ease_in_out((elapsed - 0.16) / 0.26)),
                'box': box,
                'ring': 0.0,
                'glow': 1.0 - ease_in_out(elapsed / 0.42),
            }
        if self.state == 'notice':
            # Aviso que não é erro: texto copiado, HUD recolhido e painel legível por 3 s.
            out = max(0, min(1, (3.2 - elapsed) / 0.3))
            return {'scale': 0.78, 'alpha': out, 'box': out, 'ring': 0.0, 'glow': 0.25 * out}
        if self.state == 'cancelled':
            a = max(0, 1 - elapsed / 0.260)
            return {'scale': 0.55 + 0.45 * a, 'alpha': a * a, 'box': a, 'ring': 0.0, 'glow': 0.0}
        if self.state == 'error':
            out = max(0, min(1, (2.5 - elapsed) / 0.25))
            return {'scale': 0.96, 'alpha': out, 'box': out, 'ring': out, 'glow': 0.4 * out}
        return {'scale': 1.0, 'alpha': 1.0, 'box': 1.0, 'ring': 0.0, 'glow': 0.0}

    def _values(self, elapsed: float) -> dict:
        target = self._targets(elapsed)
        if self.style_name in MOTION_STYLES and self.reduce_motion:
            return target
        duration = {
            'listening': 0.220,
            'processing': 0.280,
            'done': 0.0,
            'notice': 0.260,
            'cancelled': 0.0,
            'error': 0.220,
        }.get(self.state, 0.2)
        if duration <= 0:
            return target
        k = ease_out(elapsed / duration)
        return {
            key: self.origin.get(key, value) + (value - self.origin.get(key, value)) * k
            for key, value in target.items()
        }

    def _animation(self, elapsed: float) -> tuple[float, float, float]:
        v = self._values(elapsed)
        return v['scale'], v['alpha'], v['box']

    def _has_text(self) -> bool:
        if self.state == 'done' and self.final_text:
            return self.show_live_text
        return (self.show_live_text and bool(self.stable or self.tentative)) or self.state in (
            'done',
            'notice',
            'error',
        )

    def _text_layout(self) -> tuple[QTextLayout, float, int]:
        cache_key = (self.state, self.stable, self.tentative, self.message, self.final_text)
        if self._layout_cache is not None and self._layout_cache[0] == cache_key:
            return self._layout_cache[1]
        if self.state == 'done':
            text = '✓ ' + (self.final_text or self.message or 'Inserido')
            stable_len = len(text)
        elif self.state == 'notice':
            text = self.message or 'Texto copiado: cole com Ctrl+V.'
            stable_len = len(text)
        elif self.state == 'error':
            text = self.message or 'Não foi possível inserir. Texto disponível para copiar.'
            stable_len = len(text)
        else:
            text = (self.stable + (' ' if self.stable and self.tentative else '') + self.tentative).strip()
            stable_len = len(self.stable)
        if len(text) > 420:
            cut = len(text) - 420
            text = '…' + text[cut:]
            stable_len = max(0, stable_len - cut + 1)
        metrics = QFontMetricsF(self.font)
        width = min(600, max(240, metrics.horizontalAdvance(text) + 44))
        while True:
            layout = QTextLayout(text, self.font)
            option = QTextOption()
            option.setWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
            if self.state == 'done' and not self.final_text:
                option.setAlignment(Qt.AlignmentFlag.AlignHCenter)
            layout.setTextOption(option)
            formats = []
            for start, length, color in [
                (0, stable_len, QColor(255, 255, 255)),
                (stable_len, len(text) - stable_len, QColor(255, 255, 255, 150)),
            ]:
                if length <= 0:
                    continue
                fmt = QTextLayout.FormatRange()
                fmt.start = start
                fmt.length = length
                fmt.format.setForeground(QColor(255, 255, 255, 150) if self.state == 'processing' else color)
                formats.append(fmt)
            layout.setFormats(formats)
            layout.beginLayout()
            height = 0
            lines = 0
            while True:
                line = layout.createLine()
                if not line.isValid():
                    break
                line.setLineWidth(width - 44)
                line.setPosition(QPointF(0, height))
                height += line.height() + 2
                lines += 1
            layout.endLayout()
            if lines <= 3:
                result = (layout, width, math.ceil(height))
                self._layout_cache = (cache_key, result)
                return result
            # Mostra só o fim: corta o começo e mantém as faixas de estável/provisório.
            original = text[1:] if text.startswith('…') else text
            split = original.find(' ')
            cut = split + 1 if split >= 0 else max(1, len(original) // 8)
            removed = cut + (1 if text.startswith('…') else 0)
            text = '…' + original[cut:]
            stable_len = max(0, stable_len - removed + 1)

    # Desenho ------------------------------------------------------------------------
    def paintEvent(self, event) -> None:
        if self.state == 'hidden':
            return
        started = time.perf_counter()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        try:
            self._paint(p)
        finally:
            p.end()
            self.frame_times.append((time.perf_counter() - started) * 1000)
            if len(self.frame_times) > 120:
                self.frame_times = self.frame_times[-120:]

    def processing_band(self, band, phase):
        """A onda de espera entra suavemente a partir das barras da última fala."""
        mix = ease_in_out(min(1, self._elapsed() / 0.28))
        return band * (1 - mix) + (0.16 + 0.14 * math.sin(phase)) * mix

    def motion_activity(self) -> float:
        """Mistura contínua entre voz e espera, sem reiniciar a fase da animação."""
        target = 1.0 if self.state == 'processing' else 0.0
        if self.reduce_motion:
            return target
        origin = getattr(self, 'activity_origin', 0.0)
        return origin + (target - origin) * ease_in_out(self._elapsed() / 0.28)

    def _paint(self, p: QPainter) -> None:
        if self.position == 'indicador':
            self._paint_docked(p)
            return
        self._paint_standard(p)

    def _paint_standard(self, p: QPainter, *, center=None, scale=None, alpha=None, draw_panel=True) -> None:
        """Modelos originais, reutilizados na barrinha sem deformar círculos."""
        if self.style_name in MOTION_STYLES:
            self._paint_motion_standard(p, center=center, scale=scale, alpha=alpha, draw_panel=draw_panel)
            return
        elapsed = self._elapsed()
        v = self.shown
        pal = self.colors()
        accent, light, strong = pal['accent'], pal['light'], pal['strong']
        s = v['scale'] * self.size_factor if scale is None else scale
        alpha = v['alpha'] if alpha is None else alpha
        L = self.level
        k = self.intensity
        shake = 5 * math.sin(elapsed * 48) * max(0, 1 - elapsed / 0.4) if self.state == 'error' else 0
        c = QPointF(WIDTH / 2 + shake, HUD_CY) if center is None else center
        p.setOpacity(alpha)
        # Halo externo que respira com a voz.
        if v['glow'] > 0.01:
            halo = QRadialGradient(c, 112 * s)
            halo.setColorAt(0.45, with_alpha(accent, int(min(110, 70 * v['glow'] * k))))
            halo.setColorAt(1, with_alpha(accent, 0))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(halo)
            p.drawEllipse(c, 112 * s, 112 * s)
        if self.style_name == 'ondas':
            self._paint_wave(p, c, s, accent, light, elapsed)
            if v['ring'] > 0.01:
                ring = QPen(with_alpha(accent, int(255 * v['ring'])))
                ring.setWidthF(2)
                p.setPen(ring)
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawRoundedRect(QRectF(c.x() - 134 * s, c.y() - 42 * s, 268 * s, 84 * s), 42 * s, 42 * s)
            if draw_panel and self._has_text() and v['box'] > 0.01:
                self._panel(p, v['box'], accent)
            return
        minimal = self.style_name == 'minimal'
        # Disco grafite: contraste em qualquer fundo.
        disc = QRadialGradient(c, 84 * s)
        disc.setColorAt(0, QColor(30, 30, 30, 238))
        disc.setColorAt(0.8, QColor(18, 18, 18, 232))
        disc.setColorAt(1, QColor(18, 18, 18, 0))
        p.setBrush(disc)
        p.drawEllipse(c, 84 * s, 84 * s)
        # Coroa de barras radiais espelhada: graves no topo e embaixo, agudos dos lados.
        count = int(64 * self.detail) // 2 * 2
        half = count // 2
        pen = QPen(accent)
        pen.setWidthF(2.6 * s)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        r0 = 60 * s
        for i in range(count):
            j = i if i < half else count - 1 - i
            b = float(self.bands[min(BANDS - 1, int(j * BANDS / half))])
            if self.state == 'processing':
                b = 0.18 + 0.16 * math.sin(math.radians(i * 360 / count * 3 - self.sweep))
            length = (2.5 + 30 * b * k) * s
            ang = math.radians(i * 360 / count - 90 + self.rot[2] * 0.5)
            col = QColor(light if b > 0.55 else accent)
            col.setAlpha(int(90 + 165 * min(1, b * 1.4)))
            pen.setColor(col)
            p.setPen(pen)
            dx, dy = math.cos(ang), math.sin(ang)
            p.drawLine(
                QPointF(c.x() + dx * r0, c.y() + dy * r0),
                QPointF(c.x() + dx * (r0 + length), c.y() + dy * (r0 + length)),
            )
        # Anel de marcação, como um mostrador.
        tick = QPen(QColor(255, 255, 255, 70))
        tick.setWidthF(1)
        p.setPen(tick)
        for i in range(0, 0 if minimal else 72, 1 if self.detail >= 1 else 2):
            ang = math.radians(i * 5 - self.rot[2])
            inner = 95 * s if i % 6 else 92 * s
            p.drawLine(
                QPointF(c.x() + math.cos(ang) * inner, c.y() + math.sin(ang) * inner),
                QPointF(c.x() + math.cos(ang) * 97 * s, c.y() + math.sin(ang) * 97 * s),
            )
        # Anéis segmentados girando em sentidos opostos.
        self._arcs(p, c, 52 * s, light, 2.2 * s, [(i * 36, 22) for i in range(10)], self.rot[0], 210)
        if not minimal:
            self._arcs(
                p,
                c,
                44 * s,
                QColor(255, 255, 255),
                1.3 * s,
                [(0, 70), (120, 70), (240, 70)],
                self.rot[1],
                150,
            )
            self._arcs(p, c, 70 * s, accent, 3.2 * s, [(0, 34), (180, 34)], -self.rot[0] * 0.6, 230)
            self._arcs(
                p, c, 76 * s, QColor(255, 255, 255), 1.0 * s, [(20, 110), (200, 110)], self.rot[1] * 0.4, 70
            )
        if self.state == 'processing':
            self._arcs(p, c, 52 * s, QColor(255, 255, 255), 3.4 * s, [(0, 48)], self.sweep, 255)
            self._arcs(p, c, 70 * s, light, 2.0 * s, [(0, 26)], -self.sweep * 0.7, 220)
        # Partículas em órbita; com voz alta ficam mais claras e rápidas.
        p.setPen(Qt.PenStyle.NoPen)
        for a, r, _, z in self.particles[: 0 if minimal else int(22 * self.detail)]:
            ang = math.radians(a)
            col = QColor(light)
            col.setAlpha(int(60 + 150 * min(1, 0.3 + L)))
            p.setBrush(col)
            p.drawEllipse(QPointF(c.x() + math.cos(ang) * r * s, c.y() + math.sin(ang) * r * s), z * s, z * s)
        # Centro tipo reator: branco quente no centro e triângulo girando.
        core = (19 + 9 * L) * s * (1 + 0.06 * math.sin(self.phase * 6))
        grad = QRadialGradient(c, core * 1.9)
        grad.setColorAt(0, QColor(255, 255, 255, 255))
        grad.setColorAt(0.32, with_alpha(light, 240))
        grad.setColorAt(0.62, with_alpha(accent, 150))
        grad.setColorAt(1, with_alpha(accent, 0))
        p.setBrush(grad)
        p.drawEllipse(c, core * 1.9, core * 1.9)
        # Bobinas do reator: seis segmentos girando em volta do centro, mais rápidos com a voz.
        self._arcs(
            p, c, core * 0.78, strong, 2.4 * s, [(k * 60, 38) for k in range(6)], -self.rot[0] * 0.9, 210
        )
        self._arcs(
            p,
            c,
            core * 1.18,
            QColor(255, 255, 255),
            1.0 * s,
            [(k * 90 + 20, 50) for k in range(4)],
            self.rot[1] * 1.4,
            120,
        )
        if self.state in ('done', 'notice'):
            flash = max(0, 1 - elapsed / 0.22) if self.state == 'done' else 0
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(255, 255, 255, int(150 * flash)))
            p.drawEllipse(c, 90 * s, 90 * s)
            mark = QPen(QColor(255, 255, 255))
            mark.setWidthF(3.2 * s)
            mark.setCapStyle(Qt.PenCapStyle.RoundCap)
            p.setPen(mark)
            path = QPainterPath(QPointF(c.x() - 9 * s, c.y() + 1 * s))
            path.lineTo(c.x() - 2 * s, c.y() + 8 * s)
            path.lineTo(c.x() + 11 * s, c.y() - 7 * s)
            p.drawPath(path)
        if v['ring'] > 0.01:
            ring = QPen(with_alpha(accent, int(255 * v['ring'])))
            ring.setWidthF(2)
            p.setPen(ring)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(c, 86 * s, 86 * s)
        if draw_panel and self._has_text() and v['box'] > 0.01:
            self._panel(p, v['box'], accent)

    def _paint_docked(self, p: QPainter) -> None:
        elapsed = self._elapsed()
        progress = self.dock_progress(elapsed)
        rect = self.dock_rect(elapsed)
        # Nasce da pílula de repouso da barrinha (translúcida, contorno na cor do app) e vira a cápsula do HUD.
        from .indicator import RESTING_FILL, RESTING_BORDER_ALPHA, paint_capsule

        accent = self.colors()['accent']
        background = self.ink(242)
        look = resolve_palette(self.palette_name, self.custom_color, self.visual)
        fill = QColor(
            *[round(a + (b - a) * progress) for a, b in zip(RESTING_FILL.getRgb(), background.getRgb())]
        )
        radius = min(rect.width(), rect.height()) / 2
        p.setOpacity(1)
        paint_capsule(
            p,
            rect,
            self.style_name,
            look,
            vertical=self.dock_side != 'bottom',
            glyph=0,
            border=RESTING_BORDER_ALPHA / 110 * max(0.0, 1 - progress / 0.5),
            fill=fill,
        )
        if self.style_name == 'fluxo':
            self._acabamento_fluxo(p, rect, progress)
        p.save()
        p.setOpacity(ease_out(max(0.0, (progress - 0.18) / 0.82)))
        clip = QPainterPath()
        clip.addRoundedRect(rect, radius, radius)
        p.setClipPath(clip)
        if self.style_name in MOTION_STYLES:
            self._paint_motion_content(p, rect)
            p.restore()
            if self._has_text() and self.shown['box'] > 0.01:
                self._panel(p, self.shown['box'], accent)
            return
        if self.style_name != 'ondas':
            self._paint_standard(
                p,
                center=rect.center(),
                scale=min(rect.width(), rect.height()) / 224,
                alpha=progress,
                draw_panel=False,
            )
            p.restore()
            if self._has_text() and self.shown['box'] > 0.01:
                self._panel(p, self.shown['box'], accent)
            return
        center = rect.center()
        vertical = self.dock_side != 'bottom'
        cross = rect.width() if vertical else rect.height()
        pad = cross * 0.38
        if self.state in ('done', 'notice'):
            pen = QPen(self.paper_tone())
            pen.setWidthF(2)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            p.setPen(pen)
            path = QPainterPath(QPointF(center.x() - 7, center.y()))
            path.lineTo(center.x() - 2, center.y() + 5)
            path.lineTo(center.x() + 8, center.y() - 6)
            p.drawPath(path)
        elif self.state == 'error':
            p.setPen(QPen(accent, 2))
            p.drawLine(QPointF(center.x(), center.y() - 6), QPointF(center.x(), center.y() + 2))
            p.drawPoint(QPointF(center.x(), center.y() + 7))
        else:
            n = max(10, int(22 * self.detail))
            span = max(0, (rect.height() if vertical else rect.width()) - 2 * pad)
            gap = span / max(1, n - 1)
            pen = QPen(accent)
            pen.setWidthF(2)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            p.setPen(pen)
            for i in range(n):
                band = float(self.bands[min(BANDS - 1, int(i * (BANDS - 1) / max(1, n - 1)))])
                if self.state == 'processing':
                    band = self.processing_band(band, i * 0.65 - self.phase * 5)
                length = min(cross * 0.64, 3 + cross * 0.62 * band * self.intensity)
                if vertical:
                    y = rect.top() + pad + i * gap
                    p.drawLine(QPointF(center.x() - length / 2, y), QPointF(center.x() + length / 2, y))
                else:
                    x = rect.left() + pad + i * gap
                    p.drawLine(QPointF(x, center.y() - length / 2), QPointF(x, center.y() + length / 2))
        p.restore()
        if self._has_text() and self.shown['box'] > 0.01:
            self._panel(p, self.shown['box'], accent)

    def _acabamento_fluxo(self, p, rect, abertura=1.0):
        """Luz interna contida na cápsula, com a mesma origem nos dois eixos."""
        raio = min(rect.width(), rect.height()) * 0.5
        if raio < 2 or abertura <= 0:
            return
        p.save()
        try:
            p.setOpacity(p.opacity() * abertura)
            borda = rect.adjusted(0.55, 0.55, -0.55, -0.55)
            forma = QPainterPath()
            forma.addRoundedRect(borda, raio - 0.55, raio - 0.55)
            luz = QLinearGradient(rect.topLeft(), rect.bottomRight())
            luz.setColorAt(0, QColor(255, 255, 255, 24))
            luz.setColorAt(0.46, QColor(255, 255, 255, 3))
            luz.setColorAt(1, QColor(0, 0, 0, 68))
            p.fillPath(forma, luz)
            atividade = self.motion_activity()
            energia = (0.16 if self.reduce_motion else self.level) * (1 - atividade) + 0.23 * atividade
            cor = QColor(self.colors()['accent'])
            reflexo = QRadialGradient(rect.center(), raio * 1.38)
            cor.setAlpha(round(36 * energia))
            reflexo.setColorAt(0, cor)
            cor.setAlpha(0)
            reflexo.setColorAt(1, cor)
            p.fillPath(forma, reflexo)
            aro = QLinearGradient(rect.topLeft(), rect.bottomRight())
            aro.setColorAt(0, QColor(255, 255, 255, 74))
            aro.setColorAt(0.45, QColor(255, 255, 255, 22))
            cor.setAlpha(round(30 + 60 * energia))
            aro.setColorAt(1, cor)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(aro, 1.0))
            p.drawPath(forma)
        finally:
            p.restore()

    def _paint_motion_standard(self, p, *, center=None, scale=None, alpha=None, draw_panel=True) -> None:
        """Placa compacta, sem halo; os seis modelos partilham o mesmo acabamento."""
        c = QPointF(WIDTH / 2, HUD_CY) if center is None else center
        s = self.shown['scale'] * self.size_factor if scale is None else scale
        w, h = STAGE_SIZES[self.style_name]
        w *= s
        h *= s
        rect = QRectF(c.x() - w / 2, c.y() - h / 2, w, h)
        radius = min(w, h) / 2 if self.style_name in ('perola', 'foco', 'fluxo') else min(24 * s, h / 2)
        p.save()
        p.setOpacity(self.shown['alpha'] if alpha is None else alpha)
        p.setPen(QPen(self.paper_tone(24), 1))
        p.setBrush(self.ink(242))
        p.drawRoundedRect(rect, radius, radius)
        if self.style_name == 'fluxo':
            self._acabamento_fluxo(p, rect)
        clip = QPainterPath()
        clip.addRoundedRect(rect, radius, radius)
        p.setClipPath(clip)
        self._paint_motion_content(p, rect)
        p.restore()
        if draw_panel and self._has_text() and self.shown['box'] > 0.01:
            self._panel(p, self.shown['box'], self.colors()['accent'])

    def _paint_motion_content(self, p: QPainter, rect: QRectF) -> None:
        inset = min(rect.width(), rect.height()) * (0.145 if self.style_name == 'fluxo' else 0.18)
        content = rect.adjusted(inset, inset, -inset, -inset)
        if min(content.width(), content.height()) < 2:
            return
        terminal = self.state in ('done', 'notice', 'error')
        mix = ease_in_out(self._elapsed() / 0.18) if terminal else 0.0
        if self.reduce_motion and terminal:
            mix = 1.0
        p.save()
        try:
            inherited = p.opacity()
            p.setOpacity(inherited * (1 - mix))
            paint_motion_style(
                p,
                style=self.style_name,
                rect=content,
                palette=self.colors(),
                level=min(self.level, 0.22) if self.reduce_motion else self.level,
                bands=np.zeros(BANDS, np.float32) if self.reduce_motion else self.bands,
                phase=0.0 if self.reduce_motion else self.phase,
                activity=self.motion_activity(),
                intensity=self.intensity,
                reduced=self.reduce_motion,
            )
            if terminal and mix > 0:
                p.setOpacity(inherited * mix)
                c = content.center()
                unit = min(1.25, max(0.55, min(content.width(), content.height()) / 38))
                color = self.colors()['accent'] if self.state == 'error' else self.paper_tone()
                pen = QPen(color, 2.2 * unit)
                pen.setCapStyle(Qt.PenCapStyle.RoundCap)
                pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
                p.setPen(pen)
                p.setBrush(Qt.BrushStyle.NoBrush)
                if self.state == 'error':
                    p.drawLine(QPointF(c.x(), c.y() - 7 * unit), QPointF(c.x(), c.y() + 2 * unit))
                    p.drawPoint(QPointF(c.x(), c.y() + 7 * unit))
                else:
                    mark = QPainterPath(QPointF(c.x() - 8 * unit, c.y()))
                    mark.lineTo(c.x() - 2 * unit, c.y() + 6 * unit)
                    mark.lineTo(c.x() + 9 * unit, c.y() - 6 * unit)
                    p.drawPath(mark)
        finally:
            p.restore()

    def _paint_wave(self, p, c, s, accent, light, elapsed) -> None:
        """Estilo Ondas: cápsula com barras verticais espelhadas a partir do centro."""
        w, h = 268 * s, 84 * s
        rect = QRectF(c.x() - w / 2, c.y() - h / 2, w, h)
        k = self.intensity
        p.setPen(QPen(with_alpha(accent, 90), 1.2))
        p.setBrush(QColor(18, 18, 18, 238))
        p.drawRoundedRect(rect, h / 2, h / 2)
        n = max(12, int(30 * self.detail))
        gap = (w - 56 * s) / n
        pen = QPen(accent)
        pen.setWidthF(max(2.0, gap * 0.55))
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        for i in range(n):
            far = abs(i - (n - 1) / 2) / ((n - 1) / 2)
            b = float(self.bands[min(BANDS - 1, int(far * (BANDS - 1)))]) * (1 - 0.35 * far)
            if self.state == 'processing':
                b = self.processing_band(b, i * 0.55 - self.sweep * 0.035)
            if self.state in ('done', 'notice', 'cancelled'):
                b *= 0.4
            height = min(h - 18 * s, (4 + 50 * b * k) * s)
            x = rect.x() + 28 * s + gap * (i + 0.5)
            col = QColor(light if b > 0.5 else accent)
            col.setAlpha(int(110 + 145 * min(1, b * 1.5)))
            pen.setColor(col)
            p.setPen(pen)
            p.drawLine(QPointF(x, c.y() - height / 2), QPointF(x, c.y() + height / 2))
        # Ponto de "ao vivo" à esquerda, pulsando com a voz.
        dot = (4 + 3 * self.level * k) * s
        glow = QRadialGradient(QPointF(rect.x() + 16 * s, c.y()), dot * 3)
        glow.setColorAt(0, QColor(255, 255, 255, 240))
        glow.setColorAt(0.4, with_alpha(light, 200))
        glow.setColorAt(1, with_alpha(accent, 0))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(glow)
        p.drawEllipse(QPointF(rect.x() + 16 * s, c.y()), dot * 3, dot * 3)
        if self.state in ('done', 'notice'):
            flash = max(0, 1 - elapsed / 0.22) if self.state == 'done' else 0
            p.setBrush(QColor(255, 255, 255, int(140 * flash)))
            p.drawRoundedRect(rect, h / 2, h / 2)
            mark = QPen(QColor(255, 255, 255))
            mark.setWidthF(3.4 * s)
            mark.setCapStyle(Qt.PenCapStyle.RoundCap)
            p.setPen(mark)
            path = QPainterPath(QPointF(c.x() - 11 * s, c.y() + 1 * s))
            path.lineTo(c.x() - 3 * s, c.y() + 9 * s)
            path.lineTo(c.x() + 13 * s, c.y() - 8 * s)
            p.drawPath(path)

    def _arcs(self, p, c, radius, color, width, spans, rotation, alpha) -> None:
        pen = QPen(with_alpha(color, alpha))
        pen.setWidthF(width)
        pen.setCapStyle(Qt.PenCapStyle.FlatCap)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        rect = QRectF(c.x() - radius, c.y() - radius, 2 * radius, 2 * radius)
        for start, span in spans:
            p.drawArc(rect, int(-(start + rotation) * 16) % 5760, int(-span * 16))

    def _panel(self, p, box_alpha, accent) -> None:
        # Painel opaco: o texto de trás nunca aparece por baixo do que está sendo falado.
        layout, width, height = self._text_layout()
        rect = QRectF((WIDTH - width) / 2, PANEL_TOP + (1 - box_alpha) * 8, width, height + 26)
        if self.position == 'indicador':
            capsule = self.dock_rect(self._elapsed())
            x = (
                8
                if self.dock_side == 'left'
                else WIDTH - width - 8
                if self.dock_side == 'right'
                else (WIDTH - width) / 2
            )
            below = capsule.bottom() + 12
            top = below if below + height + 26 <= HEIGHT else max(0, capsule.top() - height - 38)
            rect = QRectF(x, top, width, height + 26)
        p.setOpacity(
            box_alpha * self.shown['alpha'] if self.state == 'done' and not self.final_text else box_alpha
        )
        border = QPen(QColor(255, 255, 255, 30))
        border.setWidthF(1)
        p.setPen(border)
        p.setBrush(self.ink(250))
        p.drawRoundedRect(rect, 12, 12)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(accent)
        p.drawRoundedRect(QRectF(rect.x() + 8, rect.y() + 10, 3, rect.height() - 20), 1.5, 1.5)
        layout.draw(p, QPointF(rect.x() + 24, rect.y() + 13))


def with_alpha(color: QColor, alpha: int) -> QColor:
    out = QColor(color)
    out.setAlpha(max(0, min(255, int(alpha))))
    return out
