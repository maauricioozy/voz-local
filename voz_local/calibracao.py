"""Calibração local do ditado. Não treina pesos, não publica áudio e não escreve em campos."""

from __future__ import annotations

import dataclasses
import hashlib
import json
import os
import re
import statistics
from uuid import uuid4
import wave

import numpy as np

from .audio import read_wav, write_wav
from .core import atomic_json, clean_text, home_dir, private_dir
from .dictionary import fold, tokenizer_counter
from .engines import Cancelled
from .quality import protegidos


@dataclasses.dataclass(frozen=True)
class Frase:
    grupo: str
    texto: str
    termos: tuple[str, ...]


# Os dois blocos incluem fala longa, palavras parecidas, siglas, valores e negações.
# Uma referência por gravação. Os exemplos reservados não entram na escolha do perfil.
AJUSTE = (
    Frase('Conversa', 'Oi, aqui é a Ana. Vamos testar o microfone do meu computador.', ('Ana', 'microfone')),
    Frase('Fala curta', 'Obrigado.', ('Obrigado',)),
    Frase(
        'Nomes',
        'Abra o Claude e peça para o Opus 5.6 revisar o projeto do Voz Local.',
        ('Claude', 'Opus', '5.6', 'Voz Local'),
    ),
    Frase(
        'Contexto', 'Ops, esqueci de conferir a pasta do Google Cloud antes de sair.', ('Ops', 'Google Cloud')
    ),
    Frase(
        'Fala natural',
        'Cara, eu estava pensando aqui, será que dá para testar isso de novo amanhã de manhã?',
        ('amanhã',),
    ),
    Frase('Valores', 'O preço do quilo caiu para dezoito reais e quarenta centavos.', ('18,40',)),
    Frase(
        'Negação',
        'Não apague a versão anterior e nunca envie a mensagem sem revisar.',
        ('Não', 'nunca', 'sem'),
    ),
    Frase(
        'Fala baixa',
        'Vou falar um pouco mais baixo agora para conferir se a frase chega inteira.',
        ('baixo', 'inteira'),
    ),
    Frase(
        'Ferramentas',
        'Compare o Codex com o ChatGPT e abra o relatório no GitHub.',
        ('Codex', 'ChatGPT', 'GitHub'),
    ),
    Frase(
        'Siglas', 'Abra a planilha no Google Drive e confira se o PDF está correto.', ('Google Drive', 'PDF')
    ),
    Frase(
        'Ditado longo',
        'Quero organizar as tarefas da semana antes de começar a reunião. Primeiro, abra a pasta do projeto e veja quais arquivos foram alterados desde a última revisão. Depois, confira se os títulos estão certos e se os links ainda funcionam. Se encontrar algum problema, anote o nome do arquivo e espere minha confirmação. Quando terminar, deixe um resumo curto para eu ler com calma no fim do dia. Não publique nada ainda. Por último, peça ao Claude para comparar as duas versões no GitHub.',
        ('Não', 'Claude', 'GitHub'),
    ),
)
VALIDACAO = (
    Frase('Pergunta', 'Você consegue me mandar a planilha atualizada ainda hoje?', ('planilha',)),
    Frase(
        'Contexto',
        'Confira o Google Cloud e peça ao Claude para revisar a configuração.',
        ('Google Cloud', 'Claude'),
    ),
    Frase(
        'Nomes',
        'Use o Astra 6.3 para analisar o áudio e o Opus 5.6 para revisar o código.',
        ('Astra', '6.3', 'Opus', '5.6'),
    ),
    Frase(
        'Negação',
        'Não cancele a viagem agora. O problema não é o hotel, é a passagem.',
        ('Não cancele', 'não é'),
    ),
    Frase(
        'Valores',
        'Foram trinta e dois pedidos e sete cancelamentos. A verba é de cento e cinquenta reais, não quinhentos.',
        ('32', '7', '150', 'não', '500'),
    ),
    Frase(
        'Pausa', 'Espera um pouco. Agora sim, pode continuar de onde a gente parou.', ('Espera', 'continuar')
    ),
    Frase('Fala curta', 'Ops, mandei o arquivo errado.', ('Ops', 'errado')),
    Frase(
        'Ditado longo',
        'Eu estava olhando o calendário e acho melhor deixar a gravação para amanhã. A gente ainda precisa testar o som, conferir a câmera e separar as perguntas que chegaram durante a semana. Antes de começar, lembra de fechar as outras janelas e tirar as notificações da tela. Se alguém entrar na sala, pode fazer uma pausa e retomar depois. Quando acabar, salve tudo na pasta de hoje. Não envie o vídeo pelo WhatsApp. Abra o Codex e confira se o Voz Local transcreveu até a última palavra.',
        ('Não envie', 'WhatsApp', 'Codex', 'Voz Local', 'última palavra'),
    ),
)
FRASES = AJUSTE + VALIDACAO
VERSAO = 1
NOMES = (
    'Claude',
    'Claude Code',
    'Opus',
    'Astra',
    'Codex',
    'ChatGPT',
    'OpenAI',
    'Google Cloud',
    'GitHub',
    'Whisper',
    'Voz Local',
    'WhatsApp',
    'YouTube',
)


