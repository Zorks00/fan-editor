"""Linux-specific details: exact sysfs values, discovery, errors."""

from __future__ import annotations

import os

import pytest
from conftest import write

from faneditor.backends import linux_asus
from faneditor.backends.base import BackendError, UnsupportedError
from faneditor.backends.linux_asus import LinuxAsusBackend, percent_to_pwm, pwm_to_percent
from faneditor.core.models import (
    FanCurve,
    KeyboardLighting,
    KeyboardMode,
    KeyboardSpeed,
    PowerLimits,
)
from faneditor.core.presets import GAMING_CURVE

CURVE_DIR = "sys/class/hwmon/hwmon9"
ATTRS = "sys/class/firmware-attributes/asus-armoury/attributes"


def read(root, rel):
    return (root / rel).read_text().strip()


@pytest.fixture
def be(tuf_root, no_gpu_runner):
    return LinuxAsusBackend(tuf_root, no_gpu_runner)


def test_percent_pwm_roundtrip_is_stable():
    for p in range(101):
        assert pwm_to_percent(percent_to_pwm(p)) == p
    assert percent_to_pwm(100) == 255
    assert percent_to_pwm(0) == 0


def test_discovery(be, tuf_root):
    assert be.curve_dev.name == "hwmon9"
    assert be.fan_dev.name == "hwmon8"
    assert be.cpu_temp_dev.name == "hwmon7"
    assert be.attr_dir == tuf_root / ATTRS
    assert be.battery_dir.name == "BAT1"
    assert be.ac_dir.name == "ACAD"
    assert be.kbd_dir.name == "asus::kbd_backlight"
    assert be.nvidia_pci.name == "0000:01:00.0"


def test_reads_firmware_curve(be):
    curve = be.get_fan_curve("cpu")
    assert curve.points[0].temp_c == 60
    assert curve.points[0].percent == 2  # pwm 5


def test_fan_curve_writes_raw_pwm_and_enables(be, tuf_root):
    be.set_fan_curve("gpu", GAMING_CURVE)
    first = GAMING_CURVE.points[0]
    assert read(tuf_root, f"{CURVE_DIR}/pwm2_auto_point1_temp") == str(first.temp_c)
    assert read(tuf_root, f"{CURVE_DIR}/pwm2_auto_point1_pwm") == str(percent_to_pwm(first.percent))
    last = GAMING_CURVE.points[-1].percent
    assert read(tuf_root, f"{CURVE_DIR}/pwm2_auto_point8_pwm") == str(percent_to_pwm(last))
    assert read(tuf_root, f"{CURVE_DIR}/pwm2_enable") == "1"
    assert read(tuf_root, f"{CURVE_DIR}/pwm1_enable") == "2"  # CPU fan untouched


def test_enable_is_written_last(be, monkeypatch):
    order = []
    real = LinuxAsusBackend._write

    def spy(self, path, value, what):
        order.append(path.name)
        real(self, path, value, what)

    monkeypatch.setattr(LinuxAsusBackend, "_write", spy)
    be.set_fan_curve("cpu", GAMING_CURVE)
    assert order[-1] == "pwm1_enable"
    assert len(order) == 17


def test_curve_must_have_8_points(be):
    with pytest.raises(BackendError, match="8 points"):
        be.set_fan_curve("cpu", FanCurve.from_pairs([[50, 50]]))


def test_firmware_mode(be, tuf_root):
    be.set_fan_curve("cpu", GAMING_CURVE)
    be.set_fan_firmware("cpu")
    assert read(tuf_root, f"{CURVE_DIR}/pwm1_enable") == "2"


