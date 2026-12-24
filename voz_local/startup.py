"""Atalhos e identidade do Voz Local no Windows, só com a biblioteca padrão.

O instalador usa este arquivo antes de existir qualquer dependência. Os atalhos são criados
pela API do próprio Windows, sem PowerShell, que pode estar bloqueado em computador de empresa.
"""

import ctypes
import os
from pathlib import Path
import sys
from uuid import UUID


APP_ID = 'VozLocal.App'
MENU = 'Microsoft/Windows/Start Menu/Programs'
ATALHO_DO_WINDOWS = 'Voz Local (abrir com o Windows).lnk'


def identificar_processo() -> None:
    """Definir antes do QApplication. Outros aplicativos também usam pythonw.exe."""
    if sys.platform == 'win32':
        ctypes.oledll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)


def criar_atalho(link: Path, alvo: Path, argumentos: str, pasta: Path, icone: Path, descricao: str) -> None:
    """Grava um .lnk completo, com o System.AppUserModel.ID que junta janela e ícone na barra."""
    from ctypes import HRESULT, WINFUNCTYPE, POINTER, byref, c_int, c_void_p, c_wchar_p

    class Texto(ctypes.Structure):
        # PROPVARIANT com VT_LPWSTR. O Python mantém a string viva durante SetValue.
        _fields_ = [
            ('vt', ctypes.c_ushort),
            ('reserved', ctypes.c_ushort * 3),
            ('text', c_wchar_p),
            ('padding', c_void_p),
        ]

    def chamar(objeto, posicao, *partes):
        """Chama o método da interface COM pela posição dele na tabela."""
        tipos, valores = partes[::2], partes[1::2]
        tabela = ctypes.cast(objeto, POINTER(POINTER(c_void_p))).contents
        return WINFUNCTYPE(HRESULT, c_void_p, *tipos)(tabela[posicao])(objeto, *valores)

    guid = lambda texto: UUID(texto).bytes_le
    ole = ctypes.windll.ole32
    hr = ole.CoInitializeEx(None, 2)
    if hr < 0 and hr != -2147417850:  # RPC_E_CHANGED_MODE indica COM já iniciado.
        raise OSError(hr, 'Não foi possível iniciar o COM.')
    atalho, propriedades, arquivo = c_void_p(), c_void_p(), c_void_p()
    link.parent.mkdir(parents=True, exist_ok=True)
    try:
        ctypes.oledll.ole32.CoCreateInstance(
            guid('00021401-0000-0000-c000-000000000046'),
            None,
            1,
            guid('000214f9-0000-0000-c000-000000000046'),
            byref(atalho),
        )  # IShellLinkW
        chamar(atalho, 20, c_wchar_p, str(alvo))
        chamar(atalho, 11, c_wchar_p, argumentos)
        chamar(atalho, 9, c_wchar_p, str(pasta))
        chamar(atalho, 7, c_wchar_p, descricao)
        chamar(atalho, 17, c_wchar_p, str(icone), c_int, 0)
        chamar(
            atalho, 0, c_void_p, guid('886d8eeb-8cf2-4446-8d02-cdba1dbdcf99'), c_void_p, byref(propriedades)
        )
        chave = guid('9f4c2855-9f79-4b39-a8d0-e1d42de1d5f3') + (5).to_bytes(4, 'little')
        chamar(propriedades, 6, c_void_p, chave, c_void_p, byref(Texto(vt=31, text=APP_ID)))
        chamar(propriedades, 7)
        chamar(atalho, 0, c_void_p, guid('0000010b-0000-0000-c000-000000000046'), c_void_p, byref(arquivo))
        chamar(arquivo, 6, c_wchar_p, str(link), c_int, 1)  # IPersistFile.Save
    finally:
        for objeto in (arquivo, propriedades, atalho):
            if objeto:
                tabela = ctypes.cast(objeto, POINTER(POINTER(c_void_p))).contents
                WINFUNCTYPE(ctypes.c_ulong, c_void_p)(tabela[2])(objeto)  # Release
        if hr >= 0:
            ole.CoUninitialize()


def startup_path() -> Path:
    return Path(os.environ['APPDATA']) / MENU / 'Startup' / ATALHO_DO_WINDOWS


def pasta_do_programa() -> Path:
    """Onde o instalador põe o app e o Python dele. VOZ_LOCAL_PROGRAMA troca o lugar."""
    escolhida = os.environ.get('VOZ_LOCAL_PROGRAMA')
    return Path(escolhida) if escolhida else Path(os.environ['LOCALAPPDATA']) / 'Programs/Voz Local'


def configure_startup(enabled: bool, programa: Path | None = None) -> None:
    """Liga ou desliga a abertura junto com o Windows. Só cria e só apaga o atalho deste app."""
    if sys.platform != 'win32':
        return
    link = startup_path()
    if not enabled:
        link.unlink(missing_ok=True)
        return
    folder = programa or pasta_do_programa()
    python, app = folder / 'python/Scripts/pythonw.exe', folder / 'app'
    if not python.is_file() or not app.is_dir():
        raise FileNotFoundError('Para abrir com o Windows, instale o Voz Local pelo INSTALAR.cmd.')
    criar_atalho(
        link,
        python,
        '-m voz_local.app --hidden',
        app,
        app / 'assets/voz-local.ico',
        'Voz Local, pronto na bandeja',
    )
