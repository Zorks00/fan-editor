"""Main window: sidebar, pages, and the "editing profile" bar with Save/Revert.

Editing model: the Fans, Power and Keyboard pages change a local *draft* of one profile.
Nothing is sent to the service until the user presses Save. Saving the active profile
applies it immediately (the service does that).
"""

from __future__ import annotations

import copy
from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QSize, Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from faneditor.core.models import ConfigError, profile_from_dict
from faneditor.core.validation import HardwareLimits, validate_profile
from faneditor.gui import dialogs
from faneditor.gui.connection import Connection, ServiceError
from faneditor.gui.pages import (
    BatteryPage,
    DashboardPage,
    ExtrasPage,
    FansPage,
    KeyboardPage,
    PowerPage,
    ProfilesPage,
    SettingsPage,
    banner,
)
from faneditor.gui.settings import settings
from faneditor.gui.style import themed_icon

NAV_ICONS = {
    "Overview": "go-home-symbolic",
    "Fans": "emblem-system-symbolic",
    "Power": "power-profile-performance-symbolic",
    "Lighting": "input-keyboard-symbolic",
    "Battery": "battery-level-80-symbolic",
    "Profiles": "document-properties-symbolic",
    "Extras": "application-x-addon-symbolic",
    "Settings": "preferences-system-symbolic",
}

PROFILE_PAGES = (FansPage, PowerPage, KeyboardPage)


def limits_from_state(state: dict) -> HardwareLimits:
    lim = state["limits"]
    return HardwareLimits(
        ranges={k: tuple(v) for k, v in lim["ranges"].items()},
        defaults=lim["defaults"],
        platform_profiles=tuple(lim["platform_profiles"]),
        keyboard_max_brightness=lim["keyboard_max_brightness"],
        keyboard_rgb=lim["keyboard_rgb"],
        fan_curves=tuple(lim["fan_curves"]),
        battery_limit=lim["battery_limit"],
    )


class NotConnectedPage(QWidget):
    retry = Signal()

    def __init__(self) -> None:
        super().__init__()
        lay = QVBoxLayout(self)
        lay.addStretch(1)
        self.message = QLabel()
        self.message.setWordWrap(True)
        self.message.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(self.message)
        b = QPushButton("Try again")
        b.clicked.connect(self.retry.emit)
        lay.addWidget(b, alignment=Qt.AlignmentFlag.AlignCenter)
        lay.addStretch(1)


