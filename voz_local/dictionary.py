"""Dicionário pessoal local: pista ao Whisper e correções conservadoras no texto final.

Nada entra sozinho. Termos entram por ação da pessoa (adicionar, importar arquivo
local ou aceitar uma sugestão). O ditado só anota grafias parecidas com termos já
cadastrados (sugestoes-grafia.json) para ela aprovar ou descartar. As correções só
trocam grafias cadastradas, acertam maiúsculas/acentos do próprio termo e juntam ou
separam termos compostos.
"""

from __future__ import annotations

import csv
import datetime as dt
import difflib
import io
import json
import math
import re
import threading
import unicodedata
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from .core import atomic_json, home_dir, private_dir

LIMIT = 1000
TERM_MAX = 80
VARIANTS_MAX = 20
ORIGINS = ('manual', 'importado', 'sugerido', 'aprendido')
SORTS = {'az': 'A a Z', 'recent': 'Mais recentes', 'used': 'Mais usados', 'favorites': 'Favoritos primeiro'}
# faster-whisper mantém só os últimos 223 tokens da pista; a margem evita corte no começo.
HINT_TOKENS = 200
# Grafia parecida: mesma inicial, mesmo número de palavras e semelhança de letras a partir disto.
NEAR_RATIO = 0.8
PENDING_MAX = 100

NEGATIONS = frozenset('não nao nunca nem jamais nada ninguém ninguem nenhum nenhuma tampouco sem'.split())


def fold(text: str) -> str:
    """Comparação sem caixa e sem acento; a grafia salva continua intacta."""
    text = unicodedata.normalize('NFD', text)
    text = ''.join(c for c in text if not unicodedata.combining(c))
    return unicodedata.normalize('NFC', text).casefold()


# Palavras frequentes do português. Nenhuma correção automática as altera; também
# não podem ser cadastradas sozinhas como grafia alternativa. Guardadas sem acento, como fold() compara.
COMMON = frozenset(
    fold(palavra)
    for palavra in """
a à ao aos as às o os um uma uns umas de do da dos das no na nos nas em num numa por pelo pela pelos pelas
para pra pro com sem sob sobre entre até após ante contra desde perante e ou mas porém pois que se como
quando onde porque porquê quanto quanta quantos quantas qual quais quem cujo cuja então logo também ainda
já só sempre nunca talvez sim não muito muita muitos muitas pouco pouca poucos poucas mais menos tão tanto
tanta todo toda todos todas tudo nada algo alguém ninguém cada outro outra outros outras mesmo mesma
eu tu ele ela nós vós eles elas você vocês me te se nos vos lhe lhes meu minha meus minhas teu tua seu sua
seus suas nosso nossa nossos nossas dele dela deles delas isso isto aquilo esse essa esses essas este esta
estes estas aquele aquela aqueles aquelas aqui aí ali lá cá agora hoje ontem amanhã cedo tarde noite dia
dias semana semanas mês meses ano anos hora horas minuto minutos segundo segundos vez vezes tempo
ser sou é são era eram foi foram será serão seria sendo sido estar estou está estão estava estavam esteve
ter tenho tem têm tinha tinham teve tiveram terá haver há havia houve fazer faço faz fazem fez fizeram
feito ir vou vai vão ia foi indo vir venho vem vêm veio poder posso pode podem podia pôde dizer digo diz
disse dito dar dou dá deu dado ver vejo vê viu visto saber sei sabe sabia querer quero quer queria
ficar fico fica ficou deixar deixa deixou passar passa passou chegar chega chegou falar falo fala falou
pensar acho acha achei olhar precisar preciso precisa usar uso usa mandar mando manda mandou enviar envio
envia enviou colocar coloca pegar pega levar leva trazer traz voltar volta começar começa continuar
bom boa bons boas mau má melhor pior grande grandes pequeno pequena novo nova novos novas velho velha
primeiro primeira último última próximo próxima certo certa errado errada claro possível importante
caso casa coisa coisas forma parte lado lugar ponto pontos meta metas canal canais conta contas plano
planos projeto projetos cliente clientes empresa empresas pessoa pessoas gente grupo trabalho reunião
reuniões proposta propostas valor valores preço preços custo custos dinheiro real reais mil milhão
número números nome nomes texto mensagem mensagens contato contatos email site página páginas campanha
campanhas anúncio anúncios resultado resultados dado dados relatório relatórios problema problemas
questão pergunta resposta ideia exemplo modelo modelos teste testes sistema serviço serviços produto
produtos venda vendas mercado área equipe time agência marca conteúdo conteúdos vídeo vídeos foto fotos
rede redes link links arquivo arquivos pasta tela app aplicativo conta assinatura cartão pagamento
segunda terça quarta quinta sexta sábado domingo janeiro fevereiro março abril maio junho julho agosto
setembro outubro novembro dezembro
um dois duas três quatro cinco seis sete oito nove dez onze doze vinte trinta cem cento mil
obrigado obrigada olá oi tchau beleza ok okay legal ótimo ótima perfeito pronto pronta assim aqui
porque enquanto depois antes durante agora acima abaixo dentro fora perto longe junto
vamos vai fazer ver falar mandar ligar marcar confirmar pagar comprar vender fechar abrir
saúde médico médica clínica consulta paciente pacientes doutor doutora
cadeira mesa porta janela carro rua cidade estado país mundo vida família filho filha pai mãe
contrato prazo entrega tarefa tarefas lista listas nota notas história histórias
""".split()
)

