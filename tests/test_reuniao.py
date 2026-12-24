"""Reunião que não acaba sozinha: parada automática, selo, sugestão de gravar,
corte da sobra no fim da ata e as abas e configurações reorganizadas."""

import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from voz_local import meeting as m
from voz_local.chamada import EndWatch, StartWatch, call_apps, platform_of, describe
from test_janela import JanelaBase

ZOOM = {'zoom.exe': 'Zoom'}


class EndWatchTests(unittest.TestCase):
    def test_call_that_ends_asks_then_stops_after_countdown(self):
        w = EndWatch(0.0)
        self.assertEqual(w.update(10, 0.05, ZOOM), '')
        self.assertEqual(w.update(600, 0.05, ZOOM), '')
        self.assertEqual(w.update(610, 0, {}), '')
        self.assertEqual(w.update(631, 0, {}), 'ask')
        self.assertEqual((w.reason, w.seconds_left(631)), ('chamada', 60))
        self.assertEqual(w.update(660, 0, {}), '')
        self.assertEqual(w.update(691, 0, {}), 'stop')

    def test_call_back_during_countdown_cancels(self):
        w = EndWatch(0.0)
        w.update(10, 0, ZOOM)
        self.assertEqual(w.update(40, 0, {}), 'ask')
        self.assertEqual(w.update(45, 0, ZOOM), 'cancel')
        self.assertFalse(w.asking)

    def test_keep_recording_forgets_the_ended_call(self):
        w = EndWatch(0.0)
        w.update(10, 0, ZOOM)
        self.assertEqual(w.update(40, 0, {}), 'ask')
        w.keep(45)
        for t in range(46, 900, 5):
            self.assertEqual(w.update(t, 0, {}), '')

    def test_call_app_holding_mic_never_stops_on_silence(self):
        w = EndWatch(0.0)
        for t in range(0, 40):
            w.update(t, 0.05, None)
        for t in range(40, 3600, 10):
            self.assertEqual(w.update(t, 0, ZOOM), '')

    def test_in_person_meeting_without_computer_sound_never_asks(self):
        w = EndWatch(0.0)
        for t in range(0, 3600, 5):
            self.assertEqual(w.update(t, 0, None), '')

    def test_silence_rule_when_call_apps_cannot_be_read(self):
        w = EndWatch(0.0)
        for t in range(0, 60):
            w.update(t, 0.05, None)
        self.assertEqual(w.update(300, 0, None), '')
        self.assertEqual(w.update(360, 0, None), 'ask')
        self.assertEqual(w.reason, 'silencio')
        self.assertEqual(w.update(365, 0.05, None), 'cancel')


class StartWatchTests(unittest.TestCase):
    def test_offers_once_after_twenty_seconds(self):
        s = StartWatch()
        self.assertEqual(s.update(0, ZOOM), {})
        self.assertEqual(s.update(19, ZOOM), {})
        self.assertEqual(s.update(21, ZOOM), ZOOM)
        self.assertEqual(s.update(40, ZOOM), {})

    def test_not_now_waits_until_app_leaves(self):
        s = StartWatch()
        s.update(0, ZOOM)
        s.update(21, ZOOM)
        s.dismiss()
        self.assertEqual(s.update(100, ZOOM), {})
        s.update(101, {})
        s.update(200, ZOOM)
        self.assertEqual(s.update(221, ZOOM), ZOOM)

    def test_discord_and_whatsapp_do_not_offer(self):
        s = StartWatch()
        apps = {'discord.exe': 'Discord', 'whatsapp.exe': 'WhatsApp'}
        s.update(0, apps)
        self.assertEqual(s.update(60, apps), {})

    def test_session_filter_and_platform(self):
        rows = [
            {'pid': 1, 'exe': 'zoom.exe', 'active': True},
            {'pid': 2, 'exe': 'chrome.exe', 'active': False},
            {'pid': 3, 'exe': 'python.exe', 'active': True},
            {'pid': 4, 'exe': 'nvidia broadcast.exe', 'active': True},
        ]
        self.assertEqual(call_apps(rows), ZOOM)
        self.assertEqual(platform_of({'chrome.exe': 'Google Meet'}), 'Google Meet')
        self.assertEqual(platform_of({'discord.exe': 'Discord'}), 'Outra chamada')
        self.assertEqual(describe({}), 'chamada')


