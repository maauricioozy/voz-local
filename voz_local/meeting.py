"""Transcrição local de reuniões (Zoom, Google Meet ou qualquer chamada no computador).

Grava dois canais em processo separado: o microfone de quem usa ("Você") e o som que sai do
computador ("Participantes"). Os canais viram PCM 16 kHz em disco, na pasta privada do
app; o mesmo modelo do ditado transcreve em blocos enquanto a reunião acontece e o
restante ao parar. O resultado é um Markdown com horário e quem falou. Nada vai para a
internet, e nada é gravado sem a pessoa apertar Iniciar.
"""

from __future__ import annotations
import datetime as dt
import difflib
import json
import math
import multiprocessing as mp
import os
from pathlib import Path
import re
import shutil
import threading
import time
import uuid
import numpy as np
from .core import atomic_json, home_dir, private_dir, MEETING_TYPES
from .speakers import VoiceBook, assign, embed, _usable
from . import modelos, voice_model

RATE = 16000
CHANNELS = {'mic': 'Você', 'sistema': 'Participantes'}
PLATFORMS = ['Zoom', 'Google Meet', 'Outra chamada']
MAX_HOURS = 4
CHUNK_MIN, CHUNK_MAX = 45.0, 90.0


def sessions_root(root: Path | None = None) -> Path:
    return private_dir((root or home_dir()) / 'reunioes')


def default_output() -> Path:
    return Path.home() / 'Documents' / 'Voz Local' / 'Reuniões'


# Gravação, em processo próprio ------------------------------------------------------


