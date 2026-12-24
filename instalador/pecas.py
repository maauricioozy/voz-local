"""Peças do instalador e do desinstalador.

Só biblioteca padrão: este arquivo roda antes de existir qualquer dependência. Tudo fica na pasta
do usuário, sem senha de administrador, e nada é apagado fora do que o próprio instalador criou.
"""

from __future__ import annotations

import contextlib
import ctypes
import hashlib
import http.client
import json
import os
from pathlib import Path
import shutil
import time
import urllib.request
import zipfile

from voz_local import modelos, startup
from voz_local.core import home_dir, private_dir

# VOZ_LOCAL_CHAVE existe para testar o instalador sem aparecer na lista de aplicativos.
CHAVE = os.environ.get('VOZ_LOCAL_CHAVE') or (
    r'Software\Microsoft\Windows\CurrentVersion\Uninstall\Voz Local'
)
MARCA = 'instalacao.json'
PACOTE = 'pacote.txt'
# O que vai do repositório para a pasta do programa.
PARTES = ('voz_local', 'assets', 'instalador', 'LICENSE', 'docs/LICENCAS-DE-TERCEIROS.md')


class Problema(Exception):
    """Falha que a pessoa consegue entender e resolver. A mensagem vai direto para a tela."""


def tamanho(quantos: float) -> str:
    if quantos >= 1e9:
        return f'{quantos / 1e9:.1f} GB'.replace('.', ',')
    return f'{max(1, round(quantos / 1e6))} MB'


def pesar(pasta: Path) -> int:
    try:
        return sum(p.stat().st_size for p in pasta.rglob('*') if p.is_file())
    except OSError:
        return 0


def espaco_livre(pasta: Path) -> int:
    while not pasta.exists():
        pasta = pasta.parent
    return shutil.disk_usage(pasta).free


# Arquivos e pastas -------------------------------------------------------------------


def apagar(alvo: Path) -> None:
    """Apaga uma pasta ou um arquivo. O antivírus às vezes segura um arquivo por instantes: insiste."""
    for espera in (0.2, 0.5, 1, 2, None):
        try:
            if alvo.is_dir() and not alvo.is_symlink():
                shutil.rmtree(alvo)
            else:
                alvo.unlink(missing_ok=True)
            return
        except OSError as erro:
            if espera is None:
                raise Problema(
                    f'Não consegui apagar {alvo}. Feche o Voz Local e qualquer janela aberta nessa pasta e tente de novo.'
                ) from erro
            time.sleep(espera)


def renomear(de: Path, para: Path) -> None:
    for espera in (0.2, 0.5, 1, 2, None):
        try:
            os.replace(de, para)
            return
        except OSError as erro:
            if espera is None:
                raise Problema(
                    f'Não consegui trocar {para}. Feche o Voz Local e tente de novo. Nada foi perdido.'
                ) from erro
            time.sleep(espera)


def trocar(nova: Path, final: Path) -> None:
    """Põe a pasta nova no lugar da atual. Se não der, a atual volta.

    Depois da troca, a antiga já não serve para nada: se o antivírus não deixar apagar agora, ela sai na
    próxima atualização ou na desinstalação.
    """
    anterior = final.with_name(final.name + '.anterior')
    apagar(anterior)
    if final.exists():
        renomear(final, anterior)
    try:
        renomear(nova, final)
    except Problema:
        if anterior.exists():
            renomear(anterior, final)
        raise
    with contextlib.suppress(Problema):
        apagar(anterior)


