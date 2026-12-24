import os

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import unittest
from unittest.mock import patch
import numpy as np
from PySide6.QtCore import Qt
from PySide6.QtGui import QImage, QPainter
from PySide6.QtWidgets import QApplication
from voz_local.overlay import VoiceOverlay, rms_level, spectrum_bands, synthetic_bands, HEIGHT, WIDTH


class OverlayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.o = VoiceOverlay()

    def tearDown(self):
        self.o.timer.stop()
        self.o.close()

    def paint(self, o=None):
        o = o or self.o
        img = QImage(WIDTH, HEIGHT, QImage.Format.Format_ARGB32)
        img.fill(0)
        p = QPainter(img)
        o._paint(p)
        p.end()
        return img

    def test_states_and_terminal_durations(self):
        self.o.set_state('listening')
        self.o.set_state('processing')
        self.o.set_state('done')
        self.o.freeze_frame(0.421)
        self.o._tick()
        self.assertEqual(self.o.state, 'hidden')
        self.o.set_state('listening')
        self.o.set_state('cancelled')
        self.o.freeze_frame(0.261)
        self.o._tick()
        self.assertEqual(self.o.state, 'hidden')
        self.o.set_state('error', 'Foco mudou. Texto disponível para copiar.')
        self.o.freeze_frame(2.501)
        self.o._tick()
        self.assertEqual(self.o.state, 'hidden')
        self.o.set_state('notice', 'Texto copiado.')
        self.o.freeze_frame(3.21)
        self.o._tick()
        self.assertEqual(self.o.state, 'hidden')

    def test_done_shows_inserted_text_longer(self):
        self.o.set_state('listening')
        self.o.set_preview('prévia diferente', '')
        self.o.set_state('processing')
        self.o.set_final('Texto final que entrou.')
        self.o.set_state('done', 'Inserido')
        self.assertEqual(self.o._text_layout()[0].text(), '✓ Texto final que entrou.')
        self.o.freeze_frame(1.0)
        self.o._tick()
        self.assertEqual(self.o.state, 'done')
        self.assertGreater(self.o._values(1.0)['box'], 0.9)
        self.o.freeze_frame(1.61)
        self.o._tick()
        self.assertEqual(self.o.state, 'hidden')
        self.o.set_state('listening')
        self.assertEqual(self.o.final_text, '')

    def test_invalid_transition_rejected(self):
        with self.assertRaises(ValueError):
            self.o.set_state('done')
        with self.assertRaises(ValueError):
            self.o.set_state('inexistente')

    def test_cannot_take_keyboard_focus_or_clicks(self):
        flags = self.o.windowFlags()
        for flag in [
            Qt.WindowType.Tool,
            Qt.WindowType.FramelessWindowHint,
            Qt.WindowType.WindowStaysOnTopHint,
            Qt.WindowType.WindowDoesNotAcceptFocus,
            Qt.WindowType.WindowTransparentForInput,
        ]:
            self.assertEqual(flags & flag, flag)
        self.assertTrue(self.o.testAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating))
        self.assertTrue(self.o.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents))
        self.assertEqual(self.o.focusPolicy(), Qt.FocusPolicy.NoFocus)

    def test_rms_mapping(self):
        self.assertAlmostEqual(rms_level(10 ** (-50 / 20)), 0)
        self.assertAlmostEqual(rms_level(10 ** (-12 / 20)), 1)
        self.assertEqual(rms_level(0), 0)
        self.assertEqual(rms_level(float('nan')), 0)

    def test_attack_and_release_smoothing(self):
        self.o.set_state('listening')
        self.o.last_tick = 0
        self.o.target_level = 1
        with patch('voz_local.overlay.time.perf_counter', return_value=0.06):
            self.o._tick()
        self.assertAlmostEqual(self.o.level, 1 - np.exp(-1))
        previous = self.o.level
        self.o.target_level = 0
        for at in [0.16, 0.26, 0.31]:
            with patch('voz_local.overlay.time.perf_counter', return_value=at):
                self.o._tick()
        self.assertAlmostEqual(self.o.level, previous * np.exp(-1))

    def test_spectrum_follows_pitch_of_real_audio(self):
        t = np.arange(1024) / 16000
        low = spectrum_bands(0.3 * np.sin(2 * np.pi * 150 * t))
        high = spectrum_bands(0.3 * np.sin(2 * np.pi * 3000 * t))
        self.assertGreater(int(np.argmax(high)), int(np.argmax(low)) + 10)
        self.assertLess(float(spectrum_bands(np.zeros(1024)).max()), 0.05)
        self.assertEqual(len(spectrum_bands(None)), 32)

    def test_spectrum_source_drives_bars(self):
        t = np.arange(1024) / 16000
        now = [5.0]
        o = VoiceOverlay(clock=lambda: now[0])
        try:
            o.set_spectrum_source(lambda: 0.3 * np.sin(2 * np.pi * 3000 * t))
            o.set_state('listening')
            for _ in range(12):
                now[0] += 0.016
                o._tick()
            self.assertGreater(float(o.bands[20:].max()), float(o.bands[:6].max()))
        finally:
            o.timer.stop()
            o.close()

    def test_voice_makes_hud_bigger_and_brighter(self):
        self.o.set_state('listening')
        self.o.freeze_frame(0.5, 0, 2)
        quiet = self.paint()
        self.o.freeze_frame(0.5, 1, 2)
        loud = self.paint()
        lit = lambda img: (
            np.frombuffer(img.constBits(), np.uint8).reshape(HEIGHT, WIDTH, 4)[..., 3].astype(float).sum()
        )
        self.assertGreater(lit(loud), lit(quiet) * 1.15)
        self.assertAlmostEqual(self.o._animation(0.5)[0], 1.12)

    def test_option_hides_preview_but_keeps_orb(self):
        self.o.set_state('listening')
        self.o.set_preview('Estável', 'provisório')
        self.o.set_show_live_text(False)
        self.assertFalse(self.o.show_live_text)
        self.assertEqual(self.o.state, 'listening')
        self.assertFalse(self.o._has_text())

    def test_disabled_text_never_paints_final_panel_in_any_style(self):
        from voz_local.overlay import PANEL_TOP

        for style in ('reator', 'minimal', 'ondas'):
            o = VoiceOverlay(show_live_text=False)
            o.embedded = True
            o.configure(style=style)
            try:
                o.set_state('listening')
                o.set_preview('Texto anterior', '')
                o.set_state('processing')
                o.set_final('Texto final inserido.')
                o.set_state('done', 'Inserido')
                o.freeze_frame(0.25, 0.3, 1)
                with patch.object(o, '_panel', wraps=o._panel) as panel:
                    img = self.paint(o)
                    panel.assert_not_called()
                pixels = np.frombuffer(img.constBits(), np.uint8).reshape(HEIGHT, WIDTH, 4)
                self.assertGreater(int(pixels[:PANEL_TOP, :, 3].sum()), 0, style)
                self.assertFalse(o._has_text(), style)
                o.freeze_frame(0.421)
                o._tick()
                self.assertEqual(o.state, 'hidden', style)
            finally:
                o.timer.stop()
                o.close()

    def test_text_toggle_hides_current_final_and_can_restore_it(self):
        self.o.set_state('listening')
        self.o.set_state('processing')
        self.o.set_final('Texto final.')
        self.o.set_state('done', 'Inserido')
        self.assertTrue(self.o._has_text())
        self.assertEqual(self.o.done_hold, 1.6)
        self.o.set_show_live_text(False)
        self.assertFalse(self.o._has_text())
        self.assertEqual(self.o.done_hold, 0.42)
        self.o.set_show_live_text(True)
        self.assertTrue(self.o._has_text())
        self.assertEqual(self.o._text_layout()[0].text(), '✓ Texto final.')

    def test_disabled_dictation_text_keeps_actionable_notices(self):
        self.o.set_show_live_text(False)
        self.o.set_state('notice', 'Texto copiado: cole com Ctrl+V.')
        self.assertTrue(self.o._has_text())
        self.o.set_state('error', 'Não foi possível inserir.')
        self.assertTrue(self.o._has_text())

    def test_long_preview_keeps_only_end_in_three_lines(self):
        self.o.set_state('listening')
        self.o.set_preview('palavras antigas ' * 300, 'fim provisório da frase')
        layout, width, height = self.o._text_layout()
        self.assertLessEqual(layout.lineCount(), 3)
        self.assertLessEqual(width, 600)
        self.assertTrue(layout.text().startswith('…'))
        self.assertTrue(layout.text().endswith('fim provisório da frase'))

    def test_text_panel_is_opaque_and_below_hud(self):
        # O texto da tela não pode aparecer por baixo do que está sendo falado.
        from voz_local.overlay import PANEL_TOP

        self.o.set_state('listening')
        self.o.set_preview('Texto estável', 'provisório')
        self.o.freeze_frame(0.5, 0.3, 1)
        img = self.paint()
        px = np.frombuffer(img.constBits(), np.uint8).reshape(HEIGHT, WIDTH, 4)
        alpha = px[PANEL_TOP + 20, WIDTH // 2 - 90 : WIDTH // 2 + 90, 3]
        self.assertGreaterEqual(int(alpha.min()), 245)

    def test_processing_preview_is_gray(self):
        self.o.set_state('listening')
        self.o.set_preview('Parte estável', 'parte provisória')
        self.o.set_state('processing')
        layout, _, _ = self.o._text_layout()
        self.assertTrue(all(f.format.foreground().color().alpha() == 150 for f in layout.formats()))

    def test_fallback_when_painting_is_slow(self):
        self.o.set_state('listening')
        self.o.frame_times = [7.0] * 40
        self.o._tick()
        self.assertEqual((self.o.fps, self.o.detail, self.o.timer.interval()), (30, 0.6, 33))

    def test_palettes_and_error_color(self):
        self.o.set_palette('ciano')
        self.assertEqual(self.o.colors()['accent'].name(), '#2ec8f0')
        self.o.set_palette('jade')
        self.assertEqual(self.o.colors()['accent'].name(), '#5fd6bd')
        self.o.set_palette('outra')
        self.assertEqual(self.o.palette_name, 'jade')
        self.o.set_state('error', 'x')
        self.assertEqual(self.o.colors()['accent'].name(), '#e5484d')

    def test_appearance_options(self):
        o = self.o
        o.configure(
            style='ondas',
            palette='custom',
            color='#FF4FA3',
            size='grande',
            intensity='intensa',
            position='cima',
        )
        self.assertEqual(
            (o.style_name, o.palette_name, o.size_factor, o.intensity, o.position),
            ('ondas', 'custom', 1.0, 1.45, 'cima'),
        )
        self.assertEqual(o.colors()['accent'].name(), '#ff4fa3')
        o.configure(style='inexistente', size='enorme', intensity='x', position='lado', color='azul')
        self.assertEqual(
            (o.style_name, o.size_factor, o.intensity, o.position, o.custom_color),
            ('reator', 0.86, 1.0, 'baixo', '#FF4FA3'),
        )
        for name in ('ciano', 'jade', 'verde', 'roxo', 'ambar', 'branco'):
            o.set_palette(name)
            self.assertEqual(o.palette_name, name)

    def test_every_style_paints_and_reacts_to_voice(self):
        lit = lambda img: (
            np.frombuffer(img.constBits(), np.uint8).reshape(HEIGHT, WIDTH, 4)[..., 3].astype(float).sum()
        )
        for style in ('reator', 'minimal', 'ondas'):
            o = VoiceOverlay()
            o.embedded = True
            o.configure(style=style)
            try:
                o.set_state('listening')
                o.freeze_frame(0.6, 0, 2)
                quiet = lit(self.paint(o))
                o.freeze_frame(0.6, 1, 2)
                loud = lit(self.paint(o))
                self.assertGreater(loud, quiet * 1.05, style)
                o.set_state('processing')
                o.freeze_frame(0.6, 0, 2)
                self.assertGreater(lit(self.paint(o)), 0)
            finally:
                o.close()

    def test_intensity_changes_bar_length_and_speed(self):
        lit = lambda img: (
            np.frombuffer(img.constBits(), np.uint8).reshape(HEIGHT, WIDTH, 4)[..., 3].astype(float).sum()
        )
        soft = VoiceOverlay()
        soft.embedded = True
        soft.configure(intensity='sutil')
        strong = VoiceOverlay()
        strong.embedded = True
        strong.configure(intensity='intensa')
        try:
            for o in (soft, strong):
                o.set_state('listening')
                o.freeze_frame(0.6, 0.8, 2)
            self.assertGreater(lit(self.paint(strong)), lit(self.paint(soft)))
        finally:
            soft.close()
            strong.close()

    def test_embedded_preview_never_opens_a_window(self):
        o = VoiceOverlay()
        o.embedded = True
        try:
            o.set_state('listening')
            self.assertFalse(o.isVisible())
            self.assertFalse(o.timer.isActive())
            o.set_state('hidden')
            self.assertFalse(o.isVisible())
        finally:
            o.close()

    def test_preview_widget_loops_demo(self):
        from voz_local.demo import HudPreview

        w = HudPreview()
        w.resize(560, 260)
        w.show()
        try:
            now = [0.0]
            w.overlay.clock = lambda: now[0]
            w.t0 = 0
            w.player.reset()
            for f in range(60):
                now[0] = f / 30
                w.step()
            self.assertEqual(w.overlay.state, 'listening')
            self.assertFalse(w.overlay.isVisible())
            w.configure(style='ondas', palette='roxo')
            self.assertEqual(w.overlay.style_name, 'ondas')
            img = w.grab().toImage()
            self.assertFalse(img.isNull())
        finally:
            w.timer.stop()
            w.close()
            w.overlay.close()

    def test_synthetic_bands_are_quiet_without_voice(self):
        self.assertEqual(float(synthetic_bands(3, 0).max()), 0)
        self.assertGreater(float(synthetic_bands(3, 1).max()), 0.5)

    def test_state_change_starts_from_values_on_screen(self):
        now = [100.0]
        o = VoiceOverlay(clock=lambda: now[0])
        try:
            o.set_state('listening')
            now[0] += 0.5
            o.level = 1
            o.target_level = 1
            o._tick()
            before = o.shown['scale']
            self.assertAlmostEqual(before, 1.12, places=2)
            o.set_state('processing')
            self.assertAlmostEqual(o._values(0)['scale'], before, places=3)
            self.assertAlmostEqual(o._values(0.4)['scale'], 0.90, delta=0.02)
            steps = [o._values(t / 60)['scale'] for t in range(24)]
            self.assertLess(max(abs(a - b) for a, b in zip(steps, steps[1:])), 0.04)
        finally:
            o.timer.stop()
            o.close()

    def test_entry_grows_in_220ms(self):
        now = [50.0]
        o = VoiceOverlay(clock=lambda: now[0])
        try:
            o.set_state('listening')
            self.assertAlmostEqual(o._values(0)['scale'], 0.7)
            self.assertAlmostEqual(o._values(0)['alpha'], 0)
            self.assertAlmostEqual(o._values(0.22)['scale'], 1)
            self.assertAlmostEqual(o._values(0.22)['alpha'], 1)
        finally:
            o.timer.stop()
            o.close()

    def test_level_source_read_each_frame(self):
        now = [10.0]
        o = VoiceOverlay(clock=lambda: now[0])
        values = iter([10 ** (-12 / 20)] * 50)
        try:
            o.set_level_source(lambda: next(values))
            o.set_state('listening')
            for _ in range(10):
                now[0] += 0.016
                o._tick()
            self.assertAlmostEqual(o.target_level, 1)
            self.assertGreater(o.level, 0.8)
        finally:
            o.timer.stop()
            o.close()

    def test_rings_turn_faster_with_voice(self):
        now = [1.0]
        o = VoiceOverlay(clock=lambda: now[0])
        try:
            o.set_state('listening')
            for _ in range(30):
                now[0] += 0.016
                o._tick()
            quiet = o.rot[0]
            o.set_level(1)
            for _ in range(30):
                now[0] += 0.016
                o._tick()
            self.assertGreater(o.rot[0] - quiet, quiet * 1.5)
        finally:
            o.timer.stop()
            o.close()

    def test_demo_covers_every_state_with_installed_component(self):
        from voz_local.demo import DemoPlayer, DURATION, level_at

        now = [0.0]
        o = VoiceOverlay(clock=lambda: now[0])
        player = DemoPlayer(o)
        seen = set()
        texts = set()
        try:
            for frame in range(int(DURATION * 30)):
                now[0] = frame / 30
                player.update(now[0])
                o._tick()
                seen.add(o.state)
                if o.stable or o.tentative:
                    texts.add(o.stable)
            self.assertEqual(
                seen, {'hidden', 'listening', 'processing', 'done', 'notice', 'cancelled', 'error'}
            )
            self.assertTrue(any('Padaria do Bairro' in t for t in texts))
            self.assertEqual(o.state, 'hidden')
            levels = [level_at(t / 10) for t in range(200)]
            self.assertLess(min(levels), 0.05)
            self.assertGreater(max(levels), 0.85)
        finally:
            o.timer.stop()
            o.close()


if __name__ == '__main__':
    unittest.main()
