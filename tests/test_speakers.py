"""Separação de participantes com vozes sintéticas: sem microfone, rede ou modelo baixado."""

import json
import tempfile
import unittest
from pathlib import Path
import numpy as np
from scipy.signal import lfilter
from voz_local import meeting as m
from voz_local.speakers import assign, cluster, embed

RATE = 16000


def voice(f0, formants, seconds, seed):
    """Fonte glotal (trem de pulsos com vibrato) passando por ressonâncias: timbre e altura próprios."""
    rng = np.random.default_rng(seed)
    t = np.arange(int(seconds * RATE)) / RATE
    freq = f0 * (1 + 0.03 * np.sin(2 * np.pi * 5 * t) + 0.05 * np.sin(2 * np.pi * 0.7 * t + seed))
    phase = np.cumsum(freq) / RATE
    source = (np.diff(np.floor(phase), prepend=0) > 0).astype(float) + 0.02 * rng.normal(size=len(t))
    out = source
    for f, bw in formants:
        r = np.exp(-np.pi * bw / RATE)
        out = lfilter([1 - r], [1, -2 * r * np.cos(2 * np.pi * f / RATE), r * r], out)
    syllables = 0.55 + 0.45 * np.abs(np.sin(2 * np.pi * 3.2 * t + seed))
    out = out * syllables
    return (0.3 * out / np.max(np.abs(out))).astype(np.float32)


PEOPLE = {
    'A': (110, [(500, 90), (1500, 120), (2500, 160)]),
    'B': (210, [(800, 90), (1900, 120), (3000, 160)]),
    'C': (150, [(350, 70), (2200, 140), (3300, 200)]),
}


