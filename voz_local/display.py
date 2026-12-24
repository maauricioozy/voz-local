"""Escolha transitória do monitor, sem alterar preferências persistidas."""

from PySide6.QtCore import QPoint
from PySide6.QtGui import QCursor, QGuiApplication


def screen_for_destination(native, origin=None):
    point = native.screen_point(origin)
    if isinstance(point, tuple) and len(point) == 2:
        screen = QGuiApplication.screenAt(QPoint(*point))
        if screen is not None:
            return screen
    return QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