_WORD = re.compile(r"[^\W_]+(?:['’][^\W_]+)*", re.UNICODE)
_JOINERS = re.compile(r'[ \t]*-?[ \t]*\Z|[ \t]+\Z')


def words_of(text: str) -> list[str]:
    return [m.group(0) for m in _WORD.finditer(text)]


def _now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec='seconds')


def _clean(value: str) -> str:
    return re.sub(r'\s+', ' ', unicodedata.normalize('NFC', str(value or ''))).strip()


def _nome_no_contexto(text: str, start: int, end: int, alvo: str) -> bool:
    """Uma forma ambígua exige indício na própria expressão, inclusive no dicionário antigo."""
    esquerda = fold(text[max(0, start - 65) : start])
    direita = fold(text[end : end + 65])
    if esquerda.endswith(('@', '/', '.', '_', '-')) or direita.startswith(('@', '/', '_', '-')):
        return False
    if re.search(r'\b(?:google|aws|azure|adobe|creative|icloud|microsoft|oracle|dev|fin)\s*$', esquerda):
        return False
    if alvo == 'claude':
        return bool(
            re.match(r'\s+(?:(?:com\s+(?:o\s+)?)?(?:opus|sonnet|haiku)|code|desktop|da anthropic)\b', direita)
            or (
                re.search(r'\b(?:opus|sonnet|haiku|codex)\s+(?:e|ou|com|do)\s+(?:o\s+)?$', esquerda)
                and not re.match(r'\s+(?:computing|storage|run|functions|server)\b', direita)
            )
        )
    if alvo == 'opus':
        return bool(
            re.match(r'\s+(?:versao\s+)?(?:\d+[.,]\d+\b|cinco ponto seis\b)', direita)
            or re.search(r'\b(?:claude|anthropic)\s+$', esquerda)
        )
    return False


def is_protected(text: str) -> bool:
    """Palavra comum, negação ou número sozinho nunca vira grafia alternativa."""
    parts = [fold(w) for w in words_of(text)]
    if not parts:
        return True
    if any(ch.isdigit() for ch in text):
        return True
    if any(p in NEGATIONS for p in parts):
        return True
    return len(parts) == 1 and (parts[0] in COMMON or parts[0] == 'atras' or len(parts[0]) < 3)


def levenshtein1(a: str, b: str) -> bool:
    """Distância de edição exatamente 1 (troca, inclusão ou remoção)."""
    if a == b or abs(len(a) - len(b)) > 1:
        return False
    if len(a) > len(b):
        a, b = b, a
    i = j = diffs = 0
    while i < len(a) and j < len(b):
        if a[i] == b[j]:
            i += 1
            j += 1
            continue
        diffs += 1
        if diffs > 1:
            return False
        if len(a) == len(b):
            i += 1
        j += 1
    return diffs + (len(b) - j) + (len(a) - i) == 1


@dataclass
class Term:
    term: str
    variants: list[str] = field(default_factory=list)
    favorite: bool = False
    origin: str = 'manual'
    uses: int = 0
    created: str = field(default_factory=_now)
    updated: str = ''
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])

    def as_dict(self) -> dict:
        return {
            'id': self.id,
            'term': self.term,
            'variants': list(self.variants),
            'favorite': self.favorite,
            'origin': self.origin,
            'uses': self.uses,
            'created': self.created,
            'updated': self.updated or self.created,
        }


