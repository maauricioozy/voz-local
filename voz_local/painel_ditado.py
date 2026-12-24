"""Painel de ditado: um editor só, sempre à vista, com ações que acompanham o estado.

A janela continua dona do motor. O painel lê o estado dela e chama seus métodos públicos,
sem decidir quando gravar, colar ou descartar. Falha de desenho não interrompe um ditado.
"""

from __future__ import annotations

from collections import deque
import math
import re
import time
import traceback

from PySide6.QtCore import QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QTextCharFormat, QTextCursor, QTextLayout
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from . import correcao, theme
from .core import parse_hotkey
from .overlay import rms_level

TECLAS = {
    'ctrl': 'Ctrl',
    'control': 'Ctrl',
    'alt': 'Alt',
    'shift': 'Shift',
    'win': 'Win',
    'space': 'Espaço',
    'esc': 'Esc',
    'escape': 'Esc',
}
# Começo do texto de status que vira aviso fixo, e o que falhou em cada caso.
FALHAS = {'Falha local:': 'audio', 'Aquecimento falhou:': 'motor'}
COPIAR = 'Copiar texto'


# Textos de uso, sempre a partir da configuração em vigor.


def nome_atalho(atalho: str) -> str:
    """'ctrl+alt' vira 'Ctrl + Alt', como está impresso no teclado."""
    partes = [p.strip().lower() for p in (atalho or '').split('+') if p.strip()]
    return ' + '.join(TECLAS.get(p, p.upper() if len(p) <= 3 else p.capitalize()) for p in partes)


def gesto(settings) -> str:
    """O que fazer com a tecla do ditado em outro app, conforme o modo salvo."""
    if settings.recording_mode == 'toggle':
        return 'Em outro app, toque para começar e de novo para concluir. Esc cancela.'
    return 'Em outro app, segure para falar e solte para concluir. Esc cancela.'


def modo_texto(settings) -> tuple[str, str, bool]:
    """Como o texto chega ao outro app: rótulo, explicação e se a escrita ao vivo está valendo."""
    if not settings.auto_insert:
        return (
            'Fica aqui',
            'A colagem automática está desligada. O texto aparece neste editor para você copiar.',
            False,
        )
    if settings.live_field:
        mods, tecla = parse_hotkey(settings.hotkey)
        if settings.recording_mode == 'hold' and mods and tecla:
            # Modificador preso transformaria as letras em atalho no outro app.
            return (
                'Só no fim',
                'Com este atalho segurado, o texto entra ao concluir. '
                'Para escrever ao vivo, use F8 ou Ctrl + Alt.',
                False,
            )
        return ('Ao vivo ligado', 'Nos campos sem acesso ao cursor, o texto entra só ao concluir.', True)
    return (
        'Só no fim',
        'O texto entra de uma vez ao concluir. Se o campo não aceitar, ele fica aqui para copiar.',
        False,
    )


def atalhos(settings) -> str:
    """Atalhos ligados agora, um por linha."""
    toque = 'toque para começar e toque de novo para concluir.'
    segure = 'segure enquanto fala e solte para concluir.'
    linhas = [
        f'{nome_atalho(settings.hotkey)}: ' + (toque if settings.recording_mode == 'toggle' else segure)
    ]
    if settings.handsfree_ctrl_win:
        linhas.append('Ctrl + Win: ' + toque)
    if settings.mouse_buttons:
        linhas.append('Mouse 4: ' + segure + ' Mouse 5: ' + toque)
    if settings.paste_last_hotkey:
        linhas.append(f'{nome_atalho(settings.paste_last_hotkey)}: cola o último texto no campo em foco.')
    if settings.fix_text_enabled and not correcao.disponivel():
        linhas.append('Ctrl + Shift + Win: corrige o texto do campo em foco.')
    linhas.append('Esc: cancela a gravação.')
    return '\n'.join(linhas)


# Peças.


def _utf16(texto: str) -> int:
    """Tamanho nas unidades do Qt, em que um emoji ocupa duas."""
    return len(texto.encode('utf-16-le', 'surrogatepass')) // 2


def _rotulo(nome: str, texto: str = '') -> QLabel:
    rotulo = QLabel(texto)
    rotulo.setObjectName(nome)
    rotulo.setWordWrap(True)
    rotulo.setTextFormat(Qt.TextFormat.PlainText)
    return rotulo


