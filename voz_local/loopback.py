"""Som que sai do computador (WASAPI loopback), sem driver novo, rede ou dependência nova.

Usado só pela transcrição de reuniões, depois de a pessoa apertar Iniciar. Lê o mesmo
áudio que vai para os alto-falantes ou fone: funciona com Zoom, Meet no navegador,
Teams ou qualquer chamada, sem integração com a conta desses serviços.
"""

from __future__ import annotations
import ctypes
from ctypes import POINTER, byref, c_int, c_int64, c_ubyte, c_uint32, c_uint64, c_ushort, c_void_p, c_wchar_p
from ctypes.wintypes import DWORD, WORD
import numpy as np
import comtypes
from comtypes import COMMETHOD, GUID, HRESULT, IUnknown

CLSID_MMDeviceEnumerator = GUID('{BCDE0395-E52F-467C-8E3D-C4579291692E}')
E_RENDER, E_CONSOLE, E_COMMUNICATIONS, DEVICE_STATE_ACTIVE = 0, 0, 2, 1
AUDCLNT_STREAMFLAGS_LOOPBACK, AUDCLNT_BUFFERFLAGS_SILENT = 0x00020000, 0x2
AUDCLNT_BUFFERFLAGS_TIMESTAMP_ERROR = 0x4
FLOAT_SUBTYPE = '{00000003-0000-0010-8000-00AA00389B71}'


class WAVEFORMATEX(ctypes.Structure):
    _pack_ = 1
    _fields_ = [
        ('wFormatTag', WORD),
        ('nChannels', WORD),
        ('nSamplesPerSec', DWORD),
        ('nAvgBytesPerSec', DWORD),
        ('nBlockAlign', WORD),
        ('wBitsPerSample', WORD),
        ('cbSize', WORD),
    ]


class WAVEFORMATEXTENSIBLE(ctypes.Structure):
    _pack_ = 1
    _fields_ = [
        ('Format', WAVEFORMATEX),
        ('wValidBitsPerSample', WORD),
        ('dwChannelMask', DWORD),
        ('SubFormat', GUID),
    ]


class PROPERTYKEY(ctypes.Structure):
    _fields_ = [('fmtid', GUID), ('pid', DWORD)]


class PROPVARIANT(ctypes.Structure):
    _fields_ = [
        ('vt', c_ushort),
        ('r1', WORD),
        ('r2', WORD),
        ('r3', WORD),
        ('value', c_void_p),
        ('extra', c_void_p),
    ]


class IAudioCaptureClient(IUnknown):
    _iid_ = GUID('{C8ADBD64-E71E-48A0-A4DE-185C395CD317}')
    _methods_ = [
        COMMETHOD(
            [],
            HRESULT,
            'GetBuffer',
            (['out'], POINTER(POINTER(c_ubyte)), 'data'),
            (['out'], POINTER(c_uint32), 'frames'),
            (['out'], POINTER(DWORD), 'flags'),
            (['out'], POINTER(c_uint64), 'position'),
            (['out'], POINTER(c_uint64), 'qpc'),
        ),
        COMMETHOD([], HRESULT, 'ReleaseBuffer', (['in'], c_uint32, 'frames')),
        COMMETHOD([], HRESULT, 'GetNextPacketSize', (['out'], POINTER(c_uint32), 'frames')),
    ]


