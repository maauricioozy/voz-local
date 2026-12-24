"""Assinatura neural de voz (WeSpeaker ResNet34, VoxCeleb, ONNX), local e opcional.

O instalador baixa o modelo (licença CC-BY-4.0) e confere por SHA-256. Sem o arquivo, sem
onnxruntime ou com qualquer falha, devolve None e a separação de participantes segue pelo
método mais simples (MFCC). Roda no processador: um trecho de 7 s leva milissegundos e não
disputa a placa com o Whisper.
"""

from __future__ import annotations
import hashlib
import os
import threading
from pathlib import Path
import numpy as np
from . import modelos

ARQUIVO = modelos.VOZES.arquivos[0]
SHA256 = ARQUIVO.resumo
DIM = 256
RATE = 16000
MIN_SECONDS = 1.0
_lock = threading.Lock()
_session = None
_failed = False


def model_path() -> Path:
    override = os.environ.get('VOZ_LOCAL_SPEAKER_MODEL')
    if override:
        return Path(override)
    pasta = modelos.achar(modelos.VOZES) or modelos.pasta_dos_modelos() / modelos.VOZES.nome
    return Path(pasta) / ARQUIVO.nome


def _mel_bank(bins: int = 80, nfft: int = 512, low: float = 20.0, high: float = RATE / 2) -> np.ndarray:
    """Filtros mel no formato do Kaldi (triângulos na escala mel), como o WeSpeaker treinou."""
    mel = lambda f: 1127.0 * np.log(1.0 + f / 700.0)
    lo, hi = mel(low), mel(high)
    centers = lo + (hi - lo) / (bins + 1) * np.arange(bins + 2)
    freqs = mel(np.arange(nfft // 2) * RATE / nfft)
    bank = np.zeros((bins, nfft // 2 + 1), np.float32)
    for j in range(bins):
        left, center, right = centers[j], centers[j + 1], centers[j + 2]
        up = (freqs - left) / (center - left)
        down = (right - freqs) / (right - center)
        bank[j, : nfft // 2] = np.maximum(0.0, np.minimum(up, down))
    return bank


_BANK = _mel_bank()
_WINDOW = (0.5 - 0.5 * np.cos(2 * np.pi * np.arange(400) / 399)) ** 0.85  # janela "povey" do Kaldi


def fbank(audio: np.ndarray) -> np.ndarray:
    """80 bandas log-mel, 25 ms a cada 10 ms, sem dither, com média por coeficiente removida."""
    x = np.asarray(audio, np.float64) * 32768.0
    if len(x) < 400:
        return np.zeros((0, 80), np.float32)
    count = 1 + (len(x) - 400) // 160
    frames = x[np.arange(400)[None, :] + 160 * np.arange(count)[:, None]]
    frames = frames - frames.mean(1, keepdims=True)
    frames = np.concatenate([frames[:, :1] * (1 - 0.97), frames[:, 1:] - 0.97 * frames[:, :-1]], axis=1)
    power = np.abs(np.fft.rfft(frames * _WINDOW, 512)) ** 2
    feats = np.log(np.maximum(power @ _BANK.T, np.finfo(np.float32).eps))
    return (feats - feats.mean(0)).astype(np.float32)


def _load():
    global _session, _failed
    with _lock:
        if _session is not None or _failed:
            return _session
        try:
            path = model_path()
            if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != SHA256:
                _failed = True
                return None
            import onnxruntime as ort

            options = ort.SessionOptions()
            options.intra_op_num_threads = 2
            options.log_severity_level = 3
            _session = ort.InferenceSession(str(path), options, providers=['CPUExecutionProvider'])
        except Exception:
            _failed = True
            _session = None
        return _session


def available() -> bool:
    return _load() is not None


def embed(audio: np.ndarray) -> np.ndarray | None:
    """256 números de norma 1, ou None se o trecho for curto/mudo ou o modelo não estiver disponível."""
    x = np.asarray(audio, np.float32)
    if len(x) < int(MIN_SECONDS * RATE) or float(np.sqrt(np.mean(x * x))) < 0.003:
        return None
    session = _load()
    if session is None:
        return None
    try:
        feats = fbank(x)[None]
        out = session.run(None, {session.get_inputs()[0].name: feats})[0][0].astype(np.float64)
    except Exception:
        return None
    norm = float(np.linalg.norm(out))
    return (out / norm).astype(np.float32) if norm > 0 else None
