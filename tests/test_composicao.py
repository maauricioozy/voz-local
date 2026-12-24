"""Contratos do ditado nativo, sem enviar teclas ao sistema."""

import ctypes
import os
import sys
import unittest
from unittest.mock import Mock, patch
from voz_local.composicao import (
    Composicao,
    CampoAlterado,
    EditorWin32,
    EditorAcessivel,
    Leitura,
    SemIntervalo,
)
from voz_local.streaming import PhrasePreview
from voz_local.native import Native, Focus
from test_texto_no_campo import Campo


class Frases(unittest.TestCase):
    def test_corrige_duas_hipoteses_iguais(self):
        p = PhrasePreview()
        p.feed('O primeiro item é café. O segundo item é café.')
        p.feed('O primeiro item é café. O segundo item é café.')
        p.feed('O primeiro item é café. O segundo item é pão de queijo.')
        self.assertEqual(
            p.stable + ' ' + p.tentative, 'O primeiro item é café. O segundo item é pão de queijo.'
        )

    def test_pausa_mantem_repeticao_real_e_preserva_silencio(self):
        p = PhrasePreview()
        p.feed('Café de novo. Café', pause=(2.5, 3))
        self.assertEqual(p.start, 2.5)
        p.feed('Café de novo.', window_start=2.5)
        p.feed('', window_start=2.5)
        self.assertEqual((p.stable + ' ' + p.tentative).strip(), 'Café de novo. Café de novo.')
        with self.assertRaises(ValueError):
            p.feed('Tarde', window_start=0)

    def test_deslizamento_sem_duplicar(self):
        p = PhrasePreview()
        p.feed('um dois três quatro cinco')
        p.feed('ois três quatro cinco seis', window_start=1.8)
        self.assertEqual((p.stable + ' ' + p.tentative).strip(), 'um dois três quatro cinco seis')

    def test_leitura_transitoria_nao_repete_a_escrita(self):
        editor = Mock()
        vazio = Leitura('', '', '')
        editor.ler.side_effect = [vazio, vazio, SemIntervalo(), Leitura('Oi', '', '')]
        c = Composicao(editor)
        c.atualizar('Oi', lambda: True)
        editor.substituir.assert_called_once_with('Oi', vazio)

    def test_provedor_chromium_vazio(self):
        n = Mock()
        origem = Focus((101, 10, (11,)), True, kind='50026/Chrome/ro=False')
        ed = EditorAcessivel(n, origem)
        for br in ('\n', '\ufffc', ''):
            p = Mock()
            p.GetSelection.return_value.Length = 1
            p.GetSelection.return_value.GetElement.return_value.GetText.return_value = ''
            p.DocumentRange.GetText.return_value = br
            left, right = Mock(), Mock()
            left.GetText.return_value = ''
            right.GetText.return_value = br
            p.DocumentRange.Clone.side_effect = [left, right]
            with patch.object(ed, '_padrao', return_value=p):
                self.assertEqual(ed.ler(), Leitura('', '', ''))

    def test_nao_le_quando_senha_ou_destino_desconhecido(self):
        n = Mock()
        for f in (Focus((1, 2), False, 'Campo protegido.'), Focus((1, 2), True, privacy_unknown=True)):
            with self.assertRaises(CampoAlterado):
                Native.composicao(n, f)
        n.edit_hwnd.assert_not_called()
        n.ax.GetFocusedElement.assert_not_called()