class IAudioClient(IUnknown):
    _iid_ = GUID('{1CB9AD4C-DBFA-4C32-B178-C2F568A703B2}')
    _methods_ = [
        COMMETHOD(
            [],
            HRESULT,
            'Initialize',
            (['in'], c_int, 'mode'),
            (['in'], DWORD, 'flags'),
            (['in'], c_int64, 'duration'),
            (['in'], c_int64, 'period'),
            (['in'], POINTER(WAVEFORMATEX), 'format'),
            (['in'], POINTER(GUID), 'session'),
        ),
        COMMETHOD([], HRESULT, 'GetBufferSize', (['out'], POINTER(c_uint32), 'frames')),
        COMMETHOD([], HRESULT, 'GetStreamLatency', (['out'], POINTER(c_int64), 'latency')),
        COMMETHOD([], HRESULT, 'GetCurrentPadding', (['out'], POINTER(c_uint32), 'frames')),
        COMMETHOD(
            [],
            HRESULT,
            'IsFormatSupported',
            (['in'], c_int, 'mode'),
            (['in'], POINTER(WAVEFORMATEX), 'format'),
            (['out'], POINTER(POINTER(WAVEFORMATEX)), 'closest'),
        ),
        COMMETHOD([], HRESULT, 'GetMixFormat', (['out'], POINTER(POINTER(WAVEFORMATEX)), 'format')),
        COMMETHOD(
            [],
            HRESULT,
            'GetDevicePeriod',
            (['out'], POINTER(c_int64), 'default'),
            (['out'], POINTER(c_int64), 'minimum'),
        ),
        COMMETHOD([], HRESULT, 'Start'),
        COMMETHOD([], HRESULT, 'Stop'),
        COMMETHOD([], HRESULT, 'Reset'),
        COMMETHOD([], HRESULT, 'SetEventHandle', (['in'], c_void_p, 'handle')),
        COMMETHOD(
            [],
            HRESULT,
            'GetService',
            (['in'], POINTER(GUID), 'iid'),
            (['out'], POINTER(POINTER(IAudioCaptureClient)), 'service'),
        ),
    ]


class IPropertyStore(IUnknown):
    _iid_ = GUID('{886D8EEB-8CF2-4446-8D02-CDBA1DBDCF99}')
    _methods_ = [
        COMMETHOD([], HRESULT, 'GetCount', (['out'], POINTER(DWORD), 'count')),
        COMMETHOD([], HRESULT, 'GetAt', (['in'], DWORD, 'index'), (['out'], POINTER(PROPERTYKEY), 'key')),
        COMMETHOD(
            [],
            HRESULT,
            'GetValue',
            (['in'], POINTER(PROPERTYKEY), 'key'),
            (['out'], POINTER(PROPVARIANT), 'value'),
        ),
    ]


class IMMDevice(IUnknown):
    _iid_ = GUID('{D666063F-1587-4E43-81F1-B948E807363F}')
    _methods_ = [
        COMMETHOD(
            [],
            HRESULT,
            'Activate',
            (['in'], POINTER(GUID), 'iid'),
            (['in'], DWORD, 'context'),
            (['in'], c_void_p, 'params'),
            (['out'], POINTER(POINTER(IAudioClient)), 'interface'),
        ),
        COMMETHOD(
            [],
            HRESULT,
            'OpenPropertyStore',
            (['in'], DWORD, 'access'),
            (['out'], POINTER(POINTER(IPropertyStore)), 'store'),
        ),
        COMMETHOD([], HRESULT, 'GetId', (['out'], POINTER(c_wchar_p), 'id')),
        COMMETHOD([], HRESULT, 'GetState', (['out'], POINTER(DWORD), 'state')),
    ]


class IMMDeviceCollection(IUnknown):
    _iid_ = GUID('{0BD7A1BE-7A1A-44DB-8397-CC5392387B5E}')
    _methods_ = [
        COMMETHOD([], HRESULT, 'GetCount', (['out'], POINTER(c_uint32), 'count')),
        COMMETHOD(
            [], HRESULT, 'Item', (['in'], c_uint32, 'index'), (['out'], POINTER(POINTER(IMMDevice)), 'device')
        ),
    ]


class IMMDeviceEnumerator(IUnknown):
    _iid_ = GUID('{A95664D2-9614-4F35-A746-DE8DB63617E6}')
    _methods_ = [
        COMMETHOD(
            [],
            HRESULT,
            'EnumAudioEndpoints',
            (['in'], c_int, 'flow'),
            (['in'], DWORD, 'mask'),
            (['out'], POINTER(POINTER(IMMDeviceCollection)), 'devices'),
        ),
        COMMETHOD(
            [],
            HRESULT,
            'GetDefaultAudioEndpoint',
            (['in'], c_int, 'flow'),
            (['in'], c_int, 'role'),
            (['out'], POINTER(POINTER(IMMDevice)), 'device'),
        ),
        COMMETHOD(
            [],
            HRESULT,
            'GetDevice',
            (['in'], c_wchar_p, 'id'),
            (['out'], POINTER(POINTER(IMMDevice)), 'device'),
        ),
    ]


_FRIENDLY = PROPERTYKEY(GUID('{A45C254E-DF1C-4EFD-8020-67D146A850E0}'), 14)


