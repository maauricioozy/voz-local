"""Estado do atalho Ctrl+Alt: não captura nem armazena texto digitado."""

from __future__ import annotations
import time


class ModifierChord:
    """Alt esquerdo evita tratar AltGr como ditado; requer soltar para rearmar."""

    def __init__(self, delay: float = 0.12) -> None:
        self.delay = delay
        self.armed = False
        self.active = False
        self.pending: float | None = None

    def update(
        self,
        ctrl: bool,
        alt: bool,
        *,
        altgr: bool = False,
        shift: bool = False,
        win: bool = False,
        other: bool = False,
        now: float | None = None,
    ) -> str | None:
        now = time.monotonic() if now is None else now
        if not ctrl and not alt and not altgr:
            was_active = self.active
            self.active = False
            self.pending = None
            self.armed = True
            return 'released' if was_active else None
        if altgr or shift or win or other:
            was_active = self.active
            self.active = False
            self.pending = None
            self.armed = False
            return 'cancelled' if was_active else None
        if not self.armed:
            return None
        if ctrl and alt:
            if self.active:
                return None
            if self.pending is None:
                self.pending = now
            if now - self.pending >= self.delay:
                self.active = True
                self.pending = None
                return 'pressed'
            return None
        if self.active or self.pending is not None:
            was_active = self.active
            self.active = False
            self.pending = None
            self.armed = False
            return 'released' if was_active else None
        return None


class TapChord:
    """Mãos livres: duas teclas tocadas juntas e soltas sem nenhuma outra. Dispara ao soltar.

    Atalhos do Windows como Ctrl+Win+D ou Ctrl+Win+setas usam uma terceira tecla e nunca
    disparam. Segurar mais que max_hold também não dispara. Exige soltar tudo para rearmar.
    """

    def __init__(self, max_hold: float = 2.0) -> None:
        self.max_hold = max_hold
        self.armed = False
        self.both_at: float | None = None
        self.spoiled = False

    def update(self, a: bool, b: bool, *, blocked: bool = False, now: float | None = None) -> str | None:
        now = time.monotonic() if now is None else now
        if not a and not b:
            fire = (
                self.armed
                and self.both_at is not None
                and not self.spoiled
                and now - self.both_at <= self.max_hold
            )
            self.armed = True
            self.both_at = None
            self.spoiled = False
            return 'tapped' if fire else None
        if not self.armed:
            return None
        if blocked:
            self.spoiled = True
            return None
        if a and b and self.both_at is None:
            self.both_at = now
            return 'down'
        return None


class ComboTap:
    """Várias teclas tocadas juntas e soltas sem nenhuma outra (Ctrl + Shift + Win da correção).
    Dispara ao soltar tudo, se todas estiveram apertadas ao mesmo tempo. Exige soltar tudo para rearmar."""

    def __init__(self, size: int, max_hold: float = 2.0) -> None:
        self.size = size
        self.max_hold = max_hold
        self.armed = False
        self.all_at: float | None = None
        self.spoiled = False

    def update(
        self, keys: tuple[bool, ...], *, blocked: bool = False, now: float | None = None
    ) -> str | None:
        now = time.monotonic() if now is None else now
        if not any(keys):
            fire = (
                self.armed
                and self.all_at is not None
                and not self.spoiled
                and now - self.all_at <= self.max_hold
            )
            self.armed = True
            self.all_at = None
            self.spoiled = False
            return 'tapped' if fire else None
        if not self.armed:
            return None
        if blocked:
            self.spoiled = True
            return None
        if len(keys) == self.size and all(keys) and self.all_at is None:
            self.all_at = now
            return 'down'
        return None
