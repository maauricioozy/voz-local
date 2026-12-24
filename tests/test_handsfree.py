"""Mãos livres Ctrl esquerdo + Win esquerdo, com estados de tecla simulados; nenhuma tecla real."""

import os

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import sys
import unittest
from unittest.mock import patch
from voz_local.core import Settings
from voz_local.modifier_chord import TapChord

LCTRL, LWIN, RCTRL, RWIN, ALT, SHIFT, D = 0xA2, 0x5B, 0xA3, 0x5C, 18, 16, 0x44


class TapChordTests(unittest.TestCase):
    def ready(self):
        t = TapChord()
        t.update(False, False, now=0)
        return t

    def test_tap_fires_on_release(self):
        t = self.ready()
        self.assertIsNone(t.update(True, False, now=1))
        self.assertEqual(t.update(True, True, now=1.05), 'down')
        self.assertIsNone(t.update(True, True, now=1.2))
        self.assertIsNone(t.update(False, True, now=1.25))
        self.assertEqual(t.update(False, False, now=1.3), 'tapped')

    def test_order_does_not_matter(self):
        t = self.ready()
        t.update(False, True, now=1)
        t.update(True, True, now=1.1)
        self.assertEqual(t.update(False, False, now=1.3), 'tapped')

    def test_windows_shortcut_with_third_key_never_fires(self):
        # Ctrl+Win+D (área de trabalho nova) ou Ctrl+Win+seta.
        t = self.ready()
        t.update(True, True, now=1)
        t.update(True, True, blocked=True, now=1.2)
        self.assertIsNone(t.update(False, False, now=1.4))

    def test_single_key_never_fires(self):
        t = self.ready()
        t.update(False, True, now=1)
        self.assertIsNone(t.update(False, False, now=1.2))
        t.update(True, False, now=2)
        self.assertIsNone(t.update(False, False, now=2.2))

    def test_long_hold_ignored(self):
        t = self.ready()
        t.update(True, True, now=1)
        self.assertIsNone(t.update(False, False, now=3.5))

    def test_held_at_startup_needs_release(self):
        t = TapChord()
        t.update(True, True, now=1)
        self.assertIsNone(t.update(False, False, now=1.2))
        t.update(True, True, now=2)
        self.assertEqual(t.update(False, False, now=2.2), 'tapped')

    def test_two_taps_two_events(self):
        t = self.ready()
        events = []
        for start in (1, 5):
            t.update(True, True, now=start)
            events.append(t.update(False, False, now=start + 0.2))
        self.assertEqual(events, ['tapped', 'tapped'])

    def test_setting_default_and_validation(self):
        self.assertTrue(Settings().handsfree_ctrl_win)
        with self.assertRaises(ValueError):
            Settings(handsfree_ctrl_win='sim').validate()


@unittest.skipUnless(sys.platform == 'win32', 'Adaptador Windows')
class HandsfreeAdapterTests(unittest.TestCase):
    def test_adapter_emits_toggle_and_masks_start_menu(self):
        from PySide6.QtCore import QCoreApplication
        from voz_local.hotkeys import Hotkeys

        app = QCoreApplication.instance() or QCoreApplication([])
        h = Hotkeys(app)
        h.register('ctrl+alt')
        h.set_handsfree(True)
        h.timer.stop()
        events = []
        masks = []
        for name in ('pressed', 'released', 'cancelled', 'toggled', 'toggle_down'):
            getattr(h, name).connect(lambda n=name: events.append(n))

        class Keys:
            held = set()

            def GetAsyncKeyState(self, key):
                return -32768 if key in self.held else 0

            def keybd_event(self, key, *_):
                masks.append(key)

        original = h.u
        keys = Keys()
        h.u = keys
        try:

            def step(at, held):
                keys.held = held
                with patch('voz_local.modifier_chord.time.monotonic', return_value=at):
                    h._poll()

            step(0, set())
            step(1, {17, LCTRL})
            step(1.05, {17, LCTRL, 91, LWIN})
            step(1.2, {17, LCTRL, 91, LWIN})
            step(1.3, set())
            self.assertEqual(events, ['toggle_down', 'toggled'])
            self.assertEqual(masks, [0xE8, 0xE8])  # tecla neutra para o Iniciar não abrir
            events.clear()
            step(2, {17, LCTRL, 91, LWIN})
            step(2.1, {17, LCTRL, 91, LWIN, D})
            step(2.3, set())
            self.assertNotIn('toggled', events)  # Ctrl+Win+D é do Windows
            events.clear()
            # Ctrl+Alt continua sendo segurar para gravar, sem disparar o mãos livres.
            step(3, {17, LCTRL, 18, 0xA4})
            step(3.2, {17, LCTRL, 18, 0xA4})
            step(3.5, set())
            self.assertEqual(events, ['pressed', 'released'])
            events.clear()
            # Ctrl direito ou Win direito não contam.
            step(4, {17, RCTRL, 91, LWIN})
            step(4.2, set())
            step(5, {17, LCTRL, 92, RWIN})
            step(5.2, set())
            self.assertEqual(events, [])
        finally:
            h.u = original
            h.close()
            app.removeNativeEventFilter(h.filter)


