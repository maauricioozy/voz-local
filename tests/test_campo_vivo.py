"""Texto ao vivo no campo: decisões puras, sem janela nem teclado.

O final corrige só os caracteres errados; o que já estava certo na tela não é apagado nem redigitado.
"""

import unittest
from voz_local import campo_vivo as cv
from voz_local.streaming import StreamingPreview, cut_loop, cut_point


TELA = (
    'eu testei aqui em alguns momentos e nao esta funcionando exatamente como funciona a funcao no programa '
    'eu gostaria que a animacao fosse exatamente a mesma e que ele conseguisse colocar o texto com uma certa rapidez '
    'por exemplo nesse momento eu estou gravando para voce e ele ficou travado um bom tempo em uma parte especifica '
    'nao estava acompanhando a fala entao se for um problema que a gente nao consiga resolver talvez seja melhor '
    'deixar desligar mesmo amanha cedo eu preciso mandar o relatorio para o cliente revisar a proposta da campanha'
)
FINAL = (
    'Eu testei aqui em alguns momentos e não está funcionando exatamente como funciona a função no programa. '
    'Eu gostaria que a animação fosse exatamente a mesma e que ele conseguisse colocar o texto com uma certa rapidez. '
    'Por exemplo, nesse momento eu estou gravando para você e ele ficou travado um bom tempo em uma parte específica, '
    'não estava acompanhando a fala. Então, se for um problema que a gente não consiga resolver, talvez seja melhor '
    'deixar desligado mesmo. Amanhã cedo eu preciso mandar o relatório para o cliente, revisar a proposta da campanha.'
)


def campo(typed, ops):
    """Aplica as trocas como o app faz (do fim para o começo) e devolve o texto e o que foi apagado."""
    apagado = []
    for start, end, new in reversed(ops):
        apagado.append(typed[start:end])
        typed = typed[:start] + new + typed[end:]
    return typed, apagado


class FinalSemReescrita(unittest.TestCase):
    def test_fala_longa_com_diferencas_espalhadas_nao_apaga_texto_certo(self):
        kind, ops = cv.final_plan(TELA, FINAL)
        self.assertEqual(kind, 'trechos')
        texto, apagado = campo(TELA, ops)
        self.assertEqual(texto, FINAL)
        self.assertGreater(len(ops), 16, 'Mais de 16 trechos não pode cair no caminho que apaga tudo.')
        # Só sai o que estava errado: letras sem acento e minúsculas; nenhuma palavra inteira certa.
        self.assertTrue(all(len(x) <= 2 for x in apagado), apagado)
        self.assertEqual(cv.correct_erased(TELA, FINAL, ops), 0)

    def test_pontuacao_que_faltava_so_e_inserida(self):
        ops = cv.final_ops('mandar o relatorio hoje cedo', 'mandar o relatorio, hoje cedo.')
        self.assertEqual(ops, [(18, 18, ','), (28, 28, '.')])

    def test_acento_e_maiuscula_trocam_uma_letra(self):
        self.assertEqual(cv.final_ops('eu nao', 'Eu não'), [(0, 1, 'E'), (4, 5, 'ã')])

    def test_diferenca_no_fim_sem_setas(self):
        kind, (apagar, digitar) = cv.final_plan(
            'Preciso mandar o relatorio', 'Preciso mandar o relatório hoje.'
        )
        self.assertEqual(kind, 'fim')
        self.assertEqual((apagar, digitar), (4, 'ório hoje.'))

    def test_final_igual_so_completa(self):
        self.assertEqual(cv.final_plan('Texto final', 'Texto final completo.'), ('fim', (0, ' completo.')))

    def test_trechos_demais_caem_no_caminho_antigo(self):
        tela = ' '.join(f'p{i}' for i in range(200))
        final = ' '.join(f'P{i}' for i in range(200))
        self.assertEqual(cv.final_plan(tela, final)[0], 'refazer')

    def test_custo_conta_setas_de_ida_e_volta(self):
        c = cv.patch_cost('abc def ghi', [(4, 5, 'D')])
        self.assertEqual((c['arrows'], c['backspaces'], c['chars']), (12, 1, 1))


class DuranteAFala(unittest.TestCase):
    def test_reticencias_da_previa_nao_entram(self):
        self.assertEqual(
            cv.live_target('eu estou... gravando', 'para você agora'), 'eu estou gravando para você'
        )

    def test_acento_trocado_la_atras_nao_trava_a_digitacao(self):
        typed = 'Preciso mandar o relatorio do cliente para revisar'
        target = 'Preciso mandar o relatório do cliente para revisar hoje'
        self.assertEqual(cv.live_step(typed, target), (0, ' hoje'))

    def test_hipotese_mais_curta_com_diferenca_la_atras_nao_apaga(self):
        typed = 'Preciso mandar o relatorio do cliente para revisar'
        self.assertIsNone(cv.live_step(typed, 'Preciso mandar o relatório do cliente'))

    def test_revisao_perto_do_fim_apaga_so_o_fim(self):
        self.assertEqual(
            cv.live_step('mandar o relatorio do', 'mandar o relatório da'), (len('orio do'), 'ório da')
        )


class LacoDoWhisper(unittest.TestCase):
    LACO = 'se for um problema que a gente não tem, é que a gente não tem, é que a gente não tem, é que'

    def test_laco_e_cortado_na_primeira_copia(self):
        self.assertEqual(' '.join(cut_loop(self.LACO.split())), 'se for um problema que a gente não tem, é')

    def test_repeticao_curta_de_fala_fica(self):
        self.assertEqual(cut_loop('não não não está bom'.split()), 'não não não está bom'.split())

    def test_previa_nao_confirma_o_laco(self):
        p = StreamingPreview()
        p.feed(self.LACO)
        p.feed(self.LACO + ' a gente não tem')
        self.assertNotIn('é que a gente não tem, é que', p.stable + ' ' + p.tentative)

    def test_corte_da_janela_recusa_contagem_que_nao_bate(self):
        self.assertIsNone(cut_point([(4.0, 3), (9.0, 3)], 10.0, 'a b c d e', 6))
        self.assertEqual(cut_point([(4.0, 3), (9.0, 3)], 12.0, 'a b c d e f', 6), (9.0, 6))


if __name__ == '__main__':
    unittest.main()
