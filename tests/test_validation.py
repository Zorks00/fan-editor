from __future__ import annotations

import pytest

from faneditor.core.models import (
    AutoSwitch,
    BatterySettings,
    Config,
    FanCurve,
    GpuSettings,
    KeyboardLighting,
    KeyboardMode,
    PowerLimits,
    Profile,
)
from faneditor.core.presets import PRESETS, default_config
from faneditor.core.validation import (
    HardwareLimits,
    validate_battery,
    validate_config,
    validate_fan_curve,
    validate_gpu,
    validate_keyboard,
    validate_power,
    validate_profile,
    validate_profile_name,
)
from faneditor.probe import probe

GOOD = [[40, 0], [50, 20], [60, 40], [70, 60], [75, 70], [80, 80], [85, 90], [90, 100]]


def curve(pairs):
    return FanCurve.from_pairs(pairs)


def messages(result):
    return " | ".join(str(i) for i in result.issues)


@pytest.fixture
def tuf_limits(tuf_root, nvidia_runner):
    return HardwareLimits.from_probe(probe(tuf_root, nvidia_runner))


# --------------------------------------------------------------------------- fan curves


def test_good_curve_has_no_issues():
    assert validate_fan_curve(curve(GOOD)).issues == []


def test_curve_needs_eight_points():
    r = validate_fan_curve(curve(GOOD[:5]))
    assert not r.ok
    assert "exactly 8 points" in messages(r)


def test_curve_temperature_must_not_go_down():
    pairs = [*GOOD]
    pairs[3] = [55, 60]  # 60 -> 55 °C
    r = validate_fan_curve(curve(pairs))
    assert "temperature goes down" in messages(r)


def test_curve_speed_must_not_go_down():
    pairs = [*GOOD]
    pairs[4] = [75, 30]
    r = validate_fan_curve(curve(pairs))
    assert "fan speed goes down" in messages(r)


def test_curve_equal_points_allowed():
    # The firmware itself repeats its last point (e.g. 78 °C / 81 twice).
    pairs = [*GOOD[:7], GOOD[6]]
    pairs[-1] = [85, 90]
    assert validate_fan_curve(curve(pairs)).ok


@pytest.mark.parametrize(("index", "point"), [(0, [10, 0]), (7, [101, 100]), (7, [90, 120])])
def test_curve_out_of_range(index, point):
    pairs = [*GOOD]
    pairs[index] = point
    assert not validate_fan_curve(curve(pairs)).ok


def test_quiet_curve_is_allowed_with_warning():
    # Like the firmware's own "quiet" curve: tops out at 32% at 78 °C.
    quiet = [[60, 2], [63, 9], [66, 15], [69, 18], [72, 22], [75, 25], [78, 32], [78, 32]]
    r = validate_fan_curve(curve(quiet))
    assert r.ok
    assert len(r.warnings) == 1
    assert "only 32% at 85 °C" in r.warnings[0].message


def test_low_top_speed_is_only_a_warning():
    pairs = [[40, 0], [50, 10], [60, 20], [70, 30], [75, 40], [80, 50], [85, 60], [90, 70]]
    r = validate_fan_curve(curve(pairs))
    assert r.ok
    assert len(r.warnings) == 1
    assert "never goes above 70%" in r.warnings[0].message


# --------------------------------------------------------------------------- power & gpu


def test_power_within_hardware_range(tuf_limits):
    assert validate_power(PowerLimits(pl1=45, pl2=65, pl3=80), tuf_limits).issues == []


def test_power_outside_hardware_range(tuf_limits):
    r = validate_power(PowerLimits(pl1=10), tuf_limits)  # FA507NVR minimum is 15 W
    assert "outside the allowed range 15–80 W" in messages(r)
    r = validate_power(PowerLimits(pl3=95), tuf_limits)
    assert not r.ok


def test_power_order(tuf_limits):
    r = validate_power(PowerLimits(pl1=60, pl2=50), tuf_limits)
    assert "can't be lower than sustained" in messages(r)
    r = validate_power(PowerLimits(pl2=70, pl3=60), tuf_limits)
    assert "can't be lower than short boost" in messages(r)


def test_power_generic_ranges_without_hardware():
    assert validate_power(PowerLimits(pl1=100)).ok
    assert not validate_power(PowerLimits(pl1=1000)).ok


