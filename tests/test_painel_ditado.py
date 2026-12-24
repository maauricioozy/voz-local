"""Painel de ditado: um editor só, ações por estado, prévia reversível e avisos que ficam.

Janela real com motor, teclado e destino substituídos, como em test_janela. Textos fictícios.
"""

import dataclasses
import sys
import threading
import unittest
from unittest.mock import patch

from test_janela import JanelaBase
from PySide6.QtGui import QColor, QFontDatabase, QTextCharFormat, QTextCursor
from PySide6.QtWidgets import QLabel

from voz_local import theme
from voz_local.core import Settings
from voz_local.native import Focus
from voz_local.overlay import ensure_local_fonts
from voz_local.painel_ditado import EditorDitado, atalhos, gesto, modo_texto, nome_atalho

RASCUNHO = 'Rascunho fictício.'
FINAL = 'Texto final completo.'
TRACO = QTextCharFormat.UnderlineStyle


class PainelBase(JanelaBase):
    def setUp(self, **settings):
        # No app, erro de desenho só vai para o log. Aqui ele reprova o teste.
        registro = patch('traceback.print_exc')
        self.registro = registro.start()
        self.addCleanup(registro.stop)
        super().setUp(**settings)
        self.p, self.editor = self.w.painel, self.w.text_box

    def tearDown(self):
        self.registro.assert_not_called()

    def revisar(self):
        self.w.preview_start()
        self.assertEqual(self.w.state, 'recording')
        self.w.capture.started_at -= 2.0  # 2 s já "falados" no WAV injetado
        self.w.next_preview = float('inf')

    def dizer(self, texto):
        self.w.preview_seq += 1
        self.w.partial_done(self.w.gate.number, self.w.preview_seq, 0.0, texto)

    def concluir(self):
        self.w.stop()
        self.pump(lambda: self.w.state == 'idle')

    def falhar(self):
        self.revisar()
        with patch.object(self.engine, 'run', side_effect=RuntimeError('Falha fictícia')):
            self.concluir()

    def visiveis(self):
        botoes = {
            'concluir': self.p.stop_button,
            'copiar': self.p.copy_button,
            'gravar': self.p.start_button,
            'cancelar': self.p.cancel_button,
            'mais': self.p.mais,
        }
        return {nome for nome, botao in botoes.items() if not botao.isHidden()}


