"""The daemon's logic, independent of D-Bus so it can be tested against the mock laptop.

Responsibilities:
- Apply profiles in a safe order and remember the active one.
- Keep the user's fan curves in place: the firmware drops them whenever the power mode
  changes (Fn+F5, tuned, asusd...), so ``tick()`` re-applies them. If something keeps
  undoing them, we stop fighting and report a conflict instead of looping forever.
- Re-apply everything after resume from suspend.
- Switch profile automatically when the charger is plugged in or unplugged.
- Safety watchdog: above a critical temperature, hand the fans back to the firmware.
"""

from __future__ import annotations

import logging
import time
from collections import deque
from collections.abc import Callable, Mapping
from dataclasses import asdict, replace
from pathlib import Path
from typing import Any

from faneditor import __version__
from faneditor.backends.base import (
    FANS,
    BackendError,
    FanMode,
    HardwareBackend,
    Sensors,
    UnsupportedError,
)
from faneditor.core import config as config_store
from faneditor.core.models import (
    AutoSwitch,
    BatterySettings,
    Config,
    ConfigError,
    GpuSettings,
    PowerLimits,
    PowerModeLink,
    Profile,
    config_to_dict,
    profile_from_dict,
)
from faneditor.core.presets import PRESETS, default_config
from faneditor.core.validation import (
    ATTRIBUTE_NAMES,
    Issue,
    validate_battery,
    validate_config,
    validate_profile,
    validate_profile_name,
)

log = logging.getLogger("faneditord")

CRITICAL_TEMP_C = 95.0  # watchdog trips at or above this
RECOVER_TEMP_C = 85.0  # ...and gives control back below this
REAPPLY_LIMIT = 5  # re-applies of one fan's curve within REAPPLY_WINDOW_S...
REAPPLY_WINDOW_S = 60.0  # ...before we decide another program is fighting us
RESUME_GAP_S = 10.0  # wall clock jumping this much more than monotonic = we were asleep
SERVICES_CHECK_S = 30.0  # how often to look for conflicting programs
PROFILE_SETTLE_S = 1.0  # how long to wait for power-profiles-daemon to switch the mode
MODE_FOLLOW_PAUSE_S = 6.0  # after a charger switch, ignore power-mode changes (asusd's)

Listener = Callable[[str, dict[str, Any]], None]


class ControllerError(Exception):
    """An action failed. ``issues`` holds validation problems, if that's why."""

    def __init__(self, message: str, issues: list[Issue] | None = None) -> None:
        super().__init__(message)
        self.issues = issues or []


def issues_to_list(issues: list[Issue]) -> list[dict[str, str]]:
    return [{"severity": i.severity, "field": i.field, "message": i.message} for i in issues]


