"""Diálogo de calibração com dublês: sem microfone, sem som, sem modelo e sem o perfil da máquina.

Todo erro técnico dos dublês contém ``segredo``. No fim de cada teste, nenhum texto que passou pela
tela pode conter essa palavra nem a pontuação que a interface não usa.
"""

import os

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import sys
import tempfile
import threading
import time
import types
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import numpy as np
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QColor, QFontDatabase, QKeyEvent, QMouseEvent, QPalette
from PySide6.QtWidgets import QApplication, QLabel, QPushButton

from voz_local import painel_calibracao as painel
from voz_local import theme
from voz_local.audio import write_wav
from voz_local.overlay import ensure_local_fonts

TOCAR, CALAR = painel.tocar, painel.calar  # as de verdade, antes dos dublês
AUDIO = np.zeros(16, dtype=np.float32)
LONGA = ' '.join(['Esta leitura fictícia continua devagar.'] * 18)  # 90 palavras
TUDO = {0, 1, 2}


def resultado(melhor=True):
    return {
        'antes': {'wer': 12.5, 'acertos': 20, 'total': 24, 'tempo': 0.4},
        'depois': {'wer': 9.34, 'acertos': 24, 'total': 24, 'tempo': 0.456},
        'melhor': melhor,
        'motivo': 'Motivo fictício da decisão.',
    }


class SessaoFalsa:
    """O contrato da sessão, em memória. Com ``solta`` fechado, a avaliação segue presa mesmo cancelada."""

    microfone = 'MME|Microfone fictício (USB)'

    def __init__(self, gravadas=(), textos=None, resultado=None, ativo=False, melhor=True):
        textos = textos or [f'Frase fictícia {n}.' for n in ('um', 'dois', 'três')]
        self.frases = [types.SimpleNamespace(texto=t, grupo='Grupo fictício') for t in textos]
        self.gravadas, self.resultado, self.ativo, self.melhor = set(gravadas), resultado, ativo, melhor
        self.resultado_aplicado = ativo
        self.audios, self.falha, self.thread = {}, None, None
        self.solta = threading.Event()
        self.solta.set()

    @property
    def indice(self):
        return next((i for i in range(len(self.frases)) if i not in self.gravadas), 0)

    def _talvez_falhe(self):
        if self.falha is not None:
            raise self.falha

    def caminho(self, i):
        return Path(f'frase-{i}.wav')

    def salvar(self, i, audio):
        self._talvez_falhe()
        self.audios[i] = audio
        self.gravadas.add(i)
        self.resultado = None

    def apagar(self):
        self._talvez_falhe()
        self.gravadas, self.resultado = set(), None

    def avaliar(self, cancelar, progresso):
        self.thread = threading.current_thread()
        progresso(1, 4)
        self.solta.wait(5)
        self._talvez_falhe()
        if cancelar.is_set():
            raise InterruptedError('segredo')
        progresso(4, 4)
        self.resultado = resultado(self.melhor)
        self.resultado_aplicado = False  # a sugestão é sempre diferente do ajuste em uso
        return self.resultado

    def aplicar(self):
        self._talvez_falhe()
        self.ativo = self.resultado_aplicado = True

    def desfazer(self):
        self._talvez_falhe()
        self.ativo = self.resultado_aplicado = False


class CapturaFalsa:
    """O teste diz quanto tempo passou, o nível e qual chamada quebra."""

    def __init__(self, quebra):
        self.quebra, self.eventos = quebra, []
        self.seconds, self.level, self.overflow = 0.0, 0.0, False

    def _anotar(self, nome, *detalhes):
        self.eventos.append((nome, *detalhes))
        if nome == self.quebra:
            raise OSError('segredo')

    def start(self, chave, segundos):
        self._anotar('start', chave, segundos)

    def stop(self):
        self._anotar('stop')
        return AUDIO

    def abort(self):
        self._anotar('abort')


