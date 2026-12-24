"""Aprendizado pelas correções que a pessoa faz no texto colado."""

import json
from pathlib import Path
import tempfile
import unittest

from voz_local.aprendizado import Learner, classify, extract_edits
from voz_local.dictionary import Dictionary


class TestExtracao(unittest.TestCase):
    def test_troca_de_palavra_parecida(self):
        self.assertEqual(
            extract_edits('Falei com a Figeira hoje cedo.', 'Falei com a Figueira hoje cedo.'),
            [('Figeira', 'Figueira')],
        )

    def test_texto_vizinho_no_campo_nao_atrapalha(self):
        campo = 'Oi pessoal, Falei com a Figueira hoje cedo. Abraço'
        self.assertEqual(extract_edits('Falei com a Figeira hoje cedo.', campo), [('Figeira', 'Figueira')])

    def test_so_acento_conta_e_so_caixa_nao(self):
        self.assertEqual(extract_edits('o Joao chegou agora', 'o João chegou agora'), [('Joao', 'João')])
        self.assertEqual(extract_edits('o joão chegou agora', 'o João chegou agora'), [])

    def test_trecho_grande_reescrito_e_ignorado(self):
        self.assertEqual(
            extract_edits(
                'vamos marcar a reunião para amanhã de manhã cedo',
                'vamos marcar a conversa com o time inteiro na sexta de manhã cedo',
            ),
            [],
        )

    def test_campo_que_nao_tem_mais_o_ditado_e_ignorado(self):
        self.assertEqual(
            extract_edits('vamos marcar a reunião para amanhã', 'outro assunto completamente diferente aqui'),
            [],
        )

    def test_trecho_acrescentado_ou_apagado_nao_vira_troca(self):
        self.assertEqual(extract_edits('mandei o relatório ontem', 'mandei o relatório completo ontem'), [])
        self.assertEqual(extract_edits('mandei o relatório completo ontem', 'mandei o relatório ontem'), [])


class TestClassificacao(unittest.TestCase):
    def test_erro_de_transcricao(self):
        self.assertEqual(classify('Figeira', 'Figueira'), 'erro')
        self.assertEqual(classify('pixel doc', 'PixelDoc'), 'erro')
        self.assertEqual(classify('Joao', 'João'), 'erro')

    def test_mudanca_de_ideia(self):
        self.assertEqual(classify('amanhã', 'sexta'), 'mudanca')
        self.assertEqual(classify('reunião', 'conversa'), 'mudanca')
        self.assertEqual(classify('dez', '10'), 'mudanca')


