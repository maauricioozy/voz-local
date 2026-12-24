"""Quem falou na reunião: assinatura de voz local e agrupamento.

A assinatura junta timbre (MFCC: média, variação e dinâmica) com a altura da voz (F0)
de cada trecho. O agrupamento é espectral sobre semelhança de cosseno; o número de
pessoas é o que a pessoa informou ou, sem isso, vem da maior folga entre autovalores. O canal do
microfone já separa "Você"; isto só divide o som do computador entre os participantes.
É uma estimativa: vozes muito parecidas, falas curtas e gente falando junta podem trocar
de rótulo. Por isso o app permite renomear e corrigir depois.
Com o modelo WeSpeaker presente (voice_model.py), o agrupamento usa a assinatura neural de
256 números; as vozes conhecidas seguem na assinatura de timbre, para a qual os limites abaixo
foram calibrados.
"""

from __future__ import annotations
import datetime as dt
from pathlib import Path
import numpy as np
from scipy.cluster.vq import kmeans2
from scipy.fft import dct

RATE = 16000
MIN_SECONDS = 1.0
NEURAL_DIM = 256
LETTERS = 'ABCDEFGHIJ'


def _mel_bank(n: int = 40, nfft: int = 512, lo: float = 60, hi: float = 7600) -> np.ndarray:
    mel = lambda f: 2595 * np.log10(1 + f / 700)
    inv = lambda m: 700 * (10 ** (m / 2595) - 1)
    points = inv(np.linspace(mel(lo), mel(hi), n + 2))
    bins = np.floor((nfft + 1) * points / RATE).astype(int)
    bank = np.zeros((n, nfft // 2 + 1), np.float32)
    for j in range(n):
        a, b, c = bins[j], bins[j + 1], bins[j + 2]
        bank[j, a:b] = (np.arange(a, b) - a) / max(1, b - a)
        bank[j, b:c] = (c - np.arange(b, c)) / max(1, c - b)
    return bank


_BANK = _mel_bank()
_HAMMING = np.hamming(400).astype(np.float32)


def _frames(x: np.ndarray, size: int, hop: int) -> np.ndarray:
    count = 1 + max(0, (len(x) - size) // hop)
    index = np.arange(size)[None, :] + hop * np.arange(count)[:, None]
    return x[index]


def _pitch(x: np.ndarray) -> tuple[float, float]:
    values = []
    for frame in _frames(x, 640, 320):
        frame = frame - frame.mean()
        if np.sqrt(np.mean(frame * frame)) < 0.008:
            continue
        ac = np.correlate(frame, frame, 'full')[len(frame) - 1 :]
        lo, hi = RATE // 400, RATE // 65
        k = lo + int(np.argmax(ac[lo:hi]))
        if ac[k] > 0.3 * ac[0]:
            values.append(RATE / k)
    if len(values) < 3:
        return float('nan'), float('nan')
    logs = np.log(values)
    q75, q25 = np.percentile(logs, [75, 25])
    return float(np.median(logs)), float(q75 - q25)


def embed(audio: np.ndarray) -> np.ndarray:
    """Assinatura de um trecho (16 kHz). 62 números; NaN quando o trecho é curto ou mudo."""
    x = np.asarray(audio, np.float32)
    if len(x) < int(MIN_SECONDS * RATE) or float(np.sqrt(np.mean(x * x))) < 0.003:
        return np.full(62, np.nan, np.float32)
    x = x / (np.max(np.abs(x)) + 1e-6)
    spec = np.abs(np.fft.rfft(_frames(x, 400, 160) * _HAMMING, 512)) ** 2
    energy = spec.sum(1)
    voiced = energy > np.percentile(energy, 35)
    if not voiced.any():
        return np.full(62, np.nan, np.float32)
    mel = np.log(spec[voiced] @ _BANK.T + 1e-9)
    cep = dct(mel, type=2, axis=1, norm='ortho')[:, 1:21]
    delta = np.diff(cep, axis=0) if len(cep) > 1 else np.zeros((1, 20))
    f0, spread = _pitch(x)
    return np.r_[cep.mean(0), cep.std(0), delta.std(0), f0, spread].astype(np.float32)


def _prepare(X: np.ndarray) -> np.ndarray:
    X = np.array(X, np.float64)
    for col in range(X.shape[1]):
        bad = np.isnan(X[:, col])
        if bad.all():
            X[:, col] = 0
        elif bad.any():
            X[bad, col] = np.nanmedian(X[:, col])
    X = (X - X.mean(0)) / (X.std(0) + 1e-6)
    X[:, -2:] *= 3.0  # altura da voz pesa mais que cada coeficiente de timbre
    return X


def cluster(X: np.ndarray, k: int | None = None, max_k: int = 8) -> list[int]:
    """Rótulos 0..k-1 por ordem de primeira aparição. k=None estima pela folga dos autovalores."""
    n = len(X)
    if n == 0:
        return []
    if k == 1 or n < 3:
        return [0] * n
    # Assinatura neural já sai comparável por cosseno; a antiga precisa padronizar e pesar o F0.
    neural = X.shape[1] == NEURAL_DIM
    Z = np.array(X, np.float64) if neural else _prepare(X)
    Zn = Z / (np.linalg.norm(Z, axis=1, keepdims=True) + 1e-9)
    S = np.clip(Zn @ Zn.T, 0, 1)
    np.fill_diagonal(S, 0)
    # Grafo dos vizinhos mais parecidos de cada trecho (pelo menos 2, mesmo em reunião curta).
    m = max(2, min(12, n // 5))
    A = np.zeros_like(S)
    nearest = np.argsort(-S, axis=1)[:, :m]
    rows = np.arange(n)[:, None]
    A[rows, nearest] = S[rows, nearest]
    A = np.maximum(A, A.T)
    np.fill_diagonal(A, 1)
    d = A.sum(1)
    L = np.eye(n) - A / np.sqrt(np.outer(d, d))
    values, vectors = np.linalg.eigh(L)
    if k is None:
        # Pelo menos 3 trechos por pessoa em média: reunião curta não vira 7 "participantes".
        top = max(2, min(max_k, n - 1, n // 3))
        gaps = np.diff(values[: top + 1])
        k = int(np.argmax(gaps)) + 1
        if values[1] > 0.35:
            k = 1  # todos parecidos demais para separar com segurança
    k = max(1, min(k, n))
    if k == 1:
        return [0] * n
    E = vectors[:, :k]
    E = E / (np.linalg.norm(E, axis=1, keepdims=True) + 1e-9)
    best = None
    for seed in range(12):
        centers, labels = kmeans2(E, k, seed=seed, minit='++')
        inertia = float(((E - centers[labels]) ** 2).sum())
        if best is None or inertia < best[0]:
            best = (inertia, labels)
    order: dict[int, int] = {}
    for label in best[1]:
        order.setdefault(int(label), len(order))
    return [order[int(label)] for label in best[1]]


def assign(pieces: list[dict], participants: int | None = None, profiles: dict | None = None) -> list[dict]:
    """Rotula os trechos do canal Participantes. Curtos herdam o vizinho mais próximo.
    Com vozes conhecidas, cada grupo parecido o bastante com uma delas recebe o nome dela."""
    _assign_letters(pieces, participants)
    if profiles:
        _name_known(pieces, profiles)
    return pieces


def _assign_letters(pieces: list[dict], participants: int | None) -> list[dict]:
    others = [p for p in pieces if p['speaker'] == 'sistema']
    if participants == 1:
        for p in others:
            p['person'] = 'Participante'
        return pieces
    usable = [
        p
        for p in others
        if p.get('embedding') is not None
        and not np.isnan(np.asarray(p['embedding'], float)).all()
        and p['end'] - p['start'] >= MIN_SECONDS
    ]
    # Assinatura neural quando quase todos os trechos a têm (os poucos sem ela herdam o vizinho no tempo);
    # reunião antiga ou sem o modelo usa a antiga.
    neural = [p for p in usable if p.get('neural') is not None]
    key = 'neural' if usable and len(neural) >= 0.8 * len(usable) else 'embedding'
    if key == 'neural':
        usable = neural
    labels = cluster(np.array([p[key] for p in usable], np.float32), participants) if usable else []
    for p, label in zip(usable, labels):
        p['person'] = 'Participante ' + LETTERS[min(label, len(LETTERS) - 1)]
    if len(set(labels)) <= 1 and participants is None:
        for p in others:
            p['person'] = 'Participante' if not labels else 'Participante A'
    for p in others:
        if 'person' in p:
            continue
        # Fala curta ("isso", "concordo"): mesmo rótulo do trecho rotulado mais próximo no tempo.
        gap = lambda q: (max(0.0, q['start'] - p['end'], p['start'] - q['end']), q['start'] > p['start'])
        near = min((q for q in others if 'person' in q), key=gap, default=None)
        p['person'] = near['person'] if near else 'Participante'
    if all(p['person'] == 'Participante A' for p in others):
        for p in others:
            p['person'] = 'Participante'
    return pieces


# Vozes conhecidas -------------------------------------------------------------------
# Medido em reuniões: a mesma voz, entre dias e saídas de som diferentes, ficou até 0,32;
# vozes diferentes, a partir de 0,75 (reunião real) e 0,97 (ensaio sintético).
KNOWN_LIMIT = 0.50
KNOWN_MARGIN = 0.15
_WEIGHTS = np.ones(62)
_WEIGHTS[-2:] = 3.0


def _usable(piece: dict) -> bool:
    e = piece.get('embedding')
    return (
        e is not None
        and piece['end'] - piece['start'] >= MIN_SECONDS
        and not np.isnan(np.asarray(e, float)).all()
    )


def voice_distance(a: np.ndarray, b: np.ndarray, scale: np.ndarray) -> float:
    return float(
        np.linalg.norm(((np.asarray(a) - np.asarray(b)) / scale) * _WEIGHTS) / np.sqrt((_WEIGHTS**2).sum())
    )


def _name_known(pieces: list[dict], profiles: dict) -> None:
    others = [p for p in pieces if p['speaker'] == 'sistema']
    groups: dict[str, list] = {}
    for p in others:
        if _usable(p):
            groups.setdefault(p['person'], []).append(np.nan_to_num(np.asarray(p['embedding'], float)))
    if not groups:
        return
    X = np.concatenate([np.array(v) for v in groups.values()])
    pooled = np.mean([np.asarray(v['sd'], float) for v in profiles.values()], axis=0)
    scale = np.maximum(X.std(0), pooled) + 1e-6  # reunião com uma pessoa só não estreita a régua
    rename: dict[str, str] = {}
    split_groups: dict[str, set] = {}
    for label, rows in groups.items():
        center = np.array(rows).mean(0)
        ranked = sorted(
            (voice_distance(center, np.asarray(v['mean'], float), scale), name)
            for name, v in profiles.items()
        )
        best = ranked[0]
        second = ranked[1][0] if len(ranked) > 1 else 9.0
        clear = best[0] <= KNOWN_LIMIT and second - best[0] >= KNOWN_MARGIN
        # Grupo pequeno ou misturado tem média ruidosa: aceita um pouco mais longe com folga boa.
        lonely = best[0] <= 0.65 and second - best[0] >= 0.60
        relaxed = best[0] <= 0.60 and second - best[0] >= 0.20
        if clear or lonely or relaxed:
            rename[label] = best[1]
        elif len(ranked) > 1 and second <= 0.65:
            # Grupo no meio de duas vozes conhecidas: provavelmente juntou as duas. Cada trecho vai
            # para a mais próxima delas (no ensaio da reunião real, 93,6% de concordância).
            pair = {ranked[0][1], ranked[1][1]}
            split_groups[label] = pair
    if not rename and not split_groups:
        return
    # Grupos que caíram na mesma voz conhecida viram uma pessoa só; os outros mantêm letras em ordem.
    letters: dict[str, str] = {}
    for p in sorted(others, key=lambda x: x['start']):
        label = p['person']
        if label in split_groups and _usable(p):
            x = np.nan_to_num(np.asarray(p['embedding'], float))
            p['person'] = min(
                split_groups[label],
                key=lambda n: voice_distance(x, np.asarray(profiles[n]['mean'], float), scale),
            )
        elif label in split_groups:
            p['_pending'] = True
        elif label in rename:
            p['person'] = rename[label]
        else:
            if label not in letters:
                letters[label] = 'Participante ' + LETTERS[min(len(letters), len(LETTERS) - 1)]
            p['person'] = letters[label]
    # Fala curta de grupo misturado: mesmo nome do trecho nomeado mais próximo no tempo.
    named = [q for q in others if not q.get('_pending')]
    for p in others:
        if p.pop('_pending', False):
            near = min(named, key=lambda q: abs(q['start'] - p['start']), default=None)
            if near is not None:
                p['person'] = near['person']
    if len(letters) == 1 and len(set(letters.values())) == 1:
        only = next(iter(letters.values()))
        for p in others:
            if p['person'] == only:
                p['person'] = 'Participante'


class VoiceBook:
    """Vozes conhecidas, só neste computador (data/vozes.json): média e variação da assinatura
    por reunião em que a pessoa foi nomeada. Nomear de novo a mesma reunião substitui, não soma."""

    def __init__(self, root: Path | None = None) -> None:
        from .core import home_dir, private_dir

        self.path = private_dir(root or home_dir()) / 'vozes.json'

    def load(self) -> dict:
        import json

        try:
            return json.loads(self.path.read_text(encoding='utf-8'))
        except Exception:
            return {}

    def save(self, data: dict) -> None:
        from .core import atomic_json

        atomic_json(self.path, data)

    def names(self) -> list[str]:
        return sorted(self.load())

    def profiles(self) -> dict:
        out = {}
        for name, entry in self.load().items():
            sessions = list(entry.get('sessions', {}).values())
            total = sum(s['n'] for s in sessions)
            if not total:
                continue
            means = np.array([s['mean'] for s in sessions], float)
            weights = np.array([s['n'] for s in sessions], float)[:, None] / total
            mean = (means * weights).sum(0)
            var = ((np.array([s['sd'] for s in sessions], float) ** 2 + (means - mean) ** 2) * weights).sum(0)
            out[name] = {'mean': mean, 'sd': np.sqrt(var), 'n': total}
        return out

    def learn(self, name: str, session: str, rows: list) -> None:
        rows = np.nan_to_num(np.array(rows, float))
        if not name.strip() or len(rows) < 3:
            return
        data = self.load()
        entry = data.setdefault(name.strip(), {'sessions': {}})
        entry['sessions'][session] = {
            'mean': [round(float(v), 5) for v in rows.mean(0)],
            'sd': [round(float(v), 5) for v in rows.std(0)],
            'n': int(len(rows)),
        }
        entry['updated'] = dt.datetime.now().isoformat(timespec='seconds')
        self.save(data)

    def forget(self, name: str) -> None:
        data = self.load()
        data.pop(name, None)
        self.save(data)

    def forget_session(self, session: str) -> None:
        data = self.load()
        for entry in data.values():
            entry.get('sessions', {}).pop(session, None)
        self.save({k: v for k, v in data.items() if v.get('sessions')})