def _enumerator():
    return comtypes.CoCreateInstance(CLSID_MMDeviceEnumerator, IMMDeviceEnumerator, comtypes.CLSCTX_ALL)


def _name(device) -> str:
    try:
        store = device.OpenPropertyStore(0)
        value = store.GetValue(byref(_FRIENDLY))
        text = ctypes.wstring_at(value.value) if value.vt == 31 and value.value else ''
        ctypes.windll.ole32.PropVariantClear(byref(value))
        return text
    except Exception:
        return ''


def list_outputs() -> list[tuple[str, str]]:
    """Saídas ativas (id, nome). Lista vazia se o Windows recusar; nada é aberto."""
    try:
        comtypes.CoInitialize()
    except OSError:
        pass
    rows: list[tuple[str, str]] = []
    try:
        collection = _enumerator().EnumAudioEndpoints(E_RENDER, DEVICE_STATE_ACTIVE)
        for index in range(collection.GetCount()):
            device = collection.Item(index)
            rows.append((device.GetId(), _name(device) or 'Saída sem nome'))
    except Exception:
        return []
    return rows


class LoopbackCapture:
    """Captura compartilhada do mix de uma saída. Silêncio do Windows vira zeros."""

    def __init__(self, device_id: str = '') -> None:
        enumerator = _enumerator()
        self.device = (
            enumerator.GetDevice(device_id)
            if device_id
            else enumerator.GetDefaultAudioEndpoint(E_RENDER, E_CONSOLE)
        )
        self.name = _name(self.device)
        self.client = self.device.Activate(byref(IAudioClient._iid_), comtypes.CLSCTX_ALL, None)
        fmt = self.client.GetMixFormat()
        info = fmt.contents
        self.rate = int(info.nSamplesPerSec)
        self.channels = int(info.nChannels)
        self.block = int(info.nBlockAlign)
        bits = int(info.wBitsPerSample)
        is_float = info.wFormatTag == 3
        if info.wFormatTag == 0xFFFE:
            ext = ctypes.cast(fmt, POINTER(WAVEFORMATEXTENSIBLE)).contents
            is_float = str(ext.SubFormat).upper() == FLOAT_SUBTYPE
        self.dtype = np.float32 if is_float and bits == 32 else {16: np.int16, 32: np.int32}.get(bits)
        if self.dtype is None:
            ctypes.windll.ole32.CoTaskMemFree(fmt)
            raise RuntimeError(f'Formato de saída não suportado ({bits} bits).')
        self.scale = 1.0 if self.dtype == np.float32 else float(2 ** (bits - 1))
        try:
            self.client.Initialize(0, AUDCLNT_STREAMFLAGS_LOOPBACK, 10_000_000, 0, fmt, None)
        finally:
            ctypes.windll.ole32.CoTaskMemFree(fmt)
        self.capture = self.client.GetService(byref(IAudioCaptureClient._iid_))
        self.started = False

    def start(self) -> None:
        self.client.Start()
        self.started = True

    def read_packets(self) -> list[tuple[float | None, np.ndarray]]:
        """Primeiro frame de cada pacote no relógio QPC do Windows, em segundos."""
        parts = []
        frames = self.capture.GetNextPacketSize()
        while frames:
            data, count, flags, _, qpc = self.capture.GetBuffer()
            try:
                if count:
                    if flags & AUDCLNT_BUFFERFLAGS_SILENT:
                        mono = np.zeros(count, np.float32)
                    else:
                        raw = ctypes.string_at(ctypes.cast(data, c_void_p), count * self.block)
                        block = np.frombuffer(raw, dtype=self.dtype).astype(np.float32) / self.scale
                        mono = block.reshape(-1, self.channels).mean(axis=1)
                    at = None if flags & AUDCLNT_BUFFERFLAGS_TIMESTAMP_ERROR or not qpc else qpc / 10_000_000
                    parts.append((at, mono))
            finally:
                self.capture.ReleaseBuffer(count)
            frames = self.capture.GetNextPacketSize()
        return parts

    def read(self) -> np.ndarray:
        """Tudo o que chegou desde a última leitura, em mono float32."""
        parts = [block for _, block in self.read_packets()]
        return np.concatenate(parts) if parts else np.zeros(0, np.float32)

    def close(self) -> None:
        if self.started:
            try:
                self.client.Stop()
            except Exception:
                pass
            self.started = False
