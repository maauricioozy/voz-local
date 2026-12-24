"""Instalar, atualizar e remover, em pastas temporárias e sem internet.

Só o pip, o motor de voz e os downloads grandes são trocados. Cópia, troca de pastas, atalhos e o
registro do usuário são os de verdade, com uma chave de registro própria do teste.
"""

import contextlib
import dataclasses
import functools
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import threading
import types
import unittest
from unittest.mock import patch
import uuid
import zipfile

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / 'instalador'))

import desinstalar  # noqa: E402
import instalar  # noqa: E402
import pecas  # noqa: E402
from voz_local import modelos, startup, voice_model  # noqa: E402

PLACA = modelos.Placa('Placa de teste', 12 * 2**30)
FUNCIONOU = {'ok': True, 'device': 'cpu', 'modelo': 'small', 'carregar_s': 1.25, 'aviso': ''}


def opcoes(**mudancas):
    padrao = dict(sim=True, sem_abrir=True, com_windows=False, correcao=False, placa=False, processador=False)
    return types.SimpleNamespace(**(padrao | mudancas))


@unittest.skipUnless(sys.platform == 'win32', 'Instalador do Windows')
class InstaladorBase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='João e Ana ')
        self.addCleanup(temp.cleanup)
        self.raiz = Path(temp.name)
        self.chave = rf'Software\VozLocalTeste-{uuid.uuid4().hex}'
        ambiente = {
            'LOCALAPPDATA': str(self.raiz / 'AppData/Local'),
            'APPDATA': str(self.raiz / 'AppData/Roaming'),
            'USERPROFILE': str(self.raiz),
            'HF_HOME': str(self.raiz / 'hf'),
        }
        # Sem estas pastas, um programa do Windows grava o cache dele na pasta de onde foi chamado.
        for pasta in (ambiente['LOCALAPPDATA'], ambiente['APPDATA']):
            os.makedirs(pasta)
        for troca in (
            patch.dict(os.environ, ambiente),
            patch('pecas.CHAVE', self.chave),
            patch('pecas.time.sleep'),
            # A pasta temporária já é comprida. O limite de verdade tem o seu próprio teste.
            patch('instalar.CAMINHO_MAIOR', 200),
        ):
            troca.start()
            self.addCleanup(troca.stop)
        for nome in ('VOZ_LOCAL_HOME', 'VOZ_LOCAL_MODELOS', 'VOZ_LOCAL_PROGRAMA'):
            os.environ.pop(nome, None)
        self.addCleanup(pecas.esquecer_registro)
        self.pip = []  # linhas de erro que o pip de mentira deve mostrar
        self.programa = self.raiz / 'AppData/Local/Programs/Voz Local'
        self.dados = self.raiz / 'AppData/Local/Voz Local/dados'
        self.modelos = self.raiz / 'AppData/Local/Voz Local/modelos'
        self.menu = self.raiz / 'AppData/Roaming/Microsoft/Windows/Start Menu/Programs/Voz Local'

    def rodar_falso(self, comando, diario, cada_linha=lambda linha: None, **opcoes):
        """Faz o papel do venv e do pip, com as linhas que o pip escreve de verdade."""
        self.comandos.append([str(parte) for parte in comando])
        if 'venv' in comando:
            self.preparados += 1
            (comando[-1] / 'Scripts').mkdir(parents=True)
            (comando[-1] / 'Scripts/pythonw.exe').touch()
            return 0
        for linha in (
            'Downloading numpy-2.5.5-cp313-win_amd64.whl (12.6 MB)',
            'Progress 50 of 100',
            *self.pip,
        ):
            cada_linha(linha)
        return 1 if self.pip else 0

    def baixar_falso(self, modelo, barra=None):
        self.baixados.append(modelo.chave)
        pasta = pecas.modelos.pasta_dos_modelos() / modelo.nome
        pasta.mkdir(parents=True, exist_ok=True)
        (pasta / modelo.arquivos[-1].nome).write_bytes(b'x')

    def instalar(self, placa=None, motor=FUNCIONOU, respostas=None, **mudancas):
        self.baixados, self.preparados, self.comandos = [], 0, []
        abrir = motor if callable(motor) else lambda *a: motor
        tela = io.StringIO()
        with (
            patch('instalar.modelos.placa_nvidia', return_value=placa),
            patch('instalar.rodar', side_effect=self.rodar_falso),
            patch('instalar.pecas.baixar_modelo', side_effect=self.baixar_falso),
            patch('instalar.testar_motor', side_effect=abrir),
            patch('builtins.input', side_effect=respostas or []),
            contextlib.redirect_stdout(tela),
        ):
            try:
                instalar.instalar(
                    opcoes(sim=respostas is None, **mudancas), instalar.Conversa(respostas is None)
                )
            finally:
                self.tela = tela.getvalue()

    def configuracoes(self):
        return json.loads((self.dados / 'settings.json').read_text(encoding='utf-8'))


