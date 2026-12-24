"""Ganho de voz baixa, estatísticas e teste do microfone, com WAV e dispositivos simulados, sem microfone, rede ou entrada real."""

import dataclasses
import datetime as dt
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
import numpy as np
from voz_local.audio import boost_quiet
from voz_local.core import Settings, LocalStore, atomic_json
from voz_local.engines import EngineRunner
from test_janela import JanelaBase


class WhisperTests(unittest.TestCase):
    def test_quiet_voice_reaches_target_without_changing_capture(self):
        audio = np.array([0.01, -0.02, 0.0], dtype=np.float32)
        original = audio.copy()
        result = boost_quiet(audio)
        self.assertAlmostEqual(float(np.max(np.abs(result))), 10 ** (-3 / 20), places=6)
        np.testing.assert_array_equal(audio, original)
        self.assertEqual(result.dtype, np.float32)

    def test_normal_voice_and_silence_have_no_gain(self):
        for peak in (0, 0.0007, 0.1, 0.5, 1):
            audio = np.full(16000, peak, dtype=np.float32)
            self.assertIs(boost_quiet(audio), audio)

    def test_silence_guard_runs_before_gain(self):
        with tempfile.TemporaryDirectory():
            engine = EngineRunner()
            with patch('voz_local.engines.boost_quiet') as gain:
                result = engine.run(np.full(16000, 0.0007, dtype=np.float32), Settings())
            self.assertTrue(result['silence'])
            gain.assert_not_called()
            self.assertIsNone(engine.process)

    def request_audio(self, **options):
        with tempfile.TemporaryDirectory():
            engine = EngineRunner()
            engine.process = Mock(pid=os.getpid())
            engine.connection = Mock()
            engine.connection.poll.return_value = True
            engine.connection.recv.return_value = {'ok': True, 'text': 'Teste.'}
            sampler = Mock()
            sampler.result.return_value = {'rss_peak_mb': 0}
            audio = np.full(16000, 0.01, dtype=np.float32)
            enabled = options.pop('enabled', True)
            with patch.object(engine, '_ensure'), patch('voz_local.resources.Sampler', return_value=sampler):
                engine.run(audio, Settings(whisper_boost=enabled), **options)
            sent = engine.connection.send.call_args.args[0]
            self.assertAlmostEqual(float(audio.max()), 0.01, places=6)
            return sent['audio']

    def test_gain_reaches_final_and_preview(self):
        for options in ({}, {'partial': True}):
            self.assertAlmostEqual(float(self.request_audio(**options).max()), 10 ** (-3 / 20), places=6)

    def test_disabled_gain_and_meetings_preserve_levels(self):
        for options in ({'enabled': False}, {'segments': True}):
            self.assertAlmostEqual(float(self.request_audio(**options).max()), 0.01, places=6)

    def test_gain_preference_does_not_reload_model(self):
        self.assertEqual(
            EngineRunner.key_for(Settings()), EngineRunner.key_for(Settings(whisper_boost=False))
        )
        with self.assertRaises(ValueError):
            Settings(whisper_boost='sim').validate()


class StatisticsTests(unittest.TestCase):
    def test_week_boundaries_and_weighted_rate_with_old_records(self):
        now = dt.datetime(2026, 10, 5, 12, tzinfo=dt.timezone(dt.timedelta(hours=-3)))
        with tempfile.TemporaryDirectory() as temp:
            store = LocalStore(Path(temp))
            rows = [
                {'at': '2026-10-05T03:00:00+00:00', 'words': 60, 'audio_seconds': 30},
                {'at': '2026-10-05T14:00:00+00:00', 'words': 30, 'audio_seconds': 30},
                {'at': '2026-10-05T10:00:00+00:00', 'audio_seconds': 10},
                {'at': '2026-10-05T02:59:59+00:00', 'words': 999, 'audio_seconds': 10},
                {'at': '2026-10-05T16:00:00+00:00', 'words': 999, 'audio_seconds': 10},
                {'at': '2026-10-05T13:00:00+00:00', 'words': 0, 'audio_seconds': 1, 'outcome': 'empty'},
                {'at': 'inválida', 'words': 9, 'audio_seconds': 1},
            ]
            atomic_json(store.root / 'metrics.json', rows)
            self.assertEqual(
                store.week_stats(now), {'words': 90, 'dictations': 3, 'words_per_minute': 90.0, 'legacy': 1}
            )

    def test_word_counts_are_numbers_without_content_or_history(self):
        with tempfile.TemporaryDirectory() as temp:
            store = LocalStore(Path(temp))
            store.add('Original privado', 'Não envie a mensagem.', {'audio_seconds': 2}, Settings())
            path = store.root / 'metrics.json'
            rows = json.loads(path.read_text(encoding='utf-8'))
            self.assertEqual(rows[0]['words'], 4)
            self.assertNotIn('privado', path.read_text(encoding='utf-8'))
            self.assertNotIn('mensagem', path.read_text(encoding='utf-8'))
            self.assertFalse((store.root / 'history.json').exists())
            self.assertEqual(store.week_stats()['words_per_minute'], 120.0)
            store.delete_metrics()
            self.assertEqual(store.week_stats()['words'], 0)

    def test_metrics_disabled_creates_no_file(self):
        with tempfile.TemporaryDirectory() as temp:
            store = LocalStore(Path(temp))
            store.add('', 'Teste local', {'audio_seconds': 1}, Settings(metrics_enabled=False))
            self.assertFalse((store.root / 'metrics.json').exists())
            self.assertEqual(store.week_stats()['dictations'], 0)


