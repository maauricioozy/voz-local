"""Calibração de precisão: ler frases conhecidas e comparar o ditado antes e depois do ajuste.

O diálogo cuida só da conversa com a pessoa. Guardar, avaliar e aplicar é trabalho da ``sessao``.
Nada grava, toca ou avalia sem um clique. A avaliação roda em uma thread e volta por sinais.
"""

from __future__ import annotations

import math
import threading
import time
import wave

from PySide6.QtCore import QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from . import theme
from .audio import Capture
from .painel_ditado import OndaVoz, _escrever, _marcar, _rotulo

LIMITE = 90  # segundos por tentativa
LONGA = 45  # acima disso, em palavras, a frase usa letra menor
FRASES, AVALIANDO, RESULTADO = range(3)  # páginas, na ordem da pilha


def _decimal(valor, casas: int) -> str:
    return f'{valor:.{casas}f}'.replace('.', ',')


# Linhas do resultado: chave, nome na tela e como o valor aparece.
MEDIDAS = (
    ('wer', 'Palavras erradas (WER)', lambda m: _decimal(m['wer'], 1) + '%'),
    ('termos', 'Termos importantes certos', lambda m: f'{m["acertos"]} de {m["total"]}'),
    ('tempo', 'Tempo típico por frase', lambda m: _decimal(m['tempo'], 2) + ' s'),
)


# O PySide6-Essentials não traz o QtMultimedia. O winsound já vem no Python, segue a saída de som do
# Windows e não mexe em volume nenhum. Ele não avisa quando acaba, então a duração sai do arquivo.


def tocar(caminho) -> float:
    """Começa a tocar o WAV e devolve a duração em segundos."""
    import winsound

    with wave.open(str(caminho), 'rb') as wav:
        segundos = wav.getnframes() / wav.getframerate()
    winsound.PlaySound(str(caminho), winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT)
    return segundos


def calar() -> None:
    import winsound

    try:
        winsound.PlaySound(None, 0)
    except RuntimeError:
        pass  # já não havia som tocando


def nome_microfone(chave: str) -> str:
    """A chave guardada é ``API|nome``. Vazia quer dizer o padrão do sistema."""
    return chave.split('|', 1)[-1].strip() or 'Microfone padrão do sistema'


def _recado(erro, padrao: str) -> str:
    """Só ValueError e RuntimeError trazem texto escrito para a pessoa. Os outros podem expor caminho e usuário."""
    return str(erro) if type(erro) in (ValueError, RuntimeError) and str(erro).strip() else padrao


def _estilo() -> str:
    """O que o tema não cobre, sempre com as cores dele, para o diálogo mudar junto com a janela."""
    t = theme
    return f"""
QLabel#palcoTitulo {{ font-size: 24px; }}
QScrollArea#rolagem {{ background: {t.SHEET}; border: 1px solid {t.SHEET}; border-radius: 6px; }}
QScrollArea#rolagem:focus {{ border-color: {t.ACCENT}; }}
QLabel#frase {{ font-family: 'Segoe UI Variable Display', 'Segoe UI'; font-size: 23px; color: {t.T1}; background: {t.SHEET}; padding: 2px 4px; }}
QLabel#frase[longa="true"] {{ font-size: 18px; }}
QLabel#selo {{ background: {t.SURFACE}; color: {t.T3}; border: 1px solid {t.LINE}; border-radius: 11px; padding: 3px 10px; font-size: 12px; font-weight: 600; }}
QLabel#selo[tom="feito"] {{ background: {t.WASH}; color: {t.ACCENT_INK}; border-color: {t.WASH_LINE}; }}
QLabel#etiqueta {{ background: {t.SHEET}; color: {t.T2}; border: 1px solid {t.EDGE}; border-radius: 7px; padding: 4px 10px; font-size: 12px; font-weight: 600; }}
QLabel#coluna {{ color: {t.T3}; font-size: 12px; font-weight: 600; padding-bottom: 4px; }}
QLabel#medida, QLabel#valor {{ border: none; border-top: 1px solid {t.LINE}; padding: 6px 0; }}
QLabel#medida {{ font-size: 14px; color: {t.T2}; }}
QLabel#valor {{ font-size: 22px; color: {t.T3}; }}
QLabel#valor[destaque="true"] {{ color: {t.T1}; font-weight: 700; }}
QPushButton#apagar {{ background: transparent; color: {t.T3}; border-color: transparent; }}
QPushButton#apagar:hover {{ background: {t.WASH}; color: {t.T1}; }}
QPushButton#apagar:focus {{ border-color: {t.ACCENT}; }}
QPushButton#apagar:disabled {{ color: {t.T4}; }}
"""


