from __future__ import annotations

import stat
import tomllib

import pytest

from faneditor.core import config as cfg
from faneditor.core.models import (
    AutoSwitch,
    BatterySettings,
    Config,
    ConfigError,
    KeyboardLighting,
    PowerLimits,
    Profile,
)
from faneditor.core.presets import GAMING, default_config


def test_missing_file_gives_defaults(tmp_path):
    assert cfg.load(tmp_path / "nope.toml") == default_config()


def test_save_and_load_roundtrip(tmp_path):
    path = tmp_path / "etc/fan-editor/config.toml"
    c = Config(
        profiles=(
            GAMING,
            Profile(
                name='Weird "name" \\ ğüşİ',
                power=PowerLimits(pl1=45, pl2=65),
                keyboard=KeyboardLighting(color="#123abc", brightness=2),
            ),
        ),
        active_profile="Gaming",
        battery=BatterySettings(charge_limit=80),
        auto_switch=AutoSwitch(enabled=True, on_ac="Gaming", on_battery='Weird "name" \\ ğüşİ'),
    )
    cfg.save(c, path)
    assert cfg.load(path) == c
    assert stat.S_IMODE(path.stat().st_mode) == 0o644
    assert list(path.parent.iterdir()) == [path]  # no temp files left behind


def test_saved_file_is_readable_toml(tmp_path):
    path = tmp_path / "config.toml"
    cfg.save(default_config(), path)
    text = path.read_text()
    assert text.startswith("# Fan Editor configuration.")
    assert "[[profiles]]" in text
    assert 'name = "Silent"' in text
    assert "cpu_fan = [[40, 8], [50, 10]," in text
    tomllib.loads(text)


def test_hand_edited_file(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text(
        """
active_profile = "Quiet work"

[battery]
charge_limit = 60

[[profiles]]
name = "Quiet work"
platform_profile = "quiet"
cpu_fan = [[50,0],[55,10],[60,20],[65,30],[70,40],[75,50],[80,60],[85,70]]

[profiles.power]
pl1 = 25
"""
    )
    c = cfg.load(path)
    assert c.active_profile == "Quiet work"
    assert c.battery.charge_limit == 60
    assert c.profiles[0].power.pl1 == 25
    assert c.profiles[0].cpu_fan.points[-1].percent == 70


def test_broken_toml_raises(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text("profiles = [[[")
    with pytest.raises(ConfigError, match="not valid TOML"):
        cfg.load(path)


def test_failed_save_keeps_old_file(tmp_path, monkeypatch):
    path = tmp_path / "config.toml"
    cfg.save(default_config(), path)
    before = path.read_text()

    def boom(*_args, **_kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(cfg.os, "replace", boom)
    with pytest.raises(OSError):
        cfg.save(Config(profiles=()), path)
    assert path.read_text() == before
    assert list(tmp_path.iterdir()) == [path]


def test_dumps_rejects_unknown_types():
    with pytest.raises(TypeError):
        cfg.dumps({"x": object()})