class TestLearner(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.root = Path(self.folder.name)
        self.d = Dictionary(self.root)
        self.l = Learner(self.d, self.root)

    def tearDown(self):
        self.folder.cleanup()

    def test_uma_vez_fica_pendente_duas_vezes_entra(self):
        self.assertEqual(self.l.observe('Falei com a Figeira hoje.', 'Falei com a Figueira hoje.'), [])
        self.assertIsNone(self.d.find('Figueira'))
        self.assertEqual(self.l.summary()['pendente'], 1)
        learned = self.l.observe('A Figeira ligou.', 'A Figueira ligou.')
        self.assertEqual([x['new'] for x in learned], ['Figueira'])
        term = self.d.find('Figueira')
        self.assertEqual((term.variants, term.origin), (['Figeira'], 'aprendido'))
        # O próximo ditado já sai certo.
        self.assertEqual(self.d.correct('a Figeira mandou', count=False)[0], 'a Figueira mandou')

    def test_mudanca_de_ideia_nao_entra(self):
        for _ in range(3):
            self.l.observe('vamos amanhã cedo', 'vamos sexta cedo')
        self.assertEqual(self.l.items(), [])
        self.assertEqual(self.l.summary()['mudancas'], 3)
        self.assertEqual(self.d.terms, [])

    def test_palavra_comum_no_lugar_errado_so_ensina_o_termo(self):
        # "casa" é palavra comum: nunca vira grafia alternativa, senão toda "casa" viraria "Kasa".
        self.l.observe('a casa abriu', 'a Kasa abriu')
        self.l.observe('a casa fechou', 'a Kasa fechou')
        term = self.d.find('Kasa')
        self.assertIsNotNone(term)
        self.assertEqual(term.variants, [])

    def test_termo_existente_ganha_a_grafia(self):
        self.d.add('PixelDoc')
        self.l.observe('a PixeuDoc cresceu', 'a PixelDoc cresceu')
        self.l.observe('na PixeuDoc hoje', 'na PixelDoc hoje')
        self.assertEqual(self.d.find('PixelDoc').variants, ['PixeuDoc'])
        self.assertEqual(self.d.find('PixelDoc').origin, 'manual')

    def test_aprender_agora_e_desfazer(self):
        self.l.observe('Falei com a Figeira hoje.', 'Falei com a Figueira hoje.')
        self.assertTrue(self.l.approve('Figeira', 'Figueira'))
        self.assertIsNotNone(self.d.find('Figueira'))
        self.l.undo('Figeira', 'Figueira')
        self.assertIsNone(self.d.find('Figueira'))
        # Desfeito não volta, mesmo vendo de novo.
        self.l.observe('A Figeira ligou.', 'A Figueira ligou.')
        self.l.observe('A Figeira ligou.', 'A Figueira ligou.')
        self.assertIsNone(self.d.find('Figueira'))

    def test_desfazer_em_termo_cadastrado_so_tira_a_grafia(self):
        self.d.add('PixelDoc', ['Pixel Doc'])
        self.l.observe('a PixeuDoc cresceu', 'a PixelDoc cresceu')
        self.l.observe('na PixeuDoc hoje', 'na PixelDoc hoje')
        self.l.undo('PixeuDoc', 'PixelDoc')
        self.assertEqual(self.d.find('PixelDoc').variants, ['Pixel Doc'])

    def test_guarda_so_as_palavras_trocadas(self):
        self.l.observe('Senha do banco é Figeira e mais nada.', 'Senha do banco é Figueira e mais nada.')
        raw = (self.root / 'aprendizado.json').read_text(encoding='utf-8')
        self.assertNotIn('banco', raw)
        self.assertEqual(json.loads(raw)['items'][0]['old'], 'Figeira')

    def test_arquivo_estragado_nao_derruba(self):
        (self.root / 'aprendizado.json').write_text('{lixo', encoding='utf-8')
        self.assertEqual(self.l.items(), [])
        self.l.observe('Falei com a Figeira hoje.', 'Falei com a Figueira hoje.')
        self.assertEqual(self.l.summary()['pendente'], 1)


class TestLigacaoComOApp(unittest.TestCase):
    """learn_start, learn_check e learn_finish do Window sobre um campo falso."""

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        root = Path(self.folder.name)
        self.d = Dictionary(root)
        self.field = ['']
        self.fail = [None]

        def read_field(origin, whole=False):
            assert whole
            if self.fail[0]:
                raise self.fail[0]
            return self.field[0], False

        from types import SimpleNamespace
        from voz_local.app import Window

        w = SimpleNamespace(
            settings=SimpleNamespace(learn_from_edits=True),
            press_enter=False,
            text='Falei com a Figeira hoje.',
            origin=SimpleNamespace(token=(1, 2, (3,))),
            state='idle',
            learner=Learner(self.d, root),
            learn_watch=None,
            native=SimpleNamespace(read_field=read_field),
            status=[],
            refreshed=[],
        )
        w.set_status = w.status.append
        w.refresh_dictionary = lambda: w.refreshed.append(1)
        w.refresh_learned_button = lambda: None
        for name in ('learn_start', 'learn_check', 'learn_finish'):
            setattr(w, name, getattr(Window, name).__get__(w))
        self.w = w

    def tearDown(self):
        self.folder.cleanup()

    def ciclo(self, final, fim='enviou'):
        w = self.w
        w.learn_start()
        self.field[0] = 'Oi. Falei com a Figeira hoje.'
        w.learn_check(w.learn_watch['next'])
        self.field[0] = final
        w.learn_check(w.learn_watch['next'])
        if fim == 'enviou':
            self.field[0] = ''
            w.learn_check(w.learn_watch['next'])
        else:
            self.fail[0] = PermissionError('O foco mudou.')
            w.learn_check(w.learn_watch['next'])
            self.fail[0] = None
        self.assertIsNone(w.learn_watch)

    def test_duas_correcoes_entram_no_dicionario(self):
        self.ciclo('Oi. Falei com a Figueira hoje.')
        self.assertIsNone(self.d.find('Figueira'))
        self.ciclo('Oi. Falei com a Figueira hoje.', fim='foco')
        self.assertEqual(self.d.find('Figueira').variants, ['Figeira'])
        self.assertIn('Figeira → Figueira', self.w.status[-1])

    def test_opcao_desligada_ou_enter_por_voz_nao_acompanham(self):
        self.w.settings.learn_from_edits = False
        self.w.learn_start()
        self.assertIsNone(self.w.learn_watch)
        self.w.settings.learn_from_edits = True
        self.w.press_enter = True
        self.w.learn_start()
        self.assertIsNone(self.w.learn_watch)

    def test_campo_ilegivel_desiste_em_silencio(self):
        self.w.learn_start()
        self.fail[0] = RuntimeError('Este campo não deixa ler o texto.')
        self.w.learn_check(self.w.learn_watch['next'])
        self.assertIsNone(self.w.learn_watch)
        self.assertEqual(self.w.learner.items(), [])

    def test_tempo_esgotado_fecha_com_a_ultima_leitura(self):
        self.w.learn_start()
        self.field[0] = 'Falei com a Figueira hoje.'
        self.w.learn_check(self.w.learn_watch['next'])
        self.w.learn_check(self.w.learn_watch['until'] + 1)
        self.assertIsNone(self.w.learn_watch)
        self.assertEqual(self.w.learner.summary()['pendente'], 1)


if __name__ == '__main__':
    unittest.main()
