"""A janela sem a placa: troca para o processador sozinha, avisa uma vez só e poupa o computador."""

import json
import unittest
from pathlib import Path
from unittest.mock import patch

from voz_local import modelos
from test_janela import FakeEngine, JanelaBase

AVISO = 'A placa NVIDIA não abriu agora. O ditado usa o processador.'


class PlacaQueNaoAbre(FakeEngine):
    """Recusa o aquecimento na placa e aceita no processador."""

    def run(self, audio, settings, *args, warm=False, **kwargs):
        if warm and settings.device == 'cuda':
            self.calls.append({'warm': True, 'partial': False, 'prompt': None, 'n': 0})
            return {'error': 'CUDA sem memória'}
        return super().run(audio, settings, *args, warm=warm, **kwargs)


class ComPlacaQuebrada(JanelaBase):
    modo = 'auto'

    def setUp(self):
        escolha = modelos.Escolha('small', 'modelo-pequeno', 'cpu', 'int8', 1, AVISO)
        for alvo in (
            patch('test_janela.FakeEngine', PlacaQueNaoAbre),
            patch.object(modelos, 'sem_placa', return_value=escolha),
        ):
            alvo.start()
            self.addCleanup(alvo.stop)
        super().setUp(modelo=self.modo)

    def pump(self, predicate, seconds=2):
        super().pump(predicate if self.modo == 'auto' else lambda: True, seconds)


class TrocaAutomaticaTests(ComPlacaQuebrada):
    def test_segue_no_processador_avisa_e_o_aviso_dispensado_nao_volta(self):
        w = self.w
        self.assertTrue(w.engine_ready)
        self.assertEqual(
            (w.settings.device, w.settings.compute_type, w.settings.beam_size), ('cpu', 'int8', 1)
        )
        self.assertEqual(w.settings.modelo, 'auto')
        self.assertIn(AVISO, w.modelo_uso.text())
        self.assertIn(AVISO, w.painel.aviso_texto.text())
        w.painel._dispensar()
        self.assertEqual(w.settings.aviso_lido, AVISO)
        salvo = json.loads((Path(self.temp.name) / 'settings.json').read_text(encoding='utf-8'))
        self.assertEqual(salvo['aviso_lido'], AVISO)
        with patch.object(w.painel, 'avisar_modelo') as avisar:
            w.warm_completed({'ok': True, 'warm': True, 'seconds': 0.01})
        avisar.assert_not_called()


class EscolhaManualTests(ComPlacaQuebrada):
    modo = 'manual'

    def test_quem_escolheu_a_mao_ve_o_erro_em_vez_de_outra_escolha(self):
        JanelaBase.pump(self, lambda: 'Aquecimento falhou' in self.w.status.text(), 5)
        self.assertFalse(self.w.engine_ready)
        self.assertEqual(self.w.settings.device, 'cuda')


class RitmoDaPreviaTests(JanelaBase):
    def test_no_processador_a_previa_descansa_o_dobro_do_que_trabalhou(self):
        w = self.w
        w.preview_seconds = [9.0, 2.0]
        self.assertEqual(w.preview_interval(), 0.6)
        w.settings.device = 'cpu'
        self.assertEqual(w.preview_interval(), 6.0)
        w.preview_seconds = []
        self.assertEqual(w.preview_interval(), 0.6)


if __name__ == '__main__':
    unittest.main()
