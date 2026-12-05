"""Update checks and installs for the window. Network work runs off the UI thread."""

from __future__ import annotations

import shutil
import tempfile
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QObject, QProcess, QThread, QTimer, Signal

from faneditor.extras import Extra, ExtraError, download, install_command
from faneditor.gui.settings import settings

CACHE = Path.home() / ".cache" / "fan-editor"
DAY_MS = 24 * 60 * 60 * 1000
FIRST_CHECK_MS = 20_000  # let the desktop settle after login first


def _in_thread(owner: QObject, work: QObject) -> QThread:
    """Run ``work.run`` in a new thread; the thread ends when ``work.done`` fires."""
    thread = QThread(owner)
    work.moveToThread(thread)
    thread.started.connect(work.run)  # type: ignore[attr-defined]
    work.done.connect(thread.quit)  # type: ignore[attr-defined]
    thread.finished.connect(thread.deleteLater)
    thread.start()
    return thread


class _Check(QObject):
    done = Signal(list, str)  # apps with a newer release, error

    def __init__(self, check: Callable[[], list[Extra]]) -> None:
        super().__init__()
        self.check = check

    def run(self) -> None:
        from faneditor.updates import UpdateError

        try:
            self.done.emit(self.check(), "")
        except (UpdateError, OSError, ValueError) as e:
            self.done.emit([], str(e))


class UpdateChecker(QObject):
    """Looks for new releases at start-up and once a day (unless turned off)."""

    changed = Signal()  # ``available`` changed
    checked = Signal(str)  # a check finished: "" or the error

    def __init__(self, parent: QObject | None = None, check=None) -> None:
        super().__init__(parent)
        from faneditor.updates import check as default_check

        self._check = check or default_check
        self.available: dict[str, Extra] = {}
        self.busy = False
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.check_now)

    @staticmethod
    def enabled() -> bool:
        return bool(settings().value("check_updates", True, type=bool))

    @staticmethod
    def set_enabled(on: bool) -> None:
        settings().setValue("check_updates", on)

    def start(self) -> None:
        """Begin automatic checks (the first one shortly after start-up)."""
        if self.enabled():
            QTimer.singleShot(FIRST_CHECK_MS, self.check_now)
        self.timer.start(DAY_MS)

    def check_now(self, manual: bool = False) -> None:
        if self.busy or not (manual or self.enabled()):
            return
        self.busy = True
        self._work = _Check(self._check)
        self._work.done.connect(self._done)
        self._thread = _in_thread(self, self._work)

    def _done(self, found: list[Extra], error: str) -> None:
        self.busy = False
        if not error:
            new = {app.id: app for app in found}
            if new != self.available:
                self.available = new
                self.changed.emit()
        self.checked.emit(error)

    def installed(self, app_id: str) -> None:
        """An update was installed: stop offering it."""
        if self.available.pop(app_id, None) is not None:
            self.changed.emit()

    @staticmethod
    def should_notify(app: Extra) -> bool:
        """True once per new version, so the popup isn't repeated every day."""
        key = f"notified_update/{app.id}"
        if settings().value(key, "") == app.version:
            return False
        settings().setValue(key, app.version)
        return True


class _Download(QObject):
    done = Signal(str, str)  # verified archive, error

    def __init__(self, app: Extra) -> None:
        super().__init__()
        self.app = app

    def run(self) -> None:
        CACHE.mkdir(parents=True, exist_ok=True)
        work = Path(tempfile.mkdtemp(prefix=f"{self.app.id}-", dir=CACHE))
        try:
            self.done.emit(str(download(self.app, work)), "")
        except (ExtraError, OSError) as e:
            shutil.rmtree(work, ignore_errors=True)
            self.done.emit("", str(e))


class InstallJob(QObject):
    """Download, verify, then run the installer through pkexec (which asks for the password)."""

    progress = Signal(str)
    finished = Signal(bool, str)  # ok, error to show ("" if cancelled quietly)

    def __init__(self, app: Extra, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.app = app

    def start(self) -> None:
        self.progress.emit(f"Downloading {self.app.name} and checking its fingerprint…")
        self._work = _Download(self.app)
        self._work.done.connect(self._downloaded)
        self._thread = _in_thread(self, self._work)

    def _downloaded(self, archive: str, error: str) -> None:
        if error:
            self.finished.emit(False, error)
            return
        self.progress.emit(f"Installing {self.app.name}. Enter your password when asked…")
        self.run_command(install_command(Path(archive), self.app), cleanup=Path(archive).parent)

    def run_command(self, command: list[str], cleanup: Path | None = None) -> None:
        self.proc = QProcess(self)
        self.proc.setProgram(command[0])
        self.proc.setArguments(command[1:])

        def finished(code: int, _status) -> None:
            if cleanup is not None:
                shutil.rmtree(cleanup, ignore_errors=True)
            if code == 0:
                self.finished.emit(True, "")
                return
            err = bytes(self.proc.readAllStandardError().data()).decode(errors="replace")
            reason = err.strip()[-400:] or "The password may have been cancelled."
            self.finished.emit(False, f"That didn't finish (code {code}). {reason}")

        self.proc.finished.connect(finished)
        self.proc.start()


def restart_app(quit_app: Callable[[], None]) -> None:
    """Start a fresh Fan Editor once this one has quit (used after it updates itself)."""
    QProcess.startDetached("sh", ["-c", "sleep 2; exec fan-editor"])
    quit_app()