@dataclasses.dataclass(frozen=True)
class Perfil:
    nomes: bool = False
    limiar: float = 0.35
    segunda: bool = False


PADRAO = Perfil()
OPCOES = (PADRAO, Perfil(True), Perfil(False, 0.25), Perfil(True, 0.25))


def _microfone(settings):
    if settings.microphone:
        return settings.microphone
    try:
        import sounddevice as sd
    except (ImportError, OSError):
        return ''
    try:
        info = sd.query_devices(None, 'input')
        return f'{sd.query_hostapis(info["hostapi"])["name"]}|{info["name"]}'
    except (sd.PortAudioError, OSError, RuntimeError, ValueError, KeyError):
        return ''


def _chave(settings):
    # Uma calibração em outro microfone ou motor não deve ser aplicada silenciosamente.
    campos = (
        'microphone',
        'model_path',
        'language',
        'beam_size',
        'compute_type',
        'use_vocabulary',
        'whisper_boost',
        'confidence_cascade',
        'dictionary_fuzzy',
    )
    identidade = [_microfone(settings)] + [getattr(settings, k) for k in campos]
    return hashlib.sha256(json.dumps(identidade).encode()).hexdigest()


def _ler(path):
    try:
        obj = json.loads(path.read_bytes())
        if isinstance(obj, dict) and obj.get('versao') == VERSAO:
            return obj
    except (OSError, ValueError):
        pass
    return {}


def _perfil(obj):
    try:
        perfil = Perfil(**obj)
        if (
            type(perfil.nomes) is bool
            and type(perfil.segunda) is bool
            and dataclasses.replace(perfil, segunda=False) in OPCOES
        ):
            return perfil
    except (TypeError, ValueError):
        pass
    raise ValueError('Perfil inválido. Compare as gravações de novo.')


def ler_perfil(settings, root=None):
    obj = _ler((root or home_dir()) / 'perfil-voz.json')
    if obj and obj.get('chave') == _chave(settings):
        try:
            return _perfil(obj.get('perfil'))
        except ValueError:
            pass
    return PADRAO


def pista(prompt, perfil, contador=None):
    """Só acrescenta nomes se sobrar espaço. Nunca inclui a frase da prova."""
    if not perfil.nomes:
        return prompt
    termos = [t for t in prompt.split(', ') if t]
    conhecidos = {fold(t) for t in termos}
    contar = contador or (lambda s: len(s.encode('utf-8')))
    for nome in NOMES:
        if fold(nome) not in conhecidos and contar(', '.join(termos + [nome])) <= 200:
            termos.append(nome)
    return ', '.join(termos)