def copiar_app(origem: Path, destino: Path) -> None:
    apagar(destino)
    destino.mkdir(parents=True)
    for nome in PARTES:
        parte = origem / nome
        if parte.is_dir():
            shutil.copytree(parte, destino / nome, ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
        elif parte.is_file():
            (destino / nome).parent.mkdir(exist_ok=True)
            shutil.copy2(parte, destino / nome)
        else:
            raise Problema(
                f'Falta "{nome}" na pasta do instalador. Baixe o arquivo .zip de novo e extraia tudo.'
            )


# Downloads ---------------------------------------------------------------------------


def resumo(caminho: Path) -> str:
    conta = hashlib.sha256()
    with caminho.open('rb') as f:
        while bloco := f.read(1 << 20):
            conta.update(bloco)
    return conta.hexdigest()


def _continuar(url: str, parte: Path, total: int, avisar) -> None:
    feito = parte.stat().st_size if parte.exists() else 0
    if feito >= total:
        return
    pedido = urllib.request.Request(url, headers={'User-Agent': 'voz-local'})
    if feito:
        pedido.add_header('Range', f'bytes={feito}-')
    with urllib.request.urlopen(pedido, timeout=30) as resposta:
        if feito and resposta.status != 206:
            feito = 0  # o servidor mandou tudo de novo
        with parte.open('ab' if feito else 'wb') as f:
            while bloco := resposta.read(1 << 20):
                f.write(bloco)
                feito += len(bloco)
                avisar(min(feito, total), total)
                if feito > total:
                    break
    if feito < total:
        raise OSError('a conexão caiu no meio')


def baixar(url: str, destino: Path, arquivo: modelos.Arquivo, avisar=lambda feito, total: None) -> None:
    """Baixa, retomando de onde parou. Só dá o nome final depois de conferir o SHA-256."""
    parte = destino.with_name(destino.name + '.parte')
    parte.parent.mkdir(parents=True, exist_ok=True)
    motivo: Exception | str = ''
    for espera in (0, 2, 5, 10):
        time.sleep(espera)
        try:
            _continuar(url, parte, arquivo.tamanho, avisar)
        except (OSError, http.client.HTTPException) as erro:
            motivo = erro
            continue
        if parte.stat().st_size == arquivo.tamanho and resumo(parte) == arquivo.resumo:
            os.replace(parte, destino)
            return
        apagar(parte)
        motivo = 'o arquivo chegou diferente do original'
    raise Problema(
        f'Não consegui baixar {destino.name}: {motivo}.\n'
        'Confira a internet e rode o INSTALAR.cmd de novo. Ele continua de onde parou.'
    )


def baixar_modelo(modelo: modelos.Modelo, barra=lambda rotulo: lambda feito, total: None) -> None:
    if modelos.achar(modelo):
        return
    pasta = modelos.pasta_dos_modelos() / modelo.nome
    # Os pequenos primeiro: um endereço errado aparece antes de baixar o arquivo grande.
    for arquivo in sorted(modelo.arquivos, key=lambda a: a.tamanho):
        destino = pasta / arquivo.nome
        if not destino.is_file() or destino.stat().st_size != arquivo.tamanho:
            baixar(modelo.endereco(arquivo), destino, arquivo, barra(modelo.nome))


def corretor_instalado() -> bool:
    programa = modelos.pasta_dos_modelos() / 'llama.cpp/llama-cli.exe'
    return programa.is_file() and bool(modelos.achar(modelos.CORRETOR))


def llama_em_dia() -> bool:
    """A pasta guarda o nome do pacote: uma versão nova do llama.cpp substitui a que está lá."""
    pacote = modelos.pasta_dos_modelos() / 'llama.cpp' / PACOTE
    return pacote.is_file() and pacote.read_text(encoding='utf-8') == modelos.LLAMA.nome


def baixar_llama(barra=lambda rotulo: lambda feito, total: None) -> None:
    """O programa que executa o corretor de texto: vem compactado, do projeto llama.cpp."""
    pasta = modelos.pasta_dos_modelos() / 'llama.cpp'
    if llama_em_dia():
        return
    zipado = pasta.with_name(modelos.LLAMA.nome)
    baixar(modelos.LLAMA_ENDERECO, zipado, modelos.LLAMA, barra('llama.cpp'))
    nova = pasta.with_name('llama.cpp.novo')
    apagar(nova)
    with zipfile.ZipFile(zipado) as z:
        z.extractall(nova)
    programa = next(nova.rglob('llama-cli.exe'), None)
    if programa is None:
        raise Problema(
            'O pacote do llama.cpp veio sem o programa esperado. A correção de texto não foi instalada.'
        )
    (programa.parent / PACOTE).write_text(modelos.LLAMA.nome, encoding='utf-8')
    apagar(pasta)
    renomear(programa.parent, pasta)
    apagar(nova)
    apagar(zipado)


# App aberto --------------------------------------------------------------------------


def _rodando(pid: int) -> bool:
    """O processo existe e é um Python. O Windows reaproveita números de processos encerrados."""
    kernel = ctypes.WinDLL('kernel32')
    kernel.OpenProcess.restype = ctypes.c_void_p
    processo = ctypes.c_void_p(kernel.OpenProcess(0x1000 | 0x100000, False, pid))
    if not processo:
        return False
    try:
        nome, letras = ctypes.create_unicode_buffer(1024), ctypes.c_ulong(1024)
        kernel.QueryFullProcessImageNameW(processo, 0, nome, ctypes.byref(letras))
        vivo = kernel.WaitForSingleObject(processo, 0) == 258  # WAIT_TIMEOUT
        return vivo and Path(nome.value).name.lower() in ('python.exe', 'pythonw.exe')
    finally:
        kernel.CloseHandle(processo)


def app_aberto() -> bool:
    """Olha a trava que o app mantém na pasta de dados enquanto está aberto."""
    try:
        linhas = (home_dir() / 'app.lock').read_text(encoding='utf-8', errors='replace').splitlines()
        return _rodando(int(linhas[0]))
    except (OSError, ValueError, IndexError):
        return False


def fechar_app(espera: float = 60) -> bool:
    """Pede para o app fechar e aguarda. Ele termina antes o ditado ou a reunião em andamento."""
    if not app_aberto():
        return True
    pedido = private_dir(home_dir()) / 'sair.pedido'
    pedido.write_text('instalador', encoding='utf-8')
    fim = time.monotonic() + espera
    while time.monotonic() < fim:
        if not app_aberto():
            return True
        time.sleep(0.5)
    pedido.unlink(missing_ok=True)
    return False


# Marca, atalhos e lista de aplicativos do Windows ------------------------------------


def marca(programa: Path) -> dict:
    """O que o instalador anotou na pasta do programa. Vazio quando a pasta não é dele."""
    try:
        dados = json.loads((programa / MARCA).read_text(encoding='utf-8'))
        return dados if isinstance(dados, dict) and dados.get('app') == startup.APP_ID else {}
    except (OSError, ValueError):
        return {}


def pasta_do_menu() -> Path:
    return Path(os.environ['APPDATA']) / startup.MENU / 'Voz Local'


def criar_atalhos(programa: Path, python: Path) -> None:
    app, icone = programa / 'app', programa / 'app/assets/voz-local.ico'
    startup.criar_atalho(
        pasta_do_menu() / 'Voz Local.lnk',
        programa / 'python/Scripts/pythonw.exe',
        '-m voz_local.app',
        app,
        icone,
        'Ditado e transcrição de reunião neste computador',
    )
    # Roda com o Python do computador, porque o do app também vai ser apagado.
    startup.criar_atalho(
        pasta_do_menu() / 'Desinstalar Voz Local.lnk',
        python,
        f'"{app / "instalador/desinstalar.py"}"',
        Path.home(),
        icone,
        'Remove o programa e pergunta sobre os seus dados',
    )


def apagar_atalhos() -> None:
    for nome in ('Voz Local.lnk', 'Desinstalar Voz Local.lnk'):
        (pasta_do_menu() / nome).unlink(missing_ok=True)
    try:
        pasta_do_menu().rmdir()
    except OSError:
        pass
    startup.configure_startup(False)


def registrar(programa: Path, python: Path, versao: str) -> None:
    """Aparece em Configurações > Aplicativos > Aplicativos instalados, só para este usuário."""
    import winreg

    app = programa / 'app'
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, CHAVE) as chave:
        for nome, valor in {
            'DisplayName': 'Voz Local',
            'DisplayVersion': versao,
            'Publisher': 'Maurício Ribeiro',
            'DisplayIcon': str(app / 'assets/voz-local.ico'),
            'InstallLocation': str(programa),
            'UninstallString': f'"{python}" "{app / "instalador/desinstalar.py"}"',
            'URLInfoAbout': 'https://github.com/maauricioozy/voz-local',
        }.items():
            winreg.SetValueEx(chave, nome, 0, winreg.REG_SZ, valor)
        for nome, valor in {'NoModify': 1, 'NoRepair': 1, 'EstimatedSize': pesar(programa) // 1024}.items():
            winreg.SetValueEx(chave, nome, 0, winreg.REG_DWORD, valor)


def esquecer_registro() -> None:
    import winreg

    try:
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, CHAVE)
    except FileNotFoundError:
        pass


# Configurações -----------------------------------------------------------------------


def ler_configuracoes() -> dict:
    """As configurações salvas, com campos que este instalador nem conhece."""
    try:
        dados = json.loads((home_dir() / 'settings.json').read_text(encoding='utf-8'))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as erro:
        raise Problema(
            f'Não consegui ler suas configurações em {home_dir()}. Elas não foram alteradas.'
        ) from erro
    if not isinstance(dados, dict):
        raise Problema(
            f'As configurações em {home_dir()} estão num formato que não reconheço. Nada foi alterado.'
        )
    return dados