class Dialogo(painel.CalibracaoDialog):
    """O diálogo real, anotando todo texto que chegou à tela."""

    vistos = frozenset()

    def _refletir(self, foco=None):
        super()._refletir(foco)
        fora = (self.frase, self.relogio)
        controles = self.findChildren(QLabel) + self.findChildren(QPushButton)
        self.vistos = self.vistos | {c.text() for c in controles if c not in fora}


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)

    def setUp(self):
        self.capturas, self.quebra = [], ''
        for nome, dubles in (('tocar', Mock(return_value=5.0)), ('calar', Mock())):
            troca = patch.object(painel, nome, dubles)
            setattr(self, nome, troca.start())
            self.addCleanup(troca.stop)

    def abrir(self, *gravadas, **sessao):
        self.s = SessaoFalsa(gravadas, **sessao)
        self.fins = fins = []
        self.d = Dialogo(None, self.s, capture_factory=self.nova_captura)
        self.d.finished.connect(lambda codigo: fins.append(codigo))
        self.addCleanup(self.encerrar, self.s, self.d)
        self.d.show()
        self.app.processEvents()

    def nova_captura(self):
        self.calado = self.calar.called  # o som já tinha parado quando o microfone abriu
        self.capturas.append(CapturaFalsa(self.quebra))
        return self.capturas[-1]

    def encerrar(self, sessao, dialogo):
        sessao.solta.set()
        dialogo.close()
        self.ate(lambda: not dialogo.isVisible())
        for texto in dialogo.vistos:
            self.assertNotRegex(texto, 'segredo|[\u2014\u2013;:]')

    def ate(self, condicao, segundos=3):
        prazo = time.perf_counter() + segundos
        while not condicao() and time.perf_counter() < prazo:
            self.app.processEvents()
            time.sleep(0.005)
        self.assertTrue(condicao(), 'A condição não chegou dentro do prazo.')

    def ativos(self):
        return {b.objectName() for b in self.d.findChildren(QPushButton) if b.isVisible() and b.isEnabled()}

    def onde(self):
        return int(self.d.posicao.text().split()[1])

    def gravar_uma(self):
        self.d.gravar.click()
        self.d.gravar.click()

    def tecla(self, tecla, alvo=None, repetida=False):
        alvo = alvo or self.d.focusWidget()
        for tipo in (QEvent.Type.KeyPress, QEvent.Type.KeyRelease):
            QApplication.sendEvent(
                alvo, QKeyEvent(tipo, tecla, Qt.KeyboardModifier.NoModifier, autorep=repetida)
            )

    def clique_duplo(self, botao):
        """A sequência que o Windows entrega: aperta, solta, aperta como duplo, solta."""
        ponto, tipo, tecla = QPointF(botao.rect().center()), QEvent.Type, Qt.MouseButton
        for evento, presa in (
            (tipo.MouseButtonPress, tecla.LeftButton),
            (tipo.MouseButtonRelease, tecla.NoButton),
            (tipo.MouseButtonDblClick, tecla.LeftButton),
            (tipo.MouseButtonRelease, tecla.NoButton),
        ):
            QApplication.sendEvent(
                botao,
                QMouseEvent(
                    evento,
                    ponto,
                    botao.mapToGlobal(ponto),
                    tecla.LeftButton,
                    presa,
                    Qt.KeyboardModifier.NoModifier,
                ),
            )


