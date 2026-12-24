"""Sinais de confiança do Whisper: filtro de frase inventada, cascata e métricas, sem texto."""

from __future__ import annotations
import re
import unicodedata

# Frases que o Whisper inventa em silêncio ou ruído (legendas de vídeo do treino).
HALLUCINATIONS = {
    'obrigado',
    'obrigada',
    'obrigado por assistir',
    'obrigada por assistir',
    'legendas pela comunidade',
    'legendas pela comunidade amara org',
    'legendas pela comunidade amara.org',
    'sous titres réalisés para la communauté d amara org',
    'inscreva se no canal',
    'se inscreva no canal',
    'tchau',
    'tchau tchau',
}

# Regra do próprio Whisper para "isto é silêncio": muita chance de não-fala e decodificação insegura.
NO_SPEECH = 0.6
SILENT_LOGPROB = -1.0
# Texto repetitivo em laço (compressão alta) cai junto com a chance de não-fala ou, no turbo (que dá
# não-fala sempre 0), com fala rápida demais ou uma palavra dominando o texto.
LOOP_COMPRESSION = 2.4
# Ditado de verdade raramente passa de 4 palavras por segundo. Silêncio que virou
# "e-mail, e-mail..." passou de 9.
LOOP_WORDS_PER_SECOND = 6.0
LOOP_MIN_WORDS = 6
LOOP_SAME_WORD = 0.6
# Com -0,5, um "Obrigado." falado de verdade caía junto (-0,504 com a pista do dicionário).
HALLUCINATION_LOGPROB = -0.65
# Cascata: abaixo disto o ditado pode ser refeito com busca maior. Valor ainda provisório.
ESCALATE_LOGPROB = -0.55
ESCALATE_MAX_SECONDS = 90.0
ESCALATE_BEAM = 10


def normalize(word: str) -> str:
    word = unicodedata.normalize('NFC', word).casefold()
    while word and unicodedata.category(word[0])[0] in ('P', 'S'):
        word = word[1:]
    while word and unicodedata.category(word[-1])[0] in ('P', 'S'):
        word = word[:-1]
    return word


def is_hallucination(text: str) -> bool:
    normalized = ' '.join(w for w in (normalize(x) for x in text.replace('-', ' ').split()) if w).strip()
    return normalized in HALLUCINATIONS


def signals(segment) -> dict:
    """Só números do segmento; nunca o texto."""
    return {
        'start': float(getattr(segment, 'start', 0.0) or 0.0),
        'end': float(getattr(segment, 'end', 0.0) or 0.0),
        'avg_logprob': float(getattr(segment, 'avg_logprob', 0.0) or 0.0),
        'no_speech_prob': float(getattr(segment, 'no_speech_prob', 0.0) or 0.0),
        'compression_ratio': float(getattr(segment, 'compression_ratio', 0.0) or 0.0),
    }


def looping(text: str, s: dict) -> bool:
    """Laço inventado: compressão alta e, além disso, rajada impossível de falar ou palavra repetida."""
    if s['compression_ratio'] <= LOOP_COMPRESSION:
        return False
    words = [w for w in (normalize(x) for x in text.split()) if w]
    if len(words) < LOOP_MIN_WORDS:
        return False
    duration = s['end'] - s['start']
    if duration > 0 and len(words) / duration > LOOP_WORDS_PER_SECOND:
        return True
    return max(words.count(w) for w in set(words)) / len(words) >= LOOP_SAME_WORD


def suspicious(segment) -> bool:
    """Segmento a descartar: silêncio pela regra do Whisper, ou frase-legenda com sinal de não-fala."""
    s = signals(segment)
    text = (getattr(segment, 'text', '') or '').strip()
    if not text:
        return True
    if s['no_speech_prob'] > NO_SPEECH and s['avg_logprob'] < SILENT_LOGPROB:
        return True
    if s['no_speech_prob'] > NO_SPEECH and s['compression_ratio'] > LOOP_COMPRESSION:
        return True
    if looping(text, s):
        return True
    # No large-v3-turbo a chance de não-fala vem sempre 0, então a frase-legenda cai pela confiança.
    # Medido: "Obrigado." falado ficou entre -0,24 e -0,50; o inventado a partir de cliques, em -0,69.
    return is_hallucination(text) and s['avg_logprob'] < HALLUCINATION_LOGPROB


def keep(segments: list) -> tuple[list, int]:
    kept = [s for s in segments if not suspicious(s)]
    return kept, len(segments) - len(kept)


def confidence(segments: list) -> dict:
    """Média de logprob ponderada pela duração; vazio devolve sem chaves."""
    rows = [signals(s) for s in segments]
    if not rows:
        return {}
    weights = [max(0.05, r['end'] - r['start']) for r in rows]
    total = sum(weights)
    return {
        'avg_logprob': round(sum(r['avg_logprob'] * w for r, w in zip(rows, weights)) / total, 4),
        'min_logprob': round(min(r['avg_logprob'] for r in rows), 4),
        'no_speech_max': round(max(r['no_speech_prob'] for r in rows), 4),
        'compression_max': round(max(r['compression_ratio'] for r in rows), 4),
    }


# Nunca preferir uma segunda hipótese que troca sinais, números ou negações.
_SENSIVEIS = set(
    """
não nao nunca jamais nem nenhum nenhuma sem nada ninguém tampouco menos mais
zero um uma dois duas três quatro cinco seis sete oito nove dez onze doze treze quatorze
catorze quinze dezesseis dezessete dezoito dezenove vinte trinta quarenta cinquenta
sessenta setenta oitenta noventa cem cento duzentos trezentos quatrocentos quinhentos
seiscentos setecentos oitocentos novecentos mil milhão milhões reais centavos
""".split()
)


def protegidos(texto: str) -> list[str]:
    return [
        p
        for p in re.findall(r'[^\W\d_]+|\d+(?:[.,:/-]\d+)*|[%$+\-]', texto.casefold())
        if p in _SENSIVEIS or p[0].isdigit() or p in '%$+-'
    ]


def segunda_leitura_segura(primeira: list, segunda: list) -> bool:
    a, b = (' '.join(s.text for s in trechos) for trechos in (primeira, segunda))
    return (
        bool(b.strip())
        and protegidos(a) == protegidos(b)
        and abs(len(a.split()) - len(b.split())) <= max(1, len(a.split()) // 6)
    )


def should_escalate(conf: dict, audio_seconds: float, beam_size: int) -> bool:
    return (
        bool(conf)
        and conf['avg_logprob'] < ESCALATE_LOGPROB
        and audio_seconds <= ESCALATE_MAX_SECONDS
        and beam_size < ESCALATE_BEAM
    )
