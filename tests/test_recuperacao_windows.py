"""Falhas reproduzidas com dispositivos fictícios e área de transferência do Qt offscreen."""

import os
import json
import sys
from pathlib import Path
import tempfile
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np
from test_janela import JanelaBase
from voz_local import meeting
from voz_local.audio import Capture
from voz_local.composicao import EditorAcessivel, Leitura, SemIntervalo
from voz_local.native import Focus, Native, PartialInsertion
from voz_local.mudo import SystemMute


@unittest.skipUnless(sys.platform == 'win32', 'Inserção pelo adaptador Windows')
class RecuperacaoDitado(JanelaBase):
    def test_chromium_sem_retorno_recupera_no_ctrl_v_sem_repetir_nem_enviar(self):
        self.w.settings.live_field = False
        self.w.settings.press_enter_command = True
        self.engine.final_text = 'Um teste de entrega. Aperte enter.'
        self.native.focus.return_value = Focus((1, 42, (8,)), True, kind='50004/Chrome/ro=False')
        self.app.clipboard().setText('anterior')
        with patch.object(EditorAcessivel, 'ler', return_value=Leitura('antes ', '', ' depois')):
            self.start()
            self.w.hotkeys.released.emit()
            self.pump(lambda: self.w.state == 'idle')
        self.assertEqual(self.w.last_metrics['block'], 'sem_confirmacao')
        self.assertEqual(self.app.clipboard().text(), 'Um teste de entrega')
        self.native.insert.assert_called_once()
        self.native.press_enter.assert_not_called()

    def test_copia_nativa_pede_exclusao_do_historico_e_da_nuvem(self):
        from voz_local.app import Window

        c = Mock()
        c.app.platformName.return_value = 'windows'
        c.text = 'Teste sem histórico'
        c.may_copy_after_failure.return_value = True
        clip = c.app.clipboard.return_value
        clip.text.return_value = c.text
        self.assertTrue(Window.recover_dictation(c))
        dados = clip.setMimeData.call_args.args[0]
        formato = 'application/x-qt-windows-mime;value="ExcludeClipboardContentFromMonitorProcessing"'
        self.assertTrue(dados.hasFormat(formato))
        self.assertEqual(dados.text(), c.text)
        clip.text.return_value = 'conteúdo anterior'
        self.assertFalse(Window.recover_dictation(c))

    def test_chromium_demora_mas_confirma_sem_alterar_clipboard(self):
        self.w.settings.live_field = False
        self.native.focus.return_value = Focus((1, 42, (8,)), True, kind='50004/Chrome/ro=False')
        self.app.clipboard().setText('anterior')
        antes = Leitura('antes ', 'a substituir', ' depois')
        depois = Leitura('antes Texto final completo.', '', ' depois')
        with patch.object(EditorAcessivel, 'ler', side_effect=[antes, antes, SemIntervalo(), depois]):
            self.start()
            self.w.hotkeys.released.emit()
            self.pump(lambda: self.w.state == 'idle')
        self.assertEqual(self.w.last_metrics['outcome'], 'injected')
        self.assertEqual(self.app.clipboard().text(), 'anterior')
        self.native.insert.assert_called_once()

    def test_prefixo_entregue_recupera_tudo_sem_repetir_nem_apertar_enter(self):
        self.w.settings.press_enter_command = True
        self.engine.final_text = 'Texto de teste. Aperte enter.'
        self.app.clipboard().setText('rascunho')
        self.native.insert.side_effect = PartialInsertion(4)
        self.start()
        self.w.hotkeys.released.emit()
        self.pump(lambda: self.w.state == 'idle')
        self.assertEqual(self.app.clipboard().text(), self.w.text_box.toPlainText())
        self.assertIn('Ctrl+V', self.w.overlay.message)
        self.assertIn('Confira', self.w.overlay.message)
        self.native.insert.assert_called_once()
        self.assertIn('4', self.w.overlay.message)
        self.assertTrue(self.w.press_enter)
        self.assertIn('Texto de teste', self.w.text_box.toPlainText())
        self.native.press_enter.assert_not_called()

    def test_ultimo_texto_parcial_preserva_clipboard(self):
        self.app.clipboard().setText('rascunho')
        self.native.insert.side_effect = PartialInsertion(3)
        self.w.paste_text('Frase fictícia.', self.native.focus())
        self.assertEqual(self.app.clipboard().text(), 'rascunho')

    def test_editor_sem_confirmacao_preserva_prefixo_e_copia_resultado_inteiro(self):
        self.w.settings.press_enter_command = True
        self.engine.final_text = 'Texto final completo. Aperte enter.'
        self.app.clipboard().setText('rascunho')
        adapter = Mock(spec=Native)
        adapter.platform = 'win32'
        adapter.focus.return_value = self.native.focus()
        adapter._blocked.return_value = False
        adapter._lift_plan.return_value = ()
        adapter._win_richedit.return_value = 1
        adapter._win_replacesel.side_effect = [None, RuntimeError('Resposta indeterminada')]
        self.native.insert.side_effect = lambda *args: Native.insert(adapter, *args)
        self.start()
        self.w.hotkeys.released.emit()
        self.pump(lambda: self.w.state == 'idle')
        self.assertEqual(self.app.clipboard().text(), 'Texto final completo')
        self.assertEqual(self.app.clipboard().text(), self.w.text_box.toPlainText())
        self.assertEqual(self.w.last_metrics['inserted_chars'], 16)
        self.assertIn('16', self.w.overlay.message)
        self.assertTrue(self.w.press_enter)
        self.native.press_enter.assert_not_called()

    def test_parcial_com_recuperacao_desligada_nao_substitui_clipboard(self):
        self.w.settings.copy_on_fail = False
        self.app.clipboard().setText('rascunho')
        self.native.insert.side_effect = PartialInsertion(4)
        self.start()
        self.w.hotkeys.released.emit()
        self.pump(lambda: self.w.state == 'idle')
        self.assertEqual(self.app.clipboard().text(), 'rascunho')
        self.assertNotIn('Ctrl+V', self.w.overlay.message)

    def test_area_de_transferencia_ocupada_nao_anuncia_copia(self):
        self.native.insert.side_effect = PartialInsertion(4)
        self.start()
        metodo = 'setMimeData' if self.w.app.platformName() == 'windows' else 'setText'
        with patch.object(self.w.app.clipboard(), metodo, side_effect=RuntimeError('ocupada')):
            self.w.hotkeys.released.emit()
            self.pump(lambda: self.w.state == 'idle')
        self.assertNotIn('Ctrl+V', self.w.overlay.message)
        self.assertEqual(self.w.text_box.toPlainText(), 'Texto final completo.')

    def test_privacidade_indeterminada_bloqueia_copia(self):
        self.app.clipboard().setText('rascunho')
        origem = self.native.focus()
        self.native.focus.return_value = Focus((), False, 'Campo indisponível.', privacy_unknown=True)
        self.native.insert.side_effect = PermissionError()
        self.w.paste_text('Texto fictício.', origem)
        self.assertEqual(self.app.clipboard().text(), 'rascunho')

    def test_campo_que_agora_e_senha_protege_clipboard(self):
        self.app.clipboard().setText('rascunho')
        self.start()
        self.w.focus_moved = True
        self.native.focus.return_value = Focus(('senha',), False, 'Campo protegido.')
        self.w.hotkeys.released.emit()
        self.pump(lambda: self.w.state == 'idle')
        self.assertEqual(self.app.clipboard().text(), 'rascunho')
        self.native.insert.assert_not_called()

    def test_colagem_sem_campo_respeita_opcao_desligada(self):
        self.w.settings.copy_on_fail = False
        self.app.clipboard().setText('rascunho')
        self.native.insert.side_effect = PermissionError()
        self.w.paste_text('Frase fictícia.', Focus((1,), False, 'Sem campo.'))
        self.assertEqual(self.app.clipboard().text(), 'rascunho')

    def test_ultimo_texto_interrompe_ao_entrar_em_senha_na_mesma_janela(self):
        self.app.clipboard().setText('rascunho')
        origem = Focus(('janela', 1), True)
        senha = Focus(('janela', 2), False, 'Campo protegido.')
        adapter = Mock(spec=Native)
        adapter.platform = 'win32'
        adapter.focus.return_value = origem
        adapter.serial.return_value = ('janela', 0)
        adapter._blocked.return_value = False
        adapter._lift_plan.return_value = ((), ())
        adapter._win_richedit.return_value = None
        enviados = []

        def enviar(bloco, _):
            enviados.append(bloco)
            adapter.focus.return_value = senha
            self.native.focus.return_value = senha

        adapter._win_unicode.side_effect = enviar
        self.native.focus.return_value = origem
        self.native.insert.side_effect = lambda *args: Native.insert(adapter, *args)
        self.w.text = 'Uma frase fictícia com dois blocos.'
        self.w.hotkeys.paste_last.emit()
        self.assertEqual(enviados, [self.w.text[:16]])
        self.assertEqual(self.app.clipboard().text(), 'rascunho')

    def test_senha_durante_descoberta_do_editor_bloqueia_primeiro_bloco(self):
        origem = Focus(('janela', 1), True)
        adapter = Mock(spec=Native)
        adapter.platform = 'win32'
        adapter._blocked.return_value = False
        adapter.focus.return_value = origem
        adapter._lift_plan.return_value = ((), ())

        def mudou(_):
            adapter.focus.return_value = Focus(('janela', 2), False, 'Campo protegido.')

        adapter._win_richedit.side_effect = mudou
        with self.assertRaises(PermissionError):
            Native.insert(adapter, 'Frase fictícia.', origem)
        adapter._win_unicode.assert_not_called()

    def test_erro_ao_abrir_mic_libera_vigia_e_proximo_ditado(self):
        with patch.object(self.w.capture, 'start', side_effect=OSError('dispositivo ausente')):
            self.w.hotkeys.pressed.emit()
        self.assertEqual(self.w.state, 'idle')
        self.native.stop_watch.assert_called()
        self.w.hotkeys.pressed.emit()
        self.assertEqual(self.w.state, 'recording')
        self.w.cancel()