class Gravar(Base):
    def test_abre_na_primeira_que_falta_sem_gravar(self):
        self.abrir(0)
        self.assertTrue(self.d.isModal())
        self.assertEqual(self.d.posicao.text(), 'Frase 2 de 3 · Grupo fictício')
        self.assertEqual(self.d.frase.text(), 'Frase fictícia dois.')
        self.assertEqual(self.d.contagem.text(), '1 de 3 frases gravadas')
        self.assertEqual(self.d.microfone.text(), 'Microfone fictício (USB)')
        self.assertIn('só neste computador', self.d.privacidade.text())
        self.assertIn('Se errar uma palavra, grave de novo', self.d.apoio.text())
        self.assertEqual(self.ativos(), {'gravar', 'anterior', 'proxima', 'apagar', 'fechar'})
        self.assertIs(self.d.focusWidget(), self.d.gravar)
        self.assertEqual(self.capturas, [])
        self.tocar.assert_not_called()

    def test_grava_e_conclui_sem_avancar_sozinho(self):
        self.abrir()
        self.d.gravar.click()
        captura = self.capturas[0]
        self.assertEqual(captura.eventos, [('start', SessaoFalsa.microfone, 90)])
        self.assertEqual(self.ativos(), {'gravar', 'cancelar', 'fechar'})
        captura.seconds, captura.level = 67.4, 0.2
        self.d._pulsar()
        self.assertEqual(self.d.relogio.text(), '1:07')
        self.assertGreater(self.d.onda.niveis[-1], 0)
        self.assertTrue(self.d.onda.isVisible() and self.d.relogio.isVisible())
        self.assertEqual(self.d.gravar.text(), 'Concluir')
        self.d.gravar.click()
        self.assertEqual(captura.eventos[1:], [('stop',)])
        self.assertIs(self.s.audios[0], AUDIO)
        self.assertEqual((self.onde(), self.d.titulo.text()), (1, 'Frase gravada'))
        self.assertIs(self.d.focusWidget(), self.d.proxima)
        self.assertFalse(self.d.onda.isVisible() or self.d._pulso.isActive())
        self.assertEqual(len(self.capturas), 1)

    def test_regravacao_recusada_mantem_a_ultima_boa(self):
        self.abrir(*TUDO)
        self.s.falha = ValueError('Trecho curto demais.')
        self.gravar_uma()
        self.assertTrue(self.d.aviso.isVisible())
        self.assertEqual(
            self.d.aviso_texto.text(), 'Trecho curto demais. A gravação anterior continua salva.'
        )
        self.assertEqual((self.s.gravadas, self.s.audios), (TUDO, {}))
        self.assertIs(self.d.focusWidget(), self.d.gravar)
        self.s.falha = None
        self.gravar_uma()
        self.assertFalse(self.d.aviso.isVisible())
        self.assertIs(self.s.audios[0], AUDIO)

    def test_erro_do_disco_nao_mostra_texto_tecnico(self):
        self.abrir()
        self.s.falha = PermissionError('segredo')
        self.gravar_uma()
        self.assertIn('Não foi possível guardar', self.d.aviso_texto.text())
        self.assertEqual(self.d.gravar.text(), 'Gravar')

    def test_cancelar_descarta_so_a_tentativa(self):
        self.abrir(*TUDO)
        self.d.gravar.click()
        self.d.cancelar.click()
        self.assertEqual(self.capturas[0].eventos[1:], [('abort',)])
        self.assertIn('Tentativa descartada. A gravação anterior continua salva.', self.d.apoio.text())
        self.assertEqual((self.s.gravadas, self.s.audios), (TUDO, {}))
        self.assertIs(self.d.focusWidget(), self.d.gravar)

    def test_microfone_sem_amostras_avisa_sem_confundir_silencio_com_falha(self):
        self.abrir(*TUDO)
        self.d.gravar.click()
        captura = self.capturas[0]
        captura.seconds, captura.level = 2.0, 0.0
        self.d._ultima_amostra -= 4
        self.d._pulsar()
        self.assertIs(self.d._captura, captura)
        self.d._ultima_amostra -= 4
        self.d._pulsar()
        self.assertIsNone(self.d._captura)
        self.assertEqual(captura.eventos[1:], [('abort',)])
        self.assertIn('parou de enviar áudio', self.d.aviso_texto.text())
        self.assertIn('continua salva', self.d.aviso_texto.text())
        self.assertEqual((self.s.gravadas, self.s.audios), (TUDO, {}))

    def test_limite_avisa_antes_e_descarta_sem_trocar_a_boa(self):
        self.abrir(*TUDO)
        self.d.gravar.click()
        captura = self.capturas[0]
        captura.seconds = 80.0
        self.d._pulsar()
        self.assertIn('em 10 s', self.d.apoio.text())
        captura.seconds = 90.0
        self.d._pulsar()
        self.assertEqual(captura.eventos[1:], [('abort',)])
        self.assertIn('90 segundos', self.d.aviso_texto.text())
        self.assertEqual(self.s.audios, {})
        self.assertEqual(self.d.gravar.text(), 'Gravar de novo')

    def test_falha_do_microfone_avisa_e_deixa_tentar_de_novo(self):
        for quebra in ('start', 'stop'):
            with self.subTest(quebra=quebra):
                self.quebra = quebra
                self.abrir()
                self.d.gravar.click()
                if quebra == 'stop':
                    self.d.gravar.click()
                self.assertTrue(self.d.aviso.isVisible())
                self.assertEqual(self.capturas[-1].eventos[-1], ('abort',))
                self.assertEqual((self.d.gravar.text(), self.s.audios), ('Gravar', {}))
                self.quebra = ''
                self.d.gravar.click()
                self.assertEqual(self.d.gravar.text(), 'Concluir')
                self.encerrar(self.s, self.d)

    def test_audio_com_perda_nao_e_salvo(self):
        self.abrir()
        self.d.gravar.click()
        self.capturas[0].overflow = True
        self.d.gravar.click()
        self.assertIn('perdeu parte do áudio', self.d.aviso_texto.text())
        self.assertEqual(self.s.audios, {})

    def test_fechar_solta_o_microfone_sem_salvar(self):
        self.abrir()
        self.d.gravar.click()
        self.assertTrue(self.d.close())
        self.assertEqual(self.capturas[0].eventos[1:], [('abort',)])
        self.assertFalse(self.d._pulso.isActive())
        self.assertEqual((self.fins, self.s.audios), ([0], {}))


