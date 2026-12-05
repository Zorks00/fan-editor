"""Validation and safety rules.

The daemon runs these before writing anything to the hardware; the GUI runs them to show
problems while the user edits. **Errors** block applying a setting; **warnings** are shown
but allowed.

Ranges come from the laptop itself (``HardwareLimits.from_probe``) because they differ
between models. Without hardware information, broad generic bounds are used.
"""

from __future__ import annotations

import contextlib
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Literal

from faneditor.core.models import (
    FAN_CURVE_POINTS,
    BatterySettings,
    Config,
    ConfigError,
    FanCurve,
    GpuSettings,
    KeyboardLighting,
    KeyboardMode,
    PowerLimits,
    Profile,
)

# Recommended floor: a curve below this speed at this temperature gets a warning.
SAFETY_TEMP_C = 85
SAFETY_MIN_PERCENT = 50
# Below this top speed we warn that the laptop may throttle under heavy load.
LOW_MAX_PERCENT_WARNING = 80

CURVE_TEMP_MIN_C = 20
CURVE_TEMP_MAX_C = 100
BATTERY_LIMIT_RANGE = (20, 100)
PROFILE_NAME_MAX = 32

# Our setting name -> firmware attribute name.
ATTRIBUTE_NAMES = {
    "pl1": "ppt_pl1_spl",
    "pl2": "ppt_pl2_sppt",
    "pl3": "ppt_pl3_fppt",
    "dynamic_boost_w": "nv_dynamic_boost",
    "temp_target_c": "nv_temp_target",
}
# Used when we don't know the laptop's real ranges. Deliberately broad.
GENERIC_RANGES: dict[str, tuple[int, int]] = {
    "ppt_pl1_spl": (5, 250),
    "ppt_pl2_sppt": (5, 250),
    "ppt_pl3_fppt": (5, 250),
    "nv_dynamic_boost": (0, 50),
    "nv_temp_target": (60, 95),
}


@dataclass(frozen=True)
class HardwareLimits:
    """What this particular laptop accepts. ``None`` fields mean "unknown"."""

    ranges: Mapping[str, tuple[int, int]] | None = None  # firmware attribute -> (min, max)
    defaults: Mapping[str, int] | None = None  # firmware attribute -> factory default
    platform_profiles: tuple[str, ...] | None = None
    keyboard_max_brightness: int | None = None
    keyboard_rgb: bool | None = None
    panel_overdrive: bool | None = None  # screen overdrive switch present
    fan_curves: tuple[str, ...] | None = None  # e.g. ("cpu", "gpu")
    battery_limit: bool | None = None

    @classmethod
    def from_probe(cls, report: Mapping[str, Any]) -> HardwareLimits:
        ranges: dict[str, tuple[int, int]] = {}
        defaults: dict[str, int] = {}
        for name, attr in (report.get("power") or {}).get("attributes", {}).items():
            try:
                ranges[name] = (int(attr["min"]), int(attr["max"]))
            except (KeyError, TypeError, ValueError):
                ranges[name] = GENERIC_RANGES.get(name, (0, 10_000))
            with contextlib.suppress(KeyError, TypeError, ValueError):
                defaults[name] = int(attr["default"])
        pp = report.get("platform_profile")
        kb = report.get("keyboard")
        fc = report.get("fan_curves")
        batteries = (report.get("power_supplies") or {}).get("batteries", [])
        return cls(
            ranges=ranges,
            defaults=defaults,
            platform_profiles=tuple(pp["choices"]) if pp else (),
            keyboard_max_brightness=kb.get("max_brightness") if kb else None,
            keyboard_rgb=bool(kb and kb.get("rgb")),
            fan_curves=tuple(fc["curves"]) if fc else (),
            battery_limit=any(b.get("charge_limit") is not None for b in batteries),
            panel_overdrive=(report.get("display") or {}).get("panel_overdrive") is not None,
        )


@dataclass(frozen=True)
class Issue:
    severity: Literal["error", "warning"]
    field: str
    message: str

    def __str__(self) -> str:
        return f"{self.severity}: {self.field}: {self.message}"


@dataclass
class ValidationResult:
    issues: list[Issue] = field(default_factory=list)

    @property
    def errors(self) -> list[Issue]:
        return [i for i in self.issues if i.severity == "error"]

    @property
    def warnings(self) -> list[Issue]:
        return [i for i in self.issues if i.severity == "warning"]

    @property
    def ok(self) -> bool:
        return not self.errors

    def error(self, where: str, message: str) -> None:
        self.issues.append(Issue("error", where, message))

    def warning(self, where: str, message: str) -> None:
        self.issues.append(Issue("warning", where, message))

    def extend(self, other: ValidationResult) -> None:
        self.issues.extend(other.issues)


