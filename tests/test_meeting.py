"""Reuniões: PCM sintético em disco e motor em memória; sem microfone e sem som do sistema."""

import json
import tempfile
import time
import unittest
import sys
from pathlib import Path
import numpy as np
from voz_local import meeting as m
from voz_local.core import Settings


def write_pcm(path, audio):
    path.write_bytes((np.clip(audio, -1, 1) * 32767).astype('<i2').tobytes())


class Engine:
    """Devolve um segmento por chamada, marcando de qual trecho veio."""

    def __init__(self):
        self.calls = []

    def run(self, audio, settings, cancelled=None, prompt=None, segments=False, **_):
        self.calls.append((len(audio), prompt, segments))
        if float(np.max(np.abs(audio))) < 0.001:
            return {'ok': True, 'segments': []}
        loud = (np.abs(audio) > 0.05).astype(np.int8)
        edges = np.flatnonzero(np.diff(np.r_[0, loud, 0]))
        level = round(float(np.max(np.abs(audio))), 1)
        text = {0.3: 'falei com o jeminai', 0.6: 'os participantes responderam'}.get(level, 'outra fala')
        return {
            'ok': True,
            'segments': [(a / m.RATE, b / m.RATE, text) for a, b in zip(edges[::2], edges[1::2])],
        }


class MeetingTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.folder = self.root / 'reunioes' / 's1'
        self.folder.mkdir(parents=True)
        (self.folder / 'sessao.json').write_text(
            json.dumps(
                {
                    'title': 'Alinhamento: semana/12',
                    'platform': 'Google Meet',
                    'started': '2026-10-05T14:00:00',
                    'keep_audio': False,
                    'status': 'gravada',
                }
            ),
            encoding='utf-8',
        )

    def tearDown(self):
        self.temp.cleanup()

    def make_audio(self, seconds=100):
        n = seconds * m.RATE
        mic = np.zeros(n, np.float32)
        sysa = np.zeros(n, np.float32)
        mic[2 * m.RATE : 5 * m.RATE] = 0.3  # Você fala de 2 a 5 s
        sysa[10 * m.RATE : 14 * m.RATE] = 0.6  # Participantes de 10 a 14 s
        sysa[70 * m.RATE : 72 * m.RATE] = 0.6  # e de novo no bloco seguinte
        write_pcm(self.folder / 'mic.pcm', mic)
        write_pcm(self.folder / 'sistema.pcm', sysa)

    def transcriber(self, engine, can_run=lambda: True):
        fix = lambda text: text.replace('jeminai', 'Gemini')
        return m.MeetingTranscriber(self.folder, engine, lambda: Settings(), lambda: 'Gemini', fix, can_run)

    def test_finish_writes_markdown_with_both_channels(self):
        self.make_audio()
        engine = Engine()
        out = self.transcriber(engine).finish(self.root / 'saida')
        text = out.read_text(encoding='utf-8')
        self.assertEqual(out.name, '2026-10-05 14h00 - Alinhamento semana 12.md')
        self.assertIn('**[00:00:02] Você:** falei com o Gemini', text)
        self.assertIn('**[00:00:10] Participante:** os participantes responderam', text)
        self.assertIn('**[00:01:10] Participante:**', text)
        self.assertIn('<!-- voz-local-sessao: s1 -->', text)
        self.assertIn('Plataforma: Google Meet', text)
        self.assertTrue(all(c[1] == 'Gemini' and c[2] for c in engine.calls))
        # PCM temporário some; sessão marcada como concluída.
        self.assertFalse((self.folder / 'mic.pcm').exists())
        self.assertEqual(m.read_session(self.folder)['status'], 'concluida')

    def test_progressive_steps_wait_for_idle_dictation(self):
        self.make_audio()
        busy = {'value': True}
        t = self.transcriber(Engine(), can_run=lambda: not busy['value'])
        self.assertFalse(t.step())
        busy['value'] = False
        self.assertTrue(t.step())
        self.assertGreaterEqual(t.done_until, m.CHUNK_MIN * m.RATE)
        self.assertLessEqual(t.done_until, m.CHUNK_MAX * m.RATE)
        # Estado salvo: um app reaberto continua de onde parou.
        again = self.transcriber(Engine())
        self.assertEqual(again.done_until, t.done_until)
        self.assertEqual(len(again.segments), len(t.segments))

    def test_keep_audio_writes_wav(self):
        self.make_audio(20)
        meta = m.read_session(self.folder)
        meta['keep_audio'] = True
        (self.folder / 'sessao.json').write_text(json.dumps(meta), encoding='utf-8')
        out = self.transcriber(Engine()).finish(self.root / 'saida')
        self.assertTrue(out.with_name(out.stem + ' - Você.wav').exists())
        self.assertTrue(out.with_name(out.stem + ' - Participantes.wav').exists())

    def test_name_collision_never_overwrites(self):
        self.make_audio(20)
        first = self.transcriber(Engine()).finish(self.root / 'saida')
        self.make_audio(20)
        second = self.transcriber(Engine()).finish(self.root / 'saida')
        self.assertNotEqual(first, second)
        self.assertTrue(first.exists() and second.exists())

    def test_pending_sessions(self):
        self.make_audio(10)
        self.assertEqual(m.pending_sessions(self.root), [self.folder])
        self.transcriber(Engine()).finish(self.root / 'saida')
        self.assertEqual(m.pending_sessions(self.root), [])

    def test_echo_from_speakers_is_dropped(self):
        segs = [
            {'speaker': 'sistema', 'start': 10, 'end': 14, 'text': 'vamos fechar a proposta amanhã'},
            {'speaker': 'mic', 'start': 10.2, 'end': 13.9, 'text': 'Vamos fechar a proposta amanhã.'},
            {'speaker': 'mic', 'start': 15, 'end': 17, 'text': 'Combinado, eu envio.'},
        ]
        kept = m.dedupe_echo(segs)
        self.assertEqual(
            [s['text'] for s in kept], ['vamos fechar a proposta amanhã', 'Combinado, eu envio.']
        )

    def test_overlapping_talk_is_kept(self):
        segs = [
            {'speaker': 'sistema', 'start': 10, 'end': 14, 'text': 'pode mandar o contrato'},
            {'speaker': 'mic', 'start': 11, 'end': 13, 'text': 'não, espera um pouco'},
        ]
        self.assertEqual(len(m.dedupe_echo(segs)), 2)

    def test_merge_turns(self):
        segs = [
            {'speaker': 'mic', 'start': 0, 'end': 2, 'text': 'Oi.'},
            {'speaker': 'mic', 'start': 2.5, 'end': 4, 'text': 'Tudo bem?'},
            {'speaker': 'sistema', 'start': 5, 'end': 6, 'text': 'Tudo.'},
        ]
        turns = m.merge_turns(segs)
        self.assertEqual(
            [(t['speaker'], t['text']) for t in turns], [('mic', 'Oi. Tudo bem?'), ('sistema', 'Tudo.')]
        )
        two = [
            {'speaker': 'sistema', 'person': 'Participante A', 'start': 0, 'end': 2, 'text': 'Um.'},
            {'speaker': 'sistema', 'person': 'Participante B', 'start': 2.2, 'end': 3, 'text': 'Dois.'},
        ]
        self.assertEqual(len(m.merge_turns(two)), 2)

    def test_split_pieces_on_pauses(self):
        words = [(0, 0.4, ' Bom'), (0.4, 0.8, ' dia.'), (1.6, 2.0, ' Oi'), (2.0, 2.3, ' pessoal.')]
        pieces = m.split_pieces(10, (0, 2.3, 'Bom dia. Oi pessoal.', words))
        self.assertEqual([(p['start'], p['text']) for p in pieces], [(10, 'Bom dia.'), (11.6, 'Oi pessoal.')])
        self.assertEqual(m.split_pieces(5, (0, 1, 'Sem palavras'))[0]['start'], 5)

    def test_cut_prefers_quiet_point(self):
        energy = np.ones(int(100 * m.RATE), np.float32)
        energy[int(85 * m.RATE) : int(85.6 * m.RATE)] = 0
        cut = m.choose_cut(energy, 0, len(energy))
        self.assertTrue(85 * m.RATE <= cut <= 85.6 * m.RATE)
        self.assertIsNone(m.choose_cut(energy[: 30 * m.RATE], 0, 30 * m.RATE))

    def test_writer_resamples_and_pads_silence(self):
        w = m._Writer(self.folder / 'teste.pcm', 48000, 0)
        w.started = time.perf_counter() - 3.0
        w.push(np.full(48000, 0.5, np.float32))
        w.pad_to_clock(time.perf_counter())
        w.close()
        samples = m.samples_in(self.folder / 'teste.pcm')
        self.assertGreaterEqual(samples, int(2.5 * m.RATE))  # 1 s de áudio + silêncio até ~3 s
        self.assertLessEqual(samples, int(3.1 * m.RATE))
        first = m.read_pcm(self.folder / 'teste.pcm', 4000, 12000)
        self.assertAlmostEqual(float(np.median(first)), 0.5, places=2)

    @unittest.skipUnless(sys.platform == 'win32', 'Captura de reunião WASAPI, exclusiva do Windows')
    def test_record_loop_with_fake_devices(self):
        """Laço de gravação com microfone e saída falsos: canais alinhados, níveis e parada limpa."""
        import threading
        from unittest.mock import patch

        class Stream:
            def __init__(self, callback=None, samplerate=48000, **_):
                self.cb = callback
                self.rate = samplerate
                self.on = False

            def start(self):
                self.on = True

                def feed():
                    while self.on:
                        self.cb(np.full((480, 1), 0.2, np.float32), 480, None, None)
                        time.sleep(0.01)

                threading.Thread(target=feed, daemon=True).start()

            def stop(self):
                self.on = False

            def close(self):
                pass

        class Loop:
            rate = 44100
            name = 'Saída falsa'

            def __init__(self, *_):
                self.last = time.perf_counter()

            def start(self):
                pass

            def read_packets(self):
                now = time.perf_counter()
                n = int((now - self.last) * 44100)
                self.last = now
                return [(now - n / self.rate, np.full(n, 0.4, np.float32))]

            def close(self):
                pass

        class Conn:
            def __init__(self):
                self.sent = []

            def send(self, x):
                self.sent.append(x)

            def close(self):
                pass

        stop = threading.Event()
        levels = [0.0, 0.0]
        conn = Conn()
        with (
            patch('sounddevice.InputStream', Stream),
            patch('sounddevice.query_devices', return_value={'default_samplerate': 48000}),
            patch('voz_local.audio.choose_device', return_value=None),
            patch('voz_local.loopback.LoopbackCapture', Loop),
            patch('voz_local.loopback.list_outputs', return_value=[('fone', 'Fone'), ('caixa', 'Caixa')]),
            patch('voz_local.core.install_offline_guard'),
        ):
            t = threading.Thread(target=m._record, args=(str(self.folder), '', '', stop, levels, conn))
            t.start()
            time.sleep(2.3)
            stop.set()
            t.join(5)
        self.assertTrue(conn.sent[0]['started'])
        mic, sysa = m.samples_in(self.folder / 'mic.pcm'), m.samples_in(self.folder / 'sistema-0.pcm')
        self.assertEqual([f.name for f in m.system_files(self.folder)], ['sistema-0.pcm', 'sistema-1.pcm'])
        self.assertGreater(min(mic, sysa), int(1.5 * m.RATE))
        self.assertLess(abs(mic - sysa), int(0.6 * m.RATE))
        self.assertGreater(levels[0], 0.1)
        self.assertGreater(levels[1], 0.3)

    def test_loudest_output_is_used_per_chunk(self):
        n = 60 * m.RATE
        mic = np.zeros(n, np.float32)
        quiet = np.zeros(n, np.float32)
        loud = np.zeros(n, np.float32)
        loud[5 * m.RATE : 9 * m.RATE] = 0.6
        write_pcm(self.folder / 'mic.pcm', mic)
        write_pcm(self.folder / 'sistema-0.pcm', quiet)
        write_pcm(self.folder / 'sistema-1.pcm', loud)
        self.assertAlmostEqual(float(np.max(m.read_system(self.folder, 0, n))), 0.6, places=2)
        out = self.transcriber(Engine()).finish(self.root / 'saida')
        self.assertIn('Participante:** os participantes responderam', out.read_text(encoding='utf-8'))
        self.assertEqual(m.system_files(self.folder), [])

    def test_safe_name(self):
        self.assertEqual(m.safe_name('Cliente: A/B?*'), 'Cliente A B')
        self.assertEqual(m.safe_name('...'), 'Reunião')


if __name__ == '__main__':
    unittest.main()
