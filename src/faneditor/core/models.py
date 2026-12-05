"""Data models shared by the daemon, CLI and GUI.

Pure data: no hardware access and no file I/O. Everything is immutable (frozen dataclasses)
so a profile can be passed between threads and processes safely.

Conventions:
- Fan speed is stored as a **percent** (0-100). Conversion to the firmware's 0-255 PWM
  happens only in the hardware backend.
- ``None`` in a profile setting means "use the firmware's own behaviour": the factory default
  for power limits, the firmware curve for fans. For platform profile and keyboard (which
  have no readable default) it means "leave as it is".
"""

from __future__ import annotations

import enum
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field, replace
from typing import Any, TypeVar

FAN_CURVE_POINTS = 8
_HEX_COLOR = re.compile(r"^#[0-9a-fA-F]{6}$")


class ConfigError(ValueError):
    """Raised when stored or user-supplied data has the wrong shape."""


# --------------------------------------------------------------------------- fan curves


@dataclass(frozen=True)
class CurvePoint:
    temp_c: int
    percent: int


@dataclass(frozen=True)
class FanCurve:
    """An 8-point fan curve: at ``temp_c`` the fan runs at ``percent``."""

    points: tuple[CurvePoint, ...]

    @classmethod
    def from_pairs(cls, pairs: Iterable[Iterable[int]]) -> FanCurve:
        points = []
        for pair in pairs:
            values = list(pair)
            if len(values) != 2 or not all(_is_int(v) for v in values):
                raise ConfigError(f"fan curve point must be [temperature, percent], got {pair!r}")
            points.append(CurvePoint(int(values[0]), int(values[1])))
        return cls(tuple(points))

    def to_pairs(self) -> list[list[int]]:
        return [[p.temp_c, p.percent] for p in self.points]

    def percent_at(self, temp_c: float) -> float:
        """Fan speed the curve asks for at ``temp_c`` (linear between points).

        Below the first point the first point's speed applies; above the last point the
        last point's speed applies.
        """
        pts = self.points
        if not pts:
            return 0.0
        if temp_c <= pts[0].temp_c:
            return float(pts[0].percent)
        for a, b in zip(pts, pts[1:], strict=False):
            if temp_c <= b.temp_c:
                if b.temp_c == a.temp_c:
                    return float(b.percent)
                frac = (temp_c - a.temp_c) / (b.temp_c - a.temp_c)
                return a.percent + frac * (b.percent - a.percent)
        return float(pts[-1].percent)


# --------------------------------------------------------------------------- power


@dataclass(frozen=True)
class PowerLimits:
    """CPU package power limits in watts.

    pl1 = sustained (SPL), pl2 = short boost (SPPT), pl3 = fast boost (FPPT).
    """

    pl1: int | None = None
    pl2: int | None = None
    pl3: int | None = None


@dataclass(frozen=True)
class GpuSettings:
    """NVIDIA laptop GPU settings. Laptop GPUs can't take a hard watt cap."""

    dynamic_boost_w: int | None = None
    temp_target_c: int | None = None


# --------------------------------------------------------------------------- battery & keyboard


@dataclass(frozen=True)
class BatterySettings:
    """Global (not per profile): stop charging at ``charge_limit`` percent."""

    charge_limit: int | None = None


class KeyboardMode(enum.StrEnum):
    STATIC = "static"
    BREATHING = "breathing"
    COLOR_CYCLE = "color_cycle"
    STROBE = "strobe"


class KeyboardSpeed(enum.StrEnum):
    SLOW = "slow"
    MEDIUM = "medium"
    FAST = "fast"


@dataclass(frozen=True)
class KeyboardLighting:
    mode: KeyboardMode = KeyboardMode.STATIC
    color: str = "#ffffff"
    speed: KeyboardSpeed = KeyboardSpeed.MEDIUM
    brightness: int | None = None  # 0..max_brightness (3 on TUF)

    @property
    def rgb(self) -> tuple[int, int, int]:
        if not _HEX_COLOR.match(self.color):
            raise ConfigError(f"invalid colour {self.color!r}, expected #rrggbb")
        return int(self.color[1:3], 16), int(self.color[3:5], 16), int(self.color[5:7], 16)


# --------------------------------------------------------------------------- profiles


@dataclass(frozen=True)
class Profile:
    name: str
    cpu_fan: FanCurve | None = None
    gpu_fan: FanCurve | None = None
    power: PowerLimits = field(default_factory=PowerLimits)
    gpu: GpuSettings = field(default_factory=GpuSettings)
    platform_profile: str | None = None  # quiet / balanced / performance
    keyboard: KeyboardLighting | None = None
    panel_overdrive: bool | None = None  # screen overdrive on/off; None = leave it alone

    def renamed(self, name: str) -> Profile:
        return replace(self, name=name)