# --------------------------------------------------------------------------- fan curves


def validate_fan_curve(curve: FanCurve, where: str = "fan") -> ValidationResult:
    r = ValidationResult()
    pts = curve.points
    if len(pts) != FAN_CURVE_POINTS:
        r.error(where, f"needs exactly {FAN_CURVE_POINTS} points, got {len(pts)}")
        return r

    for i, p in enumerate(pts, start=1):
        if not CURVE_TEMP_MIN_C <= p.temp_c <= CURVE_TEMP_MAX_C:
            r.error(
                f"{where}.point{i}",
                f"temperature {p.temp_c} °C is outside {CURVE_TEMP_MIN_C}–{CURVE_TEMP_MAX_C} °C",
            )
        if not 0 <= p.percent <= 100:
            r.error(f"{where}.point{i}", f"fan speed {p.percent}% is outside 0–100%")

    for i, (a, b) in enumerate(zip(pts, pts[1:], strict=False), start=2):
        if b.temp_c < a.temp_c:
            r.error(
                f"{where}.point{i}",
                f"temperature goes down ({a.temp_c} → {b.temp_c} °C); each point must be "
                "the same or hotter than the one before",
            )
        if b.percent < a.percent:
            r.error(
                f"{where}.point{i}",
                f"fan speed goes down ({a.percent} → {b.percent}%) as it gets hotter",
            )
    if not r.ok:
        return r

    # Quiet curves are allowed (ASUS's own "quiet" curve tops out around 32%): the firmware
    # still throttles when hot, and the daemon's watchdog hands control back to the firmware
    # at critical temperatures. We warn instead of blocking.
    at_safety = curve.percent_at(SAFETY_TEMP_C)
    top = pts[-1].percent
    if at_safety < SAFETY_MIN_PERCENT:
        r.warning(
            where,
            f"fan is only {at_safety:.0f}% at {SAFETY_TEMP_C} °C; we recommend at least "
            f"{SAFETY_MIN_PERCENT}%. The laptop will run hotter and may slow itself down",
        )
    elif top < LOW_MAX_PERCENT_WARNING:
        r.warning(
            where,
            f"fan never goes above {top}%; the laptop may slow itself down under heavy load",
        )
    return r


# --------------------------------------------------------------------------- power


def _check_range(
    r: ValidationResult,
    where: str,
    value: int | None,
    attribute: str,
    limits: HardwareLimits | None,
    unit: str,
) -> None:
    if value is None:
        return
    if limits is not None and limits.ranges is not None:
        rng = limits.ranges.get(attribute)
        if rng is None:
            r.warning(where, "not supported on this laptop; it will be ignored")
            return
    else:
        rng = GENERIC_RANGES[attribute]
    lo, hi = rng
    if not lo <= value <= hi:
        r.error(where, f"{value} {unit} is outside the allowed range {lo}–{hi} {unit}")


def validate_power(
    power: PowerLimits, limits: HardwareLimits | None = None, where: str = "power"
) -> ValidationResult:
    r = ValidationResult()
    for key in ("pl1", "pl2", "pl3"):
        _check_range(r, f"{where}.{key}", getattr(power, key), ATTRIBUTE_NAMES[key], limits, "W")
    if power.pl1 is not None and power.pl2 is not None and power.pl2 < power.pl1:
        r.error(
            f"{where}.pl2",
            f"short boost ({power.pl2} W) can't be lower than sustained power ({power.pl1} W)",
        )
    if power.pl2 is not None and power.pl3 is not None and power.pl3 < power.pl2:
        r.error(
            f"{where}.pl3",
            f"fast boost ({power.pl3} W) can't be lower than short boost ({power.pl2} W)",
        )
    return r


def validate_gpu(
    gpu: GpuSettings, limits: HardwareLimits | None = None, where: str = "gpu"
) -> ValidationResult:
    r = ValidationResult()
    _check_range(
        r, f"{where}.dynamic_boost_w", gpu.dynamic_boost_w, "nv_dynamic_boost", limits, "W"
    )
    _check_range(r, f"{where}.temp_target_c", gpu.temp_target_c, "nv_temp_target", limits, "°C")
    return r


# --------------------------------------------------------------------------- battery & keyboard


