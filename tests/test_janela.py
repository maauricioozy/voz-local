"""Janela de verdade: orbe, prévia e dicionário, com WAV injetado e inserção em memória.

Sem microfone, sem teclas reais e sem SendInput: Native e Hotkeys são substituídos.
"""

import os
import sys

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
import numpy as np
from PySide6.QtCore import QEvent, QObject, Signal, Qt
from PySide6.QtWidgets import QApplication
from voz_local.audio import Capture, write_wav
from voz_local.app import Window
from voz_local.core import Settings
from voz_local.native import Focus


class Keys(QObject):
    pressed = Signal()
    released = Signal()
    cancelled = Signal()
    toggled = Signal()
    toggle_down = Signal()
    hold_down = Signal()
    hold_up = Signal()
    paste_last = Signal()

    def set_mouse(self, value):
        self.mouse = value

    def __init__(self, app):
        super().__init__()
        self.registered = False
        self.cancel_enabled = False
        self.handsfree = None

    def set_handsfree(self, value):
        self.handsfree = value

    def register(self, *_):
        self.registered = True

    def register_paste(self, *_):
        pass

    def unregister_paste(self):
        pass

    def enable_cancel(self, value):
        self.cancel_enabled = value

    def close(self):
        self.registered = False


class FakeEngine:
    """Motor em memória: prévias podem ser seguradas para simular resposta atrasada."""

    def __init__(self):
        self.calls = []
        self.hold = threading.Event()
        self.hold.set()
        self.partial_text = 'Frase parcial'
        self.final_text = 'Texto final completo.'
        self.key = 'k'
        self.process = None
        self.closed = 0
        self.partials_running = 0

    def run(self, audio, settings, cancelled=None, warm=False, partial=False, prompt=None, segments=False):
        self.calls.append(
            {'warm': warm, 'partial': partial, 'prompt': prompt, 'n': 0 if audio is None else len(audio)}
        )
        if warm:
            return {'ok': True, 'warm': True, 'seconds': 0.01}
        if partial:
            self.partials_running += 1
            try:
                self.hold.wait(5)
                return {'ok': True, 'text': self.partial_text, 'seconds': 0.01}
            finally:
                self.partials_running -= 1
        return {'ok': True, 'text': self.final_text, 'asr_seconds': 0.01, 'cold': False}

    def close(self):
        self.closed += 1

    def busy(self):
        return False

    def partial_calls(self):
        return [c for c in self.calls if c['partial']]

    def final_calls(self):
        return [c for c in self.calls if not c['partial'] and not c['warm']]


def destruir_janelas(app):
    """Sem isto, cada teste deixa centenas de peças de tela vivas e atrasa os seguintes."""
    for janela in app.topLevelWidgets():
        if janela.parent() is None:
            janela.deleteLater()
    app.sendPostedEvents(None, QEvent.Type.DeferredDelete)


class JanelaBase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)

    def setUp(self, **settings):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.wav = Path(self.temp.name) / 'injetado.wav'
        t = np.arange(16000 * 4) / 16000
        write_wav(self.wav, (0.2 * np.sin(2 * np.pi * 220 * t)).astype(np.float32))
        self.engine = FakeEngine()
        self.native = Mock()
        self.native.error = ''
        self.native.focus.return_value = Focus(('memória',), True)
        self.native.start_watch.return_value = 1
        self.native.serial.return_value = 1
        self.native.modifiers_down.return_value = False
        self.inserted = []
        self.native.insert.side_effect = lambda text, *_: (self.inserted.append(text), len(text))[1]
        base = dict(
            metrics_enabled=False,
            modelo='manual',
            device='cuda',
            compute_type='float16',
            model_path=self.temp.name,
        )
        base.update(settings)
        base.setdefault('meeting_folder', str(Path(self.temp.name) / 'atas'))
        self.patches = [
            patch.dict(os.environ, VOZ_LOCAL_HOME=self.temp.name),
            patch('voz_local.app.Settings.load', return_value=Settings(**base)),
            patch('voz_local.app.EngineRunner', return_value=self.engine),
            patch('voz_local.app.Native', return_value=self.native),
            patch('voz_local.app.Hotkeys', Keys),
            patch('voz_local.app.devices', return_value=[]),
        ]
        if sys.platform == 'win32':
            self.patches.append(patch('voz_local.loopback.list_outputs', return_value=[]))
        for p in self.patches:
            p.start()
            self.addCleanup(p.stop)
        self.w = Window(self.app, self.wav)
        self.addCleanup(self.close_window)
        self.w.tray.showMessage = Mock()
        self.pump(lambda: self.w.engine_ready, seconds=10)

    def close_window(self):
        self.engine.hold.set()
        self.w.closing = True
        self.w.close()
        self.app.processEvents()
        destruir_janelas(self.app)

    def pump(self, predicate, seconds=2):
        deadline = time.perf_counter() + seconds
        while time.perf_counter() < deadline:
            self.app.processEvents()
            if predicate():
                return
            time.sleep(0.005)
        self.assertTrue(predicate(), 'A condição não chegou dentro do prazo.')

    def start(self):
        self.w.on_press()
        self.assertEqual(self.w.state, 'recording')
        self.w.capture.started_at -= 2.0  # 2 s de áudio já "falados" no WAV injetado
        self.w.next_preview = float('inf')  # prévias só quando o teste pedir

    def preview_once(self):
        before = len(self.engine.partial_calls())
        self.w.schedule_preview()
        self.pump(lambda: not self.w.preview_busy and len(self.engine.partial_calls()) > before)