class SpeakerTests(unittest.TestCase):
    def pieces(self, order):
        out = []
        t = 0.0
        for n, who in enumerate(order):
            f0, formants = PEOPLE[who]
            audio = voice(f0, formants, 2.0 + (n % 3) * 0.5, n)
            out.append(
                {
                    'speaker': 'sistema',
                    'start': t,
                    'end': t + len(audio) / RATE,
                    'text': who,
                    'who': who,
                    'embedding': embed(audio).tolist(),
                }
            )
            t += len(audio) / RATE + 0.4
        return out

    def agreement(self, pieces):
        pairs = {}
        for p in pieces:
            pairs.setdefault(p['person'], set()).add(p['who'])
        return all(len(v) == 1 for v in pairs.values()) and len(pairs) == len({p['who'] for p in pieces})

    def test_three_people_with_known_count(self):
        pieces = assign(self.pieces('ABCABCCABBAC'), 3)
        self.assertTrue(self.agreement(pieces), [(p['who'], p['person']) for p in pieces])
        self.assertEqual(pieces[0]['person'], 'Participante A')  # letras por ordem de fala

    def test_three_people_automatic(self):
        pieces = assign(self.pieces('ABCABCCABBAC'), None)
        self.assertTrue(self.agreement(pieces), [(p['who'], p['person']) for p in pieces])

    def test_single_person_gets_plain_label(self):
        pieces = assign(self.pieces('AAAAAA'), None)
        self.assertEqual({p['person'] for p in pieces}, {'Participante'})
        self.assertEqual({p['person'] for p in assign(self.pieces('ABAB'), 1)}, {'Participante'})

    def test_short_pieces_follow_nearest_neighbour(self):
        pieces = self.pieces('ABAB')
        pieces.append(
            {
                'speaker': 'sistema',
                'start': pieces[1]['end'] + 0.05,
                'end': pieces[1]['end'] + 0.3,
                'text': 'isso',
                'embedding': None,
                'who': 'B',
            }
        )
        assign(pieces, 2)
        self.assertEqual(pieces[-1]['person'], pieces[1]['person'])

    def test_mic_is_always_voce(self):
        pieces = self.pieces('AB') + [{'speaker': 'mic', 'start': 9, 'end': 10, 'text': 'eu'}]
        assign(pieces, 2)
        self.assertEqual(m.label_of(pieces[-1]), 'Você')

    def test_silence_and_short_audio_have_no_signature(self):
        self.assertTrue(np.isnan(embed(np.zeros(32000, np.float32))).all())
        self.assertTrue(np.isnan(embed(np.ones(8000, np.float32) * 0.2)).all())
        with np.errstate(all='raise'):
            self.assertTrue(np.isnan(embed(np.full(32000, 0.2, np.float32))).all())
        self.assertEqual(cluster(np.zeros((0, 62))), [])

    def test_rename_and_regroup_rewrite_same_file(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            folder = m.sessions_root(root) / 's9'
            folder.mkdir()
            out = root / 'saida.md'
            pieces = self.pieces('ABAB')
            for p in pieces:
                p.pop('who')
            (folder / 'segmentos.json').write_text(
                json.dumps({'done_until': 0, 'segments': pieces}), encoding='utf-8'
            )
            (folder / 'sessao.json').write_text(
                json.dumps(
                    {
                        'title': 'Teste',
                        'started': '2026-10-05T09:00:00',
                        'status': 'concluida',
                        'transcript': str(out),
                        'duration': 12,
                    }
                ),
                encoding='utf-8',
            )
            t = m.MeetingTranscriber(folder, None, None, None, lambda x: x, lambda: False)
            t.write(m.read_session(folder), out)
            self.assertEqual(m.session_of(out, root), folder)
            labels = [label for label, _ in m.people_in(folder)]
            self.assertEqual(labels, ['Participante A', 'Participante B'])
            m.rerender(folder, 2, {'Participante A': 'Davi', 'Participante B': 'Bruna'})
            text = out.read_text(encoding='utf-8')
            self.assertIn('] Davi:**', text)
            self.assertIn('] Bruna:**', text)
            self.assertIn('Participantes: Você, Davi, Bruna', text)
            m.rerender(folder, 2, {'Você': 'Otávio', 'Participante A': 'Davi'})
            self.assertIn('Participantes: Otávio, Davi, Participante B', out.read_text(encoding='utf-8'))
            m.rerender(folder, 1, {})
            self.assertNotIn('Participante A', out.read_text(encoding='utf-8'))


class KnownVoiceTests(unittest.TestCase):
    pieces = SpeakerTests.pieces

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        from voz_local.speakers import VoiceBook

        self.book = VoiceBook(Path(self.temp.name))

    def tearDown(self):
        self.temp.cleanup()

    def learn(self, name, who, session, seed=50):
        f0, formants = PEOPLE[who]
        rows = [embed(voice(f0, formants, 2.5, seed + n)).tolist() for n in range(6)]
        self.book.learn(name, session, rows)

    def test_known_voices_get_names_in_next_meeting(self):
        self.learn('Caio', 'A', 'reuniao-1')
        self.learn('Lívia', 'B', 'reuniao-1')
        pieces = assign(self.pieces('ABCABCCAB'), None, self.book.profiles())
        names = {(p['who'], p['person']) for p in pieces}
        self.assertIn(('A', 'Caio'), names)
        self.assertIn(('B', 'Lívia'), names)
        self.assertEqual(
            {p['person'] for p in pieces if p['who'] == 'C'}, {'Participante'}
        )  # desconhecido fica sem nome

    def test_split_person_is_merged_by_known_voice(self):
        self.learn('Caio', 'A', 'reuniao-1')
        self.learn('Lívia', 'B', 'reuniao-1')
        pieces = assign(self.pieces('ABABABAB'), 4, self.book.profiles())  # pediu 4 grupos para 2 pessoas
        self.assertEqual({p['person'] for p in pieces if p['who'] == 'A'}, {'Caio'})
        self.assertEqual({p['person'] for p in pieces if p['who'] == 'B'}, {'Lívia'})

    def test_relearning_same_meeting_replaces_and_forget_works(self):
        self.learn('Caio', 'A', 'reuniao-1')
        self.learn('Caio', 'A', 'reuniao-1', seed=90)
        self.assertEqual(self.book.profiles()['Caio']['n'], 6)
        self.learn('Caio', 'A', 'reuniao-2')
        self.assertEqual(self.book.profiles()['Caio']['n'], 12)
        self.book.forget('Caio')
        self.assertEqual(self.book.names(), [])

    def test_no_names_without_profiles_or_for_strangers(self):
        self.learn('Caio', 'A', 'reuniao-1')
        pieces = assign(self.pieces('BCBC'), 2, self.book.profiles())
        self.assertFalse(any(p['person'] == 'Caio' for p in pieces))

    def test_naming_a_meeting_teaches_voices(self):
        root = Path(self.temp.name)
        folder = m.sessions_root(root) / 's7'
        folder.mkdir()
        out = root / 'r.md'
        pieces = self.pieces('ABABAB')
        for p in pieces:
            p.pop('who')
        (folder / 'segmentos.json').write_text(
            json.dumps({'done_until': 0, 'segments': pieces}), encoding='utf-8'
        )
        (folder / 'sessao.json').write_text(
            json.dumps(
                {
                    'title': 'T',
                    'started': '2026-10-05T09:00:00',
                    'status': 'concluida',
                    'transcript': str(out),
                    'duration': 20,
                }
            ),
            encoding='utf-8',
        )
        m.rerender(folder, 2, {'Participante A': 'Caio', 'Participante B': 'Lívia'}, voices=self.book)
        self.assertEqual(self.book.names(), ['Caio', 'Lívia'])
        later = assign(self.pieces('BABA'), None, self.book.profiles())
        self.assertEqual([p['person'] for p in later], ['Lívia', 'Caio', 'Lívia', 'Caio'])


if __name__ == '__main__':
    unittest.main()