class OuvirENavegar(Base):
    def test_ouvir_e_parar(self):
        self.abrir(*TUDO)
        self.d.ouvir.click()
        self.tocar.assert_called_once_with(self.s.caminho(0))
        self.assertEqual(self.d.ouvir.text(), 'Parar')
        self.d.ouvir.click()
        self.assertEqual(self.d.ouvir.text(), 'Ouvir')
        self.calar.assert_called_once_with()
        self.tocar.return_value = 0.0
        self.d.ouvir.click()
        self.assertEqual(self.d.ouvir.text(), 'Parar')
        self.ate(lambda: self.d.ouvir.text() == 'Ouvir')
        self.calar.assert_called_once_with()  # o segundo terminou sozinho

    def test_som_para_antes_de_qualquer_outra_acao(self):
        for acao in ('gravar', 'proxima', 'avaliar', 'apagar', 'fechar'):
            with self.subTest(acao=acao):
                self.calar.reset_mock()
                self.abrir(*TUDO)
                self.d.ouvir.click()
                getattr(self.d, acao).click()
                self.calar.assert_called_once_with()
                self.assertFalse(self.d._som.isActive())
                if acao == 'gravar':
                    self.assertTrue(self.calado)
                self.encerrar(self.s, self.d)

    def test_falha_ao_tocar_vira_aviso(self):
        self.abrir(*TUDO)
        self.tocar.side_effect = RuntimeError('segredo')
        self.d.ouvir.click()
        self.assertIn('Não foi possível tocar', self.d.aviso_texto.text())
        self.assertEqual(self.d.ouvir.text(), 'Ouvir')

    def test_vai_volta_e_salta_para_a_que_falta(self):
        self.abrir(0, 2)
        self.assertEqual(self.onde(), 2)
        self.d.anterior.click()
        self.assertEqual(self.onde(), 1)
        self.assertNotIn('anterior', self.ativos())
        self.d.proxima.click()
        self.assertIs(self.d.focusWidget(), self.d.gravar)
        self.d.proxima.click()
        self.assertEqual((self.onde(), self.d.proxima.text()), (3, 'Ir para a que falta'))
        self.d.proxima.click()
        self.assertEqual(self.onde(), 2)
        self.gravar_uma()
        self.assertIs(self.d.focusWidget(), self.d.avaliar)
        self.d.proxima.click()
        self.assertEqual((self.onde(), self.d.proxima.text()), (3, 'Próxima'))
        self.assertNotIn('proxima', self.ativos())