class JanelaTests(JanelaBase):
    def slow_stop(self):
        original = self.w.capture.stop
        finished = threading.Event()

        def stop():
            finished.wait(2)
            return original()

        self.w.capture.stop = stop
        return finished

    def test_stop_keeps_interface_responsive_while_capture_finishes(self):
        from PySide6.QtCore import QTimer

        self.start()
        finished = self.slow_stop()
        heartbeat = []
        timer = QTimer()
        timer.timeout.connect(lambda: heartbeat.append(True))
        timer.start(10)
        try:
            self.w.stop()
            self.assertEqual(self.w.overlay.state, 'processing')
            self.pump(lambda: len(heartbeat) >= 3)
            self.assertTrue(self.w.capture_stopping)
            self.assertEqual(self.engine.final_calls(), [])
        finally:
            timer.stop()
            finished.set()
        self.pump(lambda: self.w.state == 'idle')
        self.assertEqual(self.inserted, ['Texto final completo.'])

    def test_cancel_during_capture_stop_blocks_late_audio_and_restart(self):
        self.start()
        finished = self.slow_stop()
        try:
            self.w.stop()
            self.w.cancel()
            self.w.on_press()
            self.assertEqual(self.w.state, 'idle')
            self.assertFalse(self.w.start_button.isEnabled())
            self.assertEqual(self.engine.closed, 0)
        finally:
            finished.set()
        self.pump(lambda: not self.w.capture_stopping)
        self.assertEqual(self.engine.final_calls(), [])
        self.assertEqual(self.inserted, [])
        self.assertIsNone(self.w.last_audio)
        self.assertTrue(self.w.start_button.isEnabled())

    def test_capture_stop_failure_is_recoverable(self):
        self.start()
        self.w.capture.stop = Mock(side_effect=RuntimeError('Dispositivo indisponível'))
        self.w.stop()
        self.pump(lambda: self.w.state == 'idle')
        self.assertIn('Falha ao finalizar captura', self.w.status.text())
        self.assertFalse(self.w.capture_stopping)
        self.assertEqual(self.engine.final_calls(), [])

    def test_old_indicator_replaced_by_orb(self):
        from voz_local.overlay import VoiceOverlay

        self.assertIsInstance(self.w.overlay, VoiceOverlay)
        self.start()
        self.assertEqual(self.w.overlay.state, 'listening')

    def test_preview_is_visual_only_and_final_inserted_once(self):
        self.start()
        self.preview_once()
        self.preview_once()
        self.assertEqual(self.w.overlay.stable, 'Frase parcial')
        self.native.insert.assert_not_called()
        self.w.on_release()
        self.pump(lambda: self.w.state == 'idle')
        self.assertEqual(self.inserted, ['Texto final completo.'])
        self.assertEqual(self.w.overlay.state, 'done')
        self.assertEqual(
            self.w.overlay.final_text, 'Texto final completo.'
        )  # o painel termina com o que entrou
        self.assertEqual(len(self.engine.final_calls()), 1)
        # Final usa o áudio inteiro, não a janela da prévia.
        self.assertEqual(self.engine.final_calls()[0]['n'], 16000 * 4)

    def test_late_preview_after_release_is_discarded(self):
        self.start()
        self.engine.hold.clear()
        self.w.schedule_preview()
        self.pump(lambda: self.engine.partials_running == 1)
        self.w.on_release()
        self.pump(lambda: self.w.state == 'idle')
        self.engine.hold.set()
        self.pump(lambda: self.engine.partials_running == 0)
        for _ in range(20):
            self.app.processEvents()
            time.sleep(0.005)
        self.assertEqual(self.w.preview.stable + self.w.preview.tentative, '')
        self.assertEqual(self.inserted, ['Texto final completo.'])

    def test_late_preview_after_cancel_is_discarded(self):
        self.start()
        self.engine.hold.clear()
        self.w.schedule_preview()
        self.pump(lambda: self.engine.partials_running == 1)
        self.w.hotkeys.cancelled.emit()
        self.assertEqual(self.w.overlay.state, 'cancelled')
        self.engine.hold.set()
        self.pump(lambda: self.engine.partials_running == 0)
        for _ in range(20):
            self.app.processEvents()
            time.sleep(0.005)
        self.assertEqual(self.w.preview.tentative, '')
        self.assertEqual(self.inserted, [])
        self.assertEqual(self.engine.closed, 0)  # Esc durante a fala não derruba o modelo

    def test_late_preview_does_not_leak_into_next_session(self):
        self.start()
        self.engine.hold.clear()
        self.w.schedule_preview()
        self.pump(lambda: self.engine.partials_running == 1)
        self.w.on_release()
        self.pump(lambda: self.w.state == 'idle')
        self.start()  # sessão 2
        self.engine.hold.set()
        self.pump(lambda: self.engine.partials_running == 0)
        for _ in range(20):
            self.app.processEvents()
            time.sleep(0.005)
        self.assertEqual(self.w.overlay.stable + self.w.overlay.tentative, '')
        self.w.on_release()
        self.pump(lambda: self.w.state == 'idle')
        self.assertEqual(self.inserted, ['Texto final completo.'] * 2)

    def test_single_preview_at_a_time(self):
        self.start()
        self.engine.hold.clear()
        for _ in range(5):
            self.w.schedule_preview()
        self.pump(lambda: self.engine.partials_running == 1)
        self.assertEqual(len(self.engine.partial_calls()), 1)
        self.engine.hold.set()

    def test_preview_window_limited_to_28s(self):
        long = Path(self.temp.name) / 'longo.wav'
        write_wav(long, (0.2 * np.sin(np.arange(16000 * 30) / 9)).astype(np.float32))
        self.w.capture.path = long
        self.start()
        self.w.capture.started_at -= 30
        self.preview_once()
        self.assertEqual(self.engine.partial_calls()[-1]['n'], 16000 * 28)

    def test_esc_goes_to_cancelled_state(self):
        self.start()
        self.w.hotkeys.cancelled.emit()
        self.assertEqual((self.w.state, self.w.overlay.state), ('idle', 'cancelled'))
        self.native.insert.assert_not_called()

    def test_live_text_off_keeps_orb_without_previews(self):
        self.w.settings.show_live_text = False
        self.start()
        self.w.schedule_preview()
        self.assertEqual(self.engine.partial_calls(), [])
        self.assertEqual(self.w.overlay.state, 'listening')

    def test_dictionary_corrects_final_and_same_hint_everywhere(self):
        self.w.dictionary.add('Gemini', ['Jeminai'], favorite=True)
        self.engine.final_text = 'Testei o jeminai hoje.'
        self.start()
        self.preview_once()
        self.w.on_release()
        self.pump(lambda: self.w.state == 'idle')
        self.assertEqual(self.inserted, ['Testei o Gemini hoje.'])
        partial_prompt = self.engine.partial_calls()[0]['prompt']
        final_prompt = self.engine.final_calls()[0]['prompt']
        self.assertEqual(partial_prompt, final_prompt)
        self.assertTrue(final_prompt.startswith('Gemini'))
        self.pump(lambda: self.w.dictionary.find('Gemini').uses == 1)

    def test_dictionary_works_with_cleanup_off(self):
        self.assertFalse(self.w.settings.cleanup)
        self.w.dictionary.add('Cloudflare', ['cloud flare'])
        self.engine.final_text = 'O DNS está na cloud flare.'
        self.start()
        self.w.on_release()
        self.pump(lambda: self.w.state == 'idle')
        self.assertEqual(self.inserted, ['O DNS está na Cloudflare.'])

    def test_negation_and_value_survive_final(self):
        self.w.dictionary.add('Cloudflare', ['cloud flare'])
        self.engine.final_text = 'Não autorizei R$ 1.500,00.'
        self.start()
        self.w.on_release()
        self.pump(lambda: self.w.state == 'idle')
        self.assertEqual(self.inserted, ['Não autorizei R$ 1.500,00.'])

    def test_focus_change_blocks_insert_and_copies_with_notice(self):
        self.start()
        self.native.serial.return_value = 2  # outro campo ganhou o foco
        self.native.focus.return_value = Focus(('outro campo',), True)
        self.w.tick()
        self.w.on_release()
        self.pump(lambda: self.w.state == 'idle')
        self.assertEqual(self.inserted, [])
        self.assertEqual(self.w.overlay.state, 'notice')
        self.assertIn('Ctrl+V', self.w.overlay.message)
        self.assertEqual(self.app.clipboard().text(), 'Texto final completo.')
        self.assertEqual(self.w.text_box.toPlainText(), 'Texto final completo.')

    def test_focus_event_back_to_same_field_still_inserts(self):
        # Chrome e Electron disparam foco sem a pessoa sair do campo: o mesmo campo exato segue valendo.
        self.start()
        self.native.serial.return_value = 2
        self.w.tick()
        self.w.on_release()
        self.pump(lambda: self.w.state == 'idle')
        self.assertEqual(self.inserted, ['Texto final completo.'])

    def test_provisional_container_becomes_field_while_recording(self):
        # Primeiro instante do Chromium: contêiner sem campo; logo depois o editor real, na mesma janela.
        self.native.focus.return_value = Focus((7, 1), False, 'Editor gravável não confirmado.')
        self.start()
        self.native.focus.return_value = Focus((7, 1, (9,)), True)
        self.w.tick()
        self.w.on_release()
        self.pump(lambda: self.w.state == 'idle')
        self.assertEqual(self.inserted, ['Texto final completo.'])

    def test_provisional_container_in_other_window_is_not_adopted(self):
        self.native.focus.return_value = Focus((7, 1), False, 'Editor gravável não confirmado.')
        self.start()
        self.native.focus.return_value = Focus((8, 1, (9,)), True)
        self.w.tick()
        self.w.on_release()
        self.pump(lambda: self.w.state == 'idle')
        self.assertEqual(self.inserted, [])
        self.assertIn('Não encontrei campo', self.w.overlay.message)

    def test_no_text_field_copies_and_warns(self):
        self.native.focus.return_value = Focus(('área de trabalho',), False, 'Nenhum campo.')
        self.start()
        self.w.on_release()
        self.pump(lambda: self.w.state == 'idle')
        self.assertEqual(self.inserted, [])
        self.assertIn('Não encontrei campo', self.w.overlay.message)
        self.assertEqual(self.app.clipboard().text(), 'Texto final completo.')

    def test_successful_insert_keeps_clipboard(self):
        self.app.clipboard().setText('conteúdo anterior')
        self.start()
        self.w.on_release()
        self.pump(lambda: self.w.state == 'idle')
        self.assertEqual(self.app.clipboard().text(), 'conteúdo anterior')

    def test_appearance_previewed_before_applying(self):
        import json

        settings_file = Path(self.temp.name) / 'settings.json'
        self.assertFalse(self.w.appearance_apply.isEnabled())
        self.w.hud_style.setCurrentIndex(self.w.hud_style.findData('reator'))
        self.w.hud_color.setCurrentIndex(self.w.hud_color.findData('verde'))
        self.w.hud_size.setCurrentIndex(self.w.hud_size.findData('grande'))
        # Só a pré-visualização muda; o ditado e o arquivo continuam como estavam.
        self.assertEqual(self.w.hud_preview.overlay.style_name, 'reator')
        self.assertEqual((self.w.overlay.style_name, self.w.overlay.palette_name), ('ondas', 'ciano'))
        self.assertFalse(
            settings_file.exists()
            and json.loads(settings_file.read_text(encoding='utf-8')).get('hud_style') == 'reator'
        )
        self.assertTrue(self.w.appearance_apply.isEnabled())
        self.w.test_appearance()
        self.assertEqual(self.w.demo.overlay.style_name, 'reator')
        self.w.close_demo()
        self.w.discard_appearance()
        self.assertEqual(
            (self.w.hud_style.currentData(), self.w.hud_preview.overlay.style_name), ('ondas', 'ondas')
        )
        self.assertFalse(self.w.appearance_apply.isEnabled())
        self.w.hud_style.setCurrentIndex(self.w.hud_style.findData('reator'))
        self.w.apply_appearance()
        self.assertEqual(self.w.overlay.style_name, 'reator')
        self.assertEqual(json.loads(settings_file.read_text(encoding='utf-8'))['hud_style'], 'reator')
        self.assertFalse(self.w.appearance_apply.isEnabled())

    def test_preview_uses_same_cleanup_and_dictionary_as_final(self):
        self.w.dictionary.add('Cloudflare', ['cloud flare'])
        self.w.settings.cleanup = True
        self.w.settings.remove_fillers = True
        self.engine.partial_text = 'hum, o DNS está na cloud flare'
        self.start()
        self.preview_once()
        self.preview_once()
        self.assertEqual(self.w.overlay.stable, 'o DNS está na Cloudflare')

    def test_scrolling_over_combo_does_not_change_it(self):
        from PySide6.QtCore import QPoint, QPointF
        from PySide6.QtGui import QWheelEvent

        combo = self.w.modelo_modo
        before = combo.currentData()
        event = QWheelEvent(
            QPointF(5, 5),
            QPointF(5, 5),
            QPoint(0, 0),
            QPoint(0, -120),
            Qt.MouseButton.NoButton,
            Qt.KeyboardModifier.NoModifier,
            Qt.ScrollPhase.NoScrollPhase,
            False,
        )
        QApplication.sendEvent(combo, event)
        self.assertEqual(combo.currentData(), before)
        self.assertEqual(combo.focusPolicy(), Qt.FocusPolicy.StrongFocus)

    def test_password_field_is_never_copied(self):
        self.app.clipboard().setText('anterior')
        self.native.focus.return_value = Focus(('senha',), False, 'Campo protegido.')
        self.start()
        self.w.on_release()
        self.pump(lambda: self.w.state == 'idle')
        self.assertEqual(self.app.clipboard().text(), 'anterior')
        self.assertEqual(self.w.overlay.state, 'error')

    def test_copy_on_fail_off_shows_error(self):
        self.w.settings.copy_on_fail = False
        self.native.focus.return_value = Focus(('área de trabalho',), False, 'Nenhum campo.')
        self.start()
        self.w.on_release()
        self.pump(lambda: self.w.state == 'idle')
        self.assertEqual(self.w.overlay.state, 'error')

    def test_partial_insertion_error_keeps_text(self):
        from voz_local.native import PartialInsertion

        def boom(*_):
            raise PartialInsertion(4)

        self.native.insert.side_effect = boom
        self.start()
        self.w.on_release()
        self.pump(lambda: self.w.state == 'idle')
        self.assertEqual(self.w.overlay.state, 'error')
        self.assertIn('interrompida', self.w.overlay.message)
        self.assertEqual(self.w.text_box.toPlainText(), 'Texto final completo.')

    def test_suggestion_from_edit_needs_confirmation(self):
        self.engine.final_text = 'Reunião com a ivonete amanhã.'
        self.start()
        self.w.on_release()
        self.pump(lambda: self.w.state == 'idle')
        self.w.text_box.setPlainText('Reunião com a Ivonete amanhã.')
        self.w.copy()
        self.assertFalse(self.w.suggest_bar.isHidden())
        self.assertIsNone(self.w.dictionary.find('Ivonete'))  # nada entra sem aceitar
        self.w.accept_suggestion()
        self.assertEqual(self.w.dictionary.find('Ivonete').origin, 'sugerido')


