"""Stopping and restoring other programs that fight Fan Editor (asusd, NoteBook FanControl).

These calls can wait on a password prompt, so they run without blocking the window and report
back through ``on_done(ok)``.
"""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtWidgets import QMessageBox, QWidget

from faneditor.gui import dialogs
from faneditor.gui.connection import Connection

LABELS = {"asusd": "asusd", "nbfc": "NoteBook FanControl"}


def stop_service(
    parent: QWidget, conn: Connection, name: str, on_done: Callable[[bool], None]
) -> bool:
    """Ask, then stop in the background. Returns False if the user cancelled."""
    label = LABELS.get(name, name)
    if not dialogs.confirm(
        parent,
        f"Stop {label}?",
        f"{label} stops now and won't start again until you restore it. Fan Editor then "
        "handles fan curves, power limits, battery limit and lighting on its own. "
        "You can turn it back on any time with Restore.",
        f"Stop {label}",
    ):
        return False
    _run(parent, conn, name, False, on_done)
    return True


def restore_service(
    parent: QWidget, conn: Connection, name: str, on_done: Callable[[bool], None]
) -> None:
    """Turn it back on so it works like before."""
    _run(parent, conn, name, True, on_done)


def _run(parent, conn, name, enabled, on_done) -> None:
    def done(_result, error: str) -> None:
        if error:
            QMessageBox.warning(parent, "Fan Editor", error)
        on_done(not error)

    conn.call_async("SetServiceEnabled", name, enabled, done=done)
