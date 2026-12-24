"""Regressão Ctrl+Alt sem pressionar teclas reais nem abrir o microfone."""

from pathlib import Path
import sys, tempfile, unittest
from unittest.mock import patch
from voz_local.core import Settings, parse_hotkey
from voz_local.modifier_chord import ModifierChord


class ChordTests(unittest.TestCase):
    def ready(self):
        chord = ModifierChord()
        chord.update(False, False, now=0)
        return chord

    def press(self, chord):
        chord.update(True, True, now=1)
        return chord.update(True, True, now=1.2)

    def test_parse_ctrl_alt(self):
        self.assertEqual(parse_hotkey('CTRL + alt'), (frozenset(('ctrl', 'alt')), ''))
        self.assertEqual(parse_hotkey('alt+control'), parse_hotkey('ctrl+alt'))

    def test_other_modifier_only_rejected(self):
        for text in ['ctrl', 'alt', 'shift+alt', 'ctrl+alt+shift']:
            with self.assertRaises(ValueError):
                parse_hotkey(text)

    def test_ctrl_then_alt(self):
        c = self.ready()
        self.assertIsNone(c.update(True, False, now=0.5))
        self.assertEqual(self.press(c), 'pressed')

    def test_alt_then_ctrl(self):
        c = self.ready()
        self.assertIsNone(c.update(False, True, now=0.5))
        self.assertEqual(self.press(c), 'pressed')

    def test_startup_held_does_not_record(self):
        c = ModifierChord()
        self.assertIsNone(self.press(c))
        self.assertFalse(c.active)

    def test_no_auto_repeat(self):
        c = self.ready()
        self.press(c)
        self.assertIsNone(c.update(True, True, now=5))

    def test_release_either_modifier(self):
        for ctrl, alt in [(True, False), (False, True), (False, False)]:
            c = self.ready()
            self.press(c)
            self.assertEqual(c.update(ctrl, alt, now=2), 'released')

    def test_requires_full_release(self):
        c = self.ready()
        self.press(c)
        c.update(True, False, now=2)
        self.assertIsNone(c.update(True, True, now=3))
        self.assertIsNone(c.update(True, True, now=4))
        c.update(False, False, now=5)
        c.update(True, True, now=6)
        self.assertEqual(c.update(True, True, now=6.2), 'pressed')

    def test_altgr_never_starts(self):
        c = self.ready()
        self.assertIsNone(c.update(True, False, altgr=True, now=1))
        self.assertIsNone(c.update(True, True, altgr=True, now=2))
        self.assertFalse(c.active)

    def test_third_key_blocks(self):
        c = self.ready()
        c.update(True, True, now=1)
        self.assertIsNone(c.update(True, True, other=True, now=1.2))
        self.assertFalse(c.active)
        self.assertIsNone(c.update(True, True, now=2))

    def test_third_key_cancels_started_capture(self):
        c = self.ready()
        self.press(c)
        self.assertEqual(c.update(True, True, other=True, now=2), 'cancelled')

    def test_extra_modifiers_block(self):
        for extra in ['shift', 'win', 'altgr']:
            c = self.ready()
            self.assertIsNone(c.update(True, True, now=1, **{extra: True}))
            self.assertIsNone(c.update(True, True, now=2, **{extra: True}))
            self.assertFalse(c.active)

    def test_quick_tap_ignored(self):
        c = self.ready()
        c.update(True, True, now=1)
        self.assertIsNone(c.update(False, False, now=1.05))

    def test_default_hotkey(self):
        self.assertEqual(Settings().hotkey, 'ctrl+alt')

    def test_settings_roundtrip(self):
        with tempfile.TemporaryDirectory() as d:
            s = Settings(device='cpu', compute_type='int8', hotkey='ctrl+alt')
            s.save(Path(d))
            self.assertEqual(Settings.load(Path(d)).hotkey, 'ctrl+alt')

    @unittest.skipUnless(sys.platform == 'win32', 'Adaptador Windows')
    def test_windows_adapter_signals(self):
        from PySide6.QtCore import QCoreApplication
        from voz_local.hotkeys import Hotkeys

        app = QCoreApplication.instance() or QCoreApplication([])
        h = Hotkeys(app)
        h.register('ctrl+alt')
        h.timer.stop()
        self.assertTrue(h.modifier_only)
        self.assertTrue(h.registered)
        original = h.u
        events = []
        h.pressed.connect(lambda: events.append('pressed'))
        h.released.connect(lambda: events.append('released'))
        h.cancelled.connect(lambda: events.append('cancelled'))

        class Keys:
            held = set()

            def GetAsyncKeyState(self, key):
                return -32768 if key in self.held else 0

        keys = Keys()
        h.u = keys
        try:
            for at, held in [
                (0, set()),
                (1, {17, 162, 18, 164}),
                (1.2, {17, 162, 18, 164}),
                (1.4, {17, 162, 18, 164}),
                (2, set()),
            ]:
                keys.held = held
                with patch('voz_local.modifier_chord.time.monotonic', return_value=at):
                    h._poll()
            self.assertEqual(events, ['pressed', 'released'])
            events.clear()
            for at in [3, 4]:
                keys.held = {17, 162, 18, 165}
                with patch('voz_local.modifier_chord.time.monotonic', return_value=at):
                    h._poll()
            self.assertEqual(events, [])
        finally:
            h.u = original
            h.close()
            app.removeNativeEventFilter(h.filter)


if __name__ == '__main__':
    unittest.main()