class HandsfreeFlowTests(JanelaBase):
    """Toque para começar, toque para terminar, sem segurar nada."""

    def test_tap_starts_and_tap_finishes_with_single_insert(self):
        self.assertTrue(self.w.hotkeys.handsfree)
        self.w.hotkeys.toggle_down.emit()
        self.w.hotkeys.toggled.emit()
        self.assertEqual((self.w.state, self.w.overlay.state), ('recording', 'listening'))
        self.assertIn('mãos livres', self.w.status.text())
        self.w.hotkeys.toggled.emit()
        self.pump(lambda: self.w.state == 'idle')
        self.assertEqual(self.inserted, ['Texto final completo.'])

    def test_origin_read_when_keys_go_down(self):
        self.w.hotkeys.toggle_down.emit()
        self.native.focus.return_value = Focus(('menu Iniciar',), True)  # janela que surgiu depois
        self.w.hotkeys.toggled.emit()
        self.assertEqual(self.w.origin.token, ('memória',))
        self.w.hotkeys.cancelled.emit()

    def test_esc_cancels_handsfree(self):
        self.w.hotkeys.toggle_down.emit()
        self.w.hotkeys.toggled.emit()
        self.w.hotkeys.cancelled.emit()
        self.assertEqual((self.w.state, self.w.overlay.state), ('idle', 'cancelled'))
        self.assertEqual(self.inserted, [])

    def test_mouse4_hold_to_talk(self):
        self.assertFalse(self.w.hotkeys.mouse)  # opção desligada até a pessoa marcar
        self.w.mouse_box.setChecked(True)
        self.pump(lambda: self.w.hotkeys.mouse and self.w.engine_ready)
        self.w.hotkeys.hold_down.emit()
        self.assertEqual(self.w.state, 'recording')
        self.w.hotkeys.hold_up.emit()
        self.pump(lambda: self.w.state == 'idle')
        self.assertEqual(self.inserted, ['Texto final completo.'])

    def test_mouse4_release_does_not_stop_handsfree_session(self):
        self.w.hotkeys.toggle_down.emit()
        self.w.hotkeys.toggled.emit()
        self.w.hotkeys.hold_down.emit()
        self.w.hotkeys.hold_up.emit()
        self.assertEqual(self.w.state, 'recording')
        self.w.hotkeys.toggled.emit()
        self.pump(lambda: self.w.state == 'idle')

    def test_tap_while_processing_is_ignored(self):
        self.w.hotkeys.toggled.emit()
        self.w.state = 'processing'
        self.w.hotkeys.toggled.emit()
        self.assertEqual(self.w.state, 'processing')
        self.w.state = 'recording'
        self.w.cancel()


