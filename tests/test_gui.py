"""GUI tests in demo mode (simulated laptop), rendered offscreen."""

from __future__ import annotations

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6.QtWidgets", exc_type=ImportError)

from PySide6.QtWidgets import QApplication, QMessageBox, QPushButton  # noqa: E402

from faneditor.backends.base import FanMode  # noqa: E402
from faneditor.gui.connection import DemoConnection  # noqa: E402
from faneditor.gui.pages import FansPage, PowerPage  # noqa: E402
from faneditor.gui.widgets import CurveEditor  # noqa: E402
from faneditor.gui.window import MainWindow  # noqa: E402


@pytest.fixture(scope="session")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def win(app, tmp_path, monkeypatch):
    shown = []
    for name in ("warning", "information"):
        monkeypatch.setattr(QMessageBox, name, lambda *a, **k: shown.append(a[2]))
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    from faneditor.gui import dialogs

    monkeypatch.setattr(dialogs, "confirm", lambda *a, **k: True)
    conn = DemoConnection(tmp_path / "config.toml")
    conn.timer.stop()
    w = MainWindow(conn)
    w.shown_errors = shown
    yield w
    w.close()


def test_curve_editor_clamps_to_neighbours(app):
    ed = CurveEditor()
    ed.set_points([[40, 0], [50, 20], [60, 40], [70, 60], [75, 70], [80, 80], [85, 90], [90, 100]])
    changes = []
    ed.changed.connect(changes.append)
    ed.move_point(2, 45, 90)  # can't pass point 3 (70 °C, 60%) or go below point 1
    assert ed.points()[2] == [50, 60]
    ed.move_point(0, 0, -5)
    assert ed.points()[0] == [20, 0]
    assert len(changes) == 2


def test_starts_on_first_profile(win):
    assert win.editing == "Silent"
    assert not win.dirty


def test_edit_save_and_apply(win):
    conn = win.conn
    win.apply_profile("Balanced")
    assert win.editing == "Balanced"
    fans = win.page(FansPage)
    fans.editor.move_point(7, 90, 95)
    assert win.dirty
    assert win.save_btn.isEnabled()
    assert win.save_btn.text() == "Save and apply"
    win.save()
    assert not win.dirty
    assert conn.backend.get_fan_curve("cpu").points[-1].percent == 95
    assert conn.backend.get_fan_mode("cpu") is FanMode.CUSTOM


def test_invalid_power_blocks_save(win):
    win.apply_profile("Gaming")
    win.nav.setCurrentRow(2)  # the warnings banner shows on profile pages
    page = win.page(PowerPage)
    page.rows["ppt_pl1_spl"].default.setChecked(False)
    page.rows["ppt_pl1_spl"].spin.setValue(70)
    page.rows["ppt_pl2_sppt"].default.setChecked(False)
    page.rows["ppt_pl2_sppt"].spin.setValue(50)
    assert win.dirty
    assert not win.save_btn.isEnabled()
    assert "can't be lower than sustained" in win.issues.text()
    page.rows["ppt_pl2_sppt"].spin.setValue(75)
    assert win.save_btn.isEnabled()
    win.save()
    assert win.conn.backend.get_power_limits().pl2 == 75


def test_firmware_toggle_and_revert(win):
    fans = win.page(FansPage)
    fans.firmware.setChecked(True)
    assert "cpu_fan" not in win.draft
    win.revert()
    assert "cpu_fan" in win.draft
    assert not win.dirty


def test_battery_and_reset(win):
    win.set_battery_limit(80)
    assert win.conn.backend.get_battery_limit() == 80
    win.apply_profile("Gaming")
    win.reset_to_firmware()
    assert win.state_data["active_profile"] is None
    assert win.conn.backend.get_fan_mode("gpu") is FanMode.FIRMWARE


def test_service_error_is_shown_not_raised(win):
    win.apply_profile("Ghost")
    assert "no profile named 'Ghost'" in win.shown_errors[-1]


def test_sensors_update_pages(win):
    win.conn._tick()
    win.conn.sensorsUpdated.emit(win.conn.sensors())
    assert win.page(FansPage).editor._current_temp is not None


def test_restore_defaults_button(win):
    from faneditor.core.presets import PRESETS

    win.apply_profile("Silent")
    assert win.restore_btn.isVisible() or not win.isVisible()
    assert not win.restore_btn.isEnabled()  # unchanged preset
    win.page(FansPage).editor.move_point(7, 90, 100)
    win.save()
    assert win.restore_btn.isEnabled()
    win.restore_defaults()
    assert win.conn.controller.config.profile("Silent") == PRESETS[0]
    assert not win.dirty


def test_settings_page_and_fn_link(win):
    from faneditor.gui.pages import ProfilesPage, SettingsPage

    assert win.page(SettingsPage).notify.isChecked() in (True, False)
    page = win.page(ProfilesPage)
    assert set(page.fn_combos) == {"quiet", "balanced", "performance"}
    page.fn_on.setChecked(True)
    page._save_fn()
    assert win.conn.controller.config.power_mode_link.enabled


