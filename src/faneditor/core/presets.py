"""Built-in profiles shipped with Fan Editor.

Presets only set fan curves and the platform profile. Power limits are left to the firmware
(``None``) because the allowed watts differ between TUF models: a preset that hard-codes
80 W would be invalid on a 45 W laptop. Users tune power on their own copies.
"""

from __future__ import annotations

from faneditor.core.models import AutoSwitch, Config, FanCurve, Profile

# The app's "Quieter <-> Cooler" slider: five levels blended between a quiet and a cool curve
# at the same temperatures, so every level is valid and the built-in profiles sit on it.
LEVEL_TEMPS = (40, 50, 60, 65, 70, 75, 80, 90)
QUIET_PCTS = (0, 0, 10, 20, 30, 45, 60, 85)
COOL_PCTS = (30, 40, 55, 65, 75, 85, 95, 100)
LEVEL_COUNT = 5


def level_pairs(level: int) -> list[list[int]]:
    f = level / (LEVEL_COUNT - 1)
    return [[t, round(q + (c - q) * f)] for t, q, c in zip(LEVEL_TEMPS, QUIET_PCTS, COOL_PCTS,
                                                          strict=True)]  # fmt: skip


SILENT_CURVE = FanCurve.from_pairs(level_pairs(1))  # "Quiet"
BALANCED_CURVE = FanCurve.from_pairs(level_pairs(2))  # "Balanced"
GAMING_CURVE = FanCurve.from_pairs(level_pairs(3))  # "Cool"

# Screen overdrive (sharper motion) is for games; the other modes turn it off.
SILENT = Profile(
    name="Silent",
    cpu_fan=SILENT_CURVE,
    gpu_fan=SILENT_CURVE,
    platform_profile="quiet",
    panel_overdrive=False,
)
BALANCED = Profile(
    name="Balanced",
    cpu_fan=BALANCED_CURVE,
    gpu_fan=BALANCED_CURVE,
    platform_profile="balanced",
    panel_overdrive=False,
)
GAMING = Profile(
    name="Gaming",
    cpu_fan=GAMING_CURVE,
    gpu_fan=GAMING_CURVE,
    platform_profile="performance",
    panel_overdrive=True,
)

PRESETS: tuple[Profile, ...] = (SILENT, BALANCED, GAMING)


def default_config() -> Config:
    """Config used on first start. Nothing is applied until the user picks a profile."""
    return Config(
        profiles=PRESETS,
        active_profile=None,
        auto_switch=AutoSwitch(enabled=False, on_ac="Balanced", on_battery="Silent"),
    )
