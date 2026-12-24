"""Controle imediato do texto ao vivo, com WAV e entrada nativa falsos."""

from unittest.mock import patch
import json
from pathlib import Path
from voz_local.core import Settings
from test_janela import JanelaBase


class LiveTextToggleTests(JanelaBase):
    def saved(self):
        return json.loads((Path(self.temp.name) / 'settings.json').read_text(encoding='utf-8'))

    def test_tray_toggle_persists_and_syncs_settings(self):
        self.w.live_text_action.trigger()
        self.assertFalse(self.w.settings.show_live_text)
        self.assertFalse(self.w.live_text.isChecked())
        self.assertFalse(self.w.overlay.show_live_text)
        self.assertFalse(self.w.hud_preview.overlay.show_live_text)
        self.assertFalse(self.saved()['show_live_text'])
        self.w.live_text_action.trigger()
        self.assertTrue(self.saved()['show_live_text'])
        self.assertTrue(self.w.live_text.isChecked())

    def test_checkbox_applies_immediately_without_other_pending_choices(self):
        self.w.device.setCurrentIndex(self.w.device.findData('cpu'))
        self.w.live_text.setChecked(False)
        saved = self.saved()
        self.assertFalse(saved['show_live_text'])
        self.assertEqual(saved['device'], 'cuda')
        self.assertFalse(saved['mouse_buttons'])
        self.assertFalse(self.w.live_text_action.isChecked())
        self.assertEqual(self.engine.closed, 0)

    def test_disabled_text_does_not_stop_animation_or_final_insertion(self):
        self.start()
        self.w.overlay.set_preview('Texto na tela', '')
        self.w.live_text_action.trigger()
        self.assertFalse(self.w.overlay._has_text())
        self.assertEqual(self.w.overlay.state, 'listening')
        self.assertEqual(self.w.state, 'recording')
        self.w.schedule_preview()
        self.assertEqual(self.engine.partial_calls(), [])
        self.w.on_release()
        self.pump(lambda: self.w.state == 'idle')
        self.assertEqual(self.inserted, ['Texto final completo.'])

    def test_delayed_preview_does_not_reappear_after_toggle_off_and_on(self):
        self.start()
        self.engine.hold.clear()
        self.w.schedule_preview()
        self.pump(lambda: self.engine.partials_running == 1)
        number, seq = self.w.gate.number, self.w.preview_seq
        self.w.live_text.setChecked(False)
        self.w.live_text.setChecked(True)
        self.w.partial_done(number, seq, 0.0, 'Prévia antiga')
        self.assertEqual(self.w.overlay.stable + self.w.overlay.tentative, '')
        self.engine.hold.set()
        self.pump(lambda: self.engine.partials_running == 0)
        self.w.schedule_preview()
        self.pump(lambda: not self.w.preview_busy)
        self.assertIn('Frase parcial', self.w.overlay.stable + self.w.overlay.tentative)

    def test_save_failure_restores_controls_and_previous_preference(self):
        with patch.object(Settings, 'save', side_effect=OSError('Falha simulada')):
            self.w.live_text_action.trigger()
        self.assertTrue(self.w.settings.show_live_text)
        self.assertTrue(self.w.live_text.isChecked())
        self.assertTrue(self.w.live_text_action.isChecked())
        self.assertTrue(self.w.overlay.show_live_text)
        self.assertIn('não alterada', self.w.status.text())


class LiveTextDisabledStartupTests(JanelaBase):
    def setUp(self):
        super().setUp(show_live_text=False)

    def test_disabled_text_hides_final_panel_after_successful_dictation(self):
        self.start()
        self.w.on_release()
        self.pump(lambda: self.w.state == 'idle')
        self.assertEqual(self.inserted, ['Texto final completo.'])
        self.assertEqual(self.w.overlay.state, 'done')
        self.assertEqual(self.w.overlay.final_text, 'Texto final completo.')
        self.assertFalse(self.w.overlay._has_text(), 'Texto desligado ainda mostra a faixa final do ditado.')

    def test_saved_disabled_preference_is_loaded_in_all_controls(self):
        self.assertFalse(self.w.live_text.isChecked())
        self.assertFalse(self.w.live_text_action.isChecked())
        self.assertFalse(self.w.overlay.show_live_text)
        self.assertFalse(self.w.hud_preview.overlay.show_live_text)
