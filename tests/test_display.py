"""Refresh rate switching: GNOME, KDE and X11 parsing, the rules, the app and fanedit screen."""

from __future__ import annotations

import json
import os

import pytest
from dbus_fast import Variant

from faneditor import display
from faneditor.display import DisplayError, Gnome, Kde, Panel, Xrandr, pick


def gmode(mode_id, w, h, hz, current=False):
    props = {"is-current": Variant("b", True)} if current else {}
    return (mode_id, w, h, hz, 1.0, [1.0, 2.0], props)


class FakeMutter:
    """GetCurrentState as the FA507NVR reports it: 144/60 Hz panel plus an HDMI monitor."""

    def __init__(self, layout_mode=True) -> None:
        self.applied: list = []
        props = {}
        if layout_mode:
            props = {"supports-changing-layout-mode": Variant("b", True),
                     "layout-mode": Variant("u", 1)}  # fmt: skip
        self.monitors = [
            (("eDP-1", "CMN", "N156HMA-GA1", "0x0"),
             [gmode("1920x1080@144.000", 1920, 1080, 144.00048828125, current=True),
              gmode("1920x1080@60.004", 1920, 1080, 60.003536224365234),
              gmode("1280x720@60.000", 1280, 720, 60.0)], {}),
            (("HDMI-A-1", "AOC", "24G2", "1"),
             [gmode("1920x1080@179.998", 1920, 1080, 179.99826049804688, current=True),
              gmode("1920x1080@60.000", 1920, 1080, 60.0)], {}),
        ]  # fmt: skip
        self.logical = [
            (0, 0, 1.0, 0, True, [("eDP-1", "CMN", "N156HMA-GA1", "0x0")], {}),
            (1920, 0, 1.0, 0, False, [("HDMI-A-1", "AOC", "24G2", "1")], {}),
        ]
        self.props = props

    def __call__(self, member, signature, body):
        if member == "GetCurrentState":
            return [42, self.monitors, self.logical, self.props]
        self.applied.append((member, signature, body))
        return []


def test_gnome_reads_built_in_panel_only():
    p = Gnome(FakeMutter()).panel()
    assert p == Panel("eDP-1", 1920, 1080, 144.0, (144.0, 60.004))


def test_gnome_changes_panel_and_keeps_external_monitor():
    mutter = FakeMutter()
    Gnome(mutter).set_rate(60)
    member, sig, (serial, method, config, props) = mutter.applied[0]
    assert member == "ApplyMonitorsConfig" and sig == "uua(iiduba(ssa{sv}))a{sv}"
    assert (serial, method) == (42, Gnome.METHOD_TEMPORARY)
    assert config[0] == [0, 0, 1.0, 0, True, [("eDP-1", "1920x1080@60.004", {})]]
    assert config[1][5] == [("HDMI-A-1", "1920x1080@179.998", {})]  # untouched
    assert props["layout-mode"].value == 1


def test_gnome_without_layout_mode_support():
    mutter = FakeMutter(layout_mode=False)
    Gnome(mutter).set_rate(144)
    assert mutter.applied[0][2][3] == {}


def test_gnome_errors():
    mutter = FakeMutter()
    mutter.monitors = mutter.monitors[1:]  # lid closed / external only
    with pytest.raises(DisplayError, match="no built-in screen"):
        Gnome(mutter).panel()
    off = FakeMutter()
    off.monitors[0][1][0] = gmode("1920x1080@144.000", 1920, 1080, 144.0)  # nothing current
    with pytest.raises(DisplayError, match="is off"):
        Gnome(off).panel()


KDE_JSON = {
    "outputs": [
        {"name": "HDMI-A-1", "enabled": True, "currentModeId": "1", "modes": []},
        {"name": "eDP-1", "enabled": True, "currentModeId": "3", "modes": [
            {"id": "3", "refreshRate": 165.0, "size": {"width": 2560, "height": 1440}},
            {"id": "4", "refreshRate": 60.0, "size": {"width": 2560, "height": 1440}},
            {"id": "5", "refreshRate": 60.0, "size": {"width": 1920, "height": 1080}},
        ]},
    ]
}  # fmt: skip


def test_kde():
    calls = []

    def run(cmd):
        calls.append(cmd)
        return json.dumps(KDE_JSON)

    kde = Kde(run)
    assert kde.panel() == Panel("eDP-1", 2560, 1440, 165.0, (165.0, 60.0))
    kde.set_rate(60)
    assert calls[-1] == ["kscreen-doctor", "output.eDP-1.mode.4"]


XRANDR = """Screen 0: minimum 320 x 200, current 3840 x 1080, maximum 16384 x 16384
eDP connected primary 1920x1080+0+0 (normal left inverted right x axis y axis) 344mm x 193mm
   1920x1080    144.00*+  60.01    48.00
   1280x720      60.00
HDMI-A-0 connected 1920x1080+1920+0 (normal left inverted right x axis y axis) 527mm x 296mm
   1920x1080    180.00*+  60.00
"""


def test_xrandr():
    calls = []

    def run(cmd):
        calls.append(cmd)
        return XRANDR

    x = Xrandr(run)
    assert x.panel() == Panel("eDP", 1920, 1080, 144.0, (144.0, 60.01, 48.0))
    x.set_rate(60)
    assert calls[-1] == ["xrandr", "--output", "eDP", "--mode", "1920x1080", "--rate", "60.01"]