def test_unsupported_attribute_is_warning():
    limits = HardwareLimits(ranges={"ppt_pl1_spl": (15, 80)})
    r = validate_power(PowerLimits(pl1=40, pl3=60), limits)
    assert r.ok
    assert "not supported" in messages(r)


def test_gpu_ranges(tuf_limits):
    assert validate_gpu(GpuSettings(dynamic_boost_w=15, temp_target_c=80), tuf_limits).ok
    r = validate_gpu(GpuSettings(dynamic_boost_w=30, temp_target_c=90), tuf_limits)
    assert len(r.errors) == 2


# --------------------------------------------------------------------------- battery & keyboard


@pytest.mark.parametrize(("limit", "ok"), [(80, True), (20, True), (100, True), (10, False)])
def test_battery_limit(limit, ok, tuf_limits):
    assert validate_battery(BatterySettings(charge_limit=limit), tuf_limits).ok is ok


def test_battery_limit_unsupported_is_warning():
    r = validate_battery(BatterySettings(80), HardwareLimits(battery_limit=False))
    assert r.ok and r.warnings


def test_keyboard(tuf_limits):
    assert validate_keyboard(KeyboardLighting(color="#00ff00", brightness=3), tuf_limits).ok
    assert not validate_keyboard(KeyboardLighting(brightness=4), tuf_limits).ok
    assert not validate_keyboard(KeyboardLighting(color="green"), tuf_limits).ok


def test_keyboard_without_rgb_warns():
    limits = HardwareLimits(keyboard_rgb=False, keyboard_max_brightness=3)
    r = validate_keyboard(KeyboardLighting(mode=KeyboardMode.BREATHING), limits)
    assert r.ok and "no RGB" in messages(r)


# --------------------------------------------------------------------------- profiles & config


@pytest.mark.parametrize(
    ("name", "ok"),
    [("Gaming", True), ("Oyun modu", True), ("", False), (" x", False), ("a\nb", False),
     ("x" * 33, False)],
)  # fmt: skip
def test_profile_names(name, ok):
    assert validate_profile_name(name).ok is ok


def test_presets_are_valid_on_tuf_a15(tuf_limits):
    for preset in PRESETS:
        r = validate_profile(preset, tuf_limits)
        assert r.issues == [], messages(r)


def test_default_config_is_valid(tuf_limits):
    assert validate_config(default_config(), tuf_limits).issues == []


def test_platform_profile_must_exist(tuf_limits):
    r = validate_profile(Profile(name="X", platform_profile="turbo"), tuf_limits)
    assert "isn't available" in messages(r)


def test_missing_fan_curve_support_is_warning():
    limits = HardwareLimits(fan_curves=("cpu",))
    p = Profile(name="X", cpu_fan=curve(GOOD), gpu_fan=curve(GOOD))
    r = validate_profile(p, limits)
    assert r.ok
    assert "gpu_fan" in messages(r)


def test_config_cross_references():
    c = Config(
        profiles=(Profile(name="A"), Profile(name="A")),
        active_profile="B",
        auto_switch=AutoSwitch(enabled=True, on_ac="A", on_battery=None),
    )
    text = messages(validate_config(c))
    assert "same name" in text
    assert "active_profile" in text
    assert "auto_switch.on_battery" in text


def test_config_auto_switch_unknown_profile():
    c = Config(profiles=(Profile(name="A"),), auto_switch=AutoSwitch(on_ac="Ghost"))
    assert "no profile named 'Ghost'" in messages(validate_config(c))


def test_limits_from_probe(tuf_limits):
    assert tuf_limits.ranges["ppt_pl1_spl"] == (15, 80)
    assert tuf_limits.ranges["nv_temp_target"] == (75, 87)
    assert tuf_limits.platform_profiles == ("quiet", "balanced", "performance")
    assert tuf_limits.keyboard_max_brightness == 3
    assert tuf_limits.keyboard_rgb is True
    assert tuf_limits.fan_curves == ("cpu", "gpu")
    assert tuf_limits.battery_limit is True


def test_limits_from_empty_probe(tmp_path, no_gpu_runner):
    limits = HardwareLimits.from_probe(probe(tmp_path, no_gpu_runner))
    r = validate_profile(Profile(name="X", cpu_fan=curve(GOOD), power=PowerLimits(pl1=40)), limits)
    assert r.ok
    assert len(r.warnings) == 2  # no fan curves, no PPT on this machine