class InstalarTests(InstaladorBase):
    def test_instalacao_nova_sem_placa(self):
        self.instalar()
        for parte in ('voz_local/app.py', 'assets/voz-local.ico', 'instalador/desinstalar.py', 'LICENSE'):
            self.assertTrue((self.programa / 'app' / parte).is_file(), parte)
        self.assertEqual(
            sorted(p.name for p in self.programa.iterdir()), ['app', 'instalacao.json', 'python']
        )
        self.assertEqual(self.baixados, ['pequeno', 'vozes'])
        self.assertEqual(self.configuracoes(), {'start_with_windows': False, 'modelo': 'auto'})
        self.assertFalse(startup.startup_path().exists(), 'abrir com o Windows é uma escolha')
        self.assertEqual(
            sorted(p.name for p in self.menu.iterdir()), ['Desinstalar Voz Local.lnk', 'Voz Local.lnk']
        )
        self.assertIn('Não achei uma placa NVIDIA', self.tela)
        self.assertIn('erra mais palavras', self.tela)
        self.assertIn('719 MB', self.tela, 'o tamanho aparece antes de baixar')
        self.assertLess(self.tela.index('719 MB'), self.tela.index('[1/5]'))

    def test_aparece_na_lista_de_aplicativos_do_windows(self):
        import winreg

        self.instalar()
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, self.chave) as chave:
            self.assertEqual(winreg.QueryValueEx(chave, 'DisplayName')[0], 'Voz Local')
            remover = winreg.QueryValueEx(chave, 'UninstallString')[0]
        self.assertIn('desinstalar.py', remover)
        self.assertNotIn('Voz Local\\python', remover, 'o Python do app também é apagado')

    def test_atualizar_troca_o_programa_e_mantem_as_escolhas(self):
        antes = {
            'modelo': 'processador',
            'microphone': 'Microfone da mesa',
            'start_with_windows': True,
            'campo_de_outra_versao': 'fica',
        }
        self.dados.mkdir(parents=True)
        (self.dados / 'settings.json').write_text(json.dumps(antes), encoding='utf-8')
        (self.dados / 'dictionary.json').write_text('{"terms": []}', encoding='utf-8')
        self.instalar()
        velho = self.programa / 'app/voz_local/arquivo_que_saiu.py'
        velho.touch()
        self.instalar(placa=PLACA)
        self.assertFalse(velho.exists())
        self.assertIn('Versão instalada', self.tela)
        self.assertEqual(self.configuracoes(), antes)
        self.assertEqual(self.baixados, ['pequeno', 'vozes'], 'quem preferiu o processador continua nele')
        self.assertTrue(startup.startup_path().is_file())
        self.assertEqual((self.dados / 'dictionary.json').read_text(encoding='utf-8'), '{"terms": []}')

    def test_motor_que_nao_abre_nao_substitui_a_versao_que_funciona(self):
        self.instalar()
        (self.programa / 'app/versao-boa.txt').touch()
        antes = (self.dados / 'settings.json').read_bytes()
        with self.assertRaisesRegex(pecas.Problema, 'motor de voz não abriu: modelo ilegível'):
            self.instalar(motor={'ok': False, 'erro': 'modelo ilegível', 'device': ''}, com_windows=True)
        self.assertTrue((self.programa / 'app/versao-boa.txt').is_file())
        self.assertEqual((self.dados / 'settings.json').read_bytes(), antes)
        self.assertFalse(startup.startup_path().exists())

    def test_o_pip_nao_guarda_copia_do_que_baixou(self):
        """O cache dele ficava no perfil da pessoa, fora do alcance do desinstalador."""
        self.instalar(placa=PLACA)
        do_pip = [comando for comando in self.comandos if 'pip' in comando]
        self.assertEqual(len(do_pip), 1)
        self.assertIn('--no-cache-dir', do_pip[0])

    def test_erro_do_pip_aparece_na_mensagem(self):
        self.pip = ['ERROR: No matching distribution found for numpy==2.5.5']
        with self.assertRaisesRegex(pecas.Problema, 'No matching distribution'):
            self.instalar()
        self.assertFalse((self.programa / 'app').exists())

    def test_mesma_lista_de_pecas_nao_monta_o_python_de_novo(self):
        self.instalar()
        self.assertEqual(self.preparados, 1)
        with patch('instalar.modelos.achar', return_value='pasta'):
            self.instalar()
        self.assertEqual(self.preparados, 0)
        self.assertIn('Nada para baixar', self.tela)
        self.instalar(placa=PLACA, motor=FUNCIONOU | {'device': 'cuda'})
        self.assertEqual(self.preparados, 1, 'a placa pede outras bibliotecas')

    def test_primeira_instalacao_que_falha_pode_ser_repetida(self):
        with self.assertRaises(pecas.Problema):
            self.instalar(motor={'ok': False, 'erro': 'x', 'device': ''})
        self.assertFalse((self.programa / 'app').exists())
        self.assertFalse(self.menu.exists())
        self.instalar()
        self.assertTrue((self.programa / 'app/voz_local/app.py').is_file())

    def test_placa_que_nao_abre_vira_processador(self):
        def motor(python, app, modo, diario):
            if modo == 'placa':
                return {'ok': False, 'erro': 'driver antigo', 'device': 'cuda'}
            return FUNCIONOU

        self.instalar(placa=PLACA, motor=motor)
        self.assertIn('A placa não funcionou: driver antigo', self.tela)
        self.assertEqual(self.baixados, ['grande', 'vozes', 'pequeno', 'vozes'])
        self.assertEqual(self.configuracoes()['modelo'], 'processador')

    def test_perguntas_e_respostas(self):
        # Placa: 2 (processador). Abrir com o Windows: s. Corretor: Enter. Começar: Enter.
        self.instalar(placa=PLACA, respostas=['3', '2', 'talvez', 's', '', ''])
        self.assertIn('Digite um número de 1 a 2.', self.tela)
        self.assertIn('Responda S para sim ou N para não.', self.tela)
        self.assertEqual(self.configuracoes(), {'start_with_windows': True, 'modelo': 'processador'})

    def test_desistir_antes_de_comecar_nao_deixa_nada(self):
        antes = sorted(self.raiz.rglob('*'))
        with self.assertRaises(instalar.Cancelado):
            self.instalar(respostas=['', '', 'n'])
        self.assertEqual(sorted(self.raiz.rglob('*')), antes)

    def test_o_que_ja_existe_nao_e_baixado_de_novo(self):
        with patch('instalar.modelos.achar', return_value='pasta'):
            self.instalar(placa=PLACA)
        self.assertEqual(self.baixados, [])
        self.assertIn('Já está neste computador: large-v3-turbo, wespeaker-resnet34.', self.tela)

    def test_recusa_pasta_alheia_caminho_longo_disco_cheio_e_app_aberto(self):
        self.programa.mkdir(parents=True)
        (self.programa / 'de-outro.txt').touch()
        with self.assertRaisesRegex(pecas.Problema, 'não foi criada por este instalador'):
            self.instalar()
        (self.programa / 'de-outro.txt').unlink()
        with (
            patch.dict(os.environ, VOZ_LOCAL_PROGRAMA=str(self.raiz / ('x' * 200))),
            self.assertRaisesRegex(pecas.Problema, 'comprido demais'),
        ):
            self.instalar()
        with (
            patch('instalar.pecas.espaco_livre', return_value=10**9),
            self.assertRaisesRegex(pecas.Problema, 'Falta espaço'),
        ):
            self.instalar()
        self.assertEqual(list(self.programa.iterdir()), [])
        with (
            patch('instalar.pecas.fechar_app', return_value=False),
            self.assertRaisesRegex(pecas.Problema, 'está aberto'),
        ):
            self.instalar()
        self.assertFalse((self.programa / 'app').exists())

    def test_configuracoes_ilegiveis_nao_sao_sobrescritas(self):
        self.dados.mkdir(parents=True)
        (self.dados / 'settings.json').write_text('{quebrado', encoding='utf-8')
        with self.assertRaisesRegex(pecas.Problema, 'não foram alteradas'):
            self.instalar()
        self.assertEqual((self.dados / 'settings.json').read_text(encoding='utf-8'), '{quebrado')


