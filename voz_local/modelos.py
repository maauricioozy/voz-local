"""Qual modelo de fala usar neste computador, e onde os modelos ficam.

Com placa NVIDIA, o app usa o modelo grande (large-v3-turbo). Sem placa, usa o modelo
small no processador: ocupa menos, responde num tempo aceitável e erra mais palavras.

Este arquivo só usa a biblioteca padrão, porque o instalador o lê antes de existir qualquer
dependência. O aplicativo nunca baixa nada: quem baixa é o instalador, com o tamanho avisado.
"""

from __future__ import annotations

import ctypes
import dataclasses
import os
from pathlib import Path
import sys

MODOS = {
    'auto': 'Automático (recomendado)',
    'placa': 'Placa NVIDIA, modelo grande',
    'processador': 'Processador, modelo menor',
    'manual': 'Escolher à mão',
}
# Precisão das contas e largura da busca. No processador, a busca curta economiza tempo.
BUSCA = {'cuda': ('float16', 5), 'cpu': ('int8', 1)}
# O modelo grande ocupou até 2,9 GB da placa nos nossos testes. Abaixo disto ele disputaria memória com a tela.
MEMORIA_MINIMA = 4 * 1000**3


@dataclasses.dataclass(frozen=True)
class Arquivo:
    nome: str
    tamanho: int
    sha256: str  # em grupos de 8, para conferir a olho

    @property
    def resumo(self) -> str:
        return self.sha256.replace(' ', '')


@dataclasses.dataclass(frozen=True)
class Modelo:
    """Um modelo publicado no Hugging Face, preso a uma revisão e conferido por SHA-256."""

    chave: str
    nome: str
    repositorio: str
    revisao: str
    arquivos: tuple[Arquivo, ...]

    @property
    def tamanho(self) -> int:
        return sum(a.tamanho for a in self.arquivos)

    def endereco(self, arquivo: Arquivo) -> str:
        return f'https://huggingface.co/{self.repositorio}/resolve/{self.revisao}/{arquivo.nome}'


GRANDE = Modelo(
    'grande',
    'large-v3-turbo',
    'mobiuslabsgmbh/faster-whisper-large-v3-turbo',
    '0a363e9161cbc7ed1431c9597a8ceaf0c4f78fcf',
    (
        Arquivo(
            'config.json', 2263, 'b0253ea6 c0d3bea6 b1e19e91 a02acfd3 b53f4467 362efcb5 a3e6b16c 9b3a9b7e'
        ),
        Arquivo(
            'preprocessor_config.json',
            340,
            '7ccc62c6 f2765af1 f3b46c00 c9b58944 26835a05 021c8b9c 01eecb6d fb542711',
        ),
        Arquivo(
            'tokenizer.json',
            2710337,
            '297b1337 2ac43916 285644fb 9687add3 cc62ee2a 1adb60da 3dc25cc9 4c1871fd',
        ),
        Arquivo(
            'vocabulary.json',
            1068114,
            'c69260f2 ab26d659 b7c398f9 a2b2b48e d0df16c3 b47d7326 782fd9cb a71690c1',
        ),
        Arquivo(
            'model.bin', 1617884929, 'e76620f8 3d5f5b69 efd3d87e 3dc180c1 bd21df9f bebacfd4 335e5e1e fcc018da'
        ),
    ),
)
PEQUENO = Modelo(
    'pequeno',
    'small',
    'Systran/faster-whisper-small',
    '536b0662742c02347bc0e980a01041f333bce120',
    (
        Arquivo(
            'config.json', 2370, 'b55496ac 7940a7ae 47d2c01e ab40edfd 8701feec 1229d9cc e3b40014 383fb828'
        ),
        Arquivo(
            'tokenizer.json',
            2203239,
            'fb7b6319 1e9bb045 082c79fd 742a3106 a12c9951 3ab30df4 a0d47fa6 cb6fd0ab',
        ),
        Arquivo(
            'vocabulary.txt',
            459861,
            '34ce3fe1 c5041027 b3f8d429 12270993 f986dbc4 bb34cf27 f951e34a 1e453913',
        ),
        Arquivo(
            'model.bin', 483546902, '3e305921 506d8872 816023e4 c273e75d 2419fb89 b24da97b 4fe7bce1 4170d671'
        ),
    ),
)
# Separa quem falou na reunião. Sem ele a separação funciona por um método mais simples.
VOZES = Modelo(
    'vozes',
    'wespeaker-resnet34',
    'Wespeaker/wespeaker-voxceleb-resnet34-LM',
    'f0c48c298fd835726c27956a5d617bad7115627e',
    (
        Arquivo(
            'voxceleb_resnet34_LM.onnx',
            26530309,
            '7bb2f06e 9df17cdf 1ef14ee8 a15ab08e d28e8d0e f5054ee1 35741560 df2ec068',
        ),
    ),
)
# Correção de texto, opcional: o modelo de linguagem e o programa que o executa.
CORRETOR = Modelo(
    'corretor',
    'qwen3-1.7b',
    'unsloth/Qwen3-1.7B-GGUF',
    'd7f544eead698dbd1f15126ef60b45a1e1933222',
    (
        Arquivo(
            'Qwen3-1.7B-Q4_K_M.gguf',
            1107409472,
            'b139949c 5bd74937 ad8ed8c8 cf3d9ffb 1e99c866 c823204d c42c0d91 fa181897',
        ),
    ),
)
LLAMA_VERSAO = 'b13368'
# O pacote Vulkan traz os dois caminhos: placa de vídeo e processador.
LLAMA = Arquivo(
    f'llama-{LLAMA_VERSAO}-bin-win-vulkan-x64.zip',
    30696248,
    '77549767 d85ad0fa 04d8c582 3394baad 7b24ee03 2e2f444b 065c65d5 1e125a07',
)
LLAMA_ENDERECO = f'https://github.com/ggml-org/llama.cpp/releases/download/{LLAMA_VERSAO}/{LLAMA.nome}'
MODELOS = {m.chave: m for m in (GRANDE, PEQUENO, VOZES, CORRETOR)}


