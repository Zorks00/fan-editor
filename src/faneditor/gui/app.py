"""``fan-editor``: the desktop app.

fan-editor            talk to the installed faneditord service
fan-editor --demo     simulated laptop inside the app (no service, no hardware)
fan-editor --session  talk to a development service started with faneditord --mock --session
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from PySide6.QtGui import QAction, QActionGroup, QIcon
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

from faneditor import __version__
from faneditor.gui.compact import CompactWindow
from faneditor.gui.connection import Connection, DBusConnection, DemoConnection
from faneditor.gui.notify import Notifier
from faneditor.gui.style import apply_theme
from faneditor.gui.window import MainWindow

APP_ID = "io.github.zorks00.FanEditor"
ICON = Path(__file__).parent / "icons" / "fan-editor.svg"


class Tray(QSystemTrayIcon):
    """Tray icon with a quick profile switcher. Only used if the desktop has a tray."""

    def __init__(self, window: MainWindow, conn: Connection, main=None) -> None:
        super().__init__(window.windowIcon(), window)
        self.window = window
        self.main = main or window  # the window to open from the tray
        self.menu = QMenu()
        self.setContextMenu(self.menu)
        self.activated.connect(self._activated)
        window.profilesChanged.connect(self._rebuild)
        window.sensorsChanged.connect(self._tooltip)
        conn.alert.connect(self._alert)
        self._rebuild([], None)

    def _rebuild(self, names: list, active) -> None:
        self.menu.clear()
        group = QActionGroup(self.menu)
        for name in names:
            action = QAction(name, self.menu, checkable=True, checked=name == active)
            action.triggered.connect(lambda _=False, n=name: self.window.apply_profile(n))
            group.addAction(action)
            self.menu.addAction(action)
        if names:
            self.menu.addSeparator()
        self.menu.addAction("Hand back to firmware", self.window.reset_to_firmware)
        self.menu.addAction("Open Fan Editor", self._show)
        self.menu.addAction("Quit", lambda: getattr(self.main, "quit_app", QApplication.quit)())

    def _tooltip(self, s: dict) -> None:
        def t(v):
            return "—" if v is None else f"{v:.0f} °C"

        self.setToolTip(f"Fan Editor\nCPU {t(s.get('cpu_temp_c'))}   GPU {t(s.get('gpu_temp_c'))}")

    def _alert(self, level: str, message: str) -> None:
        icon = {
            "error": QSystemTrayIcon.MessageIcon.Critical,
            "warning": QSystemTrayIcon.MessageIcon.Warning,
        }.get(level, QSystemTrayIcon.MessageIcon.Information)
        self.showMessage("Fan Editor", message, icon, 8000)

    def _activated(self, reason) -> None:
        if reason == QSystemTrayIcon.ActivationReason.Trigger:
            self._show()

    def _show(self) -> None:
        _show(self.main)


def _instance_name() -> str:
    return f"fan-editor-{os.getuid()}"


def _activate_running_instance() -> bool:
    sock = QLocalSocket()
    sock.connectToServer(_instance_name())
    if not sock.waitForConnected(300):
        return False
    sock.write(b"show\n")
    sock.waitForBytesWritten(300)
    sock.disconnectFromServer()
    return True


def _listen_for_other_instances(window) -> QLocalServer:
    QLocalServer.removeServer(_instance_name())  # stale socket from a crash
    server = QLocalServer(window)
    server.listen(_instance_name())

    def on_connection() -> None:
        conn = server.nextPendingConnection()
        conn.readyRead.connect(lambda: _show(window))
        conn.disconnected.connect(conn.deleteLater)

    server.newConnection.connect(on_connection)
    return server


def _show(window) -> None:
    window.showNormal()
    window.raise_()
    window.activateWindow()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="fan-editor", description="Fan Editor desktop app")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument("--demo", action="store_true", help="simulated laptop, no service needed")
    parser.add_argument("--session", action="store_true", help="use a session-bus dev service")
    parser.add_argument(
        "--background", "--minimized", action="store_true", help="start without opening the window"
    )
    args, qt_args = parser.parse_known_args(argv if argv is not None else sys.argv[1:])

    # Identity first: Qt registers the app ID with the desktop portal while the application
    # object is being created, and the portal accepts only one registration per connection.
    # Setting it afterwards made Qt try again and log "Connection already associated".
    QApplication.setApplicationName("Fan Editor")
    QApplication.setApplicationVersion(__version__)
    QApplication.setDesktopFileName(APP_ID)
    from faneditor.gui.pages import migrate_autostart

    migrate_autostart()
    app = QApplication([sys.argv[0], *qt_args])
    if not args.demo and _activate_running_instance():
        return 0  # an instance is already running; we asked it to show its window
    app.setWindowIcon(QIcon(str(ICON)))
    apply_theme(app)

    conn: Connection = DemoConnection() if args.demo else DBusConnection(session=args.session)
    window = MainWindow(conn)  # "Advanced settings"
    window.notifier = Notifier()
    compact = CompactWindow(conn, window)
    if args.demo:
        compact.setWindowTitle("Fan Editor (demo)")
    else:
        server = _listen_for_other_instances(compact)  # noqa: F841 - kept alive by its parent

    window.tray = None
    if QSystemTrayIcon.isSystemTrayAvailable():
        window.tray = Tray(window, conn, main=compact)
        window.tray.show()
    # Closing the window hides it (see MainWindow.closeEvent); quit via Settings or the tray.
    app.setQuitOnLastWindowClosed(False)

    if not args.demo:
        window.updates.start()
    if not args.background:
        compact.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