def ditar(engine, audio, settings, cancel, prompt, perfil, contador=None):
    """Mesma chamada no ensaio e no ditado real. A prévia e as reuniões são independentes."""
    if perfil == PADRAO:
        return engine.run(audio, settings, cancel, prompt=prompt)
    cfg = dataclasses.replace(settings, confidence_cascade=settings.confidence_cascade or perfil.segunda)
    contexto = pista(prompt, perfil, contador) if cfg.use_vocabulary else ''
    return engine.run(audio, cfg, cancel, prompt=contexto, limiar_vad=perfil.limiar)


# Equivalências de escrita, nunca de significado. O restante é comparado palavra a palavra.
_NUMEROS = (
    (r'dezoito reais e quarenta centavos|18 reais e 40 centavos', '18,40'),
    (r'cinco ponto seis', '5,6'),
    (r'seis ponto tr[eê]s', '6,3'),
    (r'trinta e dois', '32'),
    (r'cento e cinquenta', '150'),
    (r'quinhentos', '500'),
    (r'sete', '7'),
)


def palavras(texto):
    t = re.sub(r'(?<=\d)\.(?=\d)', ',', texto.casefold())
    for padrao, valor in _NUMEROS:
        t = re.sub(r'\b(?:' + padrao + r')\b', valor, t)
    t = re.sub(r'r\$\s*(\d+,\d{2})\b', r'\1', t)
    t = re.sub(r'r\$\s*(\d+)(?![\d,])', r'\1 reais', t)
    return re.findall(r'\d+(?:,\d+)?|[^\W\d_]+', t)


def distancia(a, b):
    anterior = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        atual = [i]
        for j, y in enumerate(b, 1):
            atual.append(min(atual[-1] + 1, anterior[j] + 1, anterior[j - 1] + (x != y)))
        anterior = atual
    return anterior[-1]


@dataclasses.dataclass(frozen=True)
class Medida:
    erros: int
    palavras: int
    acertos: tuple[bool, ...]
    sensiveis: int
    tempo: float
    insegura: bool


def medir(frase, texto, resultado):
    ref, obt = palavras(frase.texto), palavras(texto)

    def presente(termo):
        seq = palavras(termo)
        return any(obt[i : i + len(seq)] == seq for i in range(len(obt) - len(seq) + 1))

    return Medida(
        distancia(ref, obt),
        len(ref),
        tuple(map(presente, frase.termos)),
        distancia(protegidos(' '.join(ref)), protegidos(' '.join(obt))),
        float(resultado['asr_seconds']),
        bool(resultado.get('would_escalate')),
    )


def resumo(medidas):
    return dict(
        wer=round(100 * sum(m.erros for m in medidas) / sum(m.palavras for m in medidas), 2),
        acertos=sum(sum(m.acertos) for m in medidas),
        total=sum(len(m.acertos) for m in medidas),
        tempo=round(statistics.median(m.tempo for m in medidas), 3),
    )


def _aceitar(antes, depois):
    for x, y in zip(antes, depois, strict=True):
        if y.sensiveis > x.sensiveis or any(a and not b for a, b in zip(x.acertos, y.acertos, strict=True)):
            return False
    a, b = resumo(antes), resumo(depois)
    return (
        b['wer'] <= a['wer']
        and (b['wer'] < a['wer'] or b['acertos'] > a['acertos'])
        and b['tempo'] <= max(a['tempo'] * 1.6, a['tempo'] + 0.25)
    )


