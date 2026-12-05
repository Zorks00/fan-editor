"""A fake laptop, modelled on a TUF Gaming A15 FA507NVR.

Used by tests and for developing the daemon and GUI without root or ASUS hardware
(``FANEDITOR_BACKEND=mock``). Temperatures respond to a simulated load and to fan speed, so
the GUI's live graphs have something realistic to draw.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from faneditor.backends.base import (
    BackendError,
    FanMode,
    GpuModeInfo,
    HardwareBackend,
    Sensors,
    check_fan,
)
from faneditor.core.models import FanCurve, GpuSettings, KeyboardLighting, PowerLimits
from faneditor.core.validation import HardwareLimits

AMBIENT_C = 35.0
MAX_RPM = 6000

# Per platform profile: the firmware's own curve. Changing profile resets fans to these.
FIRMWARE_CURVES = {
    "quiet": FanCurve.from_pairs(
        [[60, 2], [63, 9], [66, 15], [69, 18], [72, 22], [75, 25], [78, 32], [78, 32]]
    ),
    "balanced": FanCurve.from_pairs(
        [[50, 5], [55, 15], [60, 25], [65, 35], [70, 45], [75, 55], [80, 70], [85, 80]]
    ),
    "performance": FanCurve.from_pairs(
        [[40, 20], [50, 30], [55, 40], [60, 50], [65, 60], [70, 75], [75, 90], [80, 100]]
    ),
}

FA507NVR_LIMITS = HardwareLimits(
    ranges={
        "ppt_pl1_spl": (15, 80),
        "ppt_pl2_sppt": (35, 80),
        "ppt_pl3_fppt": (35, 80),
        "nv_dynamic_boost": (5, 25),
        "nv_temp_target": (75, 87),
    },
    defaults={
        "ppt_pl1_spl": 80,
        "ppt_pl2_sppt": 80,
        "ppt_pl3_fppt": 80,
        "nv_dynamic_boost": 25,
        "nv_temp_target": 87,
    },
    platform_profiles=("quiet", "balanced", "performance"),
    keyboard_max_brightness=3,
    keyboard_rgb=True,
    fan_curves=("cpu", "gpu"),
    battery_limit=True,
    panel_overdrive=True,
)


@dataclass
class _FanState:
    curve: FanCurve
    mode: FanMode = FanMode.FIRMWARE
    custom: FanCurve | None = None

    def active_curve(self) -> FanCurve:
        return self.custom if self.mode is FanMode.CUSTOM and self.custom else self.curve


@dataclass
class MockState:
    platform_profile: str = "balanced"
    power: PowerLimits = field(default_factory=lambda: PowerLimits(80, 80, 80))
    gpu: GpuSettings = field(default_factory=lambda: GpuSettings(25, 87))
    battery_limit: int = 100
    battery_percent: int = 76
    on_ac: bool = True
    keyboard: KeyboardLighting = field(default_factory=lambda: KeyboardLighting(brightness=1))
    cpu_load: float = 0.1  # 0..1
    gpu_load: float = 0.0
    cpu_temp: float = 48.0
    gpu_temp: float = 44.0
    panel_overdrive: bool = True
    gpu_mode: str = "standard"  # running now
    gpu_mux_after: str = "standard"  # "ultimate" or "standard" after the next restart


class MockBackend(HardwareBackend):
    name = "mock"

    def __init__(self, limits: HardwareLimits = FA507NVR_LIMITS) -> None:
        self._limits = limits
        self.state = MockState()
        self.fans = {
            fan: _FanState(FIRMWARE_CURVES[self.state.platform_profile]) for fan in ("cpu", "gpu")
        }
        self.writes: list[tuple[str, object]] = []  # every write, for tests
        self.fail_next: BackendError | None = None  # make the next write fail, for tests

    def _record(self, what: str, value: object) -> None:
        if self.fail_next is not None:
            err, self.fail_next = self.fail_next, None
            raise err
        self.writes.append((what, value))

    # ------------------------------------------------------------------ simulation

    def set_load(self, cpu: float, gpu: float = 0.0) -> None:
        self.state.cpu_load = max(0.0, min(1.0, cpu))
        self.state.gpu_load = max(0.0, min(1.0, gpu))

    def fan_percent(self, fan: str, temp: float) -> float:
        return self.fans[fan].active_curve().percent_at(temp)

    def tick(self, seconds: float = 1.0) -> None:
        """Advance the simulation: heat from load (scaled by power limit), cooling from fans."""
        s = self.state
        pl1 = s.power.pl1 or 80
        for fan, load, attr in (("cpu", s.cpu_load, "cpu_temp"), ("gpu", s.gpu_load, "gpu_temp")):
            temp = getattr(s, attr)
            heat = load * (pl1 if fan == "cpu" else 100) * 0.9
            cooling = (temp - AMBIENT_C) * (0.4 + 2.0 * self.fan_percent(fan, temp) / 100)
            temp += (heat - cooling) * 0.05 * seconds
            setattr(s, attr, max(AMBIENT_C, min(100.0, temp)))

    # ------------------------------------------------------------------ interface

    def limits(self) -> HardwareLimits:
        return self._limits

    def read_sensors(self) -> Sensors:
        s = self.state
        return Sensors(
            cpu_temp_c=round(s.cpu_temp, 1),
            gpu_temp_c=round(s.gpu_temp, 1),
            cpu_fan_rpm=round(self.fan_percent("cpu", s.cpu_temp) / 100 * MAX_RPM),
            gpu_fan_rpm=round(self.fan_percent("gpu", s.gpu_temp) / 100 * MAX_RPM),
            cpu_power_w=round(5 + s.cpu_load * (s.power.pl1 or 80), 1),
            gpu_power_w=round(3 + s.gpu_load * (80 + (s.gpu.dynamic_boost_w or 0)), 1),
            on_ac=s.on_ac,
            battery_percent=s.battery_percent,
        )

    def get_fan_curve(self, fan: str) -> FanCurve:
        check_fan(fan)
        return self.fans[fan].active_curve()

    def get_fan_mode(self, fan: str) -> FanMode:
        check_fan(fan)
        return self.fans[fan].mode

    def set_fan_curve(self, fan: str, curve: FanCurve) -> None:
        check_fan(fan)
        self._record(f"{fan}_fan_curve", curve)
        self.fans[fan].custom = curve
        self.fans[fan].mode = FanMode.CUSTOM

    def set_fan_firmware(self, fan: str) -> None:
        check_fan(fan)
        self._record(f"{fan}_fan_mode", FanMode.FIRMWARE)
        self.fans[fan].mode = FanMode.FIRMWARE

    def get_power_limits(self) -> PowerLimits:
        return self.state.power

    def set_power_limits(self, power: PowerLimits) -> None:
        self._record("power", power)
        cur = self.state.power
        self.state.power = PowerLimits(
            pl1=power.pl1 if power.pl1 is not None else cur.pl1,
            pl2=power.pl2 if power.pl2 is not None else cur.pl2,
            pl3=power.pl3 if power.pl3 is not None else cur.pl3,
        )

    def get_gpu_settings(self) -> GpuSettings:
        return self.state.gpu

    def set_gpu_settings(self, gpu: GpuSettings) -> None:
        self._record("gpu", gpu)
        cur = self.state.gpu
        self.state.gpu = GpuSettings(
            dynamic_boost_w=gpu.dynamic_boost_w
            if gpu.dynamic_boost_w is not None
            else cur.dynamic_boost_w,
            temp_target_c=gpu.temp_target_c if gpu.temp_target_c is not None else cur.temp_target_c,
        )

    def get_platform_profile(self) -> str | None:
        return self.state.platform_profile

    def set_platform_profile(self, profile: str) -> None:
        if profile not in FIRMWARE_CURVES:
            raise BackendError(f"power mode '{profile}' isn't available")
        self._record("platform_profile", profile)
        self.state.platform_profile = profile
        # Like the real firmware: switching profile drops custom curves.
        for fan in self.fans.values():
            fan.curve = FIRMWARE_CURVES[profile]
            fan.mode = FanMode.FIRMWARE

    def get_battery_limit(self) -> int | None:
        return self.state.battery_limit

    def set_battery_limit(self, percent: int) -> None:
        self._record("battery_limit", percent)
        self.state.battery_limit = percent

    def get_battery_health(self) -> float | None:
        return 90.0

    def get_keyboard_brightness(self) -> int | None:
        return self.state.keyboard.brightness

    def get_panel_overdrive(self) -> bool | None:
        return self.state.panel_overdrive if self._limits.panel_overdrive else None

    def set_panel_overdrive(self, on: bool) -> None:
        self._record("panel_overdrive", on)
        self.state.panel_overdrive = on

    def get_gpu_mode(self) -> GpuModeInfo:
        s = self.state
        after = "eco" if s.gpu_mode == "eco" else s.gpu_mux_after
        return GpuModeInfo(
            mode=s.gpu_mode,
            modes=("eco", "standard", "ultimate"),
            pending=after if after != s.gpu_mode else None,
        )

    def set_gpu_mode(self, mode: str) -> None:
        s = self.state
        if mode == "ultimate":
            if s.gpu_mode == "eco":
                raise BackendError("Eco is on: switch to Standard first, then to Ultimate")
            self._record("gpu_mode", mode)
            s.gpu_mux_after = "ultimate"
        elif mode == "standard":
            self._record("gpu_mode", mode)
            s.gpu_mux_after = "standard"
            if s.gpu_mode == "eco":
                s.gpu_mode = "standard"
        elif mode == "eco":
            if s.gpu_mode == "ultimate" or s.gpu_mux_after == "ultimate":
                raise BackendError(
                    "Ultimate is on: switch to Standard and restart, then choose Eco"
                )
            self._record("gpu_mode", mode)
            s.gpu_mode = "eco"
        else:
            raise BackendError(f"unknown graphics mode {mode!r}")

    def restart(self) -> None:
        """Simulate a reboot (for tests): a pending MUX change takes effect."""
        if self.state.gpu_mode != "eco":
            self.state.gpu_mode = self.state.gpu_mux_after

    def set_keyboard_brightness(self, level: int) -> None:
        self._record("keyboard_brightness", level)
        k = self.state.keyboard
        self.state.keyboard = KeyboardLighting(k.mode, k.color, k.speed, level)

    def set_keyboard(self, kb: KeyboardLighting) -> None:
        self._record("keyboard", kb)
        brightness = kb.brightness if kb.brightness is not None else self.state.keyboard.brightness
        self.state.keyboard = KeyboardLighting(kb.mode, kb.color, kb.speed, brightness)