@unittest.skipUnless(sys.platform == 'win32', 'Atalho global de colar último, exclusivo do Windows')
class PasteLastFlowTests(JanelaBase):
    def dictate(self):
        self.start()
        self.w.on_release()
        self.pump(lambda: self.w.state == 'idle')

    def test_hotkey_reinserts_last_dictation(self):
        self.dictate()
        self.w.hotkeys.paste_last.emit()
        self.assertEqual(self.inserted, ['Texto final completo.', 'Texto final completo.'])

    def test_waits_for_modifiers_to_be_released(self):
        self.w.text = 'Último texto'
        self.native.modifiers_down.side_effect = [True, True, True, False]
        self.w.hotkeys.paste_last.emit()
        self.assertEqual(self.inserted, [])
        self.pump(lambda: len(self.inserted) == 1)
        self.assertEqual(self.inserted, ['Último texto'])

    def test_without_previous_text(self):
        self.w.hotkeys.paste_last.emit()
        self.native.insert.assert_not_called()
        self.assertIn('Ainda não há texto', self.w.status.text())

    def test_while_recording_ignored(self):
        self.w.text = 'Último texto'
        self.start()
        self.w.hotkeys.paste_last.emit()
        self.native.insert.assert_not_called()
        self.w.cancel()

    def test_noneditable_target_copies_with_notice(self):
        self.w.text = 'Último texto'
        self.native.insert.side_effect = PermissionError('Campo não editável')
        self.native.focus.return_value = Focus(('memória',), False)
        self.w.hotkeys.paste_last.emit()
        self.assertEqual(self.app.clipboard().text(), 'Último texto')
        self.assertEqual(self.w.overlay.state, 'notice')

    def test_password_never_copied(self):
        self.app.clipboard().setText('Área de transferência preservada')
        self.w.text = 'Último texto'
        self.native.insert.side_effect = PermissionError('Campo protegido.')
        self.native.focus.return_value = Focus(('memória',), False, 'Campo protegido.')
        self.w.hotkeys.paste_last.emit()
        self.assertEqual(self.app.clipboard().text(), 'Área de transferência preservada')
        self.assertEqual(self.w.overlay.state, 'error')

    def test_modifier_timeout_does_not_insert_or_copy(self):
        self.app.clipboard().setText('Área de transferência preservada')
        self.native.modifiers_down.return_value = True
        self.w.paste_text('Último texto', self.native.focus(), tries=50)
        self.native.insert.assert_not_called()
        self.assertEqual(self.app.clipboard().text(), 'Área de transferência preservada')
        self.assertEqual(self.w.overlay.state, 'error')


