"""Texto ao vivo no campo: só as decisões (o que apagar, o que digitar, onde corrigir), sem teclas.

O app usa common_prefix e final_plan com intervalos validados em composicao.py. live_step e os
custos servem para comparar caminhos nos testes.
Regra do final: o texto final (áudio inteiro, com VAD) sempre vence, mas entra pelo menor conjunto de trocas de caractere,
para que o que já estava certo na tela não seja apagado nem redigitado.
"""

from __future__ import annotations
from difflib import SequenceMatcher
import re
from .streaming import normalize

LIVE_BACK = 24  # durante a fala, revisão do fim por backspace até este tanto de caracteres
TAIL_PUNCT = '.,;:!?… '
PATCH_LIMIT = 80  # trechos no final; acima disso o caminho antigo (apagar do primeiro diferente)
ARROW_BLOCK = 64  # setas por bloco de SendInput (cada bloco espera 30 ms); a fila do Windows mantém a ordem
BACK_BLOCK = 16


def common_prefix(a: str, b: str) -> int:
    n = 0
    for x, y in zip(a, b):
        if x != y:
            break
        n += 1
    return n


def common_suffix(a: str, b: str) -> int:
    n = 0
    for x, y in zip(reversed(a), reversed(b)):
        if x != y:
            break
        n += 1
    return n


def live_target(stable: str, tentative: str = '') -> str:
    """O que deve estar no campo: confirmado mais o provisório menos a última palavra (a que mais muda),
    sem a pontuação do fim, que muda quando a frase continua."""
    # Reticências da prévia marcam pausa e quase nunca ficam no final: não entram no campo.
    text = re.sub(r'(?:\.\.\.|…)(?=\s|$)', '', stable + ' ' + ' '.join(tentative.split()[:-1]))
    return ' '.join(text.split()).rstrip(TAIL_PUNCT)


def live_step(typed: str, target: str, back: int = LIVE_BACK) -> tuple[int, str] | None:
    """Durante a fala: (caracteres a apagar do fim, texto a digitar) ou None se não há o que fazer.

    Diferença perto do fim (até `back`) é apagada e redigitada. Diferença mais atrás (acento, maiúscula,
    pontuação que a limpeza mudou) fica para o final: alinha por palavra e só continua a fala depois do
    último ponto em comum, sem nunca apagar o que já entrou só porque a hipótese ficou mais curta."""
    if typed.startswith(target):
        return None
    keep = common_prefix(typed, target)
    if len(typed) - keep <= back:
        return len(typed) - keep, target[keep:]
    old, new = typed.split(' '), target.split(' ')
    blocks = [
        m
        for m in SequenceMatcher(
            None, [normalize(w) for w in old], [normalize(w) for w in new], autojunk=False
        ).get_matching_blocks()
        if m.size
    ]
    if not blocks:
        return None
    a, b, size = blocks[-1]
    ia, jb = a + size, b + size
    pa, pb = len(' '.join(old[:ia])), len(' '.join(new[:jb]))
    t_tail, n_tail = typed[pa:], target[pb:]
    k = common_prefix(t_tail, n_tail)
    erase, rest = len(t_tail) - k, n_tail[k:]
    if not rest or erase > back:
        return None
    return erase, rest


def final_ops(typed: str, final: str) -> list[tuple[int, int, str]]:
    """Trocas mínimas (início, fim, texto novo), em posições de `typed`, que levam `typed` a `final`.

    Alinha por palavra (difflib) e, dentro de cada palavra trocada, mantém o começo e o fim iguais:
    "hoje" → "hoje," vira só inserir a vírgula; "nao" → "não" troca só o "a"; "eu" → "Eu" só o "e"."""
    split = lambda x: re.findall(r'\s+|\S+', x)
    a, b = split(typed), split(final)
    at = [0]
    for part in a:
        at.append(at[-1] + len(part))
    ops = []
    for tag, i1, i2, j1, j2 in SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if tag == 'equal':
            continue
        s, e = at[i1], at[i2]
        old, new = typed[s:e], ''.join(b[j1:j2])
        # Dentro do trecho trocado, letra a letra: "especifica" → "específica," troca o "i" e põe a vírgula.
        # Palavra bem diferente ("casa" → "mesa") troca inteira, sem picotar letra por letra.
        sm = SequenceMatcher(None, old, new, autojunk=False)
        if sm.ratio() < 0.5:
            p = common_prefix(old, new)
            q = common_suffix(old[p:], new[p:])
            ops.append((s + p, e - q, new[p : len(new) - q]))
            continue
        for t2, a1, a2, b1, b2 in sm.get_opcodes():
            if t2 != 'equal':
                ops.append((s + a1, s + a2, new[b1:b2]))
    return ops


def apply_ops(typed: str, ops) -> str:
    for start, end, new in reversed(ops):
        typed = typed[:start] + new + typed[end:]
    return typed


def patch_cost(typed: str, ops, arrow_block: int = ARROW_BLOCK) -> dict:
    """Teclas e tempo estimado para aplicar `ops` andando do fim para o começo e voltando ao fim."""
    if not ops:
        return {'arrows': 0, 'backspaces': 0, 'chars': 0, 'blocks': 0, 'seconds': 0.0}
    cur = len(typed)
    arrows = blocks = 0
    final_len = len(typed)
    for start, end, new in reversed(ops):
        arrows += cur - end
        blocks += -(-(cur - end) // arrow_block)
        blocks += -(-(end - start) // BACK_BLOCK)
        cur = start + len(new)
        final_len += len(new) - (end - start)
    back = final_len - cur
    arrows += back
    blocks += -(-back // arrow_block)
    bs = sum(e - s for s, e, _ in ops)
    chars = sum(len(n) for _, _, n in ops)
    return {
        'arrows': arrows,
        'backspaces': bs,
        'chars': chars,
        'blocks': blocks,
        'seconds': round(blocks * 0.03, 3),
    }


def retype_cost(typed: str, final: str) -> dict:
    keep = common_prefix(typed, final)
    bs = len(typed) - keep
    return {
        'arrows': 0,
        'backspaces': bs,
        'chars': len(final) - keep,
        'blocks': -(-bs // BACK_BLOCK),
        'seconds': round(-(-bs // BACK_BLOCK) * 0.03, 3),
    }


def correct_erased(typed: str, final: str, ops) -> int:
    """Caracteres apagados que já estavam certos: apagados menos o mínimo que precisava sair."""
    need = sum(e - s for s, e, _ in final_ops(typed, final))
    return sum(e - s for s, e, _ in ops) - need


WASTE = 6  # caracteres certos que o caminho "apagar do primeiro diferente" pode refazer sem setas


def final_plan(typed: str, final: str) -> tuple[str, object]:
    """Como levar o campo de `typed` a `final`:
    ('fim', (apagar, digitar)) quando apagar do primeiro caractere diferente refaz no máximo WASTE caracteres
    que já estavam certos (sem setas); ('trechos', ops) para corrigir no lugar só o que está errado;
    ('refazer', (apagar, digitar)) só quando os trechos passam de PATCH_LIMIT."""
    keep = common_prefix(typed, final)
    extra = len(typed) - keep
    if not extra:
        return 'fim', (0, final[keep:])
    ops = final_ops(typed, final)
    if extra - sum(e - s for s, e, _ in ops) <= WASTE:
        return 'fim', (extra, final[keep:])
    if len(ops) <= PATCH_LIMIT:
        return 'trechos', ops
    return 'refazer', (extra, final[keep:])
