"""Som abaixado durante o ditado e devolvido no fim, com saídas de áudio simuladas."""

import json
from pathlib import Path
import tempfile
import time
from types import SimpleNamespace
import unittest

from voz_local.core import Settings
from voz_local.mudo import SystemMute


class FakeOutputs:
    def __init__(self, levels, muted=None, defaults=None, broken=()):
        self.levels = dict(levels)
        self.muted = dict(muted or {})
        self.default_ids = list(defaults if defaults is not None else levels)
        self.broken = set(broken)
        self.calls = []

    def _check(self, device_id):
        if device_id in self.broken:
            raise OSError('saída desconectada')

    def defaults(self):
        return list(self.default_ids)

    def is_muted(self, device_id):
        self._check(device_id)
        return self.muted.get(device_id, False)

    def set_muted(self, device_id, muted):
        self._check(device_id)
        self.calls.append((device_id, 'mudo', muted))
        self.muted[device_id] = muted

    def get_level(self, device_id):
        self._check(device_id)
        return self.levels[device_id]

    def set_level(self, device_id, level):
        self._check(device_id)
        self.calls.append((device_id, round(level, 3)))
        self.levels[device_id] = level


class TestSystemMute(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.marker = Path(self.folder.name) / 'som-mudo.json'

    def make(self, outputs, **kw):
        mute = SystemMute(self.marker, outputs_factory=lambda: outputs, **kw)
        mute.start()
        self.addCleanup(mute.close)
        return mute

    def make_fast(self, outputs):
        return self.make(outputs, verify_delays=(0.05,), retry_delays=(0.01, 0.01))

    def test_abaixa_e_devolve_o_volume_exato(self):
        out = FakeOutputs({'fone': 0.6})
        mute = self.make(out)
        mute.mute()
        self.assertTrue(mute.wait())
        self.assertAlmostEqual(out.levels['fone'], 0.12)
        self.assertFalse(out.muted.get('fone', False))  # nunca fica mudo
        self.assertEqual(json.loads(self.marker.read_text(encoding='utf-8'))['ducked'], {'fone': 0.6})
        mute.restore()
        self.assertTrue(mute.wait())
        self.assertAlmostEqual(out.levels['fone'], 0.6)
        self.assertFalse(self.marker.exists())

    def test_saida_muda_ou_ja_baixinha_nao_e_tocada(self):
        out = FakeOutputs({'fone': 0.5, 'caixa': 0.8, 'baixo': 0.01}, muted={'caixa': True})
        mute = self.make(out)
        mute.mute()
        mute.restore()
        self.assertTrue(mute.wait())
        self.assertEqual([c[0] for c in out.calls], ['fone', 'fone'])
        self.assertEqual(out.levels, {'fone': 0.5, 'caixa': 0.8, 'baixo': 0.01})

    def test_abaixar_repetido_nao_esquece_o_volume_original(self):
        out = FakeOutputs({'fone': 0.5})
        mute = self.make(out)
        mute.mute()
        mute.mute()
        mute.restore()
        self.assertTrue(mute.wait())
        self.assertEqual(out.calls, [('fone', 0.1), ('fone', 0.5)])

    def test_abertura_devolve_volume_que_ficou_baixo_por_queda(self):
        self.marker.write_text(json.dumps({'ducked': {'fone': 0.7}}), encoding='utf-8')
        out = FakeOutputs({'fone': 0.14})
        mute = self.make(out)
        self.assertTrue(mute.wait())
        self.assertAlmostEqual(out.levels['fone'], 0.7)
        self.assertFalse(self.marker.exists())

    def test_abertura_desfaz_marca_antiga_de_mudo(self):
        self.marker.write_text(json.dumps({'muted': ['fone']}), encoding='utf-8')
        out = FakeOutputs({'fone': 0.5}, muted={'fone': True})
        mute = self.make(out)
        self.assertTrue(mute.wait())
        self.assertFalse(out.muted['fone'])
        self.assertAlmostEqual(out.levels['fone'], 0.5)
        self.assertFalse(self.marker.exists())

    def test_saida_desconectada_nao_trava_o_proximo_ditado(self):
        out = FakeOutputs({'bt': 0.5, 'fone': 0.4}, defaults=['bt'])
        mute = self.make(out)
        mute.mute()
        self.assertTrue(mute.wait())
        out.broken.add('bt')
        mute.restore()
        self.assertTrue(mute.wait())
        self.assertIn('saída', mute.error)
        self.assertEqual(json.loads(self.marker.read_text(encoding='utf-8'))['ducked'], {'bt': 0.5})
        out.default_ids = ['fone']
        mute.mute()
        self.assertTrue(mute.wait())
        self.assertAlmostEqual(out.levels['fone'], 0.08)
        out.broken.clear()
        mute.restore()
        self.assertTrue(mute.wait())
        self.assertAlmostEqual(out.levels['bt'], 0.5)
        self.assertAlmostEqual(out.levels['fone'], 0.4)
        self.assertFalse(self.marker.exists())

    def test_volume_baixo_reaplicado_por_outro_app_e_desfeito(self):
        out = FakeOutputs({'fone': 0.5})
        mute = self.make_fast(out)
        mute.mute()
        mute.restore()
        self.assertTrue(mute.wait())
        out.levels['fone'] = 0.1  # driver ou app de áudio repõe o nível de durante o ditado
        time.sleep(0.2)
        self.assertTrue(mute.wait())
        self.assertAlmostEqual(out.levels['fone'], 0.5)
        self.assertIn(
            'volume baixo depois da volta', self.marker.with_suffix('.log').read_text(encoding='utf-8')
        )

    def test_volume_mexido_pelo_mau_depois_da_volta_fica(self):
        out = FakeOutputs({'fone': 0.5})
        mute = self.make_fast(out)
        mute.mute()
        mute.restore()
        self.assertTrue(mute.wait())
        out.levels['fone'] = 0.3
        time.sleep(0.2)
        self.assertTrue(mute.wait())
        self.assertAlmostEqual(out.levels['fone'], 0.3)

    def test_ajuste_manual_durante_o_ditado_tem_prioridade(self):
        out = FakeOutputs({'fone': 0.6})
        mute = self.make_fast(out)
        mute.mute()
        self.assertTrue(mute.wait())
        self.assertAlmostEqual(out.levels['fone'], 0.12)
        out.levels['fone'] = 0.30
        mute.restore()
        self.assertTrue(mute.wait())
        self.assertAlmostEqual(out.levels['fone'], 0.30)
        self.assertFalse(self.marker.exists())

    def test_reconferencia_nao_desfaz_o_novo_ditado(self):
        out = FakeOutputs({'fone': 0.5})
        mute = self.make_fast(out)
        mute.mute()
        mute.restore()
        mute.mute()
        time.sleep(0.2)
        self.assertTrue(mute.wait())
        self.assertAlmostEqual(out.levels['fone'], 0.1)

    def test_falha_passageira_na_volta_tenta_de_novo(self):
        out = FakeOutputs({'fone': 0.5})
        mute = self.make_fast(out)
        mute.mute()
        self.assertTrue(mute.wait())
        real = out.set_level
        fails = [1]

        def flaky(device_id, level):
            if fails:
                fails.pop()
                raise OSError('driver ocupado')
            real(device_id, level)

        out.set_level = flaky
        mute.restore()
        self.assertTrue(mute.wait())
        self.assertAlmostEqual(out.levels['fone'], 0.5)
        self.assertEqual(mute.error, '')
        self.assertFalse(self.marker.exists())

    def test_fechar_o_app_devolve_o_volume(self):
        out = FakeOutputs({'fone': 0.5})
        mute = SystemMute(self.marker, outputs_factory=lambda: out)
        mute.start()
        mute.mute()
        mute.close()
        self.assertAlmostEqual(out.levels['fone'], 0.5)
        self.assertIsNone(mute.thread)

    def test_sem_suporte_nada_acontece(self):
        mute = SystemMute(self.marker, outputs_factory=None)
        mute.factory = None
        mute.start()
        mute.mute()
        mute.restore()
        mute.close()
        self.assertFalse(mute.available)
        self.assertFalse(self.marker.exists())


class TestLigacaoComODitado(unittest.TestCase):
    def window(self, enabled=True, meeting=False):
        from voz_local.app import Window

        calls = []
        w = SimpleNamespace(
            settings=SimpleNamespace(mute_while_dictating=enabled),
            recorder=SimpleNamespace(active=meeting),
            sound_muted=False,
            mudo=SimpleNamespace(mute=lambda: calls.append('mute'), restore=lambda: calls.append('restore')),
        )
        w.sound_off = lambda: Window.sound_off(w)
        w.sound_back = lambda: Window.sound_back(w)
        return w, calls

    def test_liga_e_desliga_uma_vez(self):
        w, calls = self.window()
        w.sound_off()
        w.sound_off()
        w.sound_back()
        w.sound_back()
        self.assertEqual(calls, ['mute', 'restore'])

    def test_opcao_desligada_ou_reuniao_nao_mexem_no_som(self):
        for enabled, meeting in ((False, False), (True, True)):
            w, calls = self.window(enabled, meeting)
            w.sound_off()
            w.sound_back()
            self.assertEqual(calls, [])

    def test_opcao_vem_ligada_e_valida(self):
        s = Settings()
        self.assertTrue(s.mute_while_dictating)
        s.mute_while_dictating = 'sim'
        with self.assertRaises(ValueError):
            s.validate()


if __name__ == '__main__':
    unittest.main()