class HistoryFlowTests(JanelaBase):
    def dictate(self):
        self.start()
        self.w.on_release()
        self.pump(lambda: self.w.state == 'idle')

    def test_history_disabled_keeps_session_only(self):
        self.assertFalse(self.w.settings.history_enabled)
        self.engine.final_text = 'Reunião de hoje.'
        self.dictate()
        self.assertFalse((Path(self.temp.name) / 'history.json').exists())
        self.assertEqual(self.w.recent[0]['text'], 'Reunião de hoje.')
        self.assertEqual(len(self.w.rows_for_history('REUNIAO')), 1)
        self.assertEqual(self.w.rows_for_history('reuniao de ontem'), [])

    def test_recent_history_limited_to_twenty(self):
        for i in range(25):
            self.w.raw = self.w.text = str(i)
            self.w.pending = True
            self.w.settings.auto_insert = False
            self.w.deliver()
        self.assertEqual(len(self.w.recent), 20)
        self.assertEqual(self.w.recent[0]['text'], '24')
        self.assertEqual(self.w.recent[-1]['text'], '5')

    def test_copy_history_uses_selected_complete_text(self):
        self.engine.final_text = 'Texto completo da sessão.'
        self.dictate()
        self.w.copy_history()
        self.assertEqual(self.app.clipboard().text(), 'Texto completo da sessão.')

    def test_paste_history_uses_previous_app(self):
        self.engine.final_text = 'Texto do histórico.'
        self.dictate()
        self.inserted.clear()
        self.native.insert.reset_mock()
        self.w.paste_history()
        self.pump(lambda: len(self.inserted) == 1)
        self.native.insert.assert_called_once()
        self.assertEqual(self.inserted, ['Texto do histórico.'])
        self.assertFalse(self.w.isVisible())


