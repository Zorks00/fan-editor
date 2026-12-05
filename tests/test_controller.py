from __future__ import annotations

import json

import pytest

from faneditor.backends.base import BackendError, FanMode
from faneditor.backends.mock import FIRMWARE_CURVES, MockBackend
from faneditor.core import config as cfg
from faneditor.core.models import AutoSwitch, BatterySettings, Config, PowerLimits, Profile
from faneditor.core.presets import BALANCED_CURVE, GAMING_CURVE, PRESETS, SILENT_CURVE
from faneditor.daemon import controller as ctl
from faneditor.daemon.controller import Controller, ControllerError


class Clock:
    def __init__(self) -> None:
        self.mono = 1000.0
        self.wall = 1_700_000_000.0

    def advance(self, seconds: float, asleep: float = 0.0) -> None:
        self.mono += seconds
        self.wall += seconds + asleep


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def mock():
    return MockBackend()


@pytest.fixture
def path(tmp_path):
    return tmp_path / "config.toml"


def make(mock, path, clock, config: Config | None = None) -> tuple[Controller, list]:
    if config is not None:
        cfg.save(config, path)
    c = Controller(mock, path, monotonic=lambda: clock.mono, wall=lambda: clock.wall)
    events: list = []
    c.listeners.append(lambda kind, data: events.append((kind, data)))
    return c, events


def alerts(events):
    return [d["message"] for k, d in events if k == "alert"]


CUSTOM = Profile(
    name="Custom",
    cpu_fan=GAMING_CURVE,
    gpu_fan=SILENT_CURVE,
    power=PowerLimits(pl1=45, pl2=65, pl3=70),
    platform_profile="performance",  # mock starts on "balanced"
)


def test_fresh_start_applies_nothing(mock, path, clock):
    c, _ = make(mock, path, clock)
    c.start()
    assert mock.writes == []
    assert not path.exists()  # nothing saved until the user changes something


def test_apply_profile_order_and_persistence(mock, path, clock):
    c, events = make(mock, path, clock, Config(profiles=(*PRESETS, CUSTOM)))
    c.apply_profile("Custom")
    kinds = [w[0] for w in mock.writes]
    assert kinds.index("platform_profile") < kinds.index("cpu_fan_curve")
    assert mock.get_fan_curve("cpu") == GAMING_CURVE
    assert mock.get_fan_curve("gpu") == SILENT_CURVE
    assert mock.get_power_limits() == PowerLimits(45, 65, 70)
    assert cfg.load(path).active_profile == "Custom"
    assert events[-1][0] == "state"
    assert events[-1][1]["active_profile"] == "Custom"


def test_same_power_mode_is_not_rewritten(mock, path, clock):
    c, _ = make(mock, path, clock)
    c.apply_profile("Balanced")  # mock is already on "balanced"
    assert "platform_profile" not in [w[0] for w in mock.writes]


def test_empty_power_means_firmware_default(mock, path, clock):
    c, _ = make(mock, path, clock, Config(profiles=(*PRESETS, CUSTOM)))
    c.apply_profile("Custom")
    c.apply_profile("Silent")  # preset leaves power unset
    assert mock.get_power_limits() == PowerLimits(80, 80, 80)


def test_profile_without_curve_hands_fan_to_firmware(mock, path, clock):
    bare = Profile(name="Bare", cpu_fan=GAMING_CURVE)
    c, _ = make(mock, path, clock, Config(profiles=(bare,)))
    c.apply_profile("Bare")
    assert mock.get_fan_mode("cpu") is FanMode.CUSTOM
    assert mock.get_fan_mode("gpu") is FanMode.FIRMWARE


def test_apply_errors(mock, path, clock):
    bad = Profile(name="Bad", power=PowerLimits(pl1=5))
    c, _ = make(mock, path, clock, Config(profiles=(bad,)))
    with pytest.raises(ControllerError, match="no profile"):
        c.apply_profile("Nope")
    with pytest.raises(ControllerError, match="outside the allowed range") as e:
        c.apply_profile("Bad")
    assert e.value.issues
    assert mock.writes == []


