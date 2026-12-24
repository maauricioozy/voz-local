"""Modelo Fluxo e a barrinha que abre em cápsula: movimento, voz e encaixe na borda."""

import os

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import unittest
from unittest.mock import patch
from PySide6.QtCore import QPointF, QRectF
from PySide6.QtGui import QImage, QPainter
from PySide6.QtWidgets import QApplication
from voz_local import indicator
from voz_local.indicator import EdgeIndicator, snap_ease, HOVER_SECONDS
from voz_local.motion_styles import paint_motion_style, _ripple
from voz_local.overlay import VoiceOverlay, PALETTES, STYLES, MOTION_STYLES


def draw(level, phase, activity=0.0, w=31, h=73):
    img = QImage(60, 100, QImage.Format.Format_ARGB32)
    img.fill(0)
    p = QPainter(img)
    paint_motion_style(
        p,
        style='fluxo',
        rect=QRectF(30 - w / 2, 50 - h / 2, w, h),
        palette=PALETTES['ciano'],
        level=level,
        bands=None,
        phase=phase,
        activity=activity,
    )
    p.end()
    return img


def lit(img):
    """Soma de alfa dos pixels pintados: cresce com área e brilho."""
    return sum(img.pixelColor(x, y).alpha() for y in range(img.height()) for x in range(img.width()))


class FluxoTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_esta_no_catalogo_como_modelo_de_movimento(self):
        self.assertIn('fluxo', STYLES)
        self.assertIn('fluxo', MOTION_STYLES)

    def test_silencio_ondula_com_o_tempo(self):
        self.assertNotEqual(draw(0, 1.0), draw(0, 1.4))

    def test_voz_cresce_e_acende(self):
        quieto, medio, alto = lit(draw(0, 1.0)), lit(draw(0.4, 1.0)), lit(draw(0.9, 1.0))
        self.assertLess(quieto, medio)
        self.assertLess(medio, alto)

    def test_processando_e_mais_discreto_que_a_voz(self):
        self.assertLess(lit(draw(0, 1.0, activity=1)), lit(draw(0.9, 1.0)))

    def test_ondulacao_volta_ao_inicio_a_cada_segundo(self):
        self.assertAlmostEqual(_ripple(0), _ripple(1))
        self.assertAlmostEqual(_ripple(0.4), 1.5)

    def test_capsula_curta_na_barrinha(self):
        o = VoiceOverlay(clock=lambda: 10.0, show_live_text=False)
        self.addCleanup(o.close)
        o.embedded = True
        o.configure(position='indicador', size='pequeno', style='fluxo')
        o.dock_side = 'left'
        o.dock_point = QPointF(10, 250)
        o.set_state('listening')
        r = o.dock_rect(0.5)
        o.timer.stop()
        self.assertAlmostEqual(r.width(), 30.8, delta=1)
        self.assertAlmostEqual(r.height(), 72.8, delta=1)


class BarraHoverTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_curva_rapida_e_macia(self):
        values = [snap_ease(x / 20) for x in range(21)]
        self.assertEqual(values[0], 0.0)
        self.assertEqual(values[-1], 1.0)
        self.assertEqual(values, sorted(values))
        self.assertGreater(snap_ease(0.25), 0.6)

    def test_hover_abre_e_fecha_no_tempo_certo(self):
        bar = EdgeIndicator('left', 0.5)
        self.addCleanup(bar.close)
        now = [100.0]
        with patch.object(indicator.time, 'perf_counter', side_effect=lambda: now[0]):
            bar._set_hovering(True)
            now[0] += HOVER_SECONDS / 2
            bar._tick()
            meio = bar.hover
            now[0] += HOVER_SECONDS
            bar._tick()
            self.assertGreater(meio, 0.5)
            self.assertEqual(bar.hover, 1.0)
            self.assertFalse(bar.timer.isActive())
            bar._set_hovering(False)
            now[0] += HOVER_SECONDS * 1.1
            bar._tick()
            self.assertEqual(bar.hover, 0.0)
            self.assertFalse(bar.timer.isActive())

    def test_gravando_com_a_barrinha_a_vista_fica_aberta(self):
        bar = EdgeIndicator('right', 0.5)
        self.addCleanup(bar.close)
        self.addCleanup(bar.timer.stop)
        bar.set_state('recording')
        r = bar.bar_rect()
        self.assertEqual((r.width(), r.height()), (30.0, 50.0))


if __name__ == '__main__':
    unittest.main()
