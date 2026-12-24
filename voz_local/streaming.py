"""LocalAgreement-2 visual, sem Qt ou inserção no campo de destino."""

from __future__ import annotations
import unicodedata


def normalize(word: str) -> str:
    word = unicodedata.normalize('NFC', word).casefold()
    while word and unicodedata.category(word[0])[0] in ('P', 'S'):
        word = word[1:]
    while word and unicodedata.category(word[-1])[0] in ('P', 'S'):
        word = word[:-1]
    return word


def agree(previous: list[str], current: list[str]) -> int:
    count = 0
    for a, b in zip(previous, current):
        if normalize(a) != normalize(b):
            break
        count += 1
    return count


from .quality import is_hallucination  # mesma lista da prévia e do final


def preview_text(text: str) -> str:
    text = text.replace('[BLANK_AUDIO]', '').replace('[SILENCE]', '').strip()
    return '' if is_hallucination(text) else text.strip()


def cut_loop(words: list[str]) -> list[str]:
    """Corta a hipótese no começo de um laço do Whisper (o mesmo trecho de 2 a 8 palavras três vezes
    seguidas, ou a mesma palavra quatro vezes), mantendo a primeira cópia. O final já descarta esses
    segmentos (quality.keep); sem isto a prévia confirmava o laço e o texto ao vivo travava nele."""
    norm = [normalize(w) for w in words]
    n = len(norm)
    for i in range(n):
        for k in range(1, 9):
            times = 4 if k == 1 else 3
            if i + k * times > n:
                break
            if all(norm[i + r * k : i + (r + 1) * k] == norm[i : i + k] for r in range(1, times)):
                return words[: i + k]
    return words


class StreamingPreview:
    """Congela palavras confirmadas; hipóteses vazias ou revisões não as reescrevem.

    window_start identifica o começo em segundos da janela de até 20 s.
    Ao deslocar a janela, reconcilia a sobreposição pelo maior sufixo confirmado
    que aparece no início da hipótese. O restante confirmado fica congelado.
    Sem timestamps no ASR, essa divisão é lexical; o final usa o áudio inteiro.
    """

    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self._committed: list[str] = []
        self._previous: list[str] = []
        self._tentative: list[str] = []
        self._in_window = 0
        self._window_start = 0.0
        self.frozen_count = 0
        self._verify = False

    @property
    def stable(self) -> str:
        return ' '.join(self._committed)

    @property
    def in_window(self) -> int:
        return self._in_window

    def cut(self, dropped: int, window_start: float) -> bool:
        """Avança a janela para depois de `dropped` palavras já confirmadas (corte num fim de segmento).
        A próxima hipótese começa nesse ponto; a conta é conferida contra ela em feed."""
        if dropped <= 0 or dropped > self._in_window or window_start <= self._window_start:
            return False
        self._in_window -= dropped
        self._window_start = window_start
        self.frozen_count = len(self._committed) - self._in_window
        self._verify = True
        return True

    @property
    def tentative(self) -> str:
        return ' '.join(self._tentative)

    def feed(self, text: str, *, window_start: float = 0.0) -> None:
        if window_start < self._window_start:
            raise ValueError('A janela não pode voltar no tempo.')
        words = cut_loop(preview_text(text).split())
        if not words:
            self._previous = []
            self._tentative = []
            return
        if window_start > self._window_start:
            # Janela deslizou sem corte marcado: procura onde o fim do confirmado aparece na hipótese.
            # A primeira palavra costuma vir cortada, então o trecho pode começar depois dela.
            overlap = 0
            least = min(3, len(self._committed))
            for n in range(min(len(self._committed), len(words)), least - 1 if least else 0, -1):
                hit = next(
                    (
                        j
                        for j in range(len(words), n - 1, -1)
                        if agree(self._committed[-n:], words[j - n : j]) == n
                    ),
                    0,
                )
                if hit:
                    overlap = hit
                    break
            self._in_window = overlap
            self.frozen_count = len(self._committed) - min(overlap, len(self._committed))
            if not overlap:
                self._previous = []
            self._window_start = window_start
            self._verify = False
        elif self._verify:
            self._verify = False
            n = min(self._in_window, 4)
            if n:
                for d in (0, -1, 1, -2, 2):
                    k = self._in_window + d
                    if n <= k <= len(words) and agree(self._committed[-n:], words[k - n : k]) == n:
                        self._in_window = k
                        break
        remaining = words[self._in_window :]
        count = agree(self._previous, remaining)
        self._committed.extend(remaining[:count])
        self._in_window += count
        self._tentative = remaining[count:]
        self._previous = self._tentative.copy()


class PhrasePreview(StreamingPreview):
    """Só o áudio já retirado da janela é imutável. Mesmo duas hipóteses
    consecutivas podem errar a mesma palavra antes de ouvir o resto da frase.
    """

    def feed(self, text: str, *, window_start: float = 0.0, pause=None) -> None:
        if window_start < self._window_start:
            raise ValueError('A janela não pode voltar no tempo.')
        words = cut_loop(preview_text(text).split())
        if not words:
            return  # silêncio entre frases, manter a última hipótese visível
        if window_start > self._window_start:
            # Deslizamento forçado aos 28 s sem corte natural. Só a parte
            # anterior à sobreposição sai da janela.
            previous = self._committed + self._tentative
            overlap = 0
            for n in range(min(len(previous) - self.frozen_count, len(words)), 1, -1):
                if agree(previous[-n:], words[:n]) == n:
                    overlap = n
                    break
            if not overlap:
                # O começo de uma palavra pode ter sido cortado.
                for n in range(min(len(previous) - self.frozen_count, len(words) - 1), 1, -1):
                    if agree(previous[-n:], words[1 : n + 1]) == n:
                        overlap = n
                        words = words[1:]
                        break
            if not overlap:
                # Não inventar uma emenda nem repetir a janela inteira.
                # A transcrição final ainda usa todo o áudio.
                return
            self.frozen_count = len(previous) - overlap
            self._committed = previous
            self._tentative = []
            self._window_start = window_start
        prefix = self._committed[: self.frozen_count]
        last = self._committed[self.frozen_count :] + self._tentative
        confirmed = agree(last, words)
        self._committed = prefix + words[:confirmed]
        self._tentative = words[confirmed:]
        self._in_window = confirmed
        if pause:
            offset, count = pause
            if 0 < count <= len(words) and offset > 0:
                self._committed = prefix + words[:count]
                self._tentative = words[count:]
                self._in_window = 0
                self.frozen_count = len(self._committed)
                self._window_start = window_start + offset

    @property
    def start(self):
        return self._window_start


def cut_point(cuts, length: float, text: str, in_window: int):
    """Onde a janela da prévia pode avançar: (segundos desde o começo da janela, palavras descartadas) ou None.

    Só no fim de um segmento cujas palavras já estão todas confirmadas, com janela de 8 s ou mais e o corte
    entre 3 s do começo e 2 s antes do fim. É o que mantém a prévia rápida em fala longa."""
    if not cuts or length < 8 or sum(n for _, n in cuts) != len(preview_text(text).split()):
        return None
    total = 0
    best = None
    for end, n in cuts:
        total += n
        if total <= in_window and 3 <= end <= length - 2:
            best = (end, total)
    return best
