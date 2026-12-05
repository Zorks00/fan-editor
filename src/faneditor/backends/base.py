"""The interface every hardware backend implements.

The daemon only ever talks to a ``HardwareBackend``. Linux, the fake laptop used in tests,
and (later) Windows each provide one, so the rest of Fan Editor never touches sysfs or
Windows drivers directly.

Backends do NOT validate settings beyond what the hardware physically accepts. Safety and
range checks happen in ``faneditor.core.validation`` before a backend is called.
"""

from __future__ import annotations

import enum
from abc import ABC, abstractmethod
from dataclasses import dataclass

from faneditor.core.models import FanCurve, GpuSettings, KeyboardLighting, PowerLimits
from faneditor.core.validation import HardwareLimits

FANS = ("cpu", "gpu")


class BackendError(RuntimeError):
    """A hardware operation failed. The message is safe to show to users."""


class UnsupportedError(BackendError):
    """This laptop doesn't have the requested feature."""


class FanMode(enum.Enum):
    CUSTOM = "custom"  # our curve is active
    FIRMWARE = "firmware"  # firmware's built-in curve for the current platform profile


@dataclass(frozen=True)
class Sensors:
    """A snapshot of live readings. ``None`` = not available on this laptop."""

    cpu_temp_c: float | None = None
    gpu_temp_c: float | None = None
    cpu_fan_rpm: int | None = None
    gpu_fan_rpm: int | None = None
    cpu_power_w: float | None = None
    gpu_power_w: float | None = None
    on_ac: bool | None = None
    battery_percent: int | None = None


GPU_MODES = ("eco", "standard", "ultimate")
GPU_MODE_LABELS = {
    "eco": "Eco: NVIDIA GPU off, longest battery life",
    "standard": "Standard: both GPUs, NVIDIA wakes up when needed",
    "ultimate": "Ultimate: NVIDIA GPU only, fastest (needs a restart)",
}


@dataclass(frozen=True)
class GpuModeInfo:
    """Graphics mode. ``modes`` is empty when this laptop can't switch from Linux."""

    mode: str | None = None  # what is running now
    modes: tuple[str, ...] = ()  # what can be chosen
    pending: str | None = None  # what runs after the next restart, if different
    note: str = ""  # why switching isn't possible, shown to the user


class HardwareBackend(ABC):
    name: str = "base"

    # ---- discovery & sensors

    @abstractmethod
    def limits(self) -> HardwareLimits:
        """What this laptop supports and the allowed ranges."""

    @abstractmethod
    def read_sensors(self) -> Sensors: ...

    # ---- fans

    @abstractmethod
    def get_fan_curve(self, fan: str) -> FanCurve:
        """Curve currently stored in the firmware for ``fan`` ("cpu" or "gpu")."""

    @abstractmethod
    def get_fan_mode(self, fan: str) -> FanMode: ...

    @abstractmethod
    def set_fan_curve(self, fan: str, curve: FanCurve) -> None:
        """Write ``curve`` and switch ``fan`` to it (mode becomes CUSTOM)."""

    @abstractmethod
    def set_fan_firmware(self, fan: str) -> None:
        """Hand ``fan`` back to the firmware's own curve. Used by the safety watchdog."""

    # ---- power

    @abstractmethod
    def get_power_limits(self) -> PowerLimits: ...

    @abstractmethod
    def set_power_limits(self, power: PowerLimits) -> None:
        """Write every limit that isn't None."""

    @abstractmethod
    def get_gpu_settings(self) -> GpuSettings: ...

    @abstractmethod
    def set_gpu_settings(self, gpu: GpuSettings) -> None:
        """Write every setting that isn't None."""

    @abstractmethod
    def get_platform_profile(self) -> str | None: ...

    @abstractmethod
    def set_platform_profile(self, profile: str) -> None:
        """Note: on ASUS this resets the fan curves to the firmware's for that profile."""

    # ---- battery & keyboard

    @abstractmethod
    def get_battery_limit(self) -> int | None: ...

    @abstractmethod
    def set_battery_limit(self, percent: int) -> None: ...

    def get_battery_health(self) -> float | None:
        """Full-charge capacity as a % of the design capacity, if known."""
        return None

    @abstractmethod
    def get_keyboard_brightness(self) -> int | None: ...

    def set_keyboard_brightness(self, level: int) -> None:
        """Change only the backlight brightness, leaving colour and effect alone."""
        self.set_keyboard(KeyboardLighting(brightness=level))

    @abstractmethod
    def set_keyboard(self, kb: KeyboardLighting) -> None:
        """Apply colour/effect (if the keyboard has RGB) and brightness (if not None)."""

    # ---- screen

    def get_panel_overdrive(self) -> bool | None:
        return None

    def set_panel_overdrive(self, on: bool) -> None:
        raise UnsupportedError("this laptop has no screen overdrive switch")

    # ---- graphics mode

    def get_gpu_mode(self) -> GpuModeInfo:
        return GpuModeInfo()

    def set_gpu_mode(self, mode: str) -> None:
        raise UnsupportedError("this laptop can't switch graphics mode from Linux")


def check_fan(fan: str) -> None:
    if fan not in FANS:
        raise ValueError(f"unknown fan {fan!r}, expected one of {FANS}")