@dataclass(frozen=True)
class AutoSwitch:
    """Switch profile automatically when the charger is plugged in or unplugged."""

    enabled: bool = False
    on_ac: str | None = None
    on_battery: str | None = None


DEFAULT_MODE_LINKS: tuple[tuple[str, str], ...] = (
    ("quiet", "Silent"),
    ("balanced", "Balanced"),
    ("performance", "Gaming"),
)


@dataclass(frozen=True)
class PowerModeLink:
    """When the power mode changes (Fn+F5, desktop power menu), switch to the linked profile."""

    enabled: bool = False
    profiles: tuple[tuple[str, str], ...] = DEFAULT_MODE_LINKS  # (power mode, profile name)

    def profile_for(self, mode: str | None) -> str | None:
        return next((name for m, name in self.profiles if m == mode), None)

    def as_dict(self) -> dict[str, str]:
        return dict(self.profiles)


@dataclass(frozen=True)
class Config:
    profiles: tuple[Profile, ...]
    active_profile: str | None = None
    battery: BatterySettings = field(default_factory=BatterySettings)
    auto_switch: AutoSwitch = field(default_factory=AutoSwitch)
    power_mode_link: PowerModeLink = field(default_factory=PowerModeLink)

    def profile(self, name: str) -> Profile | None:
        return next((p for p in self.profiles if p.name == name), None)

    def with_profile(self, profile: Profile) -> Config:
        """Add ``profile``, or replace the existing profile with the same name."""
        others = tuple(p for p in self.profiles if p.name != profile.name)
        if len(others) == len(self.profiles):
            return replace(self, profiles=(*self.profiles, profile))
        return replace(
            self,
            profiles=tuple(profile if p.name == profile.name else p for p in self.profiles),
        )

    def without_profile(self, name: str) -> Config:
        active = None if self.active_profile == name else self.active_profile
        link = self.power_mode_link
        return replace(
            self,
            profiles=tuple(p for p in self.profiles if p.name != name),
            active_profile=active,
            power_mode_link=replace(
                link, profiles=tuple((m, n) for m, n in link.profiles if n != name)
            ),
        )


# --------------------------------------------------------------------------- (de)serialisation
#
# Plain dicts that map 1:1 onto the TOML config file. Keys whose value is None are left
# out, because TOML has no null.


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _opt_int(data: Mapping[str, Any], key: str, where: str) -> int | None:
    value = data.get(key)
    if value is None or _is_int(value):
        return value
    raise ConfigError(f"{where}.{key} must be a whole number, got {value!r}")


def _opt_str(data: Mapping[str, Any], key: str, where: str) -> str | None:
    value = data.get(key)
    if value is None or isinstance(value, str):
        return value
    raise ConfigError(f"{where}.{key} must be text, got {value!r}")


def _table(data: Mapping[str, Any], key: str, where: str) -> Mapping[str, Any]:
    value = data.get(key, {})
    if not isinstance(value, Mapping):
        raise ConfigError(f"{where}.{key} must be a table")
    return value


def _drop_none(d: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in d.items() if v is not None and v != {}}


_E = TypeVar("_E", bound=enum.StrEnum)


def _enum(cls: type[_E], value: Any, where: str) -> _E:
    try:
        return cls(value)
    except ValueError:
        choices = ", ".join(m.value for m in cls)
        raise ConfigError(f"{where} must be one of: {choices} (got {value!r})") from None


def keyboard_to_dict(kb: KeyboardLighting) -> dict[str, Any]:
    return _drop_none(
        {
            "mode": kb.mode.value,
            "color": kb.color,
            "speed": kb.speed.value,
            "brightness": kb.brightness,
        }
    )


def keyboard_from_dict(data: Mapping[str, Any], where: str = "keyboard") -> KeyboardLighting:
    default = KeyboardLighting()
    return KeyboardLighting(
        mode=_enum(KeyboardMode, data.get("mode", default.mode), f"{where}.mode"),
        color=_opt_str(data, "color", where) or default.color,
        speed=_enum(KeyboardSpeed, data.get("speed", default.speed), f"{where}.speed"),
        brightness=_opt_int(data, "brightness", where),
    )