def test_backend_failure_reported_and_not_marked_active(mock, path, clock):
    c, _ = make(mock, path, clock)
    mock.fail_next = BackendError("firmware said no")
    with pytest.raises(ControllerError, match="firmware said no"):
        c.apply_profile("Gaming")
    assert c.config.active_profile is None


def test_startup_reapplies_saved_profile_and_battery(mock, path, clock):
    saved = Config(profiles=PRESETS, active_profile="Gaming", battery=BatterySettings(80))
    c, _ = make(mock, path, clock, saved)
    c.start()
    assert mock.get_battery_limit() == 80
    assert mock.get_platform_profile() == "performance"
    assert mock.get_fan_curve("cpu") == GAMING_CURVE


def test_reapplies_curve_after_power_mode_change(mock, path, clock):
    c, _ = make(mock, path, clock)
    c.apply_profile("Balanced")
    mock.set_platform_profile("quiet")  # like pressing Fn+F5
    assert mock.get_fan_mode("cpu") is FanMode.FIRMWARE
    clock.advance(2)
    c.tick()
    assert mock.get_fan_mode("cpu") is FanMode.CUSTOM
    assert mock.get_fan_curve("cpu") == BALANCED_CURVE
    assert mock.get_platform_profile() == "quiet"  # we respect the user's power mode


def test_stops_fighting_another_program(mock, path, clock):
    c, events = make(mock, path, clock)
    c.apply_profile("Balanced")
    for _ in range(ctl.REAPPLY_LIMIT + 3):
        mock.set_fan_firmware("cpu")  # "asusd" undoes our curve every time
        clock.advance(2)
        c.tick()
    curve_writes = [w for w in mock.writes if w[0] == "cpu_fan_curve"]
    assert len(curve_writes) == 1 + ctl.REAPPLY_LIMIT
    assert c.conflicts == {"cpu"}
    assert any("keeps changing the CPU fan" in m for m in alerts(events))
    assert c.state()["conflicts"] == ["cpu"]
    c.apply_profile("Balanced")  # user re-applies: we try again
    assert c.conflicts == set()


def test_slow_resets_are_not_a_conflict(mock, path, clock):
    c, _ = make(mock, path, clock)
    c.apply_profile("Balanced")
    for _ in range(ctl.REAPPLY_LIMIT * 3):
        mock.set_fan_firmware("cpu")
        clock.advance(ctl.REAPPLY_WINDOW_S)
        c.tick()
    assert c.conflicts == set()


def test_watchdog_trips_and_recovers(mock, path, clock):
    c, events = make(mock, path, clock)
    c.apply_profile("Silent")
    mock.state.cpu_temp = 96
    c.tick()
    assert c.watchdog_tripped
    assert mock.get_fan_mode("cpu") is FanMode.FIRMWARE
    assert mock.get_fan_mode("gpu") is FanMode.FIRMWARE
    assert any("handed back to the firmware" in m for m in alerts(events))

    mock.state.cpu_temp = 90  # still hot: stay on firmware, don't re-apply
    c.tick()
    assert mock.get_fan_mode("cpu") is FanMode.FIRMWARE

    mock.state.cpu_temp = 70
    c.tick()
    assert not c.watchdog_tripped
    assert mock.get_fan_curve("cpu") == SILENT_CURVE
    assert mock.get_fan_mode("cpu") is FanMode.CUSTOM


def test_watchdog_uses_gpu_temperature_too(mock, path, clock):
    c, _ = make(mock, path, clock)
    c.apply_profile("Silent")
    mock.state.gpu_temp = 97
    c.tick()
    assert c.watchdog_tripped


