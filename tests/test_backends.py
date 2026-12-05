"""Behaviour every backend must share, run against both the Linux backend (fake sysfs) and
the mock laptop."""

from __future__ import annotations

import pytest

from faneditor.backends.base import BackendError, FanMode, HardwareBackend
from faneditor.backends.linux_asus import LinuxAsusBackend
from faneditor.backends.mock import MockBackend
from faneditor.core.models import (
    FanCurve,
    GpuSettings,
    KeyboardLighting,
    KeyboardMode,
    PowerLimits,
)
from faneditor.core.presets import GAMING_CURVE, PRESETS, SILENT_CURVE
from faneditor.core.validation import validate_profile


@pytest.fixture(params=["linux", "mock"])
def backend(request, tuf_root, no_gpu_runner) -> HardwareBackend:
    if request.param == "linux":
        return LinuxAsusBackend(tuf_root, no_gpu_runner)
    return MockBackend()


def test_limits_match_fa507nvr(backend):
    limits = backend.limits()
    assert limits.ranges["ppt_pl1_spl"] == (15, 80)
    assert limits.fan_curves == ("cpu", "gpu")
    for preset in PRESETS:
        assert validate_profile(preset, limits).ok


@pytest.mark.parametrize("fan", ["cpu", "gpu"])
def test_fan_curve_roundtrip(backend, fan):
    backend.set_fan_curve(fan, GAMING_CURVE)
    assert backend.get_fan_curve(fan) == GAMING_CURVE
    assert backend.get_fan_mode(fan) is FanMode.CUSTOM


def test_fans_are_independent(backend):
    backend.set_fan_curve("cpu", GAMING_CURVE)
    backend.set_fan_curve("gpu", SILENT_CURVE)
    assert backend.get_fan_curve("cpu") == GAMING_CURVE
    assert backend.get_fan_curve("gpu") == SILENT_CURVE


def test_hand_back_to_firmware(backend):
    backend.set_fan_curve("cpu", GAMING_CURVE)
    backend.set_fan_firmware("cpu")
    assert backend.get_fan_mode("cpu") is FanMode.FIRMWARE


def test_unknown_fan(backend):
    with pytest.raises(ValueError):
        backend.get_fan_mode("mid")


def test_power_limits(backend):
    backend.set_power_limits(PowerLimits(pl1=45, pl2=65, pl3=None))
    assert backend.get_power_limits() == PowerLimits(45, 65, 80)


def test_gpu_settings(backend):
    backend.set_gpu_settings(GpuSettings(dynamic_boost_w=10))
    assert backend.get_gpu_settings() == GpuSettings(10, 87)


def test_platform_profile(backend):
    backend.set_platform_profile("quiet")
    assert backend.get_platform_profile() == "quiet"
    with pytest.raises(BackendError):
        backend.set_platform_profile("turbo")


def test_battery_limit(backend):
    backend.set_battery_limit(80)
    assert backend.get_battery_limit() == 80


def test_keyboard_brightness(backend):
    backend.set_keyboard(KeyboardLighting(mode=KeyboardMode.BREATHING, brightness=3))
    assert backend.get_keyboard_brightness() == 3


def test_sensors(backend):
    s = backend.read_sensors()
    assert s.cpu_temp_c is not None
    assert s.cpu_fan_rpm is not None
    assert s.on_ac is True
    assert s.battery_percent == 76


# --------------------------------------------------------------------------- mock only


def test_mock_profile_change_resets_custom_curves():
    m = MockBackend()
    m.set_fan_curve("cpu", GAMING_CURVE)
    m.set_platform_profile("performance")
    assert m.get_fan_mode("cpu") is FanMode.FIRMWARE


def test_mock_heats_up_and_fans_cool_it():
    loud, quiet = MockBackend(), MockBackend()
    loud.set_fan_curve("cpu", FanCurve.from_pairs([[t, 100] for t in range(30, 110, 10)]))
    quiet.set_fan_curve("cpu", FanCurve.from_pairs([[t, 0] for t in range(30, 110, 10)]))
    for m in (loud, quiet):
        m.set_load(cpu=1.0)
        for _ in range(120):
            m.tick()
    assert quiet.state.cpu_temp > loud.state.cpu_temp + 10
    assert loud.read_sensors().cpu_fan_rpm == 6000


def test_mock_records_writes_and_can_fail():
    m = MockBackend()
    m.set_battery_limit(60)
    assert m.writes == [("battery_limit", 60)]
    m.fail_next = BackendError("boom")
    with pytest.raises(BackendError, match="boom"):
        m.set_battery_limit(80)
    assert m.get_battery_limit() == 60
