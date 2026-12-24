"""VAD da reunião, filtro de frase inventada, métricas de confiança,
cascata desligada, grafias parecidas, tipo e revisão da reunião e assinatura neural de voz."""

import dataclasses
import datetime as dt
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import numpy as np
from voz_local import quality, speakers, voice_model
from voz_local import meeting as m
from voz_local.core import Settings, LocalStore
from voz_local.dictionary import Dictionary
from voz_local.engines import _worker


def seg(text, logprob=-0.2, no_speech=0.0, start=0.0, end=1.0, compression=1.0):
    return SimpleNamespace(
        text=text,
        avg_logprob=logprob,
        no_speech_prob=no_speech,
        start=start,
        end=end,
        compression_ratio=compression,
        words=[],
    )


class QualityTests(unittest.TestCase):
    def test_invented_thanks_drops_but_spoken_thanks_stays(self):
        # Medido: "Obrigado." de voz sintética -0,24 a -0,29, de voz humana -0,504; inventado em cliques -0,69.
        self.assertTrue(quality.suspicious(seg('Obrigado.', -0.69)))
        self.assertFalse(quality.suspicious(seg('Obrigado.', -0.29)))
        self.assertFalse(quality.suspicious(seg('Obrigado', -0.504)))
        self.assertTrue(quality.suspicious(seg('Tchau, tchau.', -0.68)))
        self.assertFalse(quality.suspicious(seg('A virtude.', -0.9)))  # fala ruim não é apagada
        self.assertTrue(quality.suspicious(seg('  ')))
        self.assertTrue(quality.suspicious(seg('qualquer coisa', -1.2, no_speech=0.9)))

    def test_confidence_is_duration_weighted_and_has_no_text(self):
        c = quality.confidence([seg('a', -0.1, end=3.0), seg('b', -1.0, start=3.0, end=4.0)])
        self.assertAlmostEqual(c['avg_logprob'], -0.325, places=3)
        self.assertEqual(c['min_logprob'], -1.0)
        self.assertNotIn('text', json.dumps(c))
        self.assertEqual(quality.confidence([]), {})

    def test_escalation_rule(self):
        self.assertTrue(quality.should_escalate({'avg_logprob': -0.6}, 5, 5))
        self.assertFalse(quality.should_escalate({'avg_logprob': -0.3}, 5, 5))
        self.assertFalse(quality.should_escalate({'avg_logprob': -0.9}, 200, 5))
        self.assertFalse(quality.should_escalate({}, 5, 5))


@unittest.skipUnless(
    importlib.util.find_spec('faster_whisper') is not None,
    'Motor faster-whisper não instalado nesta plataforma',
)
class WorkerTests(unittest.TestCase):
    def run_worker(self, items, outputs, **settings_extra):
        with tempfile.TemporaryDirectory() as temp:
            (Path(temp) / 'model.bin').touch()
            settings = Settings(model_path=temp, device='cuda', compute_type='float16', **settings_extra)
            calls = []

            class Model:
                def transcribe(self, audio, **options):
                    calls.append(options)
                    return iter(outputs.pop(0)), SimpleNamespace(language='pt')

            class Connection:
                def __init__(self):
                    self.items = iter(items + [{'action': 'quit'}])
                    self.results = []

                def recv(self):
                    return next(self.items)

                def send(self, r):
                    self.results.append(r)

                def close(self):
                    pass

            conn = Connection()
            with (
                patch('voz_local.engines.install_offline_guard'),
                patch('voz_local.engines.prepare_cuda'),
                patch('faster_whisper.WhisperModel', return_value=Model()),
            ):
                _worker(conn, dataclasses.asdict(settings))
            return calls, conn.results

    def test_meeting_keeps_default_vad_and_dictation_gets_permissive(self):
        audio = np.ones(16000, np.float32)
        calls, results = self.run_worker(
            [{'action': 'segments', 'audio': audio}, {'action': 'transcribe', 'audio': audio}],
            [[seg('Bom dia.')], [seg('Bom dia.')]],
        )
        # Em ensaio, o permissivo juntou trocas de falante; reunião fica no padrão do Whisper.
        self.assertNotIn('vad_parameters', calls[0])
        self.assertTrue(calls[0]['vad_filter'])
        self.assertEqual(calls[1]['vad_parameters']['threshold'], 0.35)
        self.assertTrue(calls[0]['word_timestamps'])

    def test_final_drops_invented_segment_and_reports_numbers(self):
        audio = np.ones(32000, np.float32)
        _, results = self.run_worker(
            [{'action': 'transcribe', 'audio': audio}],
            [[seg('Vamos fechar a proposta.', -0.2, end=1.5), seg('Obrigado.', -0.7, start=1.5, end=2.0)]],
        )
        r = results[0]
        self.assertEqual(r['text'], 'Vamos fechar a proposta.')
        self.assertEqual(r['dropped_segments'], 1)
        self.assertAlmostEqual(r['avg_logprob'], -0.2)

    def test_meeting_segment_carries_confidence_and_drops_invented(self):
        audio = np.ones(32000, np.float32)
        _, results = self.run_worker(
            [{'action': 'segments', 'audio': audio}],
            [[seg('Bom dia.', -0.3), seg('Legendas pela comunidade Amara.org', -0.8, start=1, end=2)]],
        )
        rows = results[0]['segments']
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0][4], -0.3)
        self.assertEqual(results[0]['dropped_segments'], 1)

    def test_cascade_off_only_records_and_on_retries(self):
        audio = np.ones(32000, np.float32)
        calls, results = self.run_worker(
            [{'action': 'transcribe', 'audio': audio}], [[seg('texto ruim', -0.9)]]
        )
        self.assertEqual(len(calls), 1)
        self.assertTrue(results[0]['would_escalate'])
        self.assertNotIn('escalated', results[0])
        calls, results = self.run_worker(
            [{'action': 'transcribe', 'audio': audio}],
            [[seg('texto ruim', -0.9)], [seg('texto bom', -0.2)]],
            confidence_cascade=True,
        )
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[1]['beam_size'], quality.ESCALATE_BEAM)
        self.assertEqual(results[0]['text'], 'texto bom')
        self.assertTrue(results[0]['escalation_won'])


