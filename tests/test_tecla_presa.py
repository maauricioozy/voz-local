"""Tecla presa no Windows: o '=' (0xBB) fica apertado para o Windows e mataria os atalhos.

Tecla que já estava apertada antes do Ctrl, Alt ou Win é ignorada até ser solta; tecla apertada
depois continua bloqueando, como antes."""

import sys, unittest
from unittest.mock import patch

PRESA = 0xBB
Q = 0x51
D = 0x44
CTRL_ALT = {17, 0xA2, 18, 0xA4}
CTRL_WIN = {17, 0xA2, 91, 0x5B}
CORRIGIR = {17, 0xA2, 16, 0xA0, 91, 0x5B}


@unittest.skipUnless(sys.platform == 'win32', 'Adaptador Windows')
class TeclaPresaTests(unittest.TestCase):
    def setUp(self):
        from PySide6.QtCore import QCoreApplication
        from voz_local.hotkeys import Hotkeys

        self.app = QCoreApplication.instance() or QCoreApplication([])
        h = self.h = Hotkeys(self.app)
        h.register('ctrl+alt')
        h.set_handsfree(True)
        h.set_fix(True)
        h.timer.stop()
        self.events = []
        for name in ('pressed', 'released', 'cancelled', 'toggled', 'fix_text'):
            getattr(h, name).connect(lambda n=name: self.events.append(n))

        class Keys:
            held = set()

            def GetAsyncKeyState(self, key):
                return -32768 if key in self.held else 0

            def keybd_event(self, *_):
                pass

        self.original = h.u
        self.keys = Keys()
        h.u = self.keys

    def tearDown(self):
        self.h.u = self.original
        self.h.close()
        self.app.removeNativeEventFilter(self.h.filter)

    def step(self, at, held):
        self.keys.held = set(held)
        with patch('voz_local.modifier_chord.time.monotonic', return_value=at):
            self.h._poll()

    def test_ctrl_alt_funciona_com_tecla_presa(self):
        self.step(0, {PRESA})
        self.step(1, {PRESA} | CTRL_ALT)
        self.step(1.2, {PRESA} | CTRL_ALT)
        self.step(2, {PRESA})
        self.assertEqual(self.events, ['pressed', 'released'])

    def test_tecla_nova_durante_o_atalho_ainda_cancela(self):
        self.step(0, {PRESA})
        self.step(1, {PRESA} | CTRL_ALT)
        self.step(1.2, {PRESA} | CTRL_ALT)
        self.step(1.5, {PRESA, Q} | CTRL_ALT)  # Ctrl+Alt+Q é a barra no ABNT2
        self.assertEqual(self.events, ['pressed', 'cancelled'])

    def test_tecla_presa_solta_e_apertada_de_novo_cancela(self):
        self.step(0, {PRESA})
        self.step(1, {PRESA} | CTRL_ALT)
        self.step(1.2, {PRESA} | CTRL_ALT)
        self.step(1.4, CTRL_ALT)
        self.step(1.6, {PRESA} | CTRL_ALT)
        self.assertEqual(self.events, ['pressed', 'cancelled'])

    def test_ctrl_win_funciona_com_tecla_presa(self):
        self.step(0, {PRESA})
        self.step(1, {PRESA} | CTRL_WIN)
        self.step(1.2, {PRESA} | CTRL_WIN)
        self.step(1.3, {PRESA})
        self.assertEqual(self.events, ['toggled'])

    def test_ctrl_win_d_continua_bloqueado_com_tecla_presa(self):
        self.step(0, {PRESA})
        self.step(1, {PRESA} | CTRL_WIN)
        self.step(1.1, {PRESA, D} | CTRL_WIN)
        self.step(1.3, {PRESA})
        self.assertEqual(self.events, [])

    def test_correcao_funciona_com_tecla_presa(self):
        self.step(0, {PRESA})
        self.step(1, {PRESA} | CORRIGIR)
        self.step(1.2, {PRESA})
        self.step(1.3, {PRESA})
        self.assertEqual(self.events, ['fix_text'])

    def test_sem_tecla_presa_comportamento_igual(self):
        self.step(0, set())
        self.step(1, CTRL_ALT)
        self.step(1.2, CTRL_ALT)
        self.step(1.4, CTRL_ALT | {Q})
        self.assertEqual(self.events, ['pressed', 'cancelled'])


if __name__ == '__main__':
    unittest.main()