@unittest.skipUnless(sys.platform == 'win32', 'Adaptador Windows')
class MouseButtonTests(unittest.TestCase):
    def test_side_buttons_become_signals_and_are_swallowed(self):
        import ctypes as C
        from PySide6.QtCore import QCoreApplication
        from voz_local.hotkeys import Hotkeys, _MouseInfo

        app = QCoreApplication.instance() or QCoreApplication([])
        h = Hotkeys(app)
        events = []
        for name in ('hold_down', 'hold_up', 'toggle_down', 'toggled'):
            getattr(h, name).connect(lambda n=name: events.append(n))

        class User:
            calls = 0

            def CallNextHookEx(self, *a):
                User.calls += 1
                return 0

        h.hook_user = User()

        def send(message, button, injected=False):
            info = _MouseInfo(0, 0, button << 16, 1 if injected else 0, 0, 0)
            return h._mouse_event(0, message, C.addressof(info))

        try:
            self.assertEqual(send(0x020B, 1), 1)  # Mouse 4 desce: consumido
            self.assertEqual(send(0x020B, 1), 1)  # repetição ignorada no sinal
            self.assertEqual(send(0x020C, 1), 1)
            self.assertEqual(send(0x020B, 2), 1)  # Mouse 5
            self.assertEqual(send(0x020C, 2), 1)
            self.assertEqual(send(0x0200, 0), 0)  # movimento segue adiante
            self.assertEqual(send(0x020B, 1, injected=True), 0)
            h._drain_mouse()
            self.assertEqual(events, ['hold_down', 'hold_up', 'toggle_down', 'toggled'])
            self.assertEqual(User.calls, 2)
        finally:
            h.close()
            app.removeNativeEventFilter(h.filter)


@unittest.skipUnless(sys.platform == 'win32', 'Adaptador Windows')
class PasteAdapterTests(unittest.TestCase):
    def setUp(self):
        from PySide6.QtCore import QCoreApplication
        from voz_local.hotkeys import Hotkeys

        self.app = QCoreApplication.instance() or QCoreApplication([])
        self.h = Hotkeys(self.app)

        class User:
            def __init__(self):
                self.registered = []
                self.unregistered = []

            def RegisterHotKey(self, *args):
                self.registered.append(args)
                return True

            def UnregisterHotKey(self, *args):
                self.unregistered.append(args)
                return True

        self.user = User()
        self.h.u = self.user

    def tearDown(self):
        self.h.close()
        self.app.removeNativeEventFilter(self.h.filter)

    def test_register_paste_uses_dedicated_identifier(self):
        self.h.register_paste('alt+shift+v')
        self.assertEqual(self.user.registered, [(None, 0xB113, 1 | 4 | 0x4000, ord('V'))])
        self.assertTrue(self.h.paste_registered)

    def test_native_message_emits_paste(self):
        import ctypes as C
        from ctypes import wintypes as W

        events = []
        self.h.paste_last.connect(lambda: events.append('paste'))
        message = W.MSG()
        message.message = 0x312
        message.wParam = 0xB113
        self.assertEqual(
            self.h.filter.nativeEventFilter(b'windows_generic_MSG', C.addressof(message)), (True, 0)
        )
        self.assertEqual(events, ['paste'])

    def test_close_unregisters_paste(self):
        self.h.register_paste('alt+shift+v')
        self.h.close()
        self.assertIn((None, 0xB113), self.user.unregistered)
        self.assertFalse(self.h.paste_registered)


if __name__ == '__main__':
    unittest.main()
