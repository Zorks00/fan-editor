"""Drive the fanedit CLI against a real Controller + mock laptop, in-process."""

from __future__ import annotations

import json

import pytest

from faneditor.backends.base import FanMode
from faneditor.backends.mock import MockBackend
from faneditor.cli import main as cli
from faneditor.client import DaemonError
from faneditor.core.models import PowerLimits
from faneditor.daemon.controller import Controller, ControllerError, issues_to_list


class InProcessClient:
    """Same methods as DaemonClient, calling the controller directly."""

    def __init__(self, controller: Controller) -> None:
        self.c = controller

    def _wrap(self, fn, *args):
        try:
            return fn(*args)
        except ControllerError as e:
            raise DaemonError(str(e)) from e

    def state(self):
        return json.loads(json.dumps(self.c.state()))

    def sensors(self):
        return json.loads(json.dumps(self.c.sensors()))

    def config(self):
        return json.loads(json.dumps(self.c.config_dict()))

    def apply_profile(self, name):
        self._wrap(self.c.apply_profile, name)

    def save_profile(self, profile):
        return issues_to_list(self._wrap(self.c.save_profile, json.loads(json.dumps(profile))))

    def delete_profile(self, name):
        self._wrap(self.c.delete_profile, name)

    def rename_profile(self, old, new):
        self._wrap(self.c.rename_profile, old, new)

    def set_gpu_mode(self, mode):
        self._wrap(self.c.set_gpu_mode, mode)

    def set_battery_limit(self, percent):
        self._wrap(self.c.set_battery_limit, percent)

    def set_auto_switch(self, enabled, on_ac="", on_battery=""):
        self._wrap(self.c.set_auto_switch, enabled, on_ac, on_battery)

    def reset_to_firmware(self):
        self._wrap(self.c.reset_to_firmware)

    def config_names(self):
        return [p["name"] for p in self.config()["profiles"]]

    def set_power_mode_link(self, enabled, profiles):
        self._wrap(self.c.set_power_mode_link, enabled, profiles)

    def restore_profile(self, name):
        self._wrap(self.c.restore_profile, name)


@pytest.fixture
def env(tmp_path, monkeypatch):
    mock = MockBackend()
    controller = Controller(mock, tmp_path / "config.toml")
    controller.tick()
    monkeypatch.setattr(cli, "client_factory", lambda: InProcessClient(controller))
    return mock, controller


def run(capsys, *argv) -> tuple[int, str, str]:
    code = cli.main(list(argv))
    out, err = capsys.readouterr()
    return code, out, err


def test_parse_curve_pads_to_8_points():
    assert cli.parse_curve("40:0, 60:40%,90:100") == [[40, 0], [60, 40]] + [[90, 100]] * 6
    for bad in ("", "40-0", "40:x", ",".join(["50:50"] * 9)):
        with pytest.raises(cli.CliError):
            cli.parse_curve(bad)


def test_edit_needs_a_profile(env, capsys):
    code, _, err = run(capsys, "fan", "set", "cpu", "40:0,90:100")
    assert code == 2
    assert "no profile is active" in err


def test_fan_set_on_active_profile_applies_it(env, capsys):
    mock, _ = env
    run(capsys, "profile", "set", "Balanced")
    code, out, _ = run(capsys, "fan", "set", "both", "40:0,55:20,65:40,75:60,85:85,90:100")
    assert code == 0
    assert "Saved profile 'Balanced' and applied it." in out
    assert mock.get_fan_curve("gpu").points[-1].percent == 100
    assert mock.get_fan_mode("cpu") is FanMode.CUSTOM

    code, out, _ = run(capsys, "fan", "show", "cpu")
    assert "custom curve" in out
    assert out.count(" 90 °C  100%") == 1  # padded duplicates shown once

    run(capsys, "fan", "firmware", "gpu")
    assert mock.get_fan_mode("gpu") is FanMode.FIRMWARE


def test_quiet_curve_saves_with_warning(env, capsys):
    code, out, _ = run(capsys, "fan", "set", "cpu", "60:5,70:15,80:30", "-p", "Silent")
    assert code == 0
    assert "warning: fan is only 30% at 85 °C" in out


def test_invalid_curve_rejected(env, capsys):
    code, _, err = run(capsys, "fan", "set", "cpu", "40:50,50:20", "-p", "Silent")
    assert code == 1
    assert "fan speed goes down" in err