class Folha(PainelBase):
    def test_um_editor_com_o_original_sob_demanda(self):
        self.assertTrue(self.p.ver_original.isHidden())
        self.w.raw_box.setPlainText('texto bruto fictício')
        self.editor.setPlainText('Texto fictício.')
        self.assertTrue(self.p.original.isHidden())
        self.assertFalse(self.p.ver_original.isHidden())
        self.p.ver_original.click()
        self.assertFalse(self.p.original.isHidden())
        self.assertFalse(self.editor.isHidden())
        self.p.ver_original.click()
        self.assertTrue(self.p.original.isHidden())

    def test_acoes_acompanham_o_estado(self):
        self.assertEqual(self.visiveis(), {'gravar', 'mais'})
        self.assertEqual(self.p.start_button.property('primary'), 'true')
        self.revisar()
        self.assertEqual(self.visiveis(), {'concluir', 'cancelar'})
        self.assertEqual(self.p.stop_button.text(), 'Concluir')
        solta, parar = threading.Event(), self.w.capture.stop
        self.addCleanup(solta.set)
        self.w.capture.stop = lambda: (solta.wait(2), parar())[1]
        self.w.stop()
        self.assertEqual(self.visiveis(), {'cancelar'})
        solta.set()
        self.pump(lambda: self.w.state == 'idle')
        self.assertEqual(self.visiveis(), {'copiar', 'gravar', 'mais'})
        self.assertEqual(self.p.start_button.property('primary'), 'false')
        self.assertEqual(self.editor.toPlainText(), FINAL)
        self.native.insert.assert_not_called()

    def test_copia_vazia_preserva_a_area_de_transferencia(self):
        area = self.app.clipboard()
        area.setText('Conteúdo anterior fictício')
        for vazio in ('', ' \n '):
            self.editor.setPlainText(vazio)
            self.w.copy()
            self.assertEqual(area.text(), 'Conteúdo anterior fictício')
        self.assertIn('Ainda não há texto', self.w.status.text())
        self.editor.setPlainText('Texto fictício para copiar.')
        self.p.copy_button.click()
        self.assertEqual(area.text(), 'Texto fictício para copiar.')
        self.assertEqual(self.p.copy_button.text(), 'Copiado')

    def test_texto_anterior_volta_e_descartar_apaga_tudo(self):
        self.editor.setPlainText('Primeiro texto fictício.')
        self.editor.setPlainText('Segundo texto fictício.')
        self.p.acao_voltar.trigger()
        self.assertEqual(self.editor.toPlainText(), 'Primeiro texto fictício.')
        self.p.acao_voltar.trigger()
        self.assertEqual(self.editor.toPlainText(), 'Segundo texto fictício.')
        self.w.raw_box.setPlainText('texto bruto fictício')
        self.p.acao_descartar.trigger()
        self.assertEqual(self.editor.toPlainText() + self.w.raw_box.toPlainText(), '')
        self.assertFalse(self.editor.pode_voltar())
        self.assertFalse(self.editor.document().isUndoAvailable())
        self.assertEqual(self.visiveis(), {'gravar', 'mais'})

    def test_onda_e_relogio_seguem_a_gravacao(self):
        self.assertTrue(self.p.onda.isHidden())
        self.revisar()
        self.assertFalse(self.p.onda.isHidden())
        self.w.record_started -= 65
        self.p._pulsar()
        self.assertGreater(self.p.onda.niveis[-1], 0)
        self.assertEqual(self.p.relogio.text(), '1:05')
        self.concluir()
        self.assertTrue(self.p.onda.isHidden())
        self.assertFalse(self.p._pulso.isActive())

    def test_foco_segue_a_acao_e_nao_cai_em_cancelar(self):
        self.w.show()
        self.p.start_button.setFocus()
        self.revisar()
        self.assertIs(self.p.focusWidget(), self.p.stop_button)
        self.concluir()
        self.assertIs(self.p.focusWidget(), self.p.copy_button)

    def test_foco_de_outra_aba_fica_onde_esta(self):
        self.w.show()
        self.p.start_button.setFocus()
        self.w.tabs.setCurrentWidget(self.w.dict_tabs)
        self.w.dict_search.setFocus()
        self.revisar()
        self.assertIs(self.w.focusWidget(), self.w.dict_search)


