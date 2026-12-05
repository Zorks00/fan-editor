"""Switch the built-in screen to 60 Hz on battery and back to its highest rate on the charger.

Runs in the app (the refresh rate belongs to the desktop session), so it works while Fan
Editor is open or running in the background. Display calls run in a worker thread.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable

from PySide6.QtCore import QObject, Signal

from faneditor import display
from faneditor.gui.settings import settings

log = logging.getLogger("fan-editor")
KEY = "screen_refresh_auto"


class RefreshSwitcher(QObject):
    applied = Signal(float)  # new rate in Hz
    failed = Signal(str)

    def __init__(self, parent: QObject | None = None, detect: Callable | None = None) -> None:
        super().__init__(parent)
        self._detect = detect or (lambda: display.detect())
        self._on_ac: bool | None = None
        self.last_error = ""
        self.failed.connect(self._remember_error)

    def _remember_error(self, text: str) -> None:
        self.last_error = text

    @staticmethod
    def enabled() -> bool:
        return bool(settings().value(KEY, False, type=bool))

    def set_enabled(self, on: bool) -> None:
        settings().setValue(KEY, on)
        if self._on_ac is not None:
            # Turning it off puts the screen back to its full rate.
            self._apply(self._on_ac if on else True)

    def supported(self) -> bool:
        return self._detect() is not None

    def on_sensors(self, sensors: dict) -> None:
        on_ac = sensors.get("on_ac")
        if on_ac is None or on_ac == self._on_ac:
            return
        self._on_ac = bool(on_ac)
        if self.enabled():
            self._apply(self._on_ac)

    def _apply(self, on_ac: bool) -> None:
        def work() -> None:
            try:
                found = self._detect()
                if found is None:
                    raise display.DisplayError(
                        "changing the refresh rate isn't supported on this desktop"
                    )
                rate = display.apply_for_power(on_ac, found)
            except (display.DisplayError, OSError, TimeoutError) as e:
                log.warning("refresh rate: %s", e)
                self.failed.emit(str(e))
                return
            if rate is not None:
                log.info("refresh rate set to %.0f Hz (%s)", rate, "AC" if on_ac else "battery")
                self.applied.emit(rate)

        self._worker = threading.Thread(target=work, name="refresh-rate", daemon=True)
        self._worker.start()