class Protecao(Campo):
    def test_revisao_sem_fala_preserva_rascunho_e_original(self):
        self.w.text_box.setPlainText('Rascunho')
        self.w.raw_box.setPlainText('Anterior')
        self.engine.final_text = ''
        self.w.preview_start()
        self.finish()
        self.assertEqual(self.w.text_box.toPlainText(), 'Rascunho')
        self.assertEqual(self.w.raw_box.toPlainText(), 'Anterior')
        self.assertEqual(self.w.last_metrics['outcome'], 'empty')

    def test_revisao_voluntaria_nao_acusa_bloqueio(self):
        self.w.preview_start()
        self.finish()
        self.assertIn('revisar', self.w.status.text())
        self.assertNotIn('bloqueada', self.w.status.text())

    def test_ctrl_alt_rearma_quando_chromium_demora(self):
        from test_ctrl_alt_ao_vivo import FakeKeys

        self.w.hotkeys.modifier_only = True
        self.native.focus.return_value = Focus((55, 9), False)
        self.native.can_lift.return_value = True
        with patch('voz_local.app.PhysicalKeys', FakeKeys), patch('voz_local.app.sys.platform', 'win32'):
            self.start()
            self.assertIsNone(self.w.lift_keys)
            self.native.focus.return_value = Focus((55, 9, (3,)), True)
            self.native.modifiers_down.return_value = True
            self.w.retry_origin()
            self.assertTrue(self.w.lift_keys.alive)
            self.say('Apareceu')
            self.assertEqual(self.field, 'Apareceu')
            self.w.cancel()
            self.assertIsNone(self.w.lift_keys)

    def test_foco_tardio_na_mesma_janela_nao_recebe_texto(self):
        self.native.focus.return_value = Focus((55, 9), False)
        self.start()
        self.w.record_started -= 2
        self.native.focus.return_value = Focus((55, 9, (3,)), True)
        self.w.retry_origin()
        self.assertFalse(self.w.origin_retry)
        self.assertTrue(self.w.gate.tainted)
        self.finish()
        self.native.composicao.assert_not_called()
        self.native.insert.assert_not_called()

    def test_senha_tardia_bloqueia_todas_as_retentativas(self):
        self.native.focus.return_value = Focus((77, 8), False)
        self.start()
        self.native.focus.return_value = Focus((77, 8, (7,)), False, 'Campo protegido.')
        self.w.retry_origin()
        self.assertFalse(self.w.origin_retry)
        self.assertTrue(self.w.gate.tainted)
        self.finish()
        self.native.composicao.assert_not_called()
        self.native.insert.assert_not_called()

    def test_cursor_movido_esc_nao_apaga_prefixo(self):
        self.field = 'ANTES | '
        self.start()
        self.say('texto teste')
        self.back = len('texto teste')
        self.w.cancel()
        self.assertEqual(self.field, 'ANTES | texto teste')
        self.assertIn('Confira'.lower(), self.w.status.text().lower())

    def test_cursor_movido_sem_nova_previa_bloqueia_ponto_e_enter(self):
        self.field = 'ANTES | '
        self.w.settings.press_enter_command = True
        self.engine.final_text = 'Texto teste. Aperte enter.'
        self.start()
        self.say('Texto teste')
        self.back = len('Texto teste')
        self.finish()
        self.assertEqual(self.field, 'ANTES | Texto teste')
        self.native.press_enter.assert_not_called()
        self.assertEqual(self.w.last_metrics['outcome'], 'blocked')

    def test_mudar_campo_antes_da_primeira_letra_bloqueia(self):
        self.field = 'Pronto '
        self.start()
        self.field += 'escrito'
        self.say('outra frase')
        self.finish()
        self.assertEqual(self.field, 'Pronto escrito')
        self.assertNotEqual(self.w.last_metrics['outcome'], 'injected')

    def test_selecao_anterior_fica_intacta(self):
        self.field = 'antes e depois'
        self.back = 8
        self.selecao = 2
        self.start()
        self.say('outro')
        self.finish()
        self.assertEqual(self.field, 'antes e depois')
        self.assertFalse(self.trocas)

    def test_texto_ao_redor_repetido(self):
        self.field = 'igualigual'
        self.back = 5
        self.start()
        self.say('igual')
        self.say('iguais')
        self.assertEqual(self.field, 'igualiguaisigual')
        self.w.cancel()
        self.assertEqual(self.field, 'igualigual')

    def test_foco_perdido_nao_reescreve_nem_repete_ao_final(self):
        self.start()
        self.say('texto teste')
        self.native.serial.return_value = 2
        self.native.focus.return_value = Focus(('outra',), True)
        self.w.tick()
        self.assertTrue(self.w.gate.tainted)
        self.finish()
        self.assertEqual(self.field, 'texto teste')
        self.assertNotEqual(self.w.last_metrics['outcome'], 'injected')

    def test_sem_intervalo_insere_so_no_final(self):
        self.native.composicao.side_effect = SemIntervalo()
        self.start()
        self.say('Em andamento')
        self.assertEqual(self.field, '')
        self.finish()
        self.assertEqual(self.field, self.engine.final_text)
        self.assertEqual(self.w.last_metrics['live_route'], 'sem_intervalo')

    def test_duas_previsoes_iguais_nao_congelam_erro(self):
        self.start()
        self.say('Primeiro café. Depois café')
        self.say('Primeiro café. Depois café')
        self.say('Primeiro café. Depois pão de queijo')
        self.assertEqual(self.field, 'Primeiro café. Depois pão de queijo')
        self.assertEqual(self.w.live_stats['live_updates'], 2)
        self.w.cancel()