class MeetingNavigationTests(JanelaBase):
    def test_recording_pill_selects_meetings_after_tabs_shift(self):
        from PySide6.QtWidgets import QWidget

        self.w.tabs.insertTab(1, QWidget(), 'Aba de teste')
        with patch.object(self.w, 'reveal'):
            self.w.rec_pill.open_clicked.emit()
        self.assertEqual(self.w.tabs.tabText(self.w.tabs.currentIndex()), 'Reuniões')


class SnippetFlowTests(JanelaBase):
    def test_entire_trigger_inserts_registered_text(self):
        self.w.settings.snippets = {'meu email': 'ana@exemplo.com'}
        self.engine.final_text = 'Meu e-mail.'
        self.start()
        self.w.on_release()
        self.pump(lambda: self.w.state == 'idle')
        self.assertEqual(self.inserted, ['ana@exemplo.com'])
        self.assertEqual(self.w.last_metrics['cleanup_seconds'], 0.0)

    def test_snippet_precedes_commands(self):
        self.w.settings.spoken_commands = True
        self.w.settings.snippets = {'vírgula': 'X'}
        self.engine.final_text = 'vírgula'
        self.start()
        self.w.on_release()
        self.pump(lambda: self.w.state == 'idle')
        self.assertEqual(self.inserted, ['X'])


class CaptureTailTests(unittest.TestCase):
    def test_tail_reads_only_last_blocks(self):
        class Counting(list):
            reads = 0

            def __getitem__(self, i):
                Counting.reads += 1
                return list.__getitem__(self, i)

        c = Capture()
        c.rate = 16000
        c.chunks = Counting(np.full(480, i, np.float32) for i in range(1000))
        c.samples = 480 * 1000
        audio, start = c.tail(0.06)
        self.assertEqual(len(audio), 960)
        self.assertLessEqual(Counting.reads, 3)
        self.assertAlmostEqual(start, (480 * 1000 - 960) / 16000)
        self.assertTrue((audio[-480:] == 999).all())


if __name__ == '__main__':
    unittest.main()
