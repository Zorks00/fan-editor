"""The app's pages. Profile pages (Fans, Power, Keyboard) edit ``window.draft``; the window
owns saving. Battery, Profiles and Settings apply immediately.

Layout rules: compact margins, one line per setting, long explanations live in tooltips
(the small info buttons) instead of paragraphs on the page.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import QObject, QSize, Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QButtonGroup,
    QComboBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QMenu,
    QMessageBox,
    QPushButton,
    QSlider,
    QSpinBox,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from faneditor.backends.base import GPU_MODE_LABELS, GPU_MODES
from faneditor.core.models import KeyboardMode, KeyboardSpeed
from faneditor.core.presets import PRESETS
from faneditor.gui import dialogs
from faneditor.gui.widgets import (
    CPU_COLOR,
    GPU_COLOR,
    ColorWheel,
    CurveEditor,
    HeatScale,
    HistoryGraph,
    KeyboardPreview,
    Switch,
    charger_text,
)

if TYPE_CHECKING:
    from faneditor.extras import Extra
    from faneditor.gui.window import MainWindow

SWATCHES = [
    ("#ffffff", "White"), ("#ff0000", "Red"), ("#ff6a00", "Orange"), ("#ffd400", "Yellow"),
    ("#7cff00", "Lime"), ("#00ff6a", "Green"), ("#00e5ff", "Cyan"), ("#0066ff", "Blue"),
    ("#5b00ff", "Indigo"), ("#c000ff", "Purple"), ("#ff00a8", "Pink"), ("#ff4d4d", "Coral"),
]  # fmt: skip


# --------------------------------------------------------------------------- small helpers


def heading(text: str) -> QLabel:
    label = QLabel(text)
    label.setProperty("role", "h1")
    return label


def hint(text: str) -> QLabel:
    label = QLabel(text)
    label.setWordWrap(True)
    label.setProperty("role", "hint")
    return label


def info(text: str) -> QToolButton:
    """A small info icon that explains a setting in a tooltip (click also shows it)."""
    from faneditor.gui.style import themed_icon, tokens

    b = QToolButton()
    b.setIcon(themed_icon("dialog-information-symbolic", QColor(tokens().muted), 16))
    b.setIconSize(QSize(14, 14))
    b.setMinimumSize(24, 24)  # WCAG 2.5.8 target size
    b.setAccessibleName("More information")
    b.setAutoRaise(True)
    b.setToolTip(f"<p style='max-width:320px'>{text}</p>")
    b.setCursor(Qt.CursorShape.WhatsThisCursor)
    b.clicked.connect(lambda: _show_tip(b))
    return b


def _show_tip(widget: QWidget) -> None:
    from PySide6.QtWidgets import QToolTip

    QToolTip.showText(widget.mapToGlobal(widget.rect().bottomLeft()), widget.toolTip(), widget)


def _menu_button(text: str) -> QPushButton:
    """A button that opens a menu, with a drawn chevron rather than a text glyph."""
    from faneditor.gui.style import themed_icon, tokens

    b = QPushButton(text)
    b.setIcon(themed_icon("pan-down-symbolic", QColor(tokens().muted), 16))
    b.setIconSize(QSize(12, 12))
    b.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
    return b


def banner(level: str) -> QLabel:
    label = QLabel()
    label.setWordWrap(True)
    colors = {
        "error": ("#fee2e2", "#991b1b"),
        "warning": ("#fef3c7", "#92400e"),
        "info": ("#dbeafe", "#1e3a8a"),
    }
    bg, fg = colors[level]
    label.setStyleSheet(f"background:{bg}; color:{fg}; border-radius:6px; padding:6px 8px;")
    label.hide()
    return label


class Segmented(QWidget):
    """Joined toggle buttons (like a tab bar), e.g. CPU | GPU or Silent | Balanced | Gaming."""

    selected = Signal(str)

    def __init__(self, items: list[tuple[str, str]] | None = None) -> None:
        super().__init__()
        self.lay = QHBoxLayout(self)
        self.lay.setContentsMargins(0, 0, 0, 0)
        self.lay.setSpacing(0)
        self.group = QButtonGroup(self)
        self.group.setExclusive(True)
        self.group.buttonClicked.connect(lambda b: self.selected.emit(b.property("key")))
        self.set_items(items or [])

    def set_items(
        self, items: list[tuple[str, str]], current: str | None = None, size: str = "normal"
    ) -> None:
        existing = [(b.property("key"), b.text()) for b in self.group.buttons()]
        if existing == list(items):
            self.set_current(current)  # same buttons: just update which one is on
            return
        for b in self.group.buttons():
            self.group.removeButton(b)
            self.lay.removeWidget(b)
            b.setParent(None)
            b.deleteLater()
        for i, (key, label) in enumerate(items):
            b = QPushButton(label)
            b.setCheckable(True)
            b.setProperty("key", key)
            b.setProperty(
                "segment", "first" if i == 0 else "last" if i == len(items) - 1 else "mid"
            )
            b.setChecked(key == current)
            if size == "large":  # the overview's mode buttons: the app's main control
                b.setMinimumHeight(40)
                b.setMinimumWidth(110)
                f = b.font()
                f.setPointSizeF(11)
                b.setFont(f)
            self.group.addButton(b)
            self.lay.addWidget(b)
            b.show()

    def set_current(self, key: str | None) -> None:
        for b in self.group.buttons():
            b.setChecked(b.property("key") == key)

    def buttons(self) -> list[QPushButton]:
        return [b for b in self.group.buttons() if isinstance(b, QPushButton)]


class Page(QWidget):
    title = ""

    def __init__(self, window: MainWindow) -> None:
        super().__init__()
        self.setObjectName("Page")
        self.main = window
        self.layout_ = QVBoxLayout(self)
        self.layout_.setContentsMargins(22, 12, 22, 16)
        self.layout_.setSpacing(12)
        self.header = QHBoxLayout()
        self.header.addWidget(heading(self.title))
        self.header.addStretch(1)
        self.layout_.addLayout(self.header)

    # Called by the window when data changes.
    def on_state(self, st: dict) -> None: ...
    def on_sensors(self, s: dict) -> None: ...
    def on_draft(self, draft: dict | None) -> None: ...


# --------------------------------------------------------------------------- dashboard


class Tile(QFrame):
    """Big number with a small caption and a detail line."""

    def __init__(self, caption: str, color: QColor | None = None) -> None:
        super().__init__()
        self.setProperty("role", "tile")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 8, 12, 8)
        lay.setSpacing(0)
        lay.addWidget(hint(caption))
        self.value = QLabel("—")
        f = self.value.font()
        f.setPointSizeF(f.pointSizeF() * 1.7)
        f.setBold(True)
        self.value.setFont(f)
        if color is not None:
            self.value.setStyleSheet(f"color: {color.name()}")
        lay.addWidget(self.value)
        self.detail = hint("")
        lay.addWidget(self.detail)


def _num(value: Any, unit: str = "", fmt: str = "{:.0f}") -> str:
    return "—" if value is None else fmt.format(value) + unit


class SensorPanel(QFrame):
    """One chip: temperature on the heat scale, then fan speed and power."""

    def __init__(self, caption: str) -> None:
        from faneditor.gui.style import display_font

        super().__init__()
        self.setProperty("role", "panel")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 12, 16, 14)
        lay.setSpacing(4)
        top = QHBoxLayout()
        name = QLabel(caption)
        name.setProperty("role", "h2")
        top.addWidget(name)
        top.addStretch(1)
        self.temp = QLabel("—")
        self.temp.setFont(display_font(26))
        top.addWidget(self.temp)
        lay.addLayout(top)
        self.scale = HeatScale()
        lay.addWidget(self.scale)
        facts = QHBoxLayout()
        facts.setSpacing(24)
        self.fan = Readout("Fan")
        self.power = Readout("Power")
        facts.addWidget(self.fan)
        facts.addWidget(self.power)
        facts.addStretch(1)
        lay.addLayout(facts)

    def set_temp(self, temp: float | None, empty_text: str = "—") -> None:
        from faneditor.gui.style import heat_text_color, tokens

        self.scale.set_value(temp)
        if temp is None:
            self.temp.setText(empty_text)
            self.temp.setStyleSheet(f"color: {tokens().muted}")
        else:
            self.temp.setText(f"{temp:.0f}°")
            self.temp.setStyleSheet(f"color: {heat_text_color(temp, tokens().inset).name()}")


class Readout(QWidget):
    """A small caption above a number in the display face."""

    def __init__(self, caption: str, size: float = 15) -> None:
        from faneditor.gui.style import display_font

        super().__init__()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 4, 0, 4)
        lay.setSpacing(0)
        cap = QLabel(caption)
        cap.setProperty("role", "caption")
        lay.addWidget(cap)
        self.value = QLabel("—")
        self.value.setFont(display_font(size))
        lay.addWidget(self.value)

    def set(self, text: str) -> None:
        self.value.setText(text)


class ServiceNotice(QFrame):
    """A warning about another program, with a button to stop it when we can."""

    def __init__(self, window: MainWindow, service: dict) -> None:
        from faneditor.gui.services import LABELS, stop_service

        super().__init__()
        self.setObjectName("Notice")
        self.setStyleSheet(
            "#Notice { background:#fef3c7; border-radius:8px; } #Notice QLabel { color:#713f12; }"
        )
        lay = QHBoxLayout(self)
        lay.setContentsMargins(10, 8, 8, 8)
        text = QLabel(service["message"])
        text.setWordWrap(True)
        text.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        lay.addWidget(text, 1)
        if service.get("manageable"):
            name = service["service"]
            self.stop = QPushButton(f"Stop {LABELS.get(name, name)}")

            def clicked() -> None:
                def done(_ok: bool) -> None:
                    self.stop.setEnabled(True)
                    window.reload()

                if stop_service(window, window.conn, name, done):
                    self.stop.setEnabled(False)
                    self.stop.setText("Stopping…")

            self.stop.clicked.connect(clicked)
            lay.addWidget(self.stop, 0, Qt.AlignmentFlag.AlignVCenter)


class DashboardPage(Page):
    title = "Overview"

    def __init__(self, window: MainWindow) -> None:
        super().__init__(window)
        self.mode_hint = hint("")
        self.header.addWidget(self.mode_hint)

        self.profiles = Segmented()
        self.profiles.selected.connect(window.apply_profile)
        modes = QHBoxLayout()
        modes.addWidget(self.profiles)
        modes.addStretch(1)
        self.layout_.addLayout(modes)

        self.alert = banner("error")
        self.layout_.addWidget(self.alert)
        self.services = QVBoxLayout()
        self.services.setSpacing(6)
        self.layout_.addLayout(self.services)
        self._service_names: list[str] = []

        row = QHBoxLayout()
        row.setSpacing(12)
        self.cpu = SensorPanel("CPU")
        self.gpu = SensorPanel("GPU")
        row.addWidget(self.cpu, 3)
        row.addWidget(self.gpu, 3)
        battery = QVBoxLayout()
        battery.setSpacing(0)
        self.battery = Readout("Battery")
        self.battery_detail = hint("")
        battery.addStretch(1)
        battery.addWidget(self.battery)
        battery.addWidget(self.battery_detail)
        battery.addStretch(1)
        row.addLayout(battery, 2)
        self.layout_.addLayout(row)

        self.graph = HistoryGraph([("CPU", CPU_COLOR), ("GPU", GPU_COLOR)])
        self.layout_.addWidget(self.graph, 1)

        bottom = QHBoxLayout()
        self.status = hint("")
        bottom.addWidget(self.status, 1)
        reset = QPushButton("Reset to firmware")
        reset.setProperty("kind", "quiet")
        reset.setToolTip("Fans use the firmware's own curves and power limits go back to default")
        reset.clicked.connect(window.reset_to_firmware)
        bottom.addWidget(reset)
        self.layout_.addLayout(bottom)

    # kept for the tray/tests: the buttons of the profile switcher
    @property
    def profile_buttons(self) -> QButtonGroup:
        return self.profiles.group

    def set_profiles(self, names: list[str], active: str | None) -> None:
        self.profiles.set_items([(n, n) for n in names], active, size="large")

    def on_state(self, st: dict) -> None:
        msgs = []
        if st.get("watchdog_tripped"):
            msgs.append(
                "It got very hot, so the firmware is controlling the fans until temperatures "
                "drop below 85 °C."
            )
        if st.get("conflicts"):
            labels = {"cpu": "CPU fan curve", "gpu": "GPU fan curve", "battery": "battery limit"}
            what = " and ".join(labels.get(c) or str(c) for c in st["conflicts"])
            msgs.append(
                f"Another program (probably asusd) keeps changing the {what}. "
                "Close it, then apply your profile again."
            )
        self.alert.setText("\n".join(msgs))
        self.alert.setVisible(bool(msgs))
        self._show_services(st.get("services", []))
        mode = st.get("platform_profile")
        self.mode_hint.setText(f"Power mode: {mode}" if mode else "")
        modes = {v["mode"] for v in st.get("fans", {}).values()}
        self.status.setText(
            "Your fan curves are active."
            if modes == {"custom"}
            else "The firmware is controlling the fans."
            if modes == {"firmware"}
            else ""
        )
        self._limit = st.get("battery_limit")

    def _show_services(self, services: list[dict]) -> None:
        names = [s["message"] for s in services]
        if names == self._service_names:
            return
        self._service_names = names
        while self.services.count():
            item = self.services.takeAt(0)
            if item is not None and (w := item.widget()) is not None:
                w.deleteLater()
        for s in services:
            self.services.addWidget(ServiceNotice(self.main, s))

    def on_sensors(self, s: dict) -> None:
        def rpm(v):
            return "—" if v is None else ("off" if v == 0 else f"{v:,} RPM")

        def watts(v):
            return "—" if v is None else f"{v:.0f} W"

        self.cpu.set_temp(s.get("cpu_temp_c"))
        self.cpu.fan.set(rpm(s.get("cpu_fan_rpm")))
        self.cpu.power.set(watts(s.get("cpu_power_w")))
        gpu_temp = s.get("gpu_temp_c")
        self.gpu.set_temp(gpu_temp, empty_text="Asleep")
        self.gpu.fan.set(rpm(s.get("gpu_fan_rpm")))
        self.gpu.power.set(watts(s.get("gpu_power_w")) if gpu_temp is not None else "—")
        pct = s.get("battery_percent")
        self.battery.set("—" if pct is None else f"{pct}%")
        charger = charger_text(s.get("on_ac"), "Plugged in", "On battery")
        limit = getattr(self, "_limit", None)
        extra = f", stops at {limit}%" if limit and limit < 100 else ""
        self.battery_detail.setText(charger + extra)
        self.graph.add("CPU", s.get("cpu_temp_c"))
        self.graph.add("GPU", gpu_temp)


# --------------------------------------------------------------------------- fans


# One slider from quietest to coolest; the curves come from core.presets.
LEVELS = (
    ("Quietest", "Silent most of the time; runs warmer"),
    ("Quiet", "Quiet for everyday use"),
    ("Balanced", "A balance of noise and temperature"),
    ("Cool", "Cooler, a bit louder; good for gaming"),
    ("Coolest", "As cool as possible; loudest"),
)


def level_curve(level: int) -> list[list[int]]:
    from faneditor.core.presets import level_pairs

    return level_pairs(level)


def curve_level(pairs: list[list[int]] | None) -> int | None:
    """Which slider level produced this curve, or None for a hand-made curve."""
    for level in range(len(LEVELS)):
        if pairs == level_curve(level):
            return level
    return None


class FansPage(Page):
    title = "Fans"

    def __init__(self, window: MainWindow) -> None:
        super().__init__(window)
        self.fan = "cpu"

        bar = QHBoxLayout()
        self.fan_switch = Segmented([("cpu", "CPU fan"), ("gpu", "GPU fan")])
        self.fan_switch.set_current("cpu")
        self.fan_switch.selected.connect(self.select_fan)
        bar.addWidget(self.fan_switch)
        bar.addStretch(1)
        self.firmware = Switch("Let the laptop decide")
        self.firmware.setToolTip("Turn on to use the laptop's own fan behaviour instead")
        self.firmware.toggled.connect(self._toggle_firmware)
        bar.addWidget(self.firmware)
        self.layout_.addLayout(bar)

        # The simple control: one slider, five plain-language levels.
        self.simple = QWidget()
        s_lay = QVBoxLayout(self.simple)
        s_lay.setContentsMargins(0, 0, 0, 0)
        s_lay.setSpacing(4)
        question = QLabel("How should this fan behave?")
        question.setProperty("role", "h2")
        s_lay.addWidget(question)
        row = QHBoxLayout()
        quieter = QLabel("Quieter")
        quieter.setProperty("role", "hint")
        cooler = QLabel("Cooler")
        cooler.setProperty("role", "hint")
        self.level = QSlider(Qt.Orientation.Horizontal)
        self.level.setRange(0, len(LEVELS) - 1)
        self.level.setPageStep(1)
        self.level.setTickPosition(QSlider.TickPosition.TicksBelow)
        self.level.setAccessibleName("Fan behaviour, from quieter to cooler")
        self.level.valueChanged.connect(self._level_changed)
        row.addWidget(quieter)
        row.addWidget(self.level, 1)
        row.addWidget(cooler)
        s_lay.addLayout(row)
        self.level_text = QLabel()
        s_lay.addWidget(self.level_text)
        self.layout_.addWidget(self.simple)

        self.editor = CurveEditor()
        self.editor.changed.connect(self._edited)
        self.editor.focused.connect(self._describe)
        self.layout_.addWidget(self.editor, 1)

        # A sentence that says what the graph means right now.
        self.explain = QLabel()
        self.explain.setWordWrap(True)
        self.layout_.addWidget(self.explain)

        tools = QHBoxLayout()
        self.custom = Switch("Edit points myself")
        self.custom.setToolTip("Drag the dots on the graph to fine-tune the fan")
        self.custom.toggled.connect(self._toggle_custom)
        tools.addWidget(self.custom)
        tools.addStretch(1)
        self.copy = QPushButton("Copy to GPU fan")
        self.copy.setProperty("kind", "quiet")
        self.copy.clicked.connect(self._copy_other)
        tools.addWidget(self.copy)
        self.layout_.addLayout(tools)
        self._loading = False

    # kept for tests and callers that used the old buttons
    @property
    def fan_buttons(self) -> QButtonGroup:
        return self.fan_switch.group

    def select_fan(self, fan: str) -> None:
        self.fan = fan
        self.fan_switch.set_current(fan)
        self.editor.color = CPU_COLOR if fan == "cpu" else GPU_COLOR
        self.copy.setText(f"Copy to {'GPU' if fan == 'cpu' else 'CPU'} fan")
        self.on_draft(self.main.draft)
        self.on_sensors(self.main.sensors_data)

    def on_draft(self, draft: dict | None) -> None:
        curve = (draft or {}).get(f"{self.fan}_fan")
        self._loading = True
        self.firmware.setChecked(curve is None)
        level = curve_level(curve)
        if level is not None:
            self.level.setValue(level)
        self._loading = False
        self.editor.set_points(curve)
        on = curve is not None and draft is not None
        self.simple.setEnabled(on)
        self.custom.setEnabled(on)
        self.editor.set_editable(on and self.custom.isChecked())
        self.copy.setVisible(on and self.custom.isChecked())
        if curve is None:
            self.level_text.setText("")
        elif level is None:
            self.level_text.setText(
                "<b>Fine-tuned</b>: set by hand. Move the slider to pick a level."
            )
        else:
            name, what = LEVELS[level]
            self.level_text.setText(f"<b>{name}</b>: {what}")
        self._describe(None)
        self.setEnabled(draft is not None)

    def on_sensors(self, s: dict) -> None:
        self.editor.set_current_temp((s or {}).get(f"{self.fan}_temp_c"))
        if self.editor._hover is None and self.editor._drag is None:
            self._describe(None)

    def _describe(self, point) -> None:
        from faneditor.core.models import FanCurve
        from faneditor.gui.widgets import speed_word

        pairs = self.editor.points()
        if not pairs:
            self.explain.setText("The laptop picks the fan speed by itself.")
            return
        if point is not None:
            temp, pct = point
            self.explain.setText(
                f"When it reaches <b>{temp}°C</b>, the fan runs at <b>{pct}%</b> "
                f"({speed_word(pct)}). Up = cooler but louder, down = quieter but warmer."
            )
            return
        now = self.editor._current_temp
        if now is None:
            self.explain.setText("The line shows how fast the fan spins as it gets hotter.")
            return
        pct = round(FanCurve.from_pairs(pairs).percent_at(now))
        chip = self.fan.upper()
        self.explain.setText(
            f"Right now the {chip} is <b>{now:.0f}°C</b>, so the fan runs at <b>{pct}%</b> "
            f"({speed_word(pct)}). The line shows how fast it spins as it gets hotter."
        )

    def _level_changed(self, level: int) -> None:
        if self._loading:
            return
        self.main.edit_draft({f"{self.fan}_fan": level_curve(level)})

    def _toggle_custom(self, on: bool) -> None:
        self.on_draft(self.main.draft)

    def _edited(self, pairs: list) -> None:
        self.main.edit_draft({f"{self.fan}_fan": pairs}, refresh=False)
        if curve_level(pairs) is None:
            self.level_text.setText(
                "<b>Fine-tuned</b>: set by hand. Move the slider to pick a level."
            )

    def _toggle_firmware(self, checked: bool) -> None:
        if self._loading:
            return
        if checked:
            self.main.edit_draft({f"{self.fan}_fan": None})
        else:
            self.main.edit_draft({f"{self.fan}_fan": level_curve(2)})

    def _use_preset(self, preset) -> None:
        curve = preset.cpu_fan if self.fan == "cpu" else preset.gpu_fan
        self.main.edit_draft({f"{self.fan}_fan": curve.to_pairs()})

    def _copy_other(self) -> None:
        other = "gpu" if self.fan == "cpu" else "cpu"
        self.main.edit_draft({f"{other}_fan": self.editor.points() or None})


# --------------------------------------------------------------------------- power


class LimitRow(QObject):
    """One setting on one line: label, info | slider | value | Default."""

    changed = Signal(object)  # int, or None for "firmware default"

    def __init__(self, label: str, explanation: str, unit: str) -> None:
        super().__init__()
        self.label = QLabel(label)
        self.info = info(explanation)
        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.spin = QSpinBox()
        self.spin.setSuffix(f" {unit}")
        self.spin.setMinimumWidth(76)
        self.spin.setButtonSymbols(QSpinBox.ButtonSymbols.NoButtons)
        self.spin.setAlignment(Qt.AlignmentFlag.AlignRight)
        self.default = Switch("Default")
        self.slider.valueChanged.connect(self.spin.setValue)
        self.spin.valueChanged.connect(self.slider.setValue)
        self.spin.valueChanged.connect(lambda v: self._emit())
        self.default.toggled.connect(lambda _: self._emit())
        self._loading = False
        self.default_value: int | None = None

    def place(self, grid: QGridLayout, row: int) -> None:
        name = QHBoxLayout()
        name.setSpacing(2)
        name.addWidget(self.label)
        name.addWidget(self.info)
        name.addStretch(1)
        grid.addLayout(name, row, 0)
        grid.addWidget(self.slider, row, 1)
        grid.addWidget(self.spin, row, 2)
        grid.addWidget(self.default, row, 3)

    def setVisible(self, visible: bool) -> None:  # noqa: N802
        for w in (self.label, self.info, self.slider, self.spin, self.default):
            w.setVisible(visible)

    def configure(self, lo: int, hi: int, default: int | None) -> None:
        self._loading = True
        for w in (self.slider, self.spin):
            w.setRange(lo, hi)
        self.default_value = default
        self.default.setText(f"Default ({default})" if default else "Default")
        self.default.setToolTip("Use the laptop's factory value")
        self._loading = False

    def set_value(self, value: int | None) -> None:
        self._loading = True
        self.default.setChecked(value is None)
        self.spin.setValue(
            value if value is not None else (self.default_value or self.spin.minimum())
        )
        self.slider.setEnabled(value is not None)
        self.spin.setEnabled(value is not None)
        self._loading = False

    def _emit(self) -> None:
        on_default = self.default.isChecked()
        self.slider.setEnabled(not on_default)
        self.spin.setEnabled(not on_default)
        if not self._loading:
            self.changed.emit(None if on_default else self.spin.value())


POWER_ROWS = [
    ("power", "pl1", "ppt_pl1_spl", "CPU sustained",
     "PL1: what the CPU may use during long loads like gaming or rendering.", "W"),
    ("power", "pl2", "ppt_pl2_sppt", "CPU short boost",
     "PL2: extra power for a few seconds at the start of a load. Must be at least PL1.", "W"),
    ("power", "pl3", "ppt_pl3_fppt", "CPU fast boost",
     "PL3: very short bursts (under a second). Must be at least PL2.", "W"),
    ("gpu", "dynamic_boost_w", "nv_dynamic_boost", "GPU Dynamic Boost",
     "Extra watts the GPU can borrow from the CPU when the CPU isn't busy. Laptop GPUs "
     "can't take a hard watt cap; this is the main way to raise or lower GPU power.", "W"),
    ("gpu", "temp_target_c", "nv_temp_target", "GPU temp target",
     "The GPU slows itself down to stay under this temperature.", "°C"),
]  # fmt: skip


class PowerPage(Page):
    title = "Power"

    def __init__(self, window: MainWindow) -> None:
        super().__init__(window)
        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(10)
        grid.setColumnStretch(1, 1)
        grid.addWidget(QLabel("Power mode"), 0, 0)
        self.mode = QComboBox()
        self.mode.setToolTip(
            "The firmware's quiet / balanced / performance mode. Fn+F5 also switches it."
        )
        self.mode.currentIndexChanged.connect(self._mode_changed)
        grid.addWidget(self.mode, 0, 1, 1, 3, alignment=Qt.AlignmentFlag.AlignLeft)
        self.rows: dict[str, LimitRow] = {}
        for i, (table, key, attr, label, explanation, unit) in enumerate(POWER_ROWS, start=1):
            row = LimitRow(label, explanation, unit)
            row.changed.connect(lambda v, t=table, k=key: self._changed(t, k, v))
            row.place(grid, i)
            self.rows[attr] = row
        self.overdrive_label = QLabel("Screen overdrive")
        grid.addWidget(self.overdrive_label, len(POWER_ROWS) + 1, 0)
        self.overdrive = QComboBox()
        self.overdrive.setToolTip(
            "Faster pixel response for less motion blur in games. Off gives the cleanest image "
            "for everyday use."
        )
        for text, value in (("Don't change", None), ("On", True), ("Off", False)):
            self.overdrive.addItem(text, value)
        self.overdrive.currentIndexChanged.connect(self._overdrive_changed)
        grid.addWidget(self.overdrive, len(POWER_ROWS) + 1, 1, 1, 3,
                       alignment=Qt.AlignmentFlag.AlignLeft)  # fmt: skip
        self.layout_.addLayout(grid)
        self.unsupported = hint("Power limits are not supported on this laptop.")
        self.unsupported.hide()
        self.layout_.addWidget(self.unsupported)

        # Graphics mode is for the whole laptop, not part of a profile, so it applies at once.
        self.layout_.addSpacing(12)
        self.layout_.addWidget(heading("Graphics mode"))
        gpu_row = QHBoxLayout()
        self.gpu_now = QLabel("—")
        gpu_row.addWidget(self.gpu_now)
        gpu_row.addStretch(1)
        self.gpu_buttons: dict[str, QPushButton] = {}
        for mode in GPU_MODES:
            b = QPushButton(mode.capitalize())
            b.setToolTip(GPU_MODE_LABELS[mode])
            b.clicked.connect(lambda _=False, m=mode: self._gpu_mode(m))
            self.gpu_buttons[mode] = b
            gpu_row.addWidget(b)
        self.layout_.addLayout(gpu_row)
        self.gpu_note = hint("")
        self.layout_.addWidget(self.gpu_note)
        self.layout_.addStretch(1)
        self._choices: list[str] = []

    def _gpu_mode(self, mode: str) -> None:
        if mode == "ultimate" and not dialogs.confirm(
            self,
            "Switch to Ultimate?",
            "The laptop will use only the NVIDIA GPU after you restart it.",
            "Switch after restart",
        ):
            return
        self.main.run(lambda: self.main.conn.set_gpu_mode(mode))
        self.main.reload()

    def _show_gpu(self, gm: dict) -> None:
        modes = gm.get("modes") or []
        now = gm.get("mode")
        text = f"Now: <b>{now.capitalize()}</b>" if now else "Now: unknown"
        if gm.get("pending"):
            text += f", <b>{gm['pending'].capitalize()}</b> after the next restart"
        self.gpu_now.setText(text)
        for mode, b in self.gpu_buttons.items():
            b.setVisible(mode in modes)
            b.setEnabled(mode != (gm.get("pending") or now))
        if modes:
            self.gpu_note.setText(
                "Eco turns the NVIDIA GPU off (close games and GPU apps first). Ultimate "
                "needs a restart. This is new: please report problems on GitHub."
            )
        else:
            self.gpu_note.setText(gm.get("note") or "")

    def on_state(self, st: dict) -> None:
        self._show_gpu(st.get("gpu_mode") or {})
        lim = st["limits"]
        has_overdrive = bool(lim.get("panel_overdrive"))
        self.overdrive_label.setVisible(has_overdrive)
        self.overdrive.setVisible(has_overdrive)
        for (_, _, attr, *_), row in zip(POWER_ROWS, self.rows.values(), strict=True):
            rng = lim["ranges"].get(attr)
            row.setVisible(rng is not None)
            if rng:
                row.configure(rng[0], rng[1], lim["defaults"].get(attr))
        self.unsupported.setVisible(not lim["ranges"])
        if lim["platform_profiles"] != self._choices:
            self._choices = lim["platform_profiles"]
            self.mode.blockSignals(True)
            self.mode.clear()
            self.mode.addItem("Don't change", None)
            for c in self._choices:
                self.mode.addItem(c.capitalize(), c)
            self.mode.blockSignals(False)
        self.on_draft(self.main.draft)

    def on_draft(self, draft: dict | None) -> None:
        self.setEnabled(draft is not None)
        d = draft or {}
        for table, key, attr, *_ in POWER_ROWS:
            self.rows[attr].set_value(d.get(table, {}).get(key))
        self.mode.blockSignals(True)
        idx = self.mode.findData(d.get("platform_profile"))
        self.mode.setCurrentIndex(max(idx, 0))
        self.mode.blockSignals(False)
        self.overdrive.blockSignals(True)
        self.overdrive.setCurrentIndex(max(self.overdrive.findData(d.get("panel_overdrive")), 0))
        self.overdrive.blockSignals(False)

    def _changed(self, table: str, key: str, value: int | None) -> None:
        current = dict((self.main.draft or {}).get(table, {}))
        if value is None:
            current.pop(key, None)
        else:
            current[key] = value
        self.main.edit_draft({table: current}, refresh=False)

    def _mode_changed(self) -> None:
        self.main.edit_draft({"platform_profile": self.mode.currentData()}, refresh=False)

    def _overdrive_changed(self) -> None:
        self.main.edit_draft({"panel_overdrive": self.overdrive.currentData()}, refresh=False)


# --------------------------------------------------------------------------- keyboard


class KeyboardPage(Page):
    title = "Lighting"

    def __init__(self, window: MainWindow) -> None:
        super().__init__(window)
        self.enabled = Switch("Set lighting with this profile")
        self.enabled.setToolTip("When off, switching to this profile leaves the keyboard as it is")
        self.enabled.toggled.connect(self._toggle)
        self.header.addWidget(self.enabled)

        self.preview = KeyboardPreview()
        self.layout_.addWidget(self.preview)

        body = QHBoxLayout()
        body.setSpacing(16)
        wheel_col = QHBoxLayout()
        self.wheel = ColorWheel()
        self.wheel.colorChanged.connect(self._preview_color)
        self.wheel.colorPicked.connect(lambda c: self._set("color", c.name()))
        wheel_col.addWidget(self.wheel, 1)
        self.value = QSlider(Qt.Orientation.Vertical)
        self.value.setRange(0, 255)
        self.value.setToolTip("Colour brightness (darker ↔ brighter)")
        self.value.valueChanged.connect(self.wheel.set_value)
        self.value.sliderReleased.connect(lambda: self._set("color", self.wheel.color().name()))
        wheel_col.addWidget(self.value)
        body.addLayout(wheel_col, 3)

        side = QGridLayout()
        side.setVerticalSpacing(8)
        swatches = QGridLayout()
        swatches.setSpacing(4)
        for i, (color, name) in enumerate(SWATCHES):
            b = QPushButton()
            b.setFixedSize(26, 26)
            b.setToolTip(f"{name} ({color})")
            b.setAccessibleName(f"Use {name.lower()}")
            b.setStyleSheet(
                f"QPushButton {{ background:{color}; border:1px solid rgba(0,0,0,60);"
                " border-radius:13px; }"
            )
            b.clicked.connect(lambda _=False, c=color: self._set("color", c))
            swatches.addWidget(b, i // 6, i % 6)
        side.addLayout(swatches, 0, 0, 1, 2)
        self.hex = QLineEdit()
        self.hex.setPlaceholderText("#rrggbb")
        self.hex.setMaxLength(7)
        self.hex.editingFinished.connect(self._hex_entered)
        side.addWidget(QLabel("Colour"), 1, 0)
        side.addWidget(self.hex, 1, 1)
        self.mode = QComboBox()
        for m in KeyboardMode:
            self.mode.addItem(m.value.replace("_", " ").capitalize(), m.value)
        self.speed = QComboBox()
        for s in KeyboardSpeed:
            self.speed.addItem(s.value.capitalize(), s.value)
        self.brightness = QSlider(Qt.Orientation.Horizontal)
        self.brightness.setRange(0, 3)
        self.brightness.setPageStep(1)
        self.brightness.setTickPosition(QSlider.TickPosition.TicksBelow)
        for row, (label, w) in enumerate(
            [("Effect", self.mode), ("Speed", self.speed), ("Brightness", self.brightness)],
            start=2,
        ):
            side.addWidget(QLabel(label), row, 0)
            side.addWidget(w, row, 1)
        side.setRowStretch(5, 1)
        side.setColumnStretch(1, 1)
        self.side = QWidget()
        self.side.setLayout(side)
        body.addWidget(self.side, 2)
        self.body = QWidget()
        self.body.setLayout(body)
        self.layout_.addWidget(self.body, 1)

        self.mode.currentIndexChanged.connect(lambda _: self._set("mode", self.mode.currentData()))
        self.speed.currentIndexChanged.connect(
            lambda _: self._set("speed", self.speed.currentData())
        )
        self.brightness.valueChanged.connect(lambda v: self._set("brightness", v))
        self.no_rgb = hint("This keyboard has no RGB; only brightness applies.")
        self.no_rgb.hide()
        self.layout_.addWidget(self.no_rgb)
        self._loading = False
        self._max = 3

    def on_state(self, st: dict) -> None:
        lim = st["limits"]
        self._max = lim.get("keyboard_max_brightness") or 3
        self.brightness.setRange(0, self._max)
        rgb = bool(lim.get("keyboard_rgb"))
        for w in (self.wheel, self.value, self.hex, self.mode, self.speed):
            w.setEnabled(rgb)
        self.no_rgb.setVisible(not rgb)

    def _kb(self) -> dict:
        return (self.main.draft or {}).get("keyboard") or {}

    def on_draft(self, draft: dict | None) -> None:
        self.setEnabled(draft is not None)
        kb = (draft or {}).get("keyboard")
        self._loading = True
        self.enabled.setChecked(kb is not None)
        self.body.setEnabled(kb is not None)
        kb = kb or {}
        color = QColor(kb.get("color", "#ffffff"))
        self.wheel.set_color(color)
        self.value.setValue(color.value())
        self.hex.setText(color.name())
        self.mode.setCurrentIndex(max(self.mode.findData(kb.get("mode", "static")), 0))
        self.speed.setCurrentIndex(max(self.speed.findData(kb.get("speed", "medium")), 0))
        self.brightness.setValue(kb.get("brightness", self.brightness.maximum()))
        self._loading = False
        self._update_preview(color)

    def _update_preview(self, color: QColor | None = None) -> None:
        kb = self._kb()
        self.preview.set_state(
            color or QColor(kb.get("color", "#ffffff")),
            kb.get("mode", "static"),
            kb.get("speed", "medium"),
            kb.get("brightness", self._max),
            self._max,
            lit=self.enabled.isChecked(),
        )

    def _preview_color(self, color: QColor) -> None:
        self.hex.setText(color.name())
        self._update_preview(color)

    def _hex_entered(self) -> None:
        text = self.hex.text().strip()
        if not text.startswith("#"):
            text = f"#{text}"
        color = QColor(text)
        if color.isValid() and len(text) == 7:
            self._set("color", color.name())
        else:
            self.hex.setText(self._kb().get("color", "#ffffff"))

    def _toggle(self, on: bool) -> None:
        if self._loading:
            return
        self.main.edit_draft(
            {
                "keyboard": {
                    "mode": "static",
                    "color": "#ffffff",
                    "speed": "medium",
                    "brightness": self.brightness.maximum(),
                }
                if on
                else None
            }
        )

    def _set(self, key: str, value: Any) -> None:
        if self._loading:
            return
        kb = dict(self._kb())
        kb[key] = value
        self.main.edit_draft({"keyboard": kb})


# --------------------------------------------------------------------------- battery


class BatteryPage(Page):
    title = "Battery"

    def __init__(self, window: MainWindow) -> None:
        super().__init__(window)
        self.header.insertWidget(
            1,
            info(
                "Keeping a laptop that's always plugged in at 100% wears the battery out "
                "faster. Stopping at 80% (or 60% if you rarely unplug) makes it last years "
                "longer. This is a global setting, not part of a profile."
            ),
        )
        stats = QHBoxLayout()
        stats.setSpacing(40)
        self.now = Readout("Charge", 22)
        self.health = Readout("Health", 22)
        self.now_detail = hint("")
        self.health_detail = hint("")
        for readout, detail in ((self.now, self.now_detail), (self.health, self.health_detail)):
            col = QVBoxLayout()
            col.setSpacing(0)
            col.addWidget(readout)
            col.addWidget(detail)
            stats.addLayout(col)
        stats.addStretch(1)
        self.layout_.addLayout(stats)

        limit_title = QLabel("Stop charging at")
        limit_title.setProperty("role", "h2")
        self.layout_.addWidget(limit_title)
        row = QHBoxLayout()
        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.setRange(20, 100)
        self.slider.setSingleStep(5)
        self.slider.setPageStep(10)
        self.value = QLabel()
        self.value.setMinimumWidth(40)
        self.slider.valueChanged.connect(lambda v: self.value.setText(f"{v}%"))
        row.addWidget(self.slider, 1)
        row.addWidget(self.value)
        for pct in (60, 80, 100):
            b = QPushButton(f"{pct}%")
            b.setMinimumWidth(64)
            b.clicked.connect(lambda _=False, p=pct: self.slider.setValue(p))
            row.addWidget(b)
        self.apply = QPushButton("Apply")
        self.apply.setDefault(True)
        self.apply.clicked.connect(lambda: window.set_battery_limit(self.slider.value()))
        row.addWidget(self.apply)
        self.layout_.addLayout(row)
        self.unsupported = hint("This laptop doesn't support a charge limit.")
        self.unsupported.hide()
        self.layout_.addWidget(self.unsupported)

        self.layout_.addSpacing(12)
        self.layout_.addWidget(heading("Screen"))
        rate = window.screen_rate
        self.refresh = Switch("Use 60 Hz on battery, full refresh rate when plugged in")
        self.refresh.setToolTip("A lower refresh rate saves battery. Works while Fan Editor runs.")
        self.refresh.setChecked(rate.enabled())
        self.refresh.toggled.connect(rate.set_enabled)
        self.layout_.addWidget(self.refresh)
        self.refresh_note = hint(
            "Works while Fan Editor is open or running in the background (see Settings)."
        )
        self.layout_.addWidget(self.refresh_note)
        if not rate.supported():
            self.refresh.setEnabled(False)
            self.refresh_note.setText("Changing the refresh rate isn't supported on this desktop.")
        rate.applied.connect(lambda hz: self.refresh_note.setText(f"Screen set to {hz:.0f} Hz."))
        rate.failed.connect(lambda err: self.refresh_note.setText(f"Couldn't change it: {err}"))
        self.layout_.addStretch(1)

    def on_state(self, st: dict) -> None:
        supported = bool(st["limits"].get("battery_limit"))
        self.unsupported.setVisible(not supported)
        for w in (self.slider, self.apply):
            w.setEnabled(supported)
        if st.get("battery_limit") is not None:
            self.slider.setValue(st["battery_limit"])
        health = st.get("battery_health")
        self.health.set(_num(health, "%"))
        self.health_detail.setText("of its original capacity" if health else "")

    def on_sensors(self, s: dict) -> None:
        self.now.set(_num(s.get("battery_percent"), "%"))
        self.now_detail.setText(charger_text(s.get("on_ac"), "Plugged in", "On battery"))


# --------------------------------------------------------------------------- extras


class ExtraCard(QFrame):
    """One extra: what it does, its status, and Install / Open / Uninstall."""

    def __init__(self, window: MainWindow, extra: Extra) -> None:
        super().__init__()
        self.main = window
        self.extra = extra
        self.setProperty("role", "panel")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 12, 16, 14)
        lay.setSpacing(6)
        top = QHBoxLayout()
        name = QLabel(extra.name)
        name.setProperty("role", "h2")
        top.addWidget(name)
        top.addStretch(1)
        self.state = hint("")
        top.addWidget(self.state)
        lay.addLayout(top)
        lay.addWidget(hint(extra.description))
        self.progress = hint("")
        self.progress.hide()
        lay.addWidget(self.progress)
        row = QHBoxLayout()
        self.install = QPushButton()
        self.install.setProperty("kind", "primary")
        self.install.clicked.connect(self._install)
        self.open = QPushButton(f"Open {extra.name}")
        self.open.clicked.connect(self._open)
        self.remove = QPushButton("Uninstall")
        self.remove.setProperty("kind", "quiet")
        self.remove.clicked.connect(self._uninstall)
        row.addWidget(self.install)
        row.addWidget(self.open)
        row.addStretch(1)
        row.addWidget(self.remove)
        lay.addLayout(row)
        self.refresh()

    def target(self):
        """The release to install: a newer one found online, else the pinned one."""
        return self.main.updates.available.get(self.extra.id, self.extra)

    def refresh(self) -> None:
        from faneditor.extras import installed_version
        from faneditor.updates import is_newer

        target = self.target()
        version = installed_version(self.extra)
        if version is None:
            s = "missing"
        else:
            s = "update" if is_newer(target.version, version) else "installed"
        labels = {
            "missing": "Not installed",
            "installed": f"Installed, version {version}",
            "update": f"Version {version}; {target.version} available",
        }
        self.state.setText(labels[s])
        self.install.setText({"missing": f"Install {self.extra.name}",
                              "update": f"Update to {target.version}"}.get(s, ""))  # fmt: skip
        self.install.setVisible(s != "installed")
        self.open.setVisible(s != "missing")
        self.remove.setVisible(s != "missing")

    def _busy(self, text: str | None) -> None:
        self.progress.setText(text or "")
        self.progress.setVisible(bool(text))
        for b in (self.install, self.open, self.remove):
            b.setEnabled(text is None)

    def _start(self, job) -> None:
        self.job = job
        job.progress.connect(self._busy)
        job.finished.connect(self._finished)

    def _finished(self, ok: bool, error: str) -> None:
        self._busy(None)
        if ok:
            self.main.updates.installed(self.extra.id)
        self.refresh()
        if not ok:
            QMessageBox.warning(self, "Fan Editor", error)

    def _install(self) -> None:
        from faneditor.gui.updates import InstallJob

        job = InstallJob(self.target(), self)
        self._start(job)
        job.start()

    def _uninstall(self) -> None:
        from faneditor.extras import uninstall_command
        from faneditor.gui.updates import InstallJob

        if dialogs.confirm(
            self,
            f"Uninstall {self.extra.name}?",
            f"{self.extra.name} is removed and every key works normally again. "
            "You'll be asked for your password.",
            "Uninstall",
        ):
            job = InstallJob(self.extra, self)
            self._start(job)
            self._busy(f"Removing {self.extra.name}…")
            job.run_command(uninstall_command(self.extra))

    def _open(self) -> None:
        from PySide6.QtCore import QProcess

        if not QProcess.startDetached(self.extra.launch, []):
            QMessageBox.warning(self, "Fan Editor", f"Couldn't open {self.extra.name}.")


class ExtrasPage(Page):
    title = "Extras"

    def __init__(self, window: MainWindow) -> None:
        from faneditor.extras import EXTRAS

        super().__init__(window)
        self.layout_.addWidget(
            hint(
                "Separate apps that work alongside Fan Editor. Each one is downloaded from its "
                "own repository and checked before it's installed."
            )  # fmt: skip
        )
        self.cards = [ExtraCard(window, extra) for extra in EXTRAS.values()]
        for card in self.cards:
            self.layout_.addWidget(card)
            window.updates.changed.connect(card.refresh)
        self.layout_.addStretch(1)

    def showEvent(self, event) -> None:  # noqa: N802
        for card in self.cards:
            card.refresh()
        super().showEvent(event)


# --------------------------------------------------------------------------- settings

AUTOSTART = Path.home() / ".config/autostart/io.github.zorks00.FanEditor.desktop"


def migrate_autostart(new: Path | None = None) -> bool:
    """Carry "start when I log in" over from an earlier app ID (io.github.<name>.FanEditor).

    Returns True if an old entry was found and moved.
    """
    new = new or AUTOSTART
    old = [p for p in new.parent.glob("io.github.*.FanEditor.desktop") if p != new]
    if not old:
        return False
    if not new.exists():
        new.write_text(AUTOSTART_ENTRY)
    for p in old:
        p.unlink(missing_ok=True)
    return True


AUTOSTART_ENTRY = """[Desktop Entry]
Type=Application
Name=Fan Editor
Comment=Fan Editor notifications (Fn+F5 profile switches, temperature alerts)
Exec=fan-editor --background
Icon=io.github.zorks00.FanEditor
X-GNOME-Autostart-enabled=true
NoDisplay=true
"""


class SettingsPage(Page):
    title = "Settings"

    def __init__(self, window: MainWindow) -> None:
        super().__init__(window)
        from faneditor import __version__
        from faneditor.gui.settings import settings

        s = settings()
        self.autostart = Switch("Start in the background when I log in")
        self.autostart.setChecked(AUTOSTART.exists())
        self.autostart.toggled.connect(self._autostart)
        self.background = Switch("Keep running when the window is closed")
        self.background.setChecked(bool(s.value("run_in_background", True, type=bool)))
        self.background.toggled.connect(lambda v: s.setValue("run_in_background", v))
        self.notify = Switch("Show notifications")
        self.notify.setToolTip("Fn+F5 profile switches, charger switching and safety alerts")
        self.notify.setChecked(bool(s.value("notifications", True, type=bool)))
        self.notify.toggled.connect(lambda v: s.setValue("notifications", v))
        self.auto_update = Switch("Check for updates once a day")
        self.auto_update.setToolTip("Looks for new releases of Fan Editor and its extras on GitHub")
        self.auto_update.setChecked(window.updates.enabled())
        self.auto_update.toggled.connect(window.updates.set_enabled)
        for w in (self.autostart, self.background, self.notify, self.auto_update):
            self.layout_.addWidget(w)
        check_row = QHBoxLayout()
        self.check_btn = QPushButton("Check for updates now")
        self.check_btn.clicked.connect(self._check_updates)
        check_row.addWidget(self.check_btn)
        self.update_state = hint("")
        check_row.addWidget(self.update_state, 1)
        self.layout_.addLayout(check_row)
        window.updates.checked.connect(self._checked)
        self.layout_.addWidget(
            hint("Notifications need Fan Editor running; the first two options keep it running.")
        )
        other = QLabel("Other programs")
        other.setProperty("role", "h2")
        self.layout_.addSpacing(8)
        self.layout_.addWidget(other)
        asusd_row = QHBoxLayout()
        asusd_name = QLabel("asusd (asusctl)")
        self.asusd_state = QLabel("—")
        self.asusd_state.setProperty("role", "hint")
        self.asusd_btn = QPushButton()
        self.asusd_btn.clicked.connect(self._toggle_asusd)
        asusd_row.addWidget(asusd_name)
        asusd_row.addWidget(self.asusd_state, 1)
        asusd_row.addWidget(self.asusd_btn)
        self.layout_.addLayout(asusd_row)
        self.layout_.addSpacing(8)

        quit_row = QHBoxLayout()
        quit_btn = QPushButton("Quit Fan Editor")
        quit_btn.setToolTip("Close the app completely. Your fan curves keep working.")
        quit_btn.clicked.connect(window.quit_app)
        quit_row.addWidget(quit_btn)
        quit_row.addStretch(1)
        self.layout_.addLayout(quit_row)
        self.layout_.addStretch(1)
        about = hint(
            f"Fan Editor {__version__}, free software under the GPL-3.0. "
            "Not affiliated with ASUS.<br>"
            '<a href="https://github.com/Zorks00/fan-editor">Source code on GitHub</a>'
        )
        about.setOpenExternalLinks(True)
        about.setTextFormat(Qt.TextFormat.RichText)
        self.layout_.addWidget(about)

    def showEvent(self, event) -> None:  # noqa: N802
        self.refresh_services()
        super().showEvent(event)

    def refresh_services(self) -> None:
        from faneditor.gui.connection import ServiceError

        try:
            status = self.main.conn.service_status("asusd")
        except ServiceError:
            self.asusd_state.setText("Can't check from here")
            self.asusd_btn.hide()
            return
        self._asusd = status
        if status["state"] == "not-found":
            self.asusd_state.setText("Not installed")
            self.asusd_btn.hide()
        elif status["state"] == "masked":
            self.asusd_state.setText("Stopped by Fan Editor")
            self.asusd_btn.setText("Restore asusd")
            self.asusd_btn.setToolTip("Turn asusd back on so it works like before")
            self.asusd_btn.show()
        else:
            running = "running" if status["running"] else "installed, not running"
            self.asusd_state.setText(f"{running.capitalize()}; may undo Fan Editor's settings")
            self.asusd_btn.setText("Stop asusd")
            self.asusd_btn.show()

    def _toggle_asusd(self) -> None:
        from faneditor.gui.services import restore_service, stop_service

        def done(_ok: bool) -> None:
            self.asusd_btn.setEnabled(True)
            self.main.reload()
            self.refresh_services()

        if getattr(self, "_asusd", {}).get("state") == "masked":
            restore_service(self, self.main.conn, "asusd", done)
        elif not stop_service(self, self.main.conn, "asusd", done):
            return
        self.asusd_btn.setEnabled(False)
        self.asusd_state.setText("Working…")

    def _check_updates(self) -> None:
        self.check_btn.setEnabled(False)
        self.update_state.setText("Checking…")
        self.main.updates.check_now(manual=True)

    def _checked(self, error: str) -> None:
        self.check_btn.setEnabled(True)
        found = self.main.updates.available.values()
        if error:
            self.update_state.setText(f"Couldn't check: {error}")
        elif found:
            names = ", ".join(f"{a.name} {a.version}" for a in found)
            self.update_state.setText(f"Available: {names}. Use Update in the main window.")
        else:
            self.update_state.setText("Everything is up to date.")

    def _autostart(self, on: bool) -> None:
        if on:
            AUTOSTART.parent.mkdir(parents=True, exist_ok=True)
            AUTOSTART.write_text(AUTOSTART_ENTRY)
        else:
            AUTOSTART.unlink(missing_ok=True)


# --------------------------------------------------------------------------- profiles


class ProfilesPage(Page):
    title = "Profiles"

    def __init__(self, window: MainWindow) -> None:
        super().__init__(window)
        bar = QHBoxLayout()
        bar.setSpacing(4)
        for label, slot, tip in (
            ("Apply", self._apply, "Make the selected profile active"),
            ("Edit", self._edit, "Open the selected profile in the editors"),
            ("New profile", self._new, "Create a profile from the Balanced preset"),
            ("Duplicate", self._duplicate, "Copy the selected profile"),
            ("Rename", self._rename, ""),
            ("Delete", self._delete, ""),
        ):
            b = QPushButton(label)
            b.setToolTip(tip)
            b.clicked.connect(slot)
            bar.addWidget(b)
        more = _menu_button("Import or export")
        more_menu = QMenu(more)
        more_menu.addAction("Import…", self._import)
        more_menu.addAction("Export…", self._export)
        more.setMenu(more_menu)
        more.setMaximumHeight(32)
        bar.addWidget(more)
        bar.addStretch(1)
        self.layout_.addLayout(bar)

        self.list = QListWidget()
        self.list.itemDoubleClicked.connect(lambda item: window.apply_profile(item.data(256)))
        self.layout_.addWidget(self.list, 1)

        autos = QHBoxLayout()
        autos.setSpacing(12)

        charger = QFrame()
        charger.setProperty("role", "panel")
        cg = QGridLayout(charger)
        cg.setContentsMargins(14, 12, 14, 12)
        self.auto_on = Switch("Switch when the charger changes")
        self.on_ac = QComboBox()
        self.on_battery = QComboBox()
        cg.addWidget(self.auto_on, 0, 0, 1, 2)
        cg.addWidget(QLabel("Charger"), 1, 0)
        cg.addWidget(self.on_ac, 1, 1)
        cg.addWidget(QLabel("Battery"), 2, 0)
        cg.addWidget(self.on_battery, 2, 1)
        cg.setColumnStretch(1, 1)
        cg.setRowStretch(3, 1)
        autos.addWidget(charger, 1)

        fn = QFrame()
        fn.setProperty("role", "panel")
        self.fn_grid = QGridLayout(fn)
        self.fn_grid.setContentsMargins(14, 12, 14, 12)
        self.fn_on = Switch("Fn+F5 switches profiles")
        self.fn_on.setToolTip(
            "Each power mode (from Fn+F5 or the desktop's power menu) switches to its profile"
        )
        self.fn_grid.addWidget(self.fn_on, 0, 0, 1, 2)
        self.fn_grid.setColumnStretch(1, 1)
        self.fn_combos: dict[str, QComboBox] = {}
        autos.addWidget(fn, 1)
        self.layout_.addLayout(autos)

        # These apply as soon as they change; no Save button needed.
        self._loading = False
        self.auto_on.toggled.connect(lambda _: self._save_auto())
        self.on_ac.activated.connect(lambda _: self._save_auto())
        self.on_battery.activated.connect(lambda _: self._save_auto())
        self.fn_on.toggled.connect(lambda _: self._save_fn())

    def _build_fn_rows(self, modes: list[str]) -> None:
        if list(self.fn_combos) == modes:
            return
        for i in reversed(range(self.fn_grid.count())):
            item = self.fn_grid.itemAt(i)
            w = item.widget() if item is not None else None
            if w is not None and w is not self.fn_on:
                w.deleteLater()
        self.fn_combos = {}
        for row, mode in enumerate(modes, start=1):
            self.fn_grid.addWidget(QLabel(mode.capitalize()), row, 0)
            combo = QComboBox()
            combo.activated.connect(lambda _: self._save_fn())
            self.fn_combos[mode] = combo
            self.fn_grid.addWidget(combo, row, 1)

    def set_fn_link(self, names: list[str], modes: list[str], link: dict) -> None:
        self._loading = True
        self._build_fn_rows(modes)
        for mode, combo in self.fn_combos.items():
            combo.clear()
            combo.addItem("(don't switch)", "")
            for name in names:
                combo.addItem(name, name)
            combo.setCurrentIndex(max(combo.findData(link["profiles"].get(mode, "")), 0))
        self.fn_on.setChecked(bool(link.get("enabled")))
        self._loading = False

    def _save_fn(self) -> None:
        if self._loading:
            return
        links = {mode: combo.currentData() for mode, combo in self.fn_combos.items()}
        self.main.run(lambda: self.main.conn.set_power_mode_link(self.fn_on.isChecked(), links))

    def set_profiles(self, names: list[str], active: str | None, auto: dict) -> None:
        self._loading = True
        current = self._selected()
        self.list.clear()
        for name in names:
            self.list.addItem(f"{name}  (active)" if name == active else name)
            self.list.item(self.list.count() - 1).setData(256, name)
            if name == current:
                self.list.setCurrentRow(self.list.count() - 1)
        for combo, value in (
            (self.on_ac, auto.get("on_ac")),
            (self.on_battery, auto.get("on_battery")),
        ):
            combo.clear()
            combo.addItems(names)
            if value in names:
                combo.setCurrentText(value)
        self.auto_on.setChecked(bool(auto.get("enabled")))
        self._loading = False

    def _selected(self) -> str | None:
        item = self.list.currentItem()
        return item.data(256) if item else None

    def _need_selection(self) -> str | None:
        name = self._selected()
        if name is None:
            QMessageBox.information(self, "Fan Editor", "Select a profile first.")
        return name

    def _profile(self, name: str) -> dict:
        return next(p for p in self.main.config_data.get("profiles", []) if p["name"] == name)

    def _ask_name(self, title: str, default: str = "") -> str | None:
        name, ok = QInputDialog.getText(self, title, "Profile name:", text=default)
        return name.strip() if ok and name.strip() else None

    def _apply(self) -> None:
        if name := self._need_selection():
            self.main.apply_profile(name)

    def _edit(self) -> None:
        if name := self._need_selection():
            self.main.edit_profile(name)

    def _new(self) -> None:
        if name := self._ask_name("New profile"):
            base = next(p for p in PRESETS if p.name == "Balanced")
            profile = {
                "name": name,
                "cpu_fan": base.cpu_fan.to_pairs() if base.cpu_fan else [],
                "gpu_fan": base.gpu_fan.to_pairs() if base.gpu_fan else [],
            }
            if self.main.run(lambda: self.main.conn.save_profile(profile)) is not None:
                self.main.edit_profile(name)

    def _duplicate(self) -> None:
        if (name := self._need_selection()) and (
            new := self._ask_name("Duplicate", f"{name} copy")
        ):
            self.main.run(lambda: self.main.conn.save_profile({**self._profile(name), "name": new}))

    def _rename(self) -> None:
        if (name := self._need_selection()) and (new := self._ask_name("Rename", name)):
            self.main.run(lambda: self.main.conn.rename_profile(name, new))

    def _delete(self) -> None:
        if not (name := self._need_selection()):
            return
        if dialogs.confirm(
            self,
            f"Delete “{name}”?",
            "The profile and its fan curves, power limits and lighting are removed. "
            "This can't be undone.",
            "Delete profile",
        ):
            self.main.run(lambda: self.main.conn.delete_profile(name))

    def _import(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Import profile", "", "Profiles (*.json)")
        if not path:
            return
        try:
            profile = json.loads(Path(path).read_text())
            if not isinstance(profile, dict) or "name" not in profile:
                raise ValueError("not a Fan Editor profile")
        except (OSError, ValueError) as e:
            QMessageBox.warning(self, "Import failed", str(e))
            return
        self.main.run(lambda: self.main.conn.save_profile(profile))

    def _export(self) -> None:
        if not (name := self._need_selection()):
            return
        path, _ = QFileDialog.getSaveFileName(
            self, "Export profile", f"{name}.json", "Profiles (*.json)"
        )
        if path:
            Path(path).write_text(json.dumps(self._profile(name), indent=2, ensure_ascii=False))

    def _save_auto(self) -> None:
        if self._loading:
            return
        self.main.run(
            lambda: self.main.conn.set_auto_switch(
                self.auto_on.isChecked(), self.on_ac.currentText(), self.on_battery.currentText()
            )
        )