def test_pick_rules():
    p = Panel("eDP-1", 1920, 1080, 144.0, (165.0, 144.0, 120.0, 60.0, 48.0))
    assert pick(p, "max") == 165.0
    assert pick(p, "battery") == 60.0  # never below 60 Hz
    assert pick(p, 100) == 120.0
    assert pick(Panel("eDP", 1, 1, 48.0, (48.0, 40.0)), "battery") == 48.0
    with pytest.raises(DisplayError):
        pick(Panel("eDP", 1, 1, 0, ()), "max")


def test_detect():
    have = lambda name: f"/usr/bin/{name}"  # noqa: E731
    none = lambda name: None  # noqa: E731
    assert isinstance(display.detect({"XDG_CURRENT_DESKTOP": "GNOME"}, have), Gnome)
    assert isinstance(display.detect({"XDG_CURRENT_DESKTOP": "KDE"}, have), Kde)
    assert display.detect({"XDG_CURRENT_DESKTOP": "KDE"}, none) is None
    assert isinstance(display.detect({"DISPLAY": ":0"}, have), Xrandr)
    assert display.detect({"DISPLAY": ":0", "WAYLAND_DISPLAY": "w"}, have) is None


def test_apply_for_power():
    mutter = FakeMutter()
    g = Gnome(mutter)
    assert display.apply_for_power(True, g) is None  # already at 144: nothing sent
    assert not mutter.applied
    assert display.apply_for_power(False, g) == 60.004


# --------------------------------------------------------------------------- CLI


def test_cli_screen(monkeypatch, capsys):
    from faneditor.cli import main as cli

    mutter = FakeMutter()
    monkeypatch.setattr(display, "detect", lambda: Gnome(mutter))
    assert cli.main(["screen"]) == 0
    assert "eDP-1): 144 Hz. Available: 144, 60 Hz" in capsys.readouterr().out
    assert cli.main(["screen", "60hz"]) == 0
    assert mutter.applied[-1][2][2][0][5][0][1] == "1920x1080@60.004"
    assert cli.main(["screen", "fast"]) == 2
    monkeypatch.setattr(display, "detect", lambda: None)
    assert cli.main(["screen"]) == 1
    assert "isn't supported" in capsys.readouterr().err


# --------------------------------------------------------------------------- app

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
QtWidgets = pytest.importorskip("PySide6.QtWidgets", exc_type=ImportError)


def wait_for(condition, ms=3000):
    from PySide6.QtCore import QCoreApplication, QElapsedTimer

    t = QElapsedTimer()
    t.start()
    while not condition() and t.elapsed() < ms:
        QCoreApplication.processEvents()
    return condition()


@pytest.fixture
def switcher(tmp_path, monkeypatch):
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication

    from faneditor.gui import screen

    QApplication.instance() or QApplication([])
    store = QSettings(str(tmp_path / "s.ini"), QSettings.Format.IniFormat)
    monkeypatch.setattr(screen, "settings", lambda: store)
    mutter = FakeMutter()
    s = screen.RefreshSwitcher(detect=lambda: Gnome(mutter))
    s.mutter = mutter
    return s


def applied_rates(mutter):
    return [body[2][0][5][0][1] for _, _, body in mutter.applied]


def test_switcher_follows_the_charger_only_when_enabled(switcher):
    rates = []
    switcher.applied.connect(rates.append)
    switcher.on_sensors({"on_ac": False})
    assert not switcher.mutter.applied  # off by default
    switcher.set_enabled(True)  # turning it on applies the battery rate at once
    assert wait_for(lambda: rates == [60.004])
    switcher.on_sensors({"on_ac": False})  # same state: nothing new
    switcher.mutter.monitors[0][1][0] = gmode("1920x1080@144.000", 1920, 1080, 144.0)
    switcher.mutter.monitors[0][1][1] = gmode("1920x1080@60.004", 1920, 1080, 60.0035,
                                              current=True)  # fmt: skip
    switcher.on_sensors({"on_ac": True})
    assert wait_for(lambda: rates == [60.004, 144.0])
    switcher.on_sensors({"on_ac": None})  # unknown: ignored
    assert applied_rates(switcher.mutter) == ["1920x1080@60.004", "1920x1080@144.000"]


def test_switcher_reports_errors(switcher):
    errors = []
    switcher.failed.connect(errors.append)
    switcher._detect = lambda: None
    switcher.set_enabled(True)
    switcher.on_sensors({"on_ac": True})
    assert wait_for(lambda: errors)
    assert "isn't supported" in errors[0] and switcher.last_error == errors[0]


def test_battery_page_switch(tmp_path, monkeypatch):
    from PySide6.QtCore import QSettings

    from faneditor.gui import screen
    from faneditor.gui.connection import DemoConnection
    from faneditor.gui.pages import BatteryPage
    from faneditor.gui.window import MainWindow

    store = QSettings(str(tmp_path / "s.ini"), QSettings.Format.IniFormat)
    monkeypatch.setattr(screen, "settings", lambda: store)
    monkeypatch.setattr(display, "detect", lambda env=None, which=None: None)
    conn = DemoConnection(tmp_path / "config.toml")
    conn.timer.stop()
    win = MainWindow(conn)
    page = next(p for p in win.pages if isinstance(p, BatteryPage))
    assert not page.refresh.isEnabled() and "isn't supported" in page.refresh_note.text()

    mutter = FakeMutter()
    win.screen_rate._detect = lambda: Gnome(mutter)
    win.screen_rate.applied.emit(60.0)
    assert page.refresh_note.text() == "Screen set to 60 Hz."
    page.refresh.setEnabled(True)
    page.refresh.setChecked(True)
    assert screen.RefreshSwitcher.enabled()
    win.really_quit = True
    win.close()
