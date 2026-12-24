"""Captura somente após ação explícita. Som do sistema só na transcrição de reuniões, também por ação explícita."""

from __future__ import annotations
import threading
import time
from pathlib import Path
import wave
import numpy as np


def devices() -> list[tuple[str, str, int | None]]:
    import sounddevice as sd

    result = [('', 'Microfone padrão do sistema', None)]
    for index, info in enumerate(sd.query_devices()):
        if int(info['max_input_channels']) > 0:
            host = sd.query_hostapis(info['hostapi'])['name']
            key = str(host) + '|' + info['name']
            result.append((key, info['name'] + ' (' + str(host) + ')', index))
    return result


def choose_device(key: str) -> int | None:
    if not key:
        return None
    matches = [i for k, _, i in devices() if k == key]
    if not matches:
        raise RuntimeError(
            'Microfone escolhido não está disponível. Selecione outro; não houve troca silenciosa.'
        )
    return matches[0]


def to_16k(audio: np.ndarray, rate: int) -> np.ndarray:
    data = np.asarray(audio, dtype=np.float32).reshape(-1)
    if not np.isfinite(data).all():
        raise ValueError('Áudio contém amostras inválidas.')
    if rate == 16000:
        return data
    from scipy.signal import resample_poly
    import math

    divisor = math.gcd(rate, 16000)
    return resample_poly(data, 16000 // divisor, rate // divisor).astype(np.float32)


def prepare_audio_processing() -> None:
    """Aquece a conversão na thread de preparação, antes de abrir o microfone."""
    to_16k(np.zeros(480, dtype=np.float32), 48000)


def write_wav(path: Path, audio: np.ndarray, rate: int = 16000) -> None:
    pcm = (np.clip(audio, -1, 1) * 32767).astype('<i2')
    with wave.open(str(path), 'wb') as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(rate)
        wav.writeframes(pcm.tobytes())


def read_wav(path: Path) -> np.ndarray:
    with wave.open(str(path), 'rb') as wav:
        if wav.getsampwidth() != 2:
            raise ValueError('Use WAV PCM de 16 bits. Nenhum arquivo é enviado para conversão.')
        rate, channels = wav.getframerate(), wav.getnchannels()
        if wav.getnframes() / rate > 1200:
            raise ValueError('Arquivo excede 20 minutos.')
        data = np.frombuffer(wav.readframes(wav.getnframes()), dtype='<i2').astype(np.float32) / 32768.0
        data = data.reshape(-1, channels).mean(axis=1)
        return to_16k(data, rate)


def boost_quiet(audio: np.ndarray) -> np.ndarray:
    """Voz baixa até -3 dBFS, depois da guarda de silêncio do motor.

    A captura original continua intacta. Voz normal não recebe ganho.
    """
    peak = float(np.max(np.abs(audio))) if len(audio) else 0.0
    if 0.0008 <= peak < 0.1:
        return (audio * (10 ** (-3 / 20) / peak)).astype(np.float32)
    return audio


class Capture:
    def __init__(self) -> None:
        self.stream = None
        self.publish_lock = threading.Lock()
        self.chunks: list[np.ndarray] = []
        self.rate = 16000
        self.samples = 0
        self.max_samples = 0
        self.level = 0.0
        self.overflow = False
        self.limit = threading.Event()
        self.running = False
        self.started_at = 0.0

    def start(self, key: str, seconds: int) -> None:
        import sounddevice as sd

        if self.stream is not None:
            raise RuntimeError('Já existe uma captura ativa.')
        index = choose_device(key)
        info = sd.query_devices(index, 'input')
        rate = int(round(info['default_samplerate']))
        if rate <= 0:
            raise RuntimeError('Taxa de amostragem inválida no microfone.')
        self.rate, self.max_samples = rate, int(seconds * rate)
        self.samples = 0
        self.chunks = []
        self.level = 0
        self.limit.clear()
        self.overflow = False
        self.running = True
        stream = None

        def callback(data, frames, timing, status):
            if not self.running or self.stream is not stream:
                return
            samples = data[:frames, 0].copy()
            with self.publish_lock:
                if not self.running or self.stream is not stream:
                    return
                if status:
                    self.overflow = True
                keep = min(len(samples), self.max_samples - self.samples)
                if keep > 0:
                    samples = samples[:keep]
                    self.chunks.append(samples)
                    self.samples += keep
                    self.level = float(np.sqrt(np.mean(samples * samples)))
                if self.samples >= self.max_samples:
                    self.limit.set()

        try:
            self.stream = stream = sd.InputStream(
                device=index, channels=1, samplerate=rate, dtype='float32', callback=callback, blocksize=0
            )
            self.stream.start()
            self.started_at = time.perf_counter()
        except Exception:
            self.abort()
            raise

    @property
    def seconds(self) -> float:
        return self.samples / self.rate if self.rate else 0.0

    def tail(self, seconds: float) -> tuple[np.ndarray, float]:
        """Últimos segundos para a prévia, lendo só os blocos do fim (sem copiar a gravação)."""
        need = int(seconds * self.rate)
        parts: list[np.ndarray] = []
        got = 0
        index = len(self.chunks) - 1
        while index >= 0 and got < need:
            block = self.chunks[index]
            parts.append(block)
            got += len(block)
            index -= 1
        if not parts:
            return np.zeros(0, dtype=np.float32), 0.0
        audio = np.concatenate(parts[::-1])[-need:]
        total = self.samples
        start = max(0.0, (total - len(audio)) / self.rate)
        return to_16k(audio, self.rate), start

    def stop(self) -> np.ndarray:
        with self.publish_lock:
            self.running = False
            stream, self.stream = self.stream, None
        if stream is not None:
            try:
                stream.stop()
            finally:
                stream.close()
        result = np.concatenate(self.chunks) if self.chunks else np.zeros(0, dtype=np.float32)
        self.chunks.clear()
        return to_16k(result, self.rate)

    def abort(self) -> None:
        with self.publish_lock:
            self.running = False
            stream, self.stream = self.stream, None
        if stream is not None:
            for release in (stream.abort, stream.close):
                try:
                    release()
                except Exception:
                    # O dispositivo removido pode recusar ambas as chamadas.
                    pass
        self.chunks.clear()
        self.samples = 0
        self.level = 0


class InjectedCapture:
    """WAV tocado em tempo real para testes e ensaios: sem microfone e sem rede."""

    def __init__(self, path: Path, clock=time.perf_counter) -> None:
        self.path = Path(path)
        self.clock = clock
        self.audio = np.zeros(0, dtype=np.float32)
        self.rate = 16000
        self.overflow = False
        self.limit = threading.Event()
        self.running = False
        self.started_at = 0.0

    def start(self, key: str = '', seconds: int = 300) -> None:
        self.audio = read_wav(self.path)
        self.max_samples = int(seconds * 16000)
        self.started_at = self.clock()
        self.running = True
        self.limit.clear()

    @property
    def samples(self) -> int:
        if not self.running:
            return 0
        return min(len(self.audio), int((self.clock() - self.started_at) * 16000))

    @property
    def seconds(self) -> float:
        return self.samples / 16000

    @property
    def level(self) -> float:
        end = self.samples
        block = self.audio[max(0, end - 800) : end]
        return float(np.sqrt(np.mean(block * block))) if len(block) else 0.0

    def tail(self, seconds: float) -> tuple[np.ndarray, float]:
        end = self.samples
        start = max(0, end - int(seconds * 16000))
        return self.audio[start:end].copy(), start / 16000

    def stop(self) -> np.ndarray:
        # Mantém o contrato anterior do --test-wav: o final usa o arquivo inteiro.
        self.running = False
        return read_wav(self.path)

    def abort(self) -> None:
        self.running = False