class _Writer:
    """Converte blocos nativos em PCM int16 16 kHz, um segundo por vez, alinhado ao relógio."""

    def __init__(self, path: Path, rate: int, started: float) -> None:
        from scipy.signal import resample_poly

        self.resample = resample_poly
        self.file = path.open('ab')
        self.set_rate(rate)
        self.pending: list[np.ndarray] = []
        self.pending_len = 0
        self.written = 0
        self.started = started
        self.level = 0.0

    def set_rate(self, rate: int) -> None:
        self.rate = rate
        divisor = math.gcd(rate, RATE)
        self.up, self.down = RATE // divisor, rate // divisor

    def resume(self, rate: int, now: float) -> None:
        self.flush_pending()
        expected = int((now - self.started) * RATE)
        if expected > self.written:
            self.file.truncate(expected * 2)
            self.file.seek(0, os.SEEK_END)
            self.written = expected
        self.level = 0.0
        self.set_rate(rate)

    def push_at(self, block: np.ndarray, at: float) -> None:
        if not len(block):
            return
        buffered = self.written + round(self.pending_len * RATE / self.rate)
        gap = round((at - self.started) * RATE) - buffered
        # O relógio do dispositivo pode oscilar poucos frames entre pacotes.
        if gap > RATE * 0.003:
            self.resume(self.rate, at)
        elif gap < -RATE * 0.003:
            block = block[round(-gap * self.rate / RATE) :]
        self.push(block)

    def push(self, block: np.ndarray, real: bool = True) -> None:
        if len(block):
            self.pending.append(block.astype(np.float32, copy=False))
            self.pending_len += len(block)
            if real:
                tail = block[-min(len(block), self.rate // 20) :]
                self.level = float(np.sqrt(np.mean(tail * tail)))
        while self.pending_len >= self.rate:
            data = np.concatenate(self.pending)
            second, rest = data[: self.rate], data[self.rate :]
            self.pending = [rest] if len(rest) else []
            self.pending_len = len(rest)
            if self.rate != RATE:
                second = self.resample(second, self.up, self.down)
            self._write(second)

    def _write(self, audio: np.ndarray) -> None:
        pcm = (np.clip(audio, -1, 1) * 32767).astype('<i2')
        self.file.write(pcm.tobytes())
        self.file.flush()
        self.written += len(pcm)

    def pad_to_clock(self, now: float) -> None:
        # Loopback não entrega pacotes quando nada toca: completa com silêncio para manter os canais alinhados.
        expected = int((now - self.started) * RATE)
        buffered = int(self.pending_len * RATE / self.rate)
        missing = expected - self.written - buffered - RATE // 2
        if missing > 0:
            self.push(np.zeros(int(missing * self.rate / RATE), np.float32), real=False)
            self.level *= 0.5

    def flush_pending(self) -> None:
        if self.pending_len:
            data = np.concatenate(self.pending)
            if self.rate != RATE:
                data = self.resample(data, self.up, self.down)
            self._write(data)
            self.pending = []
            self.pending_len = 0

    def close(self) -> None:
        try:
            self.flush_pending()
        finally:
            self.file.close()


class _WavStream:
    """Só para ensaio automático: toca um WAV em tempo real como se fosse o microfone."""

    def __init__(self, path: Path, callback) -> None:
        from .audio import read_wav

        self.audio = read_wav(path)
        self.callback = callback
        self.running = False

    def start(self) -> None:
        self.running = True

        def feed():
            started = time.perf_counter()
            sent = 0
            while self.running:
                due = min(len(self.audio), int((time.perf_counter() - started) * RATE))
                if due > sent:
                    self.callback(self.audio[sent:due, None], due - sent, None, None)
                    sent = due
                if sent >= len(self.audio):
                    self.callback(np.zeros((320, 1), np.float32), 320, None, None)
                time.sleep(0.02)

        threading.Thread(target=feed, daemon=True).start()

    def stop(self) -> None:
        self.running = False

    def close(self) -> None:
        self.running = False


def _record(folder: str, microphone: str, output: str, stop, levels, conn) -> None:
    from .core import install_offline_guard

    install_offline_guard()
    folder_path = Path(folder)
    stream = None
    mic_writer = None
    captures: dict[str, list] = {}  # id da saída -> [captura ou None, gravador, nome]
    try:
        import sounddevice as sd
        from .audio import choose_device
        from .loopback import LoopbackCapture, list_outputs

        test_mic = os.environ.get('VOZ_LOCAL_TEST_MIC_WAV')
        if test_mic:
            index, mic_rate = None, RATE  # ensaio: WAV no lugar do microfone, o resto é real
        else:
            index = choose_device(microphone)
            info = sd.query_devices(index, 'input')
            mic_rate = int(round(info['default_samplerate']))
        started = time.perf_counter()

        def add(device_id: str) -> None:
            # Cada saída vira um arquivo próprio; na transcrição vale a que tem a fala.
            capture = None
            try:
                capture = LoopbackCapture(device_id)
                capture.start()
            except Exception:
                if capture is not None:
                    capture.close()
                return
            if device_id in captures:
                entry = captures[device_id]
                entry[0] = capture
                entry[1].resume(capture.rate, time.perf_counter())
                return
            try:
                writer = _Writer(folder_path / f'sistema-{len(captures)}.pcm', capture.rate, started)
            except Exception:
                capture.close()
                raise
            captures[device_id] = [capture, writer, capture.name or 'Saída']
            writer.resume(capture.rate, time.perf_counter())
            atomic_json(
                folder_path / 'saidas.json',
                [{'arquivo': v[1].file.name, 'saida': v[2]} for v in captures.values()],
            )

        if output:
            add(output)
        else:
            # Zoom e Meet podem tocar num fone ou no NVIDIA Broadcast, não só na saída padrão.
            for device_id, _ in list_outputs():
                add(device_id)
        if not captures:
            raise RuntimeError('Nenhuma saída de som do Windows pôde ser gravada.')
        mic_writer = _Writer(folder_path / 'mic.pcm', mic_rate, started)
        lock = threading.Lock()
        incoming: list[tuple[float, np.ndarray]] = []

        def callback(data, frames, timing, status):
            now = time.perf_counter()
            delay = timing.currentTime - timing.inputBufferAdcTime if timing is not None else 0.0
            at = now - (delay if 0 < delay < 5 else frames / mic_rate)
            with lock:
                incoming.append((at, data[:, 0].copy()))

        if test_mic:
            stream = _WavStream(Path(test_mic), callback)
        else:
            stream = sd.InputStream(
                device=index, channels=1, samplerate=mic_rate, dtype='float32', callback=callback, blocksize=0
            )
        stream.start()
        conn.send(
            {
                'ok': True,
                'started': True,
                'output': ', '.join(v[2] for v in captures.values()),
                'mic_rate': mic_rate,
            }
        )
        limit = MAX_HOURS * 3600
        next_scan = time.perf_counter() + 5
        while not stop.is_set():
            time.sleep(0.02)
            with lock:
                blocks, incoming[:] = list(incoming), []
            for at, block in blocks:
                mic_writer.push_at(block, at)
            for entry in captures.values():
                if entry[0] is None:
                    continue
                capture, writer, _ = entry
                try:
                    packets = capture.read_packets()
                except Exception:
                    # Fone desconectado no meio: o arquivo segue com silêncio, os outros continuam.
                    entry[0].close()
                    entry[0] = None
                else:
                    # Sem horário válido do driver, distribui os pacotes do lote
                    # até o instante da leitura.
                    remaining = sum(len(block) for _, block in packets)
                    received = time.perf_counter()
                    for at, block in packets:
                        estimated = received - remaining / capture.rate
                        valid = at is not None and started - 1 <= at <= received + 0.1
                        writer.push_at(block, at if valid else estimated)
                        remaining -= len(block)
            now = time.perf_counter()
            mic_writer.pad_to_clock(now)
            for entry in captures.values():
                entry[1].pad_to_clock(now)
            levels[0] = mic_writer.level
            levels[1] = max(entry[1].level for entry in captures.values())
            if now >= next_scan:
                next_scan = now + 5
                try:
                    choices = [(output, '')] if output else list_outputs()
                except Exception:
                    choices = []
                for device_id, _ in choices:
                    if device_id not in captures or captures[device_id][0] is None:
                        add(device_id)
            if now - started > limit:
                conn.send({'ok': True, 'limit': True})
                break
    except Exception as exc:
        try:
            conn.send({'ok': False, 'error': type(exc).__name__ + ': ' + str(exc)[:300]})
        except Exception:
            pass
    finally:
        try:
            if stream is not None:
                stream.stop()
                stream.close()
        except Exception:
            pass
        for entry in captures.values():
            if entry[0] is not None:
                entry[0].close()
            entry[1].close()
        if mic_writer is not None:
            mic_writer.close()
        try:
            conn.close()
        except Exception:
            pass


class MeetingRecorder:
    """Controle no app. A gravação mora num processo separado, que pode ser encerrado sem afetar o ditado."""

    def __init__(self, root: Path | None = None) -> None:
        self.root = sessions_root(root)
        self.process = None
        self.stop_event = None
        self.levels = None
        self.conn = None
        self.folder: Path | None = None
        self.started_at = 0.0
        self.error = ''
        self.output_name = ''

    @property
    def active(self) -> bool:
        return self.process is not None

    def start(
        self,
        title: str,
        platform: str,
        microphone: str,
        output: str,
        keep_audio: bool,
        participants: int | None = None,
        kind: str = 'geral',
        trim_tail: bool = False,
    ) -> Path:
        if self.process is not None:
            raise RuntimeError('Já existe uma reunião sendo gravada.')
        stamp = dt.datetime.now()
        folder = private_dir(self.root / (stamp.strftime('%Y%m%d-%H%M%S') + '-' + uuid.uuid4().hex[:6]))
        atomic_json(
            folder / 'sessao.json',
            {
                'title': title.strip() or 'Reunião',
                'platform': platform,
                'started': stamp.isoformat(timespec='seconds'),
                'keep_audio': bool(keep_audio),
                'status': 'gravando',
                'participants': participants or None,
                'type': kind if kind in MEETING_TYPES else 'geral',
                'trim_tail': bool(trim_tail),
            },
        )
        ctx = mp.get_context('spawn')
        self.stop_event = ctx.Event()
        self.levels = ctx.Array('d', 2, lock=False)
        self.conn, child = ctx.Pipe()
        self.process = ctx.Process(
            target=_record,
            args=(str(folder), microphone, output, self.stop_event, self.levels, child),
            daemon=True,
        )
        self.process.start()
        child.close()
        self.folder = folder
        self.started_at = time.perf_counter()
        self.error = ''
        deadline = time.perf_counter() + 20
        while time.perf_counter() < deadline:
            if self.conn.poll(0.05):
                message = self.conn.recv()
                if not message.get('ok'):
                    self._cleanup()
                    shutil.rmtree(folder, ignore_errors=True)
                    raise RuntimeError(message.get('error', 'Falha ao iniciar a gravação.'))
                self.output_name = message.get('output', '')
                self.started_at = time.perf_counter()
                return folder
            if not self.process.is_alive():
                break
        self._cleanup(force=True)
        shutil.rmtree(folder, ignore_errors=True)
        raise RuntimeError('A gravação não respondeu. Nada foi gravado.')

    def poll(self) -> str:
        """Mensagens do processo: erro ou limite. Vazio quando está tudo bem."""
        if self.conn is None:
            return ''
        try:
            while self.conn.poll(0):
                message = self.conn.recv()
                if not message.get('ok'):
                    self.error = message.get('error', 'Falha na gravação.')
                    return 'error'
                if message.get('limit'):
                    return 'limit'
        except (EOFError, OSError):
            if self.process is not None and not self.process.is_alive():
                self.error = 'O processo de gravação encerrou.'
                return 'error'
        return ''

    def levels_now(self) -> tuple[float, float]:
        if self.levels is None:
            return 0.0, 0.0
        return float(self.levels[0]), float(self.levels[1])

    def elapsed(self) -> float:
        return time.perf_counter() - self.started_at if self.active else 0.0

    def stop(self, reason: str = 'manual') -> Path | None:
        folder = self.folder
        if self.process is None:
            return folder
        self.stop_event.set()
        self.process.join(timeout=10)
        self._cleanup(force=self.process is not None and self.process.is_alive())
        if folder is not None:
            meta = read_session(folder)
            meta['status'] = 'gravada'
            meta['stopped'] = dt.datetime.now().isoformat(timespec='seconds')
            meta['stopped_by'] = reason
            atomic_json(folder / 'sessao.json', meta)
        return folder

    def _cleanup(self, force: bool = False) -> None:
        if self.process is not None and force and self.process.is_alive():
            self.process.terminate()
            self.process.join(timeout=3)
        if self.conn is not None:
            try:
                self.conn.close()
            except OSError:
                pass
        self.process = None
        self.conn = None
        self.stop_event = None


# Transcrição ----------------------------------------------------------------------


def read_session(folder: Path) -> dict:
    try:
        return json.loads((folder / 'sessao.json').read_text(encoding='utf-8'))
    except Exception:
        return {'title': 'Reunião', 'platform': 'Outra chamada', 'status': 'gravada'}


def pending_sessions(root: Path | None = None) -> list[Path]:
    """Gravações não transcritas (por exemplo, app fechado no meio da reunião)."""
    out = []
    for folder in sorted(sessions_root(root).iterdir()):
        if (
            folder.is_dir()
            and read_session(folder).get('status') != 'concluida'
            and (folder / 'mic.pcm').exists()
        ):
            out.append(folder)
    return out


def samples_in(path: Path) -> int:
    return path.stat().st_size // 2 if path.exists() else 0


def read_pcm(path: Path, start: int, end: int) -> np.ndarray:
    if end <= start or not path.exists():
        return np.zeros(0, np.float32)
    with path.open('rb') as f:
        f.seek(start * 2)
        raw = f.read((end - start) * 2)
    return np.frombuffer(raw, dtype='<i2').astype(np.float32) / 32768.0


def system_files(folder: Path) -> list[Path]:
    files = sorted(Path(folder).glob('sistema-*.pcm'), key=lambda f: int(f.stem.split('-')[1]))
    legacy = Path(folder) / 'sistema.pcm'
    return ([legacy] if legacy.exists() else []) + files


def read_system(folder: Path, start: int, end: int) -> np.ndarray:
    """Som do computador no trecho: a saída com mais energia (onde a reunião está tocando)."""
    best, best_energy = np.zeros(0, np.float32), -1.0
    for path in system_files(folder):
        audio = read_pcm(path, start, end)
        energy = float(np.mean(audio * audio)) if len(audio) else 0.0
        if energy > best_energy:
            best, best_energy = audio, energy
    return best


def read_channel(folder: Path, channel: str, start: int, end: int) -> np.ndarray:
    return (
        read_pcm(Path(folder) / 'mic.pcm', start, end)
        if channel == 'mic'
        else read_system(folder, start, end)
    )


def choose_cut(energy: np.ndarray, start: int, available: int) -> int | None:
    """Fim do próximo bloco: 45 a 90 s após start, no trecho mais quieto dos últimos 8 s."""
    if available - start < CHUNK_MIN * RATE:
        return None
    end = min(available, start + int(CHUNK_MAX * RATE))
    lo = max(start + int(CHUNK_MIN * RATE), end - 8 * RATE)
    window = int(0.4 * RATE)
    best, best_value = end, None
    for at in range(lo, end - window + 1, window // 2):
        value = float(np.mean(energy[at - start : at - start + window]))
        if best_value is None or value < best_value:
            best, best_value = at + window // 2, value
    return best


def dedupe_echo(segments: list[dict]) -> list[dict]:
    """Sem fone, o microfone repete o que sai da caixa; descarta a cópia do lado "Você"."""
    others = [s for s in segments if s['speaker'] == 'sistema']
    kept = []
    for s in segments:
        if s['speaker'] == 'mic':
            words = re.findall(r'\w+', s['text'].casefold())
            echo = False
            for o in others:
                overlap = min(s['end'], o['end']) - max(s['start'], o['start'])
                if overlap <= 0 or overlap < 0.4 * max(0.1, s['end'] - s['start']):
                    continue
                theirs = re.findall(r'\w+', o['text'].casefold())
                if words and difflib.SequenceMatcher(a=words, b=theirs, autojunk=False).ratio() >= 0.6:
                    echo = True
                    break
            if echo:
                continue
        kept.append(s)
    return kept


def label_of(piece: dict) -> str:
    return CHANNELS['mic'] if piece['speaker'] == 'mic' else piece.get('person') or CHANNELS['sistema']


def merge_turns(segments: list[dict], gap: float = 2.0) -> list[dict]:
    turns: list[dict] = []
    for s in sorted(segments, key=lambda x: (x['start'], x['speaker'])):
        last = turns[-1] if turns else None
        if (
            last
            and label_of(last) == label_of(s)
            and s['start'] - last['end'] <= gap
            and len(last['text']) < 700
        ):
            last['text'] += ' ' + s['text']
            last['end'] = max(last['end'], s['end'])
            if 'logprob' in s:
                last['logprob'] = min(last.get('logprob', 0.0), s['logprob'])
        else:
            turns.append(dict(s))
    return turns


def split_pieces(offset: float, segment) -> list[dict]:
    """Corta o segmento do Whisper em pausas de 0,6 s ou a cada ~7 s, para trocar de falante no meio."""
    start, end, text = segment[0], segment[1], segment[2]
    words = segment[3] if len(segment) > 3 else []
    # Confiança do segmento (média de logprob) acompanha cada pedaço para a revisão da ata.
    extra = {'logprob': segment[4]} if len(segment) > 4 and segment[4] is not None else {}
    if not words:
        return [{'start': offset + start, 'end': offset + end, 'text': text, **extra}]
    pieces: list[dict] = []
    current: list = []
    for word in words:
        if current and (word[0] - current[-1][1] >= 0.6 or word[1] - current[0][0] >= 7.0):
            pieces.append(current)
            current = []
        current.append(word)
    if current:
        pieces.append(current)
    out = []
    for group in pieces:
        phrase = ''.join(w[2] for w in group).strip()
        if phrase:
            out.append({'start': offset + group[0][0], 'end': offset + group[-1][1], 'text': phrase, **extra})
    return out


def clock(seconds: float) -> str:
    seconds = int(max(0, seconds))
    return f'{seconds // 3600:02d}:{seconds % 3600 // 60:02d}:{seconds % 60:02d}'


SESSION_TAG = '<!-- voz-local-sessao: {} -->'
# Trecho abaixo disto entra na lista de revisão: o modelo estava inseguro (média de logprob do segmento).
LOW_LOGPROB = -0.8


def review_items(turns: list[dict], names: dict) -> list[str]:
    """O que conferir antes de virar ata: participante sem nome e trecho inseguro."""
    items = []
    unnamed = sorted(
        {
            label_of(t)
            for t in turns
            if t['speaker'] == 'sistema'
            and label_of(t).startswith('Participante')
            and not names.get(label_of(t))
        }
    )
    if unnamed:
        items.append(', '.join(unnamed) + ' sem nome (Reuniões > Nomear participantes)')
    low = [t for t in turns if isinstance(t.get('logprob'), (int, float)) and t['logprob'] < LOW_LOGPROB]
    if low:
        marks = ', '.join(clock(t['start']) for t in low[:8]) + (' e outros' if len(low) > 8 else '')
        items.append(f'{len(low)} trecho(s) com reconhecimento inseguro: {marks}')
    return items


# Final cortado: só o seu microfone falando bem depois da última fala dos participantes. É a
# conversa da sala que entraria na ata quando a gravação fica ligada depois da chamada.
TAIL_GAP, TAIL_MIN = 90.0, 180.0


def trim_tail(pieces: list[dict], duration: float) -> tuple[list[dict], dict | None]:
    """Tira do fim as falas do microfone que começam mais de 90 s depois da última fala dos
    participantes, quando essa sobra passa de 3 min. Sem fala dos participantes, não corta nada."""
    remote = [p['end'] for p in pieces if p['speaker'] == 'sistema']
    if not remote:
        return pieces, None
    last = max(remote)
    cut = last + TAIL_GAP
    tail = [p for p in pieces if p['speaker'] == 'mic' and p['start'] > cut]
    if not tail or duration - last < TAIL_MIN:
        return pieces, None
    kept = [p for p in pieces if not (p['speaker'] == 'mic' and p['start'] > cut)]
    return kept, {'count': len(tail), 'after': cut, 'last_remote': last}


def render_markdown(
    meta: dict, turns: list[dict], duration: float, session: str = '', trimmed: dict | None = None
) -> str:
    started = meta.get('started', '')
    try:
        when = dt.datetime.fromisoformat(started).strftime('%d/%m/%Y às %Hh%M')
    except ValueError:
        when = started
    names = meta.get('names') or {}
    people = sorted({label_of(t) for t in turns if t['speaker'] == 'sistema'})
    lines = [
        f'# {meta.get("title") or "Reunião"}',
        '',
        f'- Data: {when}',
        f'- Plataforma: {meta.get("platform") or "Outra chamada"}',
        f'- Duração: {clock(duration)}',
        f'- Tipo: {MEETING_TYPES.get(meta.get("type") or "geral", "Geral")}',
        '- Participantes: '
        + names.get(CHANNELS['mic'], CHANNELS['mic'])
        + ''.join(', ' + names.get(p, p) for p in people),
        '- Transcrição feita neste computador pelo Voz Local'
        + (f', com o modelo {meta["model"]}' if meta.get('model') else '')
        + '.',
        '- "Você" vem do seu microfone. Os demais são separados pela voz no som do computador: é uma estimativa e pode trocar entre vozes parecidas. Para dar nomes, use Reuniões > Nomear participantes.',
        '- Confira nomes, números e decisões no áudio antes de usar como registro oficial.',
    ]
    if trimmed:
        lines.append(
            f'- Final cortado: {trimmed["count"]} fala(s) só do seu microfone depois de {clock(trimmed["after"])}, '
            f'quando os participantes já não falavam (última fala deles em {clock(trimmed["last_remote"])}). '
            'Para incluir de volta: Reuniões > Restaurar final cortado.'
        )
    review = review_items(turns, names)
    if review:
        lines.append('- Revisar antes de usar: ' + '; '.join(review) + '.')
    lines.append('')
    if not turns:
        lines.append('_Nenhuma fala reconhecida._')
    for t in turns:
        label = label_of(t)
        lines.append(f'**[{clock(t["start"])}] {names.get(label, label)}:** {t["text"]}')
        lines.append('')
    if session:
        lines.append(SESSION_TAG.format(session))
    return '\n'.join(lines).rstrip() + '\n'


def safe_name(text: str) -> str:
    text = re.sub(r'[<>:"/\\|?*\x00-\x1f]', ' ', text).strip(' .')
    return re.sub(r'\s+', ' ', text)[:80] or 'Reunião'


class MeetingTranscriber:
    """Transcreve em blocos com o mesmo EngineRunner do ditado, cedendo a vez ao ditado.

    can_run() diz se o ditado está ocioso. Cada bloco é uma chamada separada ao motor,
    então um ditado novo espera no máximo um bloco.
    """

    def __init__(
        self,
        folder: Path,
        engine,
        settings_fn,
        prompt_fn,
        correct_fn,
        can_run,
        voices: VoiceBook | None = None,
    ) -> None:
        self.folder = Path(folder)
        self.voices = voices
        self.engine = engine
        self.settings_fn = settings_fn
        self.prompt_fn = prompt_fn
        self.correct_fn = correct_fn
        self.can_run = can_run
        state = self._load_state()
        self.done_until = state.get('done_until', 0)
        self.segments: list[dict] = state.get('segments', [])
        self.lock = threading.Lock()
        self.trimmed: dict | None = None

    def _load_state(self) -> dict:
        try:
            return json.loads((self.folder / 'segmentos.json').read_text(encoding='utf-8'))
        except Exception:
            return {}

    def _save_state(self) -> None:
        atomic_json(
            self.folder / 'segmentos.json', {'done_until': self.done_until, 'segments': self.segments}
        )

    def available(self) -> int:
        files = system_files(self.folder)
        return min([samples_in(self.folder / 'mic.pcm')] + [samples_in(f) for f in files]) if files else 0

    def _process(self, end: int) -> None:
        start = self.done_until
        settings = self.settings_fn()
        prompt = self.prompt_fn()
        for channel in CHANNELS:
            audio = read_channel(self.folder, channel, start, end)
            if len(audio) < 1600:
                continue
            result = self.engine.run(audio, settings, None, prompt=prompt, segments=True)
            for segment in (result or {}).get('segments', []):
                for piece in split_pieces(start / RATE, segment):
                    piece['speaker'] = channel
                    if channel == 'sistema':
                        lo = max(0, int(piece['start'] * RATE) - start)
                        hi = min(len(audio), int(piece['end'] * RATE) - start)
                        vector = embed(audio[lo:hi])
                        piece['embedding'] = (
                            None
                            if np.isnan(vector).all()
                            else [round(float(v), 4) for v in np.nan_to_num(vector, nan=0.0)]
                        )
                        # A neural separa melhor os trechos curtos. A de timbre continua: os limites
                        # das vozes conhecidas foram calibrados nela.
                        neural = voice_model.embed(audio[lo:hi])
                        if neural is not None:
                            piece['neural'] = [round(float(v), 4) for v in neural]
                    self.segments.append(piece)
        self.done_until = end
        self._save_state()

    def step(self, final: bool = False) -> bool:
        """Processa um bloco se houver áudio suficiente. Devolve True se trabalhou."""
        with self.lock:
            available = self.available()
            if final:
                if available - self.done_until < RATE // 2:
                    return False
                end = min(available, self.done_until + int(CHUNK_MAX * RATE))
                if available - end < CHUNK_MIN * RATE / 3:
                    end = available
            else:
                if not self.can_run():
                    return False
                mic = read_pcm(self.folder / 'mic.pcm', self.done_until, available)
                sysa = read_system(self.folder, self.done_until, available)
                size = min(len(mic), len(sysa))
                if size < CHUNK_MIN * RATE:
                    return False
                energy = mic[:size] ** 2 + sysa[:size] ** 2
                end = choose_cut(energy, self.done_until, self.done_until + size)
                if end is None:
                    return False
            self._process(end)
            return True

    def turns(self, meta: dict) -> list[dict]:
        participants = meta.get('participants') or None
        profiles = self.voices.profiles() if self.voices is not None else None
        pieces = assign([dict(x) for x in dedupe_echo(self.segments)], participants, profiles)
        self.labeled = pieces
        self.trimmed = None
        if meta.get('trim_tail') and not meta.get('keep_tail'):
            pieces, self.trimmed = trim_tail(pieces, meta.get('duration') or self.available() / RATE)
        turns = merge_turns(pieces)
        for t in turns:
            t['text'] = self.correct_fn(t['text'])
            t.pop('embedding', None)
            t.pop('neural', None)
        return turns

    def write(self, meta: dict, target: Path) -> Path:
        duration = meta.get('duration') or self.available() / RATE
        turns = self.turns(meta)
        text = render_markdown(meta, turns, duration, self.folder.name, self.trimmed)
        tmp = target.with_name(target.name + '.tmp')
        tmp.write_text(text, encoding='utf-8', newline='\n')
        os.replace(tmp, target)
        return target

    def finish(self, output_folder: Path) -> Path:
        while self.step(final=True):
            pass
        meta = read_session(self.folder)
        meta['duration'] = self.available() / RATE
        meta['model'] = modelos.nome_do_modelo(self.settings_fn().model_path)
        output_folder = Path(output_folder)
        output_folder.mkdir(parents=True, exist_ok=True)
        try:
            stamp = dt.datetime.fromisoformat(meta.get('started', '')).strftime('%Y-%m-%d %Hh%M')
        except ValueError:
            stamp = dt.datetime.now().strftime('%Y-%m-%d %Hh%M')
        target = output_folder / f'{stamp} - {safe_name(meta.get("title", "Reunião"))}.md'
        n = 2
        while target.exists():
            target = output_folder / f'{stamp} - {safe_name(meta.get("title", "Reunião"))} ({n}).md'
            n += 1
        self.write(meta, target)
        if meta.get('keep_audio'):
            from .audio import write_wav

            total = self.available()
            for channel, label in CHANNELS.items():
                write_wav(
                    target.with_name(target.stem + f' - {label}.wav'),
                    read_channel(self.folder, channel, 0, total),
                )
        meta.update(status='concluida', transcript=str(target))
        atomic_json(self.folder / 'sessao.json', meta)
        # Áudio bruto só fica se a pessoa pediu. Os trechos (texto e assinatura de voz, sem áudio)
        # ficam na pasta privada para renomear ou reagrupar participantes depois.
        for path in [self.folder / 'mic.pcm'] + system_files(self.folder):
            path.unlink(missing_ok=True)
        return target


def session_of(transcript: Path, root: Path | None = None) -> Path | None:
    """Pasta privada da reunião a partir da marca no fim do Markdown."""
    try:
        text = Path(transcript).read_text(encoding='utf-8')
    except OSError:
        return None
    found = re.search(r'<!-- voz-local-sessao: ([\w.-]+) -->', text)
    folder = sessions_root(root) / found.group(1) if found else None
    return folder if folder is not None and (folder / 'segmentos.json').exists() else None


def people_in(folder: Path, correct_fn=lambda t: t, voices: VoiceBook | None = None) -> list[tuple[str, str]]:
    """Rótulos dos participantes com uma frase de exemplo de cada um."""
    transcriber = MeetingTranscriber(folder, None, None, None, correct_fn, lambda: False, voices)
    meta = read_session(folder)
    seen: dict[str, str] = {}
    for t in transcriber.turns(meta):
        label = label_of(t)
        if t['speaker'] == 'sistema' and (label not in seen or len(seen[label]) < 40):
            seen[label] = t['text'][:160]
    return sorted(seen.items())


def rerender(
    folder: Path,
    participants: int | None,
    names: dict[str, str],
    correct_fn=lambda t: t,
    voices: VoiceBook | None = None,
) -> Path:
    """Reagrupa com o número de pessoas informado e aplica os nomes, no mesmo arquivo.
    Com o caderno de vozes, cada participante nomeado vira voz conhecida para as próximas reuniões."""
    meta = read_session(folder)
    meta['participants'] = participants or None
    meta['names'] = {k: v.strip() for k, v in names.items() if v.strip()}
    target = Path(meta['transcript'])
    transcriber = MeetingTranscriber(folder, None, None, None, correct_fn, lambda: False, voices)
    transcriber.write(meta, target)
    atomic_json(folder / 'sessao.json', meta)
    if voices is not None:
        rows: dict[str, list] = {}
        for p in transcriber.labeled:
            if p['speaker'] == 'sistema' and _usable(p):
                name = meta['names'].get(p['person'], p['person'])
                if not name.startswith('Participante'):
                    rows.setdefault(name, []).append(p['embedding'])
        for name, embeddings in rows.items():
            voices.learn(name, folder.name, embeddings)
    return target


def restore_tail(folder: Path, correct_fn=lambda t: t, voices: VoiceBook | None = None) -> Path:
    """Devolve à ata o final que foi cortado, no mesmo arquivo."""
    meta = read_session(folder)
    meta['keep_tail'] = True
    target = Path(meta['transcript'])
    MeetingTranscriber(folder, None, None, None, correct_fn, lambda: False, voices).write(meta, target)
    atomic_json(folder / 'sessao.json', meta)
    return target


def has_trimmed_tail(transcript: Path) -> bool:
    try:
        return '- Final cortado:' in Path(transcript).read_text(encoding='utf-8')
    except OSError:
        return False