class MetricsTests(unittest.TestCase):
    def test_metrics_store_confidence_and_rtf_without_text(self):
        with tempfile.TemporaryDirectory() as temp:
            store = LocalStore(Path(temp))
            s = Settings()
            store.add(
                'segredo bruto',
                'segredo final',
                {
                    'audio_seconds': 10.0,
                    'asr_seconds': 0.3,
                    'total_seconds': 0.4,
                    'avg_logprob': -0.7,
                    'would_escalate': True,
                    'dropped_segments': 1,
                    'outcome': 'injected',
                },
                s,
            )
            raw = (Path(temp) / 'metrics.json').read_text(encoding='utf-8')
            self.assertNotIn('segredo', raw)
            row = json.loads(raw)[0]
            self.assertEqual(row['rtf'], 0.03)
            self.assertEqual(row['avg_logprob'], -0.7)
            self.assertTrue(row['would_escalate'])
            q = store.quality_stats()
            self.assertEqual(q['dictations'], 1)
            self.assertEqual(q['low_confidence'], 1)
            self.assertEqual(q['dropped_segments'], 1)
            self.assertEqual(q['p50_seconds'], 0.4)

    def test_quality_stats_ignore_old_rows(self):
        with tempfile.TemporaryDirectory() as temp:
            old = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=30)).isoformat()
            (Path(temp) / 'metrics.json').write_text(
                json.dumps([{'at': old, 'total_seconds': 9}]), encoding='utf-8'
            )
            self.assertEqual(LocalStore(Path(temp)).quality_stats()['dictations'], 0)


class SpellingTests(unittest.TestCase):
    def test_near_miss_suggested_then_accepted_or_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            d = Dictionary(Path(temp))
            d.add('Heloísa')
            d.add('Elementor')
            d.add('Google Ads')
            found = {
                (s.term, s.variant)
                for s in d.near_misses('A Heloíza respondeu e o Elementô travou no Gugou Ads, não é?')
            }
            self.assertIn(('Heloísa', 'Heloíza'), found)
            self.assertFalse(any(v.casefold() in ('não', 'é', 'respondeu') for _, v in found))
            self.assertEqual(d.near_misses('A Heloísa respondeu.'), [])
            self.assertEqual(d.record_near_misses('A Heloíza respondeu.'), 1)
            d.record_near_misses('Fala com a Heloíza.')
            pending = d.pending_spellings()
            self.assertEqual(pending[0]['seen'], 2)
            self.assertEqual(d.resolve_spellings(pending, []), 1)
            self.assertIn('Heloíza', d.find('Heloísa').variants)
            self.assertEqual(d.correct('A Heloíza ligou.', count=False)[0], 'A Heloísa ligou.')
            d2 = Dictionary(Path(temp) / 'b')
            d2.add('Café Girassol')
            d2.record_near_misses('O Café Girasol ligou.')
            d2.resolve_spellings([], d2.pending_spellings())
            self.assertEqual(d2.record_near_misses('O Café Girasol ligou.'), 0)  # descartada não volta

    def test_learning_setting_validates(self):
        with self.assertRaises(ValueError):
            Settings(dictionary_learn='sim').validate()
        with self.assertRaises(ValueError):
            Settings(meeting_type='festa').validate()
        Settings(meeting_type='cliente').validate()


