"""Identidade do ditado, inclusive quando há outro aplicativo pythonw na barra."""

import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PySide6.QtCore import QSize
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

from voz_local.app import icon
from voz_local.startup import APP_ID, configure_startup, startup_path


ASSETS = Path(__file__).resolve().parents[1] / 'assets'


class IconeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_tamanhos_reais_e_marca(self):
        base = icon()
        tamanhos = {s.width() for s in base.availableSizes() if s.width() == s.height()}
        self.assertTrue({16, 20, 24, 30, 32, 36, 40, 48, 64, 128, 256} <= tamanhos)
        png = QImage(str(ASSETS / 'voz-local.png'))
        self.assertEqual(png.width(), 256)
        for lado in (16, 24, 32, 48, 256):
            with self.subTest(lado=lado):
                imagem = base.pixmap(QSize(lado, lado), 1.0).toImage()
                self.assertEqual(imagem.width(), lado)
                self.assertEqual(imagem.pixelColor(0, 0).alpha(), 0)
                mic = imagem.pixelColor(lado // 2, lado // 3)
                self.assertGreater(min(mic.getRgb()), 235)
                fundo = imagem.pixelColor(lado // 6, lado // 2)
                self.assertGreater(fundo.green() - fundo.red(), 90)
        self.assertEqual(imagem.pixelColor(44, 128), png.pixelColor(44, 128))

    def test_gravacao_na_bandeja_nao_altera_icone_normal(self):
        base, rec = icon(), icon(True)
        for n in (16, 24, 32):
            normal = base.pixmap(QSize(n, n), 1.0).toImage()
            ativo = rec.pixmap(QSize(n, n), 1.0).toImage()
            self.assertNotEqual(normal, ativo)
            self.assertEqual(normal, icon().pixmap(QSize(n, n), 1.0).toImage())
            self.assertLess(ativo.pixelColor(round(0.75 * n), round(0.19 * n)).green(), 40)


@unittest.skipUnless(sys.platform == 'win32', 'Barra de tarefas do Windows')
class IdentidadeTests(unittest.TestCase):
    def test_id_do_processo_em_instancia_isolada(self):
        codigo = """
import ctypes
from voz_local.startup import identificar_processo
identificar_processo()
valor = ctypes.c_wchar_p()
ctypes.oledll.shell32.GetCurrentProcessExplicitAppUserModelID(ctypes.byref(valor))
print(valor.value)
ctypes.windll.ole32.CoTaskMemFree(valor)
"""
        saida = subprocess.check_output([sys.executable, '-B', '-c', codigo], cwd=ASSETS.parent, text=True)
        self.assertEqual(saida.strip(), APP_ID)

    def test_id_e_icone_no_atalho_real_sem_alterar_inicializacao(self):
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, APPDATA=temp):
            programa = Path(temp) / "Teste d'áudio"
            (programa / 'app/assets').mkdir(parents=True)
            (programa / 'python/Scripts').mkdir(parents=True)
            (programa / 'python/Scripts/pythonw.exe').touch()
            ico = programa / 'app/assets/voz-local.ico'
            shutil.copyfile(ASSETS / ico.name, ico)
            configure_startup(True, programa)
            link = startup_path()
            self.assertTrue(link.is_relative_to(temp))
            codigo = """
$pasta = (New-Object -ComObject Shell.Application).Namespace($env:VL_TESTE)
$item = $pasta.ParseName($env:VL_NOME)
$atalho = (New-Object -ComObject WScript.Shell).CreateShortcut($item.Path)
$item.ExtendedProperty('System.AppUserModel.ID')
[IO.Path]::GetFileName($atalho.IconLocation)
$atalho.Arguments
$atalho.WindowStyle
"""
            saida = subprocess.check_output(
                ['powershell.exe', '-NoProfile', '-NonInteractive', '-Command', codigo],
                env=dict(os.environ, VL_TESTE=str(link.parent), VL_NOME=link.name),
                text=True,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
            self.assertEqual(
                saida.splitlines(), [APP_ID, 'voz-local.ico,0', '-m voz_local.app --hidden', '1']
            )
