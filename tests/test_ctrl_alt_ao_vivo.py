"""Texto ao vivo com Ctrl+Alt segurados.

Sem teclado real nem SendInput: um "Windows" simulado em memória guarda o estado lógico das teclas
(o que GetAsyncKeyState e o app de destino veem), o estado físico (os dedos) e entrega ao gancho de
teclas_fisicas cada evento, marcando os sintéticos como o Windows faz (LLKHF_INJECTED). O app de
destino registra cada caractere, Backspace e seta com o estado de Ctrl e Alt no momento em que chega:
qualquer um com Ctrl ou Alt apertados seria atalho, e o teste falha.
"""

import dataclasses
import sys
import unittest
from unittest.mock import Mock, patch
from voz_local.native import Native, Focus, PartialInsertion
from voz_local.teclas_fisicas import PhysicalKeys, GENERIC

LCTRL, RCTRL, LALT, RALT, LSHIFT, LWIN = 0xA2, 0xA3, 0xA4, 0xA5, 0xA0, 0x5B
ORIGEM = Focus(('janela', 1, (7,)), True)


class Windows:
    """Fila de entrada do Windows, em ordem, como o SendInput a entrega."""

    def __init__(self):
        self.logical = set()
        self.phys = set()
        self.keys = None
        self.during = None
        self.field = ''
        self.shortcuts = []
        self.menus = 0
        self.alt_tap = False
        self.sends = []
        self.before_send = None
        self.hook_dead = False

    def GetAsyncKeyState(self, vk):
        return -32768 if any(k in self.logical for k in GENERIC.get(vk, (vk,))) else 0

    def keybd_event(self, *_):
        pass

    def mods(self):
        return {k for k in (LCTRL, RCTRL, LALT, RALT) if k in self.logical}

    def finger(self, vk, up=False):
        """Tecla apertada ou solta pelos dedos: muda o estado lógico e o físico; o gancho vê sem marca."""
        (self.phys.discard if up else self.phys.add)(vk)
        self._key(vk, up)
        if self.keys is not None and not self.hook_dead:
            self.keys.event(vk, up, False, 0)

    def _key(self, vk, up):
        if up:
            if vk in (LALT, RALT) and self.alt_tap:
                self.menus += 1  # Alt solto sem outra tecla: abre o menu
            self.logical.discard(vk)
            self.alt_tap = False
        else:
            self.alt_tap = vk in (LALT, RALT) and vk not in self.logical
            self.logical.add(vk)

    def send(self, events, extra=0):
        if self.before_send:
            hook, self.before_send = self.before_send, None
            hook()
        self.sends.append((list(events), extra))
        for vk, scan, flags in events:
            up = bool(flags & 2)
            if flags & 4:
                if not up:
                    if self.mods():
                        self.shortcuts.append((chr(scan), self.mods()))
                    else:
                        self.field += chr(scan)
                self.alt_tap = False
                seen = 0xE7
            else:
                if not up and vk in (0x08, 0x25, 0x27):
                    if self.mods():
                        self.shortcuts.append((vk, self.mods()))
                    elif vk == 0x08:
                        self.field = self.field[:-1]
                if not up and vk not in (LALT, RALT):
                    self.alt_tap = False
                self._key(vk, up)
                seen = vk
            if self.keys is not None and not self.hook_dead:
                self.keys.event(seen, up, True, extra)
            if self.during:
                self.during()


def native(win, with_keys=True):
    n = object.__new__(Native)
    n.platform = 'win32'
    n.u = win
    n.error = ''
    n.focus = lambda: ORIGEM
    n.serial = lambda: 1
    n._win_richedit = lambda origin: None
    n._win_send = win.send
    n.keys = None
    if with_keys:
        keys = PhysicalKeys(initial=lambda vk: vk in win.phys)
        keys.alive = True
        win.keys = keys
        n.keys = keys
    return n