class Controller:
    def __init__(
        self,
        backend: HardwareBackend,
        config_path: Path | None,
        *,
        monotonic: Callable[[], float] = time.monotonic,
        wall: Callable[[], float] = time.time,
        platform_profile_setter: Callable[[str], bool] | None = None,
        conflict_detector: Callable[[], list[dict[str, Any]]] | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.backend = backend
        self.config_path = config_path
        self.limits = backend.limits()
        self._monotonic = monotonic
        self._wall = wall
        self.listeners: list[Listener] = []
        # e.g. power-profiles-daemon; returns False to fall back to writing sysfs.
        self.platform_profile_setter = platform_profile_setter
        self.conflict_detector = conflict_detector
        self._sleep = sleep
        self.services: list[dict[str, Any]] = []
        self._services_checked = float("-inf")

        self.last_sensors = Sensors()
        self.watchdog_tripped = False
        self._last_on_ac: bool | None = None
        self._reapplies: dict[str, deque[float]] = {k: deque() for k in (*FANS, "battery")}
        self.conflicts: set[str] = set()  # settings we stopped fighting over
        self._clock_mark = (monotonic(), wall())
        self._last_mode: str | None = None  # power mode as we last saw it
        self._ignore_mode_until = float("-inf")
        self._pending_alerts: list[tuple[str, str]] = []  # raised before anyone listens

        self.config = self._load_config()

    # ------------------------------------------------------------------ helpers

    def _load_config(self) -> Config:
        if self.config_path is None:
            return default_config()
        try:
            cfg = config_store.load(self.config_path)
        except ConfigError as e:
            backup = self.config_path.with_name(
                f"{self.config_path.name}.broken-{int(self._wall())}"
            )
            try:
                self.config_path.rename(backup)
            except OSError:
                backup = None
            log.error("config is broken (%s); using defaults. Old file kept at %s", e, backup)
            self._pending_alerts = [("error", f"Your settings file was broken and was reset: {e}")]
            return default_config()
        issues = validate_config(cfg, self.limits).errors
        if issues:
            log.warning("config has problems: %s", "; ".join(map(str, issues)))
            if cfg.active_profile is not None and cfg.profile(cfg.active_profile) is None:
                cfg = replace(cfg, active_profile=None)
        return cfg

    def _save(self) -> None:
        if self.config_path is None:
            return
        try:
            config_store.save(self.config, self.config_path)
        except OSError as e:
            log.error("couldn't save config: %s", e)
            self.alert("error", f"Couldn't save your settings: {e}")

    def emit(self, kind: str, data: dict[str, Any]) -> None:
        for listener in self.listeners:
            try:
                listener(kind, data)
            except Exception:  # a broken listener must never break the daemon
                log.exception("listener failed")

    def alert(self, level: str, message: str) -> None:
        log.log(logging.ERROR if level == "error" else logging.WARNING, "%s", message)
        self.emit("alert", {"level": level, "message": message})

    def _state_changed(self) -> None:
        self.emit("state", self.state())

    # ------------------------------------------------------------------ startup

    def start(self) -> None:
        """Apply saved settings at daemon start."""
        for level, message in self._pending_alerts:
            self.alert(level, message)
        self._pending_alerts = []
        self._check_services(force=True)
        self.last_sensors = self._read_sensors()
        self._last_on_ac = self.last_sensors.on_ac
        self._apply_saved(reason="startup")
        self._last_mode = self.backend.get_platform_profile()

    def _apply_saved(self, reason: str) -> None:
        if self.config.battery.charge_limit is not None:
            try:
                self.backend.set_battery_limit(self.config.battery.charge_limit)
            except BackendError as e:
                self.alert("warning", f"Couldn't set the battery charge limit: {e}")
        name = self._auto_switch_target(self._last_on_ac) or self.config.active_profile
        if name is not None:
            try:
                self.apply_profile(name, reason=reason)
            except ControllerError as e:
                self.alert("error", f"Couldn't apply profile '{name}' at {reason}: {e}")

    # ------------------------------------------------------------------ profiles

    def _get_profile(self, name: str) -> Profile:
        profile = self.config.profile(name)
        if profile is None:
            raise ControllerError(f"there is no profile named '{name}'")
        return profile

    def apply_profile(self, name: str, reason: str = "user", keep_power_mode: bool = False) -> None:
        profile = self._get_profile(name)
        if keep_power_mode:
            profile = replace(profile, platform_profile=None)
        result = validate_profile(profile, self.limits)
        if not result.ok:
            raise ControllerError("; ".join(i.message for i in result.errors), issues=result.errors)

        failures = self._write_profile(profile)
        self._last_mode = self.backend.get_platform_profile()
        self.conflicts.clear()
        for q in self._reapplies.values():
            q.clear()
        if failures:
            raise ControllerError("; ".join(failures))

        log.info("applied profile '%s' (%s)", name, reason)
        if self.config.active_profile != name:
            self.config = replace(self.config, active_profile=name)
            self._save()
        self._state_changed()

    def _default(self, key: str) -> int | None:
        return (self.limits.defaults or {}).get(ATTRIBUTE_NAMES[key])

    def _write_profile(self, profile: Profile) -> list[str]:
        """Write every part of ``profile``. Returns the parts that failed."""
        failures: list[str] = []
        p = profile.power
        g = profile.gpu
        steps: list[tuple[str, Callable[[], None]]] = []
        # Power mode first: changing it resets the fan curves.
        mode = profile.platform_profile
        if mode is not None and self.backend.get_platform_profile() != mode:
            steps.append(("power mode", lambda: self._set_platform_profile(mode)))
        if self.limits.ranges:
            power = PowerLimits(
                pl1=p.pl1 if p.pl1 is not None else self._default("pl1"),
                pl2=p.pl2 if p.pl2 is not None else self._default("pl2"),
                pl3=p.pl3 if p.pl3 is not None else self._default("pl3"),
            )
            gpu = GpuSettings(
                dynamic_boost_w=g.dynamic_boost_w
                if g.dynamic_boost_w is not None
                else self._default("dynamic_boost_w"),
                temp_target_c=g.temp_target_c
                if g.temp_target_c is not None
                else self._default("temp_target_c"),
            )
            steps.append(("CPU power limits", lambda: self.backend.set_power_limits(power)))
            steps.append(("GPU settings", lambda: self.backend.set_gpu_settings(gpu)))
        if self.limits.fan_curves:
            for fan in FANS:
                if fan not in self.limits.fan_curves:
                    continue
                curve = profile.cpu_fan if fan == "cpu" else profile.gpu_fan
                if curve is None:
                    steps.append((f"{fan} fan", lambda fan=fan: self.backend.set_fan_firmware(fan)))
                elif not self.watchdog_tripped:
                    steps.append(
                        (
                            f"{fan} fan curve",
                            lambda fan=fan, c=curve: self.backend.set_fan_curve(fan, c),
                        )
                    )
        kb = profile.keyboard
        if kb is not None:
            steps.append(("keyboard", lambda: self.backend.set_keyboard(kb)))
        overdrive = profile.panel_overdrive
        if overdrive is not None and self.limits.panel_overdrive:
            steps.append(("screen overdrive", lambda: self.backend.set_panel_overdrive(overdrive)))

        for what, step in steps:
            try:
                step()
            except UnsupportedError as e:
                log.info("skipped %s: %s", what, e)
            except BackendError as e:
                log.error("failed to set %s: %s", what, e)
                failures.append(f"{what}: {e}")
        return failures

    def _set_platform_profile(self, name: str) -> None:
        """Prefer power-profiles-daemon so the desktop's power menu stays in sync."""
        if self.platform_profile_setter is not None and self.platform_profile_setter(name):
            deadline = self._monotonic() + PROFILE_SETTLE_S
            while self._monotonic() < deadline:
                if self.backend.get_platform_profile() == name:
                    return
                self._sleep(0.05)
            log.warning("power-profiles service didn't switch to %s; writing it directly", name)
        self.backend.set_platform_profile(name)

    def validate_profile_dict(self, data: Mapping[str, Any]) -> list[Issue]:
        try:
            profile = profile_from_dict(data)
        except ConfigError as e:
            return [Issue("error", "profile", str(e))]
        return validate_profile(profile, self.limits).issues

    def save_profile(self, data: Mapping[str, Any]) -> list[Issue]:
        """Add or replace a profile. Returns warnings. Re-applies it if it's active."""
        try:
            profile = profile_from_dict(data)
        except ConfigError as e:
            raise ControllerError(str(e)) from e
        result = validate_profile(profile, self.limits)
        if not result.ok:
            raise ControllerError("; ".join(i.message for i in result.errors), issues=result.errors)
        self.config = self.config.with_profile(profile)
        self._save()
        if self.config.active_profile == profile.name:
            self.apply_profile(profile.name, reason="profile edited")
        else:
            self._state_changed()
        return result.warnings

    def restore_profile(self, name: str) -> None:
        """Put a built-in profile back to how Fan Editor ships it (re-adds it if deleted)."""
        preset = next((p for p in PRESETS if p.name == name), None)
        if preset is None:
            raise ControllerError(
                f"'{name}' isn't a built-in profile, so it has no defaults to restore"
            )
        self.config = self.config.with_profile(preset)
        self._save()
        if self.config.active_profile == name:
            self.apply_profile(name, reason="restored defaults")
        else:
            self._state_changed()

    def delete_profile(self, name: str) -> None:
        self._get_profile(name)
        auto = self.config.auto_switch
        if name in (auto.on_ac, auto.on_battery) and auto.enabled:
            raise ControllerError(
                f"'{name}' is used for automatic charger switching; change that first"
            )
        self.config = self.config.without_profile(name)
        self.config = replace(
            self.config,
            auto_switch=replace(
                auto,
                on_ac=None if auto.on_ac == name else auto.on_ac,
                on_battery=None if auto.on_battery == name else auto.on_battery,
            ),
        )
        self._save()
        self._state_changed()

    def rename_profile(self, old: str, new: str) -> None:
        profile = self._get_profile(old)
        if old == new:
            return
        result = validate_profile_name(new)
        if not result.ok:
            raise ControllerError(result.errors[0].message, issues=result.errors)
        if self.config.profile(new) is not None:
            raise ControllerError(f"a profile named '{new}' already exists")
        profiles = tuple(profile.renamed(new) if p.name == old else p for p in self.config.profiles)
        auto = self.config.auto_switch
        self.config = replace(
            self.config,
            profiles=profiles,
            active_profile=new if self.config.active_profile == old else self.config.active_profile,
            auto_switch=replace(
                auto,
                on_ac=new if auto.on_ac == old else auto.on_ac,
                on_battery=new if auto.on_battery == old else auto.on_battery,
            ),
            power_mode_link=replace(
                self.config.power_mode_link,
                profiles=tuple(
                    (m, new if n == old else n) for m, n in self.config.power_mode_link.profiles
                ),
            ),
        )
        self._save()
        self._state_changed()

    # ------------------------------------------------------------------ global settings

    def set_battery_limit(self, percent: int) -> None:
        battery = BatterySettings(charge_limit=percent)
        self.conflicts.discard("battery")
        self._reapplies["battery"].clear()
        result = validate_battery(battery, self.limits)
        if not result.ok:
            raise ControllerError(result.errors[0].message, issues=result.errors)
        try:
            self.backend.set_battery_limit(percent)
        except BackendError as e:
            raise ControllerError(str(e)) from e
        self.config = replace(self.config, battery=battery)
        self._save()
        self._state_changed()

    def set_power_mode_link(self, enabled: bool, profiles: Mapping[str, str]) -> None:
        link = PowerModeLink(
            enabled=enabled, profiles=tuple((m, n) for m, n in profiles.items() if n)
        )
        candidate = replace(self.config, power_mode_link=link)
        errors = [
            i
            for i in validate_config(candidate, self.limits).errors
            if "power_mode_link" in i.field
        ]
        if errors:
            raise ControllerError(errors[0].message, issues=errors)
        self.config = candidate
        self._last_mode = self.backend.get_platform_profile()
        self._save()
        self._state_changed()

    def check_power_mode(self) -> None:
        """Fn+F5 or the desktop power menu changed the mode: switch to the linked profile.

        Cheap (one file read), so the daemon calls it often for a snappy Fn+F5.
        """
        mode = self.backend.get_platform_profile()
        if mode is None or mode == self._last_mode:
            return
        previous, self._last_mode = self._last_mode, mode
        link = self.config.power_mode_link
        if previous is None or not link.enabled or self._monotonic() < self._ignore_mode_until:
            return
        target = link.profile_for(mode)
        if target is None or target == self.config.active_profile:
            return
        try:
            self.apply_profile(target, reason=f"power mode changed to {mode}", keep_power_mode=True)
        except ControllerError as e:
            self.alert("error", f"Couldn't switch to '{target}': {e}")
            return
        self.emit("alert", {"level": "info", "message": f"Profile: {target}"})

    def set_gpu_mode(self, mode: str) -> None:
        """Switch graphics mode. Eco and back happen at once; Ultimate needs a restart."""
        from faneditor.backends.base import GPU_MODES

        if mode not in GPU_MODES:
            raise ControllerError(f"graphics mode must be one of: {', '.join(GPU_MODES)}")
        try:
            self.backend.set_gpu_mode(mode)
        except BackendError as e:
            raise ControllerError(str(e)) from e
        info = self.backend.get_gpu_mode()
        log.info("graphics mode set to %s (now %s, after restart %s)", mode, info.mode,
                 info.pending or info.mode)  # fmt: skip
        if info.pending:
            message = f"Restart the laptop to switch to {info.pending}."
            self.emit("alert", {"level": "info", "message": message})
        self._state_changed()

    def set_keyboard_brightness(self, level: int) -> None:
        """Set the backlight now. If the active profile sets lighting, it remembers the level."""
        top = self.limits.keyboard_max_brightness
        if top is None:
            raise ControllerError("this laptop has no keyboard backlight")
        if not 0 <= level <= top:
            raise ControllerError(f"brightness must be 0–{top}")
        try:
            self.backend.set_keyboard_brightness(level)
        except BackendError as e:
            raise ControllerError(str(e)) from e
        active = self.config.profile(self.config.active_profile or "")
        if active is not None and active.keyboard is not None:
            kb = replace(active.keyboard, brightness=level)
            self.config = self.config.with_profile(replace(active, keyboard=kb))
            self._save()
        self._state_changed()

    def set_auto_switch(self, enabled: bool, on_ac: str | None, on_battery: str | None) -> None:
        auto = AutoSwitch(enabled=enabled, on_ac=on_ac or None, on_battery=on_battery or None)
        candidate = replace(self.config, auto_switch=auto)
        errors = [
            i for i in validate_config(candidate, self.limits).errors if "auto_switch" in i.field
        ]
        if errors:
            raise ControllerError(errors[0].message, issues=errors)
        self.config = candidate
        self._save()
        if enabled:
            target = self._auto_switch_target(self.last_sensors.on_ac)
            if target and target != self.config.active_profile:
                self.apply_profile(target, reason="automatic switching turned on")
                return
        self._state_changed()

    def reset_to_firmware(self) -> None:
        """Panic button: fans back to firmware, power limits back to defaults."""
        failures = []
        for fan in self.limits.fan_curves or ():
            try:
                self.backend.set_fan_firmware(fan)
            except BackendError as e:
                failures.append(str(e))
        if self.limits.ranges:
            try:
                self.backend.set_power_limits(
                    PowerLimits(self._default("pl1"), self._default("pl2"), self._default("pl3"))
                )
                self.backend.set_gpu_settings(
                    GpuSettings(self._default("dynamic_boost_w"), self._default("temp_target_c"))
                )
            except BackendError as e:
                failures.append(str(e))
        self.config = replace(
            self.config,
            active_profile=None,
            auto_switch=replace(self.config.auto_switch, enabled=False),
        )
        self._save()
        self._state_changed()
        if failures:
            raise ControllerError("; ".join(failures))

    # ------------------------------------------------------------------ periodic work

    def _read_sensors(self) -> Sensors:
        try:
            return self.backend.read_sensors()
        except Exception:
            log.exception("reading sensors failed")
            return Sensors()

    def tick(self) -> None:
        """Called every couple of seconds by the daemon's main loop."""
        self._detect_resume()
        self._check_services()
        self.last_sensors = s = self._read_sensors()
        self._watchdog(s)
        self._auto_switch(s)
        self.check_power_mode()
        self._reconcile_fans()
        self._reconcile_battery()

    def _check_services(self, force: bool = False) -> None:
        if self.conflict_detector is None:
            return
        now = self._monotonic()
        if not force and now - self._services_checked < SERVICES_CHECK_S:
            return
        self._services_checked = now
        try:
            found = self.conflict_detector()
        except Exception:
            log.exception("checking for other programs failed")
            return
        if found != self.services:
            self.services = found
            for s in found:
                log.warning("%s", s["message"])
            self._state_changed()

    def _too_many_reapplies(self, key: str) -> bool:
        """Record a re-apply of ``key``; True if something keeps undoing it."""
        now = self._monotonic()
        q = self._reapplies[key]
        while q and now - q[0] > REAPPLY_WINDOW_S:
            q.popleft()
        if len(q) >= REAPPLY_LIMIT:
            return True
        q.append(now)
        return False

    def _reconcile_battery(self) -> None:
        want = self.config.battery.charge_limit
        if want is None or "battery" in self.conflicts:
            return
        try:
            if self.backend.get_battery_limit() in (None, want):
                return
            if self._too_many_reapplies("battery"):
                self.conflicts.add("battery")
                self.alert(
                    "error",
                    "Another program (asusd?) keeps changing the battery charge limit. "
                    "Fan Editor stopped re-applying it.",
                )
                self._state_changed()
                return
            log.info("battery limit was changed by something else; setting it back to %s%%", want)
            self.backend.set_battery_limit(want)
        except BackendError as e:
            log.error("couldn't re-apply battery limit: %s", e)

    def _detect_resume(self) -> None:
        mono, wall = self._monotonic(), self._wall()
        last_mono, last_wall = self._clock_mark
        self._clock_mark = (mono, wall)
        # The monotonic clock stops during suspend; the wall clock doesn't.
        if (wall - last_wall) - (mono - last_mono) > RESUME_GAP_S:
            self.on_resume()

    def on_resume(self) -> None:
        log.info("resumed from sleep; re-applying settings")
        self.last_sensors = self._read_sensors()
        self._last_on_ac = self.last_sensors.on_ac
        self._apply_saved(reason="resume")

    def _watchdog(self, s: Sensors) -> None:
        temps = [t for t in (s.cpu_temp_c, s.gpu_temp_c) if t is not None]
        hottest = max(temps, default=None)
        if hottest is None:
            return
        if not self.watchdog_tripped and hottest >= CRITICAL_TEMP_C:
            self.watchdog_tripped = True
            for fan in self.limits.fan_curves or ():
                try:
                    self.backend.set_fan_firmware(fan)
                except BackendError:
                    log.exception("watchdog couldn't reset %s fan", fan)
            self.alert(
                "error",
                f"Temperature reached {hottest:.0f} °C. Fans were handed back to the firmware "
                "for safety.",
            )
            self._state_changed()
        elif self.watchdog_tripped and hottest < RECOVER_TEMP_C:
            self.watchdog_tripped = False
            self.alert(
                "warning",
                f"Temperature is back to {hottest:.0f} °C; your fan curves are active again.",
            )
            self._reconcile_fans()
            self._state_changed()

    def _auto_switch_target(self, on_ac: bool | None) -> str | None:
        auto = self.config.auto_switch
        if not auto.enabled or on_ac is None:
            return None
        return auto.on_ac if on_ac else auto.on_battery

    def _auto_switch(self, s: Sensors) -> None:
        if s.on_ac is None or s.on_ac == self._last_on_ac:
            return
        self._last_on_ac = s.on_ac
        target = self._auto_switch_target(s.on_ac)
        # asusd may change the power mode on charger events too; don't treat that as Fn+F5.
        self._ignore_mode_until = self._monotonic() + MODE_FOLLOW_PAUSE_S
        if target and target != self.config.active_profile:
            where = "charger plugged in" if s.on_ac else "on battery"
            try:
                self.apply_profile(target, reason=where)
                self.emit(
                    "alert", {"level": "info", "message": f"Switched to '{target}' ({where})"}
                )
            except ControllerError as e:
                self.alert("error", f"Couldn't switch to '{target}': {e}")

    def _reconcile_fans(self) -> None:
        name = self.config.active_profile
        if name is None or self.watchdog_tripped:
            return
        profile = self.config.profile(name)
        if profile is None:
            return
        for fan in FANS:
            desired = profile.cpu_fan if fan == "cpu" else profile.gpu_fan
            if desired is None or fan in self.conflicts:
                continue
            if self.limits.fan_curves is not None and fan not in self.limits.fan_curves:
                continue
            try:
                if (
                    self.backend.get_fan_mode(fan) is FanMode.CUSTOM
                    and self.backend.get_fan_curve(fan) == desired
                ):
                    continue
                if self._too_many_reapplies(fan):
                    self.conflicts.add(fan)
                    self.alert(
                        "error",
                        f"Another program keeps changing the {fan.upper()} fan curve "
                        "(asusd?). Fan Editor stopped re-applying it; apply a profile again "
                        "after closing the other program.",
                    )
                    self._state_changed()
                    continue
                log.info("%s fan curve was reset (power mode change?); re-applying", fan)
                self.backend.set_fan_curve(fan, desired)
            except BackendError as e:
                log.error("couldn't re-apply %s fan curve: %s", fan, e)

    # ------------------------------------------------------------------ reporting

    def state(self) -> dict[str, Any]:
        b = self.backend
        fans = {}
        for fan in self.limits.fan_curves or ():
            try:
                fans[fan] = {"mode": b.get_fan_mode(fan).value}
            except BackendError:
                fans[fan] = {"mode": None}
        lim = self.limits
        return {
            "version": __version__,
            "backend": b.name,
            "active_profile": self.config.active_profile,
            "platform_profile": b.get_platform_profile(),
            "fans": fans,
            "power": asdict(b.get_power_limits()),
            "gpu": asdict(b.get_gpu_settings()),
            "battery_limit": b.get_battery_limit(),
            "battery_health": b.get_battery_health(),
            "keyboard_brightness": b.get_keyboard_brightness(),
            "gpu_mode": asdict(b.get_gpu_mode()),
            "panel_overdrive": b.get_panel_overdrive(),
            "auto_switch": asdict(self.config.auto_switch),
            "power_mode_link": {
                "enabled": self.config.power_mode_link.enabled,
                "profiles": self.config.power_mode_link.as_dict(),
            },
            "watchdog_tripped": self.watchdog_tripped,
            "conflicts": sorted(self.conflicts),
            "builtin_profiles": [p.name for p in PRESETS],
            "services": self.services,
            "limits": {
                "ranges": {k: list(v) for k, v in (lim.ranges or {}).items()},
                "defaults": dict(lim.defaults or {}),
                "platform_profiles": list(lim.platform_profiles or ()),
                "keyboard_max_brightness": lim.keyboard_max_brightness,
                "keyboard_rgb": lim.keyboard_rgb,
                "fan_curves": list(lim.fan_curves or ()),
                "battery_limit": lim.battery_limit,
                "panel_overdrive": lim.panel_overdrive,
            },
        }

    def sensors(self) -> dict[str, Any]:
        return asdict(self.last_sensors)

    def config_dict(self) -> dict[str, Any]:
        return config_to_dict(self.config)