def piece(speaker, start, end, text='fala'):
    return {'speaker': speaker, 'start': float(start), 'end': float(end), 'text': text}


class TrimTailTests(unittest.TestCase):
    def test_mic_only_tail_is_cut(self):
        pieces = [
            piece('sistema', 0, 5),
            piece('mic', 6, 9),
            piece('sistema', 90, 100),
            piece('mic', 110, 115),
            piece('mic', 200, 210),
            piece('mic', 400, 420),
        ]
        kept, info = m.trim_tail(pieces, 430)
        self.assertEqual([p['start'] for p in kept], [0, 6, 90, 110])
        self.assertEqual((info['count'], info['after'], info['last_remote']), (2, 190.0, 100.0))

    def test_short_tail_or_no_remote_is_kept(self):
        pieces = [piece('sistema', 0, 100), piece('mic', 200, 210)]
        self.assertIsNone(m.trim_tail(pieces, 250)[1])
        self.assertIsNone(m.trim_tail([piece('mic', 0, 5), piece('mic', 500, 505)], 600)[1])

    def test_markdown_note_restore_and_old_sessions(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp) / 'sessao'
            folder.mkdir()
            segments = [
                dict(piece('sistema', 0, 50), embedding=None),
                dict(piece('mic', 60, 70), embedding=None),
                dict(piece('mic', 300, 310, 'conversa da sala'), embedding=None),
            ]
            (folder / 'segmentos.json').write_text(
                json.dumps({'done_until': 0, 'segments': segments}), encoding='utf-8'
            )
            target = Path(temp) / 'ata.md'
            meta = {
                'title': 'Teste',
                'started': '2026-10-19T11:00:00',
                'duration': 400,
                'trim_tail': True,
                'transcript': str(target),
            }
            (folder / 'sessao.json').write_text(json.dumps(meta), encoding='utf-8')
            t = m.MeetingTranscriber(folder, None, None, None, lambda x: x, lambda: False)
            t.write(meta, target)
            text = target.read_text(encoding='utf-8')
            self.assertIn('- Final cortado: 1 fala(s)', text)
            self.assertNotIn('conversa da sala', text)
            self.assertTrue(m.has_trimmed_tail(target))
            m.restore_tail(folder)
            text = target.read_text(encoding='utf-8')
            self.assertIn('conversa da sala', text)
            self.assertFalse(m.has_trimmed_tail(target))
            self.assertTrue(m.read_session(folder)['keep_tail'])
            # Sessão antiga, sem a opção gravada: nada é cortado.
            old = {k: v for k, v in meta.items() if k != 'trim_tail'}
            t.write(old, target)
            self.assertIn('conversa da sala', target.read_text(encoding='utf-8'))


class FakeRecorder:
    def __init__(self):
        self.active = True
        self.error = ''
        self.output_name = 'Saída'

    def poll(self):
        return ''

    def levels_now(self):
        return 0.0, 0.0

    def elapsed(self):
        return 125.0


