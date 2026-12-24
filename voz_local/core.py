"""Estado, configuração, privacidade e tratamento conservador de texto."""

from __future__ import annotations

import dataclasses
import datetime as dt
import json
import os
from pathlib import Path
import re
import sys
import threading
import unicodedata
import uuid
from typing import Any, ClassVar
from . import modelos
from .hud_catalog import STYLES

APP_NAME = 'Voz Local'
# Pistas de grafia para começar. A pessoa troca pelas palavras dela na aba Dicionário.
DEFAULT_WORDS = [
    'WhatsApp',
    'Instagram',
    'YouTube',
    'Google Drive',
    'Pix',
    'Wi-Fi',
    'e-mail',
    'home office',
    'feedback',
    'Excel',
]
# O tipo de reunião vai no Markdown: quem escrever a ata sabe o que priorizar.
MEETING_TYPES = {
    'geral': 'Geral',
    'cliente': 'Cliente',
    'planejamento': 'Planejamento',
    'alinhamento': 'Alinhamento interno',
    'descoberta': 'Descoberta',
    'crise': 'Crise',
}


def home_dir() -> Path:
    """Pasta de dados: configurações, dicionário, histórico e reuniões. VOZ_LOCAL_HOME troca o lugar."""
    override = os.environ.get('VOZ_LOCAL_HOME')
    if override:
        return Path(override).expanduser().resolve()
    if sys.platform == 'win32':
        return Path(os.environ['LOCALAPPDATA']) / 'Voz Local' / 'dados'
    return Path.home() / '.local/share/voz-local/dados'