class Avaliar(Base):
    def em_curso(self, **sessao):
        self.abrir(*TUDO, **sessao)
        self.s.solta.clear()
        self.d.avaliar.click()
        self.ate(lambda: self.d.barra.value() == 1 and self.d.barra.maximum() == 4)

    def soltar(self):
        self.s.solta.set()
        self.ate(lambda: self.d._trabalho is None)

    def test_so_avalia_com_tudo_gravado_e_com_um_clique(self):
        self.abrir(0, 1)
        self.d.avaliar.click()
        self.d.gravar.click()
        self.assertNotIn('avaliar', self.ativos())
        self.d.gravar.click()
        self.assertIn('avaliar', self.ativos())
        self.assertEqual(self.d.avaliar.property('primary'), 'true')
        self.app.processEvents()
        self.assertIsNone(self.s.thread)

    def test_roda_fora_da_interface_e_compara_sem_aplicar(self):
        self.em_curso()
        self.assertIsNot(self.s.thread, threading.main_thread())
        self.assertEqual(self.d.etapa.text(), '1 de 4 comparações feitas')
        self.assertEqual(self.ativos(), {'cancelar_avaliacao', 'fechar'})
        self.soltar()
        self.assertEqual(
            {k: v.text() for k, v in self.d.valores.items()},
            {
                ('wer', 'antes'): '12,5%',
                ('wer', 'depois'): '9,3%',
                ('termos', 'antes'): '20 de 24',
                ('termos', 'depois'): '24 de 24',
                ('tempo', 'antes'): '0,40 s',
                ('tempo', 'depois'): '0,46 s',
            },
        )
        self.assertEqual(self.d.apoio.text(), 'Motivo fictício da decisão.')
        self.assertEqual(self.ativos(), {'apagar', 'fechar', 'rever', 'aplicar'})
        self.assertIs(self.d.focusWidget(), self.d)
        self.assertFalse(self.s.ativo)

    def test_fechar_espera_o_trabalho_terminar(self):
        self.em_curso()
        self.assertFalse(self.d.close())
        self.d.reject()
        self.app.processEvents()
        self.assertTrue(self.d.isVisible() and self.s.thread.is_alive())
        self.assertEqual((self.fins, self.d.titulo.text()), ([], 'Cancelando a avaliação'))
        self.s.solta.set()
        self.ate(lambda: self.fins)
        self.assertEqual(self.fins, [0])
        self.assertFalse(self.d.isVisible() or self.s.thread.is_alive())
        self.assertIsNone(self.s.resultado)

    def test_cancelar_preserva_as_gravacoes_e_permite_avaliar_de_novo(self):
        for por_esc in (False, True):
            with self.subTest(por_esc=por_esc):
                self.em_curso()
                self.tecla(Qt.Key.Key_Escape) if por_esc else self.d.cancelar_avaliacao.click()
                self.assertEqual(self.ativos(), {'fechar'})
                self.soltar()
                self.assertTrue(self.d.isVisible())
                self.assertIn('Avaliação cancelada', self.d.apoio.text())
                self.assertEqual((self.s.gravadas, self.s.resultado), (TUDO, None))
                self.d.avaliar.click()
                self.ate(lambda: self.d._trabalho is None)
                self.assertIn('aplicar', self.ativos())
                self.encerrar(self.s, self.d)

    def test_erro_da_avaliacao_vira_aviso(self):
        padrao = 'A avaliação parou antes do fim. Suas gravações continuam salvas.'
        for erro, texto in (
            (RuntimeError('O modelo local não respondeu.'), 'O modelo local não respondeu.'),
            (KeyError('segredo'), padrao),
            (SystemExit('segredo'), padrao),
        ):
            with self.subTest(erro=type(erro).__name__):
                self.em_curso()
                self.s.falha = erro
                self.soltar()
                self.assertTrue(self.d.aviso.isVisible())
                self.assertEqual(self.d.aviso_texto.text(), texto)
                self.d.entendi.click()
                self.assertFalse(self.d.aviso.isVisible())
                self.assertIn('avaliar', self.ativos())
                self.encerrar(self.s, self.d)

    def test_so_aplica_o_que_melhorou_e_desfaz(self):
        self.em_curso(melhor=False)
        self.soltar()
        self.assertEqual(self.d.titulo.text(), 'Melhor manter o ditado como está')
        self.assertEqual(self.d.valores['wer', 'antes'].property('destaque'), 'true')
        self.d.aplicar.click()
        self.assertFalse(self.s.ativo)
        self.encerrar(self.s, self.d)

        self.em_curso()
        self.soltar()
        self.assertEqual(self.d.valores['wer', 'depois'].property('destaque'), 'true')
        self.d.aplicar.click()
        self.assertTrue(self.s.ativo and self.d.em_uso.isVisible())
        self.assertEqual(self.d.titulo.text(), 'Calibração em uso')
        self.assertEqual(self.ativos(), {'apagar', 'fechar', 'rever', 'desfazer'})
        self.d.desfazer.click()
        self.assertFalse(self.s.ativo or self.d.em_uso.isVisible())
        self.assertIn('aplicar', self.ativos())
        self.d.aplicar.click()
        self.assertTrue(self.s.ativo)

    def test_falha_ao_aplicar_mantem_a_escolha_na_tela(self):
        self.abrir(*TUDO, resultado=resultado())
        self.s.falha = OSError('segredo')
        self.d.aplicar.click()
        self.assertIn('Não foi possível aplicar', self.d.aviso_texto.text())
        self.assertFalse(self.s.ativo)
        self.assertIn('aplicar', self.ativos())

    def test_resultado_salvo_volta_sem_avaliar_de_novo(self):
        self.abrir(*TUDO, resultado=resultado())
        self.assertEqual(self.d.titulo.text(), 'A calibração melhorou o ditado')
        self.assertIs(self.d.focusWidget(), self.d)
        self.d.rever.click()
        self.assertEqual((self.onde(), self.d.avaliar.text()), (1, 'Ver resultado'))
        self.d.avaliar.click()
        self.assertIn('aplicar', self.ativos())
        self.assertIsNone(self.s.thread)
        self.d.rever.click()
        self.gravar_uma()
        self.assertEqual(self.d.avaliar.text(), 'Avaliar')

    def test_nova_sugestao_disponivel_mesmo_com_outro_perfil_ativo(self):
        self.abrir(*TUDO, resultado=resultado(), ativo=True)
        self.s.resultado_aplicado = False
        self.d._refletir()
        self.assertEqual(self.d.titulo.text(), 'A calibração melhorou o ditado')
        self.assertIn('aplicar', self.ativos())
        self.assertIn('desfazer', self.ativos())

    def test_sugestao_de_voltar_ao_padrao_nao_promete_desfazer(self):
        self.abrir(*TUDO, resultado=resultado(), ativo=True)
        self.s.resultado_aplicado = False
        self.s.aplicar = lambda: vars(self.s).update(ativo=False, resultado_aplicado=True)
        self.d._refletir()
        self.d.aplicar.click()
        self.assertEqual(
            (self.d.titulo.text(), self.d.apoio.text()),
            ('Ajuste padrão em uso', 'O ditado voltou ao ajuste padrão.'),
        )
        self.assertNotIn('desfazer', self.ativos())

    def test_apagar_pede_confirmacao(self):
        self.abrir(*TUDO, resultado=resultado(), ativo=True)
        self.d.apagar.click()
        self.assertIn('continua valendo', self.d.aviso_texto.text())
        self.assertIs(self.d.focusWidget(), self.d.manter)
        self.d.manter.click()
        self.assertEqual(self.s.gravadas, TUDO)
        self.assertFalse(self.d.aviso.isVisible())
        self.s.falha = PermissionError('segredo')
        self.d.apagar.click()
        self.d.confirmar_apagar.click()
        self.assertIn('Não foi possível apagar', self.d.aviso_texto.text())
        self.s.falha = None
        self.d.apagar.click()
        self.d.confirmar_apagar.click()
        self.assertEqual((self.s.gravadas, self.s.ativo), (set(), True))
        self.assertEqual((self.onde(), self.d.titulo.text()), (1, 'Pronto para gravar'))
        self.assertIn('Gravações apagadas.', self.d.apoio.text())
        self.assertNotIn('apagar', self.ativos())