def test_power_order_going_up_and_down(be, monkeypatch):
    order = []
    real = LinuxAsusBackend._write

    def spy(self, path, value, what):
        order.append(path.parent.name)
        real(self, path, value, what)

    monkeypatch.setattr(LinuxAsusBackend, "_write", spy)
    be.set_power_limits(PowerLimits(30, 40, 50))  # going down from 80/80/80
    assert order == ["ppt_pl1_spl", "ppt_pl2_sppt", "ppt_pl3_fppt"]
    order.clear()
    be.set_power_limits(PowerLimits(60, 70, 80))  # going up
    assert order == ["ppt_pl3_fppt", "ppt_pl2_sppt", "ppt_pl1_spl"]


def test_legacy_power_path(tmp_path, no_gpu_runner):
    legacy = tmp_path / "sys/devices/platform/asus-nb-wmi"
    write(legacy / "ppt_pl1_spl", 45)
    write(legacy / "ppt_pl2_sppt", 60)
    be = LinuxAsusBackend(tmp_path, no_gpu_runner)
    be.set_power_limits(PowerLimits(pl1=40))
    assert be.get_power_limits() == PowerLimits(40, 60, None)


def test_unsupported_features(tmp_path, no_gpu_runner):
    be = LinuxAsusBackend(tmp_path, no_gpu_runner)
    with pytest.raises(UnsupportedError, match="fan curves"):
        be.get_fan_curve("cpu")
    with pytest.raises(UnsupportedError):
        be.set_power_limits(PowerLimits(pl1=40))
    with pytest.raises(UnsupportedError):
        be.set_battery_limit(80)
    with pytest.raises(UnsupportedError):
        be.set_keyboard(KeyboardLighting())
    assert be.get_power_limits() == PowerLimits()
    s = be.read_sensors()
    assert s.cpu_temp_c is None and s.on_ac is None


def test_keyboard_rgb_command(be, tuf_root):
    be.set_keyboard(
        KeyboardLighting(
            mode=KeyboardMode.BREATHING, color="#ff8000", speed=KeyboardSpeed.FAST, brightness=2
        )
    )
    kbd = "sys/class/leds/asus::kbd_backlight"
    assert read(tuf_root, f"{kbd}/kbd_rgb_mode") == "0 1 255 128 0 2"
    assert read(tuf_root, f"{kbd}/brightness") == "2"


def test_keyboard_without_rgb_only_sets_brightness(be, tuf_root):
    (tuf_root / "sys/class/leds/asus::kbd_backlight/kbd_rgb_mode").unlink()
    be.set_keyboard(KeyboardLighting(color="#ff0000", brightness=3))
    assert read(tuf_root, "sys/class/leds/asus::kbd_backlight/brightness") == "3"


def test_battery_limit_file(be, tuf_root):
    be.set_battery_limit(80)
    assert read(tuf_root, "sys/class/power_supply/BAT1/charge_control_end_threshold") == "80"


def test_suspended_gpu_is_not_woken(tuf_root):
    calls = []

    def runner(cmd):
        calls.append(cmd)
        return "50, 20.5\n"

    be = LinuxAsusBackend(tuf_root, runner)
    assert be.read_sensors().gpu_temp_c is None
    assert calls == []

    write(tuf_root / "sys/bus/pci/devices/0000:01:00.0/power/runtime_status", "active")
    s = be.read_sensors()
    assert (s.gpu_temp_c, s.gpu_power_w) == (50.0, 20.5)
    assert len(calls) == 1


def test_cpu_power_from_rapl(be, tuf_root, monkeypatch):
    clock = iter([100.0, 102.0])
    monkeypatch.setattr(linux_asus.time, "monotonic", lambda: next(clock))
    assert be.read_sensors().cpu_power_w is None  # first sample
    write(tuf_root / "sys/class/powercap/intel-rapl:0/energy_uj", 1_000_000 + 50_000_000)
    assert be.read_sensors().cpu_power_w == 25.0  # 50 J over 2 s


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignores file permissions")
def test_permission_error_is_friendly(be, tuf_root):
    (tuf_root / "sys/class/power_supply/BAT1/charge_control_end_threshold").chmod(0o444)
    with pytest.raises(BackendError, match="must run as root"):
        be.set_battery_limit(80)
