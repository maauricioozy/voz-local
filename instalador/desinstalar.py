"""Desinstalador do Voz Local: remove o programa e pergunta antes de apagar modelos e dados.

Abra por Menu Iniciar > Desinstalar Voz Local ou por Configurações > Aplicativos do Windows.
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import sys

sys.dont_write_bytecode = True  # não recria arquivos na pasta que está sendo apagada
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pecas  # noqa: E402
from pecas import Problema, tamanho  # noqa: E402
from voz_local import modelos, startup  # noqa: E402
from voz_local.core import home_dir  # noqa: E402

PALAVRA = 'APAGAR'


def perguntar(texto: str) -> str:
    try:
        return input(texto).strip()
    except EOFError:
        return ''


def pasta_das_transcricoes() -> Path:
    escolhida = pecas.ler_configuracoes().get('meeting_folder')
    return Path(escolhida) if escolhida else Path.home() / 'Documents/Voz Local/Reuniões'


def apagar_modelos() -> None:
    """Só as pastas que o instalador cria. Um modelo que a pessoa pôs ali por conta própria fica."""
    base = modelos.pasta_dos_modelos()
    for nome in [m.nome for m in modelos.MODELOS.values()] + ['llama.cpp']:
        pecas.apagar(base / nome)
    apagar_se_vazia(base)


def apagar_se_vazia(pasta: Path) -> None:
    try:
        pasta.rmdir()
    except OSError:
        pass


def desinstalar(args) -> None:
    programa, base, dados = startup.pasta_do_programa(), modelos.pasta_dos_modelos(), home_dir()
    if not pecas.marca(programa):
        raise Problema(f'Não achei o Voz Local em {programa}.')
    print('O que está neste computador')
    print(f'  Programa    {tamanho(pecas.pesar(programa)):>7}  {programa}')
    if base.is_dir():
        print(f'  Modelos     {tamanho(pecas.pesar(base)):>7}  {base}')
    if dados.is_dir():
        print(f'  Seus dados  {tamanho(pecas.pesar(dados)):>7}  {dados}')
    print()
    levar_modelos, levar_dados = args.modelos, args.dados
    if not args.sim:
        if perguntar('Remover o Voz Local? [s/N] ').lower() not in ('s', 'sim'):
            print('\nNada foi alterado.')
            return
        if base.is_dir():
            print(
                '\nOs modelos de voz só servem para o Voz Local. Sem eles, uma nova instalação baixa tudo de novo.'
            )
            levar_modelos = perguntar('Apagar também os modelos? [S/n] ').lower() not in ('n', 'nao', 'não')
        if dados.is_dir():
            print('\nSeus dados são o dicionário, as configurações, a calibração de voz, o histórico de')
            print('ditados e as gravações de reunião guardadas pelo app. Apagar não tem volta.')
            resposta = perguntar(f'Para apagar, digite {PALAVRA}. Para guardar, só tecle Enter. ')
            levar_dados = resposta.upper() == PALAVRA
    transcricoes = pasta_das_transcricoes()
    if not pecas.fechar_app():
        raise Problema('O Voz Local está aberto. Feche pelo ícone perto do relógio e tente de novo.')
    pecas.apagar_atalhos()
    for nome in ('python', 'app', 'python.novo', 'app.novo', 'python.anterior', 'app.anterior'):
        pecas.apagar(programa / nome)
    if levar_modelos:
        apagar_modelos()
    if levar_dados and not os.environ.get('VOZ_LOCAL_HOME'):
        pecas.apagar(dados)  # numa pasta escolhida à mão pode haver outras coisas: essa a pessoa apaga
    pecas.apagar(dados.parent / 'instalacao.log')
    # A marca sai por último: se algo falhar antes, o desinstalador ainda reconhece a pasta.
    pecas.apagar(programa / pecas.MARCA)
    apagar_se_vazia(programa)
    apagar_se_vazia(dados.parent)
    pecas.esquecer_registro()
    print('\nO Voz Local foi removido.')
    if dados.is_dir():
        print(f'Seus dados continuam em {dados}. Uma nova instalação volta a usá-los.')
    if transcricoes.is_dir():
        print(f'As transcrições de reunião continuam em {transcricoes}. São arquivos seus.')


def main() -> int:
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    parser = argparse.ArgumentParser(description='Remove o Voz Local do usuário atual.')
    parser.add_argument('--sim', action='store_true', help='não pergunta: remove só o programa')
    parser.add_argument('--modelos', action='store_true', help='com --sim, apaga também os modelos de voz')
    parser.add_argument('--dados', action='store_true', help='com --sim, apaga também os seus dados')
    args = parser.parse_args()
    print('Desinstalar o Voz Local\n')
    codigo = 0
    try:
        desinstalar(args)
    except (Problema, OSError) as erro:
        print(f'\nNão deu certo.\n{erro}')
        codigo = 1
    except KeyboardInterrupt:
        print('\nInterrompido. Abra o desinstalador de novo para terminar.')
        codigo = 1
    if not args.sim:
        perguntar('\nTecle Enter para fechar. ')
    return codigo


if __name__ == '__main__':
    raise SystemExit(main())
