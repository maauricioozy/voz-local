"""Correção do texto digitado, só local: ortografia, acento e pontuação, sem reescrever.

Roda o llama.cpp com o Qwen3 pequeno, os dois baixados pelo instalador se a pessoa quiser, na placa
ou no processador, como a transcrição. Nada vai para a internet. A trava `seguro()` recusa a resposta do modelo quando ela mexe demais no
texto (palavra trocada, número diferente, "não" que sumiu): nesse caso o texto fica como estava.
"""

from __future__ import annotations
import difflib
import os
import re
import subprocess
import tempfile
import time
import unicodedata
from pathlib import Path
from . import modelos

REGRAS = """Você corrige mensagens em português do Brasil antes de serem enviadas. Responda apenas com a mensagem corrigida.
Corrija somente: ortografia, acentos, crase, letra maiúscula no início das frases e nomes próprios, e pontuação.
Proibido: trocar palavras por sinônimos, reescrever frases, resumir, explicar, acrescentar ou tirar informação.
Mantenha como estão: abreviações (vc, hj, pq, tb, blz), gírias, nomes, números, valores, horários, links, emojis e quebras de linha.
Exemplo 1: Entrada: oi professora tudo bem? conseguimos marcar a visita hj e o valor do ingresso caiu
Saída: Oi, professora, tudo bem? Conseguimos marcar a visita hj e o valor do ingresso caiu.
Exemplo 2: Entrada: nao vou conseguir ir amanha, a reuniao fica pra sexta as 10h30 blz
Saída: Não vou conseguir ir amanhã, a reunião fica pra sexta às 10h30, blz?
Exemplo 3: Entrada: o orçamento e de 150 reais por dia nao 500
Saída: O orçamento é de 150 reais por dia, não 500."""

MAX_CHARS = 1500
LIMITE = 60.0  # segundos por texto
QUEBRA = ' ⏎ '

# Acentos sem outra leitura numa mensagem comum: entram sempre, com ou sem o modelo. Ficam de fora
# "publico", "anuncio", "duvida" e "medico": sem acento, eles também são verbo ("eu publico amanhã").
ACENTOS = {
    'nao': 'não',
    'ja': 'já',
    'voce': 'você',
    'voces': 'vocês',
    'tambem': 'também',
    'entao': 'então',
    'sao': 'são',
    'estao': 'estão',
    'amanha': 'amanhã',
    'ate': 'até',
    'so': 'só',
    'ta': 'tá',
    'to': 'tô',
    'reuniao': 'reunião',
    'reunioes': 'reuniões',
    'relatorio': 'relatório',
    'relatorios': 'relatórios',
    'anuncios': 'anúncios',
    'video': 'vídeo',
    'videos': 'vídeos',
    'clinica': 'clínica',
    'clinicas': 'clínicas',
    'sabado': 'sábado',
    'proximo': 'próximo',
    'proxima': 'próxima',
    'otimo': 'ótimo',
    'otima': 'ótima',
    'pagina': 'página',
    'paginas': 'páginas',
    'unico': 'único',
    'unica': 'única',
    'possivel': 'possível',
    'impossivel': 'impossível',
    'rapido': 'rápido',
    'rapida': 'rápida',
    'numero': 'número',
    'numeros': 'números',
    'horario': 'horário',
    'horarios': 'horários',
    'orcamento': 'orçamento',
    'tres': 'três',
    'mes': 'mês',
    'apos': 'após',
    'alem': 'além',
    'porem': 'porém',
    'ninguem': 'ninguém',
    'alguem': 'alguém',
    'facil': 'fácil',
    'dificil': 'difícil',
    'ultimo': 'último',
    'ultima': 'última',
    'conteudo': 'conteúdo',
    'agencia': 'agência',
    'estrategia': 'estratégia',
    'midia': 'mídia',
    'trafego': 'tráfego',
    'metrica': 'métrica',
    'metricas': 'métricas',
    'grafico': 'gráfico',
    'graficos': 'gráficos',
    'codigo': 'código',
    'automatico': 'automático',
    'automatica': 'automática',
    'servico': 'serviço',
    'servicos': 'serviços',
    'comeco': 'começo',
    'preco': 'preço',
    'precos': 'preços',
    'endereco': 'endereço',
}
ABREVIACOES = {
    'vc',
    'vcs',
    'hj',
    'pq',
    'tb',
    'tbm',
    'q',
    'blz',
    'pra',
    'pro',
    'msg',
    'obg',
    'vlw',
    'ctz',
    'qdo',
    'qto',
    'td',
    'tds',
}


