"""Texto ao vivo no campo, inclusive a última palavra, ainda provisória.

Sem microfone, teclas reais ou SendInput: Native é falso e o campo é uma string em memória.
"""

import json
from pathlib import Path
from unittest.mock import patch
from voz_local.core import Settings
from voz_local.native import PartialInsertion
from voz_local.composicao import Composicao, Leitura, CampoAlterado
from test_janela import JanelaBase


class Campo(JanelaBase):
    def setUp(self, **settings):
        base = dict(live_field=True, show_live_text=False)
        base.update(settings)
        super().setUp(**base)
        self.field = ''
        self.back = 0  # back: distância do cursor até o fim do campo

        def insert(text, *_):
            i = len(self.field) - self.back
            self.field = self.field[:i] + text + self.field[i:]
            self.inserted.append(text)
            return len(text)

        def backspace(count, *_):
            i = len(self.field) - self.back
            self.field = self.field[: i - count] + self.field[i:]
            return count

        def move(count, *_):
            self.back = max(0, min(len(self.field), self.back - count))
            return abs(count)

        self.native.insert.side_effect = insert
        self.native.backspace.side_effect = backspace
        self.native.move.side_effect = move
        self.native.live_capable.return_value = True
        self.native.read_field.side_effect = lambda *_, **__: (self.field, False)
        self.selecao = 0
        self.trocas = []
        self.native.composicao.side_effect = lambda origem: Composicao(self)

    def ler(self):
        i = len(self.field) - self.back
        return Leitura(self.field[:i], self.field[i : i + self.selecao], self.field[i + self.selecao :])

    def selecionar(self, atual, alvo):
        if self.ler() != atual:
            raise CampoAlterado()
        self.back = len(alvo.trecho + alvo.depois)
        self.selecao = len(alvo.trecho)

    def substituir(self, texto, alvo):
        if self.ler() != alvo:
            raise CampoAlterado()
        self.trocas.append((alvo.trecho, texto))
        self.field = alvo.antes + alvo.depois
        self.back = len(alvo.depois)
        self.selecao = 0
        if texto:
            self.native.insert(texto)

    def say(self, text):
        self.w.preview_seq += 1
        self.w.partial_done(self.w.gate.number, self.w.preview_seq, 0.0, text)

    def finish(self):
        self.w.on_release()
        self.pump(lambda: self.w.state == 'idle')


