"""Escolha automática do modelo: placa quando dá, processador quando não dá, sempre com o aviso certo.

Placa, bibliotecas e pastas são simuladas. Nenhum teste depende do computador em que roda.
"""

import json
import os
import re
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

from voz_local import modelos
from voz_local.core import Settings
from voz_local.engines import tipo_na_placa

GRANDE = modelos.Modelo(
    'grande', 'large-v3-turbo', 'dono/grande', 'r1', (modelos.Arquivo('model.bin', 5, ''),)
)
PEQUENO = modelos.Modelo('pequeno', 'small', 'dono/pequeno', 'r1', (modelos.Arquivo('model.bin', 3, ''),))
PLACA = modelos.Placa('GeForce de teste', 8 * 1000**3)


class ComPasta(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        # O programa resolve o caminho, e a pasta temporária pode vir com o nome curto do Windows (RUNNER~1).
        self.raiz = Path(temp.name).resolve()
        for alvo in (
            patch.dict(
                os.environ,
                VOZ_LOCAL_HOME=str(self.raiz / 'dados'),
                VOZ_LOCAL_MODELOS=str(self.raiz / 'modelos'),
                HF_HOME=str(self.raiz / 'hf'),
            ),
            patch.object(modelos, 'GRANDE', GRANDE),
            patch.object(modelos, 'PEQUENO', PEQUENO),
        ):
            alvo.start()
            self.addCleanup(alvo.stop)

    def computador(self, placa=None, bibliotecas=False):
        for alvo in (
            patch.object(modelos, 'placa_nvidia', return_value=placa),
            patch.object(modelos, 'bibliotecas_cuda', return_value=bibliotecas),
        ):
            alvo.start()
            self.addCleanup(alvo.stop)

    def baixar(self, *quais):
        for modelo in quais:
            pasta = self.raiz / 'modelos' / modelo.nome
            pasta.mkdir(parents=True)
            for arquivo in modelo.arquivos:
                (pasta / arquivo.nome).write_bytes(b'x' * arquivo.tamanho)


class EscolhaTests(ComPasta):
    def test_com_placa_usa_o_modelo_grande_sem_aviso(self):
        self.baixar(GRANDE, PEQUENO)
        self.computador(PLACA, bibliotecas=True)
        e = modelos.escolher()
        self.assertEqual(
            (e.modelo, e.device, e.compute_type, e.beam_size), ('large-v3-turbo', 'cuda', 'float16', 5)
        )
        self.assertEqual((e.aviso, Path(e.pasta).name), ('', 'large-v3-turbo'))

    def test_sem_placa_usa_o_modelo_menor_e_avisa_a_diferenca(self):
        self.baixar(GRANDE, PEQUENO)
        self.computador()
        e = modelos.escolher()
        self.assertEqual((e.modelo, e.device, e.compute_type, e.beam_size), ('small', 'cpu', 'int8', 1))
        self.assertIn('Não achei uma placa NVIDIA', e.aviso)
        self.assertIn('demora mais e erra mais palavras', e.aviso)

    def test_cada_falta_vira_um_motivo_e_nunca_impede_o_uso(self):
        casos = [
            (modelos.Placa('Placa pequena', 2 * 1000**3), True, 'menos de 4 GB'),
            (PLACA, False, 'Faltam as bibliotecas da NVIDIA'),
            (PLACA, True, 'Falta o modelo grande'),
        ]
        self.baixar(PEQUENO)
        for placa, bibliotecas, motivo in casos:
            with (
                self.subTest(motivo=motivo),
                patch.object(modelos, 'placa_nvidia', return_value=placa),
                patch.object(modelos, 'bibliotecas_cuda', return_value=bibliotecas),
            ):
                e = modelos.escolher()
                self.assertEqual((e.modelo, e.device), ('small', 'cpu'))
                self.assertIn(motivo, e.aviso)

    def test_quem_pede_a_placa_a_mao_pode_usar_placa_pequena(self):
        self.baixar(GRANDE, PEQUENO)
        self.computador(modelos.Placa('Placa pequena', 2 * 1000**3), bibliotecas=True)
        self.assertEqual(modelos.escolher('auto').device, 'cpu')
        self.assertEqual(modelos.escolher('placa').device, 'cuda')

    def test_quem_pede_o_processador_nem_consulta_a_placa(self):
        self.baixar(GRANDE, PEQUENO)
        with patch.object(modelos, 'placa_nvidia', side_effect=AssertionError('não devia consultar')):
            e = modelos.escolher('processador')
        self.assertEqual((e.modelo, e.device), ('small', 'cpu'))
        self.assertIn('Você escolheu o processador', e.aviso)

    def test_so_com_o_modelo_grande_avisa_que_vai_demorar(self):
        self.baixar(GRANDE)
        self.computador()
        e = modelos.escolher()
        self.assertEqual((e.modelo, e.device, e.beam_size), ('large-v3-turbo', 'cpu', 1))
        self.assertIn('demora bem mais', e.aviso)

    def test_sem_modelo_nenhum_diz_como_baixar(self):
        self.computador(PLACA, bibliotecas=True)
        e = modelos.escolher()
        self.assertEqual((e.pasta, e.device), ('', 'cpu'))
        self.assertIn('INSTALAR.cmd', e.aviso)


class PastaDoModeloTests(ComPasta):
    def cache(self, revisao, tamanho=3, principal=''):
        repo = self.raiz / 'hf/hub/models--dono--pequeno'
        (repo / 'snapshots' / revisao).mkdir(parents=True)
        (repo / 'snapshots' / revisao / 'model.bin').write_bytes(b'x' * tamanho)
        if principal:
            (repo / 'refs').mkdir(exist_ok=True)
            (repo / 'refs/main').write_text(principal, encoding='utf-8')

    def test_aproveita_o_cache_e_prefere_a_revisao_principal(self):
        self.cache('aaa', principal='aaa')
        self.cache('zzz')
        self.assertEqual(Path(modelos.achar(PEQUENO)).name, 'aaa')

    def test_revisao_incompleta_nao_serve(self):
        self.cache('aaa', tamanho=2, principal='aaa')
        self.assertEqual(modelos.achar(PEQUENO), '')
        self.cache('zzz')
        self.assertEqual(Path(modelos.achar(PEQUENO)).name, 'zzz')

    def test_a_pasta_do_app_vem_antes_do_cache(self):
        self.cache('aaa', principal='aaa')
        self.baixar(PEQUENO)
        self.assertEqual(Path(modelos.achar(PEQUENO)), self.raiz / 'modelos/small')

    def test_nome_legivel_na_pasta_do_app_e_no_cache(self):
        with patch.object(modelos, 'MODELOS', {'grande': GRANDE, 'pequeno': PEQUENO}):
            self.assertEqual(modelos.nome_do_modelo(str(self.raiz / 'modelos/small')), 'small')
            self.assertEqual(
                modelos.nome_do_modelo(str(self.raiz / 'hf/hub/models--dono--pequeno/snapshots/aaa')), 'small'
            )
        self.assertEqual(modelos.nome_do_modelo(str(self.raiz / 'meu-modelo')), 'meu-modelo')


class CatalogoTests(unittest.TestCase):
    def test_todo_arquivo_baixado_tem_tamanho_resumo_e_revisao_fixa(self):
        for modelo in modelos.MODELOS.values():
            self.assertRegex(modelo.revisao, r'^[0-9a-f]{40}$')
            for arquivo in modelo.arquivos:
                self.assertGreater(arquivo.tamanho, 0)
                self.assertRegex(arquivo.resumo, r'^[0-9a-f]{64}$')
                self.assertIn('/resolve/' + modelo.revisao + '/', modelo.endereco(arquivo))
        self.assertTrue(re.fullmatch(r'[0-9a-f]{64}', modelos.LLAMA.resumo))
        self.assertIn(modelos.LLAMA_VERSAO, modelos.LLAMA_ENDERECO)


class ConfiguracaoTests(ComPasta):
    def gravar(self, **valores):
        pasta = self.raiz / 'dados'
        pasta.mkdir(exist_ok=True)
        (pasta / 'settings.json').write_text(json.dumps(valores), encoding='utf-8')

    def test_no_automatico_a_escolha_e_refeita_a_cada_abertura(self):
        self.baixar(GRANDE, PEQUENO)
        self.gravar(
            modelo='auto', model_path='pasta-que-sumiu', device='cuda', compute_type='float16', beam_size=5
        )
        self.computador()
        s = Settings.load()
        self.assertEqual((s.device, s.compute_type, s.beam_size), ('cpu', 'int8', 1))
        self.assertEqual(Path(s.model_path).name, 'small')
        self.assertIn('Não achei uma placa NVIDIA', s.aviso_modelo)

    def test_no_manual_vale_o_que_a_pessoa_gravou(self):
        self.gravar(modelo='manual', model_path='meu-modelo', device='cpu', compute_type='int8', beam_size=3)
        with patch.object(modelos, 'escolher', side_effect=AssertionError('não devia escolher')):
            s = Settings.load()
        self.assertEqual((s.model_path, s.device, s.beam_size, s.aviso_modelo), ('meu-modelo', 'cpu', 3, ''))

    def test_modo_desconhecido_e_recusado(self):
        with self.assertRaises(ValueError):
            Settings(modelo='nuvem', device='cpu', compute_type='int8').validate()


class PrecisaoNaPlacaTests(unittest.TestCase):
    def tipos(self, resposta):
        def consulta(_):
            if isinstance(resposta, Exception):
                raise resposta
            return resposta

        return patch.dict(
            sys.modules, ctranslate2=types.SimpleNamespace(get_supported_compute_types=consulta)
        )

    def test_placa_sem_16_bits_usa_8_bits(self):
        with self.tipos({'float32', 'int8', 'int8_float32'}):
            self.assertEqual(tipo_na_placa('float16'), 'int8_float32')
            self.assertEqual(tipo_na_placa('int8'), 'int8')

    def test_placa_atual_fica_em_16_bits(self):
        with self.tipos({'float16', 'float32'}):
            self.assertEqual(tipo_na_placa('float16'), 'float16')

    def test_sem_placa_quem_abre_o_modelo_da_o_erro(self):
        with self.tipos(RuntimeError('sem CUDA')):
            self.assertEqual(tipo_na_placa('float16'), 'float16')


if __name__ == '__main__':
    unittest.main()