class MainWindow(QMainWindow):
    profilesChanged = Signal(list, object)  # names, active (for the tray)
    sensorsChanged = Signal(dict)

    def __init__(self, conn: Connection) -> None:
        super().__init__()
        self.conn = conn
        self.notifier: Any = None  # set by app.main
        from faneditor.gui.updates import UpdateChecker

        self.updates = UpdateChecker(self)  # pages use it, so it comes first
        self.updates.changed.connect(self._updates_changed)
        from faneditor.gui.screen import RefreshSwitcher

        self.screen_rate = RefreshSwitcher(self)
        self.sensorsChanged.connect(self.screen_rate.on_sensors)
        self.tray: Any = None
        self.setWindowTitle("Advanced settings - Fan Editor")
        self.resize(940, 640)
        # No fixed minimum: the layout's own minimum keeps every button at full width.

        self.state_data: dict[str, Any] = {}
        self.config_data: dict[str, Any] = {}
        self.sensors_data: dict[str, Any] = {}
        self.limits: HardwareLimits | None = None
        self.editing: str | None = None
        self.draft: dict[str, Any] | None = None
        self.saved: dict[str, Any] | None = None  # draft as last loaded, to detect changes

        # ---- layout
        root = QWidget()
        root.setObjectName("Sidebar")
        outer = QHBoxLayout(root)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        side = QVBoxLayout()
        side.setContentsMargins(0, 14, 0, 12)
        side.setSpacing(10)
        brand = QHBoxLayout()
        brand.setContentsMargins(18, 0, 18, 6)
        logo = QLabel()
        from pathlib import Path

        from PySide6.QtGui import QIcon

        icon_path = Path(__file__).parent / "icons" / "fan-editor.svg"
        logo.setPixmap(QIcon(str(icon_path)).pixmap(26, 26))
        brand.addWidget(logo)
        name = QLabel("Fan Editor")
        name.setObjectName("Brand")
        brand.addWidget(name)
        brand.addStretch(1)
        side.addLayout(brand)
        self.nav = QListWidget()
        self.nav.setObjectName("Nav")
        self.nav.setFixedWidth(184)
        self.nav.setIconSize(QSize(18, 18))
        self.nav.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.nav.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.nav.setFrameShape(QListWidget.Shape.NoFrame)
        side.addWidget(self.nav, 1)
        self.service_label = QLabel()
        self.service_label.setProperty("role", "caption")
        self.service_label.setContentsMargins(20, 0, 12, 0)
        self.service_label.setWordWrap(True)
        side.addWidget(self.service_label)
        outer.addLayout(side)

        content = QWidget()
        content.setObjectName("Content")
        right = QVBoxLayout(content)
        right.setContentsMargins(0, 0, 0, 0)
        right.setSpacing(0)
        outer.addWidget(content, 1)

        self.edit_bar = QWidget()
        bar = QHBoxLayout(self.edit_bar)
        bar.setContentsMargins(22, 14, 22, 0)
        bar.setSpacing(8)
        editing = QLabel("Profile")
        editing.setProperty("role", "hint")
        bar.addWidget(editing)
        self.profile_combo = QComboBox()
        self.profile_combo.setMinimumWidth(150)
        self.profile_combo.activated.connect(
            lambda _: self.edit_profile(self.profile_combo.currentText())
        )
        bar.addWidget(self.profile_combo)
        self.active_label = QLabel()
        self.active_label.setProperty("role", "hint")
        bar.addWidget(self.active_label)
        bar.addStretch(1)
        self.apply_btn = QPushButton("Apply")
        self.apply_btn.setToolTip("Make this the active profile")
        self.apply_btn.clicked.connect(lambda: self.apply_profile(self.editing))
        # Rarely used: lives in a small menu so the bar never has to squeeze its buttons.
        from PySide6.QtWidgets import QMenu, QToolButton

        self.more_btn = QToolButton()
        self.more_btn.setAccessibleName("More profile actions")
        self.more_btn.setToolTip("More profile actions")
        self.more_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.more_btn.setMinimumSize(30, 30)
        more_menu = QMenu(self.more_btn)
        self.restore_btn = more_menu.addAction("Restore defaults", self.restore_defaults)
        self.restore_btn.setToolTip("Put this built-in profile back to how Fan Editor ships it")
        self.more_btn.setMenu(more_menu)
        self.revert_btn = QPushButton("Discard changes")
        self.revert_btn.clicked.connect(self.revert)
        self.save_btn = QPushButton("Save")
        self.save_btn.setProperty("kind", "primary")
        self.save_btn.setDefault(True)
        self.revert_btn.setProperty("kind", "quiet")
        self.save_btn.clicked.connect(self.save)
        for b in (self.apply_btn, self.revert_btn, self.save_btn, self.more_btn):
            bar.addWidget(b)
        right.addWidget(self.edit_bar)

        self.issues = banner("warning")
        issues_wrap = QWidget()
        iw = QHBoxLayout(issues_wrap)
        iw.setContentsMargins(22, 8, 22, 0)
        iw.addWidget(self.issues)
        right.addWidget(issues_wrap)

        self.stack = QStackedWidget()
        right.addWidget(self.stack, 1)

        self.pages = [
            DashboardPage(self),
            FansPage(self),
            PowerPage(self),
            KeyboardPage(self),
            BatteryPage(self),
            ProfilesPage(self),
            ExtrasPage(self),
            SettingsPage(self),
        ]
        for page in self.pages:
            self.nav.addItem(page.title)
            self.stack.addWidget(page)
        self.refresh_icons()
        self.notifier = None
        self.really_quit = False
        self.not_connected = NotConnectedPage()
        self.not_connected.retry.connect(self.reload)
        self.stack.addWidget(self.not_connected)
        self.nav.currentRowChanged.connect(self._show_page)
        self.nav.currentRowChanged.connect(lambda _: self.refresh_icons())
        self.setCentralWidget(root)
        self.statusBar().setSizeGripEnabled(False)

        conn.stateChanged.connect(self._on_state_signal)
        conn.sensorsUpdated.connect(self._on_sensors)
        conn.alert.connect(self._on_alert)

        # Poll as a fallback (signals cover normal operation).
        self.poll = QTimer(self)
        self.poll.timeout.connect(self._poll)
        self.poll.start(5000)

        self.nav.setCurrentRow(0)
        self.reload()

    # ------------------------------------------------------------------ helpers

    def page(self, cls):
        return next(p for p in self.pages if isinstance(p, cls))

    def run(self, fn: Callable[[], Any]) -> Any:
        """Run a service call; show its error to the user instead of crashing."""
        try:
            result = fn()
        except ServiceError as e:
            QMessageBox.warning(self, "Fan Editor", str(e))
            return None
        self.reload()
        return True if result is None else result

    @property
    def dirty(self) -> bool:
        return self.draft is not None and self.draft != self.saved

    def _show_page(self, row: int) -> None:
        if not self.state_data:
            self.stack.setCurrentWidget(self.not_connected)
            self.edit_bar.hide()
            return
        page = self.pages[row]
        self.stack.setCurrentWidget(page)
        self.edit_bar.setVisible(isinstance(page, PROFILE_PAGES))
        self._update_issues()

    # ------------------------------------------------------------------ loading

    def reload(self) -> None:
        try:
            self.state_data = self.conn.state()
            self.config_data = self.conn.config()
            self.sensors_data = self.conn.sensors()
        except ServiceError as e:
            self.state_data = {}
            self.service_label.setText("Service not running")
            self.not_connected.message.setText(str(e))
            self._show_page(self.nav.currentRow())
            return
        self.limits = limits_from_state(self.state_data)
        demo = self.state_data.get("backend") == "mock"
        self.service_label.setText("Demo laptop (simulated)" if demo else "Service running")
        names = [p["name"] for p in self.config_data.get("profiles", [])]
        active = self.state_data["active_profile"]

        if self.editing not in names:
            self.editing = active if active in names else (names[0] if names else None)
            self.draft = self.saved = None
        if not self.dirty:
            self._load_draft()

        self.profile_combo.blockSignals(True)
        self.profile_combo.clear()
        self.profile_combo.addItems(names)
        if self.editing:
            self.profile_combo.setCurrentText(self.editing)
        self.profile_combo.blockSignals(False)

        self.page(DashboardPage).set_profiles(names, active)
        profiles_page = self.page(ProfilesPage)
        profiles_page.set_profiles(names, active, self.state_data["auto_switch"])
        profiles_page.set_fn_link(
            names,
            self.state_data["limits"]["platform_profiles"],
            self.state_data["power_mode_link"],
        )
        for page in self.pages:
            page.on_state(self.state_data)
            page.on_sensors(self.sensors_data)
            page.on_draft(self.draft)
        self.profilesChanged.emit(names, active)
        self.sensorsChanged.emit(self.sensors_data)
        self._update_bar()
        self._show_page(self.nav.currentRow())

    def _load_draft(self) -> None:
        profile = next(
            (p for p in self.config_data.get("profiles", []) if p["name"] == self.editing), None
        )
        self.draft = copy.deepcopy(profile) if profile else None
        self.saved = copy.deepcopy(profile) if profile else None

    def _poll(self) -> None:
        if not self.state_data:
            self.reload()  # try to reconnect

    def _on_state_signal(self, state: dict) -> None:
        self.reload()

    def _on_sensors(self, sensors: dict) -> None:
        self.sensors_data = sensors
        for page in self.pages:
            page.on_sensors(sensors)
        self.sensorsChanged.emit(sensors)

    def refresh_icons(self) -> None:
        from PySide6.QtGui import QColor

        from faneditor.gui.style import tokens

        tk = tokens()
        self.more_btn.setIcon(themed_icon("view-more-symbolic", QColor(tk.muted)))
        for i, page in enumerate(self.pages):
            selected = self.nav.currentRow() == i
            tint = QColor(tk.accent if selected else tk.muted)
            self.nav.item(i).setIcon(themed_icon(NAV_ICONS.get(page.title, ""), tint))

    def changeEvent(self, event) -> None:  # noqa: N802
        from PySide6.QtCore import QEvent

        if event.type() == QEvent.Type.PaletteChange:
            self.refresh_icons()
        super().changeEvent(event)

    def _updates_changed(self) -> None:
        if self.notifier is None or not settings().value("notifications", True, type=bool):
            return
        for app in self.updates.available.values():
            if self.updates.should_notify(app):
                self.notifier.notify(
                    f"{app.name} {app.version} is available. Open Fan Editor to update.",
                    replace=False,
                )

    def _on_alert(self, level: str, message: str) -> None:
        self.statusBar().showMessage(message, 15000)
        from PySide6.QtWidgets import QApplication

        if self.notifier is None or QApplication.activeWindow() is not None:
            return  # one of our windows is in front: the status line is enough
        if settings().value("notifications", True, type=bool):
            self.notifier.notify(message, urgent=level == "error", replace=level == "info")

    # ------------------------------------------------------------------ editing

    def edit_profile(self, name: str | None) -> None:
        if name == self.editing:
            return
        if self.dirty and not self._confirm_discard():
            self.profile_combo.setCurrentText(self.editing or "")
            return
        self.editing = name
        self._load_draft()
        for page in self.pages:
            page.on_draft(self.draft)
        self.profile_combo.setCurrentText(name or "")
        if not isinstance(self.stack.currentWidget(), PROFILE_PAGES):
            self.nav.setCurrentRow(1)  # jump to Fans
        self._update_bar()

    def edit_draft(self, changes: dict[str, Any], refresh: bool = True) -> None:
        """Pages call this with the keys they changed; None removes a key."""
        if self.draft is None:
            return
        for key, value in changes.items():
            if value is None or value == {}:
                self.draft.pop(key, None)
            else:
                self.draft[key] = value
        if refresh:
            for page in self.pages:
                page.on_draft(self.draft)
        self._update_bar()

    def _validation(self):
        if self.draft is None or self.limits is None:
            return None
        try:
            return validate_profile(profile_from_dict(self.draft), self.limits)
        except ConfigError as e:
            from faneditor.core.validation import Issue, ValidationResult

            return ValidationResult([Issue("error", "profile", str(e))])

    def _update_issues(self) -> None:
        result = self._validation()
        issues = result.issues if result else []
        show = isinstance(self.stack.currentWidget(), PROFILE_PAGES) and bool(issues)
        if show:
            lines = [("⛔ " if i.severity == "error" else "⚠ ") + i.message for i in issues]
            self.issues.setText("\n".join(lines))
        self.issues.setVisible(bool(show))

    def _update_bar(self) -> None:
        active = self.state_data.get("active_profile")
        is_active = self.editing is not None and self.editing == active
        self.active_label.setText("Active now" if is_active else "Not active")
        result = self._validation()
        self.save_btn.setEnabled(self.dirty and bool(result and result.ok))
        self.save_btn.setText("Save and apply" if is_active else "Save")
        self.revert_btn.setEnabled(self.dirty)
        builtin = self.editing in self.state_data.get("builtin_profiles", [])
        self.restore_btn.setVisible(builtin)
        self.restore_btn.setEnabled(builtin and self._differs_from_preset())
        self.more_btn.setVisible(builtin)
        self.apply_btn.setVisible(self.editing is not None and not is_active)
        self.setWindowTitle(f"Advanced settings{' (unsaved)' if self.dirty else ''} - Fan Editor")
        self._update_issues()

    def save(self) -> None:
        if self.draft is None:
            return
        draft = copy.deepcopy(self.draft)
        try:
            self.conn.save_profile(draft)
        except ServiceError as e:
            QMessageBox.warning(self, "Couldn't save", str(e))
            return
        self.saved = copy.deepcopy(draft)
        self.statusBar().showMessage(f"Saved “{draft['name']}”", 5000)
        self.reload()

    def _differs_from_preset(self) -> bool:
        from faneditor.core.models import profile_to_dict
        from faneditor.core.presets import PRESETS

        preset = next((p for p in PRESETS if p.name == self.editing), None)
        return preset is not None and self.draft != profile_to_dict(preset)

    def restore_defaults(self) -> None:
        name = self.editing
        if name is None:
            return
        if not dialogs.confirm(
            self,
            f"Restore “{name}” to its defaults?",
            "Your changes to this built-in profile are replaced by the original settings.",
            "Restore defaults",
        ):
            return
        self.saved = self.draft  # discard local edits without asking again
        if self.run(lambda: self.conn.restore_profile(name)):
            self._load_draft()
            for page in self.pages:
                page.on_draft(self.draft)
            self._update_bar()
            self.statusBar().showMessage(f"“{name}” is back to its original settings", 5000)

    def revert(self) -> None:
        self._load_draft()
        for page in self.pages:
            page.on_draft(self.draft)
        self._update_bar()

    def _confirm_discard(self) -> bool:
        answer = QMessageBox.question(
            self,
            "Unsaved changes",
            f"Discard your unsaved changes to '{self.editing}'?",
            QMessageBox.StandardButton.Discard | QMessageBox.StandardButton.Cancel,
        )
        return answer == QMessageBox.StandardButton.Discard

    # ------------------------------------------------------------------ actions

    def apply_profile(self, name: str | None) -> None:
        if not name:
            return
        if name == self.editing and self.dirty:
            answer = QMessageBox.question(
                self, "Unsaved changes",
                f"'{name}' has unsaved changes. Save them before applying?",
                QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard
                | QMessageBox.StandardButton.Cancel,
            )  # fmt: skip
            if answer == QMessageBox.StandardButton.Cancel:
                self.reload()
                return
            if answer == QMessageBox.StandardButton.Save:
                self.save()
            else:
                self.revert()
        if self.run(lambda: self.conn.apply_profile(name)):
            self.statusBar().showMessage(f"Applied “{name}”", 5000)
            if not self.dirty and name != self.editing:
                self.editing = name  # follow the applied profile in the editor
                self.reload()

    def set_battery_limit(self, percent: int) -> None:
        if self.run(lambda: self.conn.set_battery_limit(percent)):
            self.statusBar().showMessage(f"Battery will stop charging at {percent}%", 5000)

    def reset_to_firmware(self) -> None:
        if dialogs.confirm(
            self,
            "Reset to firmware?",
            "The laptop's own fan curves and default power limits take over. Your profiles "
            "are kept, and no profile will be active.",
            "Reset to firmware",
        ):
            self.run(self.conn.reset_to_firmware)

    def quit_app(self) -> None:
        self.really_quit = True
        if self.close():
            from PySide6.QtWidgets import QApplication

            QApplication.quit()

    def closeEvent(self, event) -> None:  # noqa: N802
        if self.dirty and not self._confirm_discard():
            event.ignore()
            return
        if not self.really_quit:
            # The compact window is the main one; closing Advanced settings just hides it.
            self.hide()
            event.ignore()
            return
        event.accept()
