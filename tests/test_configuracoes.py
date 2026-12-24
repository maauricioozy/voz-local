"""Configurações: o que é recusado e o que uma versão nova preserva da antiga."""

import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from voz_local.core import Settings


class ConfiguracoesTests(unittest.TestCase):
    def test_aparencia_do_indicador(self):
        Settings(
            hud_style='ondas',
            orb_palette='custom',
            hud_color='#FF4FA3',
            hud_size='grande',
            hud_intensity='intensa',
            hud_position='cima',
        ).validate()
        for errado in [
            dict(hud_style='3d'),
            dict(orb_palette='rosa'),
            dict(hud_color='rosa'),
            dict(hud_size='enorme'),
            dict(hud_intensity='max'),
            dict(hud_position='lado'),
        ]:
            with self.subTest(errado), self.assertRaises(ValueError):
                Settings(**errado).validate()

    def test_atalho_de_colar_o_ultimo_texto(self):
        Settings(paste_last_hotkey='alt+shift+v').validate()
        for errado in [
            dict(paste_last_hotkey='ctrl+alt'),
            dict(paste_last_hotkey='ctrl+alt', hotkey='ctrl+alt'),
            dict(paste_last_hotkey='ctrl+alt+v'),
            dict(paste_last_hotkey='alt+shift+v', hotkey='shift+alt+v'),
        ]:
            with self.subTest(errado), self.assertRaises(ValueError):
                Settings(**errado).validate()

    def test_arquivo_de_versao_antiga_abre_com_o_que_a_pessoa_escolheu(self):
        antigo = {
            'beam_size': 4,
            'modelo': 'manual',
            'device': 'cpu',
            'compute_type': 'int8',
            'microphone': 'Microfone da mesa',
            'cleanup': True,
            'vocabulary': ['Ateliê Kiwi'],
            'campo_que_saiu': 'qualquer coisa',
        }
        with tempfile.TemporaryDirectory() as pasta, patch.dict(os.environ, VOZ_LOCAL_HOME=pasta):
            (Path(pasta) / 'settings.json').write_text(json.dumps(antigo), encoding='utf-8')
            lidas = Settings.load()
        self.assertEqual((lidas.beam_size, lidas.device, lidas.compute_type), (4, 'cpu', 'int8'))
        self.assertEqual((lidas.microphone, lidas.cleanup), ('Microfone da mesa', True))
        self.assertEqual(lidas.vocabulary, ['Ateliê Kiwi'])
        self.assertEqual(lidas.snippets, {}, 'opção nova começa vazia')

    def test_o_que_mexe_com_o_computador_comeca_desligado(self):
        de_fabrica = Settings(modelo='manual')
        for opcao in ('start_with_windows', 'mouse_buttons', 'learn_from_edits', 'history_enabled'):
            with self.subTest(opcao):
                self.assertFalse(getattr(de_fabrica, opcao))


if __name__ == '__main__':
    unittest.main()
