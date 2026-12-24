"""HUD acompanha o monitor de destino, inclusive à esquerda da tela principal."""

import os

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import unittest
from unittest.mock import Mock, patch
from PySide6.QtCore import QRect, QPoint
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QApplication
from voz_local.indicator import EdgeIndicator
from voz_local.overlay import VoiceOverlay
from voz_local.display import screen_for_destination
from test_janela import JanelaBase


class DisplayGeometryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_indicator_moves_to_selected_secondary_screen(self):
        for rect in (QRect(1920, 0, 1920, 1032), QRect(-1600, -200, 1600, 900)):
            screen = Mock()
            screen.availableGeometry.return_value = rect
            bar = EdgeIndicator('left', 0.5)
            try:
                bar.target_screen = screen
                with patch.object(QGuiApplication, 'screens', return_value=[screen]):
                    bar.place()
                self.assertEqual(bar.x(), rect.left())
                self.assertTrue(rect.contains(bar.geometry()))
            finally:
                bar.close()

    def test_top_and_bottom_hud_use_destination_instead_of_mouse(self):
        area = QRect(1920, 0, 1920, 1032)
        screen = Mock()
        screen.availableGeometry.return_value = area
        overlay = VoiceOverlay()
        try:
            overlay.target_screen = screen
            for position in ('cima', 'baixo'):
                overlay.configure(position=position)
                with patch.object(QGuiApplication, 'screens', return_value=[screen]):
                    overlay.position_on_cursor_screen()
                self.assertTrue(area.contains(overlay.geometry()))
        finally:
            overlay.close()

    def test_window_destination_has_priority_over_cursor(self):
        native = Mock()
        native.screen_point.return_value = (1921, 1)
        screen = Mock()
        with patch.object(QGuiApplication, 'screenAt', return_value=screen) as at:
            self.assertIs(screen_for_destination(native), screen)
            at.assert_called_once_with(QPoint(1921, 1))


class DisplayFlowTests(JanelaBase):
    def test_start_repositions_indicator_and_dock_for_captured_origin(self):
        self.native.screen_point.return_value = (1921, 1)
        screen = Mock()
        screen.availableGeometry.return_value = QRect(1920, 0, 1920, 1032)
        with (
            patch.object(QGuiApplication, 'screenAt', return_value=screen),
            patch.object(QGuiApplication, 'screens', return_value=[screen]),
        ):
            self.start()
        self.native.screen_point.assert_called_with(self.w.origin)
        self.assertEqual(
            self.w.indicator.x(), 3840 - self.w.indicator.width()
        )  # preferência de borda direita
        self.assertEqual(self.w.overlay.dock_anchor, self.w.indicator.anchor_global())
        self.assertFalse(self.w.gate.tainted)
        self.w.cancel()


if __name__ == '__main__':
    unittest.main()
