"""Barrinha que se transforma no HUD, com relógio, WAV e entrada nativa simulados."""

import os

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import unittest
import json
from pathlib import Path
from unittest.mock import Mock, patch
from PySide6.QtCore import QPointF, QRect
from PySide6.QtGui import QImage, QPainter, QGuiApplication
from PySide6.QtWidgets import QApplication
from voz_local.core import Settings
from voz_local.indicator import EdgeIndicator, BAR_LENGTH, BAR_THICKNESS, DOCK_INSET
from voz_local.overlay import VoiceOverlay, WIDTH, HEIGHT, STYLES
from test_janela import JanelaBase


class DockGeometryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.now = [10.0]
        self.o = VoiceOverlay(clock=lambda: self.now[0], show_live_text=False)
        self.o.embedded = True
        self.o.reduce_motion = False
        self.o.configure(position='indicador', size='pequeno', style='ondas')

    def tearDown(self):
        self.o.timer.stop()
        self.o.close()

    def frame(self, elapsed):
        self.o.freeze_frame(elapsed, 0.4, 1)
        img = QImage(WIDTH, HEIGHT, QImage.Format.Format_ARGB32)
        img.fill(0)
        painter = QPainter(img)
        self.o._paint(painter)
        painter.end()
        return img

    def test_start_matches_compact_idle_bar_and_grows_upward(self):
        self.o.set_state('listening')
        start = self.o.dock_rect(0)
        self.assertAlmostEqual(start.width(), BAR_THICKNESS)
        self.assertAlmostEqual(start.height(), BAR_LENGTH)
        self.frame(0.30)
        opened = self.o.dock_rect(0.30)
        self.assertAlmostEqual(start.left(), opened.left())
        self.assertAlmostEqual(start.bottom(), opened.bottom())
        self.assertAlmostEqual(opened.width(), 44.8)
        self.assertAlmostEqual(opened.height(), 154)
        self.assertLess(opened.top(), start.top())
        heights = [self.o.dock_rect(i / 100).height() for i in range(31)]
        self.assertEqual(heights, sorted(heights))

    def test_first_frame_is_the_resting_pill(self):
        # O HUD nasce da pílula de repouso da barrinha: escura translúcida, contorno na cor do app.
        self.o.configure(palette='jade')
        self.o.set_state('listening')
        img = self.frame(0)
        rect = self.o.dock_rect(0)
        fill = img.pixelColor(round(rect.center().x()), round(rect.center().y()))
        self.assertLess(fill.red() + fill.green() + fill.blue(), 40)
        self.assertTrue(100 <= fill.alpha() <= 160)
        edge = [
            1
            for y in range(int(rect.top()), int(rect.bottom()))
            for x in range(int(rect.left()), int(rect.right()))
            if img.pixelColor(x, y).green() > 150
            and img.pixelColor(x, y).red() < 130
            and img.pixelColor(x, y).alpha() > 90
        ]
        self.assertTrue(edge)

    def test_vertical_waveform_fills_height_instead_of_horizontal_row(self):
        self.o.configure(palette='jade')
        self.o.set_state('listening')
        img = self.frame(0.4)
        rect = self.o.dock_rect(0.4)
        pixels = []
        for y in range(int(rect.top()), int(rect.bottom())):
            for x in range(int(rect.left()), int(rect.right())):
                col = img.pixelColor(x, y)
                if col.green() > 100 and col.green() > col.red() * 1.4 and col.alpha() > 180:
                    pixels.append((x, y))
        self.assertTrue(pixels)
        self.assertGreater(max(y for x, y in pixels) - min(y for x, y in pixels), 100)
        self.assertLess(max(x for x, y in pixels) - min(x for x, y in pixels), 35)

    def test_near_top_preserves_anchor_and_stays_inside_screen(self):
        area = QRect(-1920, 0, 1920, 1080)
        screen = Mock()
        screen.availableGeometry.return_value = area
        anchor = QPointF(-1915, 54)
        with patch.object(QGuiApplication, 'screenAt', return_value=screen):
            self.o.set_dock('left', anchor)
            self.o.position_at_dock()
            self.o.set_state('listening')
            start = self.o.dock_rect(0).translated(self.o.pos())
            opened = self.o.dock_rect(0.4).translated(self.o.pos())
        self.assertAlmostEqual(start.bottom(), opened.bottom())
        self.assertGreaterEqual(opened.top(), area.top())
        self.assertGreater(opened.height(), opened.width())

    def test_terminal_retracts_to_same_bar_without_extra_panel(self):
        self.o.set_state('listening')
        self.frame(0.4)
        self.o.set_state('processing')
        self.frame(0.3)
        self.o.set_final('Texto final.')
        self.o.set_state('done', 'Inserido')
        with patch.object(self.o, '_panel', wraps=self.o._panel) as panel:
            self.frame(0.3)
            panel.assert_not_called()
        start = self.o.dock_rect(0.419)
        self.assertAlmostEqual(start.width(), BAR_THICKNESS, delta=0.03)
        self.o.freeze_frame(0.421)
        self.o._tick()
        self.assertEqual(self.o.state, 'hidden')

    def test_cancel_mid_open_retracts_from_current_shape(self):
        self.o.set_state('listening')
        self.frame(0.08)
        before = self.o.dock_rect(0.08)
        self.o.set_state('cancelled')
        after = self.o.dock_rect(0)
        self.assertEqual(before, after)
        self.assertLess(self.o.dock_rect(0.2).height(), after.height())

    def test_left_right_bottom_stay_on_monitor_with_negative_coordinates(self):
        area = QRect(-1920, 0, 1920, 1080)
        screen = Mock()
        screen.availableGeometry.return_value = area
        for style in ('ondas', 'minimal', 'reator'):
            self.o.configure(style=style)
            for side, anchor in [
                ('left', QPointF(-1920 + DOCK_INSET, 540)),
                ('right', QPointF(-DOCK_INSET, 540)),
                ('bottom', QPointF(-960, 1080 - DOCK_INSET)),
            ]:
                with (
                    self.subTest(style=style, side=side),
                    patch.object(QGuiApplication, 'screenAt', return_value=screen),
                ):
                    self.o.set_dock(side, anchor)
                    self.o.position_at_dock()
                    self.o.set_state('listening')
                    self.frame(0.4)
                    rect = self.o.dock_rect(0.4).translated(self.o.pos())
                    self.assertGreaterEqual(rect.left(), area.left())
                    self.assertLessEqual(rect.right(), area.right() + 1)
                    self.assertGreaterEqual(rect.top(), area.top())
                    self.assertLessEqual(rect.bottom(), area.bottom() + 1)
                    self.o.set_state('hidden')

    def test_reduced_motion_uses_static_capsule(self):
        self.o.reduce_motion = True
        self.o.set_state('listening')
        self.assertEqual(self.o.dock_rect(0), self.o.dock_rect(0.3))
        self.assertEqual(self.o.dock_progress(0), 1)

    def test_round_models_keep_circle_at_fixed_bar_base(self):
        for style in ('reator', 'minimal'):
            with self.subTest(style=style):
                self.o.configure(style=style)
                self.o.set_state('listening')
                start = self.o.dock_rect(0)
                opened = self.o.dock_rect(0.4)
                self.assertAlmostEqual(opened.width(), opened.height())
                self.assertAlmostEqual(start.left(), opened.left())
                self.assertAlmostEqual(start.bottom(), opened.bottom())
                self.assertLessEqual(opened.width(), 160)
                self.o.set_state('hidden')

    def test_models_render_distinct_animations_at_bar(self):
        self.o.set_state('listening')
        frames = []
        for style in ('ondas', 'minimal', 'reator'):
            self.o.configure(style=style)
            frames.append(bytes(self.frame(0.4).bits()))
        self.assertEqual(len(set(frames)), 3)

    def test_round_cancel_has_no_jump_and_success_has_no_text_panel(self):
        for style in ('reator', 'minimal'):
            with self.subTest(style=style):
                self.o.configure(style=style)
                self.o.set_state('listening')
                self.frame(0.08)
                before = self.o.dock_rect(0.08)
                self.o.set_state('cancelled')
                self.assertEqual(before, self.o.dock_rect(0))
                self.o.set_state('hidden')
                self.o.set_state('listening')
                self.frame(0.4)
                self.o.set_state('processing')
                self.frame(0.3)
                self.o.set_final('Ditado inserido.')
                self.o.set_state('done')
                with patch.object(self.o, '_panel', wraps=self.o._panel) as panel:
                    self.frame(0.3)
                    panel.assert_not_called()
                end = self.o.dock_rect(0.42)
                self.assertAlmostEqual(end.width(), BAR_THICKNESS)
                self.assertAlmostEqual(end.height(), BAR_LENGTH)
                self.o.set_state('hidden')

    def test_idle_bar_anchor_uses_same_painted_shape(self):
        bar = EdgeIndicator('left', 0.5)
        try:
            self.assertEqual(bar.bar_rect().size().width(), BAR_THICKNESS)
            self.assertEqual(bar.bar_rect().size().height(), BAR_LENGTH)
            self.assertAlmostEqual(bar.anchor_global().x(), bar.x() + bar.bar_rect().center().x())
        finally:
            bar.timer.stop()
            bar.close()

    def test_new_position_is_valid_without_changing_other_settings(self):
        Settings(hud_position='indicador', indicator_side='left', hud_size='pequeno').validate()