class TecladoEMouse(Base):
    def test_enter_nao_aciona_nada(self):
        for salvo in (None, resultado()):
            with self.subTest(pagina='frases' if salvo is None else 'resultado'):
                self.abrir(*TUDO, resultado=salvo)
                self.d.apagar.click()
                antes = self.ativos()
                self.assertIn('confirmar_apagar', antes)
                for botao in self.d.findChildren(QPushButton):
                    self.assertFalse(botao.autoDefault() or botao.isDefault(), botao.objectName())
                    if botao.objectName() in antes:
                        self.tecla(Qt.Key.Key_Return, botao)
                        self.tecla(Qt.Key.Key_Enter, botao)
                self.assertEqual(self.ativos(), antes)
                self.assertEqual((self.capturas, self.s.thread, self.fins), ([], None, []))
                self.assertEqual((self.s.gravadas, self.s.ativo), (TUDO, False))
                self.tocar.assert_not_called()
                self.encerrar(self.s, self.d)

    def test_espaco_percorre_gravar_concluir_e_seguir(self):
        self.abrir()
        self.tecla(Qt.Key.Key_Space)
        self.assertEqual(self.d.gravar.text(), 'Concluir')
        self.tecla(Qt.Key.Key_Space)
        self.assertEqual((self.s.gravadas, self.onde()), ({0}, 1))
        self.tecla(Qt.Key.Key_Space)
        self.assertEqual(self.onde(), 2)
        self.assertIs(self.d.focusWidget(), self.d.gravar)
        self.assertEqual(len(self.capturas), 1)

    def test_esc_desfaz_so_a_etapa_atual(self):
        self.abrir()
        self.d.gravar.click()
        self.tecla(Qt.Key.Key_Escape)
        self.assertEqual(self.capturas[0].eventos[1:], [('abort',)])
        self.tecla(Qt.Key.Key_Escape, repetida=True)
        self.s.falha = ValueError('Trecho curto demais.')
        self.gravar_uma()
        self.tecla(Qt.Key.Key_Escape)
        self.assertFalse(self.d.aviso.isVisible())
        self.assertEqual(self.fins, [])
        self.tecla(Qt.Key.Key_Escape)
        self.assertEqual(self.fins, [0])

    def test_clique_duplo_vale_por_um(self):
        self.abrir()
        self.clique_duplo(self.d.gravar)
        self.assertEqual(self.d.gravar.text(), 'Concluir')
        self.clique_duplo(self.d.gravar)
        self.assertEqual(self.s.gravadas, {0})
        self.assertEqual(len(self.capturas), 1)