def _escrever(controle, texto: str) -> None:
    if controle.text() != texto:
        controle.setText(texto)


def _marcar(controle, nome: str, valor: str) -> None:
    """Troca uma propriedade lida pelo tema e reaplica o estilo só quando ela muda."""
    if controle.property(nome) != valor:
        controle.setProperty(nome, valor)
        controle.style().unpolish(controle)
        controle.style().polish(controle)


class RotuloVivo(QLabel):
    """QLabel que avisa quando recebe texto, para o painel acompanhar a janela sem tocar no motor."""

    mudou = Signal(str)

    def __init__(self, texto='', parent=None):
        super().__init__(texto, parent)
        # Mensagem de erro pode trazer sinais de menor e maior, que não são marcação.
        self.setTextFormat(Qt.TextFormat.PlainText)

    def minimumSizeHint(self):
        # Um caminho longo, sem espaços, não pode alargar a janela inteira.
        dica = super().minimumSizeHint()
        return QSize(min(dica.width(), 240), dica.height())

    def setText(self, texto):
        super().setText(texto)
        self.mudou.emit(texto)


class OndaVoz(QWidget):
    """Nível real do microfone, do mais antigo ao mais recente. Em silêncio, vira uma linha de pontos."""

    BARRAS = 40
    PASSO = 6
    GROSSURA = 3.0

    def __init__(self, parent=None):
        super().__init__(parent)
        self.niveis = deque([0.0] * self.BARRAS, maxlen=self.BARRAS)
        self.viva = False
        self.setFixedSize(self.BARRAS * self.PASSO, 40)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAccessibleName('Nível do microfone')

    def amostrar(self, rms) -> None:
        self.niveis.append(rms_level(float(rms)))
        self.update()

    def zerar(self) -> None:
        self.niveis.extend([0.0] * self.BARRAS)
        self.update()

    def definir_viva(self, viva: bool) -> None:
        if self.viva != viva:
            self.viva = viva
            self.update()

    def paintEvent(self, _evento):
        pintor = QPainter(self)
        pintor.setRenderHint(QPainter.RenderHint.Antialiasing)
        pintor.setPen(Qt.PenStyle.NoPen)
        cor = QColor(theme.ACCENT)
        meio, teto = self.height() / 2, self.height() - 2.0
        for i, nivel in enumerate(self.niveis):
            # O passado clareia. Parada, a onda inteira fica clara.
            cor.setAlphaF((0.35 + 0.65 * (i + 1) / self.BARRAS) if self.viva else 0.28)
            pintor.setBrush(cor)
            altura = max(self.GROSSURA, teto * nivel)
            x = i * self.PASSO + (self.PASSO - self.GROSSURA) / 2
            pintor.drawRoundedRect(
                QRectF(x, meio - altura / 2, self.GROSSURA, altura), self.GROSSURA / 2, self.GROSSURA / 2
            )
        pintor.end()


