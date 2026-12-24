"""Metadados UIA de editores, sem ler texto nem enviar teclas."""

import sys
import unittest
from types import SimpleNamespace
from unittest.mock import Mock
from voz_local.native import Native


@unittest.skipUnless(sys.platform == 'win32', 'UI Automation do Windows')
class WindowsFocusTests(unittest.TestCase):
    def native(self, kind=50033, readonly=False, password=False, text_only=False):
        n = Native.__new__(Native)
        n.platform = 'win32'
        n.error = ''
        n.u = Mock()
        n.u.GetForegroundWindow.return_value = 42

        def process(hwnd, pid):
            pid._obj.value = 123

        n.u.GetWindowThreadProcessId.side_effect = process
        n.uia_module = SimpleNamespace(IUIAutomationValuePattern=object(), IUIAutomationTextPattern=object())
        el = Mock()
        el.GetRuntimeId.return_value = (1, 2)
        el.CurrentProcessId = 123
        el.CurrentControlType = kind
        el.CurrentIsPassword = password
        el.CurrentIsEnabled = True
        el.CurrentIsKeyboardFocusable = True
        value = Mock()
        value.CurrentIsReadOnly = readonly
        text = Mock()
        text.DocumentRange.GetAttributeValue.return_value = readonly

        def pattern(ident):
            if ident == 10002 and text_only:
                raise ValueError('ValuePattern ausente')
            result = Mock()
            result.QueryInterface.return_value = value if ident == 10002 else text
            return result

        el.GetCurrentPattern.side_effect = pattern
        n.ax = Mock()
        n.ax.GetFocusedElement.return_value = el
        return n, el

    def test_writable_pane_is_accepted(self):
        n, el = self.native()
        self.assertTrue(n.focus().editable, 'Editor gravável apresentado como Pane deve receber o ditado')
        el.GetCurrentPattern.assert_called_once_with(10002)

    def test_writable_window_and_text_are_accepted(self):
        for kind in (50032, 50020):
            with self.subTest(kind=kind):
                n, _ = self.native(kind=kind)
                self.assertTrue(n.focus().editable)

    def test_text_pattern_can_confirm_writable_pane(self):
        n, _ = self.native(text_only=True)
        self.assertTrue(n.focus().editable)

    def test_readonly_unknown_disabled_and_password_stay_blocked(self):
        for kwargs in ({'readonly': True}, {'readonly': None}, {'password': True}):
            with self.subTest(kwargs=kwargs):
                n, _ = self.native(**kwargs)
                self.assertFalse(n.focus().editable)
        n, el = self.native()
        el.CurrentIsEnabled = False
        self.assertFalse(n.focus().editable)
        n, el = self.native()
        el.CurrentIsKeyboardFocusable = False
        self.assertFalse(n.focus().editable)

    def test_foreground_process_must_match_focused_element(self):
        n, el = self.native(kind=50004)
        el.CurrentProcessId = 456
        self.assertFalse(n.focus().editable)

    def webview(self, ancestor_handle=42):
        n, el = self.native(kind=50004)
        el.CurrentProcessId = 456
        el.CurrentNativeWindowHandle = 0
        host = SimpleNamespace(CurrentNativeWindowHandle=ancestor_handle)
        n.ax.RawViewWalker.GetParentElement.side_effect = [host, None]
        return n, el

    def test_webview_editor_in_foreground_host_is_accepted(self):
        # WhatsApp WinUI: janela host e editor WebView têm PIDs diferentes.
        n, el = self.webview()
        focus = n.focus()
        self.assertTrue(focus.editable)
        self.assertEqual(focus.token, (42, 456, (1, 2)))
        el.GetCurrentPattern.assert_called_once_with(10002)

    def test_webview_in_another_window_stays_blocked(self):
        n, _ = self.webview(ancestor_handle=99)
        self.assertFalse(n.focus().editable)

    def test_webview_without_provable_window_stays_blocked(self):
        n, _ = self.webview(ancestor_handle=0)
        self.assertFalse(n.focus().editable)

    def test_webview_password_readonly_disabled_stay_blocked(self):
        for field, value in (('CurrentIsPassword', True), ('CurrentIsEnabled', False)):
            with self.subTest(field=field):
                n, el = self.webview()
                setattr(el, field, value)
                self.assertFalse(n.focus().editable)
        n, el = self.webview()
        el.GetCurrentPattern.return_value.QueryInterface.return_value.CurrentIsReadOnly = True
        el.GetCurrentPattern.side_effect = None
        self.assertFalse(n.focus().editable)

    def test_window_change_during_webview_validation_stays_blocked(self):
        n, _ = self.webview()
        n.u.GetForegroundWindow.side_effect = [42, 99]
        self.assertFalse(n.focus().editable)

    def test_focused_button_stays_blocked(self):
        n, _ = self.native(kind=50000)
        self.assertFalse(n.focus().editable)


class NotepadInsertTests(unittest.TestCase):
    """Bloco de Notas 11.2607 embaralha SendInput rápido; o editor dele recebe EM_REPLACESEL."""

    def native(self, rich):
        n = Native.__new__(Native)
        n.platform = 'win32'
        n.focus = Mock(return_value='origem')
        n.serial = Mock(return_value=1)
        n.modifiers_down = Mock(return_value=False)
        n._win_richedit = Mock(return_value=rich)
        n._win_replacesel = Mock()
        n._win_unicode = Mock()
        return n

    def test_notepad_editor_uses_replacesel_in_blocks(self):
        n = self.native(rich=77)
        origin = Mock(editable=True, token=(42, 123), reason='')
        n.focus.return_value = origin
        text = 'Eu vou ditar a história de Zaqueu: ação.'
        self.assertEqual(n.insert(text, origin), len(text))
        self.assertEqual(''.join(c.args[1] for c in n._win_replacesel.call_args_list), text)
        self.assertTrue(all(c.args[0] == 77 for c in n._win_replacesel.call_args_list))
        n._win_unicode.assert_not_called()

    def test_other_editor_keeps_sendinput(self):
        n = self.native(rich=None)
        origin = Mock(editable=True, token=(42, 123), reason='')
        n.focus.return_value = origin
        n.insert('texto comum', origin)
        n._win_replacesel.assert_not_called()
        n._win_unicode.assert_called()


if __name__ == '__main__':
    unittest.main()
