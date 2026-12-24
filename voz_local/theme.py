"""Visual do app: papel, tinta e jade.

O jade marca só o que pede decisão: botão principal, aba ativa, foco e a prévia da fala.
O resto é papel e tinta, com divisores finos no lugar de sombras. A fonte é a Segoe UI Variable, que
já vem no Windows 11, com a Segoe UI no Windows 10. As cores do HUD e da barrinha não saem
daqui: são escolha em Configurações.
"""

from __future__ import annotations

from pathlib import Path

ASSETS = (Path(__file__).resolve().parents[1] / 'assets').as_posix()
ACCENT, ACCENT_INK, WASH, WASH_LINE = '#0F7B6C', '#0A5A4F', '#E3F3EE', '#BFE0D7'
GROUND, SURFACE, LINE, T1, T2, T3, T4 = (
    '#FBFBFA',
    '#F4F4F2',
    '#E3E3E0',
    '#141416',
    '#3A3A3E',
    '#66666C',
    '#A0A0A6',
)
# Folha do editor e dos campos, contorno de controles e fundo de aviso que não é falha.
SHEET, EDGE, CAUTION, CAUTION_LINE = '#FFFFFF', '#D2D2CE', '#FBF0D6', '#E3CF9C'

QSS = f"""
QWidget {{ font-family: 'Segoe UI Variable Text', 'Segoe UI'; font-size: 13px; color: {T2}; }}
QMainWindow, QDialog {{ background: {GROUND}; }}
QScrollArea, QScrollArea > QWidget > QWidget {{ background: {GROUND}; border: none; }}
QLabel#title {{ font-family: 'Segoe UI Variable Display', 'Segoe UI'; font-size: 24px; font-weight: 700; color: {T1}; }}
QLabel#eyebrow {{ color: {T3}; font-size: 12px; padding-bottom: 4px; }}
QLabel#subtitle {{ color: {T3}; }}
QLabel#status {{ color: {T3}; font-size: 12px; border: none; border-top: 1px solid {LINE}; padding: 7px 2px 0 2px; }}
QLabel#panel {{ background: {SURFACE}; border: 1px solid {LINE}; border-radius: 9px; padding: 9px 12px; color: {T2}; }}
QLabel#hint {{ color: {T3}; font-size: 12px; }}
QLabel#help {{ color: {T3}; background: {SURFACE}; border: 1px solid {EDGE}; border-radius: 9px; font-size: 11px; font-weight: 700; }}
QLabel#help:hover {{ color: {ACCENT_INK}; background: {WASH}; border-color: {WASH_LINE}; }}
QToolButton#more {{ color: {T3}; font-weight: 700; padding: 8px 4px; }}
QToolButton#more:checked {{ color: {T1}; background: transparent; }}
QTabWidget#inner QTabBar::tab {{ padding: 6px 12px; font-size: 12px; }}
QWidget#suggest {{ background: {WASH}; border: 1px solid {WASH_LINE}; border-radius: 9px; }}
QWidget#suggest QLabel {{ color: {T2}; padding: 6px; background: transparent; border: none; }}

QLabel#palcoTitulo {{ font-family: 'Segoe UI Variable Display', 'Segoe UI'; font-size: 30px; font-weight: 600; color: {T1}; }}
QLabel#palcoApoio {{ font-size: 14px; color: {T3}; }}
QLabel#relogio {{ font-family: 'Segoe UI Variable Display', 'Segoe UI'; font-size: 26px; font-weight: 600; color: {ACCENT}; }}
QFrame#folha {{ background: {SHEET}; border: 1px solid {LINE}; border-radius: 14px; }}
QFrame#aviso {{ background: {WASH}; border: 1px solid {ACCENT}; border-radius: 10px; }}
QFrame#aviso[tom="atencao"] {{ background: {CAUTION}; border: 1px solid {CAUTION_LINE}; }}
QLabel#avisoTexto {{ color: {T1}; font-size: 14px; font-weight: 600; }}
QFrame#uso {{ background: {SURFACE}; border: 1px solid {LINE}; border-radius: 12px; }}
QLabel#usoFrase {{ color: {T1}; font-weight: 600; }}
QLabel#tecla {{ background: {SHEET}; color: {T1}; border: 1px solid {EDGE}; border-bottom: 3px solid {EDGE}; border-radius: 7px; padding: 5px 10px; font-size: 14px; font-weight: 700; }}

QGroupBox {{ background: {GROUND}; border: 1px solid {LINE}; border-radius: 9px; margin-top: 16px; padding: 12px 10px 10px 10px; }}
QGroupBox::title {{ subcontrol-origin: margin; left: 12px; padding: 0 4px; color: {T1}; font-weight: 700; }}
QTabWidget::pane {{ border: none; border-top: 1px solid {LINE}; background: {GROUND}; top: -1px; }}
QTabBar::tab {{ background: transparent; color: {T3}; padding: 9px 16px; border: none; border-bottom: 2px solid transparent; font-weight: 600; }}
QTabBar::tab:hover {{ color: {T1}; }}
QTabBar::tab:selected {{ color: {T1}; border-bottom: 2px solid {ACCENT}; }}

QPushButton {{ background: {SHEET}; color: {T1}; border: 1px solid {EDGE}; border-radius: 6px; padding: 7px 14px; font-weight: 600; }}
QPushButton:hover {{ background: {WASH}; border-color: {WASH_LINE}; }}
QPushButton:pressed {{ background: {WASH_LINE}; }}
QPushButton:focus {{ border-color: {ACCENT}; }}
QPushButton:disabled {{ background: {SURFACE}; color: {T4}; border-color: {LINE}; }}
QPushButton[primary="true"] {{ background: {ACCENT}; color: #FFFFFF; border: 1px solid {ACCENT}; }}
QPushButton[primary="true"]:hover {{ background: {ACCENT_INK}; border-color: {ACCENT_INK}; }}
QPushButton[primary="true"]:focus {{ border-color: {T1}; }}
QPushButton[primary="true"]:disabled {{ background: {LINE}; border-color: {LINE}; color: {T3}; }}
QPushButton[recording="true"] {{ background: {T1}; color: #FFFFFF; border: 1px solid {T1}; }}
QPushButton[grande="true"] {{ font-size: 15px; padding: 10px 20px; border-radius: 10px; }}
QPushButton#leve {{ background: transparent; color: {T3}; border-color: transparent; }}
QPushButton#leve:hover {{ background: {WASH}; color: {T1}; }}
QPushButton#leve:focus {{ border-color: {ACCENT}; }}
QToolButton {{ background: transparent; border: 1px solid transparent; border-radius: 6px; padding: 3px 8px; color: {T1}; }}
QToolButton:hover {{ background: {WASH}; border-color: {WASH_LINE}; }}
QToolButton:focus {{ border-color: {ACCENT}; }}
QToolButton#star {{ color: {ACCENT}; font-size: 15px; }}
QToolButton#discreto {{ color: {ACCENT_INK}; font-weight: 600; }}
QToolButton#mais {{ background: {SHEET}; border: 1px solid {EDGE}; border-radius: 10px; padding: 10px 16px; font-size: 15px; font-weight: 600; }}
QToolButton#mais:hover {{ background: {WASH}; border-color: {WASH_LINE}; }}
QToolButton#mais:focus {{ border-color: {ACCENT}; }}
QToolButton#mais::menu-indicator {{ image: none; }}
QToolButton#modo {{ background: {SHEET}; border: 1px solid {EDGE}; border-radius: 13px; padding: 4px 12px; font-weight: 600; }}
QToolButton#modo:hover {{ background: {WASH}; border-color: {WASH_LINE}; }}
QToolButton#modo:focus {{ border-color: {ACCENT}; }}
QToolButton#modo[vivo="true"] {{ background: {WASH}; border-color: {ACCENT}; color: {ACCENT_INK}; }}

QLineEdit, QPlainTextEdit, QComboBox, QSpinBox {{ background: {SHEET}; border: 1px solid {EDGE}; border-radius: 6px; padding: 5px 8px; min-height: 22px; selection-background-color: {WASH_LINE}; selection-color: {T1}; placeholder-text-color: {T3}; }}
QLineEdit:focus, QPlainTextEdit:focus, QComboBox:focus, QSpinBox:focus {{ border: 1px solid {ACCENT}; }}
QPlainTextEdit#editor, QPlainTextEdit#editor:focus {{ background: {SHEET}; border: none; border-radius: 0; padding: 0; min-height: 110px; font-size: 19px; color: {T1}; }}
QPlainTextEdit#original, QPlainTextEdit#original:focus {{ background: {SURFACE}; border: none; border-radius: 8px; min-height: 60px; font-size: 14px; color: {T2}; }}
QComboBox::drop-down {{ border: none; width: 22px; }}
QComboBox::down-arrow {{ image: url("{ASSETS}/seta.svg"); width: 12px; height: 12px; }}
QSpinBox::up-button, QSpinBox::down-button {{ width: 18px; border: none; background: transparent; }}
QComboBox QAbstractItemView {{ border: 1px solid {LINE}; selection-background-color: {WASH}; selection-color: {T2}; background: {SHEET}; }}
QCheckBox {{ spacing: 8px; }}
QCheckBox::indicator {{ width: 16px; height: 16px; border: 1px solid #85858B; border-radius: 4px; background: {SHEET}; }}
QCheckBox::indicator:checked {{ background: {ACCENT}; border-color: {ACCENT}; image: url("{ASSETS}/visto.svg"); }}
QCheckBox::indicator:focus {{ border-color: {ACCENT}; }}
QProgressBar {{ background: {SURFACE}; border: 1px solid {LINE}; border-radius: 6px; min-height: 16px; }}
QProgressBar::chunk {{ background: {ACCENT}; border-radius: 5px; }}
QTableWidget, QListWidget {{ background: {SHEET}; border: 1px solid {LINE}; border-radius: 9px; gridline-color: {LINE}; alternate-background-color: {GROUND}; selection-background-color: {WASH}; selection-color: {T2}; }}
QListWidget::item {{ padding: 7px 8px; border-bottom: 1px solid {LINE}; }}
QListWidget::item:hover {{ background: {SURFACE}; }}
QHeaderView::section {{ background: {SURFACE}; color: {T3}; font-weight: 700; padding: 7px 8px; border: none; border-bottom: 1px solid {EDGE}; }}
QTableCornerButton::section {{ background: {SURFACE}; border: none; }}
QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: {EDGE}; border-radius: 3px; min-height: 28px; }}
QScrollBar::handle:vertical:hover {{ background: {T4}; }}
QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; width: 0; }}
QScrollBar:horizontal {{ height: 0; }}
QToolTip {{ background: {T1}; color: #FFFFFF; border: none; padding: 6px 8px; border-radius: 6px; }}
QMenu {{ background: {SHEET}; border: 1px solid {EDGE}; padding: 4px; }}
QMenu::item {{ padding: 7px 18px; border-radius: 4px; }}
QMenu::item:selected {{ background: {WASH}; color: {T1}; }}
QMenu::item:disabled {{ color: {T4}; }}
QMenu::separator {{ height: 1px; background: {LINE}; margin: 4px 8px; }}
"""


def apply(app) -> None:
    app.setStyleSheet(QSS)


def primary(button, on: bool = True):
    button.setProperty('primary', 'true' if on else 'false')
    button.style().unpolish(button)
    button.style().polish(button)
    return button