@unittest.skipUnless(sys.platform == 'win32', 'Adaptador Windows')
class NativeCtrlAltTests(unittest.TestCase):
    def segurando(self, *vks):
        self.win = Windows()
        for vk in vks:
            self.win.phys.add(vk)
            self.win.logical.add(vk)
        self.n = native(self.win)

    def test_ctrl_alt_segurados_digitam_sem_virar_atalho(self):
        self.segurando(LCTRL, LALT)
        with patch('voz_local.native.time.sleep'):
            self.assertEqual(
                self.n.insert('Olá, ação às 9h: €5 e 😀 ok', ORIGEM), len('Olá, ação às 9h: €5 e 😀 ok')
            )
        self.assertEqual(
            self.win.field.encode('utf-16-le', 'surrogatepass').decode('utf-16-le'),
            'Olá, ação às 9h: €5 e 😀 ok',
        )
        self.assertEqual(self.win.shortcuts, [])
        self.assertEqual(self.win.mods(), set())
        self.assertEqual(self.win.keys.held(), {LCTRL, LALT})
        self.assertEqual(self.win.menus, 0, 'Alt solto por tecla sintética não abre o menu da janela.')
        for events, extra in self.win.sends:
            self.assertTrue(extra, 'Toda rajada com Ctrl+Alt soltos vai marcada para o gancho.')

    def test_backspace_e_setas_com_ctrl_alt_nao_viram_ctrl_backspace(self):
        self.segurando(LCTRL, LALT)
        self.win.field = 'abc def'
        with patch('voz_local.native.time.sleep'):
            self.assertEqual(self.n.backspace(3, ORIGEM), 3)
            self.assertEqual(self.n.move(-2, ORIGEM), 2)
        self.assertEqual(self.win.field, 'abc ')
        self.assertEqual(self.win.shortcuts, [])
        self.assertEqual(self.win.mods(), set())

    def test_ctrl_direito_tambem_vale(self):
        self.segurando(RCTRL, LALT)
        self.n.insert('oi', ORIGEM)
        self.assertEqual((self.win.field, self.win.shortcuts, self.win.mods()), ('oi', [], set()))

    def test_soltou_antes_da_escrita_nao_fica_tecla_presa(self):
        self.segurando(LCTRL, LALT)
        self.win.before_send = lambda: self.win.finger(LALT, up=True)
        self.n.insert('oi', ORIGEM)
        self.assertEqual(self.win.shortcuts, [])
        self.assertEqual(self.win.mods(), set())
        self.assertEqual(self.win.keys.held(), {LCTRL})
        self.assertEqual(self.win.menus, 0)

    def test_soltou_tudo_antes_da_escrita_libera_tudo(self):
        self.segurando(LCTRL, LALT)

        def solta():
            self.win.finger(LALT, up=True)
            self.win.finger(LCTRL, up=True)

        self.win.before_send = solta
        self.n.insert('oi', ORIGEM)
        self.assertEqual((self.win.shortcuts, self.win.mods()), ([], set()))

    def test_outra_combinacao_continua_bloqueada(self):
        for extra in (LSHIFT, LWIN, RALT):
            with self.subTest(tecla=hex(extra)):
                self.segurando(LCTRL, LALT, extra)
                with self.assertRaises(PermissionError):
                    self.n.insert('oi', ORIGEM)
                with self.assertRaises(PermissionError):
                    self.n.backspace(1, ORIGEM)
                self.assertEqual((self.win.field, self.win.sends), ('', []))

    def test_so_alt_ou_so_ctrl_continua_bloqueado(self):
        for vk in (LCTRL, LALT):
            with self.subTest(tecla=hex(vk)):
                self.segurando(vk)
                with self.assertRaises(PermissionError):
                    self.n.insert('oi', ORIGEM)
                self.assertEqual(self.win.sends, [])

    def test_sem_gancho_comportamento_de_hoje(self):
        # Mouse 4, Mouse 5, Ctrl+Win ou opção desligada: nenhum gancho, modificador apertado bloqueia.
        self.win = Windows()
        self.win.phys |= {LCTRL, LALT}
        self.win.logical |= {LCTRL, LALT}
        n = native(self.win, with_keys=False)
        with self.assertRaises(PermissionError):
            n.insert('oi', ORIGEM)
        self.assertFalse(n.can_lift())
        self.assertEqual(self.win.sends, [])

    def test_sem_modificador_envio_igual_ao_de_hoje(self):
        self.segurando()
        self.n.insert('oi', ORIGEM)
        self.assertEqual(
            self.win.sends, [([(0, ord('o'), 4), (0, ord('o'), 6), (0, ord('i'), 4), (0, ord('i'), 6)], 0)]
        )

    def test_soltar_no_meio_do_texto_longo_para_sem_atalho(self):
        self.segurando(LCTRL, LALT)
        count = {'n': 0}

        def depois():
            count['n'] += 1
            if count['n'] == 32:
                self.win.during = None
                self.win.finger(LSHIFT)  # Shift no meio: para

        self.win.during = depois
        with self.assertRaises(PartialInsertion) as caught:
            self.n.insert('a' * 40, ORIGEM)
        self.assertEqual(caught.exception.count, 16)
        self.assertEqual((self.win.field, self.win.shortcuts), ('a' * 16, []))

    def test_gancho_mudo_solta_tudo_e_desliga(self):
        self.segurando(LCTRL, LALT)
        self.win.hook_dead = True
        with patch.object(PhysicalKeys, 'wait_seen', return_value=False):
            self.n.insert('oi', ORIGEM)
        self.assertEqual(self.win.shortcuts, [])
        self.assertEqual(
            self.win.mods(), set(), 'Sem gancho não se sabe o que os dedos fazem: nada fica apertado.'
        )
        self.assertFalse(self.n.keys.alive)
        self.assertFalse(self.n.can_lift())