@dataclass
class Suggestion:
    term: str
    variant: str = ''

    @property
    def label(self) -> str:
        return (
            f'Adicionar “{self.term}”'
            + (f' (corrige “{self.variant}”)' if self.variant else '')
            + ' ao dicionário?'
        )


@dataclass
class ImportPlan:
    new: list[Term] = field(default_factory=list)
    merge: list[tuple[str, list[str]]] = field(default_factory=list)  # (id existente, grafias novas)
    duplicates: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    def summary(self) -> str:
        return (
            f'{len(self.new)} novos, {len(self.merge)} com grafias novas, '
            f'{len(self.duplicates)} já existentes, {len(self.errors)} com erro'
        )


class DictionaryError(ValueError):
    pass


class Dictionary:
    """Persistência atômica em data/dicionario.json, limite de 1.000 termos."""

    def __init__(self, root: Path | None = None) -> None:
        self.root = private_dir(root or home_dir())
        self.path = self.root / 'dicionario.json'
        self.lock = threading.RLock()
        self.terms: list[Term] = []
        self.migrated = False
        self.load_error = ''
        self._index_cache = None
        self.load()

    # Persistência -----------------------------------------------------------------
    def load(self) -> None:
        with self.lock:
            self.terms = []
            self.load_error = ''
            if not self.path.exists():
                return
            try:
                data = json.loads(self.path.read_text(encoding='utf-8'))
                self.migrated = bool(data.get('migrated_settings_vocabulary'))
                for row in data.get('terms', []):
                    t = Term(
                        term=_clean(row['term']),
                        variants=[_clean(v) for v in row.get('variants', []) if _clean(v)],
                        favorite=bool(row.get('favorite')),
                        origin=row.get('origin') if row.get('origin') in ORIGINS else 'manual',
                        uses=max(0, int(row.get('uses', 0))),
                        created=str(row.get('created') or _now()),
                        updated=str(row.get('updated') or ''),
                        id=str(row.get('id') or uuid.uuid4().hex[:12]),
                    )
                    if t.term:
                        self.terms.append(t)
            except Exception as exc:
                # Arquivo preservado; gravações ficam bloqueadas para não perder o original.
                self.terms = []
                self.load_error = 'Dicionário ilegível, preservado sem alteração: ' + type(exc).__name__
            self._index_cache = None

    def save(self) -> None:
        with self.lock:
            if self.load_error:
                raise DictionaryError(self.load_error)
            atomic_json(
                self.path,
                {
                    'schema': 1,
                    'migrated_settings_vocabulary': self.migrated,
                    'terms': [t.as_dict() for t in self.terms],
                },
            )
            self._index_cache = None

    def migrate_from_settings(self, vocabulary: list[str]) -> int:
        """Primeira abertura: copia settings.vocabulary sem apagar nada de lá."""
        with self.lock:
            if self.migrated or self.load_error:
                return 0
            added = 0
            for word in vocabulary:
                word = _clean(word)
                if not word or self.find(word) or len(self.terms) >= LIMIT:
                    continue
                self.terms.append(Term(term=word[:TERM_MAX], origin='importado'))
                added += 1
            self.migrated = True
            self.save()
            return added

    # Consulta ---------------------------------------------------------------------
    def find(self, text: str) -> Term | None:
        key = fold(_clean(text))
        return next((t for t in self.terms if fold(t.term) == key), None)

    def get(self, term_id: str) -> Term:
        for t in self.terms:
            if t.id == term_id:
                return t
        raise DictionaryError('Termo não encontrado.')

    def owner_of_variant(self, text: str) -> Term | None:
        key = fold(_clean(text))
        return next((t for t in self.terms if any(fold(v) == key for v in t.variants)), None)

    def listing(self, query: str = '', sort: str = 'az') -> list[Term]:
        q = fold(_clean(query))
        rows = [t for t in self.terms if not q or q in fold(t.term) or any(q in fold(v) for v in t.variants)]
        az = lambda t: fold(t.term)
        if sort == 'recent':
            rows.sort(key=lambda t: (t.updated or t.created, az(t)), reverse=True)
        elif sort == 'used':
            rows.sort(key=lambda t: (-t.uses, az(t)))
        elif sort == 'favorites':
            rows.sort(key=lambda t: (not t.favorite, az(t)))
        else:
            rows.sort(key=az)
        return rows

    # Edição -----------------------------------------------------------------------
    def _validate(self, term: str, variants: list[str], ignore: Term | None = None) -> tuple[str, list[str]]:
        term = _clean(term)
        if not term:
            raise DictionaryError('Escreva o termo.')
        if len(term) > TERM_MAX:
            raise DictionaryError(f'Termo com mais de {TERM_MAX} caracteres.')
        if '\n' in term or ';' in term:
            raise DictionaryError('O termo deve ocupar uma linha, sem ponto e vírgula.')
        existing = self.find(term)
        if existing is not None and existing is not ignore:
            raise DictionaryError(f'“{existing.term}” já está no dicionário.')
        owner = self.owner_of_variant(term)
        if owner is not None and owner is not ignore:
            raise DictionaryError(f'“{term}” já é grafia alternativa de “{owner.term}”.')
        clean: list[str] = []
        for v in variants:
            v = _clean(v)
            if not v or fold(v) == fold(term) or any(fold(v) == fold(x) for x in clean):
                continue
            if len(v) > TERM_MAX:
                raise DictionaryError(f'Grafia alternativa com mais de {TERM_MAX} caracteres.')
            if is_protected(v):
                raise DictionaryError(
                    f'“{v}” é palavra comum, negação ou número; não pode ser grafia alternativa.'
                )
            other = self.find(v)
            if other is not None and other is not ignore:
                raise DictionaryError(f'“{v}” já é um termo do dicionário.')
            owner = self.owner_of_variant(v)
            if owner is not None and owner is not ignore:
                raise DictionaryError(f'“{v}” já é grafia alternativa de “{owner.term}”.')
            clean.append(v)
        if len(clean) > VARIANTS_MAX:
            raise DictionaryError(f'Use até {VARIANTS_MAX} grafias alternativas por termo.')
        return term, clean

    def add(
        self, term: str, variants: list[str] | tuple = (), favorite: bool = False, origin: str = 'manual'
    ) -> Term:
        with self.lock:
            if len(self.terms) >= LIMIT:
                raise DictionaryError(f'Limite de {LIMIT} termos atingido. Exclua algum antes de adicionar.')
            term, clean = self._validate(term, list(variants))
            t = Term(
                term=term,
                variants=clean,
                favorite=bool(favorite),
                origin=origin if origin in ORIGINS else 'manual',
            )
            self.terms.append(t)
            self.save()
            return t

    def update(self, term_id: str, term: str, variants: list[str], favorite: bool | None = None) -> Term:
        with self.lock:
            t = self.get(term_id)
            term, clean = self._validate(term, variants, ignore=t)
            t.term, t.variants = term, clean
            if favorite is not None:
                t.favorite = bool(favorite)
            t.updated = _now()
            self.save()
            return t

    def delete(self, term_id: str) -> None:
        with self.lock:
            t = self.get(term_id)
            self.terms.remove(t)
            self.save()

    def toggle_favorite(self, term_id: str) -> Term:
        with self.lock:
            t = self.get(term_id)
            t.favorite = not t.favorite
            t.updated = _now()
            self.save()
            return t

    # Pista para o Whisper ---------------------------------------------------------
    def hint_terms(
        self, budget_tokens: int = HINT_TOKENS, count_tokens: Callable[[str], int] | None = None
    ) -> list[str]:
        """Favoritos, depois mais usados, até caber; o resto não entra."""
        count = count_tokens or estimate_tokens
        with self.lock:
            ranked = sorted(self.terms, key=lambda t: (not t.favorite, -t.uses, fold(t.term)))
        chosen: list[str] = []
        for t in ranked:
            candidate = ', '.join(chosen + [t.term])
            if count(candidate) <= budget_tokens:
                chosen.append(t.term)
        return chosen

    def hint(self, budget_tokens: int = HINT_TOKENS, count_tokens: Callable[[str], int] | None = None) -> str:
        return ', '.join(self.hint_terms(budget_tokens, count_tokens))

    # Correções --------------------------------------------------------------------
    def _index(self):
        if self._index_cache is not None:
            return self._index_cache
        exact: dict[tuple[str, ...], tuple[Term, bool]] = {}
        joined: dict[str, Term] = {}
        single: dict[str, Term] = {}
        longest = 1
        for t in self.terms:
            parts = tuple(fold(w) for w in words_of(t.term))
            if not parts:
                continue
            exact.setdefault(parts, (t, False))
            longest = max(longest, len(parts))
            for v in t.variants:
                vp = tuple(fold(w) for w in words_of(v))
                if vp:
                    exact[vp] = (t, True)
                    longest = max(longest, len(vp))
            flat = ''.join(parts)
            if len(flat) >= 6 and not any(ch.isdigit() for ch in flat):
                joined.setdefault(flat, t)
            if len(parts) == 1 and len(parts[0]) >= 6 and parts[0] not in COMMON:
                single.setdefault(parts[0], t)
        # Ops é uma interjeição. Só interpretar como Opus diante de uma versão ou marca.
        if ('opus',) in exact and not exact[('opus',)][1]:
            exact.setdefault(('ops',), (exact[('opus',)][0], True))
        self._index_cache = (exact, joined, single, longest)
        return self._index_cache

    def correct(
        self, text: str, *, fuzzy: bool = False, count: bool = True
    ) -> tuple[str, list[tuple[str, str]]]:
        """Uma passagem da esquerda para a direita; o resultado de uma troca não é reprocessado."""
        with self.lock:
            if not text or not self.terms:
                return text, []
            exact, joined, single, longest = self._index()
            tokens = list(_WORD.finditer(text))
            out: list[str] = []
            changes: list[tuple[str, str]] = []
            used: dict[str, int] = {}
            cursor = i = 0
            while i < len(tokens):
                hit = None
                for size in range(min(max(longest, 3), len(tokens) - i), 0, -1):
                    span = tokens[i : i + size]
                    # Só junta palavras separadas por espaço ou hífen, nunca por pontuação.
                    if any(
                        not _JOINERS.match(text[a.end() : b.start()]) or '\n' in text[a.end() : b.start()]
                        for a, b in zip(span, span[1:])
                    ):
                        continue
                    key = tuple(fold(m.group(0)) for m in span)
                    if key in exact:
                        t, is_variant = exact[key]
                        if is_variant and size == 1:
                            if key[0] == 'atras':
                                continue
                            if (key[0], fold(t.term)) in {('cloud', 'claude'), ('ops', 'opus')}:
                                if not _nome_no_contexto(text, span[0].start(), span[0].end(), fold(t.term)):
                                    continue
                        if not is_variant and size == 1 and key[0] in COMMON:
                            continue  # termo que também é palavra comum fica como foi dito
                        hit = (size, t, is_variant)
                        break
                    if (
                        2 <= size <= 3
                        and ''.join(key) in joined
                        and not any(k in NEGATIONS or k.isdigit() for k in key)
                    ):
                        hit = (size, joined[''.join(key)], True)
                        break
                if hit is None:
                    key = fold(tokens[i].group(0))
                    if key in joined and len(words_of(joined[key].term)) > 1:
                        hit = (1, joined[key], True)
                    elif fuzzy and len(key) >= 6 and key not in COMMON and key not in NEGATIONS:
                        near = [
                            t
                            for k, t in single.items()
                            if abs(len(k) - len(key)) <= 1 and levenshtein1(key, k)
                        ]
                        if len(near) == 1:
                            hit = (1, near[0], True)
                if hit is None:
                    i += 1
                    continue
                size, t, is_variant = hit
                start, end = tokens[i].start(), tokens[i + size - 1].end()
                found = text[start:end]
                replacement = found
                if is_variant:
                    replacement = {'claude': 'Claude', 'opus': 'Opus'}.get(fold(t.term), t.term)
                elif found != t.term:
                    # Termo em minúsculas não rebaixa a maiúscula de início de frase.
                    if not (t.term == t.term.lower() and found.lower() == t.term):
                        replacement = t.term
                if replacement != found:
                    changes.append((found, replacement))
                out.append(text[cursor:start])
                out.append(replacement)
                cursor = end
                used[t.id] = used.get(t.id, 0) + 1
                i += size
            out.append(text[cursor:])
            result = ''.join(out)
            if count and used:
                for t in self.terms:
                    if t.id in used:
                        t.uses += used[t.id]
                try:
                    self.save()
                except Exception:
                    pass
            return result, changes

    # Grafias parecidas vistas no ditado: só sugestão, entra quando a pessoa aceita ----
    def near_misses(self, text: str) -> list[Suggestion]:
        """Trechos do texto final parecidos com um termo cadastrado, sem ser ele nem uma grafia dele."""
        with self.lock:
            if not text or not self.terms:
                return []
            exact = self._index()[0]
            shapes = []
            for t in self.terms:
                parts = tuple(fold(w) for w in words_of(t.term))
                if parts and len(parts) <= 3:
                    shapes.append((t, parts, ''.join(parts)))
            words = words_of(text)
            found: dict[str, Suggestion] = {}
            for size in (1, 2, 3):
                for i in range(len(words) - size + 1):
                    span = words[i : i + size]
                    key = tuple(fold(w) for w in span)
                    flat = ''.join(key)
                    said = ' '.join(span)
                    if (
                        key in exact
                        or len(flat) < 5
                        or is_protected(said)
                        or any(k in NEGATIONS for k in key)
                        or all(k in COMMON for k in key)
                    ):
                        continue
                    best, best_ratio = None, NEAR_RATIO
                    for t, parts, tflat in shapes:
                        if (
                            len(parts) != size
                            or tflat == flat
                            or tflat[:1] != flat[:1]
                            or abs(len(tflat) - len(flat)) > 2
                        ):
                            continue
                        ratio = difflib.SequenceMatcher(a=flat, b=tflat, autojunk=False).ratio()
                        if ratio >= best_ratio:
                            best, best_ratio = t, ratio
                    if (
                        best is not None
                        and fold(said) not in found
                        and not self.owner_of_variant(said)
                        and not self.find(said)
                    ):
                        found[fold(said)] = Suggestion(best.term, said)
            return list(found.values())

    def _spelling_path(self) -> Path:
        return self.root / 'sugestoes-grafia.json'

    def _spelling_state(self) -> dict:
        try:
            data = json.loads(self._spelling_path().read_text(encoding='utf-8'))
            return {
                'pending': list(data.get('pending', [])),
                'rejected': [list(x) for x in data.get('rejected', [])],
            }
        except (OSError, ValueError, TypeError, AttributeError):
            return {'pending': [], 'rejected': []}

    def record_near_misses(self, text: str) -> int:
        """Anota as grafias parecidas do ditado; devolve quantas aguardam revisão."""
        with self.lock:
            found = self.near_misses(text)
            state = self._spelling_state()
            if not found:
                return len(state['pending'])
            rejected = {(fold(a), fold(b)) for a, b in state['rejected']}
            now = _now()
            for s in found:
                if (fold(s.term), fold(s.variant)) in rejected:
                    continue
                row = next(
                    (
                        r
                        for r in state['pending']
                        if fold(r['term']) == fold(s.term) and fold(r['variant']) == fold(s.variant)
                    ),
                    None,
                )
                if row:
                    row['seen'] = int(row.get('seen', 1)) + 1
                    row['last'] = now
                else:
                    state['pending'].append({'term': s.term, 'variant': s.variant, 'seen': 1, 'last': now})
            state['pending'] = sorted(
                state['pending'], key=lambda r: (-int(r.get('seen', 1)), r.get('last', ''))
            )[:PENDING_MAX]
            atomic_json(self._spelling_path(), state)
            return len(state['pending'])

    def pending_spellings(self) -> list[dict]:
        with self.lock:
            # Termo removido ou grafia já cadastrada some da fila.
            return [
                r
                for r in self._spelling_state()['pending']
                if self.find(r['term']) is not None
                and not self.owner_of_variant(r['variant'])
                and not self.find(r['variant'])
                and not is_protected(r['variant'])
            ]

    def resolve_spellings(self, accept: list[dict], reject: list[dict]) -> int:
        """Aceitas viram grafia alternativa do termo; descartadas não voltam a ser sugeridas."""
        with self.lock:
            added = 0
            for r in accept:
                owner = self.find(r['term'])
                if (
                    owner is None
                    or is_protected(r['variant'])
                    or self.owner_of_variant(r['variant'])
                    or self.find(r['variant'])
                ):
                    continue
                if len(owner.variants) >= VARIANTS_MAX:
                    continue
                try:
                    self.update(owner.id, owner.term, owner.variants + [r['variant']])
                    added += 1
                except DictionaryError:
                    continue
            state = self._spelling_state()
            done = {(fold(r['term']), fold(r['variant'])) for r in accept + reject}
            state['pending'] = [
                r for r in state['pending'] if (fold(r['term']), fold(r['variant'])) not in done
            ]
            state['rejected'] = (state['rejected'] + [[r['term'], r['variant']] for r in reject])[-500:]
            atomic_json(self._spelling_path(), state)
            return added

    # Importação -------------------------------------------------------------------
    def plan_import(self, path: Path) -> ImportPlan:
        rows, errors = parse_import(path)
        plan = ImportPlan(errors=list(errors))
        seen: dict[str, Term] = {}
        room = LIMIT - len(self.terms)
        with self.lock:
            for line, term, variants in rows:
                term = _clean(term)
                key = fold(term)
                if not term:
                    plan.errors.append(f'Linha {line}: termo vazio.')
                    continue
                if len(term) > TERM_MAX or ';' in term:
                    plan.errors.append(f'Linha {line}: termo longo demais ou com ponto e vírgula.')
                    continue
                bad = [v for v in variants if is_protected(v)]
                if bad:
                    plan.errors.append(
                        f'Linha {line}: “{bad[0]}” é palavra comum, negação ou número e não pode ser grafia alternativa.'
                    )
                    variants = [v for v in variants if v not in bad]
                existing = self.find(term)
                if existing is not None:
                    fresh = [
                        v
                        for v in variants
                        if fold(v) != fold(existing.term)
                        and not any(fold(v) == fold(x) for x in existing.variants)
                        and self.owner_of_variant(v) in (None, existing)
                        and self.find(v) in (None, existing)
                    ]
                    if fresh:
                        merged = dict(plan.merge)
                        merged.setdefault(existing.id, [])
                        merged[existing.id] += [v for v in fresh if v not in merged[existing.id]]
                        plan.merge = list(merged.items())
                    else:
                        plan.duplicates.append(existing.term)
                    continue
                if key in seen:
                    t = seen[key]
                    t.variants += [
                        v for v in variants if fold(v) != key and all(fold(v) != fold(x) for x in t.variants)
                    ]
                    plan.duplicates.append(term)
                    continue
                owner = self.owner_of_variant(term)
                if owner is not None:
                    plan.errors.append(f'Linha {line}: “{term}” já é grafia alternativa de “{owner.term}”.')
                    continue
                if len(plan.new) >= room:
                    plan.errors.append(f'Linha {line}: limite de {LIMIT} termos atingido.')
                    continue
                t = Term(term=term, variants=[], origin='importado')
                t.variants = [
                    v
                    for v in dict.fromkeys(_clean(v) for v in variants)
                    if v and fold(v) != key and self.owner_of_variant(v) is None and self.find(v) is None
                ][:VARIANTS_MAX]
                seen[key] = t
                plan.new.append(t)
        return plan

    def apply_import(self, plan: ImportPlan) -> int:
        with self.lock:
            changed = 0
            for t in plan.new:
                if len(self.terms) >= LIMIT or self.find(t.term):
                    continue
                self.terms.append(t)
                changed += 1
            for term_id, variants in plan.merge:
                try:
                    t = self.get(term_id)
                except DictionaryError:
                    continue
                before = len(t.variants)
                for v in variants:
                    if not any(fold(v) == fold(x) for x in t.variants) and len(t.variants) < VARIANTS_MAX:
                        t.variants.append(v)
                if len(t.variants) != before:
                    t.updated = _now()
                    changed += 1
            self.save()
            return changed

    # Sugestões a partir de correções feitas dentro do Voz Local -------------------
    def suggestions(self, original: str, edited: str, limit: int = 5) -> list[Suggestion]:
        a, b = words_of(original), words_of(edited)
        # Caixa conta como edição: "marisol" -> "Marisol" sugere o nome.
        matcher = difflib.SequenceMatcher(a=a, b=b, autojunk=False)
        found: list[Suggestion] = []
        for op, i1, i2, j1, j2 in matcher.get_opcodes():
            if op == 'equal' or j2 - j1 == 0 or j2 - j1 > 4 or i2 - i1 > 4:
                continue
            # Estende para o nome inteiro: "Zoé Figeira" -> "Zoé Figueira", não só o sobrenome.
            while i1 > 0 and j1 > 0 and fold(a[i1 - 1]) == fold(b[j1 - 1]) and _proper(b[j1 - 1]):
                i1 -= 1
                j1 -= 1
            while i2 < len(a) and j2 < len(b) and fold(a[i2]) == fold(b[j2]) and _proper(b[j2]):
                i2 += 1
                j2 += 1
            new = ' '.join(b[j1:j2])
            old = ' '.join(a[i1:i2])
            if not _looks_like_term(new, b, j1):
                continue
            if self.find(new) or self.owner_of_variant(new):
                continue
            variant = (
                old if op == 'replace' and old and not is_protected(old) and fold(old) != fold(new) else ''
            )
            if variant and (self.find(variant) or self.owner_of_variant(variant)):
                variant = ''
            if any(fold(s.term) == fold(new) for s in found):
                continue
            found.append(Suggestion(new, variant))
            if len(found) >= limit:
                break
        return found