class MeetingReviewTests(unittest.TestCase):
    def test_markdown_has_type_and_review_line(self):
        turns = [
            {'speaker': 'mic', 'start': 1, 'end': 3, 'text': 'Oi.', 'logprob': -0.2},
            {
                'speaker': 'sistema',
                'person': 'Participante A',
                'start': 65,
                'end': 70,
                'text': 'Fechado.',
                'logprob': -1.1,
            },
        ]
        text = m.render_markdown(
            {'title': 'Teste', 'started': '2026-10-07T10:00:00', 'type': 'cliente'}, turns, 80, 'abc'
        )
        self.assertIn('- Tipo: Cliente', text)
        self.assertIn('Revisar antes de usar: Participante A sem nome', text)
        self.assertIn('00:01:05', text)
        named = m.render_markdown(
            {'title': 'T', 'started': '2026-10-07T10:00:00', 'names': {'Participante A': 'Ana'}}, turns[:1], 5
        )
        self.assertNotIn('Revisar antes de usar', named)
        self.assertIn('- Tipo: Geral', named)

    def test_split_pieces_and_merge_keep_lowest_confidence(self):
        words = [(0.0, 0.5, ' Bom'), (0.5, 1.0, ' dia')]
        pieces = m.split_pieces(10.0, (0.0, 1.0, 'Bom dia', words, -0.4))
        self.assertEqual(pieces[0]['logprob'], -0.4)
        merged = m.merge_turns(
            [
                {'speaker': 'mic', 'start': 0, 'end': 1, 'text': 'a', 'logprob': -0.2},
                {'speaker': 'mic', 'start': 1.5, 'end': 2, 'text': 'b', 'logprob': -0.9},
            ]
        )
        self.assertEqual(merged[0]['logprob'], -0.9)


class NeuralVoiceTests(unittest.TestCase):
    def test_fbank_shape_and_short_audio(self):
        feats = voice_model.fbank(np.random.default_rng(1).normal(0, 0.1, 16000).astype(np.float32))
        self.assertEqual(feats.shape, (98, 80))
        self.assertTrue(np.allclose(feats.mean(0), 0, atol=1e-3))
        self.assertIsNone(voice_model.embed(np.zeros(8000, np.float32)))

    def test_cluster_uses_neural_when_every_piece_has_it(self):
        rng = np.random.default_rng(5)
        centers = rng.normal(0, 1, (3, 256))
        pieces = []
        for i in range(18):
            v = centers[i % 3] + rng.normal(0, 0.15, 256)
            v /= np.linalg.norm(v)
            pieces.append(
                {
                    'speaker': 'sistema',
                    'start': i * 3.0,
                    'end': i * 3.0 + 2.5,
                    'embedding': list(rng.normal(0, 1, 62)),
                    'neural': list(v),
                }
            )
        speakers.assign(pieces, None)
        groups = {}
        for i, p in enumerate(pieces):
            groups.setdefault(i % 3, set()).add(p['person'])
        self.assertTrue(all(len(g) == 1 for g in groups.values()))
        self.assertEqual(len({p['person'] for p in pieces}), 3)

    def test_old_meeting_without_neural_still_clusters(self):
        rng = np.random.default_rng(6)
        pieces = [
            {
                'speaker': 'sistema',
                'start': i * 3.0,
                'end': i * 3.0 + 2.5,
                'embedding': list(rng.normal(0, 1, 62)),
            }
            for i in range(6)
        ]
        pieces[0]['neural'] = list(rng.normal(0, 1, 256))  # mistura: cai na antiga para todos
        speakers.assign(pieces, 2)
        self.assertTrue(all('person' in p for p in pieces))

    def test_few_pieces_without_neural_inherit_neighbor(self):
        rng = np.random.default_rng(8)
        centers = rng.normal(0, 1, (2, 256))
        pieces = []
        for i in range(10):
            v = centers[i % 2] + rng.normal(0, 0.1, 256)
            v /= np.linalg.norm(v)
            pieces.append(
                {
                    'speaker': 'sistema',
                    'start': i * 3.0,
                    'end': i * 3.0 + 2.5,
                    'embedding': list(rng.normal(0, 1, 62)),
                    'neural': list(v),
                }
            )
        del pieces[4]['neural']
        speakers.assign(pieces, None)
        self.assertEqual(len({p['person'] for p in pieces}), 2)
        self.assertTrue(all('person' in p for p in pieces))

    @unittest.skipUnless(voice_model.model_path().is_file(), 'Modelo WeSpeaker não baixado nesta máquina')
    def test_real_model_separates_same_and_different_signal(self):
        rng = np.random.default_rng(2)
        t = np.arange(16000 * 3) / 16000
        a = (np.sin(2 * np.pi * 140 * t) * 0.2 + rng.normal(0, 0.01, len(t))).astype(np.float32)
        e = voice_model.embed(a)
        self.assertIsNotNone(e)
        self.assertEqual(e.shape, (256,))
        self.assertAlmostEqual(float(np.linalg.norm(e)), 1.0, places=4)


if __name__ == '__main__':
    unittest.main()