class Previa(PainelBase):
    def test_previa_nao_mexe_no_rascunho_na_selecao_nem_no_desfazer(self):
        self.editor.setPlainText(RASCUNHO)
        cursor = self.editor.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.End)
        cursor.insertText(' Emenda.')
        cursor.setPosition(0)
        cursor.setPosition(8, QTextCursor.MoveMode.KeepAnchor)
        self.editor.setTextCursor(cursor)
        documento, mudou = self.editor.document(), []
        passos = documento.availableUndoSteps()
        self.editor.textChanged.connect(lambda: mudou.append(True))

        self.w.dictation_preview('Trecho firme', 'trecho provisório')
        self.assertEqual(self.editor.texto_da_previa(), 'Trecho firme trecho provisório')
        bloco = documento.lastBlock()
        faixas = bloco.layout().formats()
        self.assertEqual(
            [f.format.underlineStyle() for f in faixas], [TRACO.SingleUnderline, TRACO.DashUnderline]
        )
        for faixa in faixas:
            self.assertEqual(faixa.format.underlineColor(), QColor(theme.ACCENT))
        self.assertEqual(self.editor.toPlainText(), RASCUNHO + ' Emenda.')
        self.assertEqual(self.editor.textCursor().selectedText(), 'Rascunho')

        self.w.dictation_preview('', '')
        self.assertEqual(self.editor.texto_da_previa(), '')
        self.assertEqual(self.editor.textCursor().selectedText(), 'Rascunho')
        self.assertEqual(documento.availableUndoSteps(), passos)
        self.assertEqual(mudou, [])
        self.editor.undo()
        self.assertEqual(self.editor.toPlainText(), RASCUNHO)

    def test_posicoes_contam_emoji_como_o_qt(self):
        editor = EditorDitado()
        editor.setPlainText('Olá 😀')
        editor.mostrar_previa('Bom 😀', 'dia')
        bloco = editor.document().lastBlock()
        self.assertEqual([(f.start, f.length) for f in bloco.layout().formats()], [(7, 7), (14, 3)])

    def test_previa_do_motor_some_no_final_e_um_desfazer_traz_o_rascunho(self):
        self.editor.setPlainText(RASCUNHO)
        self.revisar()
        self.preview_once()
        self.assertEqual(self.editor.texto_da_previa(), 'Frase parcial')
        self.assertEqual(self.editor.toPlainText(), RASCUNHO)
        self.assertTrue(self.editor.isReadOnly())
        self.concluir()
        self.assertEqual(self.editor.texto_da_previa(), '')
        self.assertEqual(self.editor.toPlainText(), FINAL)
        self.assertFalse(self.editor.isReadOnly())
        self.editor.undo()
        self.assertEqual(self.editor.toPlainText(), RASCUNHO)

    def test_primeiro_ditado_aceita_correcao_com_desfazer(self):
        self.revisar()
        self.concluir()
        self.editor.textCursor().insertText('Olá. ')
        self.assertEqual(self.editor.toPlainText(), 'Olá. ' + FINAL)
        self.editor.undo()
        self.assertEqual(self.editor.toPlainText(), FINAL)

    def test_cancelar_limpa_a_previa_e_devolve_o_rascunho_editavel(self):
        self.editor.setPlainText(RASCUNHO)
        self.revisar()
        self.dizer('Hipótese fictícia')
        self.assertEqual(self.editor.texto_da_previa(), 'Hipótese fictícia')
        self.w.cancel()
        self.assertEqual(self.editor.texto_da_previa(), '')
        self.assertEqual(self.editor.toPlainText(), RASCUNHO)
        self.assertFalse(self.editor.isReadOnly())
        self.assertEqual(self.visiveis(), {'copiar', 'gravar', 'mais'})

    def test_ditado_em_outro_app_nao_usa_a_previa_do_editor(self):
        self.start()
        self.dizer('Hipótese fictícia')
        self.assertEqual(self.editor.texto_da_previa(), '')
        self.assertFalse(self.editor.isReadOnly())