def _validar(audio, frase):
    if audio.ndim != 1 or not np.isfinite(audio).all():
        raise ValueError('A gravação falhou. Repita esta frase.')
    segundos = len(audio) / 16000
    if segundos < max(0.35, len(frase.texto.split()) / 6):
        raise ValueError('Trecho curto demais. Leia a frase inteira e pare depois da última palavra.')
    if segundos >= 90:
        raise ValueError('O limite de 90 segundos foi atingido. Grave novamente.')
    if np.mean(np.abs(audio) >= 0.999) > 0.01:
        raise ValueError('O som está saturado. Afaste um pouco o microfone e repita.')
    blocos = audio[: len(audio) // 320 * 320].reshape(-1, 320)
    niveis = np.sqrt(np.mean(blocos**2, axis=1))
    if np.count_nonzero(niveis > 0.001) < max(6, len(frase.texto.split()) * 2):
        raise ValueError('Quase não há som. Confira o microfone e grave a frase novamente.')


class Calibracao:
    frases = FRASES

    def __init__(self, settings, dictionary, engine, root=None):
        self.cfg = dataclasses.replace(settings)
        self.microfone = self.cfg.microphone
        self.dispositivo = _microfone(settings)
        self.nome_microfone = self.dispositivo.partition('|')[-1] or 'Microfone padrão do sistema'
        self.dictionary = dictionary
        self.engine = engine
        self.base = root or home_dir()
        # Se o microfone padrão mudar, as amostras anteriores voltam ao reconectar o original.
        identificador = hashlib.sha256(self.dispositivo.encode()).hexdigest()[:16]
        self.pasta = self.base / 'calibracao' / f'v{VERSAO}' / identificador
        self.relatorio = self.pasta / 'comparacao.json'
        self.arquivo_perfil = self.base / 'perfil-voz.json'
        self.contador = tokenizer_counter(settings.model_path)
        self._gravadas = {i for i in range(len(self.frases)) if self._valida(i)}
        self._resultado = _ler(self.relatorio)
        if not self._resultado_valido():
            self._resultado = None

    def _resultado_valido(self):
        r = self._resultado
        if not r or len(self._gravadas) != len(self.frases):
            return False
        try:
            atual = ler_perfil(self.cfg, self.base)
            origem, sugestao = _perfil(r['origem']), _perfil(r['perfil'])
            if atual != origem and not (r['melhor'] is True and atual == sugestao):
                return False
            for nome in ('antes', 'depois'):
                for campo in ('wer', 'tempo', 'acertos', 'total'):
                    valor = r[nome][campo]
                    if not isinstance(valor, (int, float)) or not np.isfinite(valor) or valor < 0:
                        return False
            return (
                r['assinatura'] == self._assinatura()
                and type(r['melhor']) is bool
                and isinstance(r['motivo'], str)
            )
        except (KeyError, TypeError, OSError, ValueError, OverflowError):
            return False

    def caminho(self, i):
        if type(i) is not int or not 0 <= i < len(self.frases):
            raise IndexError('Frase desconhecida.')
        return self.pasta / f'leitura-{i + 1:02d}.wav'

    def _valida(self, i):
        path = self.caminho(i)
        try:
            if path.is_symlink() or not path.is_file():
                return False
            with wave.open(str(path), 'rb') as wav:
                n = wav.getnframes()
                return (
                    wav.getframerate() == 16000
                    and wav.getnchannels() == 1
                    and wav.getsampwidth() == 2
                    and 5600 <= n < 90 * 16000
                    and path.stat().st_size == 44 + n * 2
                )
        except (EOFError, OSError, wave.Error):
            return False

    @property
    def gravadas(self):
        return set(self._gravadas)

    @property
    def indice(self):
        return next((i for i in range(len(self.frases)) if i not in self._gravadas), 0)

    @property
    def resultado(self):
        return self._resultado

    @property
    def ativo(self):
        return ler_perfil(self.cfg, self.base) != PADRAO

    @property
    def resultado_aplicado(self):
        r = self._resultado
        return bool(r and r['melhor'] and _perfil(r['perfil']) == ler_perfil(self.cfg, self.base))

    def _prompt(self):
        return self.dictionary.hint(count_tokens=self.contador) if self.cfg.use_vocabulary else ''

    def _assinatura(self):
        h = hashlib.sha256(_chave(self.cfg).encode())
        h.update(self._prompt().encode())
        for t in self.dictionary.terms:
            h.update(json.dumps([t.term, t.variants]).encode())
        for i in sorted(self._gravadas):
            h.update(self.frases[i].texto.encode())
            h.update(self.caminho(i).read_bytes())
        return h.hexdigest()

    def salvar(self, i, audio):
        if self.dispositivo != _microfone(self.cfg):
            raise ValueError('O microfone mudou. Reabra a calibração para usar a nova entrada.')
        path = self.caminho(i)
        audio = np.asarray(audio, dtype=np.float32)
        _validar(audio, self.frases[i])
        private_dir(self.pasta)
        temporario = self.pasta / f'.{uuid4().hex}.tmp'
        try:
            write_wav(temporario, audio)
            if os.name != 'nt':
                temporario.chmod(0o600)
            if len(read_wav(temporario)) != len(audio):
                raise OSError('Gravação incompleta.')
            os.replace(temporario, path)
        finally:
            temporario.unlink(missing_ok=True)
        self._gravadas.add(i)
        self._resultado = None
        self.relatorio.unlink(missing_ok=True)

    def apagar(self):
        # Só os nomes deste roteiro. O dicionário e o perfil aplicado são independentes.
        self._resultado = None
        self.relatorio.unlink(missing_ok=True)
        for i in range(len(self.frases)):
            self.caminho(i).unlink(missing_ok=True)
            self._gravadas.discard(i)

    def aplicar(self):
        r = self._resultado
        if (
            not r
            or r.get('melhor') is not True
            or r.get('assinatura') != self._assinatura()
            or self.dispositivo != _microfone(self.cfg)
            or _perfil(r['origem']) != ler_perfil(self.cfg, self.base)
        ):
            raise ValueError('Compare as leituras antes de ativar o perfil.')
        perfil = _perfil(r['perfil'])
        atomic_json(
            self.arquivo_perfil,
            dict(versao=VERSAO, chave=_chave(self.cfg), perfil=dataclasses.asdict(perfil)),
        )

    def desfazer(self):
        self.arquivo_perfil.unlink(missing_ok=True)
        # Se o "antes" era outro perfil, a comparação perde a validade ao voltar ao padrão.
        if self._resultado and not self._resultado_valido():
            self._resultado = None

    def avaliar(self, cancelar, progresso):
        """Compara o ditado final sem reiniciar o modelo nem pontuar a própria frase como pista."""
        if self.cfg.processing != 'local' or self.cfg.language not in ('pt', 'auto'):
            raise RuntimeError('A comparação só funciona com o ditado em português.')
        if self.dispositivo != _microfone(self.cfg):
            raise RuntimeError('O microfone mudou. Reabra a calibração para usar a nova entrada.')
        if len(self._gravadas) != len(self.frases):
            raise RuntimeError('Conclua as leituras antes de comparar.')
        try:
            return self._comparar(cancelar, progresso)
        except (Cancelled, InterruptedError):
            raise InterruptedError('Comparação cancelada. Suas gravações continuam salvas.') from None
        except (ValueError, OSError, RuntimeError, EOFError, wave.Error, KeyError):
            raise RuntimeError(
                'A comparação local falhou. Confira o microfone e o motor e tente novamente.'
            ) from None

    def _comparar(self, cancelar, progresso):
        atual = ler_perfil(self.cfg, self.base)
        assinatura = self._assinatura()
        prompt = self._prompt()
        opcoes = [p for p in OPCOES if not p.nomes or self.cfg.use_vocabulary]
        if atual not in opcoes:
            opcoes.append(atual)
        cortes = len(AJUSTE)
        # Uma unidade por frase e perfil. A busca adicional só roda em trechos inseguros.
        total = cortes * (len(opcoes) + 1) + len(VALIDACAO) * 3
        feitas = 0
        cache = {}

        def verificar():
            if cancelar.is_set():
                raise InterruptedError()

        def bloco(perfil, faixa):
            nonlocal feitas
            medidas = []
            for i in faixa:
                verificar()
                f = self.frases[i]
                k = (perfil, i)
                if k not in cache:
                    simples = cache.get((dataclasses.replace(perfil, segunda=False), i))
                    if perfil.segunda and simples is not None and not simples.insegura:
                        cache[k] = simples
                    else:
                        if not self._valida(i):
                            raise ValueError()
                        audio = read_wav(self.caminho(i))
                        _validar(audio, f)
                        r = ditar(self.engine, audio, self.cfg, cancelar, prompt, perfil, self.contador)
                        verificar()
                        saida = clean_text(r['text'], self.cfg)[0]
                        texto = self.dictionary.correct(saida, count=False, fuzzy=self.cfg.dictionary_fuzzy)[
                            0
                        ]
                        cache[k] = medir(f, texto, r)
                medidas.append(cache[k])
                feitas += 1
                progresso(feitas, total)
            return medidas

        progresso(0, total)
        ajuste = range(cortes)
        prova = range(cortes, len(self.frases))
        treino = {p: bloco(p, ajuste) for p in opcoes}

        def ordem(p):
            s = resumo(treino[p])
            return (
                not _aceitar(treino[atual], treino[p]),
                s['wer'],
                -s['acertos'],
                p.segunda,
                p.limiar != 0.35,
                p.nomes,
            )

        # O perfil concorrente é escolhido antes de qualquer leitura da validação.
        alternativo = min((p for p in opcoes if p != atual), key=ordem)
        base = alternativo if _aceitar(treino[atual], treino[alternativo]) else atual
        simples = dataclasses.replace(base, segunda=False)
        dupla = dataclasses.replace(base, segunda=True)
        reteste = bloco(dupla if not self.cfg.confidence_cascade else simples, ajuste)
        tentar_segunda = (
            not self.cfg.confidence_cascade
            and not base.segunda
            and _aceitar(treino[simples], reteste)
            and _aceitar(treino[atual], reteste)
        )
        if tentar_segunda:
            alternativo = dupla
            treino[dupla] = reteste

        antes = bloco(atual, prova)
        sem_segunda = bloco(dataclasses.replace(alternativo, segunda=False), prova)
        depois = bloco(alternativo, prova)
        verificar()
        melhora = (
            _aceitar(treino[atual], treino[alternativo])
            and _aceitar(antes, depois)
            and (not alternativo.segunda or _aceitar(sem_segunda, depois))
        )
        a, b = resumo(antes), resumo(depois)
        motivo = 'A comparação não mostrou um ganho seguro nos dois grupos. Mantenha o ajuste atual.'
        if melhora:
            mudancas = []
            if alternativo.nomes:
                mudancas.append('nomes técnicos')
            if alternativo.limiar < 0.35:
                mudancas.append('fala baixa')
            if alternativo.segunda:
                mudancas.append('segunda leitura seletiva')
            motivo = (
                'Melhora confirmada nas frases reservadas. Ajuste sugerido com '
                + (', '.join(mudancas) or 'o padrão do aplicativo')
                + '.'
            )
        pares = list(zip(treino[atual] + antes, treino[alternativo] + depois, strict=True))
        revisar = [i + 1 for i, (x, y) in enumerate(pares) if min(x.erros, y.erros) >= 0.55 * x.palavras]
        if revisar or min(a['wer'], b['wer']) > 35:
            melhora = False
            numeros = ', '.join(map(str, revisar)) or 'do roteiro'
            motivo = f'Confira as leituras {numeros}. O texto reconhecido ficou distante da frase exibida.'
        if self.dispositivo != _microfone(self.cfg) or assinatura != self._assinatura():
            raise ValueError()
        resultado = dict(
            versao=VERSAO,
            assinatura=assinatura,
            antes=a,
            depois=b,
            melhor=melhora,
            motivo=motivo,
            origem=dataclasses.asdict(atual),
            perfil=dataclasses.asdict(alternativo),
            ajuste_antes=resumo(treino[atual]),
            ajuste_depois=resumo(treino[alternativo]),
            validacao=len(VALIDACAO),
            revisar=revisar,
            inseguras=sum(m.insegura for m in sem_segunda),
            leituras=[
                dict(
                    numero=i + 1,
                    grupo='ajuste' if i < cortes else 'validacao',
                    erros_antes=x.erros,
                    erros_depois=y.erros,
                    palavras=x.palavras,
                )
                for i, (x, y) in enumerate(pares)
            ],
        )
        verificar()
        atomic_json(self.relatorio, resultado)
        self._resultado = resultado
        return resultado