class TextoNoCampoTests(Campo):
    def test_atalho_no_editor_do_voz_local_nao_duplica_o_resultado(self):
        import os, sys
        from voz_local.native import Focus

        if sys.platform != 'win32':
            self.skipTest('Destino Windows')
        self.native.focus.return_value = Focus((42, os.getpid(), (1,)), True)
        self.engine.final_text = 'Texto final completo.'
        self.start()
        self.assertTrue(self.w.review_only)
        self.say('Texto final')
        self.finish()
        self.assertEqual(self.w.text_box.toPlainText(), self.engine.final_text)
        self.native.composicao.assert_not_called()
        self.native.insert.assert_not_called()

    def test_palavra_confirmada_entra_durante_a_fala_e_o_final_so_completa(self):
        self.engine.final_text = 'Texto final completo.'
        self.start()
        self.say('Texto')
        self.assertEqual(self.field, 'Texto')
        self.say('Texto final')
        self.assertEqual(self.field, 'Texto final')
        self.say('Texto final completo')
        self.assertEqual(self.field, 'Texto final completo')
        self.finish()
        self.assertEqual(self.field, 'Texto final completo.')
        self.native.backspace.assert_not_called()
        self.assertEqual(self.w.last_metrics['outcome'], 'injected')
        self.assertEqual(self.w.last_metrics['inserted_chars'], len('Texto final completo.'))

    def test_final_diferente_apaga_e_redigita_so_o_fim(self):
        self.engine.final_text = 'Preciso mandar o relatório hoje.'
        self.start()
        self.say('Preciso mandar o relatorio')
        self.assertEqual(self.field, 'Preciso mandar o relatorio')
        self.finish()
        self.assertEqual(self.field, 'Preciso mandar o relatório hoje.')
        self.assertEqual(self.trocas[-1][0], 'orio')
        self.native.backspace.assert_not_called()

    def test_diferenca_longe_do_fim_corrige_no_lugar_sem_reescrever_tudo(self):
        dito = 'eu testei aqui em alguns momentos e nao esta funcionando como eu queria que funcionasse hoje cedo agora'
        self.engine.final_text = 'Eu testei aqui em alguns momentos e não está funcionando como eu queria que funcionasse hoje cedo.'
        self.start()
        self.say(dito[: -len(' agora')])
        self.assertEqual(self.field, dito[: -len(' agora')])
        self.finish()
        self.assertEqual(self.field, self.engine.final_text)
        self.assertEqual(self.back, 0, 'O cursor volta para o fim do texto.')
        apagados = sum(len(velho) for velho, _ in self.trocas)
        self.native.move.assert_not_called()
        # Só as letras erradas saem (e, a, a); "cedo" ganha só o ponto.
        self.assertEqual(apagados, 3)
        self.assertEqual(self.w.last_metrics['outcome'], 'injected')

    def test_fala_longa_com_diferencas_espalhadas_nao_apaga_texto_certo(self):
        from test_campo_vivo import TELA, FINAL

        self.engine.final_text = FINAL
        self.start()
        self.say(TELA)
        self.assertEqual(self.field, TELA)
        self.finish()
        self.assertEqual(self.field, FINAL)
        self.assertEqual(self.back, 0, 'O cursor volta para o fim do texto.')
        apagados = [len(velho) for velho, _ in self.trocas if velho]
        self.native.backspace.assert_not_called()
        self.assertGreater(len(apagados), 16, 'Mais de 16 trechos não pode cair no caminho que apaga tudo.')
        self.assertTrue(all(n <= 2 for n in apagados), apagados)
        self.assertEqual(self.w.last_metrics['outcome'], 'injected')

    def test_correcao_no_lugar_interrompida_nao_finge_sucesso(self):
        self.app.clipboard().setText('Rascunho anterior')
        dito = 'eu testei aqui em alguns momentos e nao esta funcionando como eu queria que funcionasse hoje cedo agora'
        self.engine.final_text = 'Eu testei aqui em alguns momentos e não está funcionando como eu queria que funcionasse hoje cedo.'
        self.start()
        self.say(dito)
        self.selecionar = lambda *_: None
        self.finish()
        self.assertNotEqual(self.w.last_metrics['outcome'], 'injected')
        self.assertEqual(self.app.clipboard().text(), self.w.text_box.toPlainText())
        self.assertIn('Ctrl+V', self.w.overlay.message)

    def test_previa_tambem_roda_com_o_texto_do_hud_desligado(self):
        self.start()
        self.w.schedule_preview()
        self.pump(lambda: not self.w.preview_busy)
        self.assertEqual(len(self.engine.partial_calls()), 1)
        self.assertEqual(self.w.overlay.stable + self.w.overlay.tentative, '')

    def test_modificador_apertado_nao_digita_e_o_final_entra_inteiro(self):
        self.start()
        self.native.modifiers_down.return_value = True
        self.say('Texto final')
        self.say('Texto final completo')
        self.assertEqual(self.field, '')
        self.native.modifiers_down.return_value = False
        self.finish()
        self.assertEqual(self.inserted, ['Texto final completo.'])

    def test_a_ultima_palavra_e_a_pontuacao_tambem_aparecem(self):
        self.start()
        self.say('Texto final. E')
        self.assertEqual(self.field, 'Texto final. E')

    def test_revisao_da_previa_reescreve_so_o_fim(self):
        self.start()
        self.say('Preciso mandar o relatorio do')
        self.assertEqual(self.field, 'Preciso mandar o relatorio do')
        self.say('Preciso mandar o relatório da cliente')
        self.assertEqual(self.field, 'Preciso mandar o relatório da cliente')
        self.assertEqual(self.trocas[-1][0], 'orio do')

    def test_hipotese_mais_curta_nao_apaga_o_que_entrou(self):
        self.start()
        self.say('Texto final completo')
        self.say('Texto final completo')
        self.say('Texto final')
        self.assertEqual(self.field, 'Texto final completo')
        self.native.backspace.assert_not_called()

    def test_diferenca_la_atras_pode_ser_corrigida_antes_do_final(self):
        self.engine.final_text = 'Preciso mandar o relatório do cliente hoje cedo.'
        self.start()
        self.say('preciso mandar o relatorio do cliente')
        self.assertEqual(self.field, 'preciso mandar o relatorio do cliente')
        self.w.preview.reset()
        self.say('Preciso mandar o relatorio do cliente hoje cedo')
        self.assertEqual(self.field, 'Preciso mandar o relatorio do cliente hoje cedo')
        self.native.backspace.assert_not_called()
        self.finish()
        self.assertEqual(self.field, 'Preciso mandar o relatório do cliente hoje cedo.')

    def test_fala_longa_corta_a_janela_num_segmento_confirmado(self):
        self.start()
        self.say('um dois tres quatro')
        self.say('um dois tres quatro cinco')
        self.assertEqual(self.w.preview_from, 0.0, 'Janela curta não corta.')
        self.w.preview_cuts = (self.w.preview_seq + 1, [(4.0, 2), (9.5, 4)], 10.0)
        self.say('um dois tres quatro cinco seis')
        self.assertEqual(self.w.preview_from, 4.0)
        self.assertEqual(self.w.preview.in_window, 3)
        self.w.preview_seq += 1
        self.w.partial_done(self.w.gate.number, self.w.preview_seq, 4.0, 'tres quatro cinco seis sete oito')
        self.assertEqual(self.w.preview.stable, 'um dois tres quatro cinco seis')
        self.assertEqual(self.field, 'um dois tres quatro cinco seis sete oito')

    def test_corte_com_contagem_diferente_e_ignorado(self):
        self.start()
        self.say('um dois tres quatro')
        self.say('um dois tres quatro cinco')
        self.w.preview_cuts = (self.w.preview_seq + 1, [(4.0, 2), (9.5, 9)], 10.0)
        self.say('um dois tres quatro cinco seis')
        self.assertEqual(self.w.preview_from, 0.0)

    def test_cancelar_apaga_o_que_entrou(self):
        self.start()
        self.say('Texto final')
        self.say('Texto final completo')
        self.w.cancel()
        self.assertEqual(self.field, '')
        self.assertEqual(self.w.state, 'idle')

    def test_fala_vazia_no_final_limpa_o_campo(self):
        self.engine.final_text = ''
        self.start()
        self.say('Texto final')
        self.say('Texto final completo')
        self.finish()
        self.assertEqual(self.field, '')
        self.assertEqual(self.w.last_metrics['outcome'], 'empty')

    def test_campo_alterado_pelo_usuario_nao_e_apagado(self):
        self.app.clipboard().setText('Rascunho anterior')
        self.engine.final_text = 'Texto diferente.'
        self.start()
        self.say('Texto final')
        self.say('Texto final completo')
        self.field = 'Outra coisa que a pessoa escreveu'
        self.finish()
        self.native.backspace.assert_not_called()
        self.assertEqual(self.field, 'Outra coisa que a pessoa escreveu')
        self.assertEqual(self.w.last_metrics['outcome'], 'blocked')
        self.assertEqual(self.app.clipboard().text(), self.engine.final_text)

    def test_editor_sem_resposta_na_18a_previa_copia_resultado_completo_sem_duplicar(self):
        self.app.clipboard().setText('rascunho')
        self.w.settings.press_enter_command = True
        self.engine.final_text = 'O primeiro item é café. O segundo é pão de queijo. Aperte enter.'
        self.start()
        for i in range(1, 18):
            self.say('Um teste ' + 'a' * i)
        self.assertEqual(self.w.live_stats['live_updates'], 17)
        anterior = self.field
        self.substituir = lambda *args: None
        self.say('Um teste que parou')
        self.assertEqual(self.w.live_stats['live_stop'], 'leitura_sem_resposta')
        self.finish()
        self.assertEqual(self.field, anterior)
        self.assertEqual(self.app.clipboard().text(), 'O primeiro item é café. O segundo é pão de queijo')
        self.assertIn('Ctrl+V', self.w.overlay.message)
        self.assertEqual(self.app.clipboard().text(), self.w.text_box.toPlainText())
        self.native.press_enter.assert_not_called()

    def test_insercao_interrompida_para_de_digitar_e_lembra_o_que_entrou(self):
        self.start()

        def parcial(text, *_):
            self.field += text[:3]
            raise PartialInsertion(3)

        self.native.insert.side_effect = parcial
        self.say('Texto final')
        self.say('Texto final completo')
        self.assertEqual(self.field, 'Tex')
        self.assertEqual(self.w.live_typed, '', 'Uma escrita parcial não é uma prévia confirmada.')
        self.assertTrue(self.w.live_broken)
        self.assertTrue(self.w.live_stop)
        self.say('Texto final completo agora')
        self.assertEqual(self.field, 'Tex')

    def test_editor_sem_suporte_fica_no_fluxo_antigo(self):
        self.native.live_capable.return_value = False
        self.start()
        self.say('Texto final')
        self.say('Texto final completo')
        self.assertEqual(self.field, '')
        self.finish()
        self.assertEqual(self.inserted, ['Texto final completo.'])

    def test_gravar_para_revisar_nunca_digita(self):
        self.w.preview_start()
        self.assertEqual(self.w.state, 'recording')
        self.say('Texto final')
        self.say('Texto final completo')
        self.assertEqual(self.field, '')
        self.w.stop()
        self.pump(lambda: self.w.state == 'idle')
        self.assertEqual(self.field, '')

    def test_bandeja_liga_desliga_salva_e_sincroniza(self):
        saved = lambda: json.loads((Path(self.temp.name) / 'settings.json').read_text(encoding='utf-8'))
        self.w.live_field_action.trigger()
        self.assertFalse(self.w.settings.live_field)
        self.assertFalse(self.w.live_field.isChecked())
        self.assertFalse(saved()['live_field'])
        self.w.live_field.setChecked(True)
        self.assertTrue(saved()['live_field'])
        self.assertTrue(self.w.live_field_action.isChecked())

    def test_falha_ao_salvar_devolve_os_controles(self):
        with patch.object(Settings, 'save', side_effect=OSError('Falha simulada')):
            self.w.live_field_action.trigger()
        self.assertTrue(self.w.settings.live_field)
        self.assertTrue(self.w.live_field.isChecked())
        self.assertTrue(self.w.live_field_action.isChecked())


class TextoNoCampoDesligadoTests(Campo):
    def setUp(self):
        super().setUp(live_field=False, show_live_text=True)

    def test_desligado_o_campo_so_recebe_o_final(self):
        self.start()
        self.say('Texto final')
        self.say('Texto final completo')
        self.assertEqual(self.field, '')
        self.assertIn('Texto final', self.w.overlay.stable)
        self.finish()
        self.assertEqual(self.inserted, ['Texto final completo.'])

    def test_padrao_de_fabrica_e_desligado(self):
        self.assertFalse(Settings().live_field)
