import tempfile
import threading
import unittest
import importlib.util
from unittest.mock import patch
from pathlib import Path
import numpy as np
from voz_local.core import Settings
from voz_local.engines import EngineRunner, _worker


class PartialTests(unittest.TestCase):
    @unittest.skipUnless(
        importlib.util.find_spec('faster_whisper') is not None,
        'Motor faster-whisper não instalado nesta plataforma',
    )
    def test_partial_and_final_reuse_model_with_distinct_options(self):
        import dataclasses
        from types import SimpleNamespace

        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            (path / 'model.bin').touch()
            settings = Settings(model_path=temp, device='cuda', compute_type='float16')
            calls = []

            class Model:
                def transcribe(self, audio, **options):
                    calls.append(options)
                    return iter([SimpleNamespace(text='Frase local.', end=1.0)]), SimpleNamespace(
                        language='pt'
                    )

            class Connection:
                items = iter(
                    [
                        {'action': 'warm'},
                        {'action': 'partial', 'audio': np.ones(16000, dtype=np.float32)},
                        {'action': 'transcribe', 'audio': np.ones(16000, dtype=np.float32)},
                        {'action': 'quit'},
                    ]
                )
                results = []

                def recv(self):
                    return next(self.items)

                def send(self, result):
                    self.results.append(result)

                def close(self):
                    pass

            conn = Connection()
            with (
                patch('voz_local.engines.install_offline_guard'),
                patch('voz_local.engines.prepare_cuda'),
                patch('faster_whisper.WhisperModel', return_value=Model()) as ctor,
            ):
                _worker(conn, dataclasses.asdict(settings))
            self.assertEqual(ctor.call_count, 1)
            warm, partial, final = calls
            self.assertFalse(warm['vad_filter'])
            self.assertEqual(warm['max_new_tokens'], 1)
            self.assertEqual(partial['beam_size'], final['beam_size'])
            self.assertFalse(partial['vad_filter'])
            self.assertEqual(final['vad_parameters']['threshold'], 0.35)
            self.assertNotIn('without_timestamps', partial)
            self.assertFalse(partial['condition_on_previous_text'])
            self.assertEqual(final['beam_size'], 5)
            self.assertTrue(final['vad_filter'])
            self.assertEqual(partial['initial_prompt'], final['initial_prompt'])
            self.assertEqual(conn.results[1]['text'], 'Frase local.')
            self.assertEqual(conn.results[1]['cuts'], [(1.0, 2)])

    def test_busy_preview_is_skipped_not_queued(self):
        with tempfile.TemporaryDirectory():
            engine = EngineRunner()
            held = threading.Event()
            release = threading.Event()

            def occupy():
                with engine.lock:
                    held.set()
                    release.wait(2)

            thread = threading.Thread(target=occupy)
            thread.start()
            held.wait(1)
            try:
                self.assertIsNone(engine.run(np.ones(16000, dtype=np.float32), Settings(), partial=True))
            finally:
                release.set()
                thread.join()
            self.assertIsNone(engine.process)

    def test_last_600ms_silence_skips_worker(self):
        with tempfile.TemporaryDirectory():
            engine = EngineRunner()
            audio = np.r_[np.ones(16000, dtype=np.float32), np.zeros(9600, dtype=np.float32)]
            result = engine.run(audio, Settings(), partial=True)
            self.assertTrue(result['silence'])
            self.assertEqual(result['text'], '')
            self.assertIsNone(engine.process)

    def test_window_limit(self):
        with tempfile.TemporaryDirectory():
            engine = EngineRunner()
            with self.assertRaises(ValueError):
                engine.run(np.ones(28 * 16000 + 1, dtype=np.float32), Settings(), partial=True)


if __name__ == '__main__':
    unittest.main()