class EditorDitado(QPlainTextEdit):
    """Editor único do ditado, com a prévia da fala desenhada depois do rascunho.

    A prévia usa a área de composição do layout, a mesma camada dos métodos de entrada. Ela não
    entra no documento, então rascunho, seleção, desfazer e ``textChanged`` ficam como estavam.
    ``QInputMethodEvent`` não serve aqui porque apagaria o trecho selecionado do rascunho.
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.anterior = ''
        self._dica = ''
        self._previa = False
        self._rolagem = 0
        self.setObjectName('editor')
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setTabChangesFocus(True)
        self.setMinimumHeight(110)
        self.setAccessibleName('Texto do ditado')

    def sizeHint(self):
        return QSize(420, 132)

    def definir_dica(self, texto: str) -> None:
        self._dica = texto
        if not self._previa and self.placeholderText() != texto:
            self.setPlaceholderText(texto)

    @staticmethod
    def _faixa(inicio, tamanho, cor, traco):
        formato = QTextCharFormat()
        formato.setForeground(QColor(cor))
        formato.setUnderlineStyle(traco)
        formato.setUnderlineColor(QColor(theme.ACCENT))
        faixa = QTextLayout.FormatRange()
        faixa.start, faixa.length, faixa.format = inicio, tamanho, formato
        return faixa

    def mostrar_previa(self, estavel: str, provisorio: str = '') -> None:
        """Mostra a hipótese sublinhada no fim do editor. Com os dois textos vazios, limpa."""
        estavel, provisorio = (estavel or '').strip(), (provisorio or '').strip()
        if not estavel and not provisorio:
            self.limpar_previa()
            return
        documento, barra = self.document(), self.verticalScrollBar()
        if not self._previa:
            self._rolagem = barra.value()
            self.setPlaceholderText('')
            self._previa = True
        bloco = documento.lastBlock()
        inicio = bloco.length() - 1
        # Com rascunho na última linha, a prévia começa na linha de baixo.
        abre = '\u2028' if bloco.text().strip() else ''
        firme = estavel + (' ' if estavel and provisorio else '')
        traco = QTextCharFormat.UnderlineStyle
        faixas, onde = [], inicio + len(abre)
        if firme:
            faixas.append(self._faixa(onde, _utf16(firme), theme.T1, traco.SingleUnderline))
        if provisorio:
            faixas.append(
                self._faixa(onde + _utf16(firme), _utf16(provisorio), theme.T3, traco.DashUnderline)
            )
        camada = bloco.layout()
        camada.setPreeditArea(inicio, abre + firme + provisorio)
        camada.setFormats(faixas)
        documento.markContentsDirty(bloco.position(), bloco.length())
        # Refaz o layout agora, para a barra já conhecer a altura nova ao rolar até o fim.
        self.blockBoundingRect(bloco)
        barra.setValue(barra.maximum())

    def limpar_previa(self) -> None:
        if not self._previa:
            return
        self._previa = False
        documento = self.document()
        bloco = documento.firstBlock()
        while bloco.isValid():
            camada = bloco.layout()
            if camada.preeditAreaText():
                camada.setPreeditArea(-1, '')
                camada.setFormats([])
                documento.markContentsDirty(bloco.position(), bloco.length())
                self.blockBoundingRect(bloco)
            bloco = bloco.next()
        self.setPlaceholderText(self._dica)
        self.verticalScrollBar().setValue(self._rolagem)
        self.viewport().update()

    def texto_da_previa(self) -> str:
        bloco = self.document().lastBlock()  # o layout só vale enquanto o bloco existir no Python
        return bloco.layout().preeditAreaText().replace('\u2028', '')

    def setPlainText(self, texto):
        """Troca o texto e guarda o que havia. Um Ctrl + Z ou ``voltar_anterior`` traz de volta."""
        self.limpar_previa()
        atual = self.toPlainText()
        if not atual.strip():
            super().setPlainText(texto)
            # O final chega com o editor travado, e a correção seguinte precisa ter desfazer.
            self.setUndoRedoEnabled(True)
            return
        if atual != texto:
            self.anterior = atual
        # Um passo só de desfazer: ditados antigos não se acumulam na memória do editor.
        self.document().clearUndoRedoStacks()
        cursor = QTextCursor(self.document())
        cursor.select(QTextCursor.SelectionType.Document)
        cursor.insertText(texto)
        self.moveCursor(QTextCursor.MoveOperation.Start)

    def pode_voltar(self) -> bool:
        return bool(self.anterior) and self.anterior != self.toPlainText()

    def voltar_anterior(self) -> None:
        """Alterna entre o texto atual e o que o último ditado substituiu."""
        if self.anterior:
            self.setPlainText(self.anterior)

    def clear(self):
        """Descarte de verdade: some o texto, a prévia, o anterior e o desfazer."""
        self.limpar_previa()
        self.anterior = ''
        super().clear()


class PainelDitado(QScrollArea):
    """Página do ditado. Expõe os controles com os nomes que a janela e os testes já usam.

    É uma área de rolagem para que uma janela baixa role em vez de cortar conteúdo.
    """

    def __init__(self, janela):
        super().__init__()
        self.janela = janela
        self._origem = ''  # o que abriu o aviso: audio, motor, vazio, campo, config ou modelo
        self._entrega = None  # última entrega já lida, para não reabrir um aviso dispensado
        self._motor_falhou = False
        self._gravou = False
        self._foco_de_passagem = False
        self._alvo = None
        corpo = QWidget()
        lay = QVBoxLayout(corpo)
        lay.setContentsMargins(0, 14, 0, 6)
        lay.setSpacing(12)
        lay.addWidget(self._montar_palco())
        lay.addWidget(self._montar_aviso())
        lay.addWidget(self._montar_folha(), 1)
        lay.addWidget(self._montar_sugestao())
        lay.addWidget(self._montar_acoes())
        lay.addWidget(self._montar_uso())
        self.setWidget(corpo)
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._pulso = QTimer(self)
        self._pulso.timeout.connect(self._pulsar)
        self._copiado = QTimer(self)
        self._copiado.setSingleShot(True)
        self._copiado.setInterval(1600)
        self._copiado.timeout.connect(lambda: self.copy_button.setText(COPIAR))
        self._rolar = QTimer(self)
        self._rolar.setSingleShot(True)
        self._rolar.timeout.connect(self._rolar_ate_alvo)
        self.text_box.textChanged.connect(self.atualizar)
        self.raw_box.textChanged.connect(self.atualizar)
        janela.status.mudou.connect(self._status_mudou)
        janela.subtitle.mudou.connect(lambda _texto: self.atualizar())

    def minimumSizeHint(self):
        # Sem barra horizontal, a largura do conteúdo precisa virar a largura mínima da janela.
        corpo = self.widget()
        largura = corpo.minimumSizeHint().width() if corpo is not None else 0
        return QSize(largura + self.verticalScrollBar().sizeHint().width(), 160)

    # Montagem, de cima para baixo.

    @staticmethod
    def _botao(texto, acao, grande=False, principal=False):
        botao = QPushButton(texto)
        if grande:
            botao.setProperty('grande', 'true')
        if principal:
            theme.primary(botao)
        botao.clicked.connect(acao)
        return botao

    def _montar_palco(self):
        palco = QWidget()
        linha = QHBoxLayout(palco)
        linha.setContentsMargins(0, 0, 0, 0)
        linha.setSpacing(18)
        textos = QVBoxLayout()
        textos.setSpacing(2)
        linha.addLayout(textos, 1)
        self.titulo = _rotulo('palcoTitulo')
        textos.addWidget(self.titulo)
        self.apoio = _rotulo('palcoApoio')
        textos.addWidget(self.apoio)
        self.onda = OndaVoz()
        linha.addWidget(self.onda, 0, Qt.AlignmentFlag.AlignVCenter)
        self.relogio = QLabel('0:00')
        self.relogio.setObjectName('relogio')
        self.relogio.setMinimumWidth(66)
        self.relogio.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.relogio.setAccessibleName('Tempo de gravação')
        linha.addWidget(self.relogio)
        return palco

    def _montar_aviso(self):
        self.aviso = QFrame()
        self.aviso.setObjectName('aviso')
        linha = QHBoxLayout(self.aviso)
        linha.setContentsMargins(16, 8, 10, 8)
        linha.setSpacing(8)
        self.aviso_texto = _rotulo('avisoTexto')
        self.aviso_texto.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        linha.addWidget(self.aviso_texto, 1)
        self.retry = self._botao('Tentar novamente', self.janela.retry_audio)
        self.recarregar = self._botao('Carregar de novo', self._recarregar)
        self.entendi = self._botao('Entendi', self._dispensar)
        for botao in (self.retry, self.recarregar, self.entendi):
            linha.addWidget(botao)
        self.aviso.hide()
        return self.aviso

    def _montar_folha(self):
        folha = QFrame()
        folha.setObjectName('folha')
        lay = QVBoxLayout(folha)
        lay.setContentsMargins(20, 16, 16, 10)
        lay.setSpacing(8)
        self.text_box = EditorDitado()
        lay.addWidget(self.text_box, 1)
        self.original = QWidget()
        bloco = QVBoxLayout(self.original)
        bloco.setContentsMargins(0, 0, 0, 0)
        bloco.setSpacing(4)
        bloco.addWidget(_rotulo('hint', 'Transcrição original, antes dos ajustes'))
        self.raw_box = QPlainTextEdit()
        self.raw_box.setObjectName('original')
        self.raw_box.setReadOnly(True)
        self.raw_box.setMaximumHeight(96)
        self.raw_box.setAccessibleName('Transcrição original')
        bloco.addWidget(self.raw_box)
        self.original.hide()
        lay.addWidget(self.original)
        rodape = QHBoxLayout()
        rodape.setSpacing(12)
        lay.addLayout(rodape)
        self.legenda = _rotulo('hint', 'O trecho com linha tracejada ainda pode mudar.')
        self.legenda.hide()
        rodape.addWidget(self.legenda, 1)
        self.detail = _rotulo('hint')
        rodape.addWidget(self.detail, 1)
        self.contagem = QLabel('')
        self.contagem.setObjectName('hint')
        rodape.addWidget(self.contagem)
        self.ver_original = QToolButton()
        self.ver_original.setObjectName('discreto')
        self.ver_original.setCheckable(True)
        self.ver_original.setText('Ver original')
        self.ver_original.toggled.connect(self._alternar_original)
        self.ver_original.hide()
        rodape.addWidget(self.ver_original)
        return folha

    def _montar_sugestao(self):
        # Sugestão vinda da correção do texto final. Só entra no dicionário com um clique aqui.
        self.suggest_bar = QWidget()
        self.suggest_bar.setObjectName('suggest')
        self.suggest_bar.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        linha = QHBoxLayout(self.suggest_bar)
        linha.setContentsMargins(8, 4, 8, 4)
        linha.setSpacing(8)
        self.suggest_label = QLabel('')
        self.suggest_label.setWordWrap(True)
        linha.addWidget(self.suggest_label, 1)
        linha.addWidget(self._botao('Adicionar', self.janela.accept_suggestion))
        linha.addWidget(self._botao('Agora não', self.janela.skip_suggestion))
        self.suggest_bar.hide()
        return self.suggest_bar

    def _montar_acoes(self):
        janela = self.janela
        acoes = QWidget()
        linha = QHBoxLayout(acoes)
        linha.setContentsMargins(0, 0, 0, 0)
        linha.setSpacing(10)
        self.stop_button = self._botao('Concluir', janela.stop, True, True)
        self.copy_button = self._botao(COPIAR, janela.copy, True, True)
        self.copy_button.setMinimumWidth(self.copy_button.sizeHint().width())
        self.start_button = self._botao('Gravar para revisar', janela.preview_start, True, True)
        self.start_button.setToolTip('Grava aqui e mostra o texto neste editor. Nada é colado em outro app.')
        self.cancel_button = self._botao('Cancelar', janela.cancel, True)
        for botao in (self.stop_button, self.copy_button, self.start_button, self.cancel_button):
            linha.addWidget(botao)
        linha.addStretch()
        self.mais = QToolButton()
        self.mais.setObjectName('mais')
        self.mais.setText('Mais opções  ▾')
        self.mais.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.menu = QMenu(self.mais)
        self.mais.setMenu(self.menu)
        self.menu.aboutToShow.connect(self._preparar_menu)
        linha.addWidget(self.mais)
        self.acao_wav = self._acao('Transcrever arquivo WAV…', janela.open_wav)
        self.acao_repetir = self._acao('Transcrever o último áudio de novo', janela.retry_audio)
        self.acao_voltar = self._acao('Voltar ao texto anterior', self._voltar_texto)
        self.acao_termos = self._acao('Sugerir termos das minhas correções', self._sugerir_termos)
        self.acao_motor = self._acao('Carregar o modelo de novo', self._recarregar)
        self.menu.addSeparator()
        self._acao('Ver ditados recentes', janela.show_history)
        self.acao_atalhos = self.menu.addAction('Mostrar todos os atalhos')
        self.acao_atalhos.setCheckable(True)
        self.acao_atalhos.toggled.connect(self._mostrar_atalhos)
        self._acao('Configurações do ditado', self.abrir_config)
        self.menu.addSeparator()
        self.acao_descartar = self._acao('Descartar texto e áudio da sessão', self._descartar)
        return acoes

    def _acao(self, texto, acao):
        item = self.menu.addAction(texto)
        item.triggered.connect(acao)
        return item

    def _montar_uso(self):
        self.uso = QFrame()
        self.uso.setObjectName('uso')
        lay = QVBoxLayout(self.uso)
        lay.setContentsMargins(14, 10, 14, 10)
        lay.setSpacing(8)
        linha = QHBoxLayout()
        linha.setSpacing(14)
        lay.addLayout(linha)
        self.tecla = QLabel('')
        self.tecla.setObjectName('tecla')
        linha.addWidget(self.tecla)
        textos = QVBoxLayout()
        textos.setSpacing(1)
        linha.addLayout(textos, 1)
        self.frase = _rotulo('usoFrase')
        textos.addWidget(self.frase)
        self.explicacao = _rotulo('hint')
        textos.addWidget(self.explicacao)
        self.modo = QToolButton()
        self.modo.setObjectName('modo')
        self.modo.setToolTip('Abrir a opção em Configurações')
        self.modo.clicked.connect(self.abrir_config)
        linha.addWidget(self.modo)
        self.lista_atalhos = _rotulo('hint')
        self.lista_atalhos.hide()
        lay.addWidget(self.lista_atalhos)
        return self.uso

    # Estado.

    def atualizar(self):
        """Reflete o estado da janela. Um erro aqui vai para o log e não interrompe o ditado."""
        try:
            self._refletir()
        except Exception:
            traceback.print_exc()

    def _refletir(self):
        janela = self.janela
        gravando, parado = janela.state == 'recording', janela.state == 'idle'
        revisando = not parado and janela.review_only
        texto = self.text_box.toPlainText().strip()
        if parado:
            self.text_box.limpar_previa()
            self._ler_entrega()
        else:
            self._origem = ''
        if self.text_box.isReadOnly() != revisando:
            self.text_box.setReadOnly(revisando)
        self._mostrar_acoes(gravando, parado, bool(texto))
        self._mostrar_aviso()
        self._mostrar_folha(gravando, parado, texto)
        self._mostrar_som(gravando, parado)
        self._mostrar_uso()
        self._mostrar_textos()

    def _mostrar_acoes(self, gravando, parado, tem_texto):
        visiveis = (
            (self.stop_button, gravando),
            (self.copy_button, parado and tem_texto),
            (self.start_button, parado),
            (self.cancel_button, not parado),
            (self.mais, parado),
        )
        foco = self.focusWidget()
        sumindo = any(foco is botao and not visivel for botao, visivel in visiveis)
        passagem = parado and self._foco_de_passagem and foco is self.text_box
        if parado:
            self._foco_de_passagem = False
        _marcar(self.start_button, 'primary', 'false' if tem_texto else 'true')
        for botao, visivel in visiveis:
            if visivel:
                botao.setVisible(True)
        # Com outra aba aberta, mexer no foco tiraria o cursor de onde a pessoa está ditando.
        if (sumindo or passagem) and (self.isVisible() or not self.window().isVisible()):
            # O teclado segue a ação seguinte e nunca cai em Cancelar por acaso.
            destino = (
                self.stop_button
                if gravando
                else self.text_box
                if not parado
                else self.copy_button
                if tem_texto
                else self.start_button
            )
            if not destino.isEnabled():
                destino = self.text_box
            self._foco_de_passagem = not parado and destino is self.text_box
            destino.setFocus()
        for botao, visivel in visiveis:
            if not visivel:
                botao.setVisible(False)

    def _mostrar_aviso(self):
        self.retry.setVisible(self._origem in ('audio', 'vazio') and self.retry.isEnabled())
        self.recarregar.setVisible(self._origem == 'motor')
        self.aviso.setVisible(bool(self._origem))

    def _mostrar_folha(self, gravando, parado, texto):
        janela = self.janela
        tem_original = parado and bool(self.raw_box.toPlainText().strip())
        self.ver_original.setVisible(tem_original)
        self.original.setVisible(tem_original and self.ver_original.isChecked())
        self.legenda.setVisible(gravando and janela.review_only)
        self.detail.setVisible(parado and bool(texto) and bool(self.detail.text()))
        palavras = len(texto.split()) if parado else 0
        _escrever(
            self.contagem, '' if not palavras else '1 palavra' if palavras == 1 else f'{palavras} palavras'
        )

    def _mostrar_som(self, gravando, parado):
        if gravando and not self._pulso.isActive():
            self._gravou = True
            self.onda.zerar()
            self.onda.definir_viva(True)
            self.relogio.setText('0:00')
            reduzido = getattr(getattr(self.janela, 'overlay', None), 'reduce_motion', False)
            self._pulso.start(200 if reduzido else 40)
        elif not gravando:
            self._pulso.stop()
            self.onda.definir_viva(False)
            if parado:
                self._gravou = False
        # Arquivo WAV e nova tentativa não têm gravação em curso, então não mostram onda antiga.
        self.onda.setVisible(self._gravou)
        self.relogio.setVisible(self._gravou)

    def _decorrido(self) -> float:
        inicio = getattr(self.janela, 'record_started', None)
        return 0.0 if inicio is None else max(0.0, time.perf_counter() - inicio)

    def _pulsar(self):
        janela = self.janela
        if janela.state != 'recording':
            self._pulso.stop()
            return
        self.onda.amostrar(janela.capture.level)
        segundos = int(self._decorrido())
        texto = f'{segundos // 60}:{segundos % 60:02d}'
        if self.relogio.text() != texto:
            self.relogio.setText(texto)
            self._mostrar_textos()

    def _mostrar_uso(self):
        settings = self.janela.settings
        rotulo, explicacao, vivo = modo_texto(settings)
        _escrever(self.tecla, nome_atalho(settings.hotkey))
        _escrever(self.frase, gesto(settings))
        _escrever(self.explicacao, explicacao)
        _escrever(self.modo, rotulo)
        _marcar(self.modo, 'vivo', 'true' if vivo else 'false')
        _escrever(self.lista_atalhos, atalhos(settings))

    def _mostrar_textos(self):
        titulo, apoio, dica = self._falas(bool(self.text_box.toPlainText().strip()))
        _escrever(self.titulo, titulo)
        _escrever(self.apoio, apoio)
        self.text_box.definir_dica(dica)

    def _falas(self, tem_texto):
        """Título, apoio e dica do editor para o estado atual."""
        janela = self.janela
        settings = janela.settings
        if janela.state == 'recording':
            if janela.review_only:
                titulo, dica = 'Ouvindo', 'Fale no seu ritmo.'
                apoio = (
                    'Para recuperar o rascunho depois de concluir, use Ctrl + Z.'
                    if tem_texto
                    else 'Ao concluir, o texto fica aqui para você revisar.'
                )
            else:
                titulo, dica = 'Ouvindo para outro app', 'O texto também aparece aqui ao concluir.'
                if not settings.auto_insert:
                    apoio = 'A colagem automática está desligada. O texto fica aqui.'
                elif janela.gate.tainted:
                    apoio = (
                        'O campo mudou.' if janela.block_reason else 'Nenhum campo confirmado até agora.'
                    ) + ' Ao concluir, o texto fica aqui para copiar.'
                elif getattr(janela, 'live_typed', ''):
                    apoio = 'Escrevendo no campo enquanto você fala. O fim ainda pode mudar.'
                elif getattr(janela, 'composition', None) is not None:
                    apoio = 'Campo confirmado. Pode falar.'
                else:
                    apoio = 'Campo confirmado. O texto entra ao concluir.'
            resta = settings.max_seconds - self._decorrido()
            if resta <= 30:
                apoio = f'A gravação termina sozinha em {max(1, math.ceil(resta))} s.'
            return titulo, apoio, dica
        if janela.state == 'processing':
            return 'Transcrevendo', 'O áudio está sendo processado neste computador.', 'Transcrevendo…'
        if not janela.engine_ready:
            if self._motor_falhou:
                return (
                    'O modelo não carregou',
                    'Sem ele não dá para gravar. Seu texto continua aqui.',
                    'Você ainda pode escrever aqui.',
                )
            return 'Preparando o ditado', 'O modelo local está carregando.', 'O texto do ditado aparece aqui.'
        if tem_texto:
            return 'Texto pronto para revisar', 'Corrija o que precisar e copie.', ''
        return (
            'Pronto para ouvir',
            'Grave aqui para revisar ou dite direto no campo de outro aplicativo.',
            'Escreva ou grave um rascunho…',
        )

    # Avisos que ficam até serem resolvidos ou dispensados.

    def _status_mudou(self, texto):
        texto = texto.strip()
        origem = next((nome for inicio, nome in FALHAS.items() if texto.startswith(inicio)), '')
        if origem:
            self._motor_falhou = self._motor_falhou or origem == 'motor'
            self._avisar(texto, 'erro', origem)
        elif texto.startswith('Aquecendo'):
            self._motor_falhou = False
            if self._origem == 'motor':
                self._origem = ''
        elif texto.startswith('Cancelado. O campo mudou'):
            self._avisar(texto, 'atencao', 'campo')
        elif texto and texto == self.janela.settings_error.strip():
            self._avisar(texto, 'erro', 'config')
        elif texto.startswith('Texto copiado'):
            self.copy_button.setText('Copiado')
            self._copiado.start()
        # As ações ficam para update_buttons, que vem depois e já traz os botões habilitados certos.
        self._mostrar_aviso()
        self._mostrar_textos()

    def _ler_entrega(self):
        medidas = self.janela.last_metrics
        if medidas is self._entrega or 'outcome' not in medidas:
            return
        self._entrega = medidas
        desfecho, motivo = medidas['outcome'], medidas.get('block')
        recado = re.sub(r'\s*Tempo: [\d.,]+ s\.\s*$', '', self.janela.status.text())
        if desfecho == 'empty':
            self._avisar(recado, 'atencao', 'vazio')
        elif motivo == 'estouro':
            self._avisar(
                'O microfone perdeu parte do áudio. Confira o texto antes de usar.', 'atencao', 'campo'
            )
        elif desfecho in ('partial', 'blocked') or motivo:
            self._avisar(recado, 'atencao', 'campo')

    def _avisar(self, texto, tom, origem):
        self._origem = origem
        # Caminho de arquivo não tem onde quebrar. O espaço de largura zero deixa a linha descer.
        _escrever(self.aviso_texto, re.sub(r'(?<=[\\/])(?=\S)', '\u200b', texto))
        _marcar(self.aviso, 'tom', tom)
        self._trazer(self, self.aviso)

    def avisar_modelo(self, texto):
        """Diferença de velocidade e de acerto quando o ditado roda sem placa."""
        self._avisar(texto, 'atencao', 'modelo')
        self._mostrar_aviso()

    def _dispensar(self):
        if self._origem == 'modelo':
            self.janela.aviso_modelo_lido()
        self._origem = ''
        self.atualizar()

    # Ações da própria página.

    def _voltar_texto(self):
        self.text_box.voltar_anterior()
        self._origem = ''
        self.atualizar()

    def _recarregar(self):
        self.janela.engine.close()
        self.janela.warm_model()

    def _sugerir_termos(self):
        self.janela.offer_suggestions(True)

    def _descartar(self):
        self._origem = ''
        self.janela.discard()

    def _alternar_original(self, ligado):
        self.ver_original.setText('Ocultar original' if ligado else 'Ver original')
        self.atualizar()
        if ligado:
            self._trazer(self, self.original)

    def _mostrar_atalhos(self, ligado):
        self.lista_atalhos.setVisible(ligado)
        if ligado:
            self._trazer(self, self.uso)

    def abrir_config(self):
        """Leva à opção que decide entre escrever ao vivo e só no fim."""
        janela = self.janela
        janela.tabs.setCurrentWidget(janela.settings_page)
        self._trazer(janela.settings_page, janela.live_field)

    def _trazer(self, area, alvo):
        self._alvo = (area, alvo)
        self._rolar.start(0)

    def _rolar_ate_alvo(self):
        area, alvo = self._alvo
        if alvo.isVisible():
            area.ensureWidgetVisible(alvo)

    def _preparar_menu(self):
        janela = self.janela
        parado, texto = janela.state == 'idle', bool(self.text_box.toPlainText().strip())
        self.acao_wav.setEnabled(parado)
        self.acao_repetir.setEnabled(self.retry.isEnabled())
        self.acao_voltar.setEnabled(parado and self.text_box.pode_voltar())
        self.acao_termos.setEnabled(texto)
        self.acao_motor.setVisible(self._motor_falhou)
        self.acao_descartar.setEnabled(
            texto or bool(self.raw_box.toPlainText()) or janela.last_audio is not None
        )