def test_power_set_and_default(env, capsys):
    mock, _ = env
    run(capsys, "profile", "set", "Gaming")
    code, _, _ = run(capsys, "power", "set", "--pl1", "45", "--pl2", "65", "--boost", "10")
    assert code == 0
    assert mock.get_power_limits() == PowerLimits(45, 65, 80)
    assert mock.get_gpu_settings().dynamic_boost_w == 10

    run(capsys, "power", "set", "--pl1", "default", "--pl2", "default")
    assert mock.get_power_limits() == PowerLimits(80, 80, 80)

    code, _, err = run(capsys, "power", "set", "--pl1", "999")
    assert code == 1 and "outside the allowed range 15–80 W" in err
    code, _, err = run(capsys, "power", "set", "--pl1", "lots")
    assert code == 2
    code, _, err = run(capsys, "power", "set")
    assert code == 2 and "nothing to change" in err

    code, out, _ = run(capsys, "power", "show")
    assert "CPU sustained (PL1)" in out and "range 15–80, default 80" in out


def test_power_mode(env, capsys):
    mock, _ = env
    run(capsys, "power", "set", "--mode", "quiet", "-p", "Gaming")
    run(capsys, "profile", "set", "Gaming")
    assert mock.get_platform_profile() == "quiet"


def test_profile_lifecycle(env, capsys, tmp_path):
    run(capsys, "profile", "new", "Work", "--from", "Silent")
    run(capsys, "power", "set", "--pl1", "30", "-p", "Work")
    code, out, _ = run(capsys, "profile", "list")
    assert "  Work  (quiet, custom power)" in out

    code, out, _ = run(capsys, "profile", "show", "Work")
    assert "PL1 30 W, PL2 firmware default" in out

    exported = tmp_path / "work.json"
    run(capsys, "profile", "export", "Work", str(exported))
    run(capsys, "profile", "import", str(exported), "--name", "Work copy")
    run(capsys, "profile", "rename", "Work copy", "Work 2")
    run(capsys, "profile", "delete", "Work")
    _, out, _ = run(capsys, "profile", "list")
    assert "Work 2" in out and "  Work  " not in out

    code, _, err = run(capsys, "profile", "new", "Silent")
    assert code == 2 and "already exists" in err
    code, _, err = run(capsys, "profile", "set", "Ghost")
    assert code == 1 and "no profile named 'Ghost'" in err


def test_battery(env, capsys):
    mock, _ = env
    assert run(capsys, "battery", "80")[1] == "Battery will stop charging at 80%.\n"
    assert mock.get_battery_limit() == 80
    assert "Charge limit: 80%" in run(capsys, "battery")[1]
    assert run(capsys, "battery", "5")[0] == 1


def test_keyboard(env, capsys):
    mock, _ = env
    run(capsys, "profile", "set", "Gaming")
    code, _, _ = run(capsys, "keyboard", "--color", "FF0000", "--mode", "breathing",
                     "--brightness", "2")  # fmt: skip
    assert code == 0
    kb = mock.state.keyboard
    assert (kb.color, kb.mode.value, kb.brightness) == ("#ff0000", "breathing", 2)
    code, _, err = run(capsys, "keyboard", "--brightness", "9")
    assert code == 1


def test_auto_switch(env, capsys):
    mock, controller = env
    code, _, err = run(capsys, "auto", "on", "--ac", "Gaming")
    assert code == 2
    run(capsys, "auto", "on", "--ac", "Gaming", "--battery", "Silent")
    assert controller.config.active_profile == "Gaming"
    mock.state.on_ac = False
    controller.tick()
    assert controller.config.active_profile == "Silent"
    assert "Automatic switching is on" in run(capsys, "auto")[1]
    run(capsys, "auto", "off")
    assert not controller.config.auto_switch.enabled


def test_status_and_reset(env, capsys):
    mock, _ = env
    run(capsys, "profile", "set", "Gaming")
    code, out, _ = run(capsys, "status")
    assert "Profile  Gaming" in out
    assert "Power mode   performance, your curves" in out
    code, out, _ = run(capsys, "status", "--json")
    assert json.loads(out)["state"]["active_profile"] == "Gaming"
    run(capsys, "reset")
    assert mock.get_fan_mode("cpu") is FanMode.FIRMWARE
    assert "the firmware is in control" in run(capsys, "status")[1]