class Avisos(PainelBase):
    def test_falha_fica_a_vista_e_a_nova_tentativa_recupera(self):
        self.falhar()
        self.assertIn('Falha fictícia', self.p.aviso_texto.text())
        self.w.set_status('Outra mensagem qualquer.')
        self.assertFalse(self.p.aviso.isHidden())
        self.assertFalse(self.p.retry.isHidden())
        self.p.retry.click()
        self.pump(lambda: self.w.state == 'idle')
        self.assertTrue(self.p.aviso.isHidden())
        self.assertEqual(self.editor.toPlainText(), FINAL)

    def test_dispensar_o_aviso_mantem_o_audio_no_menu(self):
        self.falhar()
        self.p.entendi.click()
        self.assertTrue(self.p.aviso.isHidden())
        self.p._preparar_menu()
        self.assertTrue(self.p.acao_repetir.isEnabled())

    def test_modelo_que_nao_carrega_pode_ser_carregado_de_novo(self):
        self.w.warm_completed({'error': 'Modelo fictício ausente'})
        self.assertIn('Modelo fictício ausente', self.p.aviso_texto.text())
        self.assertFalse(self.p.start_button.isEnabled())
        self.p.recarregar.click()
        self.pump(lambda: self.w.engine_ready)
        self.assertTrue(self.p.aviso.isHidden())
        self.assertTrue(self.p.start_button.isEnabled())

    def test_fala_vazia_avisa_e_mantem_o_rascunho(self):
        self.editor.setPlainText(RASCUNHO)
        self.engine.final_text = ''
        self.revisar()
        self.concluir()
        self.assertEqual(self.editor.toPlainText(), RASCUNHO)
        self.assertIn('Nenhuma fala reconhecida', self.p.aviso_texto.text())
        self.assertFalse(self.p.aviso.isHidden())

    def test_sem_campo_de_destino_o_texto_fica_no_editor(self):
        self.native.focus.return_value = Focus((), False, 'Nenhum campo fictício.')
        self.start()
        self.w.on_release()
        self.pump(lambda: self.w.state == 'idle')
        self.assertEqual(self.editor.toPlainText(), FINAL)
        self.assertFalse(self.p.aviso.isHidden())
        self.assertFalse(self.p.copy_button.isHidden())


class Textos(unittest.TestCase):
    def conf(self, **mudancas):
        base = Settings(
            model_path='modelo-ficticio', device='cuda', compute_type='float16', hotkey='ctrl+alt'
        )
        return dataclasses.replace(base, **mudancas)

    def test_modo_so_promete_ao_vivo_quando_ele_funciona(self):
        outro = 'ctrl+shift+f9'
        casos = [
            ({}, 'Só no fim', False),
            ({'live_field': True}, 'Ao vivo ligado', True),
            ({'live_field': True, 'hotkey': outro}, 'Só no fim', False),
            ({'live_field': True, 'hotkey': outro, 'recording_mode': 'toggle'}, 'Ao vivo ligado', True),
            ({'live_field': True, 'auto_insert': False}, 'Fica aqui', False),
        ]
        for mudancas, rotulo, vivo in casos:
            with self.subTest(**mudancas):
                nome, explicacao, ligado = modo_texto(self.conf(**mudancas))
                self.assertEqual((nome, ligado), (rotulo, vivo))
                self.assertTrue(explicacao)

    def test_atalho_e_gesto_vem_da_configuracao(self):
        self.assertEqual(nome_atalho('ctrl+alt'), 'Ctrl + Alt')
        self.assertEqual(nome_atalho('ctrl+shift+f9'), 'Ctrl + Shift + F9')
        self.assertIn('segure', gesto(self.conf()))
        self.assertIn('toque', gesto(self.conf(recording_mode='toggle')))
        enxuta = self.conf(mouse_buttons=False, paste_last_hotkey='', fix_text_enabled=False)
        self.assertEqual(
            [linha.split(':')[0] for linha in atalhos(enxuta).splitlines()],
            ['Ctrl + Alt', 'Ctrl + Win', 'Esc'],
        )


class Uso(PainelBase):
    @unittest.skipUnless(sys.platform == 'win32', 'A escrita ao vivo no campo existe só no Windows')
    def test_painel_acompanha_a_troca_de_modo_e_leva_a_opcao(self):
        self.w.set_live_field(True)
        self.assertEqual((self.p.modo.text(), self.p.modo.property('vivo')), ('Ao vivo ligado', 'true'))
        self.w.set_live_field(False)
        self.assertEqual((self.p.modo.text(), self.p.modo.property('vivo')), ('Só no fim', 'false'))
        self.p.modo.click()
        self.assertIs(self.w.tabs.currentWidget(), self.w.settings_page)

    def test_privacidade_conta_o_que_o_app_le(self):
        texto = ' '.join(rotulo.text() for rotulo in self.w.privacy_page.findChildren(QLabel))
        self.assertIn('Aprender com minhas correções (opcional): depois de colar, lê o texto', texto)
        self.assertIn('Escrever no campo enquanto falo (opcional): lê o texto do campo só na memória', texto)


