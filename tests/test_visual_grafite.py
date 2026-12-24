"""Modelo Respiro, visual Grafite com contraste conferido e o comando falado opcional "aperte enter".

Sem microfone, sem teclas reais e sem SendInput: Native é falso, como em test_janela.
"""

from __future__ import annotations

import dataclasses
import os
import sys
import unittest
from unittest.mock import Mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, os.path.dirname(__file__))

import numpy as np
from PySide6.QtCore import QRectF
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtWidgets import QApplication

from voz_local.core import Settings, strip_enter_command
from voz_local.hud_catalog import DOCK_SIZES, MOTION_STYLES, STAGE_SIZES, STYLES
from voz_local.motion_styles import paint_motion_style
from voz_local.native import Focus, Native
from voz_local.overlay import PALETTES, VoiceOverlay
from voz_local.rec_pill import GRAVANDO, GRAVANDO_FORTE

from test_janela import JanelaBase

INK, PAPER, PAPER_3, TEXT_3 = '#121212', '#FFFFFF', '#E6E6E6', '#9C9C9C'
BRAND, BRAND_LIGHT, BRAND_DARK, ERROR = '#5FD6BD', '#B5F0E3', '#0F7B6C', '#E5484D'


def luminance(hex_color: str) -> float:
    h = hex_color.lstrip('#')
    channels = [int(h[i : i + 2], 16) / 255 for i in (0, 2, 4)]
    r, g, b = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a: str, b: str) -> float:
    high, low = sorted((luminance(a), luminance(b)), reverse=True)
    return (high + 0.05) / (low + 0.05)


class StripEnterTests(unittest.TestCase):
    def test_trailing_command_is_removed(self):
        self.assertEqual(strip_enter_command('Pode mandar, aperte enter'), ('Pode mandar', True))
        self.assertEqual(strip_enter_command('Combinado. Pressione Enter.'), ('Combinado', True))
        self.assertEqual(strip_enter_command('Tudo certo dê enter!'), ('Tudo certo', True))

    def test_middle_of_sentence_or_alone_does_nothing(self):
        for text in ('pressione enter para continuar a instalação', 'aperte enter', 'Enter é a tecla'):
            self.assertEqual(strip_enter_command(text), (text, False), text)

    def test_option_is_off_by_default_and_boolean(self):
        self.assertFalse(Settings().press_enter_command)
        with self.assertRaises(ValueError):
            dataclasses.replace(Settings(), press_enter_command='sim').validate()


class NativeEnterTests(unittest.TestCase):
    def make(self, *, same_focus=True, modifiers=False, editable=True):
        native = Native.__new__(Native)
        native.platform = 'win32'
        origin = Focus(('janela', 1), editable)
        native.focus = Mock(return_value=origin if same_focus else Focus(('outra', 2), True))
        native.modifiers_down = Mock(return_value=modifiers)
        native._win_enter = Mock()
        return native, origin

    def test_sends_once_in_the_validated_field(self):
        native, origin = self.make()
        native.press_enter(origin)
        native._win_enter.assert_called_once_with()

    def test_refuses_when_focus_changed_modifier_down_or_not_editable(self):
        for kwargs in ({'same_focus': False}, {'modifiers': True}, {'editable': False}):
            with self.subTest(**kwargs):
                native, origin = self.make(**kwargs)
                with self.assertRaises(PermissionError):
                    native.press_enter(origin)
                native._win_enter.assert_not_called()

    def test_refuses_when_gate_closed(self):
        native, origin = self.make()
        with self.assertRaises(PermissionError):
            native.press_enter(origin, lambda: False)
        native._win_enter.assert_not_called()


class EnterFlowTests(JanelaBase):
    def dictate(self, text):
        self.engine.final_text = text
        self.start()
        self.w.on_release()
        self.pump(lambda: self.w.state == 'idle')

    def test_enter_is_pressed_after_full_insertion(self):
        self.w.settings.press_enter_command = True
        self.dictate('Pode mandar, aperte enter')
        self.assertEqual(self.inserted, ['Pode mandar'])
        self.native.press_enter.assert_called_once()

    def test_without_the_option_the_phrase_is_text_and_no_key_is_sent(self):
        self.dictate('Pode mandar, aperte enter')
        self.assertEqual(self.inserted, ['Pode mandar, aperte enter'])
        self.native.press_enter.assert_not_called()

    def test_refused_enter_does_not_lose_the_text(self):
        self.w.settings.press_enter_command = True
        self.native.press_enter.side_effect = PermissionError('Foco alterado')
        self.dictate('Pode mandar, aperte enter')
        self.assertEqual(self.inserted, ['Pode mandar'])
        self.assertIn('Enter não foi apertado', self.w.status.text())


class RespiroTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def render(
        self, *, width=176, height=70, voice=0.5, phase=1.0, activity=0.0, reduced=False, palette=None
    ):
        image = QImage(width, height, QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(QColor(INK))
        painter = QPainter(image)
        paint_motion_style(
            painter,
            style='respiro',
            rect=QRectF(8, 8, width - 16, height - 16),
            palette=palette or PALETTES['jade'],
            level=voice,
            bands=np.full(32, voice, np.float32),
            phase=phase,
            activity=activity,
            reduced=reduced,
        )
        painter.end()
        image = image.convertToFormat(QImage.Format.Format_RGBA8888)
        ptr = image.constBits()
        return np.frombuffer(ptr, np.uint8).reshape(height, width, 4).copy()

    def lit(self, rgba):
        background = np.array([0x12, 0x12, 0x12])
        return int((np.abs(rgba[..., :3].astype(int) - background).sum(axis=2) > 40).sum())

    def test_registered_in_catalog_and_sizes(self):
        self.assertIn('respiro', STYLES)
        self.assertIn('respiro', MOTION_STYLES)
        self.assertIn('respiro', STAGE_SIZES)
        self.assertIn('respiro', DOCK_SIZES)

    def test_voice_makes_the_bars_taller(self):
        quiet, loud = self.render(voice=0.0), self.render(voice=1.0)
        self.assertGreater(self.lit(loud), self.lit(quiet) * 1.4)

    def test_idle_breath_moves_with_the_clock(self):
        self.assertFalse(np.array_equal(self.render(voice=0.1, phase=0.0), self.render(voice=0.1, phase=0.9)))

    def test_reduced_motion_ignores_phase_and_level(self):
        a = self.render(reduced=True, phase=0.0, voice=0.0)
        b = self.render(reduced=True, phase=3.3, voice=1.0)
        self.assertTrue(np.array_equal(a, b))

    def test_processing_is_a_distinct_calmer_image(self):
        listening, processing = self.render(voice=0.9), self.render(voice=0.9, activity=1.0)
        self.assertFalse(np.array_equal(listening, processing))
        self.assertLess(self.lit(processing), self.lit(listening))

    def test_vertical_dock_axis_draws(self):
        self.assertGreater(self.lit(self.render(width=68, height=164, voice=0.7)), 100)

    def test_uses_only_the_jade_hues(self):
        rgba = self.render(voice=1.0)
        red, green, blue = (rgba[..., i].astype(int) for i in range(3))
        lit = np.abs(rgba[..., :3].astype(int) - 0x12).sum(axis=2) > 60
        # Jade e seus tons: o verde nunca fica abaixo do vermelho nem do azul.
        self.assertFalse(bool(((red > green) & lit).any()))
        self.assertFalse(bool(((blue > green) & lit).any()))


class VisualGrafiteTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.overlay = VoiceOverlay(show_live_text=False)
        self.overlay.embedded = True

    def tearDown(self):
        self.overlay.timer.stop()
        self.overlay.close()

    def test_default_setting_is_grafite_and_classico_is_selectable(self):
        self.assertEqual(Settings().visual_tema, 'grafite')
        Settings(visual_tema='classico').validate()
        with self.assertRaises(ValueError):
            Settings(visual_tema='azul').validate()

    def test_grafite_ignores_other_palettes_and_error_is_red(self):
        self.overlay.configure(visual='grafite', palette='ciano')
        self.assertEqual(self.overlay.colors()['accent'].name().upper(), BRAND)
        self.overlay.state = 'error'
        self.assertEqual(self.overlay.colors()['accent'].name().upper(), ERROR)

    def test_classico_keeps_previous_palettes_and_red_error(self):
        self.overlay.configure(visual='classico', palette='ciano')
        self.assertEqual(self.overlay.colors()['accent'].name().upper(), '#2EC8F0')
        self.overlay.state = 'error'
        self.assertEqual(self.overlay.colors()['accent'].name().upper(), '#E5484D')

    def test_unknown_visual_falls_back_to_grafite(self):
        self.overlay.configure(visual='qualquer')
        self.assertEqual(self.overlay.visual, 'grafite')

    def test_capsule_surfaces_are_graphite_and_paper(self):
        self.overlay.configure(visual='grafite')
        self.assertEqual(self.overlay.ink(255).name().upper(), INK)
        self.assertEqual(self.overlay.paper_tone().name().upper(), PAPER_3)
        self.overlay.configure(visual='classico')
        self.assertEqual(self.overlay.ink(255).getRgb()[:3], (22, 22, 24))

    def test_contrast_of_every_hud_pair_on_the_graphite_capsule(self):
        for foreground, minimum, why in (
            (PAPER, 4.5, 'texto da prévia'),
            (PAPER_3, 4.5, 'sinal de concluído'),
            (TEXT_3, 4.5, 'texto secundário'),
            (BRAND, 3.0, 'barras e anel'),
            (BRAND_LIGHT, 3.0, 'picos da onda'),
            (BRAND_DARK, 3.0, 'bobinas do reator'),
            (ERROR, 3.0, 'estado de erro'),
        ):
            with self.subTest(foreground=foreground, why=why):
                self.assertGreaterEqual(contrast(foreground, INK), minimum)

    def test_white_text_on_the_recording_badge(self):
        for red in (GRAVANDO, GRAVANDO_FORTE):
            self.assertGreaterEqual(contrast(PAPER, red), 4.5)


if __name__ == '__main__':
    unittest.main()
