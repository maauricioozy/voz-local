import json, tempfile, threading, unittest
from pathlib import Path
import numpy as np
from voz_local.core import Settings, parse_hotkey, SessionGate, clean_text, LocalStore, atomic_json
from voz_local.audio import write_wav, read_wav
from voz_local.engines import EngineRunner, Cancelled


class Tests(unittest.TestCase):
    def s(self, **kw):
        return Settings(device='cpu', compute_type='int8', **kw)

    def test_shortcuts(self):
        for x in ['ctrl+shift+space', 'alt+space', 'ctrl+f8', 'win+q']:
            parse_hotkey(x)

    def test_invalid_shortcuts(self):
        for x in ['space', 'ctrl+ctrl+space', 'ctrl++q', 'ctrl+a+b', 'win+windows+a']:
            with self.assertRaises(ValueError):
                parse_hotkey(x)

    def test_remote_denied(self):
        with self.assertRaises(ValueError):
            self.s(processing='remote').validate()

    def test_default_unchanged(self):
        raw = 'Não pause. É importante. Hum, eu vou, eu vou mandar amanhã, quer dizer, quinta.'
        self.assertEqual(clean_text(raw, self.s())[0], raw)

    def test_cleanup_preserves_negations(self):
        raw = 'Não pause. É importante. Eu vou, eu vou mandar amanhã, quer dizer, quinta.'
        self.assertEqual(clean_text(raw, self.s(cleanup=True, remove_fillers=True))[0], raw)

    def test_filler_explicit(self):
        self.assertEqual(
            clean_text('Hum, não envie.', self.s(cleanup=True, remove_fillers=True))[0], 'não envie.'
        )

    def test_commands_explicit(self):
        s = self.s(cleanup=True, spoken_commands=True)
        self.assertEqual(clean_text('Um. Comando novo parágrafo. Dois.', s)[0], 'Um.\n\nDois.')

    def test_plain_phrase_not_command(self):
        # sem prefixo, a opção ligada converte; por isso vem desligada
        self.assertEqual(
            clean_text('Um novo parágrafo é útil.', self.s(cleanup=True, spoken_commands=False))[0],
            'Um novo parágrafo é útil.',
        )

    def test_exact_replacement_no_cascade(self):
        s = self.s(cleanup=True, replacements={'teste': 'piloto', 'piloto': 'versão'})
        self.assertEqual(clean_text('teste, testei, piloto', s)[0], 'piloto, testei, versão')

    def test_cancel_invalidates_old(self):
        g = SessionGate()
        n = g.start()
        g.cancel()
        g.start()
        self.assertFalse(g.accepts(n))

    def test_generation_accepts_current(self):
        g = SessionGate()
        n = g.start()
        self.assertTrue(g.accepts(n))

    def test_history_optin(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)
            st = LocalStore(p)
            st.add('segredo', 'texto', {'audio_seconds': 1}, self.s())
            self.assertFalse((p / 'history.json').exists())

    def test_metrics_minimal(self):
        with tempfile.TemporaryDirectory() as d:
            st = LocalStore(Path(d))
            st.add('fala', 'fala', {'text': 'segredo', 'title': 'privado', 'asr_seconds': 1}, self.s())
            s = (Path(d) / 'metrics.json').read_text()
            self.assertNotIn('segredo', s)
            self.assertNotIn('privado', s)

    def test_history_delete(self):
        with tempfile.TemporaryDirectory() as d:
            st = LocalStore(Path(d))
            st.add('original', 'final', {}, self.s(history_enabled=True))
            self.assertEqual(st.history()[0]['text'], 'final')
            st.delete_history()
            self.assertEqual(st.history(), [])

    def test_atomic_utf8(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / 'a.json'
            atomic_json(p, {'a': 'João'})
            self.assertEqual(json.loads(p.read_text(encoding='utf-8'))['a'], 'João')

    def test_wav_roundtrip(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / 'a.wav'
            x = np.sin(np.arange(16000) / 20).astype(np.float32) * 0.3
            write_wav(p, x)
            np.testing.assert_allclose(read_wav(p), x, atol=0.00005)

    def test_silence(self):
        with tempfile.TemporaryDirectory():
            e = EngineRunner()
            self.assertEqual(e.run(np.zeros(16000, dtype=np.float32), self.s())['text'], '')
            e.close()

    def test_short_audio_rejected(self):
        with tempfile.TemporaryDirectory():
            with self.assertRaises(ValueError):
                EngineRunner().run(np.zeros(20, dtype=np.float32), self.s())

    def test_precancel(self):
        with tempfile.TemporaryDirectory():
            e = threading.Event()
            e.set()
            with self.assertRaises(Cancelled):
                EngineRunner().run(np.ones(16000, dtype=np.float32), self.s(), e)

    def test_settings_roundtrip(self):
        with tempfile.TemporaryDirectory() as d:
            s = self.s(vocabulary=['Otávio', 'João'])
            s.save(Path(d))
            self.assertEqual(Settings.load(Path(d)).vocabulary, s.vocabulary)


if __name__ == '__main__':
    unittest.main()
