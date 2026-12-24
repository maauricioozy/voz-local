"""Janela, bandeja e fluxo do ditado: do atalho até o texto no campo."""

from __future__ import annotations
import argparse
import dataclasses
import datetime as dt
import multiprocessing
import os
from pathlib import Path
import sys
import textwrap
import threading
import time
import traceback
from PySide6.QtCore import Qt, QTimer, Signal, QObject, QLockFile, QUrl, QEvent, QMimeData
from PySide6.QtGui import QIcon, QPainter, QColor, QDesktopServices
from PySide6.QtWidgets import (
    QApplication,
    QWidget,
    QMainWindow,
    QVBoxLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QTabWidget,
    QPlainTextEdit,
    QComboBox,
    QLineEdit,
    QCheckBox,
    QSpinBox,
    QFormLayout,
    QSystemTrayIcon,
    QMenu,
    QFileDialog,
    QMessageBox,
    QScrollArea,
    QTableWidget,
    QTableWidgetItem,
    QHeaderView,
    QAbstractItemView,
    QDialog,
    QDialogButtonBox,
    QListWidget,
    QListWidgetItem,
    QToolButton,
    QGroupBox,
    QColorDialog,
    QProgressBar,
)
from .core import (
    Settings,
    SessionGate,
    LocalStore,
    clean_text,
    strip_enter_command,
    match_snippet,
    fold_text,
    home_dir,
    private_dir,
    install_offline_guard,
    atomic_json,
    MEETING_TYPES,
)
from .audio import Capture, InjectedCapture, devices, read_wav, prepare_audio_processing
from .engines import EngineRunner, Cancelled
from .native import Native, Focus, PartialInsertion, UnconfirmedInsertion
from .hotkeys import Hotkeys
from .teclas_fisicas import PhysicalKeys
from .startup import configure_startup, identificar_processo
from .overlay import VoiceOverlay, rms_level, PALETTE_LABELS, STYLES, POSITIONS, resolve_palette
from .streaming import StreamingPreview, PhrasePreview, cut_point
from .composicao import CampoAlterado, SemIntervalo, SemConfirmacaoFinal, EditorWin32, EditorAcessivel
from .sublinhado import Sublinhado
from .dictionary import Dictionary, DictionaryError, LIMIT, SORTS, tokenizer_counter
from . import meeting as meetings
from . import theme
from .indicator import EdgeIndicator
from .display import screen_for_destination
from .speakers import VoiceBook
from .chamada import CallWatcher, EndWatch, StartWatch, describe, platform_of
from .rec_pill import RecPill
from . import correcao
from .mudo import SystemMute
from . import aprendizado, calibracao, modelos


class Bridge(QObject):
    result = Signal(int, object)
    failed = Signal(int, str)
    warm = Signal(object)
    partial = Signal(int, int, float, object)
    meeting = Signal(str, str)
    captured = Signal(int, object)
    fixed = Signal(object)


def icon(recording=False):
    base = QIcon(str(Path(__file__).resolve().parents[1] / 'assets' / 'voz-local.ico'))
    if not recording:
        return base
    # Na bandeja, o ponto de gravação mantém um aro claro mesmo na escala de 16 px.
    gravando = QIcon()
    for size in base.availableSizes():
        p = base.pixmap(size, 1.0)
        with QPainter(p) as q:
            q.setRenderHint(QPainter.RenderHint.Antialiasing)
            q.setWindow(0, 0, 64, 64)
            q.setPen(Qt.PenStyle.NoPen)
            q.setBrush(QColor('#FFFFFF'))
            q.drawEllipse(36, 0, 28, 28)
            q.setBrush(QColor('#BF0031'))
            q.drawEllipse(41, 5, 18, 18)
        gravando.addPixmap(p)
    return gravando


ORIGIN_LABEL = {
    'manual': 'Manual',
    'importado': 'Importado',
    'sugerido': '✨ Sugerido',
    'aprendido': '✎ Aprendido',
}
LEARN_SECONDS = 180
LEARN_EVERY = 1.0  # aprendizado pelas edições: por quanto tempo e de quanto em quanto lê o campo


class WheelGuard(QObject):
    """Rolar a página nunca troca o valor de uma caixa de seleção sem querer: a roda só
    mexe na caixa depois de clicar nela; antes disso, rola a tela."""

    def eventFilter(self, obj, event):
        from PySide6.QtWidgets import QAbstractSpinBox, QAbstractScrollArea

        if (
            event.type() == QEvent.Type.Wheel
            and isinstance(obj, (QComboBox, QAbstractSpinBox))
            and not obj.hasFocus()
        ):
            area = obj.parent()
            while area is not None and not isinstance(area, QAbstractScrollArea):
                area = area.parent()
            if area is not None:
                QApplication.sendEvent(area.verticalScrollBar(), event)
            return True
        return False


class TermDialog(QDialog):
    """Adicionar ou editar termo; a validação do dicionário decide antes de fechar."""

    def __init__(self, parent, dictionary, term=None):
        super().__init__(parent)
        self.dictionary = dictionary
        self.term = term
        self.setWindowTitle('Editar termo' if term else 'Adicionar termo')
        self.resize(460, 300)
        lay = QVBoxLayout(self)
        form = QFormLayout()
        lay.addLayout(form)
        self.text = QLineEdit(term.term if term else '')
        form.addRow('Termo preferido', self.text)
        self.variants = QPlainTextEdit('\n'.join(term.variants) if term else '')
        self.variants.setPlaceholderText('Uma por linha, por exemplo: cloud flare')
        form.addRow('Grafias alternativas', self.variants)
        self.favorite = QCheckBox('Favorito: entra primeiro na pista do modelo')
        self.favorite.setChecked(bool(term and term.favorite))
        form.addRow(self.favorite)
        note = QLabel(
            'Grafia alternativa é o jeito errado que costuma sair. Só ela é trocada pelo termo no texto final; palavras comuns, negações e números não podem ser grafias.'
        )
        note.setWordWrap(True)
        lay.addWidget(note)
        self.error = QLabel('')
        self.error.setStyleSheet('color:#b42318;')
        self.error.setWordWrap(True)
        lay.addWidget(self.error)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.save)
        buttons.rejected.connect(self.reject)
        lay.addWidget(buttons)

    def save(self):
        variants = [x for x in self.variants.toPlainText().splitlines() if x.strip()]
        try:
            if self.term:
                self.dictionary.update(self.term.id, self.text.text(), variants, self.favorite.isChecked())
            else:
                self.dictionary.add(self.text.text(), variants, self.favorite.isChecked())
            self.accept()
        except DictionaryError as exc:
            self.error.setText(str(exc))


class SnippetDialog(QDialog):
    """Adicionar ou editar atalho; valida e salva antes de fechar."""

    def __init__(self, parent, trigger=None):
        super().__init__(parent)
        self.window = parent
        self.original = trigger
        self.setWindowTitle('Editar atalho de texto' if trigger is not None else 'Adicionar atalho de texto')
        self.resize(460, 320)
        lay = QVBoxLayout(self)
        form = QFormLayout()
        lay.addLayout(form)
        self.trigger = QLineEdit(trigger or '')
        form.addRow('Gatilho falado', self.trigger)
        self.text = QPlainTextEdit(parent.settings.snippets.get(trigger, '') if trigger is not None else '')
        form.addRow('Texto para inserir', self.text)
        self.error = QLabel('')
        self.error.setStyleSheet('color:#b42318;')
        self.error.setWordWrap(True)
        lay.addWidget(self.error)
        buttons = QDialogButtonBox()
        buttons.addButton('Salvar', QDialogButtonBox.ButtonRole.AcceptRole)
        buttons.addButton('Cancelar', QDialogButtonBox.ButtonRole.RejectRole)
        buttons.accepted.connect(self.save)
        buttons.rejected.connect(self.reject)
        lay.addWidget(buttons)

    def save(self):
        try:
            snippets = dict(self.window.settings.snippets)
            if self.original is not None:
                snippets.pop(self.original, None)
            trigger = self.trigger.text().strip()
            if trigger in snippets:
                raise ValueError('Já existe um atalho de texto com esse gatilho.')
            snippets[trigger] = self.text.toPlainText()
            new = dataclasses.replace(self.window.settings, snippets=snippets)
            new.validate()
            new.save()
            self.window.settings = new
            self.window.refresh_snippets()
            self.window.set_status('Atalho de texto salvo.')
            self.accept()
        except (ValueError, OSError) as exc:
            self.error.setText(str(exc))


class ImportDialog(QDialog):
    """Prévia da importação: nada é gravado antes de a pessoa confirmar."""

    def __init__(self, parent, plan, name):
        super().__init__(parent)
        self.setWindowTitle('Importar termos: ' + name)
        self.resize(560, 460)
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel('Prévia: ' + plan.summary() + '.'))
        lines = []
        if plan.new:
            lines += (
                ['NOVOS']
                + [
                    '  ' + t.term + (' (grafias: ' + ', '.join(t.variants) + ')' if t.variants else '')
                    for t in plan.new
                ]
                + ['']
            )
        if plan.merge:
            lines += (
                ['GRAFIAS NOVAS EM TERMOS QUE JÁ EXISTEM (favoritos e usos ficam como estão)']
                + ['  ' + parent.dictionary.get(i).term + ': ' + ', '.join(v) for i, v in plan.merge]
                + ['']
            )
        if plan.duplicates:
            lines += ['JÁ EXISTENTES, IGNORADOS'] + ['  ' + x for x in plan.duplicates] + ['']
        if plan.errors:
            lines += ['COM ERRO, NÃO SERÃO IMPORTADOS'] + ['  ' + x for x in plan.errors]
        box = QPlainTextEdit('\n'.join(lines) or 'Nada para importar.')
        box.setReadOnly(True)
        lay.addWidget(box)
        buttons = QDialogButtonBox()
        self.ok = buttons.addButton('Importar', QDialogButtonBox.ButtonRole.AcceptRole)
        buttons.addButton('Cancelar', QDialogButtonBox.ButtonRole.RejectRole)
        self.ok.setEnabled(bool(plan.new or plan.merge))
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        lay.addWidget(buttons)


class SpellingDialog(QDialog):
    """Grafias parecidas vistas nos ditados. Marcadas viram grafia alternativa do termo; nada entra sozinho."""

    def __init__(self, parent, rows):
        super().__init__(parent)
        self.window = parent
        self.rows = rows
        self.setWindowTitle('Grafias parecidas com seus termos')
        self.resize(560, 420)
        lay = QVBoxLayout(self)
        intro = QLabel(
            'Estes jeitos de escrever apareceram nos seus ditados e lembram um termo do dicionário. Marque os que eram erro do reconhecimento: eles passam a ser trocados pelo termo. Cuidado com nomes reais parecidos, como Luísa e Luíza.'
        )
        intro.setWordWrap(True)
        intro.setObjectName('hint')
        lay.addWidget(intro)
        self.list = QListWidget()
        lay.addWidget(self.list, 1)
        for r in rows:
            item = QListWidgetItem(
                f'“{r["variant"]}” → {r["term"]}   (visto {r.get("seen", 1)} {"vez" if r.get("seen", 1) == 1 else "vezes"})'
            )
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Unchecked)
            self.list.addItem(item)
        buttons = QDialogButtonBox()
        ok = theme.primary(buttons.addButton('Adicionar marcadas', QDialogButtonBox.ButtonRole.AcceptRole))
        drop = buttons.addButton('Descartar marcadas', QDialogButtonBox.ButtonRole.DestructiveRole)
        buttons.addButton('Fechar', QDialogButtonBox.ButtonRole.RejectRole)
        ok.clicked.connect(lambda: self.resolve(True))
        drop.clicked.connect(lambda: self.resolve(False))
        buttons.rejected.connect(self.reject)
        lay.addWidget(buttons)

    def checked(self):
        return [r for i, r in enumerate(self.rows) if self.list.item(i).checkState() == Qt.CheckState.Checked]

    def resolve(self, accept):
        chosen = self.checked()
        if not chosen:
            return
        n = self.window.dictionary.resolve_spellings(chosen if accept else [], [] if accept else chosen)
        self.window.set_status(
            f'{n} grafias adicionadas ao dicionário.'
            if accept
            else f'{len(chosen)} sugestões descartadas; não voltam.'
        )
        self.accept()


class LearnedDialog(QDialog):
    """Correções aprendidas com as edições da pessoa. Aprender agora adianta a 2ª vez; Desfazer tira e não volta."""

    STATUS = {'aprendido': 'aprendido', 'pendente': 'visto 1 vez, esperando a 2ª'}

    def __init__(self, parent):
        super().__init__(parent)
        self.window = parent
        self.setWindowTitle('Aprendido com suas edições')
        self.resize(600, 440)
        lay = QVBoxLayout(self)
        intro = QLabel(
            'Depois de colar, o app acompanha o campo por 3 minutos. Palavra trocada por outra parecida conta como erro de transcrição e, na 2ª vez, vira correção automática. Frase reescrita, trecho apagado ou acrescentado é mudança sua e não conta. Só as palavras trocadas ficam guardadas, nunca a mensagem.'
        )
        intro.setWordWrap(True)
        intro.setObjectName('hint')
        lay.addWidget(intro)
        self.list = QListWidget()
        lay.addWidget(self.list, 1)
        self.summary = QLabel('')
        self.summary.setObjectName('hint')
        lay.addWidget(self.summary)
        buttons = QDialogButtonBox()
        ok = theme.primary(buttons.addButton('Aprender agora', QDialogButtonBox.ButtonRole.AcceptRole))
        undo = buttons.addButton('Desfazer marcadas', QDialogButtonBox.ButtonRole.DestructiveRole)
        buttons.addButton('Fechar', QDialogButtonBox.ButtonRole.RejectRole)
        ok.clicked.connect(lambda: self.resolve(True))
        undo.clicked.connect(lambda: self.resolve(False))
        buttons.rejected.connect(self.reject)
        lay.addWidget(buttons)
        self.fill()

    def fill(self):
        self.rows = [r for r in self.window.learner.items() if r.get('status') in self.STATUS]
        self.list.clear()
        for r in self.rows:
            seen = int(r.get('seen', 1))
            item = QListWidgetItem(
                f'“{r["old"]}” → {r["new"]}   ({self.STATUS[r["status"]]}; {seen} {"vez" if seen == 1 else "vezes"})'
            )
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Unchecked)
            self.list.addItem(item)
        n = self.window.learner.summary()
        self.summary.setText(
            f'{n["aprendido"]} aprendidas • {n["pendente"]} para revisar • {n["mudancas"]} mudanças suas ignoradas'
        )

    def resolve(self, learn):
        chosen = [
            r for i, r in enumerate(self.rows) if self.list.item(i).checkState() == Qt.CheckState.Checked
        ]
        if not chosen:
            self.window.set_status('Marque uma correção na lista.')
            return
        n = 0
        for r in chosen:
            if learn:
                n += bool(r.get('status') == 'pendente' and self.window.learner.approve(r['old'], r['new']))
            else:
                self.window.learner.undo(r['old'], r['new'])
                n += 1
        self.window.set_status(
            f'{n} correções aprendidas.' if learn else f'{n} correções desfeitas; não voltam.'
        )
        self.window.refresh_dictionary()
        self.fill()


class ParticipantsDialog(QDialog):
    """Troca Participante A, B... pelos nomes e corrige o número de pessoas, no mesmo arquivo."""

    def __init__(self, parent, folder, fix, voices=None):
        super().__init__(parent)
        self.folder = folder
        self.fix = fix
        self.voices = voices
        self.setWindowTitle('Nomear participantes')
        self.resize(640, 460)
        lay = QVBoxLayout(self)
        meta = meetings.read_session(folder)
        self.names = dict(meta.get('names') or {})
        self.edits = {}
        intro = QLabel(
            'Cada participante aparece com uma fala de exemplo. Escreva o nome de quem é ou deixe em branco para manter a letra. Se o número de pessoas estiver errado, corrija e clique em Reagrupar. Quem você nomear vira voz conhecida: nas próximas reuniões o nome sai sozinho.'
        )
        intro.setWordWrap(True)
        intro.setObjectName('hint')
        lay.addWidget(intro)
        row = QHBoxLayout()
        lay.addLayout(row)
        row.addWidget(QLabel('Pessoas além de você'))
        self.people = QSpinBox()
        self.people.setRange(0, 9)
        self.people.setSpecialValueText('Descobrir sozinho')
        self.people.setValue(meta.get('participants') or 0)
        row.addWidget(self.people)
        b = QPushButton('Reagrupar')
        b.clicked.connect(self.regroup)
        row.addWidget(b)
        row.addStretch()
        box = QWidget()
        self.form = QFormLayout(box)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(box)
        lay.addWidget(scroll, 1)
        buttons = QDialogButtonBox()
        theme.primary(buttons.addButton('Salvar nomes', QDialogButtonBox.ButtonRole.AcceptRole))
        buttons.addButton('Cancelar', QDialogButtonBox.ButtonRole.RejectRole)
        buttons.accepted.connect(self.save)
        buttons.rejected.connect(self.reject)
        lay.addWidget(buttons)
        self.fill()

    def fill(self):
        while self.form.rowCount():
            self.form.removeRow(0)
        self.edits = {}
        me = QLineEdit(self.names.get('Você', ''))
        me.setPlaceholderText('Seu nome no arquivo (vazio = Você)')
        self.form.addRow('Você (microfone)', me)
        self.edits['Você'] = me
        for label, sample in meetings.people_in(self.folder, self.fix, self.voices):
            cell = QWidget()
            col = QVBoxLayout(cell)
            col.setContentsMargins(0, 0, 0, 6)
            known = not label.startswith('Participante')
            edit = QLineEdit(self.names.get(label, '' if not known else label))
            edit.setPlaceholderText('Nome de ' + label)
            col.addWidget(edit)
            if known:
                edit.setToolTip('Reconhecido pela voz. Corrija se estiver errado.')
            quote = QLabel('“' + sample + '”')
            quote.setWordWrap(True)
            quote.setObjectName('hint')
            col.addWidget(quote)
            self.form.addRow(label, cell)
            self.edits[label] = edit
        if len(self.edits) == 1:
            self.form.addRow(QLabel('Nenhuma fala dos participantes nesta reunião.'))

    def regroup(self):
        meetings.rerender(self.folder, self.people.value() or None, {}, self.fix)
        self.names = {}
        self.fill()

    def save(self):
        meetings.rerender(
            self.folder,
            self.people.value() or None,
            {k: e.text() for k, e in self.edits.items()},
            self.fix,
            self.voices,
        )
        self.accept()