class DesinstalarTests(InstaladorBase):
    def setUp(self):
        super().setUp()
        self.instalar(com_windows=True)
        (self.dados / 'dictionary.json').write_text('{}', encoding='utf-8')
        self.reunioes = self.raiz / 'Documents/Voz Local/Reuniões'
        self.reunioes.mkdir(parents=True)
        (self.reunioes / 'ata.md').write_text('# Ata', encoding='utf-8')
        self.do_usuario = self.modelos / 'meu-modelo/model.bin'
        self.do_usuario.parent.mkdir()
        self.do_usuario.touch()
        self.outro_atalho = startup.startup_path().with_name('Outro.lnk')
        self.outro_atalho.touch()

    def remover(self, *respostas, **mudancas):
        tela = io.StringIO()
        args = types.SimpleNamespace(**(dict(sim=not respostas, modelos=False, dados=False) | mudancas))
        with patch('builtins.input', side_effect=respostas), contextlib.redirect_stdout(tela):
            try:
                desinstalar.desinstalar(args)
            finally:
                self.tela = tela.getvalue()

    def test_enter_guarda_os_dados(self):
        self.remover('s', '', '')
        self.assertFalse(self.programa.exists())
        self.assertFalse(self.menu.exists())
        self.assertFalse(startup.startup_path().exists())
        self.assertTrue(self.outro_atalho.is_file(), 'só o atalho deste app sai')
        self.assertFalse((self.modelos / 'small').exists())
        self.assertTrue(self.do_usuario.is_file(), 'modelo posto à mão fica')
        self.assertTrue((self.dados / 'settings.json').is_file())
        self.assertIn('Seus dados continuam em', self.tela)
        import winreg

        with self.assertRaises(FileNotFoundError):
            winreg.OpenKey(winreg.HKEY_CURRENT_USER, self.chave)

    def test_so_a_palavra_inteira_apaga_os_dados(self):
        self.remover('s', 'n', 'sim')
        self.assertTrue((self.dados / 'dictionary.json').is_file())
        self.assertTrue((self.modelos / 'small').is_dir())
        self.instalar()
        self.remover('s', '', 'apagar')
        self.assertFalse(self.dados.exists())
        self.assertTrue((self.reunioes / 'ata.md').is_file(), 'a transcrição é um arquivo da pessoa')
        self.assertIn(str(self.reunioes), self.tela)

    def test_responder_nao_ou_fechar_a_janela_nao_muda_nada(self):
        antes = sorted(self.raiz.rglob('*'))
        self.remover('')
        self.assertIn('Nada foi alterado.', self.tela)
        self.assertEqual(sorted(self.raiz.rglob('*')), antes)

    def test_sem_perguntas_remove_so_o_programa(self):
        self.remover()
        self.assertFalse(self.programa.exists())
        self.assertTrue((self.modelos / 'small').is_dir())
        self.assertTrue((self.dados / 'dictionary.json').is_file())
        self.instalar()
        self.remover(modelos=True, dados=True)
        self.assertFalse(self.dados.exists())
        self.assertFalse((self.modelos / 'small').exists())

    def test_pasta_de_dados_escolhida_a_mao_nunca_e_apagada(self):
        with patch.dict(os.environ, VOZ_LOCAL_HOME=str(self.dados)):
            self.remover(dados=True)
        self.assertTrue((self.dados / 'dictionary.json').is_file())

    def test_recusa_pasta_sem_a_marca_e_app_aberto(self):
        with patch('desinstalar.pecas.fechar_app', return_value=False):
            with self.assertRaisesRegex(pecas.Problema, 'está aberto'):
                self.remover()
        self.assertTrue((self.programa / 'app').is_dir())
        (self.programa / pecas.MARCA).unlink()
        with self.assertRaisesRegex(pecas.Problema, 'Não achei'):
            self.remover()
        self.assertTrue((self.programa / 'app').is_dir())


