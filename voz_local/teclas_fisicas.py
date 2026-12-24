"""Estado físico de Ctrl, Alt, Shift e Win durante o ditado com Ctrl+Alt segurados.

Para escrever no campo enquanto a pessoa segura Ctrl+Alt, Native solta as duas teclas uma vez.
GetAsyncKeyState passa a refletir essa soltura sintética, então o atalho de gravação
precisa do que os dedos fazem de fato:
este gancho de teclado de baixo nível ignora tecla injetada (LLKHF_INJECTED) e guarda só se
cada uma das teclas de WATCH está apertada. Não guarda nenhuma outra tecla, nem ordem, nem texto.

Só existe enquanto dura uma gravação segurando Ctrl+Alt com a opção live_field ligada, numa
linha de execução própria com fila de mensagens própria, e nunca consome tecla."""

from __future__ import annotations
import ctypes as C
import sys
import threading
import time

# Modificadores com lado, mais as teclas que o próprio app injeta (Backspace, setas, VK_PACKET e a
# tecla neutra 0xE8): estas também precisam do estado físico para o atalho não confundir com as sintéticas.
MODS = (0xA0, 0xA1, 0xA2, 0xA3, 0xA4, 0xA5, 0x5B, 0x5C)
INJECTED = (0x08, 0x25, 0x27, 0x2E, 0xE7, 0xE8)
WATCH = frozenset(MODS + INJECTED)
GENERIC = {16: (0xA0, 0xA1), 17: (0xA2, 0xA3), 18: (0xA4, 0xA5), 91: (0x5B,), 92: (0x5C,)}
# Marca as teclas que o app injeta (dwExtraInfo): o gancho reconhece a própria rajada pelo número.
TAG = 0x564C_0000_0000


class _KbInfo(C.Structure):
    _fields_ = [
        ('vk', C.c_uint32),
        ('scan', C.c_uint32),
        ('flags', C.c_uint32),
        ('time', C.c_uint32),
        ('extra', C.c_size_t),
    ]


class PhysicalKeys:
    def __init__(self, initial=None) -> None:
        """initial: função vk -> bool para o estado de partida (GetAsyncKeyState antes de qualquer tecla sintética)."""
        self.alive = False
        self.seen = 0
        self._seq = 0
        if initial is None and sys.platform == 'win32':
            user32 = C.WinDLL('user32')
            user32.GetAsyncKeyState.restype = C.c_short
            initial = lambda vk: bool(user32.GetAsyncKeyState(vk) & 0x8000)
        self._down = set(vk for vk in WATCH if initial and initial(vk))
        self._thread = None
        self._thread_id = 0

    # Leitura -----------------------------------------------------------------------------
    def is_down(self, vk: int) -> bool:
        return any(k in self._down for k in GENERIC.get(vk, (vk,)))

    def watches(self, vk: int) -> bool:
        return vk in GENERIC or vk in WATCH

    def held(self) -> set:
        return {vk for vk in MODS if vk in self._down}

    # Rajada do app -------------------------------------------------------------------------
    def next_tag(self) -> tuple[int, int]:
        self._seq += 1
        return self._seq, TAG | self._seq

    def wait_seen(self, seq: int, timeout: float = 0.5) -> bool:
        """Espera o gancho ver a última tecla da rajada `seq`: a partir daí o estado físico já
        inclui tudo o que veio antes dela na fila do Windows."""
        end = time.monotonic() + timeout
        while self.seen < seq:
            if not self.alive or time.monotonic() > end:
                return False
            time.sleep(0.002)
        return True

    def event(self, vk: int, up: bool, injected: bool, extra: int) -> None:
        """Um evento do gancho, já decodificado (separado para teste)."""
        if injected:
            if extra & ~0xFFFFFFFF == TAG and (extra & 0xFFFFFFFF) > self.seen:
                self.seen = extra & 0xFFFFFFFF
            return
        if vk in WATCH:
            if up:
                self._down.discard(vk)
            else:
                self._down.add(vk)

    # Gancho do Windows ----------------------------------------------------------------------
    def start(self) -> bool:
        if sys.platform != 'win32':
            return False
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

            def callback(code, message, data):
                # Só anota e devolve rápido: o Windows exige resposta em poucos milissegundos.
                try:
                    if code == 0:
                        info = C.cast(data, C.POINTER(_KbInfo)).contents
                        self.event(info.vk, bool(info.flags & 0x80), bool(info.flags & 0x10), info.extra)
                except Exception:
                    pass
                return u.CallNextHookEx(None, code, message, data)

            proc = proc_type(callback)
            self._proc = proc
            hook = u.SetWindowsHookExW(13, proc, k.GetModuleHandleW(None), 0)
            state['hook'] = hook
            state['thread'] = k.GetCurrentThreadId()
            ready.set()
            if not hook:
                return
            msg = W.MSG()
            while u.GetMessageW(C.byref(msg), None, 0, 0) > 0:
                pass
            u.UnhookWindowsHookEx(hook)

        self._thread = threading.Thread(target=run, daemon=True, name='voz-local-teclas')
        self._thread.start()
        ready.wait(3)
        if not state.get('hook'):
            return False
        self._thread_id = state['thread']
        self.alive = True
        return True

    def stop(self) -> None:
        self.alive = False
        if self._thread is not None and self._thread_id:
            try:
                C.WinDLL('user32').PostThreadMessageW(self._thread_id, 0x0012, 0, 0)
            except Exception:
                pass
            self._thread.join(2)
        self._thread = None
        self._thread_id = 0
