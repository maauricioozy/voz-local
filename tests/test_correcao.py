"""Atalho de correção: só corrige grafia, acento e pontuação; a trava recusa reescrita."""

import json
import subprocess
import unittest
from pathlib import Path
from unittest.mock import patch

from voz_local import correcao as c
from voz_local.modifier_chord import ComboTap
from voz_local.native import Focus
from test_janela import JanelaBase


class TravaTests(unittest.TestCase):
    def test_accepts_spelling_accents_and_punctuation(self):
        self.assertEqual(
            c.seguro(
                'nao vou conseguir ir amanha a reuniao fica pra sexta',
                'Não vou conseguir ir amanhã, a reunião fica pra sexta.',
            ),
            '',
        )
        self.assertEqual(
            c.seguro(
                'obrigado pelo retorno doutor vou ajustar as palavras chave',
                'Obrigado pelo retorno, doutor, vou ajustar as palavras-chave.',
            ),
            '',
        )

    def test_refuses_numbers_negations_synonyms_and_additions(self):
        self.assertIn('número', c.seguro('o orçamento é de 150 por dia', 'O orçamento é de 500 por dia.'))
        self.assertIn('negação', c.seguro('nao pause a campanha', 'Pause a campanha.'))
        self.assertTrue(
            c.seguro(
                'a campanha ta boa e o custo caiu bastante',
                'A campanha está excelente e o custo reduziu muito.',
            )
        )
        self.assertTrue(
            c.seguro(
                'vou mandar o relatorio hoje', 'Vou mandar o relatório completo e detalhado hoje para você.'
            )
        )
        self.assertIn('quebras', c.seguro('linha um\nlinha dois', 'Linha um. Linha dois.'))
        self.assertIn('emoji', c.seguro('fechado 👍', 'Fechado.'))
        self.assertIn('vazio', c.seguro('oi', ''))


class PassadaFixaTests(unittest.TestCase):
    def test_accents_keep_case_links_and_unknown_words(self):
        self.assertEqual(
            c.acentuar('Nao sei se ja vi o orcamento da reuniao'), 'Não sei se já vi o orçamento da reunião'
        )
        self.assertEqual(c.acentuar('a programacao e as variacoes'), 'a programação e as variações')
        self.assertEqual(
            c.acentuar('veja https://site.com/to/ta e ja@example.com'),
            'veja https://site.com/to/ta e ja@example.com',
        )
        self.assertEqual(c.acentuar('NAO esta pronto'), 'NÃO esta pronto')

    def test_abbreviation_case_restored(self):
        self.assertEqual(c.abreviacoes('vc pode ver?', 'VC pode ver?'), 'vc pode ver?')
        self.assertEqual(c.abreviacoes('o cpc caiu', 'O CPC caiu.'), 'O CPC caiu.')

    def test_revisar_falls_back_to_fixed_pass_when_model_rewrites_or_fails(self):
        with patch.object(c, 'corrigir', return_value=('A campanha está excelente hoje.', 1.0)):
            final, aviso, _ = c.revisar('a campanha ta boa ja')
        self.assertTrue(aviso)
        self.assertEqual(final, 'a campanha tá boa já')
        with patch.object(c, 'corrigir', side_effect=RuntimeError('x')):
            final, aviso, _ = c.revisar('nao sei')
        self.assertEqual((final, aviso.startswith('modelo indisponível')), ('não sei', True))
        with patch.object(c, 'corrigir', return_value=('VC viu o vídeo?', 1.0)):
            self.assertEqual(c.revisar('vc viu o video')[:2], ('vc viu o vídeo?', ''))

    def test_corretor_segue_a_escolha_entre_placa_e_processador(self):
        pedidos = []

        def roda(cmd, **_):
            pedidos.append(cmd)
            Path(cmd[cmd.index('-o') + 1]).write_text('Não sei.', encoding='utf-8')
            return subprocess.CompletedProcess(cmd, 0)

        with patch.object(c.subprocess, 'run', roda):
            self.assertEqual(c.revisar('nao sei', placa=True)[:2], ('Não sei.', ''))
            self.assertEqual(c.revisar('nao sei', placa=False)[:2], ('Não sei.', ''))
        self.assertNotIn('--device', pedidos[0])
        self.assertEqual(pedidos[1][pedidos[1].index('--device') + 1], 'none')

    def test_demora_vira_aviso_que_se_entende(self):
        with patch.object(c.subprocess, 'run', side_effect=subprocess.TimeoutExpired('llama-cli', 60)):
            final, aviso, _ = c.revisar('nao sei')
        self.assertEqual(final, 'não sei')
        self.assertEqual(aviso, 'o computador está ocupado e o corretor passou de 60 segundos')

    def test_long_text_is_not_sent(self):
        final, aviso, _ = c.revisar('a' * (c.MAX_CHARS + 1))
        self.assertIn('longo', aviso)


class ComboTapTests(unittest.TestCase):
    def test_three_keys_tapped_fire_once(self):
        t = ComboTap(3)
        t.update((False, False, False), now=0)
        self.assertIsNone(t.update((True, False, False), now=0.1))
        self.assertEqual(t.update((True, True, True), now=0.2), 'down')
        self.assertIsNone(t.update((False, True, False), now=0.3))
        self.assertEqual(t.update((False, False, False), now=0.4), 'tapped')

    def test_other_key_or_two_keys_do_not_fire(self):
        t = ComboTap(3)
        t.update((False, False, False), now=0)
        t.update((True, True, True), now=0.1)
        t.update((True, True, True), blocked=True, now=0.2)
        self.assertIsNone(t.update((False, False, False), now=0.3))
        t.update((True, False, True), now=0.4)
        self.assertIsNone(t.update((False, False, False), now=0.5))


class WindowFixTests(JanelaBase):
    def run_fix(self, field, final=('Não sei.', '', 0.1), changed=None):
        origin = Focus(('memória',), True)
        self.native.focus.return_value = origin
        reads = [field, changed or field]
        self.native.read_field.side_effect = lambda o: reads.pop(0)
        with (
            patch('voz_local.app.correcao.disponivel', return_value=''),
            patch('voz_local.app.correcao.revisar', return_value=final),
        ):
            self.w.fix_text()
            self.pump(lambda: not self.w.fix_busy)
        return origin

    def test_whole_field_is_replaced_with_correction(self):
        origin = self.run_fix(('nao sei', False))
        self.native.replace_field.assert_called_once_with('Não sei.', origin, True)

    def test_selection_is_replaced_alone(self):
        origin = self.run_fix(('nao sei', True))
        self.native.replace_field.assert_called_once_with('Não sei.', origin, False)

    def test_text_changed_meanwhile_is_left_alone(self):
        self.run_fix(('nao sei', False), changed=('nao sei o que', False))
        self.native.replace_field.assert_not_called()

    def test_nothing_to_fix_keeps_field(self):
        self.run_fix(('Não sei.', False), final=('Não sei.', '', 0.1))
        self.native.replace_field.assert_not_called()

    def test_option_saved(self):
        self.w.fix_box.setChecked(False)
        self.pump(
            lambda: (
                (Path(self.temp.name) / 'settings.json').exists()
                and not json.loads((Path(self.temp.name) / 'settings.json').read_text(encoding='utf-8'))[
                    'fix_text_enabled'
                ]
            )
        )


if __name__ == '__main__':
    unittest.main()