def private_dir(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    return path


def atomic_json(path: Path, value: Any) -> None:
    private_dir(path.parent)
    tmp = path.with_name(path.name + '.' + uuid.uuid4().hex + '.tmp')
    try:
        with tmp.open('x', encoding='utf-8', newline='\n') as f:
            json.dump(value, f, ensure_ascii=False, indent=2, allow_nan=False)
            f.write('\n')
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


@dataclasses.dataclass
class Settings:
    schema: int = 1
    # Quem decide o modelo. Fora do modo manual, os quatro campos seguintes são refeitos a cada abertura.
    modelo: str = 'auto'
    model_path: str = ''
    device: str = ''
    compute_type: str = ''
    beam_size: int = 5
    language: str = 'pt'
    hotkey: str = 'ctrl+alt'
    paste_last_hotkey: str = 'alt+shift+v'
    recording_mode: str = 'hold'
    microphone: str = ''
    max_seconds: int = 300
    threads: int = 4
    cleanup: bool = False
    spoken_commands: bool = False
    remove_fillers: bool = False
    use_vocabulary: bool = True
    vocabulary: list[str] = dataclasses.field(default_factory=lambda: DEFAULT_WORDS.copy())
    replacements: dict[str, str] = dataclasses.field(default_factory=dict)
    snippets: dict[str, str] = dataclasses.field(default_factory=dict)
    history_enabled: bool = False
    history_days: int = 7
    metrics_enabled: bool = True
    auto_insert: bool = True
    processing: str = 'local'
    start_with_windows: bool = False
    show_live_text: bool = True
    whisper_boost: bool = True
    dictionary_fuzzy: bool = False
    dictionary_learn: bool = True
    confidence_cascade: bool = False
    meeting_type: str = 'geral'
    meeting_folder: str = ''
    meeting_output: str = ''
    meeting_keep_audio: bool = False
    handsfree_ctrl_win: bool = True
    copy_on_fail: bool = True
    # Desligados de fábrica: são os botões de voltar e avançar do navegador.
    mouse_buttons: bool = False
    orb_palette: str = 'ciano'
    hud_style: str = 'ondas'
    hud_color: str = '#2EC8F0'
    hud_size: str = 'medio'
    hud_intensity: str = 'normal'
    hud_position: str = 'baixo'
    indicator_enabled: bool = True
    indicator_side: str = 'right'
    indicator_position: float = 0.5
    visual_tema: str = 'grafite'
    press_enter_command: bool = False
    meeting_auto_stop: bool = True
    meeting_suggest: bool = True
    meeting_trim_tail: bool = True
    meeting_pill_x: float = 0.5
    meeting_pill_y: float = 0.0
    fix_text_enabled: bool = True
    mute_while_dictating: bool = True
    # Desligado de fábrica: lê o texto do campo depois de colar, então precisa ser uma escolha.
    learn_from_edits: bool = False
    live_field: bool = False
    # Último aviso sobre o modelo que a pessoa dispensou. O mesmo aviso não volta.
    aviso_lido: str = ''
    # Por que a escolha automática não usou a placa. Fica fora do arquivo de configuração.
    aviso_modelo: ClassVar[str] = ''

    def __post_init__(self) -> None:
        if not self.device:
            self.escolher_modelo()

    def escolher_modelo(self) -> None:
        """Preenche modelo, dispositivo e busca com o que este computador tem agora."""
        if self.modelo == 'manual':
            self.device, self.compute_type = self.device or 'cpu', self.compute_type or 'int8'
        else:
            self.usar(modelos.escolher(self.modelo))

    def usar(self, escolha: modelos.Escolha) -> None:
        self.model_path, self.device = escolha.pasta, escolha.device
        self.compute_type, self.beam_size = escolha.compute_type, escolha.beam_size
        self.aviso_modelo = escolha.aviso

    def validate(self) -> None:
        if self.modelo not in modelos.MODOS:
            raise ValueError('Escolha de modelo inválida.')
        for name in (
            'dictionary_fuzzy',
            'dictionary_learn',
            'confidence_cascade',
            'meeting_keep_audio',
            'handsfree_ctrl_win',
            'copy_on_fail',
            'indicator_enabled',
            'mouse_buttons',
            'whisper_boost',
            'press_enter_command',
            'meeting_auto_stop',
            'meeting_suggest',
            'meeting_trim_tail',
            'fix_text_enabled',
            'mute_while_dictating',
            'learn_from_edits',
            'live_field',
        ):
            if not isinstance(getattr(self, name), bool):
                raise ValueError('Opção de dicionário ou reunião deve ser booleana.')
        if self.meeting_type not in MEETING_TYPES:
            raise ValueError('Tipo de reunião inválido.')
        if (
            not isinstance(self.meeting_folder, str)
            or not isinstance(self.meeting_output, str)
            or len(self.meeting_folder) > 400
        ):
            raise ValueError('Pasta ou saída de reunião inválida.')
        if self.orb_palette not in (
            'ciano',
            'jade',
            'verde',
            'roxo',
            'ambar',
            'branco',
            'custom',
        ) or self.indicator_side not in ('right', 'left', 'bottom'):
            raise ValueError('Cor do HUD ou lado do indicador inválido.')
        if (
            self.hud_style not in STYLES
            or self.hud_size not in ('pequeno', 'medio', 'grande')
            or self.hud_intensity not in ('sutil', 'normal', 'intensa')
            or self.hud_position not in ('baixo', 'cima', 'indicador')
            or not re.fullmatch(r'#[0-9A-Fa-f]{6}', str(self.hud_color))
        ):
            raise ValueError('Aparência do HUD inválida.')
        if not isinstance(self.indicator_position, (int, float)) or not 0 <= self.indicator_position <= 1:
            raise ValueError('Posição do indicador inválida.')
        for name in ('meeting_pill_x', 'meeting_pill_y'):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value <= 1:
                raise ValueError('Posição do selo de gravação inválida.')
        if self.visual_tema not in ('grafite', 'classico'):
            raise ValueError('Visual do HUD inválido: use Grafite ou Clássico.')
        if not isinstance(self.show_live_text, bool):
            raise ValueError('Mostrar texto do ditado deve ser uma opção booleana.')
        if not isinstance(self.start_with_windows, bool):
            raise ValueError('Abrir com o Windows deve ser uma opção booleana.')
        if self.processing != 'local':
            raise ValueError('Serviço remoto não autorizado. Esta versão executa somente localmente.')
        if self.recording_mode not in ('hold', 'toggle'):
            raise ValueError('Modo de gravação inválido.')
        if not 5 <= self.max_seconds <= 1200:
            raise ValueError('O limite deve ficar entre 5 e 1.200 segundos.')
        if not 1 <= self.beam_size <= 10 or not 1 <= self.threads <= 16:
            raise ValueError('Parâmetros de processamento fora do limite.')
        if self.device not in ('cpu', 'cuda'):
            raise ValueError('Dispositivo de processamento inválido.')
        if self.language != 'auto' and not re.fullmatch(r'[a-z]{2,3}', self.language):
            raise ValueError('Use um código de idioma, como pt, en ou es.')
        dictation_hotkey = parse_hotkey(self.hotkey)
        if self.paste_last_hotkey:
            mods, key = parse_hotkey(self.paste_last_hotkey)
            if not mods or not key or {'ctrl', 'alt'}.issubset(mods) or (mods, key) == dictation_hotkey:
                raise ValueError('O atalho de colar último precisa ser diferente do atalho de ditado.')
        if len(self.vocabulary) > 100 or any(len(x) > 80 for x in self.vocabulary):
            raise ValueError('Vocabulário: até 100 termos de 80 caracteres.')
        if any('\n' in x or '\r' in x for x in self.vocabulary):
            raise ValueError('Cada termo do vocabulário deve ocupar uma linha.')
        if len(self.replacements) > 100:
            raise ValueError('Use no máximo 100 substituições.')
        for old, new in self.replacements.items():
            if not old.strip() or len(old) > 120 or len(new) > 500:
                raise ValueError('Substituição inválida ou longa demais.')
        if not isinstance(self.snippets, dict) or len(self.snippets) > 50:
            raise ValueError('Atalhos de texto: até 50.')
        seen = set()
        for trigger, value in self.snippets.items():
            key = compact_words(str(trigger))
            if (
                not isinstance(trigger, str)
                or not key
                or len(trigger) > 60
                or '\n' in trigger
                or not isinstance(value, str)
                or len(value) > 2000
            ):
                raise ValueError(
                    'Atalho de texto inválido: gatilho de até 60 caracteres e texto de até 2.000.'
                )
            if key in seen:
                raise ValueError('Dois atalhos de texto com o mesmo gatilho: ' + trigger)
            seen.add(key)
        if not 1 <= self.history_days <= 365:
            raise ValueError('Retenção do histórico deve ser de 1 a 365 dias.')

    def save(self, root: Path | None = None) -> None:
        self.validate()
        atomic_json((root or home_dir()) / 'settings.json', dataclasses.asdict(self))

    @classmethod
    def load(cls, root: Path | None = None) -> 'Settings':
        p = (root or home_dir()) / 'settings.json'
        if not p.exists():
            return cls()
        data = json.loads(p.read_text(encoding='utf-8'))
        allowed = {f.name for f in dataclasses.fields(cls)}
        if data.get('modelo', 'auto') != 'manual':
            # Placa trocada, modelo novo ou pasta movida: decide de novo em vez de confiar no que foi gravado.
            allowed -= {'model_path', 'device', 'compute_type', 'beam_size'}
        out = cls(**{k: v for k, v in data.items() if k in allowed})
        out.validate()
        return out


def parse_hotkey(value: str) -> tuple[frozenset[str], str]:
    aliases = {'control': 'ctrl', 'windows': 'win', 'espaço': 'space'}
    parts = [aliases.get(x.strip().lower(), x.strip().lower()) for x in value.split('+')]
    if len(parts) != len(set(parts)) or any(not x for x in parts):
        raise ValueError('Atalho contém teclas vazias ou repetidas.')
    mods = frozenset(x for x in parts if x in ('ctrl', 'alt', 'shift', 'win'))
    keys = [x for x in parts if x not in mods]
    if mods == frozenset(('ctrl', 'alt')) and not keys:
        return mods, ''
    # Tecla dedicada: nenhum modificador chega ao editor.
    if parts == ['f8']:
        return mods, 'f8'
    if len(mods) < 1 or len(keys) != 1:
        raise ValueError('Use modificador(es) e uma tecla, por exemplo ctrl+shift+space.')
    key = keys[0]
    if not (key == 'space' or re.fullmatch(r'[a-z0-9]|f(?:[1-9]|1[0-2])', key)):
        raise ValueError('A tecla deve ser uma letra, número, espaço ou F1 a F12.')
    return mods, key


SPOKEN_COMMANDS = [  # mais longas primeiro: "ponto e vírgula" antes de "vírgula"
    ('ponto de interrogação', '?'),
    ('ponto de exclamação', '!'),
    ('ponto e vírgula', ';'),
    ('novo parágrafo', '\n\n'),
    ('nova linha', '\n'),
    ('ponto final', '.'),
    ('dois pontos', ':'),
    ('abre parênteses', '('),
    ('fecha parênteses', ')'),
    ('abre aspas', '“'),
    ('fecha aspas', '”'),
    ('vírgula', ','),
]


def apply_spoken_commands(text: str) -> tuple[str, int]:
    """Comandos falados viram pontuação. Valores como 1.500,00 e 10:30 não são tocados."""
    count = 0
    for spoken, symbol in SPOKEN_COMMANDS:
        # "comando " antes é opcional; a pontuação que o Whisper já pôs depois é engolida.
        pattern = r'(?<!\w)(?:comando\s+)?' + re.escape(spoken) + r'(?!\w)[ \t]*[,.;:!?]?'
        text, n = re.subn(pattern, lambda _m, s=symbol: '\x00' + s + '\x00', text, flags=re.I)
        count += n
    if not count:
        return text, 0
    text = text.replace('\x00', '')
    # ",," e ", ." viram um sinal só
    text = re.sub(
        r'([,.;:!?])(?:\s*[,.;:!?])+',
        lambda m: m.group(0).strip()[-1] if m.group(1) in ',;:' else m.group(1),
        text,
    )
    text = re.sub(r'[ \t]+([,.;:!?)”])', r'\1', text)
    text = re.sub(r'([(“])[ \t]+', r'\1', text)
    text = re.sub(r'([,.;:!?)”])(?=[A-Za-zÀ-ÿ“(])', r'\1 ', text)
    text = re.sub(r'[ \t]*\n[ \t]*', '\n', text)
    text = re.sub(r'(^|[.?!]\s+|\n)([a-zà-ú])', lambda m: m.group(1) + m.group(2).upper(), text)
    return text.strip(), count


def compact_words(text: str) -> str:
    """Forma de comparação do gatilho: sem caixa, acento, pontuação e espaços."""
    text = unicodedata.normalize('NFD', text)
    text = ''.join(c for c in text if not unicodedata.combining(c)).casefold()
    return re.sub(r'[\W_]+', '', text)


def match_snippet(raw: str, snippets: dict[str, str]) -> tuple[str, str] | None:
    """(gatilho, texto) quando a fala inteira é um gatilho cadastrado; senão None."""
    said = compact_words(raw)
    if not said:
        return None
    for trigger, value in snippets.items():
        if compact_words(trigger) == said:
            return trigger, value
    return None


def fold_text(text: str) -> str:
    """Busca de trecho sem acento e caixa, preservando os espaços."""
    text = unicodedata.normalize('NFD', text or '')
    return ''.join(c for c in text if not unicodedata.combining(c)).casefold().strip()


ENTER_COMMAND = re.compile(
    r'[\s,.;:!?]*(?<!\w)(?:aperte|aperta|pressione|pressiona|tecle|dê)\s+enter[\s.!?]*$', re.I
)


def strip_enter_command(text: str) -> tuple[str, bool]:
    """Tira "aperte enter" do fim da fala. Só vale no fim e com texto antes: a frase
    "pressione enter para continuar" no meio, ou o comando sozinho, não aperta nada."""
    found = ENTER_COMMAND.search(text)
    if not found or not text[: found.start()].strip():
        return text, False
    return text[: found.start()].rstrip(), True


def clean_text(raw: str, settings: Settings) -> tuple[str, list[str]]:
    """Não interpreta negações, valores, intenção nem autocorreções semânticas."""
    text = raw.strip()
    changes: list[str] = []
    if settings.spoken_commands:
        text, count = apply_spoken_commands(text)
        if count:
            changes.append(f'Comandos falados: {count}')
    if not settings.cleanup:
        return text, changes
    compact = re.sub(r'[^\S\n]+', ' ', text)
    compact = re.sub(r' *\n *', '\n', compact)
    if compact != text:
        changes.append('Espaços normalizados')
    text = compact
    if settings.remove_fillers:
        # Não removemos "é", "não", "então", repetições ou falsos começos.
        text, count = re.subn(r'(?<!\w)(?:ahn+|ãh+|hum+)(?!\w)[,;]?[ ]*', '', text, flags=re.I)
        if count:
            changes.append(f'Hesitações explícitas removidas: {count}')
    # Uma passagem única evita cascata a->b->c e expansão recursiva.
    if settings.replacements:
        keys = sorted(settings.replacements, key=len, reverse=True)
        lookup = {k.casefold(): v for k, v in settings.replacements.items()}
        pattern = r'(?<!\w)(?:' + '|'.join(re.escape(k) for k in keys) + r')(?!\w)'
        text, count = re.subn(pattern, lambda m: lookup[m.group(0).casefold()], text, flags=re.I)
        if count:
            changes.append(f'Substituições exatas: {count}')
    text = re.sub(r' +([,.;:!?])', r'\1', text)
    text = re.sub(r' *\n *', '\n', text).strip()
    return text, changes


def hint(settings: Settings) -> str:
    if not settings.use_vocabulary:
        return ''
    return ', '.join(settings.vocabulary)[:900]


class SessionGate:
    """Geração monotônica: cancelamento invalida todo resultado anterior."""

    def __init__(self) -> None:
        self.number = 0
        self.tainted = False
        self.active = False

    def start(self) -> int:
        self.number += 1
        self.tainted = False
        self.active = True
        return self.number

    def cancel(self) -> None:
        self.number += 1
        self.active = False
        self.tainted = True

    def accepts(self, number: int) -> bool:
        return self.active and number == self.number


class LocalStore:
    def __init__(self, root: Path | None = None) -> None:
        self.root = private_dir(root or home_dir())
        self.lock = threading.Lock()

    def history(self, days: int = 365) -> list[dict[str, Any]]:
        path = self.root / 'history.json'
        if not path.exists():
            return []
        rows = json.loads(path.read_text(encoding='utf-8'))
        cutoff = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=days)).isoformat()
        kept = [r for r in rows if r.get('at', '') >= cutoff][-200:]
        if kept != rows:
            atomic_json(path, kept)
        return kept

    def add(self, raw: str, text: str, metrics: dict, settings: Settings) -> None:
        now = dt.datetime.now(dt.timezone.utc).isoformat()
        with self.lock:
            if settings.history_enabled:
                rows = self.history(settings.history_days)
                rows.append({'id': uuid.uuid4().hex, 'at': now, 'raw': raw, 'text': text, 'metrics': metrics})
                atomic_json(self.root / 'history.json', rows[-200:])
            if settings.metrics_enabled:
                # Lista permitida: nenhum texto, áudio, aplicativo, título ou identificação de campo.
                allowed = (
                    'audio_seconds',
                    'asr_seconds',
                    'cleanup_seconds',
                    'total_seconds',
                    'cold',
                    'modelo',
                    'device',
                    'inserted_chars',
                    'outcome',
                    'rss_peak_mb',
                    # Confiança do Whisper e cascata: números, nunca o texto.
                    'avg_logprob',
                    'min_logprob',
                    'no_speech_max',
                    'compression_max',
                    'dropped_segments',
                    'escalated',
                    'escalation_won',
                    'first_logprob',
                    'would_escalate',
                    # Por que não colou (motivo fixo) e tipo de controle/framework, nunca o app.
                    'block',
                    'campo',
                    'live_updates',
                    'live_first_ms',
                    'live_route',
                    'live_pauses',
                    'live_stop',
                )
                p = self.root / 'metrics.json'
                rows = json.loads(p.read_text(encoding='utf-8')) if p.exists() else []
                row = {
                    'at': now,
                    'words': len(re.findall(r"\b\w+(?:['’]\w+)*\b", text)),
                    **{k: metrics[k] for k in allowed if k in metrics},
                }
                try:
                    if float(metrics.get('audio_seconds', 0)) > 0 and 'asr_seconds' in metrics:
                        row['rtf'] = round(float(metrics['asr_seconds']) / float(metrics['audio_seconds']), 4)
                except (TypeError, ValueError):
                    pass
                rows.append(row)
                atomic_json(p, rows[-5000:])

    def week_stats(self, now: dt.datetime | None = None) -> dict[str, Any]:
        """Semana civil local. Métricas antigas sem palavras não viram estimativas."""
        now = now or dt.datetime.now().astimezone()
        start = (now - dt.timedelta(days=now.weekday())).replace(hour=0, minute=0, second=0, microsecond=0)
        result = {'words': 0, 'dictations': 0, 'words_per_minute': 0.0, 'legacy': 0}
        path = self.root / 'metrics.json'
        if not path.exists():
            return result
        seconds = 0.0
        for row in json.loads(path.read_text(encoding='utf-8')):
            try:
                at = dt.datetime.fromisoformat(row['at'])
                duration = float(row.get('audio_seconds', 0))
                if (
                    at.tzinfo is None
                    or not start <= at <= now
                    or duration <= 0
                    or row.get('outcome') == 'empty'
                ):
                    continue
                count = row.get('words')
                if count is not None and (not isinstance(count, int) or count <= 0):
                    continue
            except (KeyError, TypeError, ValueError):
                continue
            result['dictations'] += 1
            if count is None:
                result['legacy'] += 1
                continue
            result['words'] += count
            seconds += duration
        if seconds:
            result['words_per_minute'] = round(60 * result['words'] / seconds, 1)
        return result

    def quality_stats(self, days: int = 7, low_logprob: float = -0.55) -> dict[str, Any]:
        """Observabilidade local: latência, tempo real e confiança dos últimos dias, só números."""
        result: dict[str, Any] = {
            'dictations': 0,
            'p50_seconds': None,
            'p95_seconds': None,
            'rtf_p50': None,
            'measured': 0,
            'low_confidence': 0,
            'escalated': 0,
            'dropped_segments': 0,
            'empty': 0,
        }
        path = self.root / 'metrics.json'
        if not path.exists():
            return result
        cutoff = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=days)
        totals: list[float] = []
        rtfs: list[float] = []
        for row in json.loads(path.read_text(encoding='utf-8')):
            try:
                at = dt.datetime.fromisoformat(row['at'])
                if at.tzinfo is None or at < cutoff:
                    continue
            except (KeyError, TypeError, ValueError):
                continue
            result['dictations'] += 1
            if row.get('outcome') == 'empty':
                result['empty'] += 1
            if isinstance(row.get('total_seconds'), (int, float)):
                totals.append(float(row['total_seconds']))
            if isinstance(row.get('rtf'), (int, float)):
                rtfs.append(float(row['rtf']))
            if isinstance(row.get('avg_logprob'), (int, float)):
                result['measured'] += 1
                if row['avg_logprob'] < low_logprob and not row.get('escalation_won'):
                    result['low_confidence'] += 1
            if row.get('escalated'):
                result['escalated'] += 1
            if isinstance(row.get('dropped_segments'), int):
                result['dropped_segments'] += row['dropped_segments']

        def pct(values: list[float], p: float) -> float | None:
            if not values:
                return None
            ordered = sorted(values)
            k = (len(ordered) - 1) * p
            lo = int(k)
            hi = min(lo + 1, len(ordered) - 1)
            return round(ordered[lo] + (ordered[hi] - ordered[lo]) * (k - lo), 3)

        result.update(p50_seconds=pct(totals, 0.5), p95_seconds=pct(totals, 0.95), rtf_p50=pct(rtfs, 0.5))
        return result

    def search(self, query: str = '', days: int = 7) -> list[dict[str, Any]]:
        rows = self.history(days)
        key = fold_text(query)
        hits = [r for r in rows if not key or key in fold_text(r.get('text', ''))]
        return list(reversed(hits))

    def delete_history(self) -> None:
        with self.lock:
            (self.root / 'history.json').unlink(missing_ok=True)

    def delete_metrics(self) -> None:
        with self.lock:
            (self.root / 'metrics.json').unlink(missing_ok=True)


def install_offline_guard() -> None:
    """Trava adicional de rede Python. Não é firewall nem auditoria do sistema inteiro."""
    os.environ.update(HF_HUB_OFFLINE='1', TRANSFORMERS_OFFLINE='1', HF_HUB_DISABLE_TELEMETRY='1')

    def audit(event: str, args: tuple) -> None:
        if event in ('socket.connect', 'socket.getaddrinfo', 'socket.gethostbyname'):
            if event == 'socket.connect':
                address = args[1]
                # Pipes/soquetes Unix internos de multiprocessing são locais.
                if isinstance(address, str):
                    return
            raise PermissionError('Voz Local: acesso de rede bloqueado no processamento local.')

    sys.addaudithook(audit)