def test_keyboard_color_wheel_swatch_and_hex(win):
    from PySide6.QtCore import QPointF
    from PySide6.QtGui import QColor

    from faneditor.gui.pages import KeyboardPage
    from faneditor.gui.widgets import ColorWheel

    win.apply_profile("Gaming")
    page = win.page(KeyboardPage)
    page.enabled.setChecked(True)
    assert win.draft["keyboard"]["color"] == "#ffffff"

    page.hex.setText("00ff00")
    page._hex_entered()
    assert win.draft["keyboard"]["color"] == "#00ff00"
    page.hex.setText("nonsense")
    page._hex_entered()
    assert page.hex.text() == "#00ff00"  # invalid input is undone

    wheel = page.wheel
    wheel.resize(200, 200)
    picked = []
    wheel.colorPicked.connect(picked.append)
    c, r = wheel._geometry()
    wheel._pick(QPointF(c.x() + r, c.y()))  # right edge = pure red at full saturation
    assert wheel.color().hue() == 0 and wheel.color().saturation() == 255
    wheel._dragging = True
    wheel.mouseReleaseEvent(None)
    assert picked and win.draft["keyboard"]["color"] == "#ff0000"

    page.value.setValue(128)
    assert QColor(page.hex.text()).value() == 128

    w2 = ColorWheel()
    w2.set_color(QColor("#808080"))  # grey keeps a sensible hue
    assert w2.color().name() == "#808080"
    win.save()
    assert win.conn.backend.state.keyboard.color == "#ff0000"


# --------------------------------------------------------------------------- compact window


@pytest.fixture
def compact(win):
    from faneditor.gui.compact import CompactWindow

    c = CompactWindow(win.conn, win)
    yield c
    c.really_quit = True


def test_compact_switches_modes(compact):
    names = [b.text() for b in compact.modes.buttons()]
    assert names == ["Silent", "Balanced", "Gaming"]
    gaming = next(b for b in compact.modes.buttons() if b.text() == "Gaming")
    gaming.click()
    assert compact.conn.controller.config.active_profile == "Gaming"
    assert gaming.isChecked()
    assert "Performance power mode" in compact.mode_hint.text()


def test_compact_battery_and_keyboard(compact):
    backend = compact.conn.backend
    b80 = next(b for b in compact.limits.buttons() if b.property("percent") == 80)
    b80.click()
    assert backend.get_battery_limit() == 80
    assert b80.isChecked()

    # Works with no mode chosen: sets the backlight directly.
    low = next(b for b in compact.brightness.buttons() if b.property("level") == 1)
    assert low.isEnabled()
    low.click()
    assert backend.state.keyboard.brightness == 1
    assert low.isChecked()

    # With a mode whose lighting is saved, the mode remembers the new level too.
    compact._apply("Silent")
    compact.conn.controller.save_profile({**compact._active(), "keyboard": {"brightness": 2}})
    high = next(b for b in compact.brightness.buttons() if b.property("level") == 3)
    high.click()
    assert backend.state.keyboard.brightness == 3
    assert compact.conn.controller.config.profile("Silent").keyboard.brightness == 3


def test_compact_opens_advanced_on_the_right_page(compact, win):
    from faneditor.gui.compact import PAGE_BATTERY
    from faneditor.gui.pages import BatteryPage

    compact.open_advanced(PAGE_BATTERY)
    assert win.stack.currentWidget() is win.page(BatteryPage)


def test_compact_sensor_rows(compact):
    compact.conn._tick()
    compact._on_sensors(compact.conn.sensors())
    assert compact.cpu.temp.text().endswith("°")
    compact._on_sensors({"gpu_temp_c": None})
    assert compact.gpu.temp.text() == "Asleep"


# --------------------------------------------------------------------------- accessibility


def test_curve_editor_works_with_the_keyboard(app):
    from PySide6.QtCore import QEvent, Qt
    from PySide6.QtGui import QKeyEvent

    ed = CurveEditor()
    ed.set_points([[40, 0], [50, 20], [60, 40], [70, 60], [75, 70], [80, 80], [85, 90], [90, 100]])

    def press(key, mods=Qt.KeyboardModifier.NoModifier):
        ed.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, key, mods))

    press(Qt.Key.Key_Right)
    press(Qt.Key.Key_Right)  # third point (60 °C, 40%)
    press(Qt.Key.Key_Up)
    press(Qt.Key.Key_PageUp)
    assert ed.points()[2] == [60, 51]
    press(Qt.Key.Key_Right, Qt.KeyboardModifier.ShiftModifier)
    assert ed.points()[2] == [61, 51]
    for _ in range(30):
        press(Qt.Key.Key_PageUp)
    assert ed.points()[2][1] == 60  # still can't pass the next point
    assert ed.focusPolicy() == Qt.FocusPolicy.StrongFocus
    assert ed.accessibleName() == "Fan curve"


