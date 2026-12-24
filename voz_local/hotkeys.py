"""Atalho nativo registrado, sem registrar ou armazenar as demais teclas."""

import collections
import ctypes as C
import sys
from PySide6.QtCore import QObject, Signal, QTimer, QAbstractNativeEventFilter
from .core import parse_hotkey
from .modifier_chord import ModifierChord, TapChord, ComboTap

# Modificadores e a tecla neutra 0xE8 que o próprio app injeta: nunca contam como tecla presa.
STALE_SKIP = {16, 17, 18, 91, 92, 160, 161, 162, 163, 164, 165, 0xE8}


class _MouseInfo(C.Structure):
    _fields_ = [
        ('x', C.c_long),
        ('y', C.c_long),
        ('mouseData', C.c_uint32),
        ('flags', C.c_uint32),
        ('time', C.c_uint32),
        ('extra', C.c_size_t),
    ]


class Hotkeys(QObject):
    pressed = Signal()
    released = Signal()
    cancelled = Signal()
    toggled = Signal()
    toggle_down = Signal()
    hold_down = Signal()
    hold_up = Signal()
    paste_last = Signal()
    fix_text = Signal()

    def __init__(self, app):
        super().__init__()
        self.app = app
        self.active = False
        self.keycode = 0
        self.registered = False
        self.paste_registered = False
        self.handsfree = False
        self.tap = TapChord()
        self.fix_enabled = False
        self.fix_tap = ComboTap(3)
        self.mouse_hook = None
        self.mouse_proc = None
        self.mouse_events = collections.deque()
        self.mouse_held = set()
        self.timer = QTimer(self)
        self.timer.setInterval(20)
        self.timer.timeout.connect(self._poll)
        self.cancel_on = False
        self.modifier_only = False
        self.chord = ModifierChord()
        self.stale = None
        # O Windows vê Ctrl e Alt soltos, só os dedos decidem quando a gravação termina.
        self.physical = None
        if sys.platform == 'win32':
            from ctypes import wintypes as W

            self.u = C.WinDLL('user32', use_last_error=True)
            self.u.RegisterHotKey.argtypes = [W.HWND, C.c_int, W.UINT, W.UINT]
            self.u.UnregisterHotKey.argtypes = [W.HWND, C.c_int]
            self.u.GetAsyncKeyState.restype = C.c_short
            owner = self

            class Filter(QAbstractNativeEventFilter):
                def nativeEventFilter(self, event_type, message):
                    m = W.MSG.from_address(int(message))
                    if m.message == 0x312:
                        if m.wParam == 0xB112:
                            owner.cancelled.emit()
                            return True, 0
                        if m.wParam == 0xB113:
                            owner.paste_last.emit()
                            return True, 0
                        if m.wParam == 0xB111:
                            if not owner.active:
                                owner.active = True
                                owner.pressed.emit()
                            return True, 0
                    return False, 0

            self.filter = Filter()
            app.installNativeEventFilter(self.filter)

    def register(self, text):
        mods, key = parse_hotkey(text)
        self.unregister()
        if sys.platform == 'win32':
            if not key:
                self.modifier_only = True
                self.chord = ModifierChord()
                self.registered = True
                self.timer.start()
                return
            bits = sum({'ctrl': 2, 'shift': 4, 'alt': 1, 'win': 8}[m] for m in mods)
            self.keycode = (
                32
                if key == 'space'
                else (111 + int(key[1:]) if key.startswith('f') and len(key) > 1 else ord(key.upper()))
            )
            if not self.u.RegisterHotKey(None, 0xB111, bits | 0x4000, self.keycode):
                raise RuntimeError('Atalho ocupado ou recusado pelo Windows. Escolha outra combinação.')
            self.registered = True
            self.timer.start()
        else:
            raise RuntimeError('Atalho global não suportado neste sistema.')

    def register_paste(self, text):
        if sys.platform != 'win32':
            return
        self.unregister_paste()
        if not text:
            return
        mods, key = parse_hotkey(text)
        if not mods or not key:
            raise ValueError('Use modificador e uma tecla, por exemplo alt+shift+v.')
        bits = sum({'ctrl': 2, 'shift': 4, 'alt': 1, 'win': 8}[m] for m in mods)
        code = (
            32
            if key == 'space'
            else (111 + int(key[1:]) if key.startswith('f') and len(key) > 1 else ord(key.upper()))
        )
        if not self.u.RegisterHotKey(None, 0xB113, bits | 0x4000, code):
            raise RuntimeError('Atalho de colar último ocupado ou recusado pelo Windows. Escolha outro.')
        self.paste_registered = True

    def unregister_paste(self):
        if sys.platform == 'win32' and getattr(self, 'paste_registered', False):
            self.u.UnregisterHotKey(None, 0xB113)
            self.paste_registered = False

    def enable_cancel(self, on):
        if self.cancel_on == on:
            return
        self.cancel_on = on
        if sys.platform == 'win32':
            self.u.UnregisterHotKey(None, 0xB112)
            if on:
                self.u.RegisterHotKey(None, 0xB112, 0x4000, 27)

    def _down(self):
        windows = lambda key: bool(self.u.GetAsyncKeyState(key) & 0x8000)
        keys = self.physical
        if keys is None or not keys.alive:
            return windows
        return lambda key: keys.is_down(key) if keys.watches(key) else windows(key)

    def _track_stale(self):
        # Tecla que o Windows já dava como apertada antes do Ctrl, Alt ou Win (tecla presa: um '=' preso
        # bastava para matar os atalhos) é ignorada até ser solta. Só códigos, nunca texto.
        down = self._down()
        if not any(down(key) for key in (16, 17, 18, 91, 92)):
            self.stale = None
        elif self.stale is None:
            self.stale = {key for key in range(8, 255) if key not in STALE_SKIP and down(key)}
        elif self.stale:
            self.stale = {key for key in self.stale if down(key)}

    def _other(self, down, modifiers):
        stale = self.stale or ()
        return any(down(key) for key in range(8, 255) if key not in modifiers and key not in stale)

    def _poll_modifier(self):
        down = self._down()
        ctrl = down(17)
        alt = down(0xA4)
        altgr = down(0xA5)
        other = False
        if (ctrl and alt) or self.active:
            # Apenas um booleano de conflito, sem registrar teclas ou formar texto.
            modifiers = {16, 17, 18, 91, 92, 160, 161, 162, 163, 164, 165}
            other = self._other(down, modifiers)
        event = self.chord.update(
            ctrl, alt, altgr=altgr, shift=down(16), win=down(91) or down(92), other=other
        )
        self.active = self.chord.active
        if event == 'pressed':
            self.pressed.emit()
        elif event == 'released':
            self.released.emit()
        elif event == 'cancelled':
            self.cancelled.emit()

    def set_handsfree(self, on):
        # Ctrl esquerdo + Win esquerdo, tocar para começar e tocar de novo para terminar (só Windows).
        self.handsfree = bool(on) and sys.platform == 'win32'
        self.tap = TapChord()
        if self.handsfree and not self.timer.isActive():
            self.timer.start()

    def _poll_tap(self):
        down = lambda key: bool(self.u.GetAsyncKeyState(key) & 0x8000)
        lctrl = down(0xA2)
        lwin = down(0x5B)
        blocked = False
        if lctrl or lwin:
            # Só um booleano de conflito: Ctrl/Win direitos, Alt, Shift ou qualquer outra tecla.
            modifiers = {16, 17, 18, 91, 92, 160, 161, 162, 163, 164, 165, 0xE8}
            blocked = down(0xA3) or down(0x5C) or down(18) or down(16) or self._other(down, modifiers)
        event = self.tap.update(lctrl, lwin, blocked=blocked)
        if event == 'down':
            self._mask_start()
            self.toggle_down.emit()
        elif event == 'tapped':
            self.toggled.emit()

    def set_fix(self, on):
        """Correção do texto: tocar Ctrl esquerdo + Shift esquerdo + Win esquerdo, sem outra tecla."""
        self.fix_enabled = bool(on) and sys.platform == 'win32'
        self.fix_tap = ComboTap(3)
        if self.fix_enabled:
            self.timer.start()

    def _poll_fix(self):
        down = lambda key: bool(self.u.GetAsyncKeyState(key) & 0x8000)
        keys = (down(0xA2), down(0xA0), down(0x5B))
        blocked = False
        if any(keys):
            # Só um booleano de conflito: lados direitos, Alt ou qualquer outra tecla.
            modifiers = {16, 17, 18, 91, 92, 160, 161, 162, 163, 164, 165, 0xE8}
            blocked = down(0xA3) or down(0xA1) or down(0x5C) or down(18) or self._other(down, modifiers)
        event = self.fix_tap.update(keys, blocked=blocked)
        if event == 'down':
            self._mask_start()
        elif event == 'tapped':
            self.fix_text.emit()

    def set_mouse(self, on):
        """Mouse 4 segura para falar; Mouse 5 liga e desliga. Os cliques são consumidos para o
        navegador não voltar ou avançar página enquanto a opção está ligada. O gancho mora numa
        linha de execução própria, com fila de mensagens própria: a janela ocupada nunca trava o mouse."""
        if sys.platform != 'win32':
            return
        if on and self.mouse_hook is None:
            import threading
            from ctypes import wintypes as W

            ready = threading.Event()
            state = {}

            def run():
                proc_type = C.WINFUNCTYPE(C.c_ssize_t, C.c_int, W.WPARAM, W.LPARAM)
                u = C.WinDLL('user32', use_last_error=True)
                k = C.WinDLL('kernel32')
                u.SetWindowsHookExW.argtypes = [C.c_int, proc_type, W.HINSTANCE, W.DWORD]
                u.SetWindowsHookExW.restype = C.c_void_p
                u.CallNextHookEx.argtypes = [C.c_void_p, C.c_int, W.WPARAM, W.LPARAM]
                u.CallNextHookEx.restype = C.c_ssize_t
                u.UnhookWindowsHookEx.argtypes = [C.c_void_p]
                k.GetModuleHandleW.restype = W.HMODULE
                self.hook_user = u
                proc = proc_type(self._mouse_event)
                self.mouse_proc = proc
                hook = u.SetWindowsHookExW(14, proc, k.GetModuleHandleW(None), 0)
                state['hook'] = hook
                state['thread'] = k.GetCurrentThreadId()
                ready.set()
                if not hook:
                    return
                msg = W.MSG()
                while u.GetMessageW(C.byref(msg), None, 0, 0) > 0:
                    pass
                u.UnhookWindowsHookEx(hook)

            self.mouse_thread = threading.Thread(target=run, daemon=True, name='voz-local-mouse')
            self.mouse_thread.start()
            ready.wait(3)
            if not state.get('hook'):
                raise RuntimeError('O Windows recusou ler os botões laterais do mouse.')
            self.mouse_hook = state['hook']
            self.mouse_thread_id = state['thread']
            if not self.timer.isActive():
                self.timer.start()
        elif not on and self.mouse_hook is not None:
            self.u.PostThreadMessageW(self.mouse_thread_id, 0x0012, 0, 0)
            self.mouse_thread.join(2)
            self.mouse_hook = None
            self.mouse_proc = None
            self.mouse_held.clear()

    def _mouse_event(self, code, message, data):
        # Só anota e devolve rápido: o Windows exige resposta em poucos milissegundos.
        try:
            if code == 0 and message in (0x020B, 0x020C):
                info = C.cast(data, C.POINTER(_MouseInfo)).contents
                button = (info.mouseData >> 16) & 0xFFFF
                if button in (1, 2) and not info.flags & 1:
                    self.mouse_events.append((button, message == 0x020B))
                    return 1
        except Exception:
            pass
        return self.hook_user.CallNextHookEx(None, code, message, data)

    def _drain_mouse(self):
        while self.mouse_events:
            button, down = self.mouse_events.popleft()
            if down and button in self.mouse_held:
                continue
            if down:
                self.mouse_held.add(button)
            else:
                self.mouse_held.discard(button)
            if button == 1:
                (self.hold_down if down else self.hold_up).emit()
            elif down:
                self.toggle_down.emit()
            else:
                self.toggled.emit()

    def _mask_start(self):
        # Tecla neutra 0xE8, sem caractere, com o Win apertado: o Windows não abre o Iniciar ao soltar.
        try:
            self.u.keybd_event(0xE8, 0, 0, 0)
            self.u.keybd_event(0xE8, 0, 2, 0)
        except Exception:
            pass

    def _poll(self):
        if self.mouse_events:
            self._drain_mouse()
        if self.handsfree or self.fix_enabled or (self.registered and self.modifier_only):
            self._track_stale()
        if self.handsfree:
            self._poll_tap()
        if self.fix_enabled:
            self._poll_fix()
        if not self.registered:
            return
        if self.modifier_only:
            self._poll_modifier()
            return
        if self.active and not (self.u.GetAsyncKeyState(self.keycode) & 0x8000):
            self.active = False
            self.released.emit()

    def unregister(self):
        if not self.handsfree and not self.fix_enabled and self.mouse_hook is None:
            self.timer.stop()
        self.active = False
        if self.registered and sys.platform == 'win32' and not self.modifier_only:
            self.u.UnregisterHotKey(None, 0xB111)
        self.registered = False
        self.modifier_only = False
        self.chord = ModifierChord()

    def close(self):
        self.unregister_paste()
        self.set_mouse(False)
        self.handsfree = False
        self.fix_enabled = False
        self.enable_cancel(False)
        self.unregister()
        self.timer.stop()