def pasta_dos_modelos() -> Path:
    """Fora da pasta de dados: apagar os ditados não obriga a baixar tudo de novo."""
    escolhida = os.environ.get('VOZ_LOCAL_MODELOS')
    if escolhida:
        return Path(escolhida).expanduser().resolve()
    if sys.platform == 'win32':
        return Path(os.environ['LOCALAPPDATA']) / 'Voz Local' / 'modelos'
    return Path.home() / '.local/share/voz-local/modelos'


def nome_do_modelo(pasta: str) -> str:
    """Nome legível a partir da pasta, inclusive quando ela é uma cópia do cache do Hugging Face."""
    for modelo in MODELOS.values():
        if (
            Path(pasta).name == modelo.nome
            or 'models--' + modelo.repositorio.replace('/', '--') in Path(pasta).parts
        ):
            return modelo.nome
    return Path(pasta).name


def completo(pasta: Path, modelo: Modelo) -> bool:
    """Todos os arquivos presentes e do tamanho certo. O conteúdo foi conferido ao baixar."""
    try:
        return all((pasta / a.nome).stat().st_size == a.tamanho for a in modelo.arquivos)
    except OSError:
        return False


def achar(modelo: Modelo) -> str:
    """Pasta do modelo neste computador, ou vazio. Aproveita o cache do Hugging Face, se houver."""
    propria = pasta_dos_modelos() / modelo.nome
    if completo(propria, modelo):
        return str(propria)
    cache = Path(os.environ.get('HF_HOME') or Path.home() / '.cache/huggingface') / 'hub'
    repo = cache / ('models--' + modelo.repositorio.replace('/', '--'))
    try:
        principal = (repo / 'refs/main').read_text(encoding='utf-8').strip()
    except (OSError, UnicodeError):
        principal = ''
    pastas = sorted((repo / 'snapshots').glob('*'), key=lambda p: (p.name == principal, p.name), reverse=True)
    return next((str(p) for p in pastas if completo(p, modelo)), '')


@dataclasses.dataclass(frozen=True)
class Placa:
    nome: str
    memoria: int


