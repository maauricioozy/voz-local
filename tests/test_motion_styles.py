"""Regressões visuais dos seis modelos: Qt real, sem áudio, rede ou foco nativo.

Execute isoladamente com::

    python -m unittest discover -s tests -p test_motion_styles.py -v

Os testes comparam pixels produzidos pelo mesmo QPainter usado no aplicativo.
Não impõem orçamento de tempo à máquina: o benchmark fica na ferramenta de prévia.
"""

from __future__ import annotations

import dataclasses
import hashlib
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import numpy as np
from PySide6.QtCore import QPointF, QRect, Qt
from PySide6.QtGui import QGuiApplication, QImage, QPainter
from PySide6.QtWidgets import QApplication

from voz_local.core import Settings
from voz_local.hud_catalog import MOTION_STYLES
from voz_local.indicator import BAR_LENGTH, BAR_THICKNESS, DOCK_INSET
from voz_local.overlay import HEIGHT, WIDTH, VoiceOverlay


class MotionSettingsTests(unittest.TestCase):
    def test_each_new_model_survives_save_load_with_all_preferences(self):
        original = Settings(
            modelo='manual',
            model_path='modelo-local',
            device='cpu',
            compute_type='int8',
            microphone='Microfone de teste',
            hotkey='ctrl+shift+f8',
            paste_last_hotkey='alt+shift+v',
            recording_mode='toggle',
            show_live_text=False,
            whisper_boost=False,
            orb_palette='custom',
            hud_color='#8061C7',
            hud_size='grande',
            hud_intensity='sutil',
            hud_position='indicador',
            indicator_side='left',
            indicator_position=0.73,
            vocabulary=['Otávio', 'PixelDoc'],
            replacements={'Vozlocal': 'Voz Local'},
            snippets={'assinatura': 'Ana Martinelli\nAteliê Kiwi'},
            history_enabled=True,
            history_days=19,
            metrics_enabled=False,
        )
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for style in MOTION_STYLES:
                with self.subTest(style=style):
                    selected = dataclasses.replace(original, hud_style=style)
                    selected.save(root)
                    restored = Settings.load(root)
                    self.assertEqual(dataclasses.asdict(restored), dataclasses.asdict(selected))


class MotionPaintingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.now = [10.0]
        self.overlay = VoiceOverlay(clock=lambda: self.now[0], show_live_text=False)
        self.overlay.embedded = True
        self.overlay.reduce_motion = False

    def tearDown(self):
        self.overlay.timer.stop()
        self.overlay.close()

    def prepare(self, style, mode='horizontal', *, size='medio', reduced=False):
        overlay = self.overlay
        overlay.set_state('hidden')
        overlay.reduce_motion = reduced
        overlay.configure(
            style=style,
            size=size,
            palette='jade',
            intensity='normal',
            position='baixo' if mode == 'horizontal' else 'indicador',
        )
        overlay.set_dock('bottom' if mode == 'bottom' else 'left')
        overlay.dock_point = QPointF(WIDTH / 2, 230)
        overlay.set_state('listening')

    def frame(self, elapsed=0.65, level=0.6, phase=1.4, *, bands=None):
        self.overlay.freeze_frame(elapsed, level, phase)
        # freeze_frame gera bandas sintéticas; fixtures fixas precisam substituí-las.
        if bands is not None:
            self.overlay.bands = np.array(bands, dtype=np.float32, copy=True)
        image = QImage(WIDTH, HEIGHT, QImage.Format.Format_RGBA8888)
        image.fill(0)
        painter = QPainter(image)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        try:
            self.overlay._paint(painter)
        finally:
            painter.end()
        return image

    @staticmethod
    def pixels(image):
        return (
            np.frombuffer(image.constBits(), dtype=np.uint8)
            .reshape(image.height(), image.bytesPerLine() // 4, 4)[:, : image.width()]
            .copy()
        )

    @staticmethod
    def signature(image):
        return hashlib.sha256(bytes(image.constBits())).hexdigest()

    @classmethod
    def visual_change(cls, first, second):
        """Diferença absoluta RGBA normalizada pela energia do desenho visível."""
        a = cls.pixels(first).astype(np.float64)
        b = cls.pixels(second).astype(np.float64)
        # RGB de pixels transparentes não afeta o que aparece na tela.
        a[..., :3] *= a[..., 3:4] / 255
        b[..., :3] *= b[..., 3:4] / 255
        return float(np.abs(a - b).sum() / max(1, np.maximum(a, b).sum()))

    def test_six_distinct_real_drawings_in_horizontal_and_both_dock_axes(self):
        for mode in ('horizontal', 'vertical', 'bottom'):
            signatures = []
            for style in MOTION_STYLES:
                with self.subTest(mode=mode, style=style):
                    self.prepare(style, mode)
                    image = self.frame()
                    rgba = self.pixels(image)
                    self.assertGreater(int((rgba[..., 3] > 100).sum()), 100)
                    red, green, blue, alpha = (rgba[..., i].astype(int) for i in range(4))
                    jade = (green > red + 20) & (green > blue) & (alpha > 40)
                    self.assertGreater(int(jade.sum()), 5, 'A cor selecionada deve chegar ao desenho.')
                    signatures.append(self.signature(image))
            self.assertEqual(len(set(signatures)), len(MOTION_STYLES), mode)

    def test_palette_selection_changes_each_rendered_model(self):
        for mode in ('horizontal', 'vertical'):
            for style in MOTION_STYLES:
                with self.subTest(mode=mode, style=style):
                    self.prepare(style, mode)
                    jade = self.frame()
                    self.overlay.configure(palette='ciano')
                    cyan = self.frame()
                    self.overlay.configure(palette='custom', color='#9970FF')
                    custom = self.frame()
                    self.assertEqual(len({self.signature(x) for x in (jade, cyan, custom)}), 3)

    def test_normal_success_cancel_error_and_notice_paths_draw_without_exceptions(self):
        paths = (
            ('listening', 'processing', 'done', 'hidden'),
            ('listening', 'cancelled', 'hidden'),
            ('listening', 'processing', 'cancelled', 'hidden'),
            ('listening', 'error', 'hidden'),
            ('listening', 'processing', 'error', 'hidden'),
            ('listening', 'processing', 'notice', 'hidden'),
        )
        for style in MOTION_STYLES:
            for mode in ('horizontal', 'vertical', 'bottom'):
                for path in paths:
                    with self.subTest(style=style, mode=mode, path=path):
                        self.prepare(style, mode)
                        for state in path:
                            if state == 'done':
                                self.overlay.set_final('Texto de demonstração.')
                            self.overlay.set_state(state)
                            for elapsed in (0, 0.08, 0.18):
                                self.assertFalse(self.frame(elapsed, 0.4, 1.5).isNull())
                # Os avisos também podem nascer quando não há gravação ativa.
                for state in ('notice', 'error'):
                    self.overlay.set_state('hidden')
                    self.overlay.set_state(state, 'Mensagem de teste')
                    self.assertFalse(self.frame(0.3, 0, 2).isNull())

    def test_reduced_motion_is_identical_at_different_phases_and_fixed_level(self):
        for style in MOTION_STYLES:
            for mode in ('horizontal', 'vertical', 'bottom'):
                for state in ('listening', 'processing'):
                    with self.subTest(style=style, mode=mode, state=state):
                        self.prepare(style, mode, reduced=True)
                        self.frame(0.6, 0.57, 0.2)
                        if state == 'processing':
                            self.overlay.set_state('processing')
                        first = self.frame(0.7, 0.57, 0.25)
                        second = self.frame(1.4, 0.57, 3.7)
                        self.assertEqual(self.signature(first), self.signature(second))

    def test_processing_starts_at_exact_last_listening_image(self):
        fixed_bands = np.linspace(0.13, 0.69, 32, dtype=np.float32)
        for style in MOTION_STYLES:
            for mode in ('horizontal', 'vertical', 'bottom'):
                with self.subTest(style=style, mode=mode):
                    self.prepare(style, mode)
                    before = self.frame(0.8, 0.53, 2.1, bands=fixed_bands)
                    self.overlay.set_state('processing')
                    after = self.frame(0, 0.53, 2.1, bands=fixed_bands)
                    self.assertEqual(self.signature(before), self.signature(after))

    def test_silence_is_quiet_and_processing_moves_gradually(self):
        zeros = np.zeros(32, dtype=np.float32)
        for style in MOTION_STYLES:
            for mode in ('horizontal', 'vertical'):
                with self.subTest(style=style, mode=mode):
                    self.prepare(style, mode)
                    quiet = self.frame(0.8, 0, 1.0, bands=zeros)
                    quiet_later = self.frame(1.4, 0, 1.6, bands=zeros)
                    self.assertLess(
                        self.visual_change(quiet, quiet_later),
                        0.035,
                        'Silêncio não deve provocar movimento chamativo.',
                    )
                    self.overlay.set_state('processing')
                    first = self.frame(0.8, 0, 2.0, bands=zeros)
                    next_frame = self.frame(0.8 + 1 / 60, 0, 2.0 + 1 / 60, bands=zeros)
                    later = self.frame(1.5, 0, 2.7, bands=zeros)
                    self.assertNotEqual(
                        self.signature(first),
                        self.signature(later),
                        'O processamento precisa continuar indicando atividade.',
                    )
                    self.assertLess(
                        self.visual_change(first, next_frame),
                        0.025,
                        'Um quadro não deve provocar um salto visual.',
                    )

    def test_dock_grows_from_fixed_base_and_stays_on_negative_coordinate_monitor(self):
        area = QRect(-1920, -1080, 1920, 1080)
        screen = Mock()
        screen.availableGeometry.return_value = area
        anchors = (
            ('left', QPointF(area.left() + DOCK_INSET, area.top() + 22)),
            ('left', QPointF(area.left() + DOCK_INSET, area.center().y())),
            ('right', QPointF(area.right() - DOCK_INSET + 1, area.top() + 22)),
            ('right', QPointF(area.right() - DOCK_INSET + 1, area.center().y())),
            ('bottom', QPointF(area.center().x(), area.bottom() - DOCK_INSET + 1)),
        )
        with patch.object(QGuiApplication, 'screenAt', return_value=screen):
            for style in MOTION_STYLES:
                for size in ('pequeno', 'medio', 'grande'):
                    for side, anchor in anchors:
                        with self.subTest(style=style, size=size, side=side, anchor=anchor):
                            self.prepare(style, 'vertical', size=size)
                            self.overlay.set_dock(side, anchor)
                            self.overlay.position_at_dock()
                            start = self.overlay.dock_rect(0).translated(self.overlay.pos())
                            expected = (
                                (BAR_LENGTH, BAR_THICKNESS)
                                if side == 'bottom'
                                else (BAR_THICKNESS, BAR_LENGTH)
                            )
                            self.assertAlmostEqual(start.width(), expected[0])
                            self.assertAlmostEqual(start.height(), expected[1])
                            previous = start
                            for elapsed in (0.05, 0.10, 0.20, 0.30, 0.5):
                                rect = self.overlay.dock_rect(elapsed).translated(self.overlay.pos())
                                self.assertAlmostEqual(rect.bottom(), start.bottom())
                                if side == 'left':
                                    self.assertAlmostEqual(rect.left(), start.left())
                                elif side == 'right':
                                    self.assertAlmostEqual(rect.right(), start.right())
                                else:
                                    self.assertAlmostEqual(rect.center().x(), start.center().x())
                                self.assertGreaterEqual(rect.width() + 1e-6, previous.width())
                                self.assertGreaterEqual(rect.height() + 1e-6, previous.height())
                                self.assertGreaterEqual(rect.left(), area.left())
                                self.assertGreaterEqual(rect.top(), area.top())
                                self.assertLessEqual(rect.right(), area.right() + 1)
                                self.assertLessEqual(rect.bottom(), area.bottom() + 1)
                                previous = rect
                            self.assertFalse(self.frame(0.5, 0.6, 1.0).isNull())

    def test_new_models_preserve_transparent_nonactivating_native_window_flags(self):
        for style in MOTION_STYLES:
            with self.subTest(style=style):
                self.prepare(style)
                self.frame()
                flags = self.overlay.windowFlags()
                for flag in (
                    Qt.WindowType.Tool,
                    Qt.WindowType.FramelessWindowHint,
                    Qt.WindowType.WindowStaysOnTopHint,
                    Qt.WindowType.WindowDoesNotAcceptFocus,
                    Qt.WindowType.WindowTransparentForInput,
                ):
                    self.assertEqual(flags & flag, flag)
                for attribute in (
                    Qt.WidgetAttribute.WA_ShowWithoutActivating,
                    Qt.WidgetAttribute.WA_TranslucentBackground,
                    Qt.WidgetAttribute.WA_TransparentForMouseEvents,
                ):
                    self.assertTrue(self.overlay.testAttribute(attribute))
                self.assertEqual(self.overlay.focusPolicy(), Qt.FocusPolicy.NoFocus)


if __name__ == '__main__':
    unittest.main()