class MeterTests(JanelaBase):
    def setUp(self):
        super().setUp()
        self.w.tabs.setCurrentIndex(self.w.tabs.indexOf(self.w.settings_page))

    def test_explicit_meter_uses_injected_wav_and_stop_discards_it(self):
        self.assertIsNone(self.w.meter_capture)
        with patch('voz_local.app.Capture') as real_capture:
            self.w.toggle_mic_test()
            capture = self.w.meter_capture
            capture.started_at -= 0.2
            self.w.mic_test_tick()
            self.assertGreater(self.w.mic_meter.value(), 0)
            self.w.toggle_mic_test()
        real_capture.assert_not_called()
        self.assertFalse(capture.running)
        self.assertIsNone(self.w.meter_capture)
        self.assertEqual(self.w.mic_meter.value(), 0)
        self.assertEqual(self.engine.final_calls(), [])
        self.native.insert.assert_not_called()

    def test_meter_ends_after_fifteen_seconds(self):
        self.w.toggle_mic_test()
        capture = self.w.meter_capture
        self.w.meter_started -= 16
        self.w.mic_test_tick()
        self.assertIsNone(self.w.meter_capture)
        self.assertFalse(capture.running)

    def test_changing_tabs_or_hiding_window_stops_meter(self):
        for hide in (False, True):
            self.w.show()
            self.w.tabs.setCurrentIndex(self.w.tabs.indexOf(self.w.settings_page))
            self.w.toggle_mic_test()
            capture = self.w.meter_capture
            if hide:
                self.w.hide()
            else:
                self.w.tabs.setCurrentIndex(0)
            self.assertFalse(capture.running)
            self.assertIsNone(self.w.meter_capture)

    def test_dictation_stops_meter_before_opening_capture(self):
        self.w.toggle_mic_test()
        capture = self.w.meter_capture
        self.w.begin(False)
        self.assertFalse(capture.running)
        self.assertIsNone(self.w.meter_capture)
        self.assertEqual(self.w.state, 'recording')
        self.w.cancel()

    def test_meter_cannot_start_during_dictation_or_meeting(self):
        self.w.begin(False)
        self.w.toggle_mic_test()
        self.assertIsNone(self.w.meter_capture)
        self.w.cancel()
        with patch.object(self.w, 'recorder', Mock(active=True)):
            self.w.toggle_mic_test()
            self.assertIsNone(self.w.meter_capture)

    def test_selected_microphone_and_close_release_stream(self):
        self.w.test_wav = None
        self.w.mic.addItem('Microfone de teste', 'microfone-teste')
        self.w.mic.setCurrentIndex(self.w.mic.count() - 1)
        capture = Mock()
        capture.limit.is_set.return_value = False
        with patch('voz_local.app.Capture', return_value=capture):
            self.w.toggle_mic_test()
        capture.start.assert_called_once_with('microfone-teste', 15)
        self.w.closing = True
        self.w.close()
        capture.abort.assert_called_once()

    def test_save_preserves_old_values_and_updates_gain(self):
        self.w.whisper_box.setChecked(False)
        with patch('voz_local.app.configure_startup'), patch.object(self.w, 'warm_model'):
            self.w.save()
        self.assertFalse(self.w.settings.whisper_boost)
        self.assertEqual(self.w.settings.paste_last_hotkey, 'alt+shift+v')
        self.assertEqual(self.w.settings.snippets, {})

    def test_stats_refresh_when_metrics_deleted(self):
        settings = dataclasses.replace(self.w.settings, metrics_enabled=True)
        self.w.store.add('', 'Um texto local.', {'audio_seconds': 2}, settings)
        self.w.refresh_stats()
        self.assertEqual(self.w.stats_words.text(), '3 palavras')
        self.w.delete_metrics()
        self.assertEqual(self.w.stats_words.text(), '0 palavras')


if __name__ == '__main__':
    unittest.main()