@unittest.skipUnless(sys.platform == 'win32', 'Adaptador Windows')
class AtalhoComTeclasSinteticasTests(unittest.TestCase):
    """O atalho de gravação lê os dedos: as teclas sintéticas não encerram nem cancelam a gravação."""

    def setUp(self):
        from PySide6.QtCore import QCoreApplication
        from voz_local.hotkeys import Hotkeys

        self.app = QCoreApplication.instance() or QCoreApplication([])
        h = self.h = Hotkeys(self.app)
        h.register('ctrl+alt')
        h.timer.stop()
        self.events = []
        for name in ('pressed', 'released', 'cancelled'):
            getattr(h, name).connect(lambda n=name: self.events.append(n))
        self.original = h.u
        self.win = Windows()
        h.u = self.win

    def tearDown(self):
        self.h.u = self.original
        self.h.physical = None
        self.h.close()
        self.app.removeNativeEventFilter(self.h.filter)

    def poll(self, at):
        with patch('voz_local.modifier_chord.time.monotonic', return_value=at):
            self.h._poll()

    def grava(self):
        self.poll(-1)
        self.win.finger(LCTRL)
        self.win.finger(LALT)
        self.poll(0)
        self.poll(0.2)
        self.assertEqual(self.events, ['pressed'])
        n = native(self.win)
        self.h.physical = self.win.keys
        return n

    def test_digitar_no_meio_nao_encerra_e_soltar_encerra(self):
        n = self.grava()
        n.release_dictation_keys()
        self.assertEqual(self.win.mods(), set())
        self.assertEqual(n.keys.held(), {LCTRL, LALT})
        # O atalho é consultado a cada evento da rajada, inclusive com Ctrl e Alt soltos para o Windows.
        self.win.during = lambda: self.poll(0.3)
        with patch('voz_local.native.time.sleep'):
            n.insert('palavra por palavra', ORIGEM)
            n.backspace(3, ORIGEM)
            n.move(-1, ORIGEM)
        self.win.during = None
        self.poll(0.5)
        mods = [
            (vk, flags)
            for events, _ in self.win.sends
            for vk, _, flags in events
            if vk in (LCTRL, LALT, RCTRL, RALT)
        ]
        self.assertEqual(mods, [(LALT, 2), (LCTRL, 2)], 'O editor nunca recebe Ctrl ou Alt reapertados.')
        self.assertEqual(self.events, ['pressed'], 'Teclas sintéticas não encerram nem cancelam a gravação.')
        self.assertEqual(self.win.shortcuts, [])
        self.win.finger(LALT, up=True)
        self.poll(0.6)
        self.assertEqual(self.events, ['pressed', 'released'], 'Soltar Ctrl+Alt encerra como hoje.')

    def test_f8_sem_modificadores_e_sem_atalho_de_colar(self):
        from voz_local.core import parse_hotkey, Settings
        from voz_local.painel_ditado import modo_texto

        self.assertEqual(parse_hotkey('F8'), (frozenset(), 'f8'))
        self.assertTrue(modo_texto(Settings(hotkey='f8', live_field=True, auto_insert=True))[2])
        self.win.RegisterHotKey = Mock(return_value=True)
        self.win.UnregisterHotKey = Mock(return_value=True)
        self.h.register('F8')
        self.win.RegisterHotKey.assert_called_once_with(None, 0xB111, 0x4000, 119)
        self.assertFalse(self.h.modifier_only)
        with self.assertRaises(ValueError):
            self.h.register_paste('F8')
        self.h.active = True
        self.win.finger(119)
        self.poll(0.3)
        self.assertEqual(self.events, [])
        self.win.finger(119, up=True)
        self.poll(0.4)
        self.assertEqual(self.events, ['released'])
        self.h.unregister()

    def test_soltar_ctrl_e_alt_encerra_mesmo_com_estado_sintetico(self):
        n = self.grava()
        n.insert('oi', ORIGEM)
        self.win.finger(LCTRL, up=True)
        self.win.finger(LALT, up=True)
        self.poll(0.6)
        self.assertEqual(self.events, ['pressed', 'released'])

    def test_tecla_de_verdade_durante_o_ditado_ainda_cancela(self):
        self.grava()
        self.win.finger(0x51)
        self.poll(0.4)  # Ctrl+Alt+Q é a barra no ABNT2
        self.assertEqual(self.events, ['pressed', 'cancelled'])

    def test_backspace_de_verdade_durante_o_ditado_ainda_cancela(self):
        self.grava()
        self.win.finger(0x08)
        self.poll(0.4)
        self.assertEqual(self.events, ['pressed', 'cancelled'])

    def test_gancho_mudo_volta_a_ler_o_windows(self):
        n = self.grava()
        self.win.hook_dead = True
        with patch.object(PhysicalKeys, 'wait_seen', return_value=False):
            n.insert('oi', ORIGEM)
        self.poll(0.5)
        self.assertEqual(
            self.events, ['pressed', 'released'], 'Sem gancho a gravação termina e o texto entra no fim.'
        )