class DispositivosAusentes(JanelaBase):
    def setUp(self):
        super().setUp(microphone='WASAPI|Microfone fictício', meeting_output='saida-ficticia')

    def test_salvar_outra_preferencia_preserva_microfone(self):
        self.w.metrics.setChecked(not self.w.metrics.isChecked())
        self.w.autosave_now()
        self.assertEqual(self.w.settings.microphone, 'WASAPI|Microfone fictício')
        self.assertIn('indisponível', self.w.mic.currentText().lower())

    def test_atualizar_saidas_preserva_escolha_e_descreve_todas(self):
        self.w.refresh_outputs()
        self.assertEqual(self.w.meet_output.currentData(), 'saida-ficticia')
        self.assertIn('indisponível', self.w.meet_output.currentText().lower())
        self.assertIn('todas', self.w.meet_output.itemText(0).lower())

    def test_microfone_reconectado_recupera_rotulo_e_mesma_escolha(self):
        key = self.w.settings.microphone
        with patch('voz_local.app.devices', return_value=[(key, 'Fone fictício', 4)]):
            self.w.refresh_microphones()
        self.assertEqual(self.w.mic.currentText(), 'Fone fictício')
        self.assertEqual(self.w.mic.currentData(), key)


class CicloCaptura(unittest.TestCase):
    def test_callback_atrasado_nao_entra_no_proximo_ditado(self):
        capture = Capture()
        with (
            patch('sounddevice.query_devices', return_value={'default_samplerate': 16000}),
            patch('sounddevice.InputStream', side_effect=[Mock(), Mock()]) as streams,
        ):
            capture.start('', 30)
            antigo = streams.call_args.kwargs['callback']
            iniciou, continuar = threading.Event(), threading.Event()

            class Entrada:
                def __getitem__(self, _):
                    return self

                def copy(self):
                    iniciou.set()
                    continuar.wait(3)
                    return np.ones(32, np.float32)

            tardio = threading.Thread(target=antigo, args=(Entrada(), 32, None, False))
            tardio.start()
            self.assertTrue(iniciou.wait(2))
            capture.abort()
            capture.start('', 30)
            continuar.set()
            tardio.join(2)
            self.assertFalse(tardio.is_alive())
            bloco = np.ones((32, 1), np.float32)
            antigo(bloco, 32, None, False)
            self.assertEqual(capture.samples, 0)
            streams.call_args.kwargs['callback'](bloco, 32, None, False)
            self.assertEqual(capture.samples, 32)
            capture.abort()

    def test_marca_de_volume_anterior_sobrevive_a_escrita_interrompida(self):
        with tempfile.TemporaryDirectory() as tmp:
            marker = Path(tmp) / 'som-mudo.json'
            original = {'ducked': {'fone': 0.6}}
            marker.write_text(json.dumps(original), encoding='utf-8')
            sound = SystemMute(marker, outputs_factory=Mock)
            sound.leftover = {'fone': 0.6, 'caixa': 0.8}
            abrir = Path.open

            def falha(path, *args, **kwargs):
                handle = abrir(path, *args, **kwargs)
                write = handle.write

                def incompleta(data):
                    write(data[:1])
                    raise OSError('escrita interrompida')

                handle.write = incompleta
                return handle

            with patch.object(Path, 'open', falha), self.assertRaises(OSError):
                sound._write_marker()
            self.assertEqual(json.loads(marker.read_text(encoding='utf-8')), original)

    def test_falha_de_fechamento_libera_proxima_abertura(self):
        capture = Capture()
        stream = Mock()
        capture.stream = stream
        stream.close.side_effect = OSError('simulação de falha ao fechar')
        with self.assertRaises(OSError):
            capture.stop()
        with (
            patch('sounddevice.query_devices', return_value={'default_samplerate': 16000}),
            patch('sounddevice.InputStream') as new_stream,
        ):
            capture.start('', 30)
            new_stream.return_value.start.assert_called_once()
            capture.abort()