class Medidas(Base):
    """Tema e fontes de verdade em 760 por 490, o que sobra de uma tela de 800 por 600."""

    def setUp(self):
        ensure_local_fonts()
        if 'Segoe UI' not in QFontDatabase.families():
            self.skipTest('Sem as fontes do Windows, a medida do texto não é a real.')
        self.addCleanup(self.app.setStyleSheet, self.app.styleSheet())
        theme.apply(self.app)
        super().setUp()

    def caber(self, estado):
        self.d.resize(760, 490)
        for _ in range(6):
            self.app.processEvents()
        with self.subTest(estado=estado):
            self.assertEqual((self.d.width(), self.d.height()), (760, 490))
            for controle in self.d.findChildren(QLabel) + self.d.findChildren(QPushButton):
                if not controle.isVisible() or controle is self.d.frase:
                    continue
                nome = f'{controle.objectName()} "{controle.text()}"'
                canto = controle.mapTo(self.d, controle.rect().bottomRight())
                self.assertTrue(self.d.rect().contains(canto), nome)
                if controle.hasHeightForWidth():
                    self.assertGreaterEqual(
                        controle.height(), controle.heightForWidth(controle.width()), nome
                    )
                else:
                    self.assertGreaterEqual(controle.width(), controle.sizeHint().width(), nome)
                    self.assertGreaterEqual(controle.height(), controle.sizeHint().height(), nome)

    def test_todos_os_estados_cabem_em_800_por_600(self):
        self.abrir(textos=['Frase fictícia curta.', LONGA], ativo=True)
        self.caber('curta')
        self.gravar_uma()
        self.d.proxima.click()
        self.caber('longa')
        self.d.gravar.click()
        self.caber('gravando')
        self.capturas[-1].overflow = True
        self.d.gravar.click()
        self.caber('aviso')
        self.gravar_uma()
        self.d.apagar.click()
        self.caber('confirmação')
        self.s.solta.clear()
        self.d.avaliar.click()
        self.caber('avaliando')
        self.s.solta.set()
        self.ate(lambda: self.d._trabalho is None)
        self.caber('resultado')
        self.d.aplicar.click()
        self.caber('em uso')

    def test_frase_de_90_palavras_aparece_inteira_rolando(self):
        self.abrir(textos=[LONGA])
        self.caber('longa')
        frase, vista, barra = self.d.frase, self.d.rolagem.viewport(), self.d.rolagem.verticalScrollBar()
        self.assertEqual(frase.property('longa'), 'true')
        self.assertLessEqual(frase.width(), vista.width())
        self.assertGreaterEqual(frase.height(), frase.heightForWidth(frase.width()))
        barra.setValue(barra.maximum())
        self.assertLess(frase.mapTo(vista, frase.rect().bottomLeft()).y(), vista.height())
        self.d.gravar.click()
        self.assertEqual(barra.value(), 0)

    def test_a_frase_nao_muda_de_lugar_ao_gravar_e_cancelar(self):
        def lugar():
            return self.d.rolagem.mapTo(self.d, QPoint(0, 0)), self.d.rolagem.size()

        self.abrir()
        self.caber('parado')
        antes = lugar()
        for botao, estado in ((self.d.gravar, 'gravando'), (self.d.cancelar, 'cancelado')):
            botao.click()
            self.caber(estado)
            self.assertEqual(lugar(), antes, estado)

    def test_paleta_escura_do_windows_nao_vaza(self):
        self.addCleanup(self.app.setPalette, QPalette(self.app.palette()))
        self.app.setPalette(QPalette(QColor('#202020'), QColor('#202020')))
        self.abrir()
        self.caber('escuro')
        imagem = self.d.grab().toImage()
        frase = self.d.rolagem.mapTo(self.d, QPoint(8, 6))
        # mapTo usa pontos lógicos. A captura contém pixels físicos na escala do monitor.
        escala = imagem.devicePixelRatio()
        self.assertEqual(imagem.pixelColor(QPoint(4, 4) * escala), QColor(theme.GROUND))
        self.assertEqual(imagem.pixelColor(frase * escala), QColor(theme.SHEET))


class SomEMicrofone(unittest.TestCase):
    def test_winsound_toca_sem_esperar_e_cala(self):
        falso = types.SimpleNamespace(SND_FILENAME=1, SND_ASYNC=2, SND_NODEFAULT=4, PlaySound=Mock())
        with tempfile.TemporaryDirectory() as pasta, patch.dict(sys.modules, winsound=falso):
            caminho = Path(pasta) / 'ficticio.wav'
            write_wav(caminho, np.zeros(8000, dtype=np.float32))
            self.assertEqual(TOCAR(caminho), 0.5)
            falso.PlaySound.assert_called_once_with(str(caminho), 7)
            falso.PlaySound.side_effect = RuntimeError('Nada tocando')
            CALAR()
            falso.PlaySound.assert_called_with(None, 0)

    def test_nome_do_microfone(self):
        self.assertEqual(painel.nome_microfone('MME|Microfone fictício (USB)'), 'Microfone fictício (USB)')
        self.assertEqual(painel.nome_microfone(''), 'Microfone padrão do sistema')


if __name__ == '__main__':
    unittest.main()
