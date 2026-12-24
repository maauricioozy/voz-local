"""Há chamada agora? Lê só a lista de sessões de microfone do Windows (quem está com ele aberto).

Nenhum áudio é aberto e nada sai do computador. Zoom, Meet no navegador e Teams aparecem
como uma sessão de captura ativa enquanto a chamada dura (mesmo com o microfone mudo na
chamada) e somem quando você sai dela. É isso que encerra a gravação sozinha e sugere gravar.
"""

from __future__ import annotations
import ctypes
import sys
import threading
import time
from ctypes import POINTER, c_int, c_void_p, c_wchar_p
from ctypes.wintypes import BOOL, DWORD

# Apps que contam como chamada. Discord e WhatsApp contam para saber que a chamada acabou,
# mas não geram sugestão de gravar (jogo e áudio rápido seriam incômodos).
CALL_APPS = {
    'zoom.exe': 'Zoom',
    'chrome.exe': 'Google Meet',
    'msedge.exe': 'Google Meet',
    'firefox.exe': 'Google Meet',
    'brave.exe': 'Google Meet',
    'opera.exe': 'Google Meet',
    'vivaldi.exe': 'Google Meet',
    'arc.exe': 'Google Meet',
    'comet.exe': 'Google Meet',
    'ms-teams.exe': 'Teams',
    'teams.exe': 'Teams',
    'slack.exe': 'Slack',
    'discord.exe': 'Discord',
    'whatsapp.exe': 'WhatsApp',
    'whatsapp.root.exe': 'WhatsApp',
}
SUGGEST_APPS = {
    'zoom.exe',
    'chrome.exe',
    'msedge.exe',
    'firefox.exe',
    'brave.exe',
    'opera.exe',
    'vivaldi.exe',
    'arc.exe',
    'comet.exe',
    'ms-teams.exe',
    'teams.exe',
}
E_CAPTURE, DEVICE_STATE_ACTIVE, SESSION_ACTIVE = 1, 1, 1


def platform_of(apps: dict[str, str]) -> str:
    """Nome para o campo Plataforma da aba Reuniões."""
    labels = set(apps.values())
    if 'Zoom' in labels:
        return 'Zoom'
    if 'Google Meet' in labels:
        return 'Google Meet'
    return 'Outra chamada'


def _interfaces():
    import comtypes
    from comtypes import COMMETHOD, GUID, HRESULT, IUnknown

    class IAudioSessionControl2(IUnknown):
        _iid_ = GUID('{BFB7FF88-7239-4FC9-8FA2-07C950BE9C6D}')
        _methods_ = [
            COMMETHOD([], HRESULT, 'GetState', (['out'], POINTER(c_int), 'state')),
            COMMETHOD([], HRESULT, 'GetDisplayName', (['out'], POINTER(c_wchar_p), 'name')),
            COMMETHOD(
                [], HRESULT, 'SetDisplayName', (['in'], c_wchar_p, 'name'), (['in'], c_void_p, 'context')
            ),
            COMMETHOD([], HRESULT, 'GetIconPath', (['out'], POINTER(c_wchar_p), 'path')),
            COMMETHOD([], HRESULT, 'SetIconPath', (['in'], c_wchar_p, 'path'), (['in'], c_void_p, 'context')),
            COMMETHOD([], HRESULT, 'GetGroupingParam', (['out'], POINTER(GUID), 'group')),
            COMMETHOD(
                [],
                HRESULT,
                'SetGroupingParam',
                (['in'], POINTER(GUID), 'group'),
                (['in'], c_void_p, 'context'),
            ),
            COMMETHOD([], HRESULT, 'RegisterAudioSessionNotification', (['in'], c_void_p, 'client')),
            COMMETHOD([], HRESULT, 'UnregisterAudioSessionNotification', (['in'], c_void_p, 'client')),
            COMMETHOD([], HRESULT, 'GetSessionIdentifier', (['out'], POINTER(c_wchar_p), 'ident')),
            COMMETHOD([], HRESULT, 'GetSessionInstanceIdentifier', (['out'], POINTER(c_wchar_p), 'ident')),
            COMMETHOD([], HRESULT, 'GetProcessId', (['out'], POINTER(DWORD), 'pid')),
            COMMETHOD([], HRESULT, 'IsSystemSoundsSession'),
            COMMETHOD([], HRESULT, 'SetDuckingPreference', (['in'], BOOL, 'opt_out')),
        ]

    class IAudioSessionEnumerator(IUnknown):
        _iid_ = GUID('{E2F5BB11-0570-40CA-ACDD-3AA01277DEE8}')
        _methods_ = [
            COMMETHOD([], HRESULT, 'GetCount', (['out'], POINTER(c_int), 'count')),
            COMMETHOD(
                [],
                HRESULT,
                'GetSession',
                (['in'], c_int, 'index'),
                (['out'], POINTER(POINTER(IUnknown)), 'session'),
            ),
        ]

    class IAudioSessionManager2(IUnknown):
        _iid_ = GUID('{77AA99A0-1BD6-484F-8BC7-2C654C9A9B6F}')
        _methods_ = [
            COMMETHOD(
                [],
                HRESULT,
                'GetAudioSessionControl',
                (['in'], c_void_p, 'group'),
                (['in'], DWORD, 'flags'),
                (['out'], POINTER(c_void_p), 'control'),
            ),
            COMMETHOD(
                [],
                HRESULT,
                'GetSimpleAudioVolume',
                (['in'], c_void_p, 'group'),
                (['in'], DWORD, 'flags'),
                (['out'], POINTER(c_void_p), 'volume'),
            ),
            COMMETHOD(
                [],
                HRESULT,
                'GetSessionEnumerator',
                (['out'], POINTER(POINTER(IAudioSessionEnumerator)), 'sessions'),
            ),
        ]

    return comtypes, IAudioSessionControl2, IAudioSessionManager2