def _caixa(modelo: str, palavra: str) -> str:
    if modelo.isupper() and len(modelo) > 1:
        return palavra.upper()
    return palavra[0].upper() + palavra[1:] if modelo[:1].isupper() else palavra


def acentuar(texto: str) -> str:
    """Passada fixa: -ção, -ções e a lista ACENTOS. Não mexe em mais nada."""

    def troca(m: re.Match) -> str:
        w = m.group(0)
        low = w.lower()
        if low in ACENTOS:
            return _caixa(w, ACENTOS[low])
        if len(low) > 4 and low.endswith('cao'):
            return _caixa(w, low[:-3] + 'ção')
        if len(low) > 5 and low.endswith('coes'):
            return _caixa(w, low[:-4] + 'ções')
        return w

    return re.sub(r'(?<![\w@/.])[A-Za-z]+(?![\w@/])', troca, texto)


def abreviacoes(original: str, corrigido: str) -> str:
    """O modelo às vezes escreve VC: abreviação em maiúsculas volta como estava no original."""
    vistas = {w.lower() for w in re.findall(r'\w+', original)}

    def troca(m: re.Match) -> str:
        w = m.group(0)
        if w.isupper() and len(w) > 1 and w.lower() in ABREVIACOES and w.lower() in vistas:
            return w.lower()
        return w

    return re.sub(r'\w+', troca, corrigido)


def llama_paths() -> tuple[Path, Path]:
    base = modelos.pasta_dos_modelos()
    pasta = modelos.achar(modelos.CORRETOR) or base / modelos.CORRETOR.nome
    return base / 'llama.cpp/llama-cli.exe', Path(pasta) / modelos.CORRETOR.arquivos[0].nome


def disponivel() -> str:
    """Vazio quando dá para corrigir; senão, o motivo."""
    if all(p.is_file() for p in llama_paths()):
        return ''
    return 'A correção de texto é opcional e não foi baixada. Rode o INSTALAR.cmd e responda S quando ele oferecer.'


def _limpa_saida(raw: str) -> str:
    text = raw.split('\nAssistant:\n', 1)[-1]
    text = re.sub(r'<think>.*?</think>', '', text, flags=re.S)
    text = re.sub(r'^\s*(Saída|Mensagem corrigida)\s*:\s*', '', text.strip(), flags=re.I)
    if text.endswith('[end of text]'):
        text = text[: -len('[end of text]')]
    return text.strip()


def corrigir(texto: str, placa: bool = False, timeout: float = LIMITE) -> tuple[str, float]:
    """Devolve (texto corrigido pelo modelo, segundos). Não aplica a trava: use seguro()."""
    cli, model = llama_paths()
    started = time.perf_counter()
    with tempfile.TemporaryDirectory(prefix='voz-local-correcao-') as d:
        p = Path(d)
        (p / 'system.txt').write_text(REGRAS, encoding='utf-8')
        (p / 'input.txt').write_text(
            'Corrija esta mensagem:\n' + texto.replace('\n', QUEBRA), encoding='utf-8'
        )
        cmd = [
            str(cli),
            '-m',
            str(model),
            '-sysf',
            str(p / 'system.txt'),
            '-f',
            str(p / 'input.txt'),
            '--single-turn',
            '--simple-io',
            '--no-display-prompt',
            '--color',
            'off',
            '--reasoning',
            'off',
            '--temp',
            '0',
            '-n',
            str(min(2048, len(texto) + 200)),
            '-c',
            '4096',
            '--no-warmup',
            '-o',
            str(p / 'out.txt'),
        ]
        if not placa:
            # Sem isto, o llama.cpp usa qualquer placa que encontrar. Com menos threads e sem espera
            # ativa, ele não trava quando outros programas ocupam o processador.
            cmd += ['--device', 'none', '--threads', str(min(4, os.cpu_count() or 4)), '--poll', '0']
        r = subprocess.run(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=timeout,
            creationflags=0x08000000 if os.name == 'nt' else 0,
        )
        if r.returncode:
            raise RuntimeError('O motor local de correção falhou. Nada foi enviado para fora.')
        out = (p / 'out.txt').read_text(encoding='utf-8', errors='replace')
    saida = _limpa_saida(out).replace(QUEBRA.strip(), '\n')
    saida = '\n'.join(line.strip() for line in saida.split('\n'))
    return saida, time.perf_counter() - started


