"""Usa o botão real da janela e um WAV de teste sem reservar teclas nem ler o microfone."""

import os
import threading
from unittest.mock import patch
from voz_local.reopen import reveal_existing, serve_reopen
from PySide6.QtWidgets import QDialog
from test_janela import JanelaBase


class IntegracaoCalibracao(JanelaBase):
    def test_bloqueia_comandos_de_campo_e_retomada(self):
        w = self.w
        w.text_box.setPlainText('rascunho original')
        with patch('voz_local.audio.Capture.start', side_effect=AssertionError('microfone real')):
            w.calibrar_btn.click()
            dialog = w.calibracao_dialog
            self.assertIsInstance(dialog, QDialog)
            self.addCleanup(lambda: w.calibracao_dialog and w.calibracao_dialog.reject())
            self.assertTrue(dialog.isVisible())
            w.calibrar_voz()
            self.assertIs(w.calibracao_dialog, dialog)
            w.on_press()
            w.on_hold_down()
            w.on_toggle_down()
            w.on_toggle()
            w.paste_last()
            w.fix_text()
            w.meeting_start()
            self.assertEqual(w.state, 'idle')
            self.assertFalse(w.recorder.active)
            self.assertEqual(self.inserted, [])
            self.assertEqual(w.text_box.toPlainText(), 'rascunho original')
            dialog.reject()
            self.assertIsNone(w.calibracao_dialog)
            self.pump(lambda: w.engine_ready)
            self.start()
            w.cancel()

    def test_mostra_a_entrada_resolvida_e_orienta_a_primeira_gravacao(self):
        w = self.w
        with patch('voz_local.calibracao._microfone', return_value='MME|Microfone de teste'):
            w.calibrar_btn.click()
            self.addCleanup(lambda: w.calibracao_dialog and w.calibracao_dialog.reject())
            d = w.calibracao_dialog
            self.assertEqual(d.microfone.text(), 'Microfone de teste')
            self.assertIn('5 minutos', d.apoio.text())
            self.assertIn('atalhos de ditado', d.apoio.text())
            self.assertFalse(d.sessao.gravadas)
            self.assertIsNone(d._captura)
            d.reject()

    def test_menu_e_segunda_instancia_reusam_um_painel(self):
        w = self.w
        server = serve_reopen(self.app, w.reveal, w.calibrar_voz)
        self.addCleanup(server.close)
        self.addCleanup(lambda: w.calibracao_dialog and w.calibracao_dialog.reject())
        enviado = []
        envio = threading.Thread(target=lambda: enviado.append(reveal_existing(os.getpid(), calibrar=True)))
        envio.start()
        self.pump(lambda: not envio.is_alive())
        envio.join()
        self.assertEqual(enviado, [True])
        self.pump(lambda: w.calibracao_dialog is not None)
        dialog = w.calibracao_dialog
        menu = w.tray.contextMenu()
        next(a for a in menu.actions() if a.text() == 'Calibrar voz').trigger()
        self.assertIs(w.calibracao_dialog, dialog)
        self.assertTrue(dialog.isVisible())
        dialog.reject()
        self.pump(lambda: w.engine_ready)

    def test_saida_pela_bandeja_espera_cancelar_a_avaliacao(self):
        w = self.w
        w.calibrar_btn.click()
        d = w.calibracao_dialog
        d.sessao._gravadas = set(range(len(d.sessao.frases)))
        d._refletir()
        iniciou, liberar = threading.Event(), threading.Event()

        def avaliar(cancelar, progresso):
            iniciou.set()
            liberar.wait(5)
            if cancelar.is_set():
                raise InterruptedError()

        d.sessao.avaliar = avaliar
        with patch.object(w, 'close') as fechar:
            d.avaliar.click()
            self.pump(iniciou.is_set)
            w.exit_app()
            try:
                self.assertTrue(d._parar.is_set())
                fechar.assert_not_called()
                self.assertIs(w.calibracao_dialog, d)
            finally:
                liberar.set()
            self.pump(lambda: w.calibracao_dialog is None)
            fechar.assert_called_once()
            self.assertTrue(w.closing)

    def test_nao_interrompe_um_ditado(self):
        self.start()
        self.w.calibrar_voz()
        self.assertIsNone(self.w.calibracao_dialog)
        self.assertEqual(self.w.state, 'recording')
        self.w.cancel()