class Medidas(PainelBase):
    """Com o tema e as fontes do Windows, para o texto medir aqui o que mede na tela."""

    def setUp(self):
        ensure_local_fonts()
        if 'Segoe UI' not in QFontDatabase.families():
            self.skipTest('Sem as fontes do Windows, a medida do texto não é a real.')
        self.addCleanup(self.app.setStyleSheet, self.app.styleSheet())
        theme.apply(self.app)
        super().setUp()
        self.medir(940, 680)

    def medir(self, largura, altura):
        self.w.resize(largura, altura)
        self.w.show()
        self.assentar()

    def assentar(self):
        for _ in range(6):
            self.app.processEvents()

    def sem_corte_na_largura(self):
        vista = self.p.viewport()
        self.assertLessEqual(self.p.widget().width(), vista.width())
        for controle in (
            self.p.stop_button,
            self.p.copy_button,
            self.p.start_button,
            self.p.cancel_button,
            self.p.mais,
            self.p.modo,
        ):
            if controle.isVisible():
                self.assertLess(
                    controle.mapTo(vista, controle.rect().topRight()).x(), vista.width(), controle.text()
                )

    def test_cabe_em_940_por_680_sem_rolar(self):
        self.editor.setPlainText('Frase fictícia para revisar. ' * 60)
        for etapa in ('parado', 'gravando'):
            with self.subTest(etapa=etapa):
                if etapa == 'gravando':
                    self.revisar()
                self.assentar()
                self.assertEqual((self.w.width(), self.w.height()), (940, 680))
                self.assertEqual(self.p.verticalScrollBar().maximum(), 0)
                self.sem_corte_na_largura()

    def test_janela_menor_alcanca_tudo_sem_cortar_na_largura(self):
        self.medir(760, 480)
        self.sem_corte_na_largura()
        self.p.ensureWidgetVisible(self.p.uso)
        self.assentar()
        base = self.p.uso.mapTo(self.p.viewport(), self.p.uso.rect().bottomLeft()).y()
        self.assertLessEqual(base, self.p.viewport().height())

    def test_erro_com_caminho_longo_nao_alarga_a_janela(self):
        self.w.set_status('Falha local: C:' + '\\pasta-ficticia' * 16)
        self.assentar()
        self.assertEqual(self.w.width(), 940)
        self.sem_corte_na_largura()


class Contraste(unittest.TestCase):
    @staticmethod
    def razao(a, b):
        def luz(cor):
            canais = [
                c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4
                for c in (cor.redF(), cor.greenF(), cor.blueF())
            ]
            return 0.2126 * canais[0] + 0.7152 * canais[1] + 0.0722 * canais[2]

        claro, escuro = sorted((luz(QColor(a)), luz(QColor(b))), reverse=True)
        return (claro + 0.05) / (escuro + 0.05)

    def test_texto_do_tema_passa_de_quatro_e_meio(self):
        t = theme
        self.assertEqual(t.ACCENT, '#0F7B6C')
        for texto, fundo in (
            ('#FFFFFF', t.ACCENT),
            ('#FFFFFF', t.ACCENT_INK),
            (t.T1, t.SHEET),
            (t.T2, t.GROUND),
            (t.T3, t.GROUND),
            (t.T3, t.SURFACE),
            (t.T3, t.SHEET),
            (t.ACCENT, t.GROUND),
            (t.ACCENT_INK, t.WASH),
            (t.ACCENT_INK, t.SHEET),
            (t.T1, t.WASH),
            (t.T1, t.CAUTION),
        ):
            with self.subTest(texto=texto, fundo=fundo):
                self.assertGreaterEqual(self.razao(texto, fundo), 4.5)


if __name__ == '__main__':
    unittest.main()