def profile_to_dict(p: Profile) -> dict[str, Any]:
    return _drop_none(
        {
            "name": p.name,
            "platform_profile": p.platform_profile,
            "cpu_fan": p.cpu_fan.to_pairs() if p.cpu_fan else None,
            "gpu_fan": p.gpu_fan.to_pairs() if p.gpu_fan else None,
            "power": _drop_none({"pl1": p.power.pl1, "pl2": p.power.pl2, "pl3": p.power.pl3}),
            "gpu": _drop_none(
                {
                    "dynamic_boost_w": p.gpu.dynamic_boost_w,
                    "temp_target_c": p.gpu.temp_target_c,
                }
            ),
            "keyboard": keyboard_to_dict(p.keyboard) if p.keyboard else None,
            "panel_overdrive": p.panel_overdrive,
        }
    )


def profile_from_dict(data: Mapping[str, Any]) -> Profile:
    name = data.get("name")
    if not isinstance(name, str):
        raise ConfigError(f"every profile needs a text 'name', got {name!r}")
    where = f"profile '{name}'"

    def curve(key: str) -> FanCurve | None:
        value = data.get(key)
        if value is None:
            return None
        if not isinstance(value, list):
            raise ConfigError(f"{where}.{key} must be a list of [temperature, percent] pairs")
        return FanCurve.from_pairs(value)

    power = _table(data, "power", where)
    gpu = _table(data, "gpu", where)
    kb = data.get("keyboard")
    if kb is not None and not isinstance(kb, Mapping):
        raise ConfigError(f"{where}.keyboard must be a table")
    return Profile(
        name=name,
        cpu_fan=curve("cpu_fan"),
        gpu_fan=curve("gpu_fan"),
        power=PowerLimits(
            pl1=_opt_int(power, "pl1", f"{where}.power"),
            pl2=_opt_int(power, "pl2", f"{where}.power"),
            pl3=_opt_int(power, "pl3", f"{where}.power"),
        ),
        gpu=GpuSettings(
            dynamic_boost_w=_opt_int(gpu, "dynamic_boost_w", f"{where}.gpu"),
            temp_target_c=_opt_int(gpu, "temp_target_c", f"{where}.gpu"),
        ),
        platform_profile=_opt_str(data, "platform_profile", where),
        keyboard=keyboard_from_dict(kb, f"{where}.keyboard") if kb is not None else None,
        panel_overdrive=_opt_bool(data, "panel_overdrive", where),
    )


def _opt_bool(data: Mapping[str, Any], key: str, where: str) -> bool | None:
    value = data.get(key)
    if value is None or isinstance(value, bool):
        return value
    raise ConfigError(f"{where}.{key} must be true or false (got {value!r})")


def config_to_dict(c: Config) -> dict[str, Any]:
    return _drop_none(
        {
            "active_profile": c.active_profile,
            "battery": _drop_none({"charge_limit": c.battery.charge_limit}),
            "auto_switch": _drop_none(
                {
                    "enabled": c.auto_switch.enabled,
                    "on_ac": c.auto_switch.on_ac,
                    "on_battery": c.auto_switch.on_battery,
                }
            ),
            "power_mode_link": {
                "enabled": c.power_mode_link.enabled,
                "profiles": c.power_mode_link.as_dict(),
            },
            "profiles": [profile_to_dict(p) for p in c.profiles],
        }
    )


def config_from_dict(data: Mapping[str, Any]) -> Config:
    raw_profiles = data.get("profiles", [])
    if not isinstance(raw_profiles, list) or not all(isinstance(p, Mapping) for p in raw_profiles):
        raise ConfigError("'profiles' must be a list of [[profiles]] tables")
    battery = _table(data, "battery", "config")
    auto = _table(data, "auto_switch", "config")
    enabled = auto.get("enabled", False)
    if not isinstance(enabled, bool):
        raise ConfigError(f"auto_switch.enabled must be true or false, got {enabled!r}")
    link_data = _table(data, "power_mode_link", "config")
    link_enabled = link_data.get("enabled", False)
    if not isinstance(link_enabled, bool):
        raise ConfigError("power_mode_link.enabled must be true or false")
    if "profiles" in link_data:
        links = _table(link_data, "profiles", "power_mode_link")
        if not all(isinstance(v, str) for v in links.values()):
            raise ConfigError("power_mode_link.profiles values must be profile names")
        link = PowerModeLink(enabled=link_enabled, profiles=tuple(links.items()))
    else:
        link = PowerModeLink(enabled=link_enabled)
    return Config(
        power_mode_link=link,
        profiles=tuple(profile_from_dict(p) for p in raw_profiles),
        active_profile=_opt_str(data, "active_profile", "config"),
        battery=BatterySettings(charge_limit=_opt_int(battery, "charge_limit", "battery")),
        auto_switch=AutoSwitch(
            enabled=enabled,
            on_ac=_opt_str(auto, "on_ac", "auto_switch"),
            on_battery=_opt_str(auto, "on_battery", "auto_switch"),
        ),
    )