def _proper(word: str) -> bool:
    return word[:1].isupper() and fold(word) not in COMMON and fold(word) not in NEGATIONS


def _looks_like_term(text: str, words: list[str], position: int) -> bool:
    parts = words_of(text)
    if not parts or any(ch.isdigit() for ch in text) and not any(ch.isalpha() for ch in text):
        return False
    if all(fold(p) in COMMON or fold(p) in NEGATIONS for p in parts):
        return False
    if len(''.join(parts)) < 3:
        return False
    # Nome próprio, sigla ou grafia mista; minúsculas comuns ficam de fora.
    return any(
        p[:1].isupper() or any(c.isupper() for c in p[1:]) or any(c.isdigit() for c in p) for p in parts
    )


def estimate_tokens(text: str) -> int:
    """Estimativa conservadora quando o tokenizer local não estiver disponível."""
    return math.ceil(len(text.encode('utf-8')) / 2.6) + 1


def tokenizer_counter(model_path: str) -> Callable[[str], int] | None:
    """Conta tokens com o tokenizer.json do modelo já em cache, sem rede."""
    path = Path(model_path or '').expanduser() / 'tokenizer.json'
    if not path.is_file():
        return None
    try:
        from tokenizers import Tokenizer

        tok = Tokenizer.from_file(str(path))
        return lambda text: len(tok.encode(' ' + text.strip(), add_special_tokens=False).ids)
    except Exception:
        return None


