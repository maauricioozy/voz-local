"""Regressão da bandeja com WAV e modificadores simulados, sem entrada real."""

import os

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import tempfile
import time
import unittest
import sys
from pathlib import Path
from unittest.mock import Mock, patch
import numpy as np
from PySide6.QtWidgets import QApplication
from test_janela import destruir_janelas
from voz_local.audio import write_wav
from voz_local.app import Window, main
from voz_local.core import Settings
from voz_local.native import Focus


@unittest.skipUnless(sys.platform == 'win32', 'Bandeja com adaptador de atalhos Windows')
class LifecycleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.wav = Path(self.temp.name) / 'synthetic.wav'
        write_wav(self.wav, np.full(16000, 0.01, dtype=np.float32))
        self.engine = Mock()
        self.engine.run.side_effect = lambda *a, **kw: (
            {'ok': True, 'warm': True, 'seconds': 0.01}
            if kw.get('warm')
            else {'text': 'Frase sintética.', 'asr_seconds': 0.01, 'cold': False}
        )
        self.native = Mock()
        self.native.error = ''
        self.native.focus.return_value = Focus(('teste',), True)
        self.native.start_watch.return_value = 1
        self.native.serial.return_value = 1
        self.native.modifiers_down.return_value = False
        self.native.insert.side_effect = lambda text, *_: len(text)
        # O app instalado pode estar usando o mesmo atalho. Nenhum registro,
        # leitura de tecla ou gancho do mouse deste teste chega ao Windows.
        self.user = Mock()
        self.user.RegisterHotKey.return_value = True
        self.user.UnregisterHotKey.return_value = True
        self.user.GetAsyncKeyState.return_value = 0
        self.patches = [
            patch.dict(os.environ, VOZ_LOCAL_HOME=self.temp.name),
            patch(
                'voz_local.app.Settings.load',
                return_value=Settings(
                    metrics_enabled=False, meeting_folder=str(Path(self.temp.name) / 'atas')
                ),
            ),
            patch('voz_local.app.EngineRunner', return_value=self.engine),
            patch('voz_local.app.Native', return_value=self.native),
            patch('voz_local.hotkeys.C.WinDLL', return_value=self.user),
            patch('voz_local.hotkeys.Hotkeys.set_mouse'),
            patch('voz_local.app.devices', return_value=[]),
        ]
        self.patches.append(patch('voz_local.loopback.list_outputs', return_value=[]))
        for p in self.patches:
            p.start()
            self.addCleanup(p.stop)
        self.w = Window(self.app, self.wav)
        self.addCleanup(self.close_window)
        self.w.hotkeys.timer.stop()
        self.w.tray.showMessage = Mock()
        self.pump(lambda: self.w.engine_ready, seconds=10)

    def pump(self, predicate, seconds=1):
        deadline = time.perf_counter() + seconds
        while time.perf_counter() < deadline:
            self.app.processEvents()
            if predicate():
                return
            time.sleep(0.005)
        self.assertTrue(predicate(), 'A condição não chegou dentro do prazo.')

    def close_window(self):
        # Funciona também na implementação antiga para reproduzir o defeito.
        self.w.closing = True
        self.w.close()
        if self.w.hotkeys:
            self.app.removeNativeEventFilter(self.w.hotkeys.filter)
        self.app.processEvents()
        destruir_janelas(self.app)

    def test_x_keeps_tray_worker_and_hotkey_alive(self):
        self.w.show()
        self.w.close()
        self.assertFalse(self.w.closing)
        self.assertFalse(self.w.isVisible())
        self.assertTrue(self.w.tray.isVisible())
        self.assertTrue(self.w.hotkeys.registered)
        self.engine.close.assert_not_called()
        # Exerce o mesmo adaptador Ctrl+Alt usado pela instalação, com estados falsos.
        h = self.w.hotkeys
        original = h.u

        class Keys:
            held = set()

            def GetAsyncKeyState(self, key):
                return -32768 if key in self.held else 0

            def RegisterHotKey(self, *args):
                return True

            def UnregisterHotKey(self, *args):
                return True

        keys = Keys()
        h.u = keys
        try:
            for at, held in [(0, set()), (1, {17, 162, 18, 164}), (1.2, {17, 162, 18, 164})]:
                keys.held = held
                with patch('voz_local.modifier_chord.time.monotonic', return_value=at):
                    h._poll()
            self.assertEqual(self.w.state, 'recording')
            keys.held = set()
            with patch('voz_local.modifier_chord.time.monotonic', return_value=2):
                h._poll()
            self.pump(lambda: self.w.state == 'idle')
            self.assertEqual(self.native.insert.call_count, 1)
        finally:
            h.u = original

    def test_x_notifies_only_once(self):
        self.w.show()
        self.w.close()
        self.w.show()
        self.w.close()
        self.assertEqual(self.w.tray.showMessage.call_count, 1)

    def test_tray_exit_releases_resources(self):
        action = next(a for a in self.w.tray.contextMenu().actions() if a.text() == 'Sair')
        action.trigger()
        self.assertTrue(self.w.closing)
        self.assertFalse(self.w.tray.isVisible())
        self.engine.close.assert_called()
        self.assertFalse(self.w.hotkeys.registered)

    def test_exit_request_waits_for_the_dictation(self):
        # É assim que o instalador fecha o app antes de trocar os arquivos.
        pedido = Path(self.temp.name) / 'sair.pedido'
        self.w.on_press()
        self.assertEqual(self.w.state, 'recording')
        pedido.write_text('instalador', encoding='utf-8')
        self.w.quit_request()
        self.assertFalse(self.w.closing)
        self.assertTrue(pedido.exists())
        self.w.cancel()
        self.pump(lambda: self.w.closing, seconds=3)
        self.assertFalse(pedido.exists())
        self.engine.close.assert_called()

    def test_file_mode_never_touches_the_keyboard(self):
        # O teste com arquivo roda ao lado de quem está usando o computador.
        self.user.reset_mock()
        janela = Window(self.app, self.wav, atalhos=False)
        janela.tray.showMessage = Mock()
        self.pump(lambda: janela.engine_ready, seconds=10)
        janela.on_press()
        self.assertEqual(janela.state, 'recording')
        janela.cancel()
        janela.closing = True
        janela.close()
        self.assertIsNone(janela.hotkeys)
        for nome in ('RegisterHotKey', 'SetWindowsHookExW', 'GetAsyncKeyState'):
            getattr(self.user, nome).assert_not_called()

    def test_file_mode_is_what_the_command_line_opens(self):
        for extra, esperado in ((['--test-wav', str(self.wav)], False), ([], True)):
            with (
                self.subTest(extra=extra),
                patch.object(sys, 'argv', ['voz-local', *extra]),
                patch('voz_local.app.QApplication'),
                patch('voz_local.app.theme.apply'),
                patch('voz_local.app.icon'),
                patch('voz_local.app.identificar_processo'),
                patch('voz_local.app.install_offline_guard'),
                patch('voz_local.reopen.serve_reopen'),
                patch('voz_local.app.Window', side_effect=SystemExit) as janela,
                self.assertRaises(SystemExit),
            ):
                main()
            self.assertIs(janela.call_args.kwargs['atalhos'], esperado)

    def test_model_warms_after_open(self):
        self.pump(lambda: any(c.kwargs.get('warm') for c in self.engine.run.call_args_list))
        self.pump(lambda: 'Pronto' in self.w.status.text())

    def test_cancel_while_recording_keeps_model_warm(self):
        self.w.begin(False)
        self.assertEqual(self.w.state, 'recording')
        self.w.cancel()
        self.assertTrue(self.w.engine_ready)
        self.engine.close.assert_not_called()
        self.assertEqual(self.w.state, 'idle')
        self.native.insert.assert_not_called()

    def test_cancel_while_processing_rewarms_without_new_capture(self):
        self.w.begin(False)
        self.w.state = 'processing'
        self.w.cancel()
        self.assertFalse(self.w.engine_ready)
        self.engine.close.assert_called()
        self.pump(lambda: self.w.engine_ready)
        self.assertGreaterEqual(sum(bool(c.kwargs.get('warm')) for c in self.engine.run.call_args_list), 2)
        self.assertEqual(self.w.state, 'idle')
        self.native.insert.assert_not_called()


if __name__ == '__main__':
    unittest.main()
