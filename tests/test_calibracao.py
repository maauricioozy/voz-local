"""Calibração, perfis e comportamento das correções, sem ler o perfil da máquina."""

import dataclasses
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

import numpy as np

from voz_local import calibracao as c
from voz_local.aprendizado import Learner
from voz_local.core import Settings
from voz_local.dictionary import Dictionary
from voz_local.quality import segunda_leitura_segura


class Local(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.d = Dictionary(self.root)
        self.cfg = Settings(model_path=str(self.root), language='pt', device='cuda')


class Contexto(Local):
    def test_com_o_dicionario_antigo(self):
        self.d.add('claude', ['Cloud'])
        self.d.add('Opus')
        casos = {
            'Use o Cloud com o Opus 5.6.': 'Use o Claude com o Opus 5.6.',
            'Use o Ops 5.6.': 'Use o Opus 5.6.',
            'O Cloud Code abriu.': 'O Claude Code abriu.',
            'Use o Google Cloud e o Cloud Desktop.': 'Use o Google Cloud e o Claude Desktop.',
        }
        for frase in (
            'Não mude o Google Cloud.',
            'O Cloud está fora.',
            'Google Cloud Code',
            'Ops, errei.',
            'Cloud computing',
            'Dev Ops 5.6',
            'https://cloud.com/ops',
        ):
            casos[frase] = frase
        for entrada, esperado in casos.items():
            with self.subTest(entrada=entrada):
                self.assertEqual(self.d.correct(entrada, count=False)[0], esperado)

    def test_repeticao_na_mesma_edicao_conta_uma_vez(self):
        l = Learner(self.d, self.root)
        l.observe('Vi Figeira e depois Figeira outra vez.', 'Vi Figueira e depois Figueira outra vez.')
        self.assertEqual(l.summary()['pendente'], 1)
        self.assertEqual(l.items()[0]['seen'], 1)
        self.assertFalse(self.d.terms)

    def test_ambiguidade_e_numeros_nao_viram_regra(self):
        l = Learner(self.d, self.root)
        for alvo in ('Figueira', 'Fogueira', 'Figueira'):
            l.observe('Vi a Figeira ontem.', f'Vi a {alvo} ontem.')
        self.assertIsNone(self.d.find('Figueira'))
        for _ in range(2):
            l.observe('A verba é de sessenta reais.', 'A verba é de setenta reais.')
        self.assertIsNone(self.d.find('setenta'))
        self.assertTrue(l.approve('Figeira', 'Figueira'))

    def test_grafia_comum_nao_e_nome(self):
        self.d.add('Astra')
        self.assertEqual(self.d.near_misses('Ele ficou atrás.'), [])

    def test_segunda_leitura_nao_pode_mudar_decisoes(self):
        from types import SimpleNamespace

        def par(a, b):
            return segunda_leitura_segura([SimpleNamespace(text=a)], [SimpleNamespace(text=b)])

        self.assertFalse(par('Não envie.', 'Envie.'))
        self.assertFalse(par('Use 5,6.', 'Use 5,7.'))
        self.assertFalse(par('Vinte reais', 'Trinta reais'))
        self.assertTrue(par('Usar o Códex', 'Usar o Codex'))

    def test_falha_da_segunda_leitura_preserva_a_primeira(self):
        import test_brechas as b

        def falha():
            raise RuntimeError('memória insuficiente')
            yield

        pedidos = [dict(action='transcribe', audio=np.ones(24000, np.float32), cascade=True)]
        _, resultados = b.WorkerTests().run_worker(pedidos, [[b.seg('Texto seguro', -0.9)], falha()])
        self.assertTrue(resultados[0]['escalation_failed'])
        self.assertEqual(resultados[0]['text'], 'Texto seguro')

    def test_pista_repetida_nao_vaza_para_reuniao(self):
        import test_brechas as b

        audio = np.ones(24000, np.float32)
        pedidos = [
            dict(action=acao, prompt='Claude, Opus', audio=audio)
            for acao in ('partial', 'transcribe', 'segments')
        ]
        chamadas, _ = b.WorkerTests().run_worker(pedidos, [[b.seg('Teste')] for _ in pedidos])
        for args in chamadas[:2]:
            self.assertEqual(args['hotwords'], 'Claude, Opus')
            self.assertIsNone(args['initial_prompt'])
            self.assertFalse(args['condition_on_previous_text'])
        self.assertNotIn('hotwords', chamadas[2])
        self.assertEqual(chamadas[2]['initial_prompt'], 'Claude, Opus')


class Motor:
    def __init__(self, modo='nomes'):
        self.modo = modo
        self.chamadas = []

    def run(self, audio, settings, cancel, prompt, limiar_vad=0.35):
        i = round(float(audio[0]) * 100) - 1
        self.chamadas.append((i, prompt, limiar_vad, settings.confidence_cascade))
        texto = c.FRASES[i].texto
        nomes = 'Codex' in prompt
        teste = i >= len(c.AJUSTE)
        ganha = {
            'nomes': nomes,
            'voz': limiar_vad < 0.35,
            'nada': False,
            'decorou': nomes and not teste,
            'segunda': settings.confidence_cascade,
            'segunda_parcial': settings.confidence_cascade and not teste,
            'empate': True,
        }[self.modo]
        if not ganha and i in (2, 8, 12, 18):
            texto = ' '.join(texto.split()[1:])
        return {'text': texto, 'asr_seconds': 0.26, 'would_escalate': self.modo.startswith('segunda')}


class CalibracaoTests(Local):
    def setUp(self):
        super().setUp()
        self.m = Motor()
        self.s = self.abrir()

    def abrir(self):
        return c.Calibracao(self.cfg, self.d, self.m, self.root)

    def carregar(self):
        for i, f in enumerate(c.FRASES):
            self.s.salvar(i, np.full(16000 * (1 + len(f.texto.split()) // 4), (i + 1) / 100, np.float32))

    def avaliar(self):
        passos = []
        r = self.s.avaliar(threading.Event(), lambda i, n: passos.append((i, n)))
        self.assertEqual(passos[-1][0], passos[-1][1])
        self.assertEqual([i for i, n in passos], list(range(len(passos))))
        return r

    def test_pausa_retomada_tentativa_invalida(self):
        self.assertEqual(self.s.indice, 0)
        self.s.salvar(0, np.full(64000, 0.1, np.float32))
        anterior = self.s.caminho(0).read_bytes()
        for audio in (np.zeros(64000), np.ones(64000), np.full(64000, np.nan), np.full(1500, 0.2)):
            with self.assertRaises(ValueError):
                self.s.salvar(0, audio)
            self.assertEqual(self.s.caminho(0).read_bytes(), anterior)
        self.assertEqual(self.abrir().indice, 1)
        with self.assertRaises(RuntimeError):
            self.avaliar()
        self.s.caminho(0).write_bytes(anterior[:50])
        self.assertFalse(self.abrir().gravadas)

    def test_melhora_e_reversao(self):
        self.carregar()
        self.assertFalse(self.s.ativo)
        r = self.avaliar()
        self.assertTrue(r['melhor'])
        self.assertEqual(r['validacao'], len(c.VALIDACAO))
        self.assertEqual(r['depois']['wer'], 0)
        self.assertTrue(r['perfil']['nomes'])
        self.assertFalse(r['perfil']['segunda'])
        self.assertEqual(self.abrir().resultado, r)
        self.assertNotIn('Ana', self.s.relatorio.read_text(encoding='utf8'))
        self.s.aplicar()
        self.assertTrue(self.abrir().ativo)
        outra = dataclasses.replace(self.cfg, microphone='outro')
        self.assertEqual(c.ler_perfil(outra, self.root), c.PADRAO)
        self.s.desfazer()
        self.assertFalse(self.s.ativo)
        self.s.salvar(0, np.full(64000, 0.2))
        self.assertIsNone(self.s.resultado)
        with self.assertRaises(ValueError):
            self.s.aplicar()

    def test_reabertura_distingue_sugestao_nova_do_perfil_em_uso(self):
        self.carregar()
        self.assertTrue(self.avaliar()['melhor'])
        self.s.aplicar()
        self.assertTrue(self.abrir().resultado_aplicado)
        self.m.modo = 'voz'
        self.assertTrue(self.avaliar()['melhor'])
        pendente = self.abrir()
        self.assertTrue(pendente.ativo)
        self.assertFalse(pendente.resultado_aplicado)
        pendente.aplicar()
        self.assertTrue(self.abrir().resultado_aplicado)
        pendente.desfazer()
        self.assertIsNone(pendente.resultado)
        self.assertIsNone(self.abrir().resultado)
        self.assertEqual(len(self.abrir().gravadas), len(c.FRASES))

    def test_ganho_obrigatorio_no_grupo_reservado(self):
        self.carregar()
        for modo in ('nada', 'decorou', 'empate', 'segunda_parcial'):
            self.m.modo = modo
            self.assertFalse(self.avaliar()['melhor'], modo)
            with self.assertRaises(ValueError):
                self.s.aplicar()

    def test_fala_baixa_e_cascata_medidas_separadamente(self):
        self.carregar()
        self.m.modo = 'voz'
        self.assertEqual(self.avaliar()['perfil']['limiar'], 0.25)
        self.m.modo = 'segunda'
        r = self.avaliar()
        self.assertTrue(r['melhor'] and r['perfil']['segunda'])
        self.s.aplicar()
        self.assertTrue(c.ler_perfil(self.cfg, self.root).segunda)

    def test_recusa_se_perder_termo_critico(self):
        f = c.Frase('', 'Não envie o relatório ainda.', ('não',))
        a = c.medir(f, 'Não mande nada.', {'asr_seconds': 0.1})
        b = c.medir(f, 'Envie o relatório ainda.', {'asr_seconds': 0.1})
        self.assertFalse(c._aceitar([a], [b]))

    def test_cancelar_preserva_e_apagar_so_os_arquivos_do_roteiro(self):
        self.carregar()
        cancel = threading.Event()
        with self.assertRaises(InterruptedError):
            self.s.avaliar(cancel, lambda i, n: cancel.set() if i == 2 else None)
        self.assertFalse(self.s.relatorio.exists())
        self.assertEqual(len(self.abrir().gravadas), len(c.FRASES))
        alheio = self.s.pasta / 'pessoal.wav'
        alheio.write_bytes(b'outro arquivo')
        self.s.apagar()
        self.assertTrue(alheio.exists())
        self.assertFalse(self.abrir().gravadas)

    def test_microfone_padrao_trocado_preserva_o_primeiro(self):
        with patch('voz_local.calibracao._microfone', return_value='Host|Primeiro'):
            a = self.abrir()
            a.salvar(0, np.full(64000, 0.1))
        with patch('voz_local.calibracao._microfone', return_value='Host|Segundo'):
            self.assertFalse(self.abrir().gravadas)
            with self.assertRaisesRegex(ValueError, 'microfone mudou'):
                a.salvar(0, np.full(64000, 0.2))
        with patch('voz_local.calibracao._microfone', return_value='Host|Primeiro'):
            self.assertEqual(self.abrir().gravadas, {0})

    def test_frase_incompleta_orienta_regravar_a_leitura_certa(self):
        self.carregar()
        original = self.m.run

        def invalida(audio, *a, **kw):
            r = original(audio, *a, **kw)
            if round(float(audio[0]) * 100) == 6:
                r['text'] = 'Outra coisa'
            return r

        self.m.run = invalida
        r = self.avaliar()
        self.assertFalse(r['melhor'])
        self.assertEqual(r['revisar'], [6])
        self.assertIn('6', r['motivo'])

    def test_arquivo_alterado_nao_aplica(self):
        self.carregar()
        self.avaliar()
        self.s.caminho(0).write_bytes(b'incompleto')
        with self.assertRaises(ValueError):
            self.s.aplicar()
        self.assertIsNone(self.abrir().resultado)

    def test_normaliza_valores_mas_preserva_negacoes(self):
        for a, b in [
            ('5.6', 'cinco ponto seis'),
            ('R$ 18,40', 'dezoito reais e quarenta centavos'),
            ('150 reais', 'cento e cinquenta reais'),
            ('32', 'trinta e dois'),
        ]:
            self.assertEqual(c.palavras(a), c.palavras(b))
        self.assertNotEqual(c.palavras('Não pause'), c.palavras('Pause'))