def test_auto_switch_on_charger_change(mock, path, clock):
    c, events = make(mock, path, clock)
    c.start()
    c.set_auto_switch(True, "Gaming", "Silent")
    assert c.config.active_profile == "Gaming"  # we're on AC right now

    mock.state.on_ac = False
    c.tick()
    assert c.config.active_profile == "Silent"
    assert mock.get_platform_profile() == "quiet"
    assert "Switched to 'Silent' (on battery)" in alerts(events)

    mock.state.on_ac = True
    c.tick()
    assert c.config.active_profile == "Gaming"


def test_auto_switch_validation(mock, path, clock):
    c, _ = make(mock, path, clock)
    with pytest.raises(ControllerError, match="no profile named 'Ghost'"):
        c.set_auto_switch(True, "Ghost", "Silent")
    with pytest.raises(ControllerError, match="pick a profile"):
        c.set_auto_switch(True, "Gaming", "")


def test_auto_switch_applies_at_startup(mock, path, clock):
    saved = Config(
        profiles=PRESETS,
        active_profile="Gaming",
        auto_switch=AutoSwitch(enabled=True, on_ac="Gaming", on_battery="Silent"),
    )
    mock.state.on_ac = False
    c, _ = make(mock, path, clock, saved)
    c.start()
    assert c.config.active_profile == "Silent"


def test_resume_detected_from_clock_gap(mock, path, clock):
    c, _ = make(mock, path, clock, Config(profiles=PRESETS, active_profile="Gaming"))
    c.start()
    # Asleep for an hour: firmware forgot everything.
    mock.set_platform_profile("balanced")
    mock.state.power = PowerLimits(80, 80, 80)
    clock.advance(2, asleep=3600)
    c.tick()
    assert mock.get_platform_profile() == "performance"
    assert mock.get_fan_curve("cpu") == GAMING_CURVE


def test_save_profile(mock, path, clock):
    c, _ = make(mock, path, clock)
    warnings = c.save_profile(
        {
            "name": "Quiet",
            "cpu_fan": [
                [50, 0],
                [55, 5],
                [60, 10],
                [65, 15],
                [70, 20],
                [75, 25],
                [80, 30],
                [85, 35],
            ],
        }  # fmt: skip
    )
    assert [w.severity for w in warnings] == ["warning"]
    assert cfg.load(path).profile("Quiet") is not None
    with pytest.raises(ControllerError, match="fan speed goes down"):
        c.save_profile({"name": "Bad", "cpu_fan": [[40, 50], [50, 40]] + [[90, 90]] * 6})
    with pytest.raises(ControllerError, match="name"):
        c.save_profile({"cpu_fan": []})


def test_editing_active_profile_reapplies_it(mock, path, clock):
    c, _ = make(mock, path, clock)
    c.apply_profile("Balanced")
    c.save_profile({"name": "Balanced", "cpu_fan": GAMING_CURVE.to_pairs()})
    assert mock.get_fan_curve("cpu") == GAMING_CURVE


def test_delete_and_rename(mock, path, clock):
    c, _ = make(mock, path, clock)
    c.apply_profile("Gaming")
    c.set_auto_switch(True, "Gaming", "Silent")
    with pytest.raises(ControllerError, match="automatic charger switching"):
        c.delete_profile("Silent")

    c.rename_profile("Gaming", "Oyun")
    assert c.config.active_profile == "Oyun"
    assert c.config.auto_switch.on_ac == "Oyun"
    with pytest.raises(ControllerError, match="already exists"):
        c.rename_profile("Oyun", "Silent")
    with pytest.raises(ControllerError):
        c.rename_profile("Oyun", "  ")

    c.set_auto_switch(False, "Oyun", "Silent")
    c.delete_profile("Oyun")
    assert c.config.active_profile is None
    assert c.config.auto_switch.on_ac is None
    assert [p.name for p in cfg.load(path).profiles] == ["Silent", "Balanced"]


def test_battery_limit(mock, path, clock):
    c, _ = make(mock, path, clock)
    c.set_battery_limit(80)
    assert mock.get_battery_limit() == 80
    assert cfg.load(path).battery.charge_limit == 80
    with pytest.raises(ControllerError):
        c.set_battery_limit(5)


