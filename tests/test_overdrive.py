"""Screen overdrive: discovery, sysfs writes, profiles, controller, fanedit and the Power page."""

from __future__ import annotations

import os
from dataclasses import replace

import pytest
from conftest import write

from faneditor.backends.base import UnsupportedError
from faneditor.backends.linux_asus import LinuxAsusBackend
from faneditor.backends.mock import FA507NVR_LIMITS, MockBackend
from faneditor.core.models import ConfigError, Profile, profile_from_dict, profile_to_dict
from faneditor.core.presets import BALANCED, GAMING, SILENT
from faneditor.core.validation import HardwareLimits, validate_profile
from faneditor.daemon.controller import Controller
from faneditor.probe import probe, probe_display

ATTR = "sys/class/firmware-attributes/asus-armoury/attributes/panel_overdrive/current_value"


def test_probe_finds_overdrive(tuf_root):
    assert probe_display(tuf_root) == {"panel_overdrive": 1}
    assert HardwareLimits.from_probe(probe(tuf_root, lambda _c: None)).panel_overdrive is True


def test_probe_legacy_and_missing(tmp_path):
    assert probe_display(tmp_path) == {"panel_overdrive": None}
    assert (
        HardwareLimits.from_probe({"display": {"panel_overdrive": None}}).panel_overdrive is False
    )
    write(tmp_path / "sys/devices/platform/asus-nb-wmi/panel_od", 0)
    assert probe_display(tmp_path) == {"panel_overdrive": 0}


def test_backend_reads_and_writes(tuf_root, no_gpu_runner):
    be = LinuxAsusBackend(tuf_root, run=no_gpu_runner)
    assert be.get_panel_overdrive() is True
    be.set_panel_overdrive(False)
    assert (tuf_root / ATTR).read_text() == "0"
    assert be.get_panel_overdrive() is False


def test_backend_without_overdrive(tuf_root, no_gpu_runner):
    (tuf_root / ATTR).unlink()
    be = LinuxAsusBackend(tuf_root, run=no_gpu_runner)
    assert be.get_panel_overdrive() is None
    with pytest.raises(UnsupportedError, match="no screen overdrive"):
        be.set_panel_overdrive(True)


def test_profile_round_trip_and_presets():
    for value in (True, False, None):
        p = Profile(name="X", panel_overdrive=value)
        d = profile_to_dict(p)
        assert ("panel_overdrive" in d) is (value is not None)
        assert profile_from_dict(d).panel_overdrive is value
    with pytest.raises(ConfigError, match="true or false"):
        profile_from_dict({"name": "X", "panel_overdrive": "yes"})
    assert (SILENT.panel_overdrive, BALANCED.panel_overdrive, GAMING.panel_overdrive) == (
        False, False, True
    )  # fmt: skip


def test_validation_warns_when_missing():
    no_od = replace(FA507NVR_LIMITS, panel_overdrive=False)
    result = validate_profile(Profile(name="X", panel_overdrive=True), no_od)
    assert not result.errors and "no screen overdrive" in result.warnings[0].message
    assert not validate_profile(Profile(name="X", panel_overdrive=True), FA507NVR_LIMITS).issues


def test_controller_applies_with_profile(tmp_path):
    mock = MockBackend()
    c = Controller(mock, tmp_path / "config.toml")
    c.apply_profile("Gaming")
    assert mock.state.panel_overdrive is True and c.state()["panel_overdrive"] is True
    c.apply_profile("Silent")
    assert mock.state.panel_overdrive is False
    assert c.state()["limits"]["panel_overdrive"] is True

    mock.writes.clear()
    c.save_profile({"name": "Mine", "panel_overdrive": None})
    c.apply_profile("Mine")
    assert not [w for w in mock.writes if w[0] == "panel_overdrive"]  # left alone


def test_controller_skips_when_laptop_has_none(tmp_path):
    mock = MockBackend(replace(FA507NVR_LIMITS, panel_overdrive=False))
    c = Controller(mock, tmp_path / "config.toml")
    c.apply_profile("Gaming")
    assert not [w for w in mock.writes if w[0] == "panel_overdrive"]
    assert c.state()["panel_overdrive"] is None


def test_cli(tmp_path, monkeypatch, capsys):
    from test_cli import InProcessClient

    from faneditor.cli import main as cli

    mock = MockBackend()
    c = Controller(mock, tmp_path / "config.toml")
    monkeypatch.setattr(cli, "client_factory", lambda: InProcessClient(c))
    assert cli.main(["profile", "set", "Gaming"]) == 0
    assert cli.main(["--no-color", "status"]) == 0
    assert "overdrive on" in capsys.readouterr().out
    assert cli.main(["power", "set", "--overdrive", "off"]) == 0
    assert mock.state.panel_overdrive is False
    assert cli.main(["--no-color", "profile", "show", "Gaming"]) == 0
    assert "Overdrive:     off" in capsys.readouterr().out
    assert cli.main(["power", "set", "--overdrive", "keep"]) == 0
    assert c.config.profile("Gaming").panel_overdrive is None


# --------------------------------------------------------------------------- window

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
QtWidgets = pytest.importorskip("PySide6.QtWidgets", exc_type=ImportError)


def test_power_page_choice(tmp_path):
    from PySide6.QtWidgets import QApplication

    from faneditor.gui.connection import DemoConnection
    from faneditor.gui.pages import PowerPage
    from faneditor.gui.window import MainWindow

    QApplication.instance() or QApplication([])
    conn = DemoConnection(tmp_path / "config.toml")
    conn.timer.stop()
    win = MainWindow(conn)
    page = next(p for p in win.pages if isinstance(p, PowerPage))
    page.on_state(conn.state())
    page.on_draft(win.draft)
    assert page.overdrive.isVisibleTo(page)
    expected = (win.draft or {}).get("panel_overdrive")
    assert page.overdrive.currentData() == expected

    page.overdrive.setCurrentIndex(page.overdrive.findData(True))
    assert win.draft["panel_overdrive"] is True
    page.overdrive.setCurrentIndex(page.overdrive.findData(None))
    assert "panel_overdrive" not in win.draft

    state = conn.state()
    state["limits"]["panel_overdrive"] = False
    page.on_state(state)
    assert not page.overdrive.isVisibleTo(page)
    win.really_quit = True