@unittest.skipUnless(sys.platform == 'win32', 'Controle RichEdit somente no Windows')
class EditorReal(unittest.TestCase):
    def setUp(self):
        from ctypes import wintypes as w

        u = ctypes.WinDLL('user32')
        self.dll = ctypes.WinDLL('msftedit')
        u.CreateWindowExW.argtypes = [
            w.DWORD,
            w.LPCWSTR,
            w.LPCWSTR,
            w.DWORD,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            w.HWND,
            w.HMENU,
            w.HINSTANCE,
            w.LPVOID,
        ]
        u.CreateWindowExW.restype = w.HWND
        u.DestroyWindow.argtypes = [w.HWND]
        u.SetWindowTextW.argtypes = [w.HWND, w.LPCWSTR]
        h = u.CreateWindowExW(0, 'RICHEDIT50W', '', 0x80000004, 0, 0, 700, 200, None, None, None, None)
        self.assertTrue(h)
        self.addCleanup(u.DestroyWindow, h)
        f = Focus((h, os.getpid()), True)
        n = Mock()
        n.u = u
        n.focus.return_value = f
        n.edit_hwnd.return_value = (h, True)
        n._win_replacesel = lambda hwnd, text: Native._win_replacesel(n, hwnd, text)
        self.ed = EditorWin32(n, f, h, True)
        self.set_text = lambda txt: u.SetWindowTextW(h, txt)

    def test_unicode_cancelar_e_confirmar_sem_setas(self):
        self.set_text('📌 Já\r\nantes |  | depois')
        self.ed._mensagem(0x00B1, 14, 14)
        original = self.ed.ler()
        self.assertEqual(original.antes, '📌 Já\nantes | ')
        c = Composicao(self.ed)
        c.atualizar('texto leve', lambda: True)
        c.atualizar('Texto leve e útil.', lambda: True, final=True)
        self.assertEqual(self.ed.ler().texto, original.antes + 'Texto leve e útil.' + original.depois)
        c.atualizar('', lambda: True, final=True)
        self.assertEqual(self.ed.ler(), original)

    def test_acima_de_3900_nao_confia_em_substring(self):
        self.set_text('X' * 4200 + 'duplicado')
        self.ed._mensagem(0x00B1, 4200, 4200)
        c = Composicao(self.ed)
        c.atualizar('duplicado', lambda: True)
        self.ed._mensagem(0x00B1, 11, 11)
        with self.assertRaises(CampoAlterado):
            c.atualizar('', lambda: True)
        self.assertEqual(self.ed.ler().texto, 'X' * 4200 + 'duplicado' * 2)
