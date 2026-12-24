"""Aprende com as correções feitas à mão no texto colado.

Depois de colar, o app acompanha o mesmo campo por alguns minutos (ver app.py). Quando a pessoa
troca palavras do ditado, este módulo separa:

- erro de transcrição: palavra trocada por outra de som ou grafia parecida ("Figeira" para
  "Figueira"). Vira grafia alternativa no dicionário, que corrige os próximos ditados e entra
  na pista do modelo;
- mudança de ideia: frase reescrita, trecho apagado ou acrescentado. É ignorada.

A mesma correção vista duas vezes entra sozinha; vista uma vez fica pendente para a pessoa
aprovar. O que ela desfaz nunca volta. Só as palavras trocadas são guardadas, nunca a
mensagem inteira.
"""

from __future__ import annotations
import datetime as dt
import difflib
import json
from pathlib import Path
import threading

from .core import atomic_json, home_dir, private_dir
from .quality import protegidos
from .dictionary import Dictionary, DictionaryError, VARIANTS_MAX, fold, is_protected, words_of

AUTO_AFTER = 2  # vezes que a mesma correção precisa aparecer para entrar sozinha
SIMILAR = 0.55  # semelhança mínima (sem acento e sem caixa) para contar como erro de transcrição
MAX_WORDS = 3  # trecho trocado maior que isso é reescrita, não erro de uma palavra
MATCH_MIN = 0.6  # parte do ditado que precisa continuar no campo para a leitura valer
ITEMS_MAX = 300


def _now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec='seconds')


def similarity(a: str, b: str) -> float:
    return difflib.SequenceMatcher(a=fold(a), b=fold(b), autojunk=False).ratio()


def locate(inserted: str, field: str) -> tuple[list[str], list[str], float]:
    """Acha o ditado dentro do campo (que pode ter outro texto antes e depois).
    Devolve as palavras do ditado, as palavras do trecho correspondente no campo e quanto do ditado ficou."""
    a, b = words_of(inserted), words_of(field)
    if not a or not b:
        return a, [], 0.0
    fa, fb = [fold(w) for w in a], [fold(w) for w in b]
    blocks = [m for m in difflib.SequenceMatcher(a=fa, b=fb, autojunk=False).get_matching_blocks() if m.size]
    kept = sum(m.size for m in blocks)
    if not blocks:
        return a, [], 0.0
    first, last = blocks[0], blocks[-1]
    # Estende o trecho até as pontas do ditado, sem engolir o texto que já estava no campo.
    start = max(0, first.b - first.a)
    end = min(len(b), last.b + last.size + (len(a) - last.a - last.size))
    return a, b[start:end], kept / len(a)


def extract_edits(inserted: str, field: str) -> list[tuple[str, str]]:
    """Trocas de palavra entre o que foi colado e o que está no campo agora: [(antes, depois)]."""
    a, b, kept = locate(inserted, field)
    if kept < MATCH_MIN:
        return []
    fa, fb = [fold(w) for w in a], [fold(w) for w in b]
    ops = difflib.SequenceMatcher(a=fa, b=fb, autojunk=False).get_opcodes()
    found: list[tuple[str, str]] = []
    for n, (op, i1, i2, j1, j2) in enumerate(ops):
        if op == 'equal':
            # Mesma palavra sem acento: "Joao" virou "João" é correção de grafia.
            for x, y in zip(a[i1:i2], b[j1:j2]):
                if x != y and x.lower() != y.lower():
                    found.append((x, y))
            continue
        if op != 'replace' or i2 - i1 > MAX_WORDS or j2 - j1 > MAX_WORDS:
            continue
        anchored_before = n > 0 and ops[n - 1][0] == 'equal'
        anchored_after = n + 1 < len(ops) and ops[n + 1][0] == 'equal'
        # Na ponta do ditado só vale troca do mesmo tamanho, para não pegar texto vizinho.
        if not (anchored_before and anchored_after) and (i2 - i1) != (j2 - j1):
            continue
        found.append((' '.join(a[i1:i2]), ' '.join(b[j1:j2])))
    return found


def classify(old: str, new: str) -> str:
    """'erro' (o modelo ouviu errado) ou 'mudanca' (a pessoa mudou o que queria dizer)."""
    if not old or not new or fold(old) == fold(new) and old.lower() == new.lower():
        return 'mudanca'
    if fold(old) == fold(new):
        return 'erro'  # só acento
    if protegidos(old) or protegidos(new):
        return 'mudanca'
    return 'erro' if similarity(old, new) >= SIMILAR else 'mudanca'