@pytest.mark.parametrize("temp", [35, 50, 65, 80, 95])
@pytest.mark.parametrize("dark", [False, True])
def test_temperature_text_meets_contrast(app, temp, dark):
    from PySide6.QtGui import QColor

    from faneditor.gui import style

    style._forced = style.DARK if dark else style.LIGHT
    try:
        for bg in (style.tokens().panel, style.tokens().inset, style.tokens().band):
            color = style.heat_text_color(temp, bg)
            assert style.contrast(color, QColor(bg)) >= 4.5
    finally:
        style._forced = None


def test_icon_only_controls_have_names(compact):
    from faneditor.gui.pages import KeyboardPage

    assert compact.gear.accessibleName()
    assert compact.kb_color.accessibleName()
    page = compact.advanced.page(KeyboardPage)
    swatches = [b for b in page.side.findChildren(QPushButton) if b.text() == ""]
    assert swatches and all(b.accessibleName().startswith("Use ") for b in swatches)


def test_preview_animation_stops(app, monkeypatch):
    from faneditor.gui import widgets

    monkeypatch.setattr(widgets, "animations_enabled", lambda: True)
    prev = widgets.KeyboardPreview()
    prev.set_state("#ff0000", "breathing", "medium", 3, 3)
    assert prev._timer.isActive() and prev._stop.isActive()
    assert prev._stop.interval() == 5000
    monkeypatch.setattr(widgets, "animations_enabled", lambda: False)
    prev.set_state("#00ff00", "color_cycle", "fast", 3, 3)
    assert not prev._timer.isActive()  # reduced motion: still frame


def test_compact_stops_and_restores_asusd_without_freezing(compact):
    app = QApplication.instance()
    assert compact.notice.isVisibleTo(compact)
    assert compact.notice_btn.text() == "Stop asusd"
    compact.notice_btn.click()  # confirm() is patched to True
    # The call runs in the background: the button shows progress, nothing is stuck.
    assert not compact.notice_btn.isEnabled()
    assert compact.notice_text.text() == "Stopping asusd…"  # no password prompt any more
    app.processEvents()
    assert "asusd.service" in compact.conn.systemd.masked
    assert not compact.notice.isVisibleTo(compact)
    assert compact.restore_row.isVisibleTo(compact)

    compact.restore_btn.click()
    app.processEvents()
    assert "asusd.service" not in compact.conn.systemd.masked
    assert compact.notice.isVisibleTo(compact)
    assert not compact.restore_row.isVisibleTo(compact)


def test_settings_turns_asusd_back_on(win):
    from faneditor.gui.pages import SettingsPage

    app = QApplication.instance()
    page = win.page(SettingsPage)
    page.refresh_services()
    assert page.asusd_btn.text() == "Stop asusd"
    page.asusd_btn.click()
    app.processEvents()
    assert page.asusd_btn.text() == "Restore asusd"
    assert page.asusd_state.text() == "Stopped by Fan Editor"
    page.asusd_btn.click()
    app.processEvents()
    assert "asusd.service" not in win.conn.systemd.masked
    assert page.asusd_btn.text() == "Stop asusd"


def test_fan_slider_sets_simple_levels(win):
    from faneditor.core.presets import level_pairs

    win.apply_profile("Silent")
    fans = win.page(FansPage)
    assert fans.level.value() == 1  # Silent sits on the "Quiet" level
    assert "Quiet" in fans.level_text.text()
    assert not fans.editor._editable  # dots are locked until "Edit points myself"
    fans.level.setValue(4)
    assert win.draft["cpu_fan"] == level_pairs(4)
    assert "Coolest" in fans.level_text.text()

    fans.custom.setChecked(True)
    assert fans.editor._editable
    fans.editor.move_point(3, 65, 70)
    assert "Fine-tuned" in fans.level_text.text()


def test_fan_page_explains_in_plain_words(win):
    win.apply_profile("Balanced")
    fans = win.page(FansPage)
    fans.editor.set_current_temp(70)
    fans._describe(None)
    assert "Right now the CPU is <b>70°C</b>" in fans.explain.text()
    assert "(medium)" in fans.explain.text()
    fans._describe((80, 90))
    assert "When it reaches <b>80°C</b>, the fan runs at <b>90%</b> (max)" in fans.explain.text()
    fans.firmware.setChecked(True)
    assert "picks the fan speed by itself" in fans.explain.text()


def test_autostart_moves_from_old_app_id(tmp_path):
    from faneditor.gui.pages import AUTOSTART_ENTRY, migrate_autostart

    new = tmp_path / "io.github.zorks00.FanEditor.desktop"
    old = tmp_path / "io.github.someone.FanEditor.desktop"
    other = tmp_path / "io.github.someone.OtherApp.desktop"
    other.write_text("not ours")
    assert migrate_autostart(new) is False  # nothing to move
    old.write_text("old entry")
    assert migrate_autostart(new) is True
    assert not old.exists() and new.read_text() == AUTOSTART_ENTRY and other.exists()
    old.write_text("old entry")
    new.write_text("kept")
    migrate_autostart(new)
    assert not old.exists() and new.read_text() == "kept"