class Trilha(QWidget):
    """Uma marca por frase, cheia quando há gravação e mais alta na frase atual."""

    def __init__(self):
        super().__init__()
        self.setFixedHeight(10)
        self._estado = (0, frozenset(), 0)

    def mostrar(self, total, gravadas, atual) -> None:
        self._estado = (total, gravadas, atual)
        self.update()

    def paintEvent(self, _evento):
        total, gravadas, atual = self._estado
        passo = self.width() / max(1, total)
        pintor = QPainter(self)
        pintor.setRenderHint(QPainter.RenderHint.Antialiasing)
        pintor.setPen(Qt.PenStyle.NoPen)
        for i in range(total):
            altura = 10 if i == atual else 5
            pintor.setBrush(QColor(theme.ACCENT if i in gravadas else theme.T4 if i == atual else theme.EDGE))
            pintor.drawRoundedRect(
                QRectF(i * passo, (10 - altura) / 2, max(2.0, passo - 4), altura), 2.5, 2.5
            )
        pintor.end()


class BotaoUnico(QPushButton):
    """Clique duplo conta como um. Sem isso o segundo clique em Concluir abriria o microfone de novo."""

    def mouseDoubleClickEvent(self, evento):
        evento.accept()


class CalibracaoDialog(QDialog):
    """Modal de calibração. Cada botão é um atributo com o mesmo nome do seu ``objectName``."""

    _andou = Signal(int, int)  # avaliação: feitas e total
    _acabou = Signal(object)  # avaliação: None ou a exceção

    def __init__(self, parent, sessao, *, capture_factory=Capture):
        super().__init__(parent)
        self.sessao = sessao
        self._nova_captura = capture_factory
        self._captura = None  # gravação em curso
        self._trabalho = None  # thread da avaliação em curso
        self._parar = threading.Event()
        self._fechar_no_fim = False
        self._atual = sessao.indice
        self._no_resultado = True  # só tem efeito quando existe um resultado
        self._aviso = None  # texto, tom e se pede confirmação
        self._nota = ''  # resposta curta à última ação
        self._andou.connect(self._progredir)
        self._acabou.connect(self._terminar)
        self._pulso = QTimer(self)
        self._pulso.setInterval(
            200 if getattr(getattr(parent, 'overlay', None), 'reduce_motion', False) else 40
        )
        self._pulso.timeout.connect(self._pulsar)
        self._som = QTimer(self)  # ativo enquanto uma gravação toca
        self._som.setSingleShot(True)
        self._som.timeout.connect(self._refletir)

        self.setWindowTitle('Calibrar voz')
        self.setModal(True)
        self.setStyleSheet(_estilo())
        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 16, 24, 12)
        lay.setSpacing(10)
        lay.addWidget(self._montar_topo())
        lay.addLayout(self._montar_progresso())
        self.paginas = QStackedWidget()
        for pagina in (self._montar_frases(), self._montar_avaliacao(), self._montar_resultado()):
            self.paginas.addWidget(pagina)
        lay.addWidget(self.paginas, 1)
        lay.addWidget(self._montar_uso())
        lay.addLayout(self._montar_rodape())
        self.setMinimumWidth(640)
        tela = (parent or self).screen().availableGeometry()
        self.resize(min(780, tela.width() - 40), min(620, tela.height() - 60))
        self._refletir(self.gravar)

    # Montagem, de cima para baixo.

    def _botao(self, nome, texto, acao, grande=False, tipo=BotaoUnico):
        botao = tipo(texto)
        botao.setObjectName(nome)
        botao.setAutoDefault(False)  # Enter não aciona nada aqui, só Espaço no botão em foco
        if grande:
            botao.setProperty('grande', 'true')
        botao.clicked.connect(acao)
        setattr(self, nome, botao)
        return botao

    @staticmethod
    def _folha():
        folha = QFrame()
        folha.setObjectName('folha')
        lay = QVBoxLayout(folha)
        lay.setContentsMargins(20, 12, 20, 12)
        lay.setSpacing(8)
        return folha, lay

    def _montar_topo(self):
        """Título e apoio. Um aviso ocupa o mesmo lugar, sem empurrar o resto."""
        palco = QWidget()
        lay = QVBoxLayout(palco)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(2)
        self.titulo = _rotulo('palcoTitulo')
        lay.addWidget(self.titulo)
        self.apoio = _rotulo('palcoApoio')
        self.apoio.setMinimumHeight(40)  # duas linhas sempre, para a frase não pular ao começar a gravar
        self.apoio.setAlignment(Qt.AlignmentFlag.AlignTop)
        lay.addWidget(self.apoio)
        self.aviso = QFrame()
        self.aviso.setObjectName('aviso')
        linha = QHBoxLayout(self.aviso)
        linha.setContentsMargins(16, 8, 10, 8)
        linha.setSpacing(8)
        self.aviso_texto = _rotulo('avisoTexto')
        linha.addWidget(self.aviso_texto, 1)
        linha.addWidget(self._botao('manter', 'Manter', self._dispensar))
        linha.addWidget(self._botao('confirmar_apagar', 'Apagar agora', self._apagar))
        linha.addWidget(self._botao('entendi', 'Entendi', self._dispensar))
        self.topo = QStackedWidget()
        self.topo.addWidget(palco)
        self.topo.addWidget(self.aviso)
        return self.topo

    def _montar_progresso(self):
        linha = QHBoxLayout()
        linha.setSpacing(14)
        self.trilha = Trilha()
        linha.addWidget(self.trilha, 1)
        self.contagem = QLabel()
        self.contagem.setObjectName('hint')
        linha.addWidget(self.contagem)
        return linha

    def _montar_frases(self):
        pagina = QWidget()
        lay = QVBoxLayout(pagina)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(10)
        folha, dentro = self._folha()
        lay.addWidget(folha, 1)
        cabeca = QHBoxLayout()
        dentro.addLayout(cabeca)
        self.posicao = _rotulo('usoFrase')
        cabeca.addWidget(self.posicao, 1)
        self.selo = QLabel()
        self.selo.setObjectName('selo')
        cabeca.addWidget(self.selo, 0, Qt.AlignmentFlag.AlignVCenter)
        self.frase = _rotulo('frase')
        self.rolagem = QScrollArea()
        self.rolagem.setObjectName('rolagem')
        self.rolagem.setAccessibleName('Frase para ler')
        # Só o Tab entra no texto. Um clique nele durante a leitura não tira o Espaço de Concluir.
        self.rolagem.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.rolagem.setWidgetResizable(True)
        self.rolagem.setMinimumHeight(60)
        self.rolagem.setWidget(self.frase)
        dentro.addWidget(self.rolagem, 1)

        linha = QHBoxLayout()
        linha.setSpacing(10)
        lay.addLayout(linha)
        linha.addWidget(self._botao('gravar', 'Gravar', self._gravar, True))
        linha.addWidget(self._botao('cancelar', 'Cancelar', self._descartar, True))
        linha.addWidget(self._botao('ouvir', 'Ouvir', self._ouvir, True))
        linha.addStretch()
        self.onda = OndaVoz()
        linha.addWidget(self.onda)
        self.relogio = QLabel('0:00')
        self.relogio.setObjectName('relogio')
        self.relogio.setMinimumWidth(66)
        self.relogio.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.relogio.setAccessibleName('Tempo de gravação')
        linha.addWidget(self.relogio)
        # Aqui dois cliques rápidos são duas frases, então o botão é o comum.
        linha.addWidget(self._botao('anterior', 'Anterior', self._anterior, True, QPushButton))
        linha.addWidget(self._botao('proxima', 'Próxima', self._proxima, True, QPushButton))
        return pagina

    def _montar_avaliacao(self):
        folha, lay = self._folha()
        lay.addStretch()
        self.etapa = _rotulo('usoFrase')
        lay.addWidget(self.etapa)
        self.barra = QProgressBar()
        self.barra.setTextVisible(False)
        self.barra.setAccessibleName('Andamento da avaliação')
        lay.addWidget(self.barra)
        cancelar = self._botao('cancelar_avaliacao', 'Cancelar avaliação', self._cancelar_avaliacao)
        lay.addWidget(cancelar, 0, Qt.AlignmentFlag.AlignLeft)
        lay.addStretch()
        return folha

    def _montar_resultado(self):
        folha, lay = self._folha()
        grade = QGridLayout()
        grade.setSpacing(0)
        for coluna, (texto, peso) in enumerate((('', 2), ('Antes', 1), ('Depois', 1))):
            grade.setColumnStretch(coluna, peso)
            cabeca = QLabel(texto)
            cabeca.setObjectName('coluna')
            grade.addWidget(cabeca, 0, coluna)
        self.valores = {}
        for linha, (chave, nome, _) in enumerate(MEDIDAS, 1):
            grade.addWidget(_rotulo('medida', nome), linha, 0)
            for coluna, lado in enumerate(('antes', 'depois'), 1):
                valor = self.valores[chave, lado] = QLabel()
                valor.setObjectName('valor')
                grade.addWidget(valor, linha, coluna)
        lay.addStretch()
        lay.addLayout(grade)
        lay.addStretch()
        return folha

    def _montar_uso(self):
        uso = QFrame()
        uso.setObjectName('uso')
        linha = QHBoxLayout(uso)
        linha.setContentsMargins(14, 7, 10, 7)
        linha.setSpacing(12)
        etiqueta = QLabel('Microfone')
        etiqueta.setObjectName('etiqueta')
        linha.addWidget(etiqueta, 0, Qt.AlignmentFlag.AlignVCenter)
        textos = QVBoxLayout()
        textos.setSpacing(1)
        linha.addLayout(textos, 1)
        nome = getattr(self.sessao, 'nome_microfone', '') or nome_microfone(self.sessao.microfone)
        self.microfone = _rotulo('usoFrase', nome)
        textos.addWidget(self.microfone)
        self.privacidade = _rotulo('hint', 'Áudio, análise e resultado ficam só neste computador.')
        textos.addWidget(self.privacidade)
        self.em_uso = QLabel('Calibração em uso')
        self.em_uso.setObjectName('selo')
        self.em_uso.setProperty('tom', 'feito')
        linha.addWidget(self.em_uso, 0, Qt.AlignmentFlag.AlignVCenter)
        linha.addWidget(self._botao('desfazer', 'Desfazer', self._desfazer))
        return uso

    def _montar_rodape(self):
        linha = QHBoxLayout()
        linha.setSpacing(10)
        linha.addWidget(self._botao('apagar', 'Apagar gravações', self._pedir_apagar))
        linha.addStretch()
        linha.addWidget(self._botao('fechar', 'Fechar', self.reject))
        linha.addWidget(self._botao('rever', 'Rever frases', self._rever))
        linha.addWidget(self._botao('avaliar', 'Avaliar', self._avaliar))
        linha.addWidget(theme.primary(self._botao('aplicar', 'Aplicar calibração', self._aplicar)))
        return linha

    # Estado.

    def _refletir(self, foco=None):
        """Único lugar que mostra, esconde e habilita. ``foco`` diz onde o teclado continua."""
        foco = foco or self.focusWidget() or self
        sessao = self.sessao
        total, gravadas, resultado, ativo = (
            len(sessao.frases),
            sessao.gravadas,
            sessao.resultado,
            bool(sessao.ativo),
        )
        gravando, avaliando = self._captura is not None, self._trabalho is not None
        livre = not gravando and not avaliando
        pagina = AVALIANDO if avaliando else RESULTADO if resultado and self._no_resultado else FRASES
        nas_frases = livre and pagina == FRASES
        tem, completo = self._atual in gravadas, len(gravadas) == total
        seguinte = self._seguinte()
        avisando = self._aviso is not None
        confirmando = avisando and self._aviso[2]
        aplicado = pagina == RESULTADO and sessao.resultado_aplicado
        aplicavel = pagina == RESULTADO and bool(resultado['melhor']) and not aplicado

        self.topo.setCurrentIndex(1 if avisando else 0)
        self.paginas.setCurrentIndex(pagina)
        for botao, visivel, habilitado in (
            (self.manter, confirmando, True),
            (self.confirmar_apagar, confirmando, True),
            (self.entendi, avisando and not confirmando, True),
            (self.gravar, pagina == FRASES, True),
            (self.cancelar, gravando, True),
            (self.ouvir, nas_frases and tem, True),
            (self.anterior, nas_frases, self._atual > 0),
            (self.proxima, nas_frases, seguinte is not None),
            (self.cancelar_avaliacao, avaliando, not self._parar.is_set()),
            (self.desfazer, ativo, livre),
            (self.apagar, bool(gravadas), livre),
            (self.fechar, True, not self._fechar_no_fim),
            (self.rever, pagina == RESULTADO, True),
            (self.avaliar, pagina == FRASES, livre and completo),
            (self.aplicar, aplicavel, True),
        ):
            botao.setVisible(visivel)
            botao.setEnabled(visivel and habilitado)
        principal = self.gravar if gravando or not tem else self.avaliar if completo else self.proxima
        for botao in (self.gravar, self.proxima, self.avaliar):
            _marcar(botao, 'primary', 'true' if botao is principal else 'false')
        _escrever(self.gravar, 'Concluir' if gravando else 'Gravar de novo' if tem else 'Gravar')
        _escrever(self.ouvir, 'Parar' if self._som.isActive() else 'Ouvir')
        _escrever(
            self.proxima, 'Próxima' if seguinte is None or seguinte > self._atual else 'Ir para a que falta'
        )
        _escrever(self.avaliar, 'Ver resultado' if resultado else 'Avaliar')

        frase = sessao.frases[self._atual]
        _escrever(self.posicao, f'Frase {self._atual + 1} de {total} · {frase.grupo}')
        _escrever(self.frase, frase.texto)
        _marcar(self.frase, 'longa', 'true' if len(frase.texto.split()) > LONGA else 'false')
        _escrever(self.selo, 'Gravando' if gravando else 'Gravada' if tem else 'Falta gravar')
        _marcar(self.selo, 'tom', 'feito' if tem and not gravando else '')
        _escrever(self.contagem, f'{len(gravadas)} de {total} frases gravadas')
        self.trilha.mostrar(total, gravadas, self._atual)
        self.em_uso.setVisible(ativo)
        for controle in (self.onda, self.relogio):
            controle.setVisible(gravando)
        self.onda.definir_viva(gravando)
        if avisando:
            _escrever(self.aviso_texto, self._aviso[0])
            _marcar(self.aviso, 'tom', self._aviso[1])
        if pagina == RESULTADO:
            self._mostrar_resultado(resultado)
        titulo, apoio = self._falas(pagina, tem, completo, aplicado)
        _escrever(self.titulo, titulo)
        _escrever(self.apoio, apoio)

        # Esconder um botão empurra o foco para o vizinho, que pode ser Apagar. Sem destino claro, ele
        # fica no próprio diálogo, onde nenhuma tecla aciona nada além de Esc.
        if not (foco.isVisibleTo(self) and foco.isEnabled()):
            foco = self
        foco.setFocus()

    def _mostrar_resultado(self, resultado):
        recomendado = 'depois' if resultado['melhor'] else 'antes'
        for chave, _, escrever in MEDIDAS:
            for lado in ('antes', 'depois'):
                valor = self.valores[chave, lado]
                _escrever(valor, escrever(resultado[lado]))
                _marcar(valor, 'destaque', 'true' if lado == recomendado else 'false')

    def _falas(self, pagina, tem, completo, aplicado):
        """Título e apoio do estado atual."""
        if self._captura is not None:
            return 'Ouvindo', 'Leia até o fim e clique em Concluir. Esc descarta só esta tentativa.'
        if pagina == AVALIANDO:
            if self._parar.is_set():
                return 'Cancelando a avaliação', 'O modelo está terminando o trecho atual. ' + (
                    'A janela fecha em seguida.'
                    if self._fechar_no_fim
                    else 'Suas gravações continuam salvas.'
                )
            return (
                'Comparando antes e depois',
                'O modelo local está transcrevendo suas frases. Deixe esta janela aberta.',
            )
        resultado = self.sessao.resultado
        if pagina == RESULTADO:
            titulo = (
                'Ajuste padrão em uso'
                if aplicado and not self.sessao.ativo
                else 'Calibração em uso'
                if aplicado
                else 'A calibração melhorou o ditado'
                if resultado['melhor']
                else 'Melhor manter o ditado como está'
            )
            return titulo, self._nota or resultado['motivo']
        if not tem:
            titulo = 'Pronto para gravar'
            # Só na chegada. Com um recado na frente, o texto passaria de duas linhas e empurraria a frase.
            if self._atual == 0 and not self.sessao.gravadas and not self._nota:
                apoio = (
                    'Clique em Gravar e leia no seu ritmo. Leva cerca de 5 minutos. Você pode continuar depois.\n'
                    'Os atalhos de ditado ficam em pausa até você fechar esta janela.'
                )
            elif self.sessao.frases[self._atual].grupo == 'Fala baixa':
                apoio = 'Leia um pouco mais baixo, mantendo a distância habitual do microfone.'
            else:
                apoio = 'Leia como você fala no dia a dia. Se errar uma palavra, grave de novo.'
        elif not completo:
            titulo = 'Frase gravada'
            apoio = 'Ouça para conferir ou siga para a próxima. Se errou uma palavra, grave de novo.'
        elif resultado:
            titulo = 'Tudo gravado'
            apoio = 'O resultado está pronto. Se gravar uma frase de novo, será preciso avaliar outra vez.'
        else:
            titulo = 'Tudo gravado'
            apoio = 'Agora é só avaliar. Se quiser, ouça ou grave de novo qualquer frase.'
        return titulo, f'{self._nota} {apoio}'.strip()

    def _seguinte(self):
        """A frase seguinte ou, no fim da lista, a primeira que ainda falta."""
        if self._atual + 1 < len(self.sessao.frases):
            return self._atual + 1
        gravadas = self.sessao.gravadas
        return next((i for i in range(self._atual) if i not in gravadas), None)

    def _guardada(self):
        return ' A gravação anterior continua salva.' if self._atual in self.sessao.gravadas else ''

    def _avisar(self, texto, tom='erro', confirmar=False):
        self._aviso = (texto, tom, confirmar)

    def _tentar(self, acao, falha, resto=''):
        """Executa uma ação da sessão. Se ela falhar, o motivo vira aviso, sem texto técnico do sistema."""
        try:
            acao()
            return True
        except Exception as erro:
            self._avisar(_recado(erro, falha) + resto)
            return False

    def _calar(self):
        if self._som.isActive():
            self._som.stop()
            calar()

    def _limpar(self):
        """Toda ação começa sem som tocando e sem o recado da anterior."""
        self._calar()
        self._aviso, self._nota = None, ''

    def _soltar(self):
        """Libera microfone e som. Vale para descartar, estourar o tempo e fechar."""
        self._pulso.stop()
        captura, self._captura = self._captura, None
        if captura is not None:
            captura.abort()
        self._calar()

    # Gravar, ouvir e andar pelas frases.

    def _gravar(self):
        if self._captura is not None:
            self._concluir()
            return
        self._limpar()  # cala o alto-falante antes de abrir o microfone
        captura = self._nova_captura()
        try:
            captura.start(self.sessao.microfone, LIMITE)
        except Exception:
            captura.abort()
            self._avisar(
                'Não foi possível abrir o microfone. Confira se ele está conectado e liberado no Windows '
                'ou escolha outro em Configurações.'
            )
        else:
            self._captura = captura
            self._duracao = 0.0
            self._ultima_amostra = time.monotonic()
            self.onda.zerar()
            self.relogio.setText('0:00')
            self.rolagem.verticalScrollBar().setValue(0)
            self._pulso.start()
        self._refletir(self.gravar)

    def _pulsar(self):
        if self._captura is None:
            return
        segundos = self._captura.seconds
        # O silêncio também traz amostras. Se o relógio parar, o dispositivo pode ter caído.
        agora = time.monotonic()
        if segundos > self._duracao:
            self._ultima_amostra, self._duracao = agora, segundos
        elif agora - self._ultima_amostra >= 3:
            self._soltar()
            self._avisar(
                'O microfone parou de enviar áudio. Confira a conexão e grave novamente.' + self._guardada()
            )
            self._refletir(self.gravar)
            return
        if segundos >= LIMITE:
            self._soltar()
            self._avisar(
                f'A gravação chegou a {LIMITE} segundos e foi descartada. Leia só a frase e clique em '
                'Concluir.' + self._guardada()
            )
            self._refletir(self.gravar)
            return
        self.onda.amostrar(self._captura.level)
        _escrever(self.relogio, f'{int(segundos) // 60}:{int(segundos) % 60:02d}')
        resta = LIMITE - segundos
        if resta <= 15:
            _escrever(self.apoio, f'O limite chega em {math.ceil(resta)} s. Clique em Concluir ao terminar.')

    def _concluir(self):
        captura, self._captura = self._captura, None
        self._pulso.stop()
        try:
            audio = captura.stop()
            inteiro = getattr(captura, 'overflow', False) is not True
        except Exception:
            captura.abort()
            inteiro = False
        if inteiro:
            self._tentar(
                lambda: self.sessao.salvar(self._atual, audio),
                'Não foi possível guardar esta gravação. Confira o espaço em disco e tente de novo.',
                self._guardada(),
            )
        else:
            self._avisar('O microfone perdeu parte do áudio. Grave esta frase de novo.' + self._guardada())
        completo = len(self.sessao.gravadas) == len(self.sessao.frases)
        self._refletir(self.gravar if self._aviso else self.avaliar if completo else self.proxima)

    def _descartar(self):
        self._soltar()
        self._nota = 'Tentativa descartada.' + self._guardada()
        self._refletir(self.gravar)

    def _ouvir(self):
        tocando = self._som.isActive()
        self._limpar()
        if not tocando:
            try:
                self._som.start(int(tocar(self.sessao.caminho(self._atual)) * 1000) + 300)
            except Exception:
                self._avisar('Não foi possível tocar esta gravação. Confira a saída de som do Windows.')
        self._refletir()

    def _anterior(self):
        self._ir(self._atual - 1, self.anterior)

    def _proxima(self):
        seguinte = self._seguinte()
        self._ir(seguinte, self.proxima if seguinte in self.sessao.gravadas else self.gravar)

    def _ir(self, i, foco):
        self._limpar()
        self._atual = i
        self.rolagem.verticalScrollBar().setValue(0)
        self._refletir(foco)

    # Avaliar, decidir e apagar.

    def _avaliar(self):
        self._limpar()
        self._no_resultado = True
        if not self.sessao.resultado:
            self._parar = parar = threading.Event()
            self.barra.setRange(0, 1)
            self.barra.setValue(0)
            self.etapa.setText('Preparando as frases')

            def trabalhar():
                erro = None
                try:
                    self.sessao.avaliar(parar, self._andou.emit)
                except BaseException as falha:  # sem o sinal de fim a janela nunca mais fecharia
                    erro = falha
                self._acabou.emit(erro)

            self._trabalho = threading.Thread(target=trabalhar, daemon=True)
            self._trabalho.start()
        self._refletir(self)

    def _progredir(self, feitas, total):
        self.barra.setRange(0, max(1, total))
        self.barra.setValue(feitas)
        self.etapa.setText(f'{feitas} de {total} comparações feitas')

    def _terminar(self, erro):
        self._trabalho.join()
        self._trabalho = None
        if self._fechar_no_fim:
            self.reject()
            return
        if isinstance(erro, InterruptedError):
            self._nota = 'Avaliação cancelada. Suas gravações continuam salvas.'
        elif erro is not None:
            self._avisar(_recado(erro, 'A avaliação parou antes do fim. Suas gravações continuam salvas.'))
        self._refletir(self)

    def _cancelar_avaliacao(self):
        self._parar.set()
        self._refletir(self)

    def _rever(self):
        self._limpar()
        self._no_resultado = False
        self._refletir(self)

    def _aplicar(self):
        self._limpar()
        if self._tentar(self.sessao.aplicar, 'Não foi possível aplicar a calibração. Tente de novo.'):
            # A sugestão pode ser o próprio ajuste padrão, e aí não há o que desfazer.
            self._nota = (
                'Calibração aplicada. Você pode desfazer quando quiser.'
                if self.sessao.ativo
                else 'O ditado voltou ao ajuste padrão.'
            )
        self._refletir(self)

    def _desfazer(self):
        self._limpar()
        if self._tentar(self.sessao.desfazer, 'Não foi possível desfazer a calibração. Tente de novo.'):
            self._nota = 'Calibração desfeita. O ditado voltou ao ajuste padrão.'
        self._refletir(self)

    def _pedir_apagar(self):
        self._limpar()
        self._avisar(
            'Apagar todas as gravações e o resultado?'
            + (' A calibração em uso continua valendo.' if self.sessao.ativo else ''),
            'atencao',
            True,
        )
        self._refletir(self.manter)

    def _apagar(self):
        self._limpar()
        if self._tentar(self.sessao.apagar, 'Não foi possível apagar todas as gravações. Tente de novo.'):
            self._atual = self.sessao.indice
            self._nota = 'Gravações apagadas.'
        self._refletir(self)

    def _dispensar(self):
        self._limpar()
        self._refletir(self)

    # Fechar e teclado.

    def done(self, codigo):
        """Todo fechamento passa por aqui: Fechar, X, Esc e Alt + F4."""
        if self._trabalho is not None:
            self._fechar_no_fim = True
            self._cancelar_avaliacao()
            return
        self._soltar()
        super().done(codigo)

    def keyPressEvent(self, evento):
        """Esc desfaz só a etapa atual. Segurar a tecla não atravessa as etapas até fechar."""
        if evento.key() != Qt.Key.Key_Escape:
            super().keyPressEvent(evento)
        elif evento.isAutoRepeat():
            evento.accept()
        elif self._captura is not None:
            self._descartar()
        elif self._trabalho is not None:
            self._cancelar_avaliacao()
        elif self._aviso is not None:
            self._dispensar()
        else:
            super().keyPressEvent(evento)
