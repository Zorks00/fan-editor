#!/usr/bin/env python3
"""Render README screenshots from the demo laptop (no hardware or service needed).

.venv/bin/python scripts/screenshots.py      -> docs/screenshots/*.png
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from PySide6.QtCore import QSettings  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

OUT = ROOT / "docs" / "screenshots"


def main() -> int:
    # Keep the user's real app settings out of the pictures.
    QSettings.setPath(QSettings.Format.NativeFormat, QSettings.Scope.UserScope,
                      tempfile.mkdtemp(prefix="fe-shots-"))  # fmt: skip
    app = QApplication([sys.argv[0]])
    from faneditor.gui.compact import (
        PAGE_BATTERY,
        PAGE_FANS,
        PAGE_LIGHTING,
        PAGE_POWER,
        CompactWindow,
    )
    from faneditor.gui.connection import DemoConnection
    from faneditor.gui.style import apply_theme, force_theme
    from faneditor.gui.window import MainWindow

    apply_theme(app)
    OUT.mkdir(parents=True, exist_ok=True)
    conn = DemoConnection(Path(tempfile.mkdtemp()) / "config.toml")
    conn.timer.stop()
    conn.apply_profile("Balanced")
    backend = conn.controller.backend
    backend.set_load(0.55, 0.35)
    for _ in range(40):
        backend.tick(1.0)
    conn.controller.tick()
    # The demo pretends asusd is running; leave that warning out of the pictures.
    conn.controller.services = []
    conn.controller._check_services = lambda force=False: None

    win = MainWindow(conn)
    compact = CompactWindow(conn, win)

    def shot(widget, name: str, size: tuple[int, int]) -> None:
        widget.resize(*size)
        widget.show()
        for _ in range(5):
            app.processEvents()
        widget.grab().save(str(OUT / f"{name}.png"))
        print(f"docs/screenshots/{name}.png")

    for dark in (False, True):
        force_theme(app, dark)
        suffix = "-dark" if dark else ""
        compact.reload()
        win.reload()
        shot(compact, f"main{suffix}", (400, 700))
        for page, name in ((PAGE_FANS, "fans"), (PAGE_POWER, "power"),
                           (PAGE_LIGHTING, "keyboard"), (PAGE_BATTERY, "battery")):  # fmt: skip
            win.nav.setCurrentRow(page)
            shot(win, f"{name}{suffix}", (940, 640))
    compact.really_quit = win.really_quit = True
    return 0


if __name__ == "__main__":
    sys.exit(main())