class FecharTests(InstaladorBase):
    def trava(self, pid):
        self.dados.mkdir(parents=True, exist_ok=True)
        (self.dados / 'app.lock').write_text(f'{pid}\nvoz-local\nCOMPUTADOR\n', encoding='utf-8')

    def test_sem_trava_ou_com_trava_velha_esta_fechado(self):
        self.assertTrue(pecas.fechar_app())
        self.trava(4_000_000_000)
        self.assertTrue(pecas.fechar_app())
        self.assertFalse((self.dados / 'sair.pedido').exists())

    def test_pede_para_sair_e_desiste_sem_deixar_o_pedido(self):
        self.trava(os.getpid())  # este processo é um Python vivo
        self.assertTrue(pecas.app_aberto())
        vistos = []

        def esperar(_):
            vistos.append((self.dados / 'sair.pedido').is_file())
            if len(vistos) == 3:
                (self.dados / 'app.lock').unlink()

        with patch('pecas.time.sleep', side_effect=esperar):
            self.assertTrue(pecas.fechar_app())
        self.assertEqual(vistos, [True] * 3)
        self.trava(os.getpid())
        self.assertFalse(pecas.fechar_app(espera=0.05))
        self.assertFalse((self.dados / 'sair.pedido').exists())


class TrocarTests(InstaladorBase):
    def test_se_a_nova_nao_entra_a_atual_volta(self):
        final, nova = self.programa / 'app', self.programa / 'app.novo'
        for pasta, texto in ((final, 'atual'), (nova, 'nova')):
            pasta.mkdir(parents=True)
            (pasta / 'versao.txt').write_text(texto, encoding='utf-8')
        real = os.replace

        def falhar(de, para):
            if Path(de) == nova:
                raise PermissionError('em uso')
            real(de, para)

        with patch('pecas.os.replace', side_effect=falhar), self.assertRaises(pecas.Problema):
            pecas.trocar(nova, final)
        self.assertEqual((final / 'versao.txt').read_text(encoding='utf-8'), 'atual')
        pecas.trocar(nova, final)
        self.assertEqual((final / 'versao.txt').read_text(encoding='utf-8'), 'nova')
        self.assertEqual([p.name for p in self.programa.iterdir()], ['app'])

    def test_sobra_da_antiga_nao_derruba_a_troca(self):
        final, nova = self.programa / 'app', self.programa / 'app.novo'
        real = shutil.rmtree

        def antivirus(alvo, *resto, **opcoes):
            if Path(alvo).name == 'app.anterior':
                raise PermissionError('em uso')
            real(alvo, *resto, **opcoes)

        for texto in ('atual', 'nova'):
            nova.mkdir(parents=True)
            (nova / 'versao.txt').write_text(texto, encoding='utf-8')
            with patch('pecas.shutil.rmtree', side_effect=antivirus):
                pecas.trocar(nova, final)
        self.assertEqual((final / 'versao.txt').read_text(encoding='utf-8'), 'nova')
        self.assertTrue((self.programa / 'app.anterior').exists())
        nova.mkdir()
        pecas.trocar(nova, final)
        self.assertEqual([p.name for p in self.programa.iterdir()], ['app'])