def validate_battery(
    battery: BatterySettings, limits: HardwareLimits | None = None, where: str = "battery"
) -> ValidationResult:
    r = ValidationResult()
    value = battery.charge_limit
    if value is None:
        return r
    if limits is not None and limits.battery_limit is False:
        r.warning(f"{where}.charge_limit", "this laptop has no charge limit; it will be ignored")
        return r
    lo, hi = BATTERY_LIMIT_RANGE
    if not lo <= value <= hi:
        r.error(f"{where}.charge_limit", f"{value}% is outside {lo}–{hi}%")
    return r


def validate_keyboard(
    kb: KeyboardLighting, limits: HardwareLimits | None = None, where: str = "keyboard"
) -> ValidationResult:
    r = ValidationResult()
    try:
        kb.rgb  # noqa: B018 - validates the colour
    except ConfigError as e:
        r.error(f"{where}.color", str(e))
    max_b = limits.keyboard_max_brightness if limits else None
    if kb.brightness is not None:
        hi = max_b if max_b is not None else 3
        if not 0 <= kb.brightness <= hi:
            r.error(f"{where}.brightness", f"{kb.brightness} is outside 0–{hi}")
    if (
        limits is not None
        and limits.keyboard_rgb is False
        and (kb.mode != KeyboardMode.STATIC or kb.color.lower() != "#ffffff")
    ):
        r.warning(where, "this keyboard has no RGB; only brightness will be applied")
    return r


# --------------------------------------------------------------------------- profiles & config


def validate_profile_name(name: str, where: str = "name") -> ValidationResult:
    r = ValidationResult()
    if not name.strip():
        r.error(where, "profile name can't be empty")
    elif name != name.strip():
        r.error(where, "profile name can't start or end with spaces")
    elif len(name) > PROFILE_NAME_MAX:
        r.error(where, f"profile name is longer than {PROFILE_NAME_MAX} characters")
    elif any(unicodedata.category(ch).startswith("C") for ch in name):
        r.error(where, "profile name contains control characters")
    return r


def validate_profile(profile: Profile, limits: HardwareLimits | None = None) -> ValidationResult:
    where = f"profile '{profile.name}'"
    r = validate_profile_name(profile.name, f"{where}.name")
    for key, curve in (("cpu", profile.cpu_fan), ("gpu", profile.gpu_fan)):
        if curve is None:
            continue
        fan_where = f"{where}.{key}_fan"
        if limits is not None and limits.fan_curves is not None and key not in limits.fan_curves:
            r.warning(fan_where, "this laptop has no custom curve for this fan; it will be ignored")
            continue
        r.extend(validate_fan_curve(curve, fan_where))
    r.extend(validate_power(profile.power, limits, f"{where}.power"))
    r.extend(validate_gpu(profile.gpu, limits, f"{where}.gpu"))
    if profile.platform_profile is not None:
        choices = limits.platform_profiles if limits else None
        if choices is not None and profile.platform_profile not in choices:
            allowed = ", ".join(choices) or "none"
            r.error(
                f"{where}.platform_profile",
                f"'{profile.platform_profile}' isn't available (choices: {allowed})",
            )
    if profile.keyboard is not None:
        r.extend(validate_keyboard(profile.keyboard, limits, f"{where}.keyboard"))
    if profile.panel_overdrive is not None and limits is not None and not limits.panel_overdrive:
        r.warning(f"{where}.panel_overdrive",
                  "this laptop has no screen overdrive switch; it will be ignored")  # fmt: skip
    return r


def validate_config(config: Config, limits: HardwareLimits | None = None) -> ValidationResult:
    r = ValidationResult()
    seen: set[str] = set()
    for p in config.profiles:
        if p.name in seen:
            r.error(f"profile '{p.name}'", "two profiles have the same name")
        seen.add(p.name)
        r.extend(validate_profile(p, limits))

    if config.active_profile is not None and config.active_profile not in seen:
        r.error("active_profile", f"no profile named '{config.active_profile}'")

    auto = config.auto_switch
    for key in ("on_ac", "on_battery"):
        name = getattr(auto, key)
        if name is not None and name not in seen:
            r.error(f"auto_switch.{key}", f"no profile named '{name}'")
        elif name is None and auto.enabled:
            r.error(f"auto_switch.{key}", "pick a profile, or turn automatic switching off")

    link = config.power_mode_link
    choices = limits.platform_profiles if limits else None
    for mode, name in link.profiles:
        if name not in seen:
            r.error(f"power_mode_link.{mode}", f"no profile named '{name}'")
        if choices is not None and mode not in choices:
            r.error(f"power_mode_link.{mode}", f"power mode '{mode}' doesn't exist here")

    r.extend(validate_battery(config.battery, limits))
    return r