class DockFlowTests(JanelaBase):
    def setUp(self):
        super().setUp(
            hud_position='indicador', hud_size='pequeno', indicator_side='left', show_live_text=False
        )
        # Capture continua sendo InjectedCapture; somente a visibilidade da barrinha é exercitada.
        self.w.test_wav = None
        self.w.sync_docked_indicator()

    def test_indicator_is_replaced_during_recording_and_restored_after_done(self):
        self.assertTrue(self.w.indicator.isVisible())
        self.start()
        self.assertFalse(self.w.indicator.isVisible())
        self.assertEqual(self.w.overlay.dock_anchor, self.w.indicator.anchor_global())
        self.w.on_release()
        self.pump(lambda: self.w.state == 'idle')
        self.assertEqual(self.inserted, ['Texto final completo.'])
        self.assertFalse(self.w.overlay._has_text())
        self.assertFalse(self.w.indicator.isVisible())
        self.w.overlay.freeze_frame(0.421)
        self.w.overlay._tick()
        self.assertTrue(self.w.indicator.isVisible())
        self.assertEqual(self.w.overlay.state, 'hidden')

    def test_cancel_keeps_engine_and_returns_to_idle_bar(self):
        self.start()
        self.w.cancel()
        self.w.overlay.freeze_frame(0.261)
        self.w.overlay._tick()
        self.assertTrue(self.w.indicator.isVisible())
        self.assertEqual(self.engine.closed, 0)
        self.assertEqual(self.inserted, [])

    def test_dragged_anchor_is_saved_and_used_on_next_recording(self):
        self.w.indicator.side = 'left'
        self.w.indicator.position = 0.7
        self.w.indicator.place()
        self.w.indicator_moved('left', 0.7)
        self.start()
        self.assertEqual(self.w.settings.indicator_position, 0.7)
        self.assertEqual(self.w.overlay.dock_anchor, self.w.indicator.anchor_global())

    def test_demo_uses_same_anchor_and_returns_idle_bar(self):
        self.w.indicator.position = 0.7
        self.w.indicator.place()
        self.w.open_demo()
        self.assertEqual(self.w.demo.overlay.dock_anchor, self.w.indicator.anchor_global())
        self.w.demo.overlay.set_state('listening')
        self.assertFalse(self.w.indicator.isVisible())
        self.w.close_demo()
        self.assertTrue(self.w.indicator.isVisible())

    def test_all_models_can_be_selected_previewed_tested_and_saved_at_bar(self):
        self.assertTrue(self.w.hud_style.isEnabled(), 'Seletor Modelo bloqueado no modo da barrinha.')
        self.assertEqual(self.w.hud_style.count(), len(STYLES))
        for style in STYLES:
            with self.subTest(style=style):
                self.w.hud_style.setCurrentIndex(self.w.hud_style.findData(style))
                self.assertEqual(self.w.hud_preview.overlay.style_name, style)
                self.assertEqual(self.w.hud_preview.overlay.position, 'indicador')
                self.w.test_appearance()
                self.assertEqual(self.w.demo.overlay.style_name, style)
                self.assertEqual(self.w.demo.overlay.dock_anchor, self.w.indicator.anchor_global())
                self.w.close_demo()
                self.w.apply_appearance()
                saved = json.loads((Path(self.temp.name) / 'settings.json').read_text(encoding='utf-8'))
                self.assertEqual(saved['hud_style'], style)
                self.assertEqual(saved['hud_position'], 'indicador')
                self.assertFalse(saved['show_live_text'])
                self.assertTrue(self.w.hud_style.isEnabled())


if __name__ == '__main__':
    unittest.main()