@unittest.skipUnless(sys.platform == 'win32', 'Captura WASAPI do Windows')
class ReconexaoWasapi(unittest.TestCase):
    def simular(self, saida):
        # O relógio avança sem esperar nem capturar som do Windows. Depois da
        # queda, o mesmo dispositivo reaparece com outra taxa de amostragem.
        clock = [0.0]
        opens = []
        mic_callback = []

        class Microfone:
            def __init__(self, _, callback):
                mic_callback.append(callback)

            def start(self):
                pass

            def stop(self):
                pass

            def close(self):
                pass

        class Saida:
            def __init__(self, device):
                if 1.6 <= clock[0] <= 7:
                    raise OSError('fone ausente')
                opens.append(device)
                self.first = len(opens) == 1
                if self.first:
                    clock[0] += 0.4
                self.rate = 16000 if self.first else 48000
                self.name = 'Fone de teste'

            def start(self):
                pass

            def close(self):
                pass

            def read_packets(self):
                if self.first and clock[0] >= 1.6:
                    raise OSError('desconectado')
                if not self.first and clock[0] < 11:
                    return []
                return [
                    (
                        clock[0] - 0.02,
                        np.full(round(0.02 * self.rate), 0.15 if self.first else 0.45, np.float32),
                    )
                ]

            def read(self):
                packets = self.read_packets()
                return packets[0][1] if packets else np.zeros(0, np.float32)

        def sleep(delay):
            clock[0] += delay
            signal = 0.6 if clock[0] >= 11 else 0.0
            mic_callback[0](np.full((320, 1), signal, np.float32), 320, None, None)

        stop = SimpleNamespace(is_set=lambda: clock[0] >= 12)

        def disponiveis():
            named = [('fone', 'Fone')] if clock[0] < 1.6 or clock[0] > 7 else []
            return named + ([('monitor', 'Outro dispositivo')] if saida else [])

        conn = Mock()
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.dict(os.environ, VOZ_LOCAL_TEST_MIC_WAV='ficticio.wav'),
            patch.object(meeting, 'time', SimpleNamespace(perf_counter=lambda: clock[0], sleep=sleep)),
            patch.object(meeting, '_WavStream', Microfone),
            patch('voz_local.loopback.list_outputs', side_effect=disponiveis),
            patch('voz_local.loopback.LoopbackCapture', side_effect=Saida),
            patch('voz_local.core.install_offline_guard'),
        ):
            meeting._record(tmp, '', saida, stop, [0.0, 0.0], conn)
            self.assertTrue(all(c.args[0].get('ok') for c in conn.send.call_args_list))
            pcm = meeting.read_system(Path(tmp), 0, int(12 * meeting.RATE))
            mic = meeting.read_pcm(Path(tmp) / 'mic.pcm', 0, int(12 * meeting.RATE))
        self.assertGreater(np.max(np.abs(pcm[:16000])), 0.1)
        self.assertLess(np.max(np.abs(pcm[3 * 16000 : 4 * 16000])), 0.001)
        self.assertGreater(np.max(np.abs(pcm[11 * 16000 :])), 0.4)
        primeira_amostra = np.flatnonzero(pcm > 0.4)[0] / meeting.RATE
        self.assertAlmostEqual(primeira_amostra, 10.99, delta=0.025)
        self.assertAlmostEqual(np.flatnonzero(mic > 0.5)[0] / meeting.RATE, primeira_amostra, delta=0.005)
        self.assertEqual(set(opens), {'fone'})

    def test_saida_explicita_volta_no_mesmo_id(self):
        self.simular('fone')

    def test_modo_todas_recupera_id_conhecido(self):
        self.simular('')
