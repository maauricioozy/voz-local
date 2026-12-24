"""Instalador do Voz Local. No dia a dia, abra o INSTALAR.cmd com dois cliques.

Pergunta tudo no começo, mostra o que vai baixar e só então trabalha. Fica na pasta do usuário, sem
senha de administrador. A versão nova só entra no lugar da antiga depois que o motor de voz funciona.
Rodar de novo atualiza o programa e mantém os dados.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
import datetime as dt
import ensurepip
import json
import os
from pathlib import Path
import re
import struct
import subprocess
import sys
import time

AQUI = Path(__file__).resolve().parent
RAIZ = AQUI.parent
sys.path.insert(0, str(RAIZ))

import pecas  # noqa: E402
from pecas import Problema, tamanho  # noqa: E402
from voz_local import __version__, modelos, startup  # noqa: E402
from voz_local.core import atomic_json, home_dir  # noqa: E402

PYTHONS = ((3, 11), (3, 14))
# Medido em 23/12/2026 com o Python 3.13: o que o pip baixa e quanto ocupa depois de instalado.
APOIO, APOIO_NO_DISCO = 206_000_000, 680_000_000
NVIDIA, NVIDIA_NO_DISCO = 630_000_000, 960_000_000
# O Windows comum para em 259 letras, e o arquivo mais fundo do PySide6 usa 169 delas.
# Numa atualização, ele passa pela pasta de nome mais comprido.
CAMINHO_MAIOR = 259 - 169 - len('/python.anterior/')
SEM_JANELA = 0x08000000


class Cancelado(Exception):
    pass


@dataclass
class Plano:
    placa: bool
    correcao: bool
    com_windows: bool

    @property
    def modelos(self) -> list[modelos.Modelo]:
        escolhidos = [modelos.GRANDE if self.placa else modelos.PEQUENO, modelos.VOZES]
        return escolhidos + ([modelos.CORRETOR] if self.correcao else [])

    @property
    def faltam(self) -> list[modelos.Modelo]:
        return [m for m in self.modelos if not modelos.achar(m)]

    @property
    def lista(self) -> Path:
        return AQUI / ('requirements-gpu.txt' if self.placa else 'requirements.txt')

    @property
    def identidade(self) -> str:
        """O que define o Python do app: se nada disto mudou, o que está instalado continua valendo."""
        listas = dict.fromkeys([AQUI / 'requirements.txt', self.lista])
        return ' '.join([sys.version.split()[0], sys.base_prefix, *map(pecas.resumo, listas)])

    @property
    def python_pronto(self) -> bool:
        programa = startup.pasta_do_programa()
        instalado = pecas.marca(programa).get('python') == self.identidade
        return instalado and (programa / 'python/Scripts/pythonw.exe').is_file()


# Conversa ----------------------------------------------------------------------------


class Conversa:
    """Perguntas e andamento. No modo automático, vale a resposta padrão de cada pergunta."""

    def __init__(self, automatico: bool) -> None:
        self.automatico = automatico
        self.passo = 0

    def dizer(self, texto: str = '') -> None:
        print(texto, flush=True)

    def etapa(self, texto: str) -> None:
        self.passo += 1
        self.dizer(f'\n[{self.passo}/5] {texto}')

    def ler(self, pergunta: str) -> str:
        try:
            return input(pergunta).strip().lower()
        except EOFError:
            raise Cancelado from None

    def sim(self, pergunta: str, padrao: bool) -> bool:
        if self.automatico:
            return padrao
        while True:
            resposta = self.ler(f'{pergunta} [{"S/n" if padrao else "s/N"}] ')
            if not resposta:
                return padrao
            if resposta[0] in 'sn':
                return resposta[0] == 's'
            self.dizer('  Responda S para sim ou N para não.')

    def opcao(self, quantas: int, padrao: int) -> int:
        if self.automatico:
            return padrao
        while True:
            resposta = self.ler(f'Escolha [{padrao}] ') or str(padrao)
            if resposta.isdigit() and 1 <= int(resposta) <= quantas:
                return int(resposta)
            self.dizer(f'  Digite um número de 1 a {quantas}.')

    def barra(self, rotulo: str):
        """Uma linha que se atualiza na tela; num arquivo, uma linha a cada 10%."""
        inicio = time.monotonic()
        visto = {'quando': 0.0, 'parte': -1, 'de': None}

        def avisar(feito: int, total: int) -> None:
            agora = time.monotonic()
            if visto['de'] is None:
                visto['de'] = feito
            fim = feito >= total
            if sys.stdout.isatty():
                if not fim and agora - visto['quando'] < 0.25:
                    return
                visto['quando'] = agora
                ritmo = (feito - visto['de']) / max(0.1, agora - inicio)
                cheio = int(24 * feito / total)
                falta = f'faltam {duracao((total - feito) / ritmo)}' if ritmo > 0 and not fim else ''
                linha = f'  {rotulo:20} {"█" * cheio}{"░" * (24 - cheio)} {feito / total:4.0%} de {tamanho(total)}  {falta}'
                print('\r' + linha[:110].ljust(110), end='\n' if fim else '', flush=True)
            elif int(10 * feito / total) > visto['parte']:
                visto['parte'] = int(10 * feito / total)
                self.dizer(f'  {rotulo}: {feito / total:.0%} de {tamanho(total)}')

        return avisar


def duracao(segundos: float) -> str:
    return f'{segundos:.0f} s' if segundos < 90 else f'{segundos / 60:.0f} min'


# Conferências ------------------------------------------------------------------------


def conferir_computador() -> None:
    if sys.platform != 'win32':
        raise Problema('O Voz Local só funciona no Windows 10 ou 11.')
    if sys.getwindowsversion().build < 17763:
        raise Problema('O Voz Local precisa do Windows 10 de 2018 (versão 1809) ou mais novo.')
    versao = sys.version_info[:2]
    if struct.calcsize('P') != 8 or not PYTHONS[0] <= versao <= PYTHONS[1]:
        raise Problema(
            'Este Python não serve. Use o INSTALAR.cmd, que procura ou instala o certo (3.11 a 3.14, 64 bits).'
        )
    if 'windowsapps' in str(sys.base_prefix).lower():
        # O Python da loja grava numa pasta escondida só dele, e os atalhos não a encontram.
        raise Problema(
            'O Python da Microsoft Store não serve aqui. Feche e abra o INSTALAR.cmd, que oferece o de python.org.'
        )


def conferir_pasta(programa: Path) -> None:
    if programa.exists() and any(programa.iterdir()) and not pecas.marca(programa):
        raise Problema(f'A pasta {programa} já existe e não foi criada por este instalador. Não mexi nela.')
    if len(str(programa)) > CAMINHO_MAIOR:
        raise Problema(
            f'O caminho {programa} é comprido demais para o Windows.\n'
            'Crie a variável de ambiente VOZ_LOCAL_PROGRAMA com uma pasta curta, como C:\\VozLocal, e rode de novo.'
        )


def conferir_espaco(plano: Plano) -> None:
    precisa = sum(m.tamanho for m in plano.faltam)
    if not plano.python_pronto:
        precisa += APOIO_NO_DISCO + (NVIDIA_NO_DISCO if plano.placa else 0)
    livre = pecas.espaco_livre(startup.pasta_do_programa())
    if livre < precisa + 1e9:
        raise Problema(
            f'Falta espaço no disco: a instalação ocupa {tamanho(precisa)} e só há {tamanho(livre)} livres.\n'
            'Libere espaço e rode de novo.'
        )


def planejar(args, antes: dict, conversa: Conversa) -> Plano:
    placa = modelos.placa_nvidia()
    usar = modelos.placa_serve(placa)
    conversa.dizer('Seu computador')
    if usar:
        conversa.dizer(f'  Placa de vídeo: {placa.nome}, {placa.memoria / 2**30:.0f} GB de memória.')
        if not (args.placa or args.processador):
            baixa = tamanho(modelos.GRANDE.tamanho + NVIDIA + APOIO)
            menos = tamanho(modelos.PEQUENO.tamanho + APOIO)
            conversa.dizer('\nOnde o Voz Local deve transcrever?')
            conversa.dizer(
                f'  1  Na placa de vídeo: mais rápido e erra menos. Baixa até {baixa}. Recomendado.'
            )
            conversa.dizer(f'  2  No processador: mais lento e erra mais. Baixa até {menos}.')
            usar = conversa.opcao(2, 2 if antes.get('modelo') == 'processador' else 1) == 1
    else:
        conversa.dizer(
            f'  A {placa.nome} tem menos de 4 GB de memória.' if placa else '  Não achei uma placa NVIDIA.'
        )
        conversa.dizer('  O ditado vai usar o processador, com um modelo de voz menor.')
        conversa.dizer('  Funciona, mas demora mais e erra mais palavras do que num computador com placa.')
    if args.placa and not placa:
        raise Problema('Você pediu a placa, mas não achei uma placa NVIDIA com o driver instalado.')
    usar = (usar or args.placa) and not args.processador
    if not conversa.automatico:
        conversa.dizer()
    com_windows = args.com_windows or conversa.sim(
        'Abrir o Voz Local junto com o Windows?', antes.get('start_with_windows') is True
    )
    correcao = args.correcao or pecas.corretor_instalado()
    if not correcao and not conversa.automatico:
        baixa = tamanho(modelos.CORRETOR.tamanho + modelos.LLAMA.tamanho)
        conversa.dizer('\nHá um corretor de texto opcional: Ctrl + Shift + Win arruma acentos e pontuação')
        conversa.dizer(f'do que você digitou em qualquer campo. Baixa mais {baixa}. Dá para instalar depois.')
        correcao = conversa.sim('Instalar o corretor?', False)
    return Plano(usar, correcao, com_windows)


def mostrar(plano: Plano, conversa: Conversa) -> None:
    linhas = [] if plano.python_pronto else [('Programas de apoio (Python)', APOIO)]
    if linhas and plano.placa:
        linhas.append(('Bibliotecas da NVIDIA', NVIDIA))
    nomes = {
        'grande': 'Modelo de voz large-v3-turbo',
        'pequeno': 'Modelo de voz small',
        'vozes': 'Modelo que separa quem falou',
        'corretor': 'Corretor de texto',
    }
    linhas += [(nomes[m.chave], m.tamanho) for m in plano.faltam]
    if plano.correcao and not pecas.llama_em_dia():
        linhas.append(('Programa do corretor (llama.cpp)', modelos.LLAMA.tamanho))
    if linhas:
        conversa.dizer('\nO que vai ser baixado, no máximo')
        for nome, bytes_ in linhas:
            conversa.dizer(f'  {nome:32}{tamanho(bytes_):>8}')
        conversa.dizer(f'  {"Total":32}{tamanho(sum(b for _, b in linhas)):>8}')
    else:
        conversa.dizer('\nNada para baixar: as peças já estão neste computador.')
    prontos = [m.nome for m in plano.modelos if m not in plano.faltam]
    if linhas and prontos:
        conversa.dizer(f'  Já está neste computador: {", ".join(prontos)}.')
    conversa.dizer('\nOnde fica')
    conversa.dizer(f'  Programa    {startup.pasta_do_programa()}')
    conversa.dizer(f'  Modelos     {modelos.pasta_dos_modelos()}')
    conversa.dizer(f'  Seus dados  {home_dir()}')
    conversa.dizer('\nNão pede senha de administrador. Depois de instalado, o ditado funciona sem internet.')


# Etapas ------------------------------------------------------------------------------


def rodar(comando: list, diario: Path, cada_linha=lambda linha: None, **opcoes) -> int:
    """Roda sem abrir janela e guarda a saída completa no diário, para achar a causa de um erro."""
    with diario.open('a', encoding='utf-8') as f:
        f.write(f'\n$ {" ".join(map(str, comando))}\n')
        processo = subprocess.Popen(
            [str(parte) for parte in comando],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding='utf-8',
            errors='replace',
            creationflags=SEM_JANELA,
            env={**os.environ, 'PYTHONUTF8': '1', 'PIP_DISABLE_PIP_VERSION_CHECK': '1'},
            **opcoes,
        )
        for linha in processo.stdout:
            f.write(linha)
            cada_linha(linha.strip())
        return processo.wait()


def preparar_python(programa: Path, plano: Plano, diario: Path, conversa: Conversa) -> Path:
    """Um Python só do app, com as versões exatas da lista. Devolve a pasta dele."""
    if plano.python_pronto:
        conversa.dizer('  Já estão instalados.')
        return programa / 'python'
    nova = programa / 'python.novo'
    pecas.apagar(nova)
    programa.mkdir(parents=True, exist_ok=True)
    if rodar([sys.executable, '-m', 'venv', nova], diario):
        raise Problema(f'Não consegui preparar o Python do app. Detalhes em {diario}')

    # O pip que vem com o Python só informa o andamento a partir da versão 24.1.
    andamento = tuple(int(n) for n in ensurepip.version().split('.')[:2]) >= (24, 1)
    barra, erro = None, ''

    def mostrar_pacote(linha: str) -> None:
        nonlocal barra, erro
        baixando = re.match(r'Downloading (\S+?)-(\d\S*?)-\S+ \((.+)\)', linha)
        quanto = re.match(r'Progress (\d+) of (\d+)', linha)
        if baixando and andamento:
            barra = conversa.barra(baixando[1])
        elif baixando:
            conversa.dizer(f'  {baixando[1]}  {baixando[3]}')
        elif quanto and barra:
            barra(int(quanto[1]), int(quanto[2]))
        elif linha.startswith('ERROR'):
            erro = linha + '\n'
        elif linha.startswith('Installing collected packages'):
            conversa.dizer('  Instalando. Leva um ou dois minutos.')

    pip = [nova / 'Scripts/python.exe', '-m', 'pip', 'install', '--no-input', '--only-binary', ':all:']
    pip += ['--no-cache-dir']  # o cache do pip ficaria no perfil da pessoa, com até 839 MB que ninguém apaga
    if rodar(
        [*pip, '--progress-bar', 'raw' if andamento else 'off', '-r', plano.lista], diario, mostrar_pacote
    ):
        raise Problema(
            f'Não consegui instalar os programas de apoio. Confira a internet e rode de novo.\n{erro}Detalhes em {diario}'
        )
    return nova


def testar_motor(python: Path, app: Path, modo: str, diario: Path) -> dict:
    """Carrega o modelo de verdade, com o Python e o código que vão ser instalados."""
    saida = diario.with_name('teste-do-motor.json')
    saida.unlink(missing_ok=True)
    comando = [python / 'Scripts/python.exe', '-m', 'voz_local.diagnostico', '--modo', modo, '--json', saida]
    rodar(comando, diario, cwd=app)
    try:
        return json.loads(saida.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {'ok': False, 'erro': 'o motor de voz fechou sem responder', 'device': ''}
    finally:
        saida.unlink(missing_ok=True)


def instalar(args, conversa: Conversa) -> None:
    conferir_computador()
    programa = startup.pasta_do_programa()
    conferir_pasta(programa)
    instalado = pecas.marca(programa)
    if instalado.get('versao'):
        conversa.dizer(f'Versão instalada: {instalado["versao"]}. Vou atualizar e manter os seus dados.\n')
    plano = planejar(args, pecas.ler_configuracoes(), conversa)
    mostrar(plano, conversa)
    if not conversa.automatico:
        conversa.dizer()
    if not conversa.sim('Posso começar?', True):
        raise Cancelado
    conferir_espaco(plano)
    diario = home_dir().parent / 'instalacao.log'
    diario.parent.mkdir(parents=True, exist_ok=True)
    diario.write_text(f'Voz Local {__version__}, {dt.datetime.now():%d/%m/%Y %H:%M}\n', encoding='utf-8')
    if not instalado:
        # A pasta fica marcada desde já: uma instalação interrompida pode ser refeita ou removida.
        atomic_json(programa / pecas.MARCA, {'app': startup.APP_ID, 'versao': '', 'python': ''})

    conversa.etapa('Programas de apoio')
    identidade = plano.identidade  # a placa pode falhar no teste, mas o Python preparado é este
    python = preparar_python(programa, plano, diario, conversa)

    conversa.etapa('Modelos de voz')
    for modelo in plano.faltam:
        pecas.baixar_modelo(modelo, conversa.barra)
    if plano.correcao:
        pecas.baixar_llama(conversa.barra)
    conversa.dizer('  Prontos e conferidos.')

    conversa.etapa('Teste do motor de voz')
    app = programa / 'app.novo'
    pecas.copiar_app(RAIZ, app)
    teste = testar_motor(python, app, 'placa' if plano.placa else 'processador', diario)
    if plano.placa and (not teste['ok'] or teste['device'] != 'cuda'):
        conversa.dizer(f'  A placa não funcionou: {teste.get("erro") or teste.get("aviso")}')
        conversa.dizer('  Vou usar o processador, com o modelo menor. Dá para tentar a placa de novo depois.')
        plano.placa = False
        for modelo in plano.faltam:
            pecas.baixar_modelo(modelo, conversa.barra)
        teste = testar_motor(python, app, 'processador', diario)
    if not teste['ok']:
        raise Problema(
            f'O motor de voz não abriu: {teste["erro"]}\n'
            f'Se havia uma versão instalada, ela continua como estava. Detalhes em {diario}'
        )
    onde = 'na placa NVIDIA' if teste['device'] == 'cuda' else 'no processador'
    segundos = f'{teste["carregar_s"]:.1f}'.replace('.', ',')
    conversa.dizer(f'  Funcionou: modelo {teste["modelo"]}, {onde}. Abriu em {segundos} s.')

    conversa.etapa('Programa e atalhos')
    while not pecas.fechar_app():
        if conversa.automatico:
            raise Problema('O Voz Local está aberto. Feche pelo ícone perto do relógio e rode de novo.')
        conversa.ler('  Feche o Voz Local pelo ícone perto do relógio e tecle Enter. ')
    if python != programa / 'python':
        pecas.trocar(python, programa / 'python')
    pecas.trocar(app, programa / 'app')
    quando = f'{dt.datetime.now():%Y-%m-%d %H:%M}'
    atomic_json(
        programa / pecas.MARCA,
        {'app': startup.APP_ID, 'versao': __version__, 'python': identidade, 'quando': quando},
    )
    gravar_escolhas(plano)
    base = Path(sys.base_prefix) / 'python.exe'
    pecas.criar_atalhos(programa, base)
    startup.configure_startup(plano.com_windows, programa)
    pecas.registrar(programa, base, __version__)
    conversa.dizer('  Pronto.')

    conversa.etapa('Tudo certo')
    conversa.dizer('  Para abrir: Menu Iniciar, Voz Local. Ele fica perto do relógio.')
    conversa.dizer('  Para ditar: clique onde quer escrever, segure Ctrl + Alt, fale e solte.')
    conversa.dizer('  Para remover: Menu Iniciar, Desinstalar Voz Local.')
    if not args.sem_abrir and conversa.sim('\nAbrir o Voz Local agora?', True):
        subprocess.Popen(
            [programa / 'python/Scripts/pythonw.exe', '-m', 'voz_local.app'], cwd=programa / 'app'
        )


def gravar_escolhas(plano: Plano) -> None:
    """Muda só o que foi perguntado. O resto das configurações fica como estava."""
    antes = pecas.ler_configuracoes()
    depois = antes | {'start_with_windows': plano.com_windows}
    if antes.get('modelo') != 'manual':
        recomendado = modelos.placa_serve(modelos.placa_nvidia())
        if plano.placa != recomendado:
            depois['modelo'] = 'placa' if plano.placa else 'processador'
        elif recomendado or 'modelo' not in antes:
            # No automático, uma placa nova entra em uso sozinha.
            depois['modelo'] = 'auto'
    if plano.correcao:
        depois['fix_text_enabled'] = True
    if depois != antes:
        atomic_json(home_dir() / 'settings.json', depois)


def main() -> int:
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    parser = argparse.ArgumentParser(description='Instala ou atualiza o Voz Local para o usuário atual.')
    parser.add_argument('--sim', action='store_true', help='não pergunta nada: usa as respostas recomendadas')
    parser.add_argument('--sem-abrir', action='store_true', help='não abre o app no fim')
    parser.add_argument('--com-windows', action='store_true', help='abre o app junto com o Windows')
    parser.add_argument('--correcao', action='store_true', help='instala também o corretor de texto opcional')
    onde = parser.add_mutually_exclusive_group()
    onde.add_argument('--placa', action='store_true', help='usa a placa NVIDIA')
    onde.add_argument('--processador', action='store_true', help='usa o processador, mesmo com placa')
    args = parser.parse_args()
    conversa = Conversa(args.sim)
    conversa.dizer(f'Voz Local {__version__}')
    conversa.dizer('Ditado e transcrição de reunião no seu computador.\n')
    try:
        instalar(args, conversa)
        return 0
    except Problema as erro:
        conversa.dizer(f'\nNão deu certo.\n{erro}')
    except (Cancelado, KeyboardInterrupt):
        conversa.dizer('\nInstalação interrompida. Se rodar de novo, o que já baixou é aproveitado.')
    except OSError as erro:
        conversa.dizer(
            f'\nNão deu certo: {erro}\nRode de novo. Se repetir, abra um aviso no GitHub com esta mensagem.'
        )
    return 1


if __name__ == '__main__':
    raise SystemExit(main())