class Servidor(BaseHTTPRequestHandler):
    """Um servidor de arquivos com retomada, como o do Hugging Face."""

    def __init__(self, dono, *args):
        self.dono = dono
        super().__init__(*args)

    def do_GET(self):
        inicio = int((self.headers.get('Range') or 'bytes=0-')[6:-1])
        self.dono.pedidos.append(inicio)
        corpo = self.dono.corpo[inicio:]
        self.send_response(206 if inicio else 200)
        self.send_header('Content-Length', str(len(corpo)))
        self.end_headers()
        if self.dono.quedas:
            self.dono.quedas -= 1
            self.wfile.write(corpo[: len(corpo) // 2])
            self.close_connection = True
        else:
            self.wfile.write(corpo)

    def log_message(self, *args):
        pass


class BaixarTests(InstaladorBase):
    def setUp(self):
        super().setUp()
        self.corpo, self.quedas, self.pedidos = os.urandom(3 << 20), 0, []
        servidor = ThreadingHTTPServer(('127.0.0.1', 0), functools.partial(Servidor, self))
        threading.Thread(target=servidor.serve_forever, daemon=True).start()
        self.addCleanup(servidor.server_close)
        self.addCleanup(servidor.shutdown)
        self.url = f'http://127.0.0.1:{servidor.server_port}/modelo.bin'
        self.destino = self.raiz / 'modelos/modelo.bin'
        self.arquivo = modelos.Arquivo('modelo.bin', len(self.corpo), hashlib.sha256(self.corpo).hexdigest())

    def test_baixa_confere_e_informa_o_andamento(self):
        andamento = []
        pecas.baixar(self.url, self.destino, self.arquivo, lambda *quanto: andamento.append(quanto))
        self.assertEqual(self.destino.read_bytes(), self.corpo)
        self.assertEqual(andamento[-1], (len(self.corpo),) * 2)
        self.assertEqual([p.name for p in self.destino.parent.iterdir()], ['modelo.bin'])

    def test_queda_no_meio_continua_de_onde_parou(self):
        self.quedas = 2
        pecas.baixar(self.url, self.destino, self.arquivo)
        self.assertEqual(self.destino.read_bytes(), self.corpo)
        self.assertEqual(len(self.pedidos), 3)
        self.assertEqual(self.pedidos[0], 0)
        self.assertGreater(self.pedidos[1], 0)

    def test_arquivo_diferente_do_original_nunca_vira_modelo(self):
        self.corpo = bytes(len(self.corpo))
        with self.assertRaisesRegex(pecas.Problema, 'diferente do original'):
            pecas.baixar(self.url, self.destino, self.arquivo)
        self.assertEqual(list(self.destino.parent.iterdir()), [])

    def test_sem_internet_explica_e_guarda_o_que_ja_veio(self):
        self.quedas = 99
        with self.assertRaisesRegex(pecas.Problema, 'Confira a internet'):
            pecas.baixar(self.url, self.destino, self.arquivo)
        self.assertEqual([p.name for p in self.destino.parent.iterdir()], ['modelo.bin.parte'])


class CorretorTests(InstaladorBase):
    """O llama.cpp vem compactado, e uma versão nova precisa substituir a que já está lá."""

    def setUp(self):
        super().setUp()
        self.pasta = modelos.pasta_dos_modelos() / 'llama.cpp'
        self.baixados = []

        def baixar(_url, destino, arquivo, _barra):
            self.baixados.append(arquivo.nome)
            destino.parent.mkdir(parents=True, exist_ok=True)
            with zipfile.ZipFile(destino, 'w') as z:
                z.writestr('pasta/llama-cli.exe', arquivo.nome)

        troca = patch('pecas.baixar', baixar)
        troca.start()
        self.addCleanup(troca.stop)

    def conteudo(self):
        return (self.pasta / 'llama-cli.exe').read_text(encoding='utf-8')

    def test_baixa_uma_vez_e_limpa_o_que_sobra(self):
        self.assertFalse(pecas.llama_em_dia())
        pecas.baixar_llama()
        pecas.baixar_llama()
        self.assertEqual(self.baixados, [modelos.LLAMA.nome])
        self.assertTrue(pecas.llama_em_dia())
        self.assertEqual([p.name for p in self.pasta.parent.iterdir()], ['llama.cpp'])

    def test_versao_nova_substitui_a_antiga(self):
        pecas.baixar_llama()
        novo = dataclasses.replace(modelos.LLAMA, nome='llama-novo.zip')
        with patch.object(modelos, 'LLAMA', novo):
            self.assertFalse(pecas.llama_em_dia())
            pecas.baixar_llama()
        self.assertEqual(self.conteudo(), 'llama-novo.zip')


class ListasTests(unittest.TestCase):
    def test_o_limite_de_caminho_vale_tambem_na_atualizacao(self):
        """A instalação cabia, e a atualização parava ao apagar a pasta antiga, de nome mais comprido."""
        for pasta in ('python', 'python.novo', 'python.anterior'):
            self.assertLessEqual(instalar.CAMINHO_MAIOR + len(f'/{pasta}/') + 169, 259, pasta)

    def test_resumo_dos_arquivos_fixos(self):
        """Um resumo escrito em grupos e comparado com espaços recusaria o arquivo certo."""
        arquivos = [a for m in modelos.MODELOS.values() for a in m.arquivos] + [modelos.LLAMA]
        for resumo in [voice_model.SHA256] + [a.resumo for a in arquivos]:
            self.assertRegex(resumo, r'\A[0-9a-f]{64}\Z')

    def test_toda_dependencia_tem_versao_e_resumo_fixos(self):
        for nome in ('requirements.txt', 'requirements-gpu.txt'):
            texto = (REPO / 'instalador' / nome).read_text(encoding='utf-8').replace('\\\n', ' ')
            linhas = [linha for linha in texto.splitlines() if linha and not linha.lstrip().startswith('#')]
            self.assertGreater(len(linhas), 20)
            for linha in linhas:
                self.assertRegex(linha, r'^[a-z0-9-]+==\S+ .*--hash=sha256:', nome)

    def test_a_lista_da_placa_so_acrescenta(self):
        def pacotes(nome):
            texto = (REPO / 'instalador' / nome).read_text(encoding='utf-8')
            return {linha.split(' ')[0] for linha in texto.splitlines() if '==' in linha and linha[0] != '#'}

        a_mais = pacotes('requirements-gpu.txt') - pacotes('requirements.txt')
        self.assertEqual({p.split('==')[0] for p in a_mais}, {'nvidia-cublas-cu12', 'nvidia-cuda-nvrtc-cu12'})
        self.assertLessEqual(pacotes('requirements.txt'), pacotes('requirements-gpu.txt'))


if __name__ == '__main__':
    unittest.main()