def placa_nvidia() -> Placa | None:
    """Pergunta ao driver da NVIDIA, sem reservar memória da placa. None quando não há placa."""
    if sys.platform != 'win32':
        return None
    try:
        cuda = ctypes.WinDLL('nvcuda.dll')
        quantas, placa, memoria = ctypes.c_int(), ctypes.c_int(), ctypes.c_size_t()
        nome = ctypes.create_string_buffer(128)
        for falhou in (
            cuda.cuInit(0),
            cuda.cuDeviceGetCount(ctypes.byref(quantas)),
            not quantas.value or cuda.cuDeviceGet(ctypes.byref(placa), 0),
            cuda.cuDeviceGetName(nome, len(nome), placa),
            cuda.cuDeviceTotalMem_v2(ctypes.byref(memoria), placa),
        ):
            if falhou:
                return None
        return Placa(nome.value.decode('utf-8', 'replace'), memoria.value)
    except (OSError, AttributeError):
        return None


def placa_serve(placa: Placa | None) -> bool:
    return placa is not None and placa.memoria >= MEMORIA_MINIMA


def pastas_cuda() -> list[Path]:
    """Onde procurar as bibliotecas da NVIDIA: as do próprio app, as pedidas por variável e o CUDA Toolkit."""
    pastas = [Path(p) for p in os.environ.get('VOZ_LOCAL_CUDA_DIRS', '').split(os.pathsep) if p]
    for prefixo in dict.fromkeys((sys.prefix, sys.base_prefix)):
        site = Path(prefixo) / 'Lib/site-packages'
        pastas += [site / 'nvidia/cublas/bin', site / 'nvidia/cudnn/bin']
    if os.environ.get('CUDA_PATH'):
        pastas.append(Path(os.environ['CUDA_PATH']) / 'bin')
    return [p for p in pastas if p.is_dir()]


def bibliotecas_cuda() -> bool:
    return any((p / 'cublas64_12.dll').is_file() for p in pastas_cuda())


@dataclasses.dataclass(frozen=True)
class Escolha:
    """O que vai para a configuração: pasta do modelo, onde roda e com que busca."""

    modelo: str
    pasta: str
    device: str
    compute_type: str
    beam_size: int
    aviso: str = ''


def _na_placa(pasta: str) -> Escolha:
    return Escolha('large-v3-turbo', pasta, 'cuda', *BUSCA['cuda'])


def _no_processador(motivo: str) -> Escolha:
    pequeno, grande = achar(PEQUENO), achar(GRANDE)
    if not pequeno and not grande:
        return Escolha(
            '',
            '',
            'cpu',
            *BUSCA['cpu'],
            'Nenhum modelo de voz neste computador. Rode o INSTALAR.cmd para baixar.',
        )
    if pequeno:
        return Escolha(
            'small',
            pequeno,
            'cpu',
            *BUSCA['cpu'],
            f'{motivo} O ditado usa o processador e o modelo small: demora mais e erra mais palavras do que com placa.',
        )
    return Escolha(
        'large-v3-turbo',
        grande,
        'cpu',
        *BUSCA['cpu'],
        f'{motivo} O modelo grande está rodando no processador e demora bem mais. Para acelerar, rode o INSTALAR.cmd e escolha o modelo small.',
    )


def escolher(modo: str = 'auto') -> Escolha:
    """Escolhe com o que existe agora. Falta de placa, de biblioteca ou de arquivo nunca impede o uso."""
    if modo == 'processador':
        return _no_processador('Você escolheu o processador.')
    placa = placa_nvidia()
    grande = achar(GRANDE)
    if placa is None:
        motivo = 'Não achei uma placa NVIDIA.'
    elif modo != 'placa' and not placa_serve(placa):
        motivo = f'A {placa.nome} tem menos de 4 GB de memória.'
    elif not bibliotecas_cuda():
        motivo = f'Faltam as bibliotecas da NVIDIA para usar a {placa.nome}. O INSTALAR.cmd baixa.'
    elif not grande:
        motivo = f'Falta o modelo grande para usar a {placa.nome}. O INSTALAR.cmd baixa.'
    else:
        return _na_placa(grande)
    return _no_processador(motivo)


def sem_placa() -> Escolha:
    """Saída de emergência: a placa existe, mas não abriu. Driver antigo ou memória ocupada."""
    return _no_processador('A placa NVIDIA não abriu agora.')
