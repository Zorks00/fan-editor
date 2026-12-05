from __future__ import annotations

import pytest

from faneditor.core.models import (
    Config,
    ConfigError,
    FanCurve,
    KeyboardLighting,
    KeyboardMode,
    PowerLimits,
    Profile,
    config_from_dict,
    config_to_dict,
    profile_from_dict,
    profile_to_dict,
)
from faneditor.core.presets import GAMING, PRESETS, default_config

CURVE = FanCurve.from_pairs(
    [[40, 0], [50, 20], [60, 40], [70, 60], [75, 70], [80, 80], [85, 90], [90, 100]]
)


@pytest.mark.parametrize(
    ("temp", "expected"),
    [(20, 0), (40, 0), (45, 10), (50, 20), (65, 50), (90, 100), (110, 100)],
)
def test_percent_at_interpolates(temp, expected):
    assert CURVE.percent_at(temp) == pytest.approx(expected)


def test_percent_at_vertical_step():
    curve = FanCurve.from_pairs([[60, 10], [60, 50]])
    assert curve.percent_at(60) == 10  # exactly at the first point
    assert curve.percent_at(61) == 50


@pytest.mark.parametrize("bad", [[[40]], [[40, 1, 2]], [["40", 10]], [[True, 10]], [[40.5, 10]]])
def test_curve_rejects_bad_points(bad):
    with pytest.raises(ConfigError):
        FanCurve.from_pairs(bad)


def test_keyboard_rgb():
    assert KeyboardLighting(color="#FF8000").rgb == (255, 128, 0)
    with pytest.raises(ConfigError):
        _ = KeyboardLighting(color="red").rgb


def test_profile_roundtrip_full():
    p = Profile(
        name="Mine",
        cpu_fan=CURVE,
        gpu_fan=CURVE,
        power=PowerLimits(pl1=45, pl2=65, pl3=80),
        platform_profile="balanced",
        keyboard=KeyboardLighting(mode=KeyboardMode.BREATHING, color="#ff0000", brightness=2),
    )
    assert profile_from_dict(profile_to_dict(p)) == p


def test_profile_to_dict_omits_unset_values():
    d = profile_to_dict(Profile(name="Bare"))
    assert d == {"name": "Bare"}


def test_presets_roundtrip():
    for preset in PRESETS:
        assert profile_from_dict(profile_to_dict(preset)) == preset


def test_config_roundtrip():
    c = default_config()
    assert config_from_dict(config_to_dict(c)) == c


@pytest.mark.parametrize(
    ("data", "message"),
    [
        ({"profiles": "nope"}, "list"),
        ({"profiles": [{"cpu_fan": []}]}, "name"),
        ({"profiles": [{"name": "A", "power": {"pl1": "45"}}]}, "whole number"),
        ({"profiles": [{"name": "A", "power": 5}]}, "table"),
        ({"profiles": [{"name": "A", "cpu_fan": "fast"}]}, "pairs"),
        ({"profiles": [{"name": "A", "keyboard": {"mode": "disco"}}]}, "one of"),
        ({"auto_switch": {"enabled": "yes"}}, "true or false"),
    ],
)
def test_config_from_dict_errors(data, message):
    with pytest.raises(ConfigError, match=message):
        config_from_dict(data)


def test_with_profile_adds_and_replaces():
    c = Config(profiles=(GAMING,))
    tuned = Profile(name="Gaming", power=PowerLimits(pl1=60))
    c2 = c.with_profile(tuned)
    assert c2.profiles == (tuned,)
    c3 = c2.with_profile(Profile(name="New"))
    assert [p.name for p in c3.profiles] == ["Gaming", "New"]


def test_without_profile_clears_active():
    c = Config(profiles=(GAMING, Profile(name="X")), active_profile="Gaming")
    c2 = c.without_profile("Gaming")
    assert [p.name for p in c2.profiles] == ["X"]
    assert c2.active_profile is None


def test_config_without_power_mode_link_gets_defaults():
    c = config_from_dict({"profiles": [{"name": "A"}]})
    assert not c.power_mode_link.enabled
    assert c.power_mode_link.profile_for("performance") == "Gaming"