def test_reset_to_firmware(mock, path, clock):
    c, _ = make(mock, path, clock, Config(profiles=(*PRESETS, CUSTOM)))
    c.apply_profile("Custom")
    c.reset_to_firmware()
    assert mock.get_fan_mode("cpu") is FanMode.FIRMWARE
    assert mock.get_power_limits() == PowerLimits(80, 80, 80)
    assert c.config.active_profile is None
    c.tick()  # no profile active: nothing re-applied
    assert mock.get_fan_mode("cpu") is FanMode.FIRMWARE


def test_broken_config_is_backed_up(mock, path, clock):
    path.write_text("this is [[ not toml")
    c, events = make(mock, path, clock)
    c.start()
    assert c.config.profiles == PRESETS
    backups = list(path.parent.glob("config.toml.broken-*"))
    assert len(backups) == 1
    assert backups[0].read_text() == "this is [[ not toml"
    assert any("broken" in m for m in alerts(events))


def test_state_is_json_serialisable(mock, path, clock):
    c, _ = make(mock, path, clock)
    c.tick()
    state = json.loads(json.dumps(c.state()))
    assert state["limits"]["ranges"]["ppt_pl1_spl"] == [15, 80]
    assert state["fans"]["cpu"]["mode"] == "firmware"
    assert json.loads(json.dumps(c.sensors()))["cpu_fan_rpm"] is not None


def test_firmware_curve_matches_mock(mock):
    assert mock.get_fan_curve("cpu") == FIRMWARE_CURVES["balanced"]


# --------------------------------------------------------------------------- phase 6


def test_power_mode_goes_through_ppd(mock, path, clock):
    calls = []

    def ppd(name):
        calls.append(name)
        mock.set_platform_profile(name)  # PPD writes sysfs for us
        return True

    c = Controller(mock, path, platform_profile_setter=ppd, monotonic=lambda: clock.mono,
                   wall=lambda: clock.wall)  # fmt: skip
    c.apply_profile("Gaming")
    assert calls == ["performance"]
    assert mock.get_platform_profile() == "performance"
    assert mock.get_fan_curve("cpu") == GAMING_CURVE  # curves written after the switch


def test_falls_back_to_sysfs_when_ppd_fails(mock, path, clock):
    def advance(seconds):
        clock.mono += seconds

    c = Controller(mock, path, platform_profile_setter=lambda name: True, sleep=advance,
                   monotonic=lambda: clock.mono, wall=lambda: clock.wall)  # fmt: skip
    c.apply_profile("Silent")  # PPD "accepts" but never switches
    assert mock.get_platform_profile() == "quiet"
    c2 = Controller(mock, path, platform_profile_setter=lambda name: False)
    c2.apply_profile("Gaming")
    assert mock.get_platform_profile() == "performance"


def test_battery_limit_is_kept_in_place(mock, path, clock):
    c, events = make(mock, path, clock)
    c.set_battery_limit(80)
    mock.state.battery_limit = 100  # asusd sets its own value
    clock.advance(2)
    c.tick()
    assert mock.get_battery_limit() == 80
    for _ in range(ctl.REAPPLY_LIMIT + 1):
        mock.state.battery_limit = 100
        clock.advance(2)
        c.tick()
    assert "battery" in c.conflicts
    assert any("battery charge limit" in m for m in alerts(events))
    c.set_battery_limit(80)  # setting it again clears the conflict
    assert "battery" not in c.conflicts


def test_services_reported_and_rechecked(mock, path, clock):
    found = [{"service": "asusd", "level": "warning", "message": "asusd is running"}]
    c = Controller(mock, path, conflict_detector=lambda: list(found),
                   monotonic=lambda: clock.mono, wall=lambda: clock.wall)  # fmt: skip
    c.start()
    assert c.state()["services"] == found
    found.clear()
    clock.advance(5)
    c.tick()
    assert c.services  # not re-checked yet
    clock.advance(ctl.SERVICES_CHECK_S)
    c.tick()
    assert c.services == []