def revisar(texto: str, placa: bool = False) -> tuple[str, str, float]:
    """Correção completa: modelo, trava e passada fixa. Devolve (texto final, aviso, segundos).
    Se a trava recusar o modelo, fica só a passada fixa de acentos, que nunca troca palavra."""
    if len(texto) > MAX_CHARS:
        return texto, f'texto longo demais (até {MAX_CHARS} caracteres)', 0.0
    started = time.perf_counter()
    try:
        saida, _ = corrigir(texto, placa)
        saida = abreviacoes(texto, saida)
        aviso = seguro(texto, saida)
    except subprocess.TimeoutExpired:
        saida, aviso = texto, f'o computador está ocupado e o corretor passou de {LIMITE:.0f} segundos'
    except Exception as exc:
        saida, aviso = texto, 'modelo indisponível: ' + type(exc).__name__
    final = acentuar(saida if not aviso else texto)
    return final, aviso, time.perf_counter() - started


def _base(word: str) -> str:
    word = unicodedata.normalize('NFD', word.lower())
    return ''.join(c for c in word if unicodedata.category(c) != 'Mn')


def _palavras(text: str) -> list[str]:
    return [_base(w) for w in re.findall(r'\w+', text)]


def _emojis(text: str) -> list[str]:
    return [c for c in text if unicodedata.category(c) == 'So']


NEGACOES = {'nao', 'nunca', 'nem', 'jamais', 'nenhum', 'nenhuma', 'ninguem', 'nada'}


def seguro(original: str, corrigido: str) -> str:
    """Vazio quando a correção pode entrar; senão, o motivo da recusa."""
    if not corrigido.strip():
        return 'o modelo devolveu texto vazio'
    a, b = _palavras(original), _palavras(corrigido)
    if re.findall(r'\d+', original) != re.findall(r'\d+', corrigido):
        return 'mudaria um número'
    if sum(w in NEGACOES for w in a) != sum(w in NEGACOES for w in b):
        return 'mudaria uma negação'
    if _emojis(original) != _emojis(corrigido):
        return 'mudaria um emoji'
    if original.count('\n') != corrigido.count('\n'):
        return 'mudaria as quebras de linha'
    if not 0.85 <= (len(corrigido) + 1) / (len(original) + 1) <= 1.2:
        return 'mudaria o tamanho do texto'
    # Palavra por palavra, sem acento: correção de grafia mexe pouco; reescrita mexe muito.
    words = difflib.SequenceMatcher(a=a, b=b, autojunk=False)
    if words.ratio() < 0.8:
        return 'trocaria palavras demais'
    for tag, i1, i2, j1, j2 in words.get_opcodes():
        if tag == 'equal':
            continue
        before, after = ' '.join(a[i1:i2]), ' '.join(b[j1:j2])
        if tag in ('insert', 'delete') and len(before + after) > 4:
            return 'acrescentaria ou tiraria palavras'
        if tag == 'replace' and difflib.SequenceMatcher(a=before, b=after).ratio() < 0.6:
            return 'trocaria uma palavra por outra'
    return ''


def mudancas(original: str, corrigido: str) -> int:
    """Quantas palavras mudaram (com acento), para o aviso na tela."""
    a, b = re.findall(r'\w+', original), re.findall(r'\w+', corrigido)
    ops = difflib.SequenceMatcher(a=a, b=b, autojunk=False).get_opcodes()
    return sum(max(i2 - i1, j2 - j1) for tag, i1, i2, j1, j2 in ops if tag != 'equal')