def test_fnkey_and_restore(env, capsys):
    mock, controller = env
    code, out, _ = run(capsys, "fnkey")
    assert "off" in out and "performance  → Gaming" in out
    run(capsys, "fnkey", "on", "--map", "quiet=Balanced")
    assert controller.config.power_mode_link.enabled
    assert controller.config.power_mode_link.profile_for("quiet") == "Balanced"
    assert run(capsys, "fnkey", "--map", "nonsense")[0] == 2

    run(capsys, "power", "set", "--pl1", "40", "-p", "Silent")
    assert controller.config.profile("Silent").power.pl1 == 40
    code, out, _ = run(capsys, "profile", "restore", "Silent")
    assert code == 0 and controller.config.profile("Silent").power.pl1 is None


def test_bare_fanedit_shows_status(env, capsys):
    code, out, _ = run(capsys)
    assert code == 0
    assert out.startswith("Profile  none")


def test_no_color_when_not_a_terminal(env, capsys, monkeypatch):
    monkeypatch.setenv("FORCE_COLOR", "1")
    _, out, _ = run(capsys, "status")
    assert "\x1b[" in out
    _, out, _ = run(capsys, "--no-color", "status")
    assert "\x1b[" not in out
    monkeypatch.delenv("FORCE_COLOR")
    monkeypatch.setenv("NO_COLOR", "1")
    _, out, _ = run(capsys, "status")
    assert "\x1b[" not in out


def test_completion(env):
    from faneditor.cli.completion import FILES, complete

    parser = cli.build_parser()
    controller = env[1]

    def factory():
        return InProcessClient(controller)

    def c(*words):
        return complete(parser, list(words), factory)

    assert "profile" in c("") and "__complete" not in c("")
    assert c("pro") == ["probe", "profile"]
    assert c("profile", "set", "") == ["Silent", "Balanced", "Gaming"]
    assert c("profile", "set", "Ga") == ["Gaming"]
    assert c("fan", "set", "") == ["cpu", "gpu", "both"]
    assert c("fan", "set", "cpu", "40:0", "--profile", "") == ["Silent", "Balanced", "Gaming"]
    assert c("service", "stop", "") == ["asusd", "nbfc"]
    assert c("profile", "import", "") == [FILES]
    assert c("profile", "new", "") == []  # a new name: nothing to suggest
    assert "--pl1" in c("power", "set", "--")
    assert c("power", "set", "--mode", "q") == ["quiet"]


@pytest.mark.parametrize("shell", ["bash", "zsh", "fish"])
def test_completion_scripts(capsys, shell):
    assert cli.main(["completion", shell]) == 0
    out = capsys.readouterr().out
    assert "fanedit __complete" in out


def test_bash_completion_script_is_valid(capsys, tmp_path):
    import shutil
    import subprocess

    if shutil.which("bash") is None:
        pytest.skip("no bash")
    cli.main(["completion", "bash"])
    script = tmp_path / "fanedit.bash"
    script.write_text(capsys.readouterr().out)
    subprocess.run(["bash", "-n", str(script)], check=True)


def test_guide(capsys, monkeypatch):
    monkeypatch.setenv("NO_COLOR", "1")
    assert cli.main(["guide"]) == 0
    out = capsys.readouterr().out
    assert out.startswith("Fan Editor from the terminal")
    assert "fanedit profile set Gaming" in out
    assert "Tips" not in out  # only the guide, nothing after it


def test_guide_prints_straight_to_a_small_terminal(capsys, monkeypatch):
    """No pager: in a pager (less) the prompt seemed stuck until you pressed q."""
    import subprocess
    import sys

    monkeypatch.setattr(sys.stdout, "isatty", lambda: True)
    monkeypatch.setenv("PAGER", "less")

    def no_pager(*a, **k):
        raise AssertionError("the guide must not start a pager")

    monkeypatch.setattr(subprocess, "run", no_pager)
    assert cli.main(["--no-color", "guide"]) == 0
    out = capsys.readouterr().out
    assert out.rstrip().endswith("remap keys and make macros") and out.endswith("macros\n")


def test_help_points_to_guide_and_manual(capsys):
    with pytest.raises(SystemExit):
        cli.main(["--help"])
    out = capsys.readouterr().out
    assert "fanedit guide" in out and "man fanedit" in out


def test_man_page_lists_every_command():
    from pathlib import Path

    from faneditor.cli.completion import _subparsers

    page = (Path(__file__).parent.parent / "data" / "fanedit.1").read_text()
    for name in _subparsers(cli.build_parser()):
        assert f".B {name}" in page or f'.BI "{name} ' in page, f"man page misses '{name}'"
