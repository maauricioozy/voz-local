"""Abaixa o som do computador durante o ditado e devolve o volume de antes quando a gravação acaba.

Assim, vídeo ou música tocando não atrapalha o reconhecimento. O app não deixa a saída muda: só
abaixa o volume da saída padrão do Windows (o mesmo do ícone de volume) para DUCK_FACTOR do nível
que estava, e devolve exatamente o nível anterior no fim. Saída já muda ou já baixinha não é tocada.

Se o app cair com o som abaixado, o arquivo de marca guarda o volume original de cada saída e a
próxima abertura devolve. Marca antiga (formato de mudo, lista em 'muted') ainda é desfeita.
"""

from __future__ import annotations
import json
from pathlib import Path
import queue
import sys
import threading
import time

E_RENDER = 0
ROLES = (0, 1, 2)  # console, multimídia e comunicação: costumam ser a mesma saída.
DUCK_FACTOR = 0.2  # volume durante o ditado = 20% do nível que estava.
TOLERANCE = 0.02  # diferença de nível que conta como "mesmo volume".


class WindowsOutputs:
    """Saídas de som padrão do Windows pelo IAudioEndpointVolume. Só chamar na thread do SystemMute."""

    def __init__(self) -> None:
        import ctypes
        from ctypes import POINTER, c_float, c_uint32, c_void_p
        from ctypes.wintypes import BOOL
        import comtypes
        from comtypes import COMMETHOD, GUID, HRESULT, IUnknown
        from .loopback import _enumerator

        class IAudioEndpointVolume(IUnknown):
            _iid_ = GUID('{5CDF2C82-841E-4546-9722-0CF74078229A}')
            # A ordem segue a vtable da interface até GetMute; os métodos seguintes não são usados.
            _methods_ = [
                COMMETHOD([], HRESULT, 'RegisterControlChangeNotify', (['in'], c_void_p, 'notify')),
                COMMETHOD([], HRESULT, 'UnregisterControlChangeNotify', (['in'], c_void_p, 'notify')),
                COMMETHOD([], HRESULT, 'GetChannelCount', (['out'], POINTER(c_uint32), 'count')),
                COMMETHOD(
                    [],
                    HRESULT,
                    'SetMasterVolumeLevel',
                    (['in'], c_float, 'level'),
                    (['in'], POINTER(GUID), 'context'),
                ),
                COMMETHOD(
                    [],
                    HRESULT,
                    'SetMasterVolumeLevelScalar',
                    (['in'], c_float, 'level'),
                    (['in'], POINTER(GUID), 'context'),
                ),
                COMMETHOD([], HRESULT, 'GetMasterVolumeLevel', (['out'], POINTER(c_float), 'level')),
                COMMETHOD([], HRESULT, 'GetMasterVolumeLevelScalar', (['out'], POINTER(c_float), 'level')),
                COMMETHOD(
                    [],
                    HRESULT,
                    'SetChannelVolumeLevel',
                    (['in'], c_uint32, 'channel'),
                    (['in'], c_float, 'level'),
                    (['in'], POINTER(GUID), 'context'),
                ),
                COMMETHOD(
                    [],
                    HRESULT,
                    'SetChannelVolumeLevelScalar',
                    (['in'], c_uint32, 'channel'),
                    (['in'], c_float, 'level'),
                    (['in'], POINTER(GUID), 'context'),
                ),
                COMMETHOD(
                    [],
                    HRESULT,
                    'GetChannelVolumeLevel',
                    (['in'], c_uint32, 'channel'),
                    (['out'], POINTER(c_float), 'level'),
                ),
                COMMETHOD(
                    [],
                    HRESULT,
                    'GetChannelVolumeLevelScalar',
                    (['in'], c_uint32, 'channel'),
                    (['out'], POINTER(c_float), 'level'),
                ),
                COMMETHOD([], HRESULT, 'SetMute', (['in'], BOOL, 'mute'), (['in'], POINTER(GUID), 'context')),
                COMMETHOD([], HRESULT, 'GetMute', (['out'], POINTER(BOOL), 'mute')),
            ]

        self._ctypes, self._comtypes, self._iface, self._enumerator = (
            ctypes,
            comtypes,
            IAudioEndpointVolume,
            _enumerator,
        )

    def _volume(self, device_id: str):
        device = self._enumerator().GetDevice(device_id)
        unknown = device.Activate(self._ctypes.byref(self._iface._iid_), self._comtypes.CLSCTX_ALL, None)
        return unknown.QueryInterface(self._iface)

    def defaults(self) -> list[str]:
        found: list[str] = []
        enumerator = self._enumerator()
        for role in ROLES:
            try:
                device_id = enumerator.GetDefaultAudioEndpoint(E_RENDER, role).GetId()
            except Exception:
                continue
            if device_id and device_id not in found:
                found.append(device_id)
        return found

    def is_muted(self, device_id: str) -> bool:
        return bool(self._volume(device_id).GetMute())

    def set_muted(self, device_id: str, muted: bool) -> None:
        self._volume(device_id).SetMute(bool(muted), None)

    def get_level(self, device_id: str) -> float:
        return float(self._volume(device_id).GetMasterVolumeLevelScalar())

    def set_level(self, device_id: str, level: float) -> None:
        self._volume(device_id).SetMasterVolumeLevelScalar(max(0.0, min(1.0, float(level))), None)


