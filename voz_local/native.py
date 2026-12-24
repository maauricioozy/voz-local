"""Foco e entrada Unicode. Leitura local só em campos validados para composição
ao vivo, correção solicitada ou aprendizado opcional. Nunca em senhas."""

from __future__ import annotations
import ctypes as C
import dataclasses
import sys
import time


@dataclasses.dataclass(frozen=True)
class Focus:
    token: tuple
    editable: bool
    reason: str = ''
    # Diagnóstico de falha: tipo de controle e framework (ex.: 50033/Chrome), nunca conteúdo.
    kind: str = dataclasses.field(default='', compare=False)
    privacy_unknown: bool = False


class Native:
    def __init__(self) -> None:
        self.platform = sys.platform
        self.error = ''
        self.focus_epoch = 0
        self.watch_active = False
        self.event_hooks = []
        # Estado físico das teclas (teclas_fisicas.PhysicalKeys), só durante o ditado segurando Ctrl+Alt.
        self.keys = None
        if self.platform == 'win32':
            self._init_windows()
        else:
            self.error = 'Inserção automática disponível somente no Windows.'

    def _init_windows(self):
        from ctypes import wintypes as W

        self.u = C.WinDLL('user32', use_last_error=True)
        self.u.GetForegroundWindow.restype = W.HWND
        self.u.GetWindowThreadProcessId.argtypes = [W.HWND, C.POINTER(W.DWORD)]
        self.u.GetWindowThreadProcessId.restype = W.DWORD
        self.u.GetAsyncKeyState.argtypes = [C.c_int]
        self.u.GetAsyncKeyState.restype = C.c_short
        try:
            import comtypes
            import comtypes.client

            comtypes.CoInitialize()
            module = comtypes.client.GetModule('UIAutomationCore.dll')
            self.uia_module = module
            self.ax = comtypes.client.CreateObject(
                '{FF48DBA4-60EF-4201-AA87-54103EEF594E}', interface=module.IUIAutomation
            )
            # Chromium ativa a árvore de acessibilidade sob demanda. Antecipar
            # a consulta evita usar o contêiner provisório no primeiro ditado.
            try:
                self.ax.GetFocusedElement()
            except Exception:
                pass
        except Exception as exc:
            self.ax = None
            self.error = 'UI Automation indisponível: ' + type(exc).__name__ + '. Use Copiar.'

        # Notificações de foco evitam consultas COM repetidas durante a inserção.
        # Guardamos só um contador, nunca título, texto ou nomes dos aplicativos.
        self.k = C.WinDLL('kernel32')
        self.k.GetTickCount.restype = C.c_uint32
        self._event_cb_type = C.WINFUNCTYPE(
            None, C.c_void_p, C.c_uint32, C.c_void_p, C.c_long, C.c_long, C.c_uint32, C.c_uint32
        )

        def event_callback(hook, event, hwnd, obj, child, thread, timestamp):
            if self.watch_active and ((timestamp - self.watch_tick) & 0xFFFFFFFF) < 0x80000000:
                self.focus_epoch += 1

        self._event_cb = self._event_cb_type(event_callback)
        self.u.SetWinEventHook.argtypes = [
            C.c_uint32,
            C.c_uint32,
            C.c_void_p,
            self._event_cb_type,
            C.c_uint32,
            C.c_uint32,
            C.c_uint32,
        ]
        self.u.SetWinEventHook.restype = C.c_void_p
        self.u.UnhookWinEvent.argtypes = [C.c_void_p]
        for ev in (3, 0x8005):
            h = self.u.SetWinEventHook(ev, ev, None, self._event_cb, 0, 0, 0)
            if h:
                self.event_hooks.append(h)

    def start_watch(self):
        self.watch_tick = self.k.GetTickCount() if self.platform == 'win32' else 0
        self.watch_active = True
        return self.serial()

    def serial(self):
        if self.platform == 'win32' and len(self.event_hooks) == 2:
            return (int(self.u.GetForegroundWindow() or 0), self.focus_epoch)
        return self.focus()

    def stop_watch(self):
        self.watch_active = False

    def close(self):
        self.stop_watch()
        if self.platform == 'win32':
            for h in self.event_hooks:
                self.u.UnhookWinEvent(h)
            self.event_hooks = []

    def _windows_element_in_window(self, element, hwnd) -> bool:
        """WebView pode ter outro PID. Exige ancestral na janela ativa exata."""
        try:
            walker = self.ax.RawViewWalker
            # Percorre somente a ancestralidade do foco, sem buscar outros
            # campos, ler conteúdo ou aceitar apenas o nome do aplicativo.
            for _ in range(48):
                if not element:
                    return False
                handle = int(element.CurrentNativeWindowHandle or 0)
                if handle == int(hwnd or 0) and handle:
                    return True
                element = walker.GetParentElement(element)
        except Exception:
            pass
        return False

    def focus(self) -> Focus:
        try:
            if self.platform == 'win32':
                from ctypes import wintypes as W

                hwnd = self.u.GetForegroundWindow()
                pid = W.DWORD()
                self.u.GetWindowThreadProcessId(hwnd, C.byref(pid))
                if self.ax is None:
                    return Focus((int(hwnd or 0), pid.value), False, self.error, privacy_unknown=True)
                el = self.ax.GetFocusedElement()
                if not el:
                    return Focus(
                        (int(hwnd or 0), pid.value),
                        False,
                        'Nenhum campo de texto identificado.',
                        privacy_unknown=True,
                    )
                if int(el.CurrentProcessId) != pid.value and not self._windows_element_in_window(el, hwnd):
                    return Focus(
                        (int(hwnd or 0), pid.value),
                        False,
                        'O foco mudou durante a validação do campo.',
                        privacy_unknown=True,
                    )
                # Não consultar CurrentName, Value, seleção, conteúdo, URL ou título.
                runtime = tuple(el.GetRuntimeId())
                password = bool(el.CurrentIsPassword)
                kind = int(el.CurrentControlType)
                enabled = bool(el.CurrentIsEnabled)
                editable = False
                readonly = None
                if enabled and not password and bool(el.CurrentIsKeyboardFocusable):
                    try:
                        pattern = el.GetCurrentPattern(10002).QueryInterface(
                            self.uia_module.IUIAutomationValuePattern
                        )
                        value = pattern.CurrentIsReadOnly
                        if isinstance(value, (bool, int)):
                            readonly = bool(value)
                    except Exception:
                        try:
                            pattern = el.GetCurrentPattern(10014).QueryInterface(
                                self.uia_module.IUIAutomationTextPattern
                            )
                            # Lê apenas o atributo booleano IsReadOnly, nunca GetText/Value/seleção.
                            value = pattern.DocumentRange.GetAttributeValue(40015)
                            if isinstance(value, (bool, int)):
                                readonly = bool(value)
                        except Exception:
                            pass
                    # Qt, Chromium e WebView podem expor o editor como Pane,
                    # Window ou Text. O padrão gravável confirma a capacidade;
                    # o tipo sozinho nunca autoriza inserir.
                    editable = (
                        kind in (50004, 50003, 50030, 50025, 50026, 50032, 50033, 50020) and readonly is False
                    )
                reason = (
                    'Campo protegido.'
                    if password
                    else ('' if editable else 'Editor gravável não confirmado; texto disponível em Copiar.')
                )
                if self.u.GetForegroundWindow() != hwnd:
                    return Focus(
                        (int(hwnd or 0), pid.value),
                        False,
                        'O foco mudou durante a validação do campo.',
                        privacy_unknown=True,
                    )
                try:
                    fw = str(el.CurrentFrameworkId or '')[:16]
                except Exception:
                    fw = ''
                return Focus(
                    (int(hwnd or 0), int(el.CurrentProcessId), runtime),
                    editable,
                    reason,
                    f'{kind}/{fw}/ro={readonly}',
                )
        except Exception as exc:
            return Focus(
                (),
                False,
                'Não foi possível validar o campo: ' + type(exc).__name__ + '. Use Copiar.',
                privacy_unknown=True,
            )
        return Focus((), False, self.error, privacy_unknown=True)

    def screen_point(self, origin: Focus | None = None):
        """Origem do monitor da janela de destino, sem consultar conteúdo."""
        if self.platform != 'win32':
            return None
        try:
            from ctypes import wintypes as W

            class Info(C.Structure):
                _fields_ = [('size', W.DWORD), ('monitor', W.RECT), ('work', W.RECT), ('flags', W.DWORD)]

            self.u.MonitorFromWindow.argtypes = [W.HWND, W.DWORD]
            self.u.MonitorFromWindow.restype = C.c_void_p
            self.u.GetMonitorInfoW.argtypes = [C.c_void_p, C.POINTER(Info)]
            hwnd = origin.token[0] if origin is not None and origin.token else self.u.GetForegroundWindow()
            monitor = self.u.MonitorFromWindow(hwnd, 2)
            info = Info()
            info.size = C.sizeof(Info)
            if monitor and self.u.GetMonitorInfoW(monitor, C.byref(info)):
                # Qt conserva a origem do monitor no Windows com DPI misto.
                # Evita usar o centro físico da janela como coordenada lógica.
                return info.monitor.left + 1, info.monitor.top + 1
        except Exception:
            pass
        return None

    def modifiers_down(self) -> bool:
        if self.platform == 'win32':
            return any(self.u.GetAsyncKeyState(k) & 0x8000 for k in (16, 17, 18, 91, 92))
        return False

    # Uma única soltura ao iniciar. Reapertar Alt a cada palavra abre menus e
    # tira o foco do campo em editores Chromium. O gancho segue os dedos.
    LIFT_OK = frozenset((0xA2, 0xA3, 0xA4))
    LIFT_SCAN = {0xA2: (0x1D, 0), 0xA3: (0x1D, 1), 0xA4: (0x38, 0)}

    def _lift_plan(self):
        """Teclas a soltar. Tupla vazia se já soltas e None se o envio for inseguro."""
        if not self.modifiers_down():
            return ()
        keys = self.keys
        if self.platform != 'win32' or keys is None or not keys.alive:
            return None
        logical = {
            vk
            for vk in (0xA0, 0xA1, 0xA2, 0xA3, 0xA4, 0xA5, 0x5B, 0x5C)
            if self.u.GetAsyncKeyState(vk) & 0x8000
        }
        held = keys.held()
        if (
            not logical
            or not logical <= self.LIFT_OK
            or not held <= self.LIFT_OK
            or 0xA4 not in held
            or not held & {0xA2, 0xA3}
        ):
            return None
        return tuple(vk for vk in (0xA4, 0xA3, 0xA2) if vk in logical)

    def can_lift(self) -> bool:
        return bool(self._lift_plan())

    def release_dictation_keys(self):
        plan = self._lift_plan()
        if plan:
            self._win_wrapped([], plan)

    def _blocked(self) -> bool:
        return self._lift_plan() is None

    def _lift_events(self, vks):
        # Alt solto sem outra tecla no meio abre o menu da janela: a tecla neutra 0xE8 vai antes.
        events = [(0xE8, 0, 0), (0xE8, 0, 2)] if 0xA4 in vks else []
        return events + [(vk, self.LIFT_SCAN[vk][0], self.LIFT_SCAN[vk][1] | 2) for vk in vks]

    def _win_wrapped(self, events, plan):
        keys = getattr(self, 'keys', None)
        if not keys or not keys.alive or (not plan and not keys.held()):
            if plan:
                raise PermissionError('Estado do atalho indisponível.')
            self._win_send(events)
            return
        seq, tag = keys.next_tag()
        self._win_send(self._lift_events(plan or ()) + events, tag)
        # Se o gancho saiu, o atalho volta a consultar o Windows e encerra.
        if not keys.wait_seen(seq):
            keys.alive = False

    def insert(self, text: str, origin: Focus, allowed=lambda: True) -> int:
        if not origin.editable or not origin.token:
            raise PermissionError(origin.reason or 'Campo não validado.')
        if any(ord(c) < 32 and c not in '\n\t' for c in text):
            raise ValueError('Texto contém caracteres de controle não permitidos.')
        if not allowed() or self._blocked():
            raise PermissionError('Foco alterado ou modificadores pressionados. Nada foi inserido.')
        serial = self.serial()
        sent = 0
        rich = self._win_richedit(origin) if self.platform == 'win32' else None
        # Pequenos blocos permitem interromper uma mudança de foco. Aqui não há Enter: só o comando opcional press_enter.
        for chunk in [text[i : i + 16] for i in range(0, len(text), 16)]:
            plan = self._lift_plan()
            if not allowed() or self.serial() != serial or plan is None or (rich and plan):
                raise PartialInsertion(sent)
            # O navegador pode trocar de campo no mesmo HWND antes de o Qt
            # processar o evento de foco entre os blocos.
            if self.focus() != origin:
                if not sent:
                    raise PermissionError('O campo mudou antes da inserção.')
                raise PartialInsertion(sent)
            try:
                if rich:
                    self._win_replacesel(rich, chunk)
                elif self.platform == 'win32':
                    self._win_unicode(chunk, plan)
            except Exception as exc:
                # O sistema pode ter aplicado parte do bloco antes de devolver o erro.
                raise UnconfirmedInsertion(sent) from exc
            sent += len(chunk)
        return sent

    def live_capable(self, origin: Focus) -> bool:
        return self.platform == 'win32' and bool(
            origin.editable and origin.token and not origin.privacy_unknown
        )

    def composicao(self, origin: Focus):
        from .composicao import abrir

        return abrir(self, origin)

    def backspace(self, count: int, origin: Focus, allowed=lambda: True) -> int:
        """Apaga count caracteres antes do cursor, só no campo validado e sem modificadores.
        Devolve quantos apagou; para no meio se o foco mudar. Usado para acertar o fim do texto ao vivo."""
        if self.platform != 'win32':
            raise RuntimeError('Texto ao vivo no campo disponível só no Windows.')
        if not origin.editable or not origin.token:
            raise PermissionError(origin.reason or 'Campo não validado.')
        return self._repeat(0x08, 0, count, origin, allowed, 16)

    def move(self, count: int, origin: Focus, allowed=lambda: True) -> int:
        """Anda o cursor |count| caracteres (negativo: para a esquerda), com as mesmas travas de backspace.
        Devolve quantos andou. Usado para corrigir um trecho no meio do texto ao vivo sem reescrever o resto."""
        if self.platform != 'win32':
            raise RuntimeError('Texto ao vivo no campo disponível só no Windows.')
        if not origin.editable or not origin.token:
            raise PermissionError(origin.reason or 'Campo não validado.')
        # Setas são teclas estendidas (flag 1); sem a flag viram o teclado numérico.
        return self._repeat(0x25 if count < 0 else 0x27, 1, abs(count), origin, allowed, 64)

    def _repeat(self, vk: int, flag: int, count: int, origin: Focus, allowed, block: int) -> int:
        if count <= 0:
            return 0
        if not allowed() or self._blocked():
            raise PermissionError('Foco alterado ou modificadores pressionados. Nada foi apagado.')
        serial = self.serial()
        sent = 0
        while sent < count:
            plan = self._lift_plan()
            if not allowed() or self.serial() != serial or plan is None:
                break
            if self.focus() != origin:
                if not sent:
                    raise PermissionError('O campo mudou antes da correção.')
                break
            n = min(block, count - sent)
            self._win_wrapped([(vk, 0, flag), (vk, 0, flag | 2)] * n, plan)
            time.sleep(0.03)
            sent += n
        return sent

    def read_field(self, origin: Focus, whole: bool = False) -> tuple[str, bool]:
        """Texto do campo em foco para a correção: a seleção, se houver; senão o campo inteiro.
        Com whole, ignora a seleção (aprendizado pelas edições). Devolve (texto, é_seleção).
        Só no Windows, só no campo validado e nunca em senha."""
        if self.platform != 'win32' or self.ax is None:
            raise RuntimeError('Correção disponível só no Windows.')
        if not origin.editable or not origin.token:
            raise PermissionError(origin.reason or 'Campo não validado.')
        el = self.ax.GetFocusedElement()
        if not el or tuple(el.GetRuntimeId()) != origin.token[2] or bool(el.CurrentIsPassword):
            raise PermissionError('O foco mudou. Nada foi lido.')
        text = None
        try:
            pattern = el.GetCurrentPattern(10014).QueryInterface(self.uia_module.IUIAutomationTextPattern)
            selection = None if whole else pattern.GetSelection()
            for i in range(selection.Length if selection else 0):
                chunk = selection.GetElement(i).GetText(4000)
                if chunk and chunk.strip():
                    return chunk.replace('\r\n', '\n').replace('\r', '\n'), True
            text = pattern.DocumentRange.GetText(4000)
        except Exception:
            pass
        if text is None:
            try:
                pattern = el.GetCurrentPattern(10002).QueryInterface(
                    self.uia_module.IUIAutomationValuePattern
                )
                text = pattern.CurrentValue
            except Exception:
                text = None
        if text is None:
            raise RuntimeError('Este campo não deixa ler o texto.')
        return str(text).replace('\r\n', '\n').replace('\r', '\n'), False

    def replace_field(self, text: str, origin: Focus, whole: bool, allowed=lambda: True) -> int:
        """Troca o texto: com whole, seleciona tudo (Ctrl+A) antes; senão substitui a seleção.
        Quebra de linha vai como Shift+Enter, que não envia mensagem no WhatsApp."""
        if self.platform != 'win32':
            raise RuntimeError('Correção disponível só no Windows.')
        if not allowed() or self.focus() != origin or self.modifiers_down():
            raise PermissionError('Foco alterado ou modificadores pressionados. Nada foi trocado.')
        if whole:
            self._win_keys([(0x11, 0), (0x41, 0), (0x41, 2), (0x11, 2)])
        sent = 0
        for n, line in enumerate(text.split('\n')):
            if n:
                self._win_keys([(0x10, 0), (0x0D, 0), (0x0D, 2), (0x10, 2)])
                sent += 1
            if line:
                sent += self.insert(line, origin, allowed)
        return sent

    def _win_keys(self, keys):
        self._win_send([(vk, 0, flags) for vk, flags in keys])
        time.sleep(0.03)

    def _win_send(self, events, extra=0):
        """Um único SendInput com eventos (vk, scan, flags); extra marca as rajadas do texto ao vivo."""
        from ctypes import wintypes as W

        class K(C.Structure):
            _fields_ = [
                ('vk', W.WORD),
                ('scan', W.WORD),
                ('flags', W.DWORD),
                ('time', W.DWORD),
                ('extra', C.c_size_t),
            ]

        class M(C.Structure):
            _fields_ = [
                ('dx', W.LONG),
                ('dy', W.LONG),
                ('data', W.DWORD),
                ('flags', W.DWORD),
                ('time', W.DWORD),
                ('extra', C.c_size_t),
            ]

        class U(C.Union):
            _fields_ = [('ki', K), ('mi', M)]

        class I(C.Structure):
            _fields_ = [('type', W.DWORD), ('u', U)]

        # Só a última tecla confirma que o gancho já viu a rajada inteira.
        inputs = (I * len(events))(
            *[
                I(1, U(ki=K(vk, scan, flags, 0, extra if i == len(events) - 1 else 0)))
                for i, (vk, scan, flags) in enumerate(events)
            ]
        )
        self.u.SendInput.argtypes = [W.UINT, C.POINTER(I), C.c_int]
        if self.u.SendInput(len(events), inputs, C.sizeof(I)) != len(events):
            raise RuntimeError('O Windows não confirmou a injeção completa. Não repetir automaticamente.')

    def press_enter(self, origin: Focus, allowed=lambda: True) -> None:
        """Uma tecla Enter, só no mesmo campo validado e sem modificadores; usada apenas pelo
        comando falado opcional "aperte enter", depois de a inserção terminar inteira."""
        if not origin.editable or not origin.token:
            raise PermissionError(origin.reason or 'Campo não validado.')
        if not allowed() or self.focus() != origin or self.modifiers_down():
            raise PermissionError('Foco alterado ou modificadores pressionados. Enter não foi enviado.')
        if self.platform == 'win32':
            self._win_enter()
        else:
            raise RuntimeError('Enter por voz indisponível nesta plataforma.')

    def _win_enter(self):
        from ctypes import wintypes as W

        class K(C.Structure):
            _fields_ = [
                ('vk', W.WORD),
                ('scan', W.WORD),
                ('flags', W.DWORD),
                ('time', W.DWORD),
                ('extra', C.c_size_t),
            ]

        class M(C.Structure):
            _fields_ = [
                ('dx', W.LONG),
                ('dy', W.LONG),
                ('data', W.DWORD),
                ('flags', W.DWORD),
                ('time', W.DWORD),
                ('extra', C.c_size_t),
            ]

        class U(C.Union):
            _fields_ = [('ki', K), ('mi', M)]

        class I(C.Structure):
            _fields_ = [('type', W.DWORD), ('u', U)]

        inputs = (I * 2)(I(1, U(ki=K(0x0D, 0, 0, 0, 0))), I(1, U(ki=K(0x0D, 0, 2, 0, 0))))
        self.u.SendInput.argtypes = [W.UINT, C.POINTER(I), C.c_int]
        if self.u.SendInput(2, inputs, C.sizeof(I)) != 2:
            raise RuntimeError('O Windows não confirmou o Enter.')

    def edit_hwnd(self, origin: Focus):
        """Somente controles Edit/RichEdit da janela e processo em foco."""
        try:
            from ctypes import wintypes as W

            class Info(C.Structure):
                _fields_ = [
                    ('size', W.DWORD),
                    ('flags', W.DWORD),
                    ('active', W.HWND),
                    ('focus', W.HWND),
                    ('capture', W.HWND),
                    ('menu', W.HWND),
                    ('move', W.HWND),
                    ('caret', W.HWND),
                    ('rect', W.RECT),
                ]

            hwnd = self.u.GetForegroundWindow()
            if not hwnd or hwnd != origin.token[0]:
                return None
            info = Info()
            info.size = C.sizeof(Info)
            if (
                not self.u.GetGUIThreadInfo(self.u.GetWindowThreadProcessId(hwnd, None), C.byref(info))
                or not info.focus
            ):
                return None
            name = C.create_unicode_buffer(64)
            self.u.GetClassNameW.argtypes = [W.HWND, W.LPWSTR, C.c_int]
            self.u.GetClassNameW(info.focus, name, 64)
            pid = W.DWORD()
            self.u.GetWindowThreadProcessId(info.focus, C.byref(pid))
            if pid.value != origin.token[1]:
                return None
            kind = name.value.lower()
            if kind == 'edit' or kind.startswith('richedit') or kind.startswith('windowsforms10.edit.'):
                return info.focus, kind.startswith('richedit')
            return None
        except Exception:
            return None

    def _win_richedit(self, origin: Focus):
        editor = self.edit_hwnd(origin)
        return editor[0] if editor and editor[1] else None

    def _win_replacesel(self, hwnd, text):
        from ctypes import wintypes as W

        self.u.SendMessageTimeoutW.argtypes = [
            W.HWND,
            W.UINT,
            W.WPARAM,
            W.LPCWSTR,
            W.UINT,
            W.UINT,
            C.POINTER(C.c_size_t),
        ]
        self.u.SendMessageTimeoutW.restype = C.c_size_t
        result = C.c_size_t()
        # EM_REPLACESEL com desfazer, igual a digitar no cursor; SMTO_ABORTIFHUNG.
        if not self.u.SendMessageTimeoutW(hwnd, 0x00C2, 1, text, 0x0002, 2000, C.byref(result)):
            raise RuntimeError('O editor não confirmou a inserção. Não repetir automaticamente.')

    def _win_unicode(self, text, plan=None):
        units = list(memoryview(text.encode('utf-16-le')).cast('H'))
        self._win_wrapped([event for unit in units for event in ((0, unit, 4), (0, unit, 6))], plan)


class PartialInsertion(RuntimeError):
    def __init__(self, count):
        self.count = count
        super().__init__(f'Inserção interrompida após enviar {count} caracteres. Confira o campo.')


class UnconfirmedInsertion(RuntimeError):
    def __init__(self, count):
        self.count = count
        super().__init__(
            f'Último bloco sem confirmação. {count} caracteres enviados antes dele. Confira o campo.'
        )