class WindowMeetingTests(JanelaBase):
    def test_five_tabs_with_inner_groups(self):
        names = [self.w.tabs.tabText(i) for i in range(self.w.tabs.count())]
        self.assertEqual(names, ['Ditado', 'Dicionário', 'Reuniões', 'Histórico', 'Configurações'])
        self.assertEqual(
            [self.w.dict_tabs.tabText(i) for i in range(self.w.dict_tabs.count())],
            ['Termos', 'Atalhos de texto'],
        )
        self.assertEqual(
            [self.w.history_tabs.tabText(i) for i in range(self.w.history_tabs.count())],
            ['Ditados', 'Estatísticas', 'Privacidade'],
        )
        self.w.show_history()
        self.assertIs(self.w.history_tabs.currentWidget(), self.w.history_page)

    def test_settings_save_themselves_without_touching_windows_startup(self):
        saved = lambda: json.loads((Path(self.temp.name) / 'settings.json').read_text(encoding='utf-8'))
        with patch('voz_local.app.configure_startup') as startup:
            self.w.whisper_box.setChecked(False)
            self.pump(
                lambda: (Path(self.temp.name) / 'settings.json').exists() and not saved()['whisper_boost']
            )
            startup.assert_not_called()
        self.assertTrue(self.w.advanced.isHidden())
        self.w.more_button.setChecked(True)
        self.assertFalse(self.w.advanced.isHidden())
        labels = [b.text() for b in self.w.settings_page.findChildren(type(self.w.whisper_box))]
        self.assertTrue(all(len(x) <= 45 for x in labels), labels)

    def test_meeting_options_saved(self):
        self.w.meet_trim.setChecked(False)
        self.assertFalse(self.w.settings.meeting_trim_tail)
        self.w.meet_auto.setChecked(False)
        self.assertFalse(self.w.settings.meeting_auto_stop)

    def test_pill_counts_down_and_stops_when_call_ends(self):
        self.w.recorder = FakeRecorder()
        self.w.meeting_stop = Mock()
        now = time.perf_counter()
        watch = EndWatch(now - 1000)
        watch.seen_call = True
        watch.last_call = now - 100
        watch.apps = dict(ZOOM)
        self.w.end_watch = watch
        self.w.meeting_tick()
        self.assertEqual(self.w.rec_pill.mode, 'asking')
        self.assertIn('Zoom', self.w.rec_pill.text.text())
        self.w.tray.showMessage.assert_called()
        self.w.meeting_keep()
        self.assertEqual(self.w.rec_pill.mode, 'recording')
        self.assertIn('00:02:05', self.w.rec_pill.text.text())
        watch.seen_call = True
        watch.last_call = time.perf_counter() - 100
        self.w.meeting_tick()
        watch.deadline = time.perf_counter() - 1
        self.w.meeting_tick()
        self.w.meeting_stop.assert_called_with('auto-chamada')
        self.w.recorder.active = False
        self.w.rec_pill.clear()

    def test_pill_does_not_come_back_while_recorder_is_closing(self):
        # Reprodução de 20/10: o clique em Parar limpava o selo, mas o gravador leva segundos
        # para fechar e o tique o redesenhava como "Gravando" para sempre.
        self.w.recorder = FakeRecorder()
        self.w.end_watch = EndWatch(time.perf_counter())
        self.w.meeting_tick()
        self.assertEqual(self.w.rec_pill.mode, 'recording')
        self.w.meeting_stopping = True
        self.w.rec_pill.clear()
        self.w.tick()
        self.w.tick()
        self.assertEqual(self.w.rec_pill.mode, 'hidden')
        self.assertFalse(self.w.rec_pill.isVisible())
        self.w.meeting_stopping = False
        self.w.rec_pill.show_recording('00:01:00')
        self.w.recorder.active = False
        self.w.tick()
        self.assertEqual(self.w.rec_pill.mode, 'hidden')

    def test_suggestion_prefills_platform_and_starts(self):
        self.w.call_watch.thread = object()
        self.w.call_watch._apps = {'chrome.exe': 'Google Meet'}
        self.w.start_watch.since['chrome.exe'] = time.perf_counter() - 30
        self.w.call_tick(time.perf_counter())
        self.assertEqual(self.w.rec_pill.mode, 'suggest')
        with patch.object(self.w, 'meeting_start') as start:
            self.w.rec_pill.primary.click()
        start.assert_called_once()
        self.assertEqual(self.w.meet_platform.currentText(), 'Google Meet')
        self.assertEqual(self.w.rec_pill.mode, 'hidden')
        self.w.call_watch.thread = None


if __name__ == '__main__':
    unittest.main()