class SystemMute:
    """Fila própria: abaixar e devolver o som nunca travam a interface e sempre acontecem na ordem pedida.

    Apesar do nome, não deixa mudo: só abaixa o volume.
    """

    def __init__(
        self,
        marker: Path,
        outputs_factory=None,
        verify_delays=(0.5, 2.0),
        retry_delays=(0.15, 0.4),
        factor: float = DUCK_FACTOR,
    ) -> None:
        self.marker = Path(marker)
        self.factory = outputs_factory or (WindowsOutputs if sys.platform == 'win32' else None)
        self.factor = factor
        self.ducked: dict[str, float] = {}  # saída -> volume original, durante o ditado
        self.leftover: dict[str, float] = {}  # saída que não voltou (desconectada) -> volume original
        self.old_muted: list[str] = []  # marca antiga do tempo do mudo, a desfazer
        self.error = ''
        # Reconferência depois da volta: driver ou app de áudio (G HUB, Armoury,
        # NVIDIA Broadcast) pode reaplicar o estado de durante o ditado logo depois da volta.
        self.verify_delays = verify_delays
        self.retry_delays = retry_delays
        self.generation = 0
        self.timers: list[threading.Timer] = []
        self.log_path = self.marker.with_suffix('.log')
        self.jobs: queue.Queue = queue.Queue()
        self.thread: threading.Thread | None = None
        self.outputs = None

    @property
    def available(self) -> bool:
        return self.factory is not None

    def start(self) -> None:
        if self.thread is not None or not self.available:
            return
        self.thread = threading.Thread(target=self._run, name='voz-local-mudo', daemon=True)
        self.thread.start()
        # Som que ficou baixo (ou mudo, versão antiga) por uma queda anterior volta logo na abertura.
        self.jobs.put('recover')

    def mute(self) -> None:
        if self.thread is not None:
            self.jobs.put('mute')

    def restore(self) -> None:
        if self.thread is not None:
            self.jobs.put('restore')

    def wait(self, timeout: float = 3.0) -> bool:
        """Espera a fila esvaziar (testes e saída do app)."""
        if self.thread is None:
            return True
        done = threading.Event()
        self.jobs.put(done)
        return done.wait(timeout)

    def close(self, timeout: float = 3.0) -> None:
        if self.thread is None:
            return
        for timer in self.timers:
            timer.cancel()
        self.timers = []
        self.jobs.put('restore')
        self.jobs.put(None)
        self.thread.join(timeout)
        self.thread = None

    def _run(self) -> None:
        initialized = False
        if sys.platform == 'win32' and self.factory is WindowsOutputs:
            try:
                import comtypes

                comtypes.CoInitializeEx(comtypes.COINIT_MULTITHREADED)
                initialized = True
            except Exception:
                pass
        try:
            while True:
                job = self.jobs.get()
                if job is None:
                    break
                if isinstance(job, threading.Event):
                    job.set()
                    continue
                name, args = (job[0], job[1:]) if isinstance(job, tuple) else (job, ())
                try:
                    if self.outputs is None:
                        self.outputs = self.factory()
                    getattr(self, '_' + name)(*args)
                    self.error = ''
                except Exception as exc:
                    self.error = type(exc).__name__ + ': ' + str(exc)[:160]
                    self._log(name + ' falhou: ' + self.error)
                    # Objeto COM velho (saída trocada ou driver reiniciado): recria na próxima tarefa.
                    self.outputs = None
        finally:
            self.outputs = None
            if initialized:
                try:
                    import comtypes

                    comtypes.CoUninitialize()
                except Exception:
                    pass

    def _pending(self) -> dict[str, float]:
        return {**self.leftover, **self.ducked}

    def _write_marker(self) -> None:
        pending = self._pending()
        if pending or self.old_muted:
            from .core import atomic_json

            data: dict = {'ducked': pending}
            if self.old_muted:
                data['muted'] = self.old_muted
            atomic_json(self.marker, data)
        else:
            self.marker.unlink(missing_ok=True)

    def _mute(self) -> None:
        if self.ducked:
            return
        targets: dict[str, float] = {}
        for device_id in self.outputs.defaults():
            # Saída que não voltou de um ditado anterior: o volume de verdade é o guardado.
            if device_id in self.leftover or self.outputs.is_muted(device_id):
                continue
            level = self.outputs.get_level(device_id)
            if level - level * self.factor > TOLERANCE:
                targets[device_id] = level
        if not targets:
            return
        # A marca vem antes de abaixar: se o app cair no meio, a próxima abertura devolve o volume.
        self.generation += 1
        self.ducked = targets
        self._write_marker()
        for device_id, level in targets.items():
            self.outputs.set_level(device_id, level * self.factor)
        self._log('volume abaixado em ' + str(len(targets)) + ' saída(s)')

    def _put_back(self, device_id: str, level: float) -> bool | None:
        """Devolve o volume de uma saída, com novas tentativas para falha passageira do driver."""
        for attempt, pause in enumerate((0.0,) + tuple(self.retry_delays)):
            if pause:
                time.sleep(pause)
            try:
                if self.outputs is None:
                    self.outputs = self.factory()
                current = self.outputs.get_level(device_id)
                if abs(current - level) <= TOLERANCE:
                    return True
                if abs(current - level * self.factor) > TOLERANCE:
                    # O controle de volume mudou desde que o ditado o abaixou.
                    return None
                self.outputs.set_level(device_id, level)
                if abs(self.outputs.get_level(device_id) - level) <= TOLERANCE:
                    return True
            except Exception as exc:
                self._log(
                    'volta falhou (tentativa '
                    + str(attempt + 1)
                    + '): '
                    + type(exc).__name__
                    + ': '
                    + str(exc)[:120]
                )
                self.outputs = None
        return False

    def _unmute_old(self, device_id: str) -> bool:
        try:
            if self.outputs is None:
                self.outputs = self.factory()
            if self.outputs.is_muted(device_id):
                self.outputs.set_muted(device_id, False)
            return not self.outputs.is_muted(device_id)
        except Exception as exc:
            self._log('volta do mudo antigo falhou: ' + type(exc).__name__ + ': ' + str(exc)[:120])
            self.outputs = None
            return False

    def _restore(self) -> None:
        pending = self._pending()
        results = {d: self._put_back(d, lvl) for d, lvl in pending.items()}
        failed = {d: lvl for d, lvl in pending.items() if results[d] is False}
        if self.old_muted:
            self.old_muted = [d for d in self.old_muted if not self._unmute_old(d)]
        # Saída desconectada no meio do ditado não volta agora: fica na marca e é tentada de novo
        # a cada fim de ditado e na próxima abertura, sem impedir de abaixar as outras saídas.
        self.ducked = {}
        self.leftover = failed
        self._write_marker()
        if pending:
            restored = {d: lvl for d, lvl in pending.items() if results[d] is True}
            self._log(
                f'volume devolvido em {len(restored)} de {len(pending)} saída(s), alterações manuais preservadas: {sum(r is None for r in results.values())}'
            )
            for delay in self.verify_delays:
                timer = threading.Timer(delay, self.jobs.put, args=(('verify', self.generation, restored),))
                timer.daemon = True
                self.timers = [t for t in self.timers if t.is_alive()] + [timer]
                timer.start()
        if failed:
            raise RuntimeError('Não consegui devolver o volume de ' + str(len(failed)) + ' saída(s).')

    def _verify(self, generation: int, levels: dict[str, float]) -> None:
        # Novo ditado começou depois da volta: o volume baixo atual é deste app e não se desfaz aqui.
        if generation != self.generation or self.ducked:
            return
        for device_id, level in levels.items():
            # Só corrige se a saída voltou ao nível de durante o ditado; se a pessoa mexeu no
            # volume depois, a escolha dela fica.
            if abs(self.outputs.get_level(device_id) - level * self.factor) <= TOLERANCE:
                self._log('saída voltou ao volume baixo depois da volta; volume devolvido de novo')
                if self._put_back(device_id, level) is False:
                    self.leftover = {**self.leftover, device_id: level}
                    self._write_marker()

    def _log(self, text: str) -> None:
        """Registro curto para diagnóstico; nunca derruba o ditado."""
        try:
            self.log_path.parent.mkdir(parents=True, exist_ok=True)
            if self.log_path.exists() and self.log_path.stat().st_size > 64_000:
                lines = self.log_path.read_text(encoding='utf-8', errors='replace').splitlines()[-200:]
                self.log_path.write_text('\n'.join(lines) + '\n', encoding='utf-8')
            with self.log_path.open('a', encoding='utf-8') as handle:
                handle.write(time.strftime('%Y-%m-%d %H:%M:%S') + ' ' + text + '\n')
        except Exception:
            pass

    def _recover(self) -> None:
        try:
            saved = json.loads(self.marker.read_text(encoding='utf-8'))
        except FileNotFoundError:
            return
        except Exception:
            saved = {}
        if not isinstance(saved, dict):
            saved = {}
        ducked, muted = saved.get('ducked', {}), saved.get('muted', [])
        self.leftover = (
            {
                d: float(v)
                for d, v in ducked.items()
                if isinstance(d, str) and isinstance(v, (int, float)) and 0 <= v <= 1
            }
            if isinstance(ducked, dict)
            else {}
        )
        self.old_muted = [d for d in muted if isinstance(d, str)] if isinstance(muted, list) else []
        self._restore()