class Window(QMainWindow):
    def __init__(self, app, test_wav: Path | None = None, atalhos: bool = True):
        super().__init__()
        self.app = app
        self.test_wav = test_wav
        self.settings_error = ''
        self.calibracao_dialog = None
        self.sair_apos_calibracao = False
        try:
            self.settings = Settings.load()
        except Exception as exc:
            self.settings = Settings()
            self.settings_error = 'Configuração inválida preservada. ' + str(exc)
        # O que muda sem a placa: aparece em Configurações e, até a pessoa dispensar, na aba Ditado.
        self.aviso_modelo = self.settings.aviso_modelo
        self.wheel_guard = WheelGuard(self)
        app.installEventFilter(self.wheel_guard)
        self.store = LocalStore()
        self.gate = SessionGate()
        self.capture = InjectedCapture(test_wav) if test_wav else Capture()
        self.engine = EngineRunner()
        self.cancel_event = threading.Event()
        self.bridge = Bridge()
        self.bridge.result.connect(self.done)
        self.bridge.failed.connect(self.fail)
        self.live_typed = ''
        self.live_broken = False
        self.composition = None
        self.underline = None
        self.lift_keys = None
        self.live_stats = {}
        self.primary_hold = False
        self.bridge.warm.connect(self.warm_completed)
        self.bridge.partial.connect(self.partial_done)
        self.bridge.meeting.connect(self.meeting_event)
        self.bridge.captured.connect(self.capture_completed)
        self.capture_stopping = False
        self.bridge.fixed.connect(self.fix_done)
        self.fix_busy = False
        self.dictionary = Dictionary()
        try:
            self.dictionary.migrate_from_settings(self.settings.vocabulary)
        except Exception as exc:
            self.settings_error += ' Dicionário: ' + str(exc)
        if self.dictionary.load_error:
            self.settings_error += ' ' + self.dictionary.load_error
        self.learner = aprendizado.Learner(self.dictionary)
        self.learn_watch = None
        self.token_counter = tokenizer_counter(self.settings.model_path)
        self.prompt = ''
        # Prévia: uma por vez, nunca enfileirada; respostas de outra sessão são descartadas.
        self.preview = StreamingPreview()
        self.preview_busy = False
        self.preview_seq = 0
        self.preview_session = -1
        self.next_preview = 0.0
        self.preview_seconds = []
        self.recorder = meetings.MeetingRecorder()
        self.voices = VoiceBook()
        self.transcriber = None
        self.meeting_busy = False
        self.demo = None
        self.suggested = []
        # Reunião: quem está em chamada, quando acabou e o selo no topo da tela.
        self.call_watch = CallWatcher()
        self.end_watch = None
        self.start_watch = StartWatch()
        self.call_offer = {}
        self.pill_key = None
        self.next_call_check = 0.0
        self.native = Native()
        self.origin = Focus((), False)
        self.block_reason = ''
        self.focus_moved = False
        self.origin_retry = False
        self.review_only = False
        self.toggle_origin = (0.0, None)
        self.state = 'idle'
        self.last_audio = None
        self.raw = ''
        self.text = ''
        self.start_process = 0
        self.last_metrics = {}
        self.closing = False
        self.pending = False
        self.recent = []
        # Som do computador abaixado durante o ditado. O teste com arquivo não mexe no som.
        self.mudo = SystemMute(private_dir(home_dir()) / 'som-mudo.json')
        self.sound_muted = False
        if not test_wav:
            self.mudo.start()
        self.meter_capture = None
        self.meter_started = 0.0
        self.tray_notice = False
        self.engine_ready = False
        self.warm_cancel = threading.Event()
        self.warm_thread = None
        self.setWindowTitle('Voz Local' + (' | TESTE COM ARQUIVO, SEM MICROFONE' if test_wav else ''))
        self.setWindowIcon(icon())
        from .painel_ditado import RotuloVivo

        # Nasce em 940x680 e encolhe em tela menor. A largura mínima continua vindo do conteúdo.
        area = self.screen().availableGeometry()
        self.resize(min(940, area.width() - 24), min(680, area.height() - 56))
        self.setMinimumHeight(min(480, area.height() - 56))
        base = QWidget()
        self.setCentralWidget(base)
        outer = QVBoxLayout(base)
        outer.setContentsMargins(24, 16, 24, 10)
        outer.setSpacing(8)
        head = QHBoxLayout()
        head.setSpacing(12)
        outer.addLayout(head)
        marca = QLabel()
        marca.setPixmap(self.windowIcon().pixmap(30, 30))
        head.addWidget(marca)
        title = QLabel('Voz Local')
        title.setObjectName('title')
        head.addWidget(title)
        eyebrow = QLabel('Processamento local')
        eyebrow.setObjectName('eyebrow')
        head.addWidget(eyebrow, 0, Qt.AlignmentFlag.AlignBottom)
        head.addStretch()
        # Fica escondido: save() reescreve este texto e o painel aproveita para reler a configuração.
        self.subtitle = RotuloVivo(self.shortcut_help(), base)
        self.subtitle.setObjectName('subtitle')
        self.subtitle.hide()
        self.status = RotuloVivo('Aquecendo o modelo local…')
        self.status.setObjectName('status')
        self.status.setWordWrap(True)
        self.tabs = QTabWidget()
        outer.addWidget(self.tabs, 1)
        self.dict_tabs = QTabWidget()
        self.dict_tabs.setObjectName('inner')
        self.history_tabs = QTabWidget()
        self.history_tabs.setObjectName('inner')
        self.build_dictation()
        self.build_dictionary()
        self.build_snippets()
        self.tabs.addTab(self.dict_tabs, 'Dicionário')
        self.build_meetings()
        self.build_history()
        self.build_stats()
        self.build_privacy()
        self.tabs.addTab(self.history_tabs, 'Histórico')
        self.build_settings()
        self.history_tabs.currentChanged.connect(lambda *_: self.tab_changed(self.tabs.currentIndex()))
        self.tabs.currentChanged.connect(self.tab_changed)
        # Criado depois das abas para não receber o foco inicial da janela.
        self.calibrar_btn = QPushButton('Calibrar voz')
        self.calibrar_btn.setObjectName('leve')
        self.calibrar_btn.setAccessibleName('Calibrar voz')
        self.calibrar_btn.setToolTip('Grave frases de teste e compare a precisão neste computador.')
        self.calibrar_btn.clicked.connect(self.calibrar_voz)
        head.addWidget(self.calibrar_btn)
        traybtn = QPushButton('Minimizar')
        traybtn.setObjectName('leve')
        traybtn.setToolTip('Some da tela e continua na bandeja, pronto para o atalho.')
        traybtn.clicked.connect(self.hide)
        head.addWidget(traybtn)
        outer.addWidget(self.status)
        self.tabs.currentChanged.connect(self.sync_status)
        self.status.mudou.connect(self.sync_status)
        self.overlay = VoiceOverlay(
            show_live_text=self.settings.show_live_text, palette=self.settings.orb_palette
        )
        self.overlay.configure(**self.appearance())
        self.overlay.set_level_source(lambda: self.capture.level)
        self.overlay.state_changed.connect(self.sync_docked_indicator)
        # Espectro real da voz para a coroa de barras: só os últimos 64 ms, sem copiar a gravação.
        self.overlay.set_spectrum_source(
            lambda: self.capture.tail(0.064)[0] if self.state == 'recording' else None
        )
        self.indicator = None
        if self.settings.indicator_enabled:
            self.make_indicator()
        self.tray = QSystemTrayIcon(icon(), self)
        menu = QMenu()
        a = menu.addAction('Abrir Voz Local')
        a.triggered.connect(self.reveal)
        menu.addAction('Calibrar voz').triggered.connect(self.calibrar_voz)
        self.live_text_action = menu.addAction('Mostrar texto do ditado')
        self.live_text_action.setCheckable(True)
        self.live_text_action.setChecked(self.settings.show_live_text)
        self.live_text_action.toggled.connect(self.set_live_text)
        self.live_field_action = menu.addAction('Escrever no campo enquanto falo')
        self.live_field_action.setCheckable(True)
        self.live_field_action.setChecked(self.settings.live_field)
        self.live_field_action.toggled.connect(self.set_live_field)
        self.live_field_action.setVisible(sys.platform == 'win32')
        a = menu.addAction('Cancelar gravação')
        a.triggered.connect(self.cancel)
        a = menu.addAction('Copiar último texto (para colar com Ctrl+V)')
        a.triggered.connect(self.copy_last)
        self.meeting_action = menu.addAction('Transcrever reunião')
        self.meeting_action.triggered.connect(self.meeting_toggle)
        a = menu.addAction('Ver demonstração do HUD de voz')
        a.triggered.connect(self.open_demo)
        a = menu.addAction('Sair')
        a.triggered.connect(self.exit_app)
        self.tray.setContextMenu(menu)
        self.tray.setToolTip('Voz Local: processamento local')
        self.tray.activated.connect(
            lambda reason: self.reveal() if reason == QSystemTrayIcon.ActivationReason.Trigger else None
        )
        self.tray.show()
        self.rec_pill = RecPill(self.settings.meeting_pill_x, self.settings.meeting_pill_y)
        self.rec_pill.stop_clicked.connect(lambda: self.meeting_stop('manual'))
        self.rec_pill.keep_clicked.connect(self.meeting_keep)
        self.rec_pill.record_clicked.connect(self.meeting_from_call)
        self.rec_pill.dismiss_clicked.connect(self.start_watch.dismiss)
        self.rec_pill.open_clicked.connect(lambda: self.reveal_tab(self.tabs.indexOf(self.meetings_page)))
        self.rec_pill.moved.connect(self.pill_moved)
        if sys.platform == 'win32' and not test_wav:
            self.call_watch.start()
        self.hotkeys = None
        if atalhos:
            self.ligar_atalhos()
        self.timer = QTimer(self)
        self.timer.setInterval(40)
        self.timer.timeout.connect(self.tick)
        self.timer.start()
        for box in self.findChildren(QComboBox) + self.findChildren(QSpinBox):
            box.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.update_buttons()
        self.set_status(self.settings_error or 'Aquecendo o modelo local…')
        QTimer.singleShot(0, self.warm_model)

    def ligar_atalhos(self):
        try:
            self.hotkeys = Hotkeys(self.app)
            self.hotkeys.pressed.connect(self.on_press)
            self.hotkeys.released.connect(self.on_release)
            self.hotkeys.cancelled.connect(self.cancel)
            if hasattr(self.hotkeys, 'toggled'):
                self.hotkeys.toggled.connect(self.on_toggle)
                self.hotkeys.toggle_down.connect(self.on_toggle_down)
                self.hotkeys.set_handsfree(self.settings.handsfree_ctrl_win)
            if hasattr(self.hotkeys, 'hold_down'):
                self.hotkeys.hold_down.connect(self.on_hold_down)
                self.hotkeys.hold_up.connect(self.on_hold_up)
                try:
                    self.hotkeys.set_mouse(self.settings.mouse_buttons)
                except Exception as exc:
                    self.settings_error += ' ' + str(exc)
            if hasattr(self.hotkeys, 'set_fix'):
                self.hotkeys.fix_text.connect(self.fix_text)
                self.hotkeys.set_fix(self.fix_on(self.settings))
            if sys.platform == 'win32' and hasattr(self.hotkeys, 'paste_last'):
                self.hotkeys.paste_last.connect(self.paste_last)
                try:
                    self.hotkeys.register_paste(self.settings.paste_last_hotkey)
                except Exception as exc:
                    self.settings_error += ' ' + str(exc)
            self.hotkeys.register(self.settings.hotkey)
        except Exception as exc:
            self.settings_error += ' ' + str(exc)

    def build_dictation(self):
        from .painel_ditado import PainelDitado

        self.painel = PainelDitado(self)
        self.tabs.addTab(self.painel, 'Ditado')
        # O motor e os testes falam com os controles por estes nomes.
        for name in (
            'raw_box',
            'text_box',
            'detail',
            'suggest_bar',
            'suggest_label',
            'start_button',
            'stop_button',
            'cancel_button',
            'retry',
        ):
            setattr(self, name, getattr(self.painel, name))

    def dictation_preview(self, stable, tentative):
        """Prévia sublinhada no editor. Textos vazios limpam. Rascunho e desfazer não mudam."""
        try:
            self.text_box.mostrar_previa(stable, tentative)
        except Exception:
            traceback.print_exc()  # a prévia é opcional e não pode interromper o ditado

    def build_dictionary(self):
        page = QWidget()
        lay = QVBoxLayout(page)
        self.dict_tabs.addTab(page, 'Termos')
        intro = QLabel(
            'Nomes e termos do seu jeito. Favoritos e os mais usados entram primeiro na pista do modelo, até o limite que ele aceita; a pista ajuda, mas não garante acerto. Grafias alternativas cadastradas são trocadas pelo termo no texto final, mesmo com o tratamento desligado.'
        )
        intro.setWordWrap(True)
        lay.addWidget(intro)
        top = QHBoxLayout()
        lay.addLayout(top)
        self.dict_search = QLineEdit()
        self.dict_search.setPlaceholderText('Buscar termo ou grafia')
        self.dict_search.textChanged.connect(self.refresh_dictionary)
        top.addWidget(self.dict_search, 1)
        self.dict_sort = QComboBox()
        for key, label in SORTS.items():
            self.dict_sort.addItem(label, key)
        self.dict_sort.currentIndexChanged.connect(self.refresh_dictionary)
        top.addWidget(self.dict_sort)
        b = theme.primary(QPushButton('Adicionar'))
        b.clicked.connect(lambda: self.edit_term(None))
        top.addWidget(b)
        b = QPushButton('Importar')
        b.clicked.connect(self.import_terms)
        top.addWidget(b)
        self.spelling_button = QPushButton('Grafias parecidas')
        self.spelling_button.setToolTip(
            'Jeitos parecidos com seus termos que apareceram nos ditados. Você aprova ou descarta.'
        )
        self.spelling_button.clicked.connect(self.review_spellings)
        top.addWidget(self.spelling_button)
        self.learned_button = QPushButton('Aprendido')
        self.learned_button.setToolTip(
            'Correções que o app aprendeu com as suas edições no texto colado. Você adianta ou desfaz.'
        )
        self.learned_button.clicked.connect(self.review_learned)
        top.addWidget(self.learned_button)
        self.dict_table = QTableWidget(0, 7)
        self.dict_table.setHorizontalHeaderLabels(
            ['★', 'Termo', 'Grafias alternativas', 'Origem', 'Usos', 'Data', '']
        )
        self.dict_table.verticalHeader().setVisible(False)
        self.dict_table.setAlternatingRowColors(True)
        self.dict_table.setShowGrid(False)
        self.dict_table.verticalHeader().setDefaultSectionSize(36)
        self.dict_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.dict_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        header = self.dict_table.horizontalHeader()
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        for col in (0, 1, 3, 4, 5, 6):
            header.setSectionResizeMode(col, QHeaderView.ResizeMode.ResizeToContents)
        self.dict_table.cellDoubleClicked.connect(
            lambda row, col: self.edit_term(self.dict_rows[row]) if col else None
        )
        lay.addWidget(self.dict_table)
        self.dict_count = QLabel('')
        lay.addWidget(self.dict_count)
        self.dict_rows = []
        self.refresh_dictionary()

    def refresh_spelling_button(self):
        try:
            n = len(self.dictionary.pending_spellings())
        except Exception:
            n = 0
        self.spelling_button.setText(f'Grafias parecidas ({n})' if n else 'Grafias parecidas')
        self.spelling_button.setEnabled(bool(n))

    def review_spellings(self):
        rows = self.dictionary.pending_spellings()
        if not rows:
            self.refresh_spelling_button()
            return
        SpellingDialog(self, rows).exec()
        self.refresh_dictionary()

    def refresh_learned_button(self):
        try:
            n = self.learner.summary()
        except Exception:
            n = {'aprendido': 0, 'pendente': 0}
        total = n['aprendido'] + n['pendente']
        self.learned_button.setText(f'Aprendido ({total})' if total else 'Aprendido')
        self.learned_button.setEnabled(bool(total))

    def review_learned(self):
        LearnedDialog(self).exec()
        self.refresh_dictionary()

    def refresh_dictionary(self, *_):
        if hasattr(self, 'spelling_button'):
            self.refresh_spelling_button()
        if hasattr(self, 'learned_button'):
            self.refresh_learned_button()
        rows = self.dictionary.listing(self.dict_search.text(), self.dict_sort.currentData() or 'az')
        self.dict_rows = rows
        t = self.dict_table
        t.clearContents()
        t.setRowCount(0)
        t.setRowCount(len(rows))
        for r, term in enumerate(rows):
            star = QToolButton()
            star.setObjectName('star')
            star.setText('★' if term.favorite else '☆')
            star.setToolTip('Favoritar')
            star.setAutoRaise(True)
            star.clicked.connect(lambda _=False, i=term.id: self.favorite_term(i))
            t.setCellWidget(r, 0, star)
            try:
                when = (
                    dt.datetime.fromisoformat(term.updated or term.created).astimezone().strftime('%d/%m/%Y')
                )
            except ValueError:
                when = ''
            for c, value in enumerate(
                [
                    term.term,
                    ', '.join(term.variants),
                    ORIGIN_LABEL.get(term.origin, term.origin),
                    str(term.uses),
                    when,
                ],
                1,
            ):
                t.setItem(r, c, QTableWidgetItem(value))
            cell = QWidget()
            row = QHBoxLayout(cell)
            row.setContentsMargins(2, 0, 2, 0)
            for label, slot in (
                ('Editar', lambda _=False, x=term: self.edit_term(x)),
                ('Excluir', lambda _=False, x=term: self.delete_term(x)),
            ):
                b = QToolButton()
                b.setText(label)
                b.clicked.connect(slot)
                row.addWidget(b)
            t.setCellWidget(r, 6, cell)
        total = len(self.dictionary.terms)
        self.dict_count.setText(
            f'{total} de {LIMIT:,} termos'.replace(',', '.')
            + (f' • {len(rows)} na busca' if len(rows) != total else '')
            + ' • arquivo local dicionario.json'
        )

    def edit_term(self, term):
        if TermDialog(self, self.dictionary, term).exec():
            self.refresh_dictionary()
            self.set_status('Dicionário salvo.')

    def delete_term(self, term):
        if (
            QMessageBox.question(self, 'Excluir termo', 'Excluir “' + term.term + '” do dicionário?')
            != QMessageBox.StandardButton.Yes
        ):
            return
        try:
            self.dictionary.delete(term.id)
            self.refresh_dictionary()
            self.set_status('Termo excluído.')
        except DictionaryError as exc:
            self.set_status(str(exc))

    def favorite_term(self, term_id):
        try:
            self.dictionary.toggle_favorite(term_id)
            self.refresh_dictionary()
        except DictionaryError as exc:
            self.set_status(str(exc))

    def import_terms(self):
        path, _ = QFileDialog.getOpenFileName(self, 'Importar termos', '', 'Termos (*.txt *.csv)')
        if not path:
            return
        try:
            plan = self.dictionary.plan_import(Path(path))
        except Exception as exc:
            QMessageBox.warning(self, 'Importar termos', 'Não foi possível ler o arquivo: ' + str(exc))
            return
        if ImportDialog(self, plan, Path(path).name).exec():
            try:
                n = self.dictionary.apply_import(plan)
                self.refresh_dictionary()
                self.set_status(f'Importação concluída: {n} alterações. ' + plan.summary() + '.')
            except DictionaryError as exc:
                self.set_status(str(exc))

    def build_snippets(self):
        page = QWidget()
        lay = QVBoxLayout(page)
        self.dict_tabs.addTab(page, 'Atalhos de texto')
        intro = QLabel(
            'Fale só o gatilho, sozinho, e o texto cadastrado entra no lugar. No meio de uma frase não dispara.'
        )
        intro.setWordWrap(True)
        lay.addWidget(intro)
        top = QHBoxLayout()
        lay.addLayout(top)
        top.addStretch()
        b = theme.primary(QPushButton('Adicionar'))
        b.clicked.connect(lambda: self.edit_snippet())
        top.addWidget(b)
        self.snippet_table = QTableWidget(0, 3)
        self.snippet_table.setHorizontalHeaderLabels(['Gatilho', 'Texto', ''])
        self.snippet_table.verticalHeader().setVisible(False)
        self.snippet_table.setAlternatingRowColors(True)
        self.snippet_table.setShowGrid(False)
        self.snippet_table.verticalHeader().setDefaultSectionSize(36)
        self.snippet_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.snippet_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        header = self.snippet_table.horizontalHeader()
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        for col in (0, 2):
            header.setSectionResizeMode(col, QHeaderView.ResizeMode.ResizeToContents)
        self.snippet_table.cellDoubleClicked.connect(
            lambda row, col: self.edit_snippet(self.snippet_rows[row])
        )
        lay.addWidget(self.snippet_table)
        self.refresh_snippets()

    def refresh_snippets(self):
        self.snippet_rows = list(self.settings.snippets)
        t = self.snippet_table
        t.clearContents()
        t.setRowCount(0)
        t.setRowCount(len(self.snippet_rows))
        for r, trigger in enumerate(self.snippet_rows):
            t.setItem(r, 0, QTableWidgetItem(trigger))
            t.setItem(r, 1, QTableWidgetItem(self.settings.snippets[trigger][:80].replace('\n', ' ')))
            cell = QWidget()
            row = QHBoxLayout(cell)
            row.setContentsMargins(2, 0, 2, 0)
            for label, slot in (
                ('Editar', lambda _=False, x=trigger: self.edit_snippet(x)),
                ('Excluir', lambda _=False, x=trigger: self.delete_snippet(x)),
            ):
                b = QToolButton()
                b.setText(label)
                b.clicked.connect(slot)
                row.addWidget(b)
            t.setCellWidget(r, 2, cell)

    def edit_snippet(self, trigger=None):
        SnippetDialog(self, trigger).exec()

    def delete_snippet(self, trigger):
        if (
            QMessageBox.question(self, 'Excluir atalho de texto', 'Excluir “' + trigger + '”?')
            != QMessageBox.StandardButton.Yes
        ):
            return
        try:
            snippets = dict(self.settings.snippets)
            snippets.pop(trigger, None)
            new = dataclasses.replace(self.settings, snippets=snippets)
            new.validate()
            new.save()
            self.settings = new
            self.refresh_snippets()
            self.set_status('Atalho de texto excluído.')
        except (ValueError, OSError) as exc:
            self.set_status(str(exc))

    def build_history(self):
        page = QWidget()
        lay = QVBoxLayout(page)
        self.history_page = page
        self.history_tabs.addTab(page, 'Ditados')
        self.history_notice = QLabel('')
        self.history_notice.setWordWrap(True)
        lay.addWidget(self.history_notice)
        self.history_search = QLineEdit()
        self.history_search.setPlaceholderText('Buscar trecho do ditado')
        self.history_search.textChanged.connect(self.refresh_history)
        lay.addWidget(self.history_search)
        self.history_list = QListWidget()
        lay.addWidget(self.history_list, 1)
        row = QHBoxLayout()
        lay.addLayout(row)
        b = QPushButton('Copiar')
        b.clicked.connect(self.copy_history)
        row.addWidget(b)
        b = theme.primary(QPushButton('Colar no app anterior'))
        b.clicked.connect(self.paste_history)
        row.addWidget(b)
        row.addStretch()
        note = QLabel(
            'Copiar substitui a área de transferência. Se não houver campo para colar, o texto também será copiado e um aviso aparecerá.'
        )
        note.setWordWrap(True)
        note.setObjectName('hint')
        lay.addWidget(note)
        self.refresh_history()

    def rows_for_history(self, query=''):
        if self.settings.history_enabled:
            return self.store.search(query, self.settings.history_days)
        key = fold_text(query)
        return [r for r in self.recent if not key or key in fold_text(r['text'])]

    def refresh_history(self, *_):
        self.history_notice.setText(
            (
                'Histórico local ligado: ditados guardados por até '
                + str(self.settings.history_days)
                + ' dias e 200 itens.'
            )
            if self.settings.history_enabled
            else 'Histórico desligado: aparecem só os ditados desta sessão, até 20, e somem ao fechar. Para guardar por 7 dias, ligue em Histórico > Privacidade.'
        )
        self.history_list.clear()
        try:
            rows = self.rows_for_history(self.history_search.text())
        except Exception:
            self.set_status('Não foi possível ler o histórico. O arquivo foi preservado.')
            return
        for record in rows:
            try:
                when = dt.datetime.fromisoformat(record['at']).astimezone().strftime('%d/%m %H:%M')
            except (ValueError, KeyError):
                when = ''
            text = record.get('text', '')
            item = QListWidgetItem(when + '  ' + textwrap.shorten(text, 110, placeholder='…'))
            item.setData(Qt.ItemDataRole.UserRole, text)
            self.history_list.addItem(item)
        if self.history_list.count():
            self.history_list.setCurrentRow(0)

    def history_text(self):
        item = self.history_list.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item else None

    def copy_history(self):
        text = self.history_text()
        if text is None:
            self.set_status('Selecione um ditado do histórico.')
            return
        self.app.clipboard().setText(text)
        self.set_status('Copiado para a área de transferência.')

    def paste_history(self):
        text = self.history_text()
        if text is None:
            self.set_status('Selecione um ditado do histórico.')
            return
        if self.state != 'idle':
            self.set_status('Finalize ou cancele o ditado antes de colar.')
            return
        self.hide()
        QTimer.singleShot(450, lambda: self.paste_text(text, self.native.focus()))

    def paste_last(self):
        if self.state != 'idle' or getattr(self, 'calibracao_dialog', None):
            return
        text = self.text_box.toPlainText().strip() or self.text
        if not text:
            self.set_status('Ainda não há texto para colar.')
            return
        self.paste_text(text, self.native.focus())

    @staticmethod
    def fix_on(settings):
        # Sem o pacote opcional baixado, o atalho fica livre para os outros aplicativos.
        return settings.fix_text_enabled and not correcao.disponivel()

    def fix_text(self, tries=0):
        # Atalho de correção: lê o campo só agora, corrige no computador e troca o texto inteiro ou a seleção.
        if self.closing or self.fix_busy or self.state != 'idle' or getattr(self, 'calibracao_dialog', None):
            return
        if self.native.modifiers_down():
            if tries < 50:
                QTimer.singleShot(40, lambda: self.fix_text(tries + 1))
            else:
                self.orb('error', 'Solte as teclas para corrigir. Nada mudou.')
            return
        # A correção automática troca o texto: o que mudar depois dela não é edição da pessoa.
        self.learn_finish()
        reason = correcao.disponivel()
        if reason:
            self.orb('error', reason)
            return
        origin = self.native.focus()
        if not origin.editable:
            self.orb('error', 'Clique num campo de texto antes de corrigir. Nada mudou.')
            return
        try:
            text, selected = self.native.read_field(origin)
        except Exception:
            self.orb('error', 'Não consegui ler este campo. Nada mudou.')
            return
        if not text.strip():
            self.orb('notice', 'Campo vazio: nada para corrigir.')
            return
        if len(text) > correcao.MAX_CHARS:
            self.orb(
                'notice',
                f'Texto longo demais para corrigir (até {correcao.MAX_CHARS} caracteres). Nada mudou.',
            )
            return
        self.fix_busy = True
        self.orb('notice', 'Corrigindo o texto no computador…')
        placa = self.settings.device == 'cuda'

        def run():
            try:
                result = correcao.revisar(text, placa)
            except Exception as exc:
                result = (text, 'falha: ' + type(exc).__name__, 0.0)
            if not self.closing:
                self.bridge.fixed.emit((origin, text, selected, result))

        threading.Thread(target=run, daemon=True).start()

    def fix_done(self, payload):
        self.fix_busy = False
        if self.closing:
            return
        origin, text, selected, (final, aviso, _seconds) = payload
        if final == text:
            self.orb(
                'notice',
                'Nada para corrigir.' if not aviso else 'Correção recusada: ' + aviso + '. Nada mudou.',
            )
            return
        try:
            now, again = self.native.read_field(origin)
            if now != text or again != selected:
                self.orb('notice', 'O texto mudou enquanto eu corrigia. Nada foi trocado.')
                return
        except Exception:
            self.orb('notice', 'O campo mudou enquanto eu corrigia. Nada foi trocado.')
            return
        try:
            self.native.replace_field(final, origin, not selected)
        except PermissionError:
            self.orb('notice', 'O foco mudou. Nada foi trocado.')
            return
        except Exception:
            self.orb('error', 'A troca não terminou. Use Ctrl + Z para voltar ao texto anterior.')
            return
        n = correcao.mudancas(text, final)
        self.orb(
            'notice',
            '✓ Corrigido'
            + (f': {n} palavra(s)' if n else ': pontuação')
            + (', só acentos (o modelo mudaria demais).' if aviso else '. Ctrl + Z desfaz.'),
        )

    def may_copy_after_failure(self, origin):
        if not self.settings.copy_on_fail or origin.privacy_unknown or 'protegido' in origin.reason.lower():
            return False
        try:
            current = self.native.focus()
            return not current.privacy_unknown and 'protegido' not in current.reason.lower()
        except Exception:
            return False

    def recover_dictation(self):
        """Recupera o resultado inteiro. Nunca repete a inserção nem envia Enter."""
        if not self.text or not self.may_copy_after_failure(self.origin):
            return False
        try:
            clipboard = self.app.clipboard()
            # O formato só existe na área de transferência nativa. No plugin
            # offscreen do Qt 6.11.2, setMimeData falha ao destruir a aplicação.
            if self.app.platformName() == 'windows':
                dados = QMimeData()
                dados.setText(self.text)
                # Formato registrado pelo Windows para excluir do Win+V e da
                # sincronização entre dispositivos apenas esta cópia automática.
                dados.setData(
                    'application/x-qt-windows-mime;value="ExcludeClipboardContentFromMonitorProcessing"',
                    b'\x01',
                )
                clipboard.setMimeData(dados)
            else:
                clipboard.setText(self.text)
            # O Windows pode estar com a área de transferência ocupada. Só
            # anunciar Ctrl+V se a leitura confirmar o que acabou de ser copiado.
            return clipboard.text().replace('\r\n', '\n') == self.text.replace('\r\n', '\n')
        except Exception:
            return False

    def paste_text(self, text, origin, tries=0):
        if self.closing or getattr(self, 'calibracao_dialog', None):
            return
        # Quem apertou o atalho ainda segura as teclas: espera soltar, até 2 s.
        if self.native.modifiers_down():
            if tries < 50:
                QTimer.singleShot(40, lambda: self.paste_text(text, origin, tries + 1))
            else:
                self.orb('error', 'Solte as teclas para colar. Nada foi colado.')
            return
        try:
            self.native.insert(text, origin, lambda: True)
            self.orb('notice', '✓ Último texto colado.')
            self.set_status('Último texto colado.')
        except PartialInsertion as exc:
            if exc.count:
                self.orb('error', str(exc))
                return
        except (PermissionError, ValueError):
            pass
        except UnconfirmedInsertion as exc:
            self.orb('error', str(exc))
            return
        except Exception:
            self.orb('error', 'Confira o campo. O último texto continua disponível no Voz Local.')
            return
        else:
            return
        if self.may_copy_after_failure(origin):
            self.app.clipboard().setText(text)
            self.orb('notice', 'Não encontrei campo de texto para colar. Texto copiado: cole com Ctrl+V.')
        else:
            self.orb('error', 'Colagem bloqueada. O último texto está disponível no Voz Local.')

    def build_stats(self):
        page = QWidget()
        lay = QVBoxLayout(page)
        self.stats_page = QScrollArea()
        self.stats_page.setWidgetResizable(True)
        self.stats_page.setWidget(page)
        self.history_tabs.addTab(self.stats_page, 'Estatísticas')
        title = QLabel('Seu ditado nesta semana')
        title.setObjectName('title')
        lay.addWidget(title)
        self.stats_words = QLabel('')
        self.stats_dictations = QLabel('')
        self.stats_rate = QLabel('')
        for label in (self.stats_words, self.stats_dictations, self.stats_rate):
            label.setObjectName('panel')
            lay.addWidget(label)
        self.stats_note = QLabel('')
        self.stats_note.setWordWrap(True)
        self.stats_note.setObjectName('hint')
        lay.addWidget(self.stats_note)
        title = QLabel('Qualidade dos últimos 7 dias')
        title.setObjectName('title')
        lay.addWidget(title)
        self.stats_quality = QLabel('')
        self.stats_quality.setWordWrap(True)
        self.stats_quality.setObjectName('panel')
        lay.addWidget(self.stats_quality)
        b = QPushButton('Atualizar')
        b.clicked.connect(self.refresh_stats)
        lay.addWidget(b)
        lay.addStretch()
        self.refresh_stats()

    def refresh_stats(self):
        try:
            stats = self.store.week_stats()
        except (ValueError, OSError, TypeError):
            self.stats_note.setText('Não foi possível ler as métricas. O arquivo foi preservado.')
            return
        number = lambda n: f'{n:,}'.replace(',', '.')
        self.stats_words.setText(number(stats['words']) + ' palavras')
        self.stats_dictations.setText(number(stats['dictations']) + ' ditados')
        self.stats_rate.setText(str(stats['words_per_minute']).replace('.', ',') + ' palavras por minuto')
        note = 'De segunda-feira até agora. Ritmo calculado pelo total de palavras e tempo de fala. Só números locais, sem guardar o texto.'
        if stats['legacy']:
            note += ' Ditados antigos sem contagem de palavras não entram nas palavras nem no ritmo.'
        if not self.settings.metrics_enabled:
            note += ' Métricas desligadas: novos ditados não entram nos números.'
        self.stats_note.setText(note)
        try:
            q = self.store.quality_stats()
        except (ValueError, OSError, TypeError):
            q = None
        if q and q['dictations']:
            fmt = lambda v, suf=' s': 'não medido' if v is None else f'{v:.2f}'.replace('.', ',') + suf
            lines = [
                f'Após o fim da gravação: metade dos resultados em até {fmt(q["p50_seconds"])}, 95% em até {fmt(q["p95_seconds"])}.',
                f'Velocidade do motor: {fmt(q["rtf_p50"], "")} segundo de processamento por segundo de fala.',
            ]
            if q['measured']:
                lines.append(
                    f'Ditados com confiança baixa: {q["low_confidence"]} de {q["measured"]}.'
                    + (f' Refeitos com busca maior: {q["escalated"]}.' if q['escalated'] else '')
                )
                lines.append(
                    f'Trechos de silêncio descartados como frase inventada: {q["dropped_segments"]}.'
                )
            else:
                lines.append('Confiança: ainda sem ditados medidos nesta versão.')
            self.stats_quality.setText('\n'.join(lines))
        else:
            self.stats_quality.setText('Sem ditados nos últimos 7 dias.')

    def tab_changed(self, index):
        if (
            self.tabs.widget(index) is self.history_tabs
            and self.history_tabs.currentWidget() is self.stats_page
        ):
            self.refresh_stats()
        if self.tabs.widget(index) is not self.settings_page:
            self.stop_mic_test()

    def delete_metrics(self):
        self.store.delete_metrics()
        self.refresh_stats()
        self.set_status('Métricas locais excluídas.')

    def build_meetings(self):
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setSpacing(10)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(page)
        self.meetings_page = scroll
        self.tabs.addTab(scroll, 'Reuniões')
        intro = QLabel(
            'Grava o seu microfone (Você) e o som do computador (Participantes) do Zoom, do Meet ou de qualquer chamada, e transcreve aqui mesmo. O texto fica num arquivo Markdown na pasta que você escolher. Avise os participantes antes de gravar.'
        )
        intro.setWordWrap(True)
        intro.setObjectName('hint')
        lay.addWidget(intro)
        form = QFormLayout()
        form.setVerticalSpacing(8)
        form.setHorizontalSpacing(14)
        lay.addLayout(form)
        self.meet_title = QLineEdit()
        self.meet_title.setPlaceholderText('Ex.: Alinhamento semanal')
        form.addRow('Nome da reunião', self.meet_title)
        self.meet_platform = QComboBox()
        self.meet_platform.addItems(meetings.PLATFORMS)
        form.addRow('Plataforma', self.meet_platform)
        self.meet_type = QComboBox()
        for key, label in MEETING_TYPES.items():
            self.meet_type.addItem(label, key)
        self.meet_type.setCurrentIndex(max(0, self.meet_type.findData(self.settings.meeting_type)))
        form.addRow(
            'Tipo de reunião',
            self.help_row(
                self.meet_type,
                'Vai no cabeçalho do arquivo, para quem for ler ou resumir depois. Não muda a transcrição.',
                1,
            ),
        )
        self.meet_people = QSpinBox()
        self.meet_people.setRange(0, 9)
        self.meet_people.setSpecialValueText('Descobrir sozinho')
        self.meet_people.setSuffix(' pessoa(s)')
        self.meet_people.setValue(0)
        form.addRow(
            'Pessoas além de você',
            self.help_row(
                self.meet_people, 'Informar quantas pessoas falam melhora a separação de quem disse o quê.', 1
            ),
        )
        out = QHBoxLayout()
        self.meet_output = QComboBox()
        out.addWidget(self.meet_output, 1)
        b = QPushButton('Atualizar')
        b.clicked.connect(self.refresh_outputs)
        out.addWidget(b)
        form.addRow('Som da reunião sai em', out)
        folder = QHBoxLayout()
        self.meet_folder = QLineEdit(self.settings.meeting_folder or str(meetings.default_output()))
        folder.addWidget(self.meet_folder, 1)
        b = QPushButton('Escolher')
        b.clicked.connect(self.choose_meeting_folder)
        folder.addWidget(b)
        b = QPushButton('Abrir')
        b.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.meeting_folder()))))
        folder.addWidget(b)
        form.addRow('Salvar transcrições em', folder)
        self.meet_keep = QCheckBox('Guardar também o áudio (WAV)')
        self.meet_keep.setToolTip(
            'Um arquivo por canal, ao lado da transcrição. Sem isso, o áudio é apagado quando a transcrição termina.'
        )
        self.meet_keep.setChecked(self.settings.meeting_keep_audio)
        form.addRow(self.help_row(self.meet_keep))
        row = QHBoxLayout()
        lay.addLayout(row)
        self.meet_button = theme.primary(QPushButton('●  Iniciar gravação da reunião'))
        self.meet_button.setMinimumHeight(40)
        self.meet_button.clicked.connect(self.meeting_toggle)
        row.addWidget(self.meet_button)
        self.meet_pending = QPushButton('')
        self.meet_pending.clicked.connect(self.transcribe_pending)
        row.addWidget(self.meet_pending)
        row.addStretch()
        self.meet_status = QLabel('Pronto para gravar. O ditado continua funcionando durante a reunião.')
        self.meet_status.setWordWrap(True)
        self.meet_status.setObjectName('panel')
        lay.addWidget(self.meet_status)
        auto = QGroupBox('Automático')
        grid = QVBoxLayout(auto)
        grid.setSpacing(6)
        lay.addWidget(auto)
        s = self.settings
        self.meet_auto = self.opt(
            'Parar sozinho quando a chamada acabar',
            'Quando o Zoom, o Meet ou o Teams largam o microfone, ou o som da reunião some por 5 minutos, o selo no topo da tela pergunta "A reunião acabou?". Sem resposta em 60 s, a gravação para e a transcrição começa.',
            s.meeting_auto_stop,
        )
        self.meet_suggest = self.opt(
            'Sugerir gravar quando uma chamada começar',
            'Zoom, Meet ou Teams com o microfone aberto por 20 s fazem o selo perguntar se você quer gravar. Nada é gravado sem o seu clique.',
            s.meeting_suggest,
        )
        self.meet_trim = self.opt(
            'Cortar a sobra no fim da ata',
            'Falas só do seu microfone que começam mais de 90 s depois da última fala dos participantes saem da ata, quando essa sobra passa de 3 minutos. A ata avisa e dá para restaurar.',
            s.meeting_trim_tail,
        )
        for box in (self.meet_auto, self.meet_suggest, self.meet_trim):
            grid.addWidget(self.help_row(box))
            box.toggled.connect(lambda *_: self.save_meeting_prefs())
        lay.addWidget(QLabel('Transcrições recentes (duplo clique abre)'))
        self.meet_list = QListWidget()
        self.meet_list.setMinimumHeight(140)
        self.meet_list.itemDoubleClicked.connect(
            lambda item: QDesktopServices.openUrl(QUrl.fromLocalFile(item.data(Qt.ItemDataRole.UserRole)))
        )
        lay.addWidget(self.meet_list)
        self.meet_list.currentItemChanged.connect(lambda *_: self.refresh_meeting_actions())
        row = QHBoxLayout()
        lay.addLayout(row)
        self.meet_names = QPushButton('Nomear participantes')
        self.meet_names.clicked.connect(self.name_participants)
        row.addWidget(self.meet_names)
        self.meet_restore = QPushButton('Restaurar final cortado')
        self.meet_restore.setToolTip('Devolve à ata as falas do fim que foram cortadas.')
        self.meet_restore.clicked.connect(self.restore_meeting_tail)
        row.addWidget(self.meet_restore)
        b = QPushButton('Vozes conhecidas…')
        b.clicked.connect(self.manage_voices)
        row.addWidget(b)
        row.addStretch()
        note = QLabel(
            'Os participantes viram Participante A, B, C pela voz, uma estimativa. Nomear participantes troca as letras pelos nomes, e as vozes nomeadas são reconhecidas sozinhas nas próximas reuniões.'
        )
        note.setObjectName('hint')
        note.setWordWrap(True)
        lay.addWidget(note)
        self.voices_label = QLabel('')
        self.voices_label.setObjectName('hint')
        self.voices_label.setWordWrap(True)
        lay.addWidget(self.voices_label)
        self.refresh_outputs()
        self.refresh_meeting_list()
        self.refresh_pending()
        self.refresh_voices()
        self.meet_keep.toggled.connect(lambda *_: self.save_meeting_prefs())
        self.meet_type.currentIndexChanged.connect(lambda *_: self.save_meeting_prefs())
        self.meet_folder.editingFinished.connect(
            lambda: (self.save_meeting_prefs(), self.refresh_meeting_list())
        )

    def refresh_voices(self):
        names = self.voices.names()
        self.voices_label.setText(
            (
                'Vozes conhecidas neste computador: '
                + ', '.join(names)
                + '. Elas recebem o nome sozinhas nas próximas reuniões.'
            )
            if names
            else 'Nenhuma voz conhecida ainda. Ao nomear os participantes de uma reunião, as vozes ficam guardadas só neste computador.'
        )

    def manage_voices(self):
        from PySide6.QtWidgets import QInputDialog

        names = self.voices.names()
        if not names:
            QMessageBox.information(
                self,
                'Vozes conhecidas',
                'Nenhuma voz guardada ainda. Use Nomear participantes depois de uma reunião.',
            )
            return
        name, ok = QInputDialog.getItem(
            self,
            'Vozes conhecidas',
            'Vozes guardadas só neste computador (assinatura numérica, sem áudio).\nEscolha uma para esquecer:',
            names,
            0,
            False,
        )
        if (
            ok
            and name
            and QMessageBox.question(
                self,
                'Esquecer voz',
                'Esquecer a voz de ' + name + '? As próximas reuniões não vão mais reconhecê-la.',
            )
            == QMessageBox.StandardButton.Yes
        ):
            self.voices.forget(name)
            self.refresh_voices()
            self.set_status('Voz de ' + name + ' esquecida.')

    def section(self, lay, title):
        box = QGroupBox(title)
        form = QFormLayout(box)
        form.setVerticalSpacing(8)
        form.setHorizontalSpacing(14)
        lay.addWidget(box)
        return form

    def opt(self, text, tip, checked):
        # Rótulo curto; a explicação fica no ? ao lado e no próprio controle.
        box = QCheckBox(text)
        box.setChecked(bool(checked))
        box.setToolTip(tip)
        box.setAccessibleDescription(tip)
        return box

    def help_row(self, widget, tip=None, stretch=0):
        tip = tip or widget.toolTip()
        widget.setToolTip(tip)
        cell = QWidget()
        row = QHBoxLayout(cell)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        row.addWidget(widget, stretch)
        mark = QLabel('?')
        mark.setObjectName('help')
        mark.setToolTip(tip)
        mark.setFixedSize(18, 18)
        mark.setAlignment(Qt.AlignmentFlag.AlignCenter)
        row.addWidget(mark)
        if not stretch:
            row.addStretch()
        return cell

    def build_settings(self):
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setSpacing(2)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(page)
        self.settings_page = scroll
        self.tabs.addTab(scroll, 'Configurações')
        hint = QLabel('As mudanças valem na hora. Passe o mouse no ? para ver o que cada opção faz.')
        hint.setObjectName('hint')
        hint.setWordWrap(True)
        lay.addWidget(hint)
        s = self.settings
        win = sys.platform == 'win32'
        form = self.section(lay, 'Microfone')
        self.mic = QComboBox()
        self.refresh_microphones()
        microphone_row = QHBoxLayout()
        microphone_row.addWidget(self.mic, 1)
        refresh_mic = QPushButton('Atualizar')
        refresh_mic.clicked.connect(self.refresh_microphones)
        microphone_row.addWidget(refresh_mic)
        form.addRow('Microfone', microphone_row)
        meter = QHBoxLayout()
        self.mic_meter = QProgressBar()
        self.mic_meter.setRange(0, 100)
        self.mic_meter.setValue(0)
        self.mic_meter.setTextVisible(False)
        meter.addWidget(self.mic_meter, 1)
        self.mic_test_button = QPushButton('Testar microfone')
        self.mic_test_button.clicked.connect(self.toggle_mic_test)
        meter.addWidget(self.mic_test_button)
        form.addRow('Nível', meter)
        self.mic_meter_note = QLabel('Fale para ver o nível. O teste dura até 15 s e nada é gravado.')
        self.mic_meter_note.setObjectName('hint')
        self.mic_meter_note.setWordWrap(True)
        form.addRow(self.mic_meter_note)
        self.mic.currentIndexChanged.connect(lambda *_: self.stop_mic_test())
        self.mute_box = self.opt(
            'Abaixar o som enquanto dito',
            'Vídeo, música ou qualquer som do computador fica bem mais baixo (20% do volume) enquanto você grava e volta sozinho ao volume de antes quando termina. Não mexe no som que já estava mudo e não age durante a gravação de reunião.',
            s.mute_while_dictating,
        )
        self.mute_box.setVisible(self.mudo.available)
        if self.mudo.available:
            form.addRow(self.help_row(self.mute_box))
        self.build_model_choice(lay)
        form = self.section(lay, 'Atalhos')
        self.shortcut = QLineEdit(s.hotkey)
        form.addRow(
            'Gravar ditado',
            self.help_row(
                self.shortcut,
                'Use F8 para evitar menus do aplicativo ou Ctrl + Alt esquerdo para manter o atalho clássico. Esc cancela.',
                1,
            ),
        )
        self.mode = QComboBox()
        self.mode.addItem('Segurar para gravar', 'hold')
        self.mode.addItem('Apertar para começar e terminar', 'toggle')
        self.mode.setCurrentIndex(self.mode.findData(s.recording_mode))
        form.addRow('Modo do atalho', self.mode)
        if win:
            self.handsfree = self.opt(
                'Mãos livres com Ctrl + Win',
                'Tocar Ctrl esquerdo + Win esquerdo começa a gravar; tocar de novo termina. Esc cancela.',
                s.handsfree_ctrl_win,
            )
            form.addRow(self.help_row(self.handsfree))
            self.mouse_box = self.opt(
                'Botões laterais do mouse',
                'Mouse 4: segure para falar. Mouse 5: liga e desliga. Enquanto ligado, eles deixam de voltar e avançar página no navegador.',
                s.mouse_buttons,
            )
            form.addRow(self.help_row(self.mouse_box))
            self.paste_shortcut = QLineEdit(s.paste_last_hotkey)
            form.addRow(
                'Colar último texto',
                self.help_row(self.paste_shortcut, 'Cola de novo o último ditado no campo em foco.', 1),
            )
            self.fix_box = self.opt(
                'Corrigir texto com Ctrl + Shift + Win',
                'Num campo de texto, toque Ctrl esquerdo + Shift esquerdo + Win esquerdo: corrige ortografia, acentos e pontuação do trecho selecionado (ou do campo inteiro). Às vezes troca uma palavra: confira. Ctrl + Z desfaz. Nunca aperta Enter. Precisa do pacote opcional de correção, que o INSTALAR.cmd oferece.',
                s.fix_text_enabled,
            )
            form.addRow(self.help_row(self.fix_box))
            if correcao.disponivel():
                self.fix_box.setText('Corrigir texto (pacote opcional)')
                self.fix_box.setEnabled(False)
        form = self.section(lay, 'Texto do ditado')
        self.auto = self.opt(
            'Colar sozinho no campo em foco',
            'Cola só no campo que estava em foco quando você começou a falar. Se o foco mudar, nada é colado.',
            s.auto_insert,
        )
        self.copy_fail = self.opt(
            'Copiar o ditado completo se a inserção falhar',
            'Inclui uma interrupção no meio da frase. A cópia substitui a área de transferência. Em campo protegido ou com privacidade desconhecida, o texto fica só no painel.',
            s.copy_on_fail,
        )
        self.commands = self.opt(
            'Pontuação falada',
            'Fale "vírgula", "ponto final", "nova linha", "novo parágrafo", "dois pontos", "aspas" e "parênteses". Ligado, não dá para ditar a palavra "vírgula" como texto.',
            s.spoken_commands,
        )
        self.enter_cmd = self.opt(
            'Enter por voz',
            'Terminar a fala com "aperte enter" aperta Enter depois de colar. Isso envia mensagens: use com cuidado.',
            s.press_enter_command,
        )
        self.filler = self.opt('Tirar hesitações', 'Remove só hum, ahn e ãh.', s.remove_fillers)
        self.clean = self.opt(
            'Ajuste leve do texto', 'Tratamento conservador do texto, sem reescrita por IA.', s.cleanup
        )
        self.whisper_box = self.opt(
            'Melhorar voz baixa',
            'Aumenta sozinho o volume de fala baixa ou sussurro antes de transcrever.',
            s.whisper_boost,
        )
        self.learn_edits = self.opt(
            'Aprender com minhas correções',
            'Depois de colar, acompanha o campo por 3 minutos. Palavra que você troca por outra parecida (nome que saiu errado, acento) vira correção automática a partir da 2ª vez. Frase reescrita não conta. Guarda só as palavras trocadas. Lista em Dicionário > Aprendido.',
            s.learn_from_edits,
        )
        for box in (
            self.auto,
            self.copy_fail,
            self.commands,
            self.enter_cmd,
            self.filler,
            self.clean,
            self.whisper_box,
            self.learn_edits,
        ):
            form.addRow(self.help_row(box))
        form = self.section(lay, 'Tela')
        self.indicator_box = self.opt(
            'Barrinha na borda da tela',
            'Mostra que o app está ativo. Arraste para mudar de lugar; clique para abrir.',
            s.indicator_enabled,
        )
        self.live_text = self.opt(
            'Mostrar o texto enquanto fala',
            'O texto aparece no HUD durante e depois da gravação.',
            s.show_live_text,
        )
        self.live_text.toggled.connect(self.set_live_text)
        self.live_field = self.opt(
            'Escrever no campo enquanto falo',
            'Experimental. Editores como o ChatGPT podem interromper a prévia. Para maior confiabilidade, deixe desligado e solte o atalho para inserir tudo. Quando ligado, o app lê o texto do campo em memória para conferir cada edição.',
            s.live_field,
        )
        self.live_field.toggled.connect(self.set_live_field)
        self.live_field.setVisible(win)
        self.startup = self.opt(
            'Abrir junto com o Windows', 'Fica na bandeja, pronto para ditar.', s.start_with_windows
        )
        self.startup.setVisible(win)
        for box in (self.indicator_box, self.live_text, self.live_field):
            form.addRow(self.help_row(box))
        if win:
            form.addRow(self.help_row(self.startup))
        self.build_appearance(lay)
        self.more_button = QToolButton()
        self.more_button.setObjectName('more')
        self.more_button.setText('▸  Avançado')
        self.more_button.setCheckable(True)
        lay.addWidget(self.more_button)
        self.advanced = QGroupBox('Avançado')
        adv = QFormLayout(self.advanced)
        adv.setVerticalSpacing(8)
        lay.addWidget(self.advanced)
        self.advanced.setVisible(False)
        self.more_button.toggled.connect(
            lambda on: (
                self.advanced.setVisible(on),
                self.more_button.setText(('▾' if on else '▸') + '  Avançado'),
            )
        )
        self.fuzzy = self.opt(
            'Dicionário: corrigir palavras parecidas',
            'Experimental. Só palavras longas e nunca palavras comuns.',
            s.dictionary_fuzzy,
        )
        self.learn = self.opt(
            'Dicionário: anotar grafias parecidas',
            'Jeitos parecidos com seus termos ficam em Dicionário > Termos > Grafias parecidas para você aprovar.',
            s.dictionary_learn,
        )
        for box in (self.fuzzy, self.learn):
            adv.addRow(self.help_row(box))
        lay.addStretch()
        # Salva sozinho: caixas e listas na hora; campos de texto ao sair deles.
        self.autosave = QTimer(self)
        self.autosave.setSingleShot(True)
        self.autosave.setInterval(500)
        self.autosave.timeout.connect(self.autosave_now)
        boxes = [
            self.auto,
            self.copy_fail,
            self.commands,
            self.enter_cmd,
            self.filler,
            self.clean,
            self.whisper_box,
            self.indicator_box,
            self.startup,
            self.fuzzy,
            self.learn,
            self.mute_box,
            self.learn_edits,
        ] + ([self.handsfree, self.mouse_box, self.fix_box] if win else [])
        for box in boxes:
            box.toggled.connect(self.settings_changed)
        for combo in (self.mic, self.mode, self.modelo_modo, self.device):
            combo.currentIndexChanged.connect(self.settings_changed)
        for edit in [self.shortcut, self.model_path] + ([self.paste_shortcut] if win else []):
            edit.editingFinished.connect(self.settings_changed)

    def build_model_choice(self, lay):
        form = self.section(lay, 'Como transcrever')
        s = self.settings
        self.modelo_modo = QComboBox()
        for key, label in modelos.MODOS.items():
            self.modelo_modo.addItem(label, key)
        self.modelo_modo.setCurrentIndex(self.modelo_modo.findData(s.modelo))
        form.addRow(
            'Usar',
            self.help_row(
                self.modelo_modo,
                'Na placa NVIDIA roda o modelo grande, mais rápido e com menos erros. No processador roda o modelo menor. O automático usa a placa quando ela existe e tem memória.',
                1,
            ),
        )
        self.modelo_uso = QLabel('')
        self.modelo_uso.setObjectName('hint')
        self.modelo_uso.setWordWrap(True)
        form.addRow(self.modelo_uso)
        folder = QHBoxLayout()
        self.model_path = QLineEdit()
        folder.addWidget(self.model_path, 1)
        b = QPushButton('Escolher')
        b.clicked.connect(self.choose_model_folder)
        folder.addWidget(b)
        self.model_folder_row = QWidget()
        self.model_folder_row.setLayout(folder)
        folder.setContentsMargins(0, 0, 0, 0)
        self.model_path.setToolTip('Pasta com um modelo Whisper no formato do faster-whisper (CTranslate2).')
        form.addRow('Pasta do modelo', self.model_folder_row)
        self.device = QComboBox()
        for key, label in (('cuda', 'Placa NVIDIA'), ('cpu', 'Processador')):
            self.device.addItem(label, key)
        form.addRow('Rodar em', self.device)
        self.model_form = form
        self.modelo_modo.currentIndexChanged.connect(lambda *_: self.show_manual_model())
        self.refresh_model_info()

    def show_manual_model(self):
        for row in (self.model_folder_row, self.device):
            self.model_form.setRowVisible(row, self.modelo_modo.currentData() == 'manual')

    def refresh_model_info(self):
        s = self.settings
        nome = modelos.nome_do_modelo(s.model_path)
        agora = (
            f'Agora: modelo {nome}, {"na placa NVIDIA" if s.device == "cuda" else "no processador"}.'
            if nome
            else ''
        )
        self.modelo_uso.setText((agora + ' ' + self.aviso_modelo).strip())
        for campo, valor in ((self.model_path, s.model_path), (self.device, s.device)):
            antes = campo.blockSignals(True)
            if campo is self.device:
                campo.setCurrentIndex(campo.findData(valor))
            else:
                campo.setText(valor)
            campo.blockSignals(antes)
        self.show_manual_model()

    def choose_model_folder(self):
        path = QFileDialog.getExistingDirectory(self, 'Pasta do modelo', self.model_path.text())
        if path:
            self.model_path.setText(path)
            self.settings_changed()

    def aviso_modelo_lido(self):
        try:
            new = dataclasses.replace(self.settings, aviso_lido=self.aviso_modelo)
            new.save()
            self.settings = new
        except Exception as exc:
            self.set_status('Não foi possível guardar a escolha: ' + str(exc))

    def settings_changed(self, *_):
        if hasattr(self, 'autosave'):
            self.autosave.start()

    def autosave_now(self):
        if self.closing:
            return
        if self.state != 'idle':
            self.autosave.start(1500)
            return
        self.save()

    def build_privacy(self):
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setSpacing(10)
        self.privacy_page = QScrollArea()
        self.privacy_page.setWidgetResizable(True)
        self.privacy_page.setWidget(page)
        self.history_tabs.addTab(self.privacy_page, 'Privacidade')
        text = QLabel(
            'A transcrição e a correção rodam neste computador, sem conta e sem serviço pago.\n\n'
            '•  Ditado: o áudio fica só na memória e some ao terminar.\n'
            '•  Reuniões: só grava depois do seu clique. O áudio fica na pasta privada do app e é apagado quando a transcrição termina, salvo se você pedir para guardar. Avise os participantes.\n'
            '•  Ata da reunião: um arquivo Markdown na pasta que você escolheu. As vozes que você nomeia ficam só neste computador, como números, sem áudio.\n'
            '•  Calibração da voz: as leituras ficam na pasta privada do app até você clicar em Apagar gravações.\n'
            '•  Internet: o app não usa. Quem baixa os modelos é o instalador, antes do primeiro uso.\n'
            '•  Teclado: o app olha as teclas só para reconhecer os atalhos e não anota o que você digita.\n'
            '•  Inserção no Windows: o app confere foco e proteção. Em editores Chromium, compara o texto do campo antes e depois da inserção, só em memória.\n'
            '•  Recuperação opcional: se a inserção falhar ou não for confirmada, o ditado completo substitui a área de transferência. Campos protegidos ou de privacidade desconhecida bloqueiam a cópia.\n'
            '•  Escrever no campo enquanto falo (opcional): lê o texto do campo só na memória, para conferir o cursor antes de cada ajuste, e não guarda nada.\n'
            '•  Aprender com minhas correções (opcional): depois de colar, lê o texto daquele campo por até 3 minutos, só neste computador, para comparar com o que você ditou. Guarda apenas as palavras trocadas.\n'
            '•  Campo de senha nunca é lido. As duas opções acima se desligam em Configurações.\n'
            '•  Correção (Ctrl + Shift + Win): lê o texto do campo só quando você aperta o atalho, corrige no computador e não guarda nada.'
        )
        text.setWordWrap(True)
        lay.addWidget(text)
        self.history = self.opt(
            'Guardar os ditados por 7 dias',
            'Texto original e final, até 200 itens, só neste computador.',
            self.settings.history_enabled,
        )
        lay.addWidget(self.help_row(self.history))
        self.metrics = self.opt(
            'Guardar números de uso',
            'Só contagens e tempos para a aba Estatísticas, sem áudio nem texto.',
            self.settings.metrics_enabled,
        )
        lay.addWidget(self.help_row(self.metrics))
        for box in (self.history, self.metrics):
            box.toggled.connect(self.settings_changed)
        row = QHBoxLayout()
        lay.addLayout(row)
        show = QPushButton('Ver ditados guardados')
        show.clicked.connect(self.show_history)
        row.addWidget(show)
        delete = QPushButton('Excluir histórico')
        delete.clicked.connect(self.delete_history)
        row.addWidget(delete)
        metrics = QPushButton('Excluir métricas')
        metrics.clicked.connect(self.delete_metrics)
        row.addWidget(metrics)
        row.addStretch()
        lay.addStretch()

    def toggle_mic_test(self):
        if self.meter_capture is not None:
            self.stop_mic_test()
            return
        if self.state != 'idle' or self.recorder.active or self.meeting_busy:
            self.mic_meter_note.setText('Finalize o ditado ou a reunião antes de testar o microfone.')
            return
        capture = InjectedCapture(self.test_wav) if self.test_wav else Capture()
        try:
            capture.start(self.mic.currentData() or '', 15)
        except Exception as exc:
            capture.abort()
            self.mic_meter_note.setText('Não foi possível testar o microfone: ' + str(exc))
            return
        self.meter_capture = capture
        self.meter_started = time.perf_counter()
        self.mic_test_button.setText('Parar teste')
        self.mic_meter_note.setText('Fale no microfone selecionado. O áudio deste teste será descartado.')

    def stop_mic_test(self):
        capture = self.meter_capture
        self.meter_capture = None
        if capture is not None:
            try:
                capture.abort()
            finally:
                self.mic_meter.setValue(0)
                self.mic_test_button.setText('Testar microfone')
                self.mic_meter_note.setText('Teste encerrado. Áudio descartado.')

    def mic_test_tick(self):
        if self.meter_capture is None:
            return
        if self.meter_capture.limit.is_set() or time.perf_counter() - self.meter_started >= 15:
            self.stop_mic_test()
            return
        self.mic_meter.setValue(round(100 * rms_level(self.meter_capture.level)))

    def hideEvent(self, event):
        # Prévia da barrinha só vale com as Configurações à vista; escondido, volta à aparência em uso.
        self.stop_mic_test()
        self.style_indicator(self.appearance())
        super().hideEvent(event)

    def showEvent(self, event):
        super().showEvent(event)
        if hasattr(self, 'hud_style'):
            self.style_indicator(self.pending_appearance())

    def warm_model(self):
        if self.closing:
            return
        self.engine_ready = False
        self.warm_cancel = threading.Event()
        cancelled = self.warm_cancel
        settings = dataclasses.replace(self.settings)
        self.update_buttons()
        self.set_status('Aquecendo o modelo local…')

        def run():
            try:
                prepare_audio_processing()
                result = self.engine.run(None, settings, cancelled, warm=True)
                if not cancelled.is_set():
                    self.bridge.warm.emit(result)
            except Cancelled:
                pass
            except Exception as exc:
                if not cancelled.is_set():
                    self.bridge.warm.emit({'error': str(exc)})

        self.warm_thread = threading.Thread(target=run, daemon=True)
        self.warm_thread.start()

    def use_processor(self):
        """A placa existe, mas não abriu: segue no processador em vez de deixar a pessoa sem ditado."""
        if self.settings.device != 'cuda' or self.settings.modelo == 'manual':
            return False
        escolha = modelos.sem_placa()
        if not escolha.pasta:
            return False
        new = dataclasses.replace(self.settings)
        new.usar(escolha)
        self.settings = new
        self.aviso_modelo = escolha.aviso
        self.token_counter = tokenizer_counter(new.model_path)
        self.refresh_model_info()
        self.engine.close()
        self.warm_model()
        return True

    def warm_completed(self, result):
        if self.closing or (result.get('error') and self.use_processor()):
            return
        self.engine_ready = not result.get('error')
        self.warm_result = result
        self.update_buttons()
        if self.state == 'idle' and not self.calibracao_dialog:
            self.set_status(
                ('Aquecimento falhou: ' + result['error'])
                if not self.engine_ready
                else (
                    self.settings_error
                    or 'Pronto. Atalho: ' + self.settings.hotkey + '. ' + self.native.error
                )
            )
        if (
            self.engine_ready
            and self.state == 'idle'
            and not self.settings_error
            and self.aviso_modelo
            and self.aviso_modelo != self.settings.aviso_lido
        ):
            self.painel.avisar_modelo(self.aviso_modelo)

    def calibrar_voz(self):
        if self.calibracao_dialog is not None:
            self.reveal()
            return
        if (
            self.closing
            or self.state != 'idle'
            or self.pending
            or self.capture_stopping
            or self.recorder.active
            or self.meeting_busy
            or self.fix_busy
        ):
            self.set_status('Conclua a tarefa atual antes de calibrar a voz.')
            return
        self.reveal()
        if self.settings.language not in ('pt', 'auto'):
            self.set_status('A calibração só funciona com o ditado em português.')
            return
        self.stop_mic_test()
        self.learn_finish()
        self.close_demo()
        self.rec_pill.clear()
        self.toggle_origin = (0.0, None)
        try:
            from .painel_calibracao import CalibracaoDialog

            sessao = calibracao.Calibracao(self.settings, self.dictionary, self.engine)
            factory = (lambda: InjectedCapture(self.test_wav)) if self.test_wav else Capture
            dialog = CalibracaoDialog(self, sessao, capture_factory=factory)
        except (ImportError, OSError, ValueError, RuntimeError):
            self.set_status(
                'Não foi possível abrir a calibração. Confira a instalação e o acesso à pasta local.'
            )
            return
        self.calibracao_dialog = dialog
        dialog.finished.connect(self.fim_calibracao)
        dialog.setWindowModality(Qt.WindowModality.ApplicationModal)
        self.set_status('Calibração aberta. Os atalhos de ditado estão em pausa.')
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()

    def fim_calibracao(self, *_):
        dialog, self.calibracao_dialog = self.calibracao_dialog, None
        if dialog is not None:
            dialog.deleteLater()
        if self.closing:
            return
        if self.sair_apos_calibracao:
            self.sair_apos_calibracao = False
            self.exit_app()
            return
        if (not self.engine.process or not self.engine.process.is_alive()) and not (
            self.warm_thread and self.warm_thread.is_alive()
        ):
            self.warm_model()
        else:
            ativo = calibracao.ler_perfil(self.settings) != calibracao.PADRAO
            self.set_status('Perfil pessoal em uso.' if ativo else 'Ditado com o ajuste padrão.')
        self.update_buttons()

    def exit_app(self):
        if getattr(self, 'calibracao_dialog', None):
            # Ao avaliar, o fechamento só termina depois de o motor devolver o controle.
            self.sair_apos_calibracao = True
            self.calibracao_dialog.reject()
            return
        self.closing = True
        self.close()

    def quit_request(self):
        if getattr(self, 'calibracao_dialog', None):
            return
        flag = home_dir() / 'sair.pedido'
        if not flag.exists():
            return
        # Nunca no meio de um ditado ou de uma reunião: espera ficar ocioso.
        if self.state != 'idle' or self.recorder.active or self.meeting_busy or self.capture_stopping:
            return
        try:
            flag.unlink()
        except OSError:
            return
        self.exit_app()

    def reveal(self):
        if getattr(self, 'calibracao_dialog', None):
            self.calibracao_dialog.showNormal()
            self.calibracao_dialog.raise_()
            self.calibracao_dialog.activateWindow()
            return
        self.setWindowState(self.windowState() & ~Qt.WindowState.WindowMinimized)
        self.show()
        self.raise_()
        self.activateWindow()

    def sync_status(self, *_):
        # Na aba Ditado a própria folha já mostra os estados normais do motor.
        msg = self.status.text()
        habitual = msg.startswith(
            (
                'Aquecendo o modelo local',
                'Gravando para revisar aqui.',
                'Processando localmente.',
                'Texto pronto para revisar e copiar.',
            )
        )
        if msg.startswith('Pronto. Atalho:') and not self.native.error:
            habitual = True
        self.status.setVisible(self.tabs.currentWidget() is not self.painel or not habitual)

    def set_status(self, text):
        self.status.setText(text)

    def update_buttons(self):
        pronto = self.state == 'idle' and not self.capture_stopping
        controles = (
            (self.start_button, pronto and self.engine_ready),
            (self.stop_button, self.state == 'recording'),
            (self.cancel_button, self.state != 'idle'),
            (self.retry, pronto and self.last_audio is not None),
        )
        # Dar foco à próxima ação antes de desabilitar a atual. Caso contrário
        # o Qt passa o foco ao primeiro botão da janela por conta própria.
        for botao, habilitar in controles:
            if habilitar:
                botao.setEnabled(True)
        self.painel.atualizar()
        for botao, habilitar in controles:
            if not habilitar:
                botao.setEnabled(False)

    def preview_start(self):
        self.begin(False)

    def on_press(self):
        if self.state == 'idle':
            self.begin(True)
            if self.state == 'recording':
                self.primary_hold = True
                self.lift_start()
        elif self.state == 'recording' and self.settings.recording_mode == 'toggle':
            self.stop()

    def on_release(self):
        if self.state == 'recording' and self.settings.recording_mode == 'hold':
            self.stop()

    def on_hold_down(self):
        if getattr(self, 'calibracao_dialog', None):
            return
        # Mouse 4: segurar sempre grava enquanto estiver apertado, qualquer que seja o modo do Ctrl+Alt.
        if self.state == 'idle':
            self.hold_origin = True
            self.begin(True)

    def on_hold_up(self):
        if self.state == 'recording' and getattr(self, 'hold_origin', False):
            self.hold_origin = False
            self.stop()

    def on_toggle_down(self):
        if getattr(self, 'calibracao_dialog', None):
            return
        # O destino é lido quando as teclas descem, antes de qualquer janela reagir ao Win.
        if self.state == 'idle' and self.settings.auto_insert:
            self.toggle_origin = (time.perf_counter(), self.native.focus())

    def on_toggle(self):
        if self.state == 'recording':
            self.stop()
            return
        if self.state != 'idle':
            return
        at, origin = self.toggle_origin
        self.toggle_origin = (0.0, None)
        self.begin(True, origin if time.perf_counter() - at < 3 else None)
        if self.state == 'recording':
            self.hold_origin = False
            self.set_status(
                'Gravando com as mãos livres. Toque Ctrl+Win'
                + (' ou o Mouse 5' if self.settings.mouse_buttons else '')
                + ' de novo para terminar; Esc cancela.'
            )

    def shortcut_help(self):
        from .painel_ditado import atalhos

        return atalhos(self.settings)

    def begin(self, insert, origin=None):
        if self.state != 'idle' or self.capture_stopping or getattr(self, 'calibracao_dialog', None):
            return
        if not self.engine_ready:
            self.set_status('Aguarde o aquecimento do modelo local.')
            return
        self.stop_mic_test()
        self.learn_finish()
        self.cancel_event = threading.Event()
        self.gate.start()
        self.origin = (
            (origin or self.native.focus())
            if insert and self.settings.auto_insert
            else Focus((), False, 'Gravação para revisão.')
        )
        # O editor do próprio painel já recebe a prévia e a versão final.
        # Escrever nele também pela UI Automation duplicaria o ditado.
        if sys.platform == 'win32' and self.origin.token[1:2] == (os.getpid(),):
            insert = False
            self.origin = Focus((), False, 'Gravação para revisão.')
        self.gate.tainted = not insert or not self.origin.editable
        self.review_only = not insert
        # Chromium pode demorar para publicar o editor ao receber o foco.
        self.origin_retry = bool(
            insert
            and self.settings.auto_insert
            and not self.origin.editable
            and self.origin.token
            and 'protegido' not in (self.origin.reason or '').lower()
        )
        self.next_origin_retry = 0.0
        self.focus_moved = False
        self.block_reason = ''
        self.live_typed = ''
        self.live_stop = False
        self.live_broken = False
        self.preview_from = 0.0
        self.preview_cuts = None
        self.composition = None
        self.primary_hold = False
        self.live_stats = {'live_updates': 0, 'live_route': 'fim', 'live_pauses': 0}
        self.preview = PhrasePreview() if self.live_field_on() or self.review_only else StreamingPreview()
        self.follow_display(self.origin if insert else None)
        self.origin_serial = self.native.start_watch() if not self.gate.tainted else None
        self.last_audio = None
        self.pending = False
        self.close_demo()
        try:
            self.capture.start(self.settings.microphone, self.settings.max_seconds)
            self.state = 'recording'
            self.record_started = time.perf_counter()
            self.hotkeys.enable_cancel(True) if self.hotkeys else None
            self.sound_off()
            self.prompt = self.prompt_text()
            self.preview.reset()
            self.preview_busy = False
            self.preview_session = self.gate.number
            self.next_preview = self.record_started + 0.6
            self.orb('listening')
            if self.review_only:
                self.set_status('Gravando para revisar aqui. Nenhum texto será enviado a outro aplicativo.')
            else:
                self.set_status(
                    'Gravando. ' + (self.origin.reason if self.gate.tainted else 'Destino validado.')
                )
            if not self.gate.tainted:
                self.open_composition()
        except Exception as exc:
            self.fail(self.gate.number, str(exc))
        self.update_buttons()

    def sound_off(self):
        # Reunião gravando usa o som do computador: nessa hora o mudo ficaria na ata, então não mexe.
        if self.settings.mute_while_dictating and not self.recorder.active and not self.sound_muted:
            self.sound_muted = True
            self.mudo.mute()

    def sound_back(self):
        if self.sound_muted:
            self.sound_muted = False
            self.mudo.restore()

    def orb(self, state, message=''):
        # O orbe nunca decide o fluxo: transição impossível só é ignorada.
        o = self.overlay
        try:
            if not o.can_enter(state):
                if state == 'hidden':
                    return
                o.set_state('hidden')
                if not o.can_enter(state):
                    return
            o.set_state(state, message)
        except Exception:
            pass

    def prompt_text(self):
        if not self.settings.use_vocabulary:
            return ''
        try:
            return self.dictionary.hint(count_tokens=self.token_counter)
        except Exception:
            return ''

    def sync_live_text_controls(self):
        for control in (self.live_text, self.live_text_action):
            blocked = control.blockSignals(True)
            control.setChecked(self.settings.show_live_text)
            control.blockSignals(blocked)

    def set_live_text(self, enabled):
        try:
            new = dataclasses.replace(self.settings, show_live_text=bool(enabled))
            new.save()
            self.settings = new
        except Exception as exc:
            self.sync_live_text_controls()
            self.set_status('Transcrição ao vivo não alterada: ' + str(exc))
            return
        # Invalida respostas antigas sem cancelar o ditado ou recarregar o modelo.
        if not self.live_field_on() and not self.review_only:
            self.preview_seq += 1
            self.preview_busy = False
            self.preview.reset()
            self.preview_from = 0.0
            self.next_preview = 0.0
        self.overlay.set_preview('', '')
        self.overlay.set_show_live_text(new.show_live_text)
        self.sync_live_text_controls()
        self.hud_preview.overlay.set_show_live_text(new.show_live_text)
        if self.demo is not None:
            self.demo.overlay.set_show_live_text(new.show_live_text)
        self.set_status(
            'Texto do ditado '
            + ('ativado.' if new.show_live_text else 'desativado. A animação continua ativa.')
        )

    def preview_interval(self):
        """Tempo entre o começo de duas prévias.

        O texto final espera a prévia que estiver em andamento. No processador ela é lenta: rodando
        sem parar, atrasaria quase toda entrega e ocuparia o computador durante a fala inteira.
        """
        shortest = 0.4 if self.live_field_on() else 0.6
        if self.settings.device == 'cuda' or not self.preview_seconds:
            return shortest
        return max(shortest, 3 * self.preview_seconds[-1])

    def schedule_preview(self):
        if (
            self.preview_busy
            or self.state != 'recording'
            or not self.wants_preview()
            or not self.engine_ready
        ):
            return
        # A janela começa no último corte confirmado (preview_cut); sem corte, desliza nos últimos 28 s.
        audio, start = self.capture.tail(28)
        since = getattr(self, 'preview_from', 0.0)
        if start < since:
            audio = audio[int(round((since - start) * 16000)) :]
            start = since
        if len(audio) < 9600:
            return
        self.preview_busy = True
        self.preview_seq += 1
        number, seq = self.gate.number, self.preview_seq
        settings = dataclasses.replace(self.settings)
        prompt = self.prompt
        settings.live_field = isinstance(self.preview, PhrasePreview)

        def run():
            t = time.perf_counter()
            try:
                result = self.engine.run(audio, settings, None, partial=True, prompt=prompt)
            except Exception:
                result = None
            text = None if result is None else result.get('text', '')
            if result is not None and not result.get('silence'):
                self.preview_seconds.append(time.perf_counter() - t)
            extra = (
                None if result is None else (seq, result.get('cuts'), len(audio) / 16000, result.get('pause'))
            )
            self.bridge.partial.emit(number, seq, start, (text, extra))

        threading.Thread(target=run, daemon=True).start()

    def partial_done(self, number, seq, start, text):
        if seq == self.preview_seq:
            self.preview_busy = False
        # Resposta atrasada (soltou, cancelou ou outra sessão) não mexe em nada.
        if (
            self.closing
            or not self.wants_preview()
            or seq != self.preview_seq
            or number != self.preview_session
            or not self.gate.accepts(number)
            or self.state != 'recording'
        ):
            return
        if isinstance(text, tuple):
            text, self.preview_cuts = text
        if text is None:
            return
        pause = (
            self.preview_cuts[3]
            if self.preview_cuts and len(self.preview_cuts) > 3 and self.preview_cuts[0] == seq
            else None
        )
        try:
            if isinstance(self.preview, PhrasePreview):
                self.preview.feed(text, window_start=start, pause=pause)
                if pause and self.preview.start > start:
                    self.preview_from = self.preview.start
                    self.live_stats['live_pauses'] += 1
            else:
                self.preview.feed(text, window_start=start)
        except ValueError:
            return
        if not pause:
            self.preview_cut(seq, start, text)
        # Prévia passa pela mesma limpeza e pelo mesmo dicionário do final: o que se lê é o que vai entrar.
        fix = lambda x: (
            self.dictionary.correct(
                clean_text(x, self.settings)[0], fuzzy=self.settings.dictionary_fuzzy, count=False
            )[0]
            if x
            else x
        )
        if isinstance(self.preview, PhrasePreview):
            # Tratar a frase inteira para não capitalizar a hipótese no meio
            # de uma frase nem separar expressões do dicionário.
            full = fix((self.preview.stable + ' ' + self.preview.tentative).strip())
            n = len(self.preview.stable.split())
            if not self.preview.tentative:
                stable, tentative = full, ''
            else:
                words = full.split()
                stable, tentative = ' '.join(words[:n]), ' '.join(words[n:])
        else:
            stable, tentative = fix(self.preview.stable), fix(self.preview.tentative)
        if self.settings.show_live_text:
            self.overlay.set_preview(stable, tentative)
        if self.review_only:
            self.dictation_preview(stable, tentative)
        self.live_type(stable, tentative)

    def preview_cut(self, seq, start, text):
        # Fala longa: a janela só avança para o fim de um segmento cujas palavras já estão todas
        # confirmadas. Deslizando a cada prévia, o texto pararia de crescer depois de 20 s.
        got = getattr(self, 'preview_cuts', None)
        if not got or got[0] != seq:
            return
        if isinstance(self.preview, PhrasePreview) and self.preview.start != start:
            return
        best = cut_point(got[1], got[2], text, self.preview.in_window)
        if best and self.preview.cut(best[1], start + best[0]):
            self.preview_from = start + best[0]

    def live_field_on(self):
        return bool(
            self.settings.live_field and self.settings.auto_insert and not getattr(self, 'review_only', True)
        )

    def wants_preview(self):
        return self.settings.show_live_text or self.live_field_on() or self.review_only

    def sync_live_field_controls(self):
        for control in (self.live_field, self.live_field_action):
            blocked = control.blockSignals(True)
            control.setChecked(self.settings.live_field)
            control.blockSignals(blocked)

    def set_live_field(self, enabled):
        if self.state != 'idle':
            self.sync_live_field_controls()
            self.set_status('Conclua o ditado antes de alterar a escrita ao vivo.')
            return
        try:
            new = dataclasses.replace(self.settings, live_field=bool(enabled))
            new.save()
            self.settings = new
        except Exception as exc:
            self.sync_live_field_controls()
            self.set_status('Texto no campo não alterado: ' + str(exc))
            return
        self.sync_live_field_controls()
        self.update_buttons()
        self.set_status(
            'Texto no campo enquanto fala '
            + (
                'ativado. Use o atalho de ditado ou os botões habilitados do mouse.'
                if new.live_field
                else 'desativado. O texto entra só no fim.'
            )
        )

    def lift_start(self):
        # O atalho segue os dedos. Para o editor Ctrl e Alt ficam soltos até o fim.
        if (
            getattr(self, 'lift_keys', None) is not None
            or self.state != 'recording'
            or sys.platform != 'win32'
            or not self.hotkeys
        ):
            return
        if self.settings.recording_mode != 'hold' or not getattr(self.hotkeys, 'modifier_only', False):
            return
        if not self.live_field_on() or self.gate.tainted or self.composition is None:
            return
        try:
            keys = PhysicalKeys()
            if not keys.start():
                return
        except Exception:
            return
        self.lift_keys = keys
        self.native.keys = keys
        self.hotkeys.physical = keys
        try:
            self.native.release_dictation_keys()
        except Exception:
            self.lift_end()

    def lift_end(self):
        keys, self.lift_keys = getattr(self, 'lift_keys', None), None
        if keys is None:
            return
        self.native.keys = None
        if self.hotkeys is not None:
            self.hotkeys.physical = None
        try:
            keys.stop()
        except Exception:
            pass

    def open_composition(self):
        if not self.live_field_on() or self.composition is not None or self.live_stop:
            return
        try:
            if not self.native.live_capable(self.origin):
                raise SemIntervalo()
            self.composition = self.native.composicao(self.origin)
            self.live_stats['live_route'] = (
                'edit' if isinstance(self.composition.editor, EditorWin32) else 'uia'
            )
            self.set_status('Ao vivo no campo. Esc cancela o ditado.')
        except CampoAlterado:
            self.interrupt_composition()
        except SemIntervalo:
            self.live_stop = True
            self.live_stats['live_route'] = 'sem_intervalo'
            self.set_status('Este campo não informa a posição do cursor. Inserção única ao concluir.')
        except Exception:
            self.interrupt_composition()

    def interrupt_composition(self, motivo='abertura'):
        self.live_stats.setdefault('live_stop', motivo)
        if self.underline:
            self.underline.hide()
        self.live_stop = self.live_broken = self.gate.tainted = True
        self.block_reason = 'campo_alterado'
        self.set_status('A escrita parou para preservar o campo. Revise a transcrição na aba Ditado.')

    def live_type(self, stable, tentative=''):
        if self.live_stop or self.composition is None or not self.live_field_on() or self.gate.tainted:
            return
        if self.native.modifiers_down() and not (self.lift_keys is not None and self.native.can_lift()):
            return
        proposta = (stable + ' ' + tentative).strip()
        if not proposta or self.live_typed.startswith(proposta):
            if not tentative and self.underline:
                self.underline.hide()
            return
        try:
            self.composition.atualizar(
                proposta, lambda: self.state == 'recording' and self.gate.active and not self.gate.tainted
            )
            self.live_typed = proposta
            self.live_stats['live_updates'] += 1
            self.live_stats.setdefault(
                'live_first_ms', round((time.perf_counter() - self.record_started) * 1000)
            )
        except Exception as exc:
            self.interrupt_composition(self.composition.diagnostico(exc))
            return
        try:
            if not tentative:
                if self.underline:
                    self.underline.hide()
                return
            area = EditorAcessivel(self.native, self.origin).posicao(tentative)
            if area:
                if self.underline is None:
                    self.underline = Sublinhado()
                self.underline.posicionar(area)
        except Exception:
            # A indicação visual é opcional e não pode interromper o ditado.
            if self.underline:
                self.underline.hide()

    def live_finish(self):
        if self.live_broken or self.composition is None:
            raise CampoAlterado()
        return self.composition.atualizar(
            self.text, lambda: self.gate.active and not self.gate.tainted, final=True
        )

    def insert_final(self):
        if self.composition is not None or self.live_broken:
            return self.live_finish()

        def permitido():
            return self.gate.active and not self.gate.tainted

        if sys.platform == 'win32' and '/Chrome/' in self.origin.kind and not self.origin.privacy_unknown:
            return EditorAcessivel(self.native, self.origin).inserir_final(self.text, permitido)
        return self.native.insert(self.text, self.origin, permitido)

    def live_erase(self):
        if self.underline:
            self.underline.hide()
        session = self.composition
        self.composition = None
        self.live_typed = ''
        if session is None or not session.tentou_escrever:
            return True
        try:
            session.atualizar('', lambda: self.gate.active and not self.gate.tainted, final=True)
            return True
        except Exception:
            self.live_broken = True
            return False

    def make_indicator(self):
        self.indicator = EdgeIndicator(self.settings.indicator_side, self.settings.indicator_position)
        self.indicator.clicked.connect(self.reveal)
        self.indicator.menu.connect(lambda pos: self.tray.contextMenu().popup(pos))
        self.indicator.moved.connect(self.indicator_moved)
        self.style_indicator(self.appearance())
        self.follow_display()
        self.sync_docked_indicator()

    def style_indicator(self, a):
        # A barrinha mostra o modelo e a cor do HUD (a escolhida nas caixas serve de prévia).
        if getattr(self, 'indicator', None) is not None:
            self.indicator.configure(
                style=a['style'],
                colors=resolve_palette(a['palette'], a['color'], a['visual']),
                dica='Voz Local ativo. Clique para abrir.\n' + self.shortcut_help(),
            )

    def sync_indicator(self):
        if self.settings.indicator_enabled and self.indicator is None:
            self.make_indicator()
        elif not self.settings.indicator_enabled and self.indicator is not None:
            self.indicator.close()
            self.indicator = None
        self.style_indicator(self.pending_appearance())
        self.sync_docked_indicator()

    def sync_docked_indicator(self, *_):
        if self.closing:
            return
        if self.indicator is not None:
            self.overlay.set_dock(self.indicator.side, self.indicator.anchor_global())
            busy = (self.overlay.position == 'indicador' and self.overlay.state != 'hidden') or bool(
                self.demo
                and self.demo.overlay.position == 'indicador'
                and self.demo.overlay.state != 'hidden'
            )
            self.indicator.setVisible(not busy and not self.test_wav)
        else:
            self.overlay.set_dock(self.settings.indicator_side)

    def follow_display(self, origin=None):
        screen = screen_for_destination(self.native, origin)
        if self.indicator is not None:
            self.indicator.set_target_screen(screen)
        self.overlay.set_target_screen(screen)
        self.sync_docked_indicator()

    def indicator_moved(self, side, position):
        try:
            new = dataclasses.replace(self.settings, indicator_side=side, indicator_position=position)
            new.save()
            self.settings = new
        except Exception as exc:
            self.set_status('Posição do indicador não salva: ' + str(exc))
        self.sync_docked_indicator()

    def copy_last(self):
        text = self.text_box.toPlainText() or self.text
        if text:
            self.app.clipboard().setText(text)
            self.set_status('Último texto copiado para a área de transferência.')
        else:
            self.set_status('Ainda não há texto para copiar.')

    def tick(self):
        if getattr(self, 'calibracao_dialog', None):
            return
        self.mic_test_tick()
        now = time.perf_counter()
        if self.learn_watch and now >= self.learn_watch['next']:
            self.learn_check(now)
        if now >= getattr(self, 'next_display_probe', 0):
            self.next_display_probe = now + 0.25
            self.follow_display(self.origin if self.state in ('recording', 'processing') else None)
        if self.indicator is not None:
            self.indicator.set_state(
                'recording'
                if self.state == 'recording'
                else 'processing'
                if self.state == 'processing'
                else 'meeting'
                if self.recorder.active
                else 'idle'
            )
            self.sync_docked_indicator()
        if (
            self.state == 'recording'
            and getattr(self, 'origin_retry', False)
            and now >= self.next_origin_retry
        ):
            self.next_origin_retry = now + 0.25
            self.retry_origin()
        # Evento de foco não bloqueia sozinho: Chrome, Electron e a bandeja disparam foco sem a
        # pessoa sair do campo. Ele só obriga a reconferir o campo exato antes de colar.
        if self.state in ('recording', 'processing') and not self.gate.tainted:
            serial = self.native.serial()
            if serial != self.origin_serial:
                self.focus_moved = True
                if self.composition is not None and self.native.focus() != self.origin:
                    self.interrupt_composition('evento_foco')
                self.origin_serial = serial
        # Vigia do volume: fora da gravação o som nunca fica baixo por conta do app,
        # qualquer que seja o caminho que encerrou o ditado.
        if self.sound_muted and self.state != 'recording':
            self.sound_back()
        if self.state == 'recording':
            now = time.perf_counter()
            elapsed = now - self.record_started
            if now >= self.next_preview:
                self.next_preview = now + self.preview_interval()
                self.schedule_preview()
            if self.capture.limit.is_set() or elapsed >= self.settings.max_seconds:
                self.stop()
        if self.pending:
            self.deliver()
        if self.recorder.active and not getattr(self, 'meeting_stopping', False):
            self.meeting_tick()
        else:
            # Gravador fechado ou parando: selo de gravação ou de pergunta não pode sobrar na tela.
            if self.rec_pill.mode in ('recording', 'asking'):
                self.pill_key = None
                self.rec_pill.clear()
            if not self.recorder.active:
                self.call_tick(now)
        if now >= getattr(self, 'next_quit_check', 0):
            self.next_quit_check = now + 1.0
            self.quit_request()

    def retry_origin(self):
        # Uma troca de campo tardia, mesmo dentro da mesma janela, não pode
        # converter uma gravação sem destino em permissão para digitar.
        if time.perf_counter() - self.record_started > 1.25:
            self.origin_retry = False
            return
        found = self.native.focus()
        if found.token[:1] != self.origin.token[:1] or 'protegido' in (found.reason or '').lower():
            self.origin_retry = False
            self.block_reason = 'foco_mudou'
            if 'protegido' in (found.reason or '').lower():
                self.origin = found
            return
        if found.editable and found.token[:1] == self.origin.token[:1]:
            self.origin = found
            self.origin_retry = False
            self.gate.tainted = False
            self.origin_serial = self.native.start_watch()
            self.set_status('Gravando. Destino validado.')
            self.open_composition()
            if self.primary_hold:
                self.lift_start()

    def stop(self):
        if self.state != 'recording':
            return
        if self.underline:
            self.underline.hide()
        self.primary_hold = False
        self.lift_end()
        if getattr(self, 'origin_retry', False):
            self.retry_origin()
            self.origin_retry = False
        self.state = 'processing'
        self.start_process = time.perf_counter()
        self.capture_stopping = True
        self.sound_back()
        self.orb('processing')
        self.set_status('Processando localmente.')
        self.update_buttons()
        number = self.gate.number
        capture = self.capture

        # Fechar o dispositivo e converter o áudio não podem bloquear a animação.
        def finish():
            try:
                result = {'audio': capture.stop(), 'overflow': capture.overflow}
            except Exception as exc:
                result = {'error': str(exc)}
            if not self.closing:
                self.bridge.captured.emit(number, result)

        self.capture_thread = threading.Thread(target=finish, daemon=True)
        self.capture_thread.start()

    def capture_completed(self, number, result):
        self.capture_stopping = False
        self.update_buttons()
        if self.closing or not self.gate.accepts(number) or self.state != 'processing':
            return
        if 'error' in result:
            self.fail(number, 'Falha ao finalizar captura: ' + result['error'])
            return
        self.last_audio = result['audio']
        if result['overflow'] and not self.test_wav:
            self.gate.tainted = True
            self.block_reason = 'estouro'
        self.process()

    def process(self):
        if self.state != 'processing':
            self.start_process = time.perf_counter()
        self.state = 'processing'
        self.pending = False
        number = self.gate.number
        if self.gate.number == self.preview_session:
            self.overlay.set_preview((self.preview.stable + ' ' + self.preview.tentative).strip(), '')
        if self.overlay.state != 'processing':
            self.orb('processing')
        self.set_status('Processando localmente.')
        self.update_buttons()
        settings = dataclasses.replace(self.settings)
        prompt = self.prompt if self.gate.number == self.preview_session else self.prompt_text()
        audio = self.last_audio
        cancelled = self.cancel_event

        def run():
            try:
                perfil = calibracao.ler_perfil(settings)
                result = calibracao.ditar(
                    self.engine,
                    audio,
                    settings,
                    cancelled,
                    prompt,
                    perfil,
                    getattr(self, 'token_counter', None),
                )
                result['audio_seconds'] = len(audio) / 16000
                if not cancelled.is_set():
                    self.bridge.result.emit(number, result)
            except Cancelled:
                pass
            except Exception as exc:
                if not cancelled.is_set():
                    self.bridge.failed.emit(number, str(exc))

        threading.Thread(target=run, daemon=True).start()

    def done(self, number, result):
        if self.closing or not self.gate.accepts(number):
            return
        if self.review_only:
            self.dictation_preview('', '')
        self.raw = result['text']
        snippet = match_snippet(self.raw, self.settings.snippets)
        if snippet:
            self.text = snippet[1]
            changes = ['Atalho de texto: ' + snippet[0]]
            result['cleanup_seconds'] = 0.0
        else:
            t = time.perf_counter()
            self.text, changes = clean_text(self.raw, self.settings)
            # Dicionário vale com ou sem o tratamento geral; só grafias cadastradas e o próprio termo.
            self.text, fixed = self.dictionary.correct(
                self.text, fuzzy=self.settings.dictionary_fuzzy, count=False
            )
            result['cleanup_seconds'] = time.perf_counter() - t
            if fixed:
                changes = changes + [
                    'Dicionário: '
                    + ', '.join(a + ' → ' + b for a, b in fixed[:4])
                    + (' …' if len(fixed) > 4 else '')
                ]
        self.press_enter = False
        if self.settings.press_enter_command and not snippet:
            self.text, self.press_enter = strip_enter_command(self.text)
            if self.press_enter:
                changes = changes + ['Enter por voz: será apertado após inserir']
        self.suggest_bar.hide()
        self.suggested = []
        if self.text:
            self.raw_box.setPlainText(self.raw)
            self.text_box.setPlainText(self.text)
            self.detail.setText(' · '.join(changes) if changes else '')
        self.last_metrics = result
        self.pending = True
        self.deadline = time.perf_counter() + 2.0
        if self.native.modifiers_down():
            self.set_status('Solte as teclas modificadoras para concluir com segurança.')
        else:
            self.deliver()

    # Aprendizado pelas edições, só para quem ligou a opção: depois de colar, lê o mesmo campo por
    # alguns minutos. Quando a pessoa sai do campo, envia a mensagem ou o tempo acaba, compara o que
    # foi colado com a última leitura e ensina ao dicionário só as trocas de palavra parecida.
    def learn_start(self):
        self.learn_watch = None
        if (
            not self.settings.learn_from_edits
            or getattr(self, 'press_enter', False)
            or not self.text
            or not self.origin.token
        ):
            return
        now = time.perf_counter()
        self.learn_watch = {
            'origin': self.origin,
            'text': self.text,
            'until': now + LEARN_SECONDS,
            'next': now + LEARN_EVERY,
            'last': None,
            'misses': 0,
        }

    def learn_check(self, now):
        w = self.learn_watch
        w['next'] = now + LEARN_EVERY
        if now > w['until'] or self.state != 'idle':
            self.learn_finish()
            return
        try:
            field, _ = self.native.read_field(w['origin'], whole=True)
        except Exception:
            self.learn_finish()
            return
        if aprendizado.locate(w['text'], field)[2] >= aprendizado.MATCH_MIN:
            w['last'] = field
            w['misses'] = 0
        else:
            # Ditado sumiu do campo (mensagem enviada ou campo limpo); no começo, o campo pode ainda não ter atualizado.
            w['misses'] += 1
            if w['last'] is not None or w['misses'] >= 3:
                self.learn_finish()

    def learn_finish(self):
        w, self.learn_watch = self.learn_watch, None
        if not w or not w['last']:
            return
        try:
            learned = self.learner.observe(w['text'], w['last'])
        except Exception:
            return
        if learned:
            self.set_status(
                'Aprendi com sua correção: '
                + ', '.join(f'{x["old"]} → {x["new"]}' for x in learned)
                + '. Dá para desfazer em Dicionário > Aprendido.'
            )
            self.refresh_dictionary()
        elif hasattr(self, 'learned_button'):
            self.refresh_learned_button()

    def deliver(self):
        if not self.pending:
            return
        if self.native.modifiers_down():
            if time.perf_counter() < self.deadline:
                return
            if not self.gate.tainted:
                self.block_reason = 'modificador'
            self.gate.tainted = True
        self.pending = False
        count = 0
        outcome = 'review'
        pode_ter_trecho = bool(self.live_typed or self.live_broken)
        if self.text and not self.review_only and self.settings.auto_insert and not self.block_reason:
            if not self.origin.editable:
                self.block_reason = 'sem_campo'
            elif (
                not self.gate.tainted
                and getattr(self, 'focus_moved', False)
                and self.native.focus() != self.origin
            ):
                self.gate.tainted = True
                self.block_reason = 'foco_mudou'
        try:
            if not self.text:
                msg = 'Nenhuma fala reconhecida. Nada foi inserido.'
                outcome = 'empty'
                if not self.live_erase():
                    msg = 'Não foi possível retirar a prévia. Confira o campo.'
                    outcome = 'blocked'
                    pode_ter_trecho = True
            elif self.settings.auto_insert and not self.gate.tainted and self.gate.active:
                count = self.insert_final()
                msg = 'Texto enviado ao campo validado. Confira o resultado antes de enviar.'
                outcome = 'injected'
                if getattr(self, 'press_enter', False):
                    try:
                        self.native.press_enter(
                            self.origin, lambda: self.gate.active and not self.gate.tainted
                        )
                        msg = 'Texto inserido e Enter apertado por comando de voz.'
                    except Exception as exc:
                        msg = 'Texto inserido, mas o Enter não foi apertado: ' + str(exc)
            else:
                msg = 'Texto pronto para revisar e copiar.'
                if self.gate.tainted and not self.review_only and self.settings.auto_insert:
                    msg += ' A inserção foi bloqueada por segurança.'
                if self.live_typed:
                    msg += ' O que já tinha entrado ao vivo ficou no campo sem a correção final.'
        except CampoAlterado as exc:
            if self.composition is not None:
                self.live_stats.setdefault('live_stop', 'final_' + self.composition.diagnostico(exc))
            msg = 'O campo ou o cursor mudou. Confira o que entrou antes de continuar.'
            outcome = 'blocked'
            self.block_reason = 'campo_alterado'
            pode_ter_trecho = True
        except PartialInsertion as exc:
            msg = str(exc)
            count = exc.count
            outcome = 'partial'
            self.block_reason = 'parcial'
            pode_ter_trecho = pode_ter_trecho or count > 0
        except (UnconfirmedInsertion, SemConfirmacaoFinal) as exc:
            msg = str(exc)
            count = getattr(exc, 'count', 0)
            outcome = 'partial'
            self.block_reason = 'sem_confirmacao'
            pode_ter_trecho = True
        except (PermissionError, ValueError) as exc:
            msg = str(exc)
            outcome = 'blocked'
            self.block_reason = 'insercao_' + type(exc).__name__
        except Exception:
            msg = 'O destino não confirmou a inserção. Confira o campo.'
            outcome = 'blocked'
            self.block_reason = 'sem_confirmacao'
            pode_ter_trecho = True
        # Separar o risco de duplicação no campo da recuperação no Ctrl+V.
        # Fazer a cópia antes de estatísticas e histórico e só para ditado externo.
        recuperado = bool(
            outcome in ('partial', 'blocked', 'review')
            and self.text
            and not self.review_only
            and self.settings.auto_insert
            and self.recover_dictation()
        )
        self.last_metrics.update(
            total_seconds=time.perf_counter() - self.start_process,
            inserted_chars=count,
            outcome=outcome,
            block=self.block_reason,
            campo=self.origin.kind,
        )
        if self.gate.number == self.preview_session:
            self.last_metrics.update(self.live_stats)
        self.block_reason = ''
        self.live_typed = ''
        self.composition = None
        self.live_broken = False
        try:
            self.store.add(self.raw, self.text, self.last_metrics, self.settings)
        except Exception:
            self.detail.setText('O resultado está disponível, mas não foi possível salvar os dados locais.')
        self.refresh_stats()
        if self.text:
            self.recent.insert(0, {'at': dt.datetime.now(dt.timezone.utc).isoformat(), 'text': self.text})
            del self.recent[20:]
            self.refresh_history()
        self.native.stop_watch()
        self.gate.active = False
        self.state = 'idle'
        self.hotkeys.enable_cancel(False) if self.hotkeys else None
        if outcome == 'injected':
            self.overlay.set_final(self.text)
            self.orb('done', 'Inserido')
            self.learn_start()
        elif outcome == 'empty':
            self.orb('done', 'Nenhuma fala reconhecida')
        elif outcome == 'review' and (self.review_only or not self.settings.auto_insert):
            self.orb('done', 'Pronto para revisar')
        elif pode_ter_trecho:
            if outcome == 'review':
                msg = 'A prévia foi interrompida.'
            if recuperado:
                msg += ' Ditado completo no Ctrl+V. Confira o trecho que já entrou antes de colar.'
            elif self.text:
                msg += ' Texto completo na aba Ditado.'
            self.orb('error', msg)
        elif recuperado:
            why = (
                'Não encontrei campo de texto para colar.'
                if not self.origin.editable
                else (
                    'A colagem foi interrompida no meio.'
                    if outcome == 'partial'
                    else 'O foco mudou antes de colar.'
                )
            )
            self.orb('notice', why + ' Texto copiado: cole com Ctrl+V.')
            msg = why + ' O texto foi copiado para a área de transferência.'
        else:
            self.orb(
                'error',
                ('Inserção bloqueada: ' if outcome == 'review' else '')
                + (msg if outcome != 'review' else 'o foco mudou ou o campo não foi validado.')
                + ' Texto disponível para copiar.',
            )
        if self.text:
            final = self.text
            learn = self.settings.dictionary_learn

            def count_and_learn():
                self.dictionary.correct(final, count=True)
                # Só anota grafia parecida com termo cadastrado; vira grafia quando a pessoa aprova.
                if learn:
                    try:
                        self.dictionary.record_near_misses(final)
                    except Exception:
                        pass

            self.count_thread = threading.Thread(target=count_and_learn, daemon=True)
            self.count_thread.start()
        self.set_status(msg)
        self.update_buttons()

    def fail(self, number, error):
        if not self.gate.accepts(number):
            return
        if self.review_only:
            self.dictation_preview('', '')
        cleared = self.live_erase()
        self.live_broken = self.primary_hold = False
        self.lift_end()
        self.sound_back()
        self.capture.abort()
        self.native.stop_watch()
        self.state = 'idle'
        self.pending = False
        self.gate.active = False
        self.orb('error', 'Falha local: ' + error[:90])
        self.hotkeys.enable_cancel(False) if self.hotkeys else None
        recovery = (
            'Use Tentar novamente para transcrever o áudio.'
            if self.last_audio is not None
            else 'Você pode iniciar outro ditado.'
        )
        self.set_status(
            'Falha local: ' + error + '. ' + recovery + ('' if cleared else ' Confira a prévia no campo.')
        )
        self.update_buttons()

    def cancel(self):
        if self.state == 'idle':
            return
        processing = self.state == 'processing'
        if self.review_only:
            self.dictation_preview('', '')
        cleared = self.live_erase()
        self.lift_end()
        self.live_broken = self.primary_hold = False
        self.cancel_event.set()
        self.native.stop_watch()
        self.gate.cancel()
        self.sound_back()
        if not self.capture_stopping:
            self.capture.abort()
        self.pending = False
        self.last_audio = None
        self.preview_busy = False
        self.state = 'idle'
        self.orb('cancelled')
        self.hotkeys.enable_cancel(False) if self.hotkeys else None
        self.set_status('Cancelado. Áudio descartado e resultados tardios bloqueados.')
        if not cleared:
            self.set_status('Cancelado. O campo mudou, confira a prévia que ficou no destino.')
            self.orb('error', 'Confira a prévia no campo.')
        # Só o final em curso exige derrubar o worker; Esc durante a fala mantém o modelo quente.
        if processing and not self.capture_stopping:
            self.engine.close()
            self.engine_ready = False
            QTimer.singleShot(0, self.warm_model)
        self.update_buttons()

    def retry_audio(self):
        if self.state != 'idle' or self.last_audio is None:
            return
        self.gate.start()
        self.gate.tainted = True
        self.review_only = True
        self.cancel_event = threading.Event()
        self.process()

    def copy(self):
        text = self.text_box.toPlainText()
        if not text.strip():
            self.set_status('Ainda não há texto para copiar.')
            return
        self.app.clipboard().setText(text)
        self.set_status('Texto copiado por sua ação. O clipboard anterior foi substituído.')
        self.offer_suggestions(False)

    def offer_suggestions(self, explicit):
        edited = self.text_box.toPlainText()
        self.suggested = (
            self.dictionary.suggestions(self.text, edited) if self.text and edited != self.text else []
        )
        if not self.suggested:
            self.suggest_bar.hide()
            if explicit:
                self.set_status(
                    'Nenhum termo novo nas suas correções. Corrija o texto final acima e tente de novo.'
                )
            return
        self.show_suggestion()

    def show_suggestion(self):
        if not self.suggested:
            self.suggest_bar.hide()
            return
        self.suggest_label.setText('✨ ' + self.suggested[0].label)
        self.suggest_bar.show()

    def accept_suggestion(self):
        if not self.suggested:
            return
        item = self.suggested.pop(0)
        try:
            owner = self.dictionary.find(item.term)
            if owner and item.variant:
                self.dictionary.update(owner.id, owner.term, owner.variants + [item.variant])
            else:
                self.dictionary.add(item.term, [item.variant] if item.variant else [], origin='sugerido')
            self.refresh_dictionary()
            self.set_status('Adicionado ao dicionário: ' + item.term + '.')
        except DictionaryError as exc:
            self.set_status(str(exc))
        self.show_suggestion()

    def skip_suggestion(self):
        if self.suggested:
            self.suggested.pop(0)
        self.show_suggestion()

    def discard(self):
        self.cancel()
        self.last_audio = None
        self.raw = self.text = ''
        self.text_box.clear()
        self.raw_box.clear()
        self.update_buttons()
        self.set_status('Dados da sessão descartados.')

    def open_wav(self):
        if self.state != 'idle':
            return
        path, _ = QFileDialog.getOpenFileName(self, 'Escolher áudio local', '', 'Áudio WAV (*.wav)')
        if not path:
            return
        try:
            self.last_audio = read_wav(Path(path))
            self.gate.start()
            self.gate.tainted = True
            self.review_only = True
            self.cancel_event = threading.Event()
            self.process()
        except Exception as exc:
            self.set_status(str(exc))

    def show_history(self):
        self.refresh_history()
        self.tabs.setCurrentIndex(self.tabs.indexOf(self.history_tabs))
        self.history_tabs.setCurrentWidget(self.history_page)

    def delete_history(self):
        self.store.delete_history()
        self.recent.clear()
        self.refresh_history()
        self.set_status('Histórico local excluído. Backups externos não são controlados pelo aplicativo.')

    def save(self):
        if hasattr(self, 'autosave'):
            self.autosave.stop()
        if self.state != 'idle':
            self.set_status('Finalize ou cancele o ditado antes de mudar configurações.')
            return
        self.stop_mic_test()
        old = self.settings
        try:
            new = dataclasses.replace(
                old,
                modelo=self.modelo_modo.currentData(),
                microphone=self.mic.currentData() or '',
                hotkey=self.shortcut.text().strip(),
                paste_last_hotkey=self.paste_shortcut.text().strip()
                if sys.platform == 'win32'
                else old.paste_last_hotkey,
                recording_mode=self.mode.currentData(),
                auto_insert=self.auto.isChecked(),
                cleanup=self.clean.isChecked(),
                remove_fillers=self.filler.isChecked(),
                spoken_commands=self.commands.isChecked(),
                press_enter_command=self.enter_cmd.isChecked(),
                dictionary_fuzzy=self.fuzzy.isChecked(),
                dictionary_learn=self.learn.isChecked(),
                learn_from_edits=self.learn_edits.isChecked(),
                indicator_enabled=self.indicator_box.isChecked(),
                copy_on_fail=self.copy_fail.isChecked(),
                handsfree_ctrl_win=self.handsfree.isChecked()
                if sys.platform == 'win32'
                else self.settings.handsfree_ctrl_win,
                mouse_buttons=self.mouse_box.isChecked()
                if sys.platform == 'win32'
                else self.settings.mouse_buttons,
                fix_text_enabled=self.fix_box.isChecked()
                if sys.platform == 'win32'
                else old.fix_text_enabled,
                history_enabled=self.history.isChecked(),
                metrics_enabled=self.metrics.isChecked(),
                start_with_windows=self.startup.isChecked(),
                show_live_text=self.live_text.isChecked(),
                live_field=self.live_field.isChecked(),
                whisper_boost=self.whisper_box.isChecked(),
                mute_while_dictating=self.mute_box.isChecked()
                if self.mudo.available
                else old.mute_while_dictating,
            )
            if new.modelo == 'manual':
                new.model_path, new.device = self.model_path.text().strip(), self.device.currentData()
                if new.device != old.device:
                    new.compute_type, new.beam_size = modelos.BUSCA[new.device]
            elif new.modelo != old.modelo:
                new.escolher_modelo()
            new.validate()
            if self.hotkeys:
                self.hotkeys.register(new.hotkey)
                if sys.platform == 'win32' and hasattr(self.hotkeys, 'register_paste'):
                    self.hotkeys.register_paste(new.paste_last_hotkey)
                if hasattr(self.hotkeys, 'set_handsfree'):
                    self.hotkeys.set_handsfree(new.handsfree_ctrl_win)
                if hasattr(self.hotkeys, 'set_mouse'):
                    self.hotkeys.set_mouse(new.mouse_buttons)
                if hasattr(self.hotkeys, 'set_fix'):
                    self.hotkeys.set_fix(self.fix_on(new))
            if new.start_with_windows != old.start_with_windows:
                configure_startup(new.start_with_windows)
            new.save()
            self.settings = new
            self.refresh_history()
            self.refresh_stats()
            self.overlay.set_show_live_text(new.show_live_text)
            self.sync_live_text_controls()
            self.sync_live_field_controls()
            self.sync_indicator()
            self.token_counter = tokenizer_counter(new.model_path)
            if new.modelo != old.modelo:
                self.aviso_modelo = new.aviso_modelo
            self.refresh_model_info()
            self.subtitle.setText(self.shortcut_help())
            if self.engine.key != EngineRunner.key_for(new):
                self.warm_cancel.set()
                self.engine.close()
                self.warm_model()
            else:
                self.set_status('Configurações salvas.')
        except Exception as exc:
            if self.hotkeys:
                try:
                    self.hotkeys.register(old.hotkey)
                    if sys.platform == 'win32' and hasattr(self.hotkeys, 'register_paste'):
                        self.hotkeys.register_paste(old.paste_last_hotkey)
                except Exception:
                    pass
            self.set_status('Não aplicado: ' + str(exc))

    def appearance(self):
        s = self.settings
        return dict(
            style=s.hud_style,
            palette=s.orb_palette,
            color=s.hud_color,
            size=s.hud_size,
            intensity=s.hud_intensity,
            position=s.hud_position,
            visual=s.visual_tema,
        )

    def build_appearance(self, lay):
        # Aparência do HUD: muda na hora, já salva e mostra ao vivo na pré-visualização.
        from .demo import HudPreview

        box = QGroupBox('Aparência do HUD de voz')
        grid = QFormLayout(box)
        grid.setVerticalSpacing(8)
        lay.addWidget(box)
        self.hud_visual = QComboBox()
        for key, label in (
            ('grafite', 'Grafite (escuro, com traços brancos)'),
            ('classico', 'Clássico (segue a cor escolhida)'),
        ):
            self.hud_visual.addItem(label, key)
        self.hud_style = QComboBox()
        for key, label in STYLES.items():
            self.hud_style.addItem(label, key)
        self.hud_color = QComboBox()
        for key, label in PALETTE_LABELS.items():
            self.hud_color.addItem(label, key)
        self.hud_size = QComboBox()
        for key, label in (('pequeno', 'Pequeno'), ('medio', 'Médio'), ('grande', 'Grande')):
            self.hud_size.addItem(label, key)
        self.hud_intensity = QComboBox()
        for key, label in (
            ('sutil', 'Sutil'),
            ('normal', 'Normal'),
            ('intensa', 'Intensa, chama mais atenção'),
        ):
            self.hud_intensity.addItem(label, key)
        self.hud_position = QComboBox()
        for key, label in POSITIONS.items():
            self.hud_position.addItem(label, key)
        s = self.settings
        for combo, value in (
            (self.hud_visual, s.visual_tema),
            (self.hud_style, s.hud_style),
            (self.hud_color, s.orb_palette),
            (self.hud_size, s.hud_size),
            (self.hud_intensity, s.hud_intensity),
            (self.hud_position, s.hud_position),
        ):
            combo.setCurrentIndex(max(0, combo.findData(value)))
            combo.currentIndexChanged.connect(self.appearance_changed)
        row = QHBoxLayout()
        row.addWidget(self.hud_color, 1)
        self.color_button = QPushButton('Escolher cor…')
        self.color_button.clicked.connect(self.pick_color)
        row.addWidget(self.color_button)
        grid.addRow('Visual', self.hud_visual)
        grid.addRow('Modelo', self.hud_style)
        grid.addRow('Cor', row)
        grid.addRow('Tamanho', self.hud_size)
        grid.addRow('Intensidade', self.hud_intensity)
        grid.addRow('Posição', self.hud_position)
        self.hud_preview = HudPreview()
        self.hud_preview.configure(**self.appearance())
        self.hud_preview.overlay.set_show_live_text(self.settings.show_live_text)
        grid.addRow(self.hud_preview)
        actions = QHBoxLayout()
        b = QPushButton('Testar na tela')
        b.setToolTip('Mostra a demonstração no lugar real da tela, com a aparência escolhida, sem aplicar.')
        b.clicked.connect(self.test_appearance)
        actions.addWidget(b)
        actions.addStretch()
        self.appearance_discard = QPushButton('Descartar')
        self.appearance_discard.clicked.connect(self.discard_appearance)
        actions.addWidget(self.appearance_discard)
        self.appearance_apply = theme.primary(QPushButton('Aplicar aparência'))
        self.appearance_apply.clicked.connect(self.apply_appearance)
        actions.addWidget(self.appearance_apply)
        grid.addRow(actions)
        self.appearance_hint = QLabel('')
        self.appearance_hint.setObjectName('hint')
        self.appearance_hint.setWordWrap(True)
        grid.addRow(self.appearance_hint)
        self.pending_color = self.settings.hud_color
        self.refresh_appearance_state()

    def pending_appearance(self):
        # O que está escolhido nas caixas, ainda sem aplicar ao ditado.
        return dict(
            style=self.hud_style.currentData(),
            palette=self.hud_color.currentData(),
            color=self.pending_color,
            size=self.hud_size.currentData(),
            intensity=self.hud_intensity.currentData(),
            position=self.hud_position.currentData(),
            visual=self.hud_visual.currentData(),
        )

    def refresh_appearance_state(self):
        self.hud_style.setEnabled(True)
        changed = self.pending_appearance() != self.appearance()
        self.appearance_apply.setEnabled(changed)
        self.appearance_discard.setEnabled(changed)
        self.appearance_hint.setText(
            'Só na pré-visualização e na barrinha da borda por enquanto. Use Testar na tela para ver no lugar real e Aplicar para usar no ditado.'
            if changed
            else 'Esta é a aparência em uso no ditado. Mude as opções para ver antes de aplicar.'
        )
        grafite = self.hud_visual.currentData() == 'grafite'
        self.hud_color.setEnabled(not grafite)
        self.color_button.setEnabled(not grafite)
        color = self.pending_color if self.hud_color.currentData() == 'custom' and not grafite else None
        self.color_button.setStyleSheet(f'QPushButton{{border-left:14px solid {color};}}' if color else '')

    def pick_color(self):
        chosen = QColorDialog.getColor(QColor(self.pending_color), self, 'Cor do HUD de voz')
        if not chosen.isValid():
            return
        self.pending_color = chosen.name().upper()
        index = self.hud_color.findData('custom')
        if self.hud_color.currentIndex() != index:
            self.hud_color.setCurrentIndex(index)
        else:
            self.appearance_changed()

    def appearance_changed(self, *_):
        self.hud_preview.configure(**self.pending_appearance())
        self.style_indicator(self.pending_appearance())
        self.refresh_appearance_state()

    def test_appearance(self):
        from .demo import DemoWindow

        self.close_demo()
        self.demo = DemoWindow(
            self.settings.show_live_text, self.settings.orb_palette, self.pending_appearance()
        )
        self.connect_demo_dock()
        self.demo.show()

    def connect_demo_dock(self):
        if self.indicator is not None:
            self.demo.overlay.set_dock(self.indicator.side, self.indicator.anchor_global())
        else:
            self.demo.overlay.set_dock(self.settings.indicator_side)
        self.demo.overlay.state_changed.connect(self.sync_docked_indicator)

    def apply_appearance(self):
        a = self.pending_appearance()
        try:
            new = dataclasses.replace(
                self.settings,
                hud_style=a['style'],
                orb_palette=a['palette'],
                hud_color=a['color'],
                hud_size=a['size'],
                hud_intensity=a['intensity'],
                hud_position=a['position'],
                visual_tema=a['visual'],
            )
            new.save()
            self.settings = new
        except Exception as exc:
            self.set_status('Aparência não aplicada: ' + str(exc))
            return
        self.overlay.configure(**self.appearance())
        self.style_indicator(self.appearance())
        self.sync_docked_indicator()
        self.refresh_appearance_state()
        self.set_status('Aparência do HUD aplicada ao ditado.')

    def discard_appearance(self):
        s = self.settings
        self.pending_color = s.hud_color
        for combo, value in (
            (self.hud_visual, s.visual_tema),
            (self.hud_style, s.hud_style),
            (self.hud_color, s.orb_palette),
            (self.hud_size, s.hud_size),
            (self.hud_intensity, s.hud_intensity),
            (self.hud_position, s.hud_position),
        ):
            combo.blockSignals(True)
            combo.setCurrentIndex(max(0, combo.findData(value)))
            combo.blockSignals(False)
        self.hud_preview.configure(**self.appearance())
        self.style_indicator(self.appearance())
        self.refresh_appearance_state()
        self.set_status('Mudanças de aparência descartadas.')

    def open_demo(self):
        from .demo import DemoWindow

        self.close_demo()
        self.demo = DemoWindow(self.settings.show_live_text, self.settings.orb_palette, self.appearance())
        self.connect_demo_dock()
        self.demo.show()

    def close_demo(self):
        if self.demo is not None:
            try:
                self.demo.close()
            except RuntimeError:
                pass
            self.demo = None

    def meeting_folder(self):
        return Path(self.meet_folder.text().strip() or meetings.default_output())

    def choose_meeting_folder(self):
        path = QFileDialog.getExistingDirectory(self, 'Pasta das transcrições', str(self.meeting_folder()))
        if path:
            self.meet_folder.setText(path)
            self.save_meeting_prefs()
            self.refresh_meeting_list()

    def save_meeting_prefs(self):
        try:
            new = dataclasses.replace(
                self.settings,
                meeting_folder=self.meet_folder.text().strip(),
                meeting_keep_audio=self.meet_keep.isChecked(),
                meeting_type=self.meet_type.currentData() or 'geral',
                meeting_auto_stop=self.meet_auto.isChecked(),
                meeting_suggest=self.meet_suggest.isChecked(),
                meeting_trim_tail=self.meet_trim.isChecked(),
            )
            new.save()
            self.settings = new
        except Exception as exc:
            self.set_status('Preferência de reunião não salva: ' + str(exc))

    @staticmethod
    def fill_devices(combo, selected, default_label, available):
        previous = combo.blockSignals(True)
        try:
            combo.clear()
            combo.addItem(default_label, '')
            for key, label in available:
                if key:
                    combo.addItem(label, key)
            index = combo.findData(selected or '')
            if index < 0:
                combo.addItem(f'{selected} (indisponível)', selected)
                index = combo.count() - 1
            combo.setCurrentIndex(index)
        finally:
            combo.blockSignals(previous)

    def refresh_microphones(self):
        selected = self.mic.currentData() if self.mic.count() else self.settings.microphone
        try:
            available = [(key, label) for key, label, _ in devices()]
        except Exception:
            available = []
        self.fill_devices(self.mic, selected, 'Microfone padrão do sistema', available)

    def refresh_outputs(self):
        selected = (
            self.meet_output.currentData() if self.meet_output.count() else self.settings.meeting_output
        )
        available = []
        if sys.platform == 'win32':
            try:
                from .loopback import list_outputs

                available = list_outputs()
            except Exception:
                pass
        self.fill_devices(self.meet_output, selected, 'Todas as saídas ativas do Windows', available)

    def refresh_meeting_list(self):
        self.meet_list.clear()
        folder = self.meeting_folder()
        try:
            files = sorted(folder.glob('*.md'), key=lambda f: f.stat().st_mtime, reverse=True)[:30]
        except OSError:
            files = []
        for f in files:
            item = QListWidgetItem(f.stem)
            item.setData(Qt.ItemDataRole.UserRole, str(f))
            self.meet_list.addItem(item)
        self.refresh_meeting_actions()

    def refresh_meeting_actions(self):
        item = self.meet_list.currentItem() or (self.meet_list.item(0) if self.meet_list.count() else None)
        self.meet_restore.setEnabled(
            bool(item and meetings.has_trimmed_tail(Path(item.data(Qt.ItemDataRole.UserRole))))
        )

    def restore_meeting_tail(self):
        item = self.meet_list.currentItem() or (self.meet_list.item(0) if self.meet_list.count() else None)
        folder = meetings.session_of(Path(item.data(Qt.ItemDataRole.UserRole))) if item else None
        if folder is None:
            self.meet_status.setText('Esta transcrição não tem os dados guardados para restaurar.')
            return
        fix = lambda text: self.dictionary.correct(text, fuzzy=self.settings.dictionary_fuzzy, count=False)[0]
        try:
            meetings.restore_tail(folder, fix, self.voices)
            self.meet_status.setText('Final restaurado na ata: ' + item.text())
        except Exception as exc:
            self.meet_status.setText('Não foi possível restaurar: ' + str(exc)[:200])
        self.refresh_meeting_list()

    def refresh_pending(self):
        try:
            pending = [] if self.recorder.active or self.meeting_busy else meetings.pending_sessions()
        except OSError:
            pending = []
        self.meet_pending.setText(f'Transcrever {len(pending)} gravação(ões) pendente(s)')
        self.meet_pending.setVisible(bool(pending))

    def meeting_toggle(self):
        if self.recorder.active:
            self.meeting_stop()
        else:
            self.meeting_start()

    def meeting_start(self):
        if self.meeting_busy or self.recorder.active or getattr(self, 'calibracao_dialog', None):
            return
        self.stop_mic_test()
        self.sound_back()
        if sys.platform != 'win32':
            self.meet_status.setText('Reuniões só funcionam no Windows.')
            self.reveal_tab(self.tabs.indexOf(self.meetings_page))
            return
        title = self.meet_title.text().strip() or 'Reunião'
        platform = self.meet_platform.currentText()
        output = self.meet_output.currentData() or ''
        people = self.meet_people.value()
        kind = self.meet_type.currentData() or 'geral'
        self.save_meeting_prefs()
        self.meeting_busy = True
        self.meet_button.setEnabled(False)
        self.meet_status.setText('Iniciando a gravação da reunião…')
        try:
            new = dataclasses.replace(self.settings, meeting_output=output)
            new.save()
            self.settings = new
        except Exception:
            pass

        def run():
            try:
                folder = self.recorder.start(
                    title,
                    platform,
                    self.settings.microphone,
                    output,
                    self.settings.meeting_keep_audio,
                    people or None,
                    kind,
                    self.settings.meeting_trim_tail,
                )
                self.bridge.meeting.emit('started', str(folder))
            except Exception as exc:
                self.bridge.meeting.emit('error', str(exc))

        threading.Thread(target=run, daemon=True).start()

    def make_transcriber(self, folder):
        return meetings.MeetingTranscriber(
            Path(folder),
            self.engine,
            lambda: dataclasses.replace(self.settings),
            self.prompt_text,
            lambda text: self.dictionary.correct(text, fuzzy=self.settings.dictionary_fuzzy, count=False)[0],
            lambda: self.state == 'idle' and self.engine_ready,
            self.voices,
        )

    def meeting_event(self, kind, value):
        if kind == 'started':
            self.meeting_busy = False
            self.transcriber = self.make_transcriber(value)
            self.meet_button.setEnabled(True)
            self.meet_button.setText('■  Parar e transcrever')
            self.meet_button.setProperty('recording', 'true')
            self.meet_button.style().unpolish(self.meet_button)
            self.meet_button.style().polish(self.meet_button)
            self.meeting_action.setText('Parar transcrição da reunião')
            self.tray.setIcon(icon(True))
            self.tray.setToolTip('Voz Local: gravando reunião localmente')
            self.set_status(
                'Gravando a reunião localmente: microfone e som de '
                + (self.recorder.output_name or 'saída padrão')
                + '.'
            )
            self.refresh_pending()
            self.end_watch = EndWatch(time.perf_counter())
            self.start_watch.taken()
            self.pill_key = None
            self.meeting_pill()
            transcriber = self.transcriber

            def background():
                # Blocos de 45 a 90 s transcritos durante a reunião, só com o ditado ocioso.
                while self.recorder.active and self.transcriber is transcriber:
                    time.sleep(5)
                    try:
                        transcriber.step()
                    except Exception:
                        time.sleep(5)

            threading.Thread(target=background, daemon=True).start()
        elif kind == 'error':
            self.meeting_busy = False
            self.meet_button.setEnabled(True)
            self.meet_button.setText('●  Iniciar gravação da reunião')
            self.meet_button.setProperty('recording', 'false')
            self.meet_button.style().unpolish(self.meet_button)
            self.meet_button.style().polish(self.meet_button)
            self.meet_status.setText('Gravação não iniciada: ' + value)
            self.rec_pill.clear()
        elif kind == 'saved':
            self.meeting_busy = False
            self.meet_button.setEnabled(True)
            self.meet_status.setText('Transcrição salva: ' + value)
            self.refresh_meeting_list()
            self.refresh_pending()
            self.tray.showMessage(
                'Voz Local', 'Transcrição da reunião salva.', QSystemTrayIcon.MessageIcon.Information, 4000
            )
        elif kind == 'failed':
            self.meeting_busy = False
            self.meet_button.setEnabled(True)
            self.meet_status.setText(
                'A transcrição falhou e a gravação ficou guardada para tentar de novo: ' + value
            )
            self.refresh_pending()

    def meeting_tick(self):
        problem = self.recorder.poll()
        if problem:
            self.meet_status.setText(
                'Limite de 4 horas atingido; transcrevendo.'
                if problem == 'limit'
                else 'Gravação interrompida: ' + self.recorder.error
            )
            self.meeting_stop('limite' if problem == 'limit' else 'erro')
            return
        mic, system = self.recorder.levels_now()
        bar = lambda x: '▮' * int(round(10 * rms_level(x)))
        done = self.transcriber.done_until / meetings.RATE if self.transcriber else 0
        self.meet_status.setText(
            f'Gravando {meetings.clock(self.recorder.elapsed())}  •  Microfone {bar(mic):<10}  •  Computador {bar(system):<10}  •  já transcrito até {meetings.clock(done)}'
        )
        watch = self.end_watch
        if watch is not None and self.settings.meeting_auto_stop:
            now = time.perf_counter()
            event = watch.update(now, system, self.call_watch.snapshot() if self.call_watch.thread else None)
            if event == 'ask':
                self.tray.showMessage(
                    'Voz Local',
                    self.end_reason()
                    + ' A gravação para em 1 minuto. Para manter, clique em Continuar gravando no selo do topo da tela.',
                    QSystemTrayIcon.MessageIcon.Warning,
                    10000,
                )
            elif event == 'stop':
                reason = watch.reason
                self.meeting_stop('auto-' + reason)
                self.tray.showMessage(
                    'Voz Local',
                    'Gravação encerrada sozinha: '
                    + ('a chamada terminou.' if reason == 'chamada' else 'a reunião ficou sem som.')
                    + ' Transcrevendo no computador.',
                    QSystemTrayIcon.MessageIcon.Information,
                    8000,
                )
                return
        elif watch is not None and watch.asking:
            watch.keep(time.perf_counter())
        self.meeting_pill()

    def end_reason(self):
        watch = self.end_watch
        if watch is not None and watch.reason == 'chamada':
            return 'A chamada no ' + describe(watch.apps) + ' acabou.'
        return 'A reunião está sem som há 5 min.'

    def meeting_pill(self):
        # Só redesenha quando o segundo muda: o tique roda a cada 40 ms.
        watch = self.end_watch
        now = time.perf_counter()
        if watch is not None and watch.asking:
            key = ('asking', watch.seconds_left(now))
            if key != self.pill_key:
                self.pill_key = key
                self.rec_pill.show_asking(key[1], self.end_reason())
        else:
            key = ('recording', int(self.recorder.elapsed()))
            if key != self.pill_key:
                self.pill_key = key
                self.rec_pill.show_recording(meetings.clock(key[1]))

    def meeting_keep(self):
        if self.end_watch is not None:
            self.end_watch.keep(time.perf_counter())
        self.pill_key = None
        self.meeting_pill()
        self.set_status('Gravação da reunião continua.')

    def pill_moved(self, x, y):
        try:
            new = dataclasses.replace(self.settings, meeting_pill_x=round(x, 4), meeting_pill_y=round(y, 4))
            new.save()
            self.settings = new
        except Exception as exc:
            self.set_status('Posição do selo não salva: ' + str(exc))

    def call_tick(self, now):
        # Fora de reunião: sugere gravar quando Zoom, Meet ou Teams seguram o microfone.
        if now < self.next_call_check or self.call_watch.thread is None:
            return
        self.next_call_check = now + 1.0
        apps = self.call_watch.snapshot()
        if self.rec_pill.mode == 'suggest' and not set(self.call_offer) & set(apps or {}):
            self.rec_pill.clear()
        if not self.settings.meeting_suggest or self.recorder.active or self.meeting_busy:
            return
        ready = self.start_watch.update(now, apps)
        if ready and self.rec_pill.mode == 'hidden':
            self.call_offer = ready
            self.rec_pill.show_suggestion(describe(ready))
            self.tray.showMessage(
                'Voz Local',
                describe(ready) + ' em chamada. Para gravar a reunião, use o selo no topo da tela.',
                QSystemTrayIcon.MessageIcon.Information,
                6000,
            )

    def meeting_from_call(self):
        if self.recorder.active or self.meeting_busy:
            return
        index = self.meet_platform.findText(platform_of(self.call_offer))
        if index >= 0:
            self.meet_platform.setCurrentIndex(index)
        self.start_watch.taken()
        self.meeting_start()

    def meeting_stop(self, reason='manual'):
        if not self.recorder.active:
            return
        self.end_watch = None
        self.pill_key = None
        self.rec_pill.clear()
        self.meeting_stopping = True
        self.meet_button.setEnabled(False)
        self.meet_button.setText('●  Iniciar gravação da reunião')
        self.meet_button.setProperty('recording', 'false')
        self.meet_button.style().unpolish(self.meet_button)
        self.meet_button.style().polish(self.meet_button)
        self.meeting_busy = True
        self.meeting_action.setText('Transcrever reunião')
        self.tray.setIcon(icon())
        self.tray.setToolTip('Voz Local: processamento local')
        self.meet_status.setText(
            'Transcrevendo o restante da reunião no computador. O ditado continua disponível.'
        )
        transcriber = self.transcriber
        self.transcriber = None
        output = self.meeting_folder()

        def run():
            try:
                try:
                    folder = self.recorder.stop(reason)
                finally:
                    self.meeting_stopping = False
                worker = transcriber or self.make_transcriber(folder)
                self.bridge.meeting.emit('saved', str(worker.finish(output)))
            except Exception as exc:
                self.bridge.meeting.emit('failed', type(exc).__name__ + ': ' + str(exc)[:200])

        threading.Thread(target=run, daemon=True).start()

    def transcribe_pending(self):
        if self.meeting_busy or self.recorder.active:
            return
        folders = meetings.pending_sessions()
        self.meeting_busy = True
        self.meet_pending.setVisible(False)
        self.meet_status.setText(f'Transcrevendo {len(folders)} gravação(ões) pendente(s)…')
        output = self.meeting_folder()

        def run():
            last = ''
            for folder in folders:
                try:
                    last = str(self.make_transcriber(folder).finish(output))
                except Exception as exc:
                    self.bridge.meeting.emit('failed', str(exc)[:200])
                    return
            self.bridge.meeting.emit('saved', last)

        threading.Thread(target=run, daemon=True).start()

    def reveal_tab(self, index):
        self.reveal()
        self.tabs.setCurrentIndex(index)

    def name_participants(self):
        item = self.meet_list.currentItem() or (self.meet_list.item(0) if self.meet_list.count() else None)
        if item is None:
            self.meet_status.setText('Ainda não há transcrição para nomear.')
            return
        folder = meetings.session_of(Path(item.data(Qt.ItemDataRole.UserRole)))
        if folder is None:
            self.meet_status.setText(
                'Esta transcrição não tem os dados de voz guardados; só as novas podem ser nomeadas.'
            )
            return
        fix = lambda text: self.dictionary.correct(text, fuzzy=self.settings.dictionary_fuzzy, count=False)[0]
        ParticipantsDialog(self, folder, fix, self.voices).exec()
        self.refresh_meeting_list()
        self.refresh_voices()

    def closeEvent(self, event):
        if getattr(self, 'calibracao_dialog', None):
            event.ignore()
            self.reveal()
            return
        self.stop_mic_test()
        if not self.closing:
            event.ignore()
            self.hide()
            if not self.tray_notice:
                self.tray_notice = True
                self.tray.showMessage(
                    'Voz Local',
                    'Voz Local continua ativo na bandeja',
                    QSystemTrayIcon.MessageIcon.Information,
                    4000,
                )
            return
        if self.recorder.active:
            self.recorder.stop('saida')
        self.call_watch.close()
        self.rec_pill.close()
        if getattr(self, 'count_thread', None):
            self.count_thread.join(timeout=2)
        if self.indicator is not None:
            self.indicator.close()
        if self.composition is not None:
            self.live_erase()
        if self.underline:
            self.underline.close()
        self.lift_end()
        self.close_demo()
        self.warm_cancel.set()
        self.cancel_event.set()
        self.native.stop_watch()
        self.gate.cancel()
        if not self.capture_stopping:
            self.capture.abort()
        self.sound_muted = False
        self.mudo.close()
        self.engine.close()
        self.timer.stop()
        self.overlay.close()
        self.tray.hide()
        if self.hotkeys:
            self.hotkeys.close()
        self.native.close()
        event.accept()
        self.app.quit()