class Learner:
    """Registro do que foi aprendido em data/aprendizado.json e aplicação no dicionário."""

    def __init__(self, dictionary: Dictionary, root: Path | None = None) -> None:
        self.dictionary = dictionary
        self.path = private_dir(root or home_dir()) / 'aprendizado.json'
        self.lock = threading.RLock()

    def _state(self) -> dict:
        try:
            data = json.loads(self.path.read_text(encoding='utf-8'))
            return {
                'items': [x for x in data.get('items', []) if isinstance(x, dict)],
                'mudancas': int(data.get('mudancas', 0)),
            }
        except (OSError, ValueError, TypeError, AttributeError):
            return {'items': [], 'mudancas': 0}

    def _save(self, state: dict) -> None:
        # Sem espaço: cai primeiro o que foi recusado, depois os pendentes mais antigos.
        order = {'recusado': 0, 'pendente': 1, 'aprendido': 2}
        items = sorted(state['items'], key=lambda x: (order.get(x.get('status'), 1), x.get('last', '')))
        state['items'] = items[-ITEMS_MAX:]
        atomic_json(self.path, state)

    def items(self) -> list[dict]:
        with self.lock:
            rows = self._state()['items']
        rows.sort(key=lambda x: x.get('last', ''), reverse=True)
        return rows

    def summary(self) -> dict:
        state = self._state()
        count = lambda s: sum(1 for x in state['items'] if x.get('status') == s)
        return {'aprendido': count('aprendido'), 'pendente': count('pendente'), 'mudancas': state['mudancas']}

    def observe(self, inserted: str, field: str) -> list[dict]:
        """Registra as correções de um ditado; devolve o que entrou no dicionário agora."""
        edits = extract_edits(inserted, field)
        if not edits:
            return []
        learned: list[dict] = []
        with self.lock:
            state = self._state()
            now = _now()
            # Duas ocorrências na mesma mensagem representam uma decisão, não duas.
            vistos = set()
            for old, new in edits:
                chave = (old.casefold(), new.casefold())
                if chave in vistos:
                    continue
                vistos.add(chave)
                if classify(old, new) != 'erro' or is_protected(new):
                    state['mudancas'] += 1
                    continue
                key = (fold(old), fold(new))
                row = next(
                    (
                        x
                        for x in state['items']
                        if (fold(x['old']), fold(x['new'])) == key and x['old'].lower() == old.lower()
                    ),
                    None,
                )
                if row is None:
                    row = {'old': old, 'new': new, 'seen': 0, 'status': 'pendente', 'first': now}
                    state['items'].append(row)
                row['seen'] = int(row.get('seen', 0)) + 1
                row['last'] = now
                row['new'] = new
                # Correções conflitantes precisam de escolha, não de uma corrida até a 2ª edição.
                ambigua = any(
                    x['status'] != 'recusado' and fold(x['old']) == fold(old) and fold(x['new']) != fold(new)
                    for x in state['items']
                )
                if (
                    row['status'] == 'pendente'
                    and row['seen'] >= AUTO_AFTER
                    and not ambigua
                    and self._apply(row)
                ):
                    learned.append(dict(row))
            self._save(state)
        return learned

    def _apply(self, row: dict) -> bool:
        """Põe a correção no dicionário. Palavra comum no lugar errado só ensina o termo, sem trocar."""
        old, new = row['old'], row['new']
        if protegidos(old) or protegidos(new) or is_protected(new):
            return False
        d = self.dictionary
        variant = old if not is_protected(old) and fold(old) != fold(new) else ''
        try:
            owner = d.find(new)
            if variant and (d.find(variant) or d.owner_of_variant(variant)):
                variant = ''
            if owner is None:
                if d.owner_of_variant(new):
                    return False
                created = d.add(new, [variant] if variant else [], origin='aprendido')
                row.update(status='aprendido', term_id=created.id, created_term=True, variant=variant)
                return True
            if variant and len(owner.variants) < VARIANTS_MAX:
                d.update(owner.id, owner.term, owner.variants + [variant])
            row.update(status='aprendido', term_id=owner.id, created_term=False, variant=variant)
            return True
        except DictionaryError:
            return False

    def approve(self, old: str, new: str) -> bool:
        with self.lock:
            state = self._state()
            row = self._find(state, old, new)
            ok = bool(row) and row.get('status') != 'aprendido' and self._apply(row)
            if ok:
                row['last'] = _now()
                self._save(state)
            return ok

    def undo(self, old: str, new: str) -> None:
        """Tira do dicionário o que foi aprendido e não deixa a correção voltar."""
        with self.lock:
            state = self._state()
            row = self._find(state, old, new)
            if row is None:
                return
            if row.get('status') == 'aprendido':
                d = self.dictionary
                try:
                    term = d.get(row.get('term_id', ''))
                    rest = [v for v in term.variants if fold(v) != fold(row.get('variant') or '\0')]
                    if (
                        row.get('created_term')
                        and term.origin == 'aprendido'
                        and not rest
                        and not term.favorite
                    ):
                        d.delete(term.id)
                    elif len(rest) != len(term.variants):
                        d.update(term.id, term.term, rest)
                except DictionaryError:
                    pass
            row['status'] = 'recusado'
            row['last'] = _now()
            self._save(state)

    @staticmethod
    def _find(state: dict, old: str, new: str) -> dict | None:
        return next((x for x in state['items'] if x['old'] == old and x['new'] == new), None)
