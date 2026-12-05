"""GUI-only preferences (stored per user by Qt, not in the system config)."""

from __future__ import annotations

from PySide6.QtCore import QSettings


def settings() -> QSettings:
    return QSettings("fan-editor", "fan-editor")