def _decode(raw: bytes) -> str:
    for encoding in ('utf-8-sig', 'cp1252'):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise DictionaryError('Arquivo com codificação desconhecida. Salve como UTF-8.')


def parse_import(path: Path) -> tuple[list[tuple[int, str, list[str]]], list[str]]:
    """TXT: um termo por linha. CSV: colunas termo e, opcional, grafias_erradas separadas por ;"""
    path = Path(path)
    if path.suffix.lower() not in ('.txt', '.csv'):
        raise DictionaryError('Use arquivo .txt (um termo por linha) ou .csv (termo, grafias_erradas).')
    raw = path.read_bytes()
    if len(raw) > 2_000_000:
        raise DictionaryError('Arquivo grande demais para um dicionário (limite de 2 MB).')
    text = _decode(raw)
    rows: list[tuple[int, str, list[str]]] = []
    errors: list[str] = []
    if path.suffix.lower() == '.txt':
        for n, line in enumerate(text.splitlines(), 1):
            line = line.strip()
            if line and not line.startswith('#'):
                rows.append((n, line, []))
        return rows, errors
    sample = text[:4096]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=',\t;')
        delimiter = dialect.delimiter
    except csv.Error:
        delimiter = ','
    reader = list(csv.reader(io.StringIO(text), delimiter=delimiter))
    if not reader:
        return rows, errors
    header = [fold(h).strip().replace(' ', '_') for h in reader[0]]
    term_col, var_col, start = 0, 1, 0
    names_term = {'termo', 'term', 'palavra', 'word', 'phrase'}
    names_var = {
        'grafias_erradas',
        'grafias',
        'variantes',
        'alternativas',
        'grafias_alternativas',
        'misspellings',
    }
    if any(h in names_term for h in header):
        term_col = next(i for i, h in enumerate(header) if h in names_term)
        var_col = next((i for i, h in enumerate(header) if h in names_var), -1)
        start = 1
    for n, cols in enumerate(reader[start:], start + 1):
        if not cols or not any(c.strip() for c in cols):
            continue
        if term_col >= len(cols):
            errors.append(f'Linha {n}: coluna do termo ausente.')
            continue
        variants: list[str] = []
        if 0 <= var_col < len(cols) and cols[var_col].strip():
            variants = [v.strip() for v in re.split(r'[;|]', cols[var_col]) if v.strip()]
        rows.append((n, cols[term_col], variants))
    return rows, errors