# --------------------------------------------------------------------------- restore & Fn+F5


def test_restore_builtin_profile(mock, path, clock):
    c, _ = make(mock, path, clock)
    c.apply_profile("Silent")
    c.save_profile({"name": "Silent", "cpu_fan": [[20, 100]] * 8})
    assert mock.get_fan_curve("cpu").points[0].percent == 100
    c.restore_profile("Silent")
    assert c.config.profile("Silent") == PRESETS[0]
    assert mock.get_fan_curve("cpu") == SILENT_CURVE  # active, so re-applied
    c.delete_profile("Gaming")
    c.restore_profile("Gaming")  # deleted built-ins come back
    assert c.config.profile("Gaming") is not None
    c.save_profile({"name": "Mine"})
    with pytest.raises(ControllerError, match="isn't a built-in"):
        c.restore_profile("Mine")


def test_fn_f5_switches_linked_profile(mock, path, clock):
    c, events = make(mock, path, clock)
    c.start()
    c.apply_profile("Balanced")
    c.check_power_mode()
    mock.set_platform_profile("performance")  # Fn+F5 while link is off: nothing happens
    c.check_power_mode()
    assert c.config.active_profile == "Balanced"

    c.set_power_mode_link(
        True, {"quiet": "Silent", "balanced": "Balanced", "performance": "Gaming"}
    )
    mock.set_platform_profile("quiet")  # Fn+F5
    c.check_power_mode()
    assert c.config.active_profile == "Silent"
    assert mock.get_fan_curve("cpu") == SILENT_CURVE
    assert "Profile: Silent" in alerts(events)
    mock.set_platform_profile("balanced")
    c.check_power_mode()
    assert c.config.active_profile == "Balanced"


def test_fn_f5_keeps_the_chosen_power_mode(mock, path, clock):
    c, _ = make(mock, path, clock)
    c.save_profile(
        {"name": "Gaming", "platform_profile": "quiet", "cpu_fan": GAMING_CURVE.to_pairs()}
    )
    c.set_power_mode_link(True, {"performance": "Gaming"})
    c.check_power_mode()
    mock.set_platform_profile("performance")
    c.check_power_mode()
    assert c.config.active_profile == "Gaming"
    assert mock.get_platform_profile() == "performance"  # not flipped back to the profile's quiet


def test_fn_f5_ignored_right_after_charger_switch(mock, path, clock):
    c, _ = make(mock, path, clock)
    c.start()
    c.set_auto_switch(True, "Gaming", "Silent")
    c.set_power_mode_link(True, {"balanced": "Balanced"})
    mock.state.on_ac = False
    c.tick()  # auto-switch to Silent
    mock.set_platform_profile("balanced")  # asusd also switches mode on unplug
    c.check_power_mode()
    assert c.config.active_profile == "Silent"
    clock.advance(ctl.MODE_FOLLOW_PAUSE_S + 1)
    mock.set_platform_profile("performance")
    mock.set_platform_profile("balanced")  # a real Fn+F5 later
    c._last_mode = "performance"
    c.check_power_mode()
    assert c.config.active_profile == "Balanced"


def test_power_mode_link_validation_and_rename(mock, path, clock):
    c, _ = make(mock, path, clock)
    with pytest.raises(ControllerError, match="no profile named 'Ghost'"):
        c.set_power_mode_link(True, {"quiet": "Ghost"})
    with pytest.raises(ControllerError, match="doesn't exist"):
        c.set_power_mode_link(True, {"turbo": "Gaming"})
    c.set_power_mode_link(True, {"performance": "Gaming", "quiet": ""})
    assert c.config.power_mode_link.as_dict() == {"performance": "Gaming"}
    c.rename_profile("Gaming", "Oyun")
    assert c.config.power_mode_link.as_dict() == {"performance": "Oyun"}
    c.delete_profile("Oyun")
    assert c.config.power_mode_link.as_dict() == {}
    assert cfg.load(path).power_mode_link.enabled