def mic_sessions() -> list[dict]:
    """Sessões de microfone de todos os microfones ativos: pid, executável e se está gravando agora."""
    import psutil

    comtypes, Control2, Manager2 = _interfaces()
    from .loopback import _enumerator

    rows: list[dict] = []
    collection = _enumerator().EnumAudioEndpoints(E_CAPTURE, DEVICE_STATE_ACTIVE)
    for index in range(collection.GetCount()):
        device = collection.Item(index)
        # Activate devolve o ponteiro tipado como IAudioClient; o objeto é o gerenciador de sessões.
        unknown = device.Activate(ctypes.byref(Manager2._iid_), comtypes.CLSCTX_ALL, None)
        manager = unknown.QueryInterface(Manager2)
        sessions = manager.GetSessionEnumerator()
        for n in range(sessions.GetCount()):
            try:
                control = sessions.GetSession(n).QueryInterface(Control2)
                state, pid = control.GetState(), int(control.GetProcessId())
            except Exception:
                continue
            if not pid:
                continue
            try:
                exe = psutil.Process(pid).name().lower()
            except Exception:
                exe = ''
            rows.append({'pid': pid, 'exe': exe, 'active': state == SESSION_ACTIVE})
    return rows


def call_apps(rows: list[dict]) -> dict[str, str]:
    """Apps de chamada com o microfone aberto agora: executável -> nome."""
    return {r['exe']: CALL_APPS[r['exe']] for r in rows if r['active'] and r['exe'] in CALL_APPS}


class CallWatcher:
    """Consulta a cada 2 s numa thread própria. snapshot() é None quando o Windows não deixa ler."""

    def __init__(self, interval: float = 2.0, probe=None) -> None:
        self.interval = interval
        self.probe = probe or mic_sessions
        self._apps: dict[str, str] | None = None
        self.error = ''
        self._stop = threading.Event()
        self.thread: threading.Thread | None = None

    def start(self) -> None:
        if self.thread is not None or (sys.platform != 'win32' and self.probe is mic_sessions):
            return
        self.thread = threading.Thread(target=self._run, name='voz-local-chamada', daemon=True)
        self.thread.start()

    def _run(self) -> None:
        initialized = False
        try:
            import comtypes

            comtypes.CoInitializeEx(comtypes.COINIT_MULTITHREADED)
            initialized = True
        except Exception:
            pass
        failures = 0
        while not self._stop.is_set():
            try:
                self._apps = call_apps(self.probe())
                self.error = ''
                failures = 0
            except Exception as exc:
                failures += 1
                self.error = type(exc).__name__ + ': ' + str(exc)[:160]
                if failures >= 3:
                    self._apps = None
            self._stop.wait(self.interval)
        if initialized:
            try:
                import comtypes

                comtypes.CoUninitialize()
            except Exception:
                pass

    def snapshot(self) -> dict[str, str] | None:
        apps = self._apps
        return None if apps is None else dict(apps)

    def close(self) -> None:
        self._stop.set()