from test_texto_no_campo import Campo  # noqa: E402


class FakeKeys:
    made = []

    def __init__(self, *_, ok=True):
        self.ok = ok
        self.alive = False
        self.stopped = False
        FakeKeys.made.append(self)

    def start(self):
        self.alive = self.ok
        return self.ok

    def stop(self):
        self.alive = False
        self.stopped = True


@unittest.skipUnless(sys.platform == 'win32', 'Texto ao vivo só no Windows')
class AppCtrlAltTests(Campo):
    def setUp(self, **settings):
        super().setUp(**settings)
        FakeKeys.made = []
        self.w.hotkeys.modifier_only = True
        self.w.hotkeys.physical = None
        self.p = patch('voz_local.app.PhysicalKeys', FakeKeys)
        self.p.start()
        self.native.can_lift.return_value = True

    def tearDown(self):
        self.p.stop()
        super().tearDown()

    def segura_e_fala(self):
        self.start()
        self.native.modifiers_down.return_value = True

    def test_palavras_entram_com_ctrl_alt_segurados_e_soltar_encerra(self):
        self.engine.final_text = 'Texto final completo.'
        self.segura_e_fala()
        keys = FakeKeys.made[0]
        self.assertIs(self.native.keys, keys)
        self.assertIs(self.w.hotkeys.physical, keys)
        self.say('Texto final')
        self.assertEqual(self.field, 'Texto final')
        self.say('Texto final completo')
        self.assertEqual(self.field, 'Texto final completo')
        self.native.modifiers_down.return_value = False
        self.finish()  # on_release: os dedos soltaram Ctrl+Alt
        self.assertEqual(self.field, 'Texto final completo.')
        self.assertTrue(keys.stopped)
        self.assertIsNone(self.native.keys)
        self.assertIsNone(self.w.hotkeys.physical)
        self.assertEqual(self.w.last_metrics['outcome'], 'injected')

    def test_combinacao_que_nao_deixa_soltar_continua_so_no_fim(self):
        self.segura_e_fala()
        self.native.can_lift.return_value = False
        self.say('Texto final')
        self.say('Texto final completo')
        self.assertEqual(self.field, '')
        self.native.modifiers_down.return_value = False
        self.finish()
        self.assertEqual(self.inserted, ['Texto final completo.'])

    def test_gancho_recusado_comportamento_de_hoje(self):
        with patch('voz_local.app.PhysicalKeys', lambda *a: FakeKeys(ok=False)):
            self.segura_e_fala()
        self.assertIsNone(getattr(self.w, 'lift_keys', None))
        self.say('Texto final')
        self.say('Texto final completo')
        self.assertEqual(self.field, '')

    def test_esc_apaga_e_desliga_o_gancho(self):
        self.segura_e_fala()
        keys = FakeKeys.made[0]
        self.say('Texto final completo')
        self.w.cancel()
        self.assertTrue(keys.stopped)
        self.assertIsNone(self.native.keys)

    def test_mouse4_nao_liga_o_gancho(self):
        self.w.on_hold_down()
        self.assertEqual(self.w.state, 'recording')
        self.assertEqual(FakeKeys.made, [])
        self.w.on_hold_up()
        self.pump(lambda: self.w.state == 'idle')

    def test_ctrl_win_nao_liga_o_gancho(self):
        self.w.toggle_origin = (0.0, None)
        self.w.on_toggle()
        self.assertEqual(self.w.state, 'recording')
        self.assertEqual(FakeKeys.made, [])
        self.w.on_toggle()
        self.pump(lambda: self.w.state == 'idle')

    def test_atalho_com_tecla_nao_liga_o_gancho(self):
        self.w.hotkeys.modifier_only = False
        self.start()
        self.assertEqual(FakeKeys.made, [])


@unittest.skipUnless(sys.platform == 'win32', 'Texto ao vivo só no Windows')
class AppModosQueNaoMudamTests(Campo):
    def setUp(self, **settings):
        super().setUp(**settings)
        FakeKeys.made = []
        self.w.hotkeys.modifier_only = True
        self.p = patch('voz_local.app.PhysicalKeys', FakeKeys)
        self.p.start()

    def tearDown(self):
        self.p.stop()
        super().tearDown()

    def test_opcao_desligada_nao_liga_o_gancho(self):
        self.w.settings = dataclasses.replace(self.w.settings, live_field=False)
        self.start()
        self.assertEqual(FakeKeys.made, [])

    def test_modo_apertar_para_comecar_nao_liga_o_gancho(self):
        self.w.settings = dataclasses.replace(self.w.settings, recording_mode='toggle')
        self.start()
        self.assertEqual(FakeKeys.made, [])
