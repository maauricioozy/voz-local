"""Confere o app instalado pelo caminho de quem usa: abre, espera o motor de voz, sai e desinstala.

Fica fora da suíte porque precisa do app instalado. Ele abre em modo de teste: ouve um arquivo em
silêncio, sem microfone, sem atalho de teclado e sem janela na tela. Só desinstala com --apagar-tudo,
que leva os modelos e os dados.
"""

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import wave
import winreg

RAIZ = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(RAIZ), str(RAIZ / 'instalador')]

import pecas  # noqa: E402
from voz_local import modelos, startup  # noqa: E402
from voz_local.core import home_dir  # noqa: E402


def abrir() -> None:
    programa = startup.pasta_do_programa()
    with tempfile.TemporaryDirectory(prefix='voz-local-') as temp:
        prova, wav = Path(temp) / 'prova.json', Path(temp) / 'silencio.wav'
        with wave.open(str(wav), 'wb') as arquivo:
            arquivo.setparams((1, 2, 16000, 0, 'NONE', ''))
            arquivo.writeframes(bytes(32000))
        comando = [programa / 'python/Scripts/pythonw.exe', '-m', 'voz_local.app']
        comando += ['--startup-proof', prova, '--test-wav', wav]
        ambiente = os.environ | {'QT_QPA_PLATFORM': 'offscreen'}
        inicio = time.monotonic()
        app = subprocess.Popen(comando, cwd=programa / 'app', env=ambiente)
        try:
            while not prova.exists() and app.poll() is None and time.monotonic() - inicio < 180:
                time.sleep(0.2)
            if not prova.exists():
                raise SystemExit(f'O app não respondeu em {time.monotonic() - inicio:.0f} s ({app.poll()}).')
            print(f'O app respondeu em {time.monotonic() - inicio:.1f} s.')
            estado = json.loads(prova.read_text(encoding='utf-8'))
            print(json.dumps(estado, ensure_ascii=False, indent=1))
            if not estado['engine_ready'] or not estado['worker_alive']:
                raise SystemExit('O app abriu, mas o motor de voz não ficou pronto.')
            if estado['hotkey_registered'] or estado['paste_hotkey_registered']:
                raise SystemExit('O modo de teste não podia ligar os atalhos de teclado.')
            if not pecas.fechar_app():
                raise SystemExit('O app não saiu quando foi pedido.')
            app.wait(30)
        finally:
            if app.poll() is None:
                app.kill()


def desinstalar() -> None:
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, pecas.CHAVE) as chave:
        comando = winreg.QueryValueEx(chave, 'UninstallString')[0]
    subprocess.run(f'{comando} --sim --modelos --dados', check=True)
    pastas = [startup.pasta_do_programa(), modelos.pasta_dos_modelos(), home_dir(), pecas.pasta_do_menu()]
    if sobrou := [str(p) for p in pastas if p.exists()]:
        raise SystemExit('Sobrou depois de desinstalar: ' + ', '.join(sobrou))
    try:
        winreg.OpenKey(winreg.HKEY_CURRENT_USER, pecas.CHAVE).Close()
    except FileNotFoundError:
        return
    raise SystemExit('O app continua na lista de aplicativos do Windows.')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument('--apagar-tudo', action='store_true')
    args = parser.parse_args()
    abrir()
    if args.apagar_tudo:
        desinstalar()
    print('Tudo certo.')