class EndWatch:
    """Decide se a reunião acabou. Puro: recebe o relógio, o som do computador e os apps de chamada.

    - chamada: um app de chamada estava com o microfone e largou há 20 s;
    - silêncio: nenhum app de chamada com o microfone agora e nenhum som dos participantes há 5 min
      (só depois de a reunião ter tido pelo menos 30 s de som no computador).
    Nos dois casos pergunta primeiro e só para quando a contagem de 60 s termina.
    """

    SOUND_RMS = 0.006  # cerca de -44 dBFS: voz pelo alto-falante passa disso com folga

    def __init__(
        self,
        started: float,
        call_gone: float = 20.0,
        quiet: float = 300.0,
        countdown: float = 60.0,
        snooze: float = 600.0,
    ) -> None:
        self.started = started
        self.call_gone = call_gone
        self.quiet = quiet
        self.countdown = countdown
        self.snooze = snooze
        self.last_sound = started
        self.seen_call = False
        self.last_call = 0.0
        self.quiet_from = started
        self.deadline = 0.0
        self.reason = ''
        self.apps: dict[str, str] = {}
        # Reunião presencial não tem som no computador: sem 30 s de som, a regra do silêncio não vale.
        self.sound_total = 0.0
        self.last_update = started

    @property
    def asking(self) -> bool:
        return bool(self.deadline)

    def seconds_left(self, now: float) -> int:
        return max(0, int(round(self.deadline - now))) if self.deadline else 0

    def update(self, now: float, system_rms: float, apps: dict[str, str] | None) -> str:
        """'' nada muda; 'ask' começar a perguntar; 'cancel' parar de perguntar; 'stop' encerrar."""
        step = min(1.0, max(0.0, now - self.last_update))
        self.last_update = now
        if system_rms > self.SOUND_RMS:
            self.last_sound = now
            self.sound_total += step
        if apps:
            self.seen_call = True
            self.last_call = now
            self.apps = dict(apps)
        if self.deadline:
            back = bool(apps) if self.reason == 'chamada' else (bool(apps) or now - self.last_sound < 2)
            if back:
                self.deadline = 0.0
                self.reason = ''
                return 'cancel'
            return 'stop' if now >= self.deadline else ''
        if apps:
            return ''
        if self.seen_call and now - self.last_call >= self.call_gone:
            self.reason = 'chamada'
        elif (
            self.sound_total >= 30
            and now - max(self.last_sound, self.quiet_from) >= self.quiet
            and now - self.started >= 60
        ):
            self.reason = 'silencio'
        else:
            return ''
        self.deadline = now + self.countdown
        return 'ask'

    def keep(self, now: float) -> None:
        """Continuar gravando: esquece a chamada que acabou e não pergunta por silêncio por 10 min."""
        self.deadline = 0.0
        self.reason = ''
        self.seen_call = False
        self.quiet_from = now + self.snooze - self.quiet


class StartWatch:
    """Sugere gravar quando Zoom, Meet ou Teams seguram o microfone por 20 s seguidos.
    'Agora não' cala a sugestão até aquele app largar o microfone."""

    def __init__(self, hold: float = 20.0) -> None:
        self.hold = hold
        self.since: dict[str, float] = {}
        self.muted: set[str] = set()
        self.offered: set[str] = set()

    def update(self, now: float, apps: dict[str, str] | None) -> dict[str, str]:
        current = {exe: label for exe, label in (apps or {}).items() if exe in SUGGEST_APPS}
        for exe in list(self.since):
            if exe not in current:
                self.since.pop(exe, None)
                self.muted.discard(exe)
                self.offered.discard(exe)
        for exe in current:
            self.since.setdefault(exe, now)
        ready = {
            exe: label
            for exe, label in current.items()
            if now - self.since[exe] >= self.hold and exe not in self.muted and exe not in self.offered
        }
        self.offered.update(ready)
        return ready

    def dismiss(self) -> None:
        self.muted.update(self.since)

    def taken(self) -> None:
        """Gravação começou: não sugerir de novo para os apps que já estão na chamada."""
        self.muted.update(self.since)


def describe(apps: dict[str, str]) -> str:
    labels = sorted(set(apps.values()))
    return ' e '.join(labels) if labels else 'chamada'


if __name__ == '__main__':
    started = time.perf_counter()
    for row in mic_sessions():
        print(row)
    print('chamada:', call_apps(mic_sessions()), f'{time.perf_counter() - started:.3f} s')
