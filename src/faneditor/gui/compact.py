"""The compact main window: everything most people need, in one small rectangle.

Modes (profiles), live temperatures, battery charge limit and keyboard brightness are one
click away. Anything deeper (fan curves, watts, colours, profile management) lives in the
Advanced settings window, which this window opens on the right page.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QColor, QIcon
from PySide6.QtWidgets import (
    QButtonGroup,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QSizePolicy,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from faneditor.gui import dialogs
from faneditor.gui.connection import Connection, ServiceError
from faneditor.gui.settings import settings
from faneditor.gui.style import display_font, heat_text_color, tabular, themed_icon, tokens
from faneditor.gui.widgets import HeatScale, charger_text

if TYPE_CHECKING:
    from faneditor.gui.window import MainWindow

ICON = Path(__file__).parent / "icons" / "fan-editor.svg"
MODE_ICONS = {
    "quiet": "power-profile-power-saver-symbolic",
    "low-power": "power-profile-power-saver-symbolic",
    "balanced": "power-profile-balanced-symbolic",
    "performance": "power-profile-performance-symbolic",
}
# Advanced window pages, by position in its sidebar.
PAGE_FANS, PAGE_POWER, PAGE_LIGHTING, PAGE_BATTERY, PAGE_PROFILES = 1, 2, 3, 4, 5
PAGE_EXTRAS, PAGE_SETTINGS = 6, 7


def _section(title: str, action: QPushButton | None = None) -> tuple[QWidget, QVBoxLayout]:
    """A group: heading row and content. Grouped by spacing, not boxed (no nested cards)."""
    frame = QWidget()
    lay = QVBoxLayout(frame)
    lay.setContentsMargins(2, 0, 2, 0)
    lay.setSpacing(8)
    head = QHBoxLayout()
    label = QLabel(title)
    label.setProperty("role", "h2")
    head.addWidget(label)
    head.addStretch(1)
    if action is not None:
        head.addWidget(action)
    lay.addLayout(head)
    return frame, lay


def _rule() -> QFrame:
    line = QFrame()
    line.setProperty("role", "rule")
    return line


def _link(text: str) -> QPushButton:
    b = QPushButton(text)
    b.setProperty("kind", "link")
    b.setCursor(Qt.CursorShape.PointingHandCursor)
    return b


def _choice(text: str) -> QPushButton:
    b = QPushButton(text)
    b.setCheckable(True)
    b.setProperty("kind", "choice")
    b.setMinimumHeight(30)
    return b


class SensorRow(QWidget):
    """One chip as a column: name, big temperature, thermometer bar, fan and power."""

    def __init__(self, name: str) -> None:
        super().__init__()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(2)
        label = QLabel(name)
        label.setProperty("role", "caption")
        lay.addWidget(label)
        self.temp = QLabel("—")
        self.temp.setFont(display_font(24))
        lay.addWidget(self.temp)
        self.scale = HeatScale()
        lay.addWidget(self.scale)
        facts = QHBoxLayout()
        facts.setSpacing(6)
        self.fan = QLabel("—")
        self.power = QLabel("")
        self.power.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        for w in (self.fan, self.power):
            w.setProperty("role", "hint")
            tabular(w)
        facts.addWidget(self.fan, 1)
        facts.addWidget(self.power)
        lay.addLayout(facts)

    def set(self, temp, rpm, watts, asleep_text: str = "—") -> None:
        self.scale.set_value(temp)
        if temp is None:
            self.temp.setText(asleep_text)
            self.temp.setStyleSheet(f"color: {tokens().muted}")
        else:
            self.temp.setText(f"{temp:.0f}°")
            color = heat_text_color(temp, tokens().inset)
            self.temp.setStyleSheet(f"color: {color.name()}")
        self.fan.setText("Fan off" if rpm == 0 else "—" if rpm is None else f"{rpm:,} RPM")
        self.power.setText("" if watts is None or temp is None else f"{watts:.0f} W")


class CompactWindow(QWidget):
    def __init__(self, conn: Connection, advanced: MainWindow) -> None:
        super().__init__()
        self.conn = conn
        self.advanced = advanced
        self.state: dict[str, Any] = {}
        self.config: dict[str, Any] = {}
        self.really_quit = False
        self.setObjectName("Compact")
        self.setWindowTitle("Fan Editor")
        self.setWindowIcon(QIcon(str(ICON)))
        self.resize(400, 560)
        self.setMinimumWidth(360)

        root = QVBoxLayout(self)
        root.setContentsMargins(12, 12, 12, 12)
        root.setSpacing(16)

        # ---- the readout band: brand and live sensors, dark in both themes
        head = QHBoxLayout()
        logo = QLabel()
        logo.setPixmap(QIcon(str(ICON)).pixmap(24, 24))
        head.addWidget(logo)
        brand = QLabel("Fan Editor")
        brand.setObjectName("Brand")
        head.addWidget(brand)
        head.addStretch(1)
        self.gear = QToolButton()
        self.gear.setToolTip("Advanced settings")
        self.gear.setAccessibleName("Open advanced settings")
        self.gear.setIconSize(QSize(18, 18))
        self.gear.clicked.connect(lambda: self.open_advanced(PAGE_FANS))
        head.addWidget(self.gear)
        root.addLayout(head)

        # Live readout: CPU and GPU side by side in one panel, split by a hairline.
        readout = QFrame()
        readout.setProperty("role", "panel")
        r_lay = QHBoxLayout(readout)
        r_lay.setContentsMargins(14, 10, 14, 12)
        r_lay.setSpacing(14)
        self.cpu = SensorRow("CPU")
        self.gpu = SensorRow("GPU")
        divider = QFrame()
        divider.setProperty("role", "vrule")
        r_lay.addWidget(self.cpu, 1)
        r_lay.addWidget(divider)
        r_lay.addWidget(self.gpu, 1)
        root.addWidget(readout)

        # Another program (asusd) is running: say so, with a one-click way to stop it.
        self.notice = QFrame()
        self.notice.setObjectName("Notice")
        self.notice.setStyleSheet(
            "#Notice { background:#fef3c7; border-radius:8px; } #Notice QLabel { color:#713f12; }"
        )
        n_lay = QHBoxLayout(self.notice)
        n_lay.setContentsMargins(10, 6, 6, 6)
        self.notice_text = QLabel()
        self.notice_text.setWordWrap(True)
        n_lay.addWidget(self.notice_text, 1)
        self.notice_btn = QPushButton()
        self.notice_btn.clicked.connect(self._stop_service)
        n_lay.addWidget(self.notice_btn)
        self.notice.hide()
        root.addWidget(self.notice)
        self._notice_service: str | None = None
        self._busy_service: str | None = None

        # After asusd was stopped: a quiet way to bring it back.
        self.restore_row = QWidget()
        r_lay = QHBoxLayout(self.restore_row)
        r_lay.setContentsMargins(2, 0, 2, 0)
        self.restore_text = QLabel("asusd is turned off by Fan Editor.")
        self.restore_text.setProperty("role", "hint")
        r_lay.addWidget(self.restore_text, 1)
        self.restore_btn = _link("Restore asusd")
        self.restore_btn.setToolTip("Turn asusd back on so it works like before")
        self.restore_btn.clicked.connect(self._restore_service)
        r_lay.addWidget(self.restore_btn)
        self.restore_row.hide()
        root.addWidget(self.restore_row)

        # A newer release of Fan Editor or an extra: one click to install it.
        self.update_row = QWidget()
        u_lay = QHBoxLayout(self.update_row)
        u_lay.setContentsMargins(2, 0, 2, 0)
        self.update_text = QLabel()
        self.update_text.setProperty("role", "hint")
        self.update_text.setWordWrap(True)
        u_lay.addWidget(self.update_text, 1)
        self.update_btn = _link("Update")
        self.update_btn.clicked.connect(self._install_update)
        u_lay.addWidget(self.update_btn)
        self.update_row.hide()
        root.addWidget(self.update_row)
        self._update_job = None
        advanced.updates.changed.connect(self._show_update)

        self.alert = QLabel()
        self.alert.setWordWrap(True)
        self.alert.setStyleSheet(
            "background:#fef3c7; color:#92400e; border-radius:8px; padding:6px 8px;"
        )
        self.alert.hide()
        root.addWidget(self.alert)

        # ---- mode
        edit_fans = _link("Fans and power")
        edit_fans.setToolTip("Edit the fan curves and power limits of this mode")
        edit_fans.clicked.connect(lambda: self.open_advanced(PAGE_FANS))
        frame, lay = _section("Mode", edit_fans)
        self.modes = QButtonGroup(self)
        self.modes.setExclusive(True)
        self.modes.buttonClicked.connect(lambda b: self._apply(b.property("profile")))
        self.mode_grid = QGridLayout()
        self.mode_grid.setSpacing(8)
        lay.addLayout(self.mode_grid)
        self.mode_hint = QLabel()
        self.mode_hint.setProperty("role", "caption")
        lay.addWidget(self.mode_hint)
        root.addWidget(frame)
        root.addWidget(_rule())

        # ---- graphics (only on laptops that can switch from Linux)
        self.gpu_frame, lay = _section("Graphics")
        row = QHBoxLayout()
        row.setSpacing(6)
        self.gpu_modes = QButtonGroup(self)
        self.gpu_modes.setExclusive(True)
        tips = {
            "eco": "NVIDIA GPU off: longest battery life",
            "standard": "Both GPUs: NVIDIA wakes up when a game needs it",
            "ultimate": "NVIDIA GPU only: fastest, uses more power. Needs a restart.",
        }
        for mode in ("eco", "standard", "ultimate"):
            b = _choice(mode.capitalize())
            b.setProperty("gpu_mode", mode)
            b.setToolTip(tips[mode])
            self.gpu_modes.addButton(b)
            row.addWidget(b, 1)
        self.gpu_modes.buttonClicked.connect(lambda b: self._gpu_mode(b.property("gpu_mode")))
        lay.addLayout(row)
        self.gpu_hint = QLabel()
        self.gpu_hint.setProperty("role", "caption")
        self.gpu_hint.setWordWrap(True)
        lay.addWidget(self.gpu_hint)
        root.addWidget(self.gpu_frame)
        self.gpu_rule = _rule()
        root.addWidget(self.gpu_rule)
        self.gpu_frame.hide()
        self.gpu_rule.hide()

        # ---- battery
        more_battery = _link("Battery settings")
        more_battery.clicked.connect(lambda: self.open_advanced(PAGE_BATTERY))
        frame, lay = _section("Battery", more_battery)
        self.battery_now = QLabel("—")
        self.battery_now.setProperty("role", "hint")
        tabular(self.battery_now)
        lay.addWidget(self.battery_now)
        row = QHBoxLayout()
        row.setSpacing(6)
        cap = QLabel("Stop charging at")
        row.addWidget(cap)
        row.addStretch(1)
        self.limits = QButtonGroup(self)
        self.limits.setExclusive(True)
        for pct in (60, 80, 100):
            b = _choice(f"{pct}%")
            b.setProperty("percent", pct)
            b.setMinimumWidth(56)
            self.limits.addButton(b)
            row.addWidget(b)
        self.limits.buttonClicked.connect(lambda b: self._battery(b.property("percent")))
        lay.addLayout(row)
        root.addWidget(frame)
        root.addWidget(_rule())

        # ---- keyboard
        colours = _link("Colours")
        colours.clicked.connect(lambda: self.open_advanced(PAGE_LIGHTING))
        frame, lay = _section("Keyboard", colours)
        row = QHBoxLayout()
        row.setSpacing(6)
        self.kb_color = QPushButton()
        self.kb_color.setFixedSize(30, 30)
        self.kb_color.setToolTip("Change colour and effect")
        self.kb_color.setAccessibleName("Change keyboard colour")
        self.kb_color.clicked.connect(lambda: self.open_advanced(PAGE_LIGHTING))
        row.addWidget(self.kb_color)
        row.addStretch(1)
        self.brightness = QButtonGroup(self)
        self.brightness.setExclusive(True)
        for level, text in enumerate(("Off", "Low", "Mid", "High")):
            b = _choice(text)
            b.setProperty("level", level)
            b.setMinimumWidth(52)
            self.brightness.addButton(b)
            row.addWidget(b)
        self.brightness.buttonClicked.connect(lambda b: self._brightness(b.property("level")))
        lay.addLayout(row)
        self.kb_hint = QLabel()
        self.kb_hint.setProperty("role", "caption")
        self.kb_hint.hide()
        lay.addWidget(self.kb_hint)
        root.addWidget(frame)

        root.addStretch(1)

        # ---- footer
        foot = QHBoxLayout()
        advanced_btn = QPushButton("Advanced settings")
        advanced_btn.clicked.connect(lambda: self.open_advanced(PAGE_FANS))
        foot.addWidget(advanced_btn)
        foot.addStretch(1)
        quit_btn = QPushButton("Quit")
        quit_btn.setProperty("kind", "quiet")
        quit_btn.setToolTip("Close Fan Editor completely. Your fan curves keep working.")
        quit_btn.clicked.connect(self.quit_app)
        foot.addWidget(quit_btn)
        root.addLayout(foot)

        conn.stateChanged.connect(lambda _s: self.reload())
        conn.sensorsUpdated.connect(self._on_sensors)
        advanced.profilesChanged.connect(lambda *_: self.reload())
        self.refresh_icons()
        self.reload()

    # ------------------------------------------------------------------ data

    def reload(self) -> None:
        try:
            self.state = self.conn.state()
            self.config = self.conn.config()
            sensors = self.conn.sensors()
        except ServiceError as e:
            self.state = {}
            self.alert.setText(str(e))
            self.alert.show()
            self.setEnabled(True)
            return
        self.alert.hide()
        self._update_notice()
        self._build_modes()
        self._update_battery()
        self._update_gpu()
        self._update_keyboard()
        self._on_sensors(sensors)
        conflicts = self.state.get("conflicts") or []
        if self.state.get("watchdog_tripped"):
            self.alert.setText("It got very hot: the firmware is controlling the fans for now.")
            self.alert.show()
        elif conflicts:
            self.alert.setText(
                "Another program keeps undoing your settings. See Advanced settings."
            )
            self.alert.show()

    def _update_notice(self) -> None:
        from faneditor.gui.services import LABELS

        if self._busy_service:
            return  # keep "Stopping…" visible until the call finishes
        fighter = next((s for s in self.state.get("services", []) if s.get("manageable")), None)
        self._notice_service = fighter["service"] if fighter else None
        self.notice_btn.setEnabled(True)
        if fighter is not None:
            label = LABELS.get(fighter["service"], fighter["service"])
            self.notice_text.setText(f"{label} is running and may undo your settings.")
            self.notice_btn.setText(f"Stop {label}")
            self.notice.show()
            self.restore_row.hide()
            return
        self.notice.hide()
        # asusd stopped by us: offer the way back.
        try:
            stopped = self.conn.service_status("asusd").get("state") == "masked"
        except ServiceError:
            stopped = False
        self.restore_row.setVisible(stopped)

    def _stop_service(self) -> None:
        from faneditor.gui.services import stop_service

        name = self._notice_service
        if name and stop_service(self, self.conn, name, self._service_done):
            self._busy_service = name
            self.notice_btn.setEnabled(False)
            self.notice_text.setText(f"Stopping {name}…")

    def _restore_service(self) -> None:
        from faneditor.gui.services import restore_service

        self._busy_service = "asusd"
        self.restore_btn.setEnabled(False)
        self.restore_text.setText("Restoring asusd…")
        restore_service(self, self.conn, "asusd", self._service_done)

    def _service_done(self, _ok: bool) -> None:
        self._busy_service = None
        self.restore_btn.setEnabled(True)
        self.restore_text.setText("asusd is turned off by Fan Editor.")
        self.reload()

    def _next_update(self):
        available = self.advanced.updates.available
        return available.get("fan-editor") or next(iter(available.values()), None)

    def _show_update(self) -> None:
        if self._update_job is not None:
            return  # keep the progress text until it finishes
        app = self._next_update()
        self.update_row.setVisible(app is not None)
        if app is not None:
            self.update_text.setText(f"{app.name} {app.version} is available.")
            self.update_btn.setText("Update")
            self.update_btn.setEnabled(True)

    def _install_update(self) -> None:
        from faneditor.gui.updates import InstallJob

        app = self._next_update()
        if app is None:
            return
        self._update_job = InstallJob(app, self)
        self._update_job.progress.connect(self.update_text.setText)
        self._update_job.finished.connect(lambda ok, err: self._update_done(app, ok, err))
        self.update_btn.setEnabled(False)
        self._update_job.start()

    def _update_done(self, app, ok: bool, error: str) -> None:
        from faneditor.gui.updates import restart_app

        self._update_job = None
        if not ok:
            QMessageBox.warning(self, "Fan Editor", error)
            self._show_update()
            return
        self.advanced.updates.installed(app.id)
        self._show_update()
        if app.id != "fan-editor":
            QMessageBox.information(self, "Fan Editor", f"{app.name} {app.version} is installed.")
        elif dialogs.confirm(
            self,
            f"Fan Editor {app.version} is installed",
            "Restart Fan Editor now to use the new version? Your settings are kept.",
            "Restart now",
        ):
            restart_app(self.quit_app)

    def _profiles(self) -> list[dict]:
        return self.config.get("profiles", [])

    def _active(self) -> dict | None:
        name = self.state.get("active_profile")
        return next((p for p in self._profiles() if p["name"] == name), None)

    def _build_modes(self) -> None:
        names = [p["name"] for p in self._profiles()]
        current = [b.property("profile") for b in self.modes.buttons()]
        if current != names:
            for b in self.modes.buttons():
                self.modes.removeButton(b)
                self.mode_grid.removeWidget(b)
                b.setParent(None)
                b.deleteLater()
            for i, p in enumerate(self._profiles()):
                b = QToolButton()
                b.setText(p["name"])
                b.setCheckable(True)
                b.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
                b.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
                b.setProperty("profile", p["name"])
                b.setProperty("kind", "mode")
                b.setProperty("mode", p.get("platform_profile") or "")
                b.setMinimumHeight(72)
                b.setIconSize(QSize(24, 24))
                self.modes.addButton(b)
                self.mode_grid.addWidget(b, i // 3, i % 3)
                b.show()
            self.refresh_icons()
        active = self.state.get("active_profile")
        for b in self.modes.buttons():
            b.setChecked(b.property("profile") == active)
        self.refresh_icons()
        mode = self.state.get("platform_profile")
        fan_modes = {v["mode"] for v in self.state.get("fans", {}).values()}
        if active is None:
            self.mode_hint.setText("No mode chosen: the firmware is in control.")
        else:
            fans = "your fan curves" if fan_modes == {"custom"} else "firmware fans"
            self.mode_hint.setText(f"{(mode or 'Unknown').capitalize()} power mode with {fans}.")

    def _update_gpu(self) -> None:
        gm = self.state.get("gpu_mode") or {}
        modes = gm.get("modes") or []
        self.gpu_frame.setVisible(bool(modes))
        self.gpu_rule.setVisible(bool(modes))
        if not modes:
            return
        target = gm.get("pending") or gm.get("mode")
        for b in self.gpu_modes.buttons():
            b.setVisible(b.property("gpu_mode") in modes)
            b.setChecked(b.property("gpu_mode") == target)
        if gm.get("pending"):
            self.gpu_hint.setText(
                f"Restart the laptop to switch to {gm['pending'].capitalize()} "
                f"(now {str(gm.get('mode')).capitalize()})."
            )
        else:
            hints = {"eco": "NVIDIA GPU is off.", "standard": "NVIDIA GPU wakes up when needed.",
                     "ultimate": "Using only the NVIDIA GPU."}  # fmt: skip
            self.gpu_hint.setText(hints.get(gm.get("mode") or "", ""))

    def _gpu_mode(self, mode: str) -> None:
        if mode == "ultimate" and not dialogs.confirm(
            self,
            "Switch to Ultimate?",
            "The laptop will use only the NVIDIA GPU after you restart it. It's faster but "
            "uses more battery. You can switch back the same way.",
            "Switch after restart",
        ):
            self._update_gpu()
            return
        try:
            self.conn.set_gpu_mode(mode)
        except ServiceError as e:
            QMessageBox.warning(self, "Fan Editor", str(e))
        self.reload()

    def _update_battery(self) -> None:
        limit = self.state.get("battery_limit")
        supported = bool(self.state.get("limits", {}).get("battery_limit"))
        for b in self.limits.buttons():
            b.setEnabled(supported)
            b.setChecked(b.property("percent") == limit)

    def _update_keyboard(self) -> None:
        lim = self.state.get("limits", {})
        has_kbd = lim.get("keyboard_max_brightness") is not None
        active = self._active()
        kb = (active or {}).get("keyboard") or {}
        level = self.state.get("keyboard_brightness")
        for b in self.brightness.buttons():
            b.setEnabled(has_kbd)
            b.setChecked(b.property("level") == level)
        color = kb.get("color", "#ffffff")
        rgb = bool(lim.get("keyboard_rgb"))
        self.kb_color.setVisible(rgb)
        self.kb_color.setStyleSheet(
            f"QPushButton {{ background: {color}; border: 2px solid {tokens().line};"
            " border-radius: 15px; padding: 0; }"
        )
        self.kb_hint.setText("" if has_kbd else "No keyboard backlight found.")
        self.kb_hint.setVisible(not has_kbd)

    def _on_sensors(self, s: dict) -> None:
        self.cpu.set(s.get("cpu_temp_c"), s.get("cpu_fan_rpm"), s.get("cpu_power_w"))
        self.gpu.set(
            s.get("gpu_temp_c"), s.get("gpu_fan_rpm"), s.get("gpu_power_w"), asleep_text="Asleep"
        )
        pct = s.get("battery_percent")
        charger = charger_text(s.get("on_ac"), "plugged in", "on battery")
        self.battery_now.setText(f"{pct}%, {charger}" if pct is not None else "No battery")

    # ------------------------------------------------------------------ actions

    def _run(self, fn) -> bool:
        try:
            fn()
        except ServiceError as e:
            QMessageBox.warning(self, "Fan Editor", str(e))
            self.reload()
            return False
        self.reload()
        return True

    def _apply(self, name: str) -> None:
        if self.advanced.dirty and self.advanced.editing == name:
            self.open_advanced(PAGE_FANS)
            self.advanced.apply_profile(name)  # asks about the unsaved changes
            self.reload()
            return
        self._run(lambda: self.conn.apply_profile(name))

    def _battery(self, percent: int) -> None:
        self._run(lambda: self.conn.set_battery_limit(percent))

    def _brightness(self, level: int) -> None:
        self._run(lambda: self.conn.set_keyboard_brightness(level))

    def open_advanced(self, page: int) -> None:
        a = self.advanced
        a.nav.setCurrentRow(page)
        a.showNormal()
        a.raise_()
        a.activateWindow()

    def refresh_icons(self) -> None:
        tk = tokens()
        self.gear.setIcon(themed_icon("emblem-system-symbolic", QColor(tk.muted)))
        for b in self.modes.buttons():
            name = MODE_ICONS.get(b.property("mode") or "", "emblem-system-symbolic")
            color = QColor(tk.accent_ink if b.isChecked() else tk.ink)
            b.setIcon(themed_icon(name, color))

    def changeEvent(self, event) -> None:  # noqa: N802
        from PySide6.QtCore import QEvent

        if event.type() == QEvent.Type.PaletteChange:
            self.refresh_icons()
        super().changeEvent(event)

    # ------------------------------------------------------------------ window

    def quit_app(self) -> None:
        from PySide6.QtWidgets import QApplication

        if self.advanced.dirty and not self.advanced.close():
            return
        self.really_quit = True
        self.advanced.really_quit = True
        self.advanced.close()
        QApplication.quit()

    def closeEvent(self, event) -> None:  # noqa: N802
        tray = getattr(self.advanced, "tray", None)
        background = settings().value("run_in_background", True, type=bool)
        if not self.really_quit and ((tray is not None and tray.isVisible()) or background):
            self.hide()
            event.ignore()
            return
        event.accept()
        self.quit_app()