def main():
    multiprocessing.freeze_support()
    parser = argparse.ArgumentParser(
        description='Voz Local: ditado e transcrição de reunião neste computador.'
    )
    parser.add_argument('--hidden', action='store_true')
    parser.add_argument('--smoke-ui')
    parser.add_argument('--test-wav', help='Teste: ouve este arquivo WAV, sem microfone e sem atalhos.')
    parser.add_argument('--startup-proof')
    parser.add_argument(
        '--sair',
        action='store_true',
        help='Pede para a instância aberta sair pelo caminho normal, quando estiver ociosa.',
    )
    parser.add_argument('--calibrar', action='store_true', help='Abre a calibração de voz, sem gravar.')
    args = parser.parse_args()
    if args.sair:
        # Usado por quem instala uma versão nova: a instância aberta fecha sozinha no próximo segundo ocioso.
        (private_dir(home_dir()) / 'sair.pedido').write_text(
            dt.datetime.now().isoformat(timespec='seconds'), encoding='utf-8'
        )
        return 0
    identificar_processo()
    install_offline_guard()
    app = QApplication(sys.argv[:1])
    app.setQuitOnLastWindowClosed(False)
    app.setApplicationName('Voz Local')
    app.setStyle('Fusion')
    app.setWindowIcon(icon())
    theme.apply(app)
    lock = QLockFile(str(private_dir(home_dir()) / 'app.lock'))
    lock.setStaleLockTime(0)
    can_reopen = sys.platform == 'win32'
    if not lock.tryLock(0):
        if can_reopen and (args.calibrar or not args.hidden):
            from .reopen import reveal_existing

            owner = lock.getLockInfo()
            if reveal_existing(owner[0] if owner else None, calibrar=args.calibrar):
                return 0
        if not args.hidden:
            QMessageBox.information(
                None, 'Voz Local', 'Já existe uma instância aberta. Use o ícone da bandeja.'
            )
        return 2
    if can_reopen:
        from .reopen import serve_reopen

        # Aceita pedidos durante a montagem da janela. O Qt os entrega no loop de eventos.
        reopen_server = serve_reopen(app, lambda: window.reveal(), lambda: window.calibrar_voz())
    # O teste com arquivo não olha o teclado de quem está usando o computador.
    window = Window(app, Path(args.test_wav) if args.test_wav else None, atalhos=not args.test_wav)
    if not args.hidden:
        window.show()
    if args.calibrar:
        QTimer.singleShot(0, window.calibrar_voz)
    if args.startup_proof:

        def startup_proof():
            if not hasattr(window, 'warm_result'):
                QTimer.singleShot(100, startup_proof)
                return
            atomic_json(
                Path(args.startup_proof),
                {
                    'pid': os.getpid(),
                    'hidden': not window.isVisible(),
                    'tray_visible': window.tray.isVisible(),
                    'hotkey_registered': bool(window.hotkeys and window.hotkeys.registered),
                    'paste_hotkey_registered': bool(
                        window.hotkeys and getattr(window.hotkeys, 'paste_registered', False)
                    ),
                    'paste_last_hotkey': window.settings.paste_last_hotkey,
                    'engine_ready': window.engine_ready,
                    'worker_alive': bool(window.engine.process and window.engine.process.is_alive()),
                    'worker_pid': window.engine.process.pid if window.engine.process else None,
                    'model_resident': window.warm_result.get('model_resident', False),
                    'model_load_ms': window.warm_result.get('model_load_ms'),
                    'animation_fps': window.overlay.fps,
                    'warm_seconds': window.warm_result.get('seconds'),
                    'installed_app': str(Path(__file__).resolve()),
                    'indicator_visible': bool(window.indicator and window.indicator.isVisible()),
                    'mouse_hook': bool(window.hotkeys and getattr(window.hotkeys, 'mouse_hook', None)),
                    'handsfree': bool(window.hotkeys and getattr(window.hotkeys, 'handsfree', False)),
                    'hud_palette': window.overlay.palette_name,
                    'dictionary_terms': len(window.dictionary.terms),
                    'show_live_text': window.settings.show_live_text,
                    'overlay_live_text': window.overlay.show_live_text,
                    'tray_live_text_checked': window.live_text_action.isChecked(),
                    'live_field': window.settings.live_field,
                    'tray_live_field_checked': window.live_field_action.isChecked(),
                    'hud_position': window.overlay.position,
                    'hud_size': window.settings.hud_size,
                    'indicator_side': window.indicator.side if window.indicator else None,
                    'dock_connected': window.overlay.dock_anchor is not None,
                    'hud_style': window.overlay.style_name,
                    'model_selector_enabled': window.hud_style.isEnabled(),
                    'available_models': [
                        window.hud_style.itemData(i) for i in range(window.hud_style.count())
                    ],
                },
            )

        QTimer.singleShot(0, startup_proof)
    if args.smoke_ui:

        def smoke():
            p = Path(args.smoke_ui)
            p.parent.mkdir(parents=True, exist_ok=True)
            window.grab().save(str(p))
            window.exit_app()

        QTimer.singleShot(2000, smoke)
    code = app.exec()
    if can_reopen:
        reopen_server.close()
    lock.unlock()
    return code


if __name__ == '__main__':
    raise SystemExit(main())
