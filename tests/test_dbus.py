from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
import sys
import time
import xml.etree.ElementTree as ET

import pytest

from faneditor.backends.mock import MockBackend
from faneditor.daemon.controller import Controller
from faneditor.daemon.dbus_service import (
    ERR_DENIED,
    ERR_FAILED,
    ERR_INVALID_ARGS,
    ERR_UNKNOWN_METHOD,
    METHODS,
    FanEditorService,
    _DBusFailure,
    introspection_xml,
)


class FakeBus:
    def __init__(self) -> None:
        self.sent = []

    def send(self, msg):
        self.sent.append(msg)


def make_service(tmp_path, allowed: bool):
    async def authorize(_sender):
        return allowed

    controller = Controller(MockBackend(), tmp_path / "config.toml")
    bus = FakeBus()
    return FanEditorService(bus, controller, authorize), bus


def call(service, member, *args, sig=None):
    return asyncio.run(service.call(member, list(args), ":1.42", sig))


def test_read_methods_need_no_permission(tmp_path):
    service, _ = make_service(tmp_path, allowed=False)
    sig, body = call(service, "GetState")
    assert sig == "s"
    assert json.loads(body[0])["backend"] == "mock"
    assert json.loads(call(service, "GetConfig")[1][0])["profiles"][0]["name"] == "Silent"


def test_write_methods_need_permission(tmp_path):
    service, _ = make_service(tmp_path, allowed=False)
    with pytest.raises(_DBusFailure) as e:
        call(service, "ApplyProfile", "Gaming")
    assert e.value.name == ERR_DENIED
    assert service.controller.config.active_profile is None


def test_apply_and_signals(tmp_path):
    service, bus = make_service(tmp_path, allowed=True)
    service.controller.listeners.append(service.on_controller_event)
    assert call(service, "ApplyProfile", "Gaming") == ("", [])
    signal = bus.sent[-1]
    assert signal.member == "StateChanged"
    assert json.loads(signal.body[0])["active_profile"] == "Gaming"


def test_errors(tmp_path):
    service, _ = make_service(tmp_path, allowed=True)
    with pytest.raises(_DBusFailure) as e:
        call(service, "ApplyProfile", "Nope")
    assert e.value.name == ERR_FAILED
    assert "no profile named 'Nope'" in e.value.text
    with pytest.raises(_DBusFailure) as e:
        call(service, "Explode")
    assert e.value.name == ERR_UNKNOWN_METHOD
    with pytest.raises(_DBusFailure) as e:
        call(service, "ApplyProfile", 5, sig="u")
    assert e.value.name == ERR_INVALID_ARGS
    with pytest.raises(_DBusFailure, match="not valid JSON"):
        call(service, "SaveProfile", "{nope")


def test_validate_and_save_profile(tmp_path):
    service, _ = make_service(tmp_path, allowed=True)
    profile = {"name": "Mine", "power": {"pl1": 100}}
    issues = json.loads(call(service, "ValidateProfile", json.dumps(profile))[1][0])
    assert issues[0]["severity"] == "error"
    profile["power"]["pl1"] = 40
    warnings = json.loads(call(service, "SaveProfile", json.dumps(profile))[1][0])
    assert warnings == []
    assert service.controller.config.profile("Mine") is not None


def test_introspection_is_valid_xml():
    root = ET.fromstring(introspection_xml().split("\n", 2)[2])
    names = {m.get("name") for m in root.iter("method")}
    assert set(METHODS) <= names
    assert {s.get("name") for s in root.iter("signal")} == {
        "StateChanged",
        "SensorsUpdated",
        "Alert",
    }


# --------------------------------------------------------------------------- end to end


@pytest.fixture
def private_bus():
    exe = shutil.which("dbus-daemon")
    if exe is None:
        pytest.skip("dbus-daemon not installed")
    proc = subprocess.Popen(
        [exe, "--session", "--nofork", "--print-address"],
        stdout=subprocess.PIPE,
        text=True,
    )
    address = proc.stdout.readline().strip()
    yield address
    proc.terminate()
    proc.wait()


def test_end_to_end_with_cli(private_bus, tmp_path, monkeypatch, capsys):
    """Start the real daemon (mock backend) on a private bus and drive it with fanedit."""
    env = {**os.environ, "DBUS_SESSION_BUS_ADDRESS": private_bus}
    monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", private_bus)
    config = tmp_path / "config.toml"
    daemon = subprocess.Popen(
        [sys.executable, "-m", "faneditor.daemon.main", "--mock", "--session",
         "--config", str(config), "--interval", "0.2"],
        env=env,
        stderr=subprocess.PIPE,
        text=True,
    )  # fmt: skip
    from faneditor.cli.main import main as fanedit
    from faneditor.client import DaemonClient, DaemonError

    client = DaemonClient(session=True)
    try:
        for _ in range(50):
            try:
                client.state()
                break
            except DaemonError:
                time.sleep(0.1)
        else:
            pytest.fail("daemon didn't start")

        assert fanedit(["--session", "profile", "set", "Gaming"]) == 0
        assert fanedit(["--session", "profile", "list"]) == 0
        out = capsys.readouterr().out
        assert "* Gaming" in out
        assert fanedit(["--session", "status"]) == 0
        out = capsys.readouterr().out
        assert "Profile  Gaming" in out
        assert "Power mode   performance, your curves" in out

        assert fanedit(["--session", "profile", "set", "Nope"]) == 1
        assert "no profile named 'Nope'" in capsys.readouterr().err
        assert "Gaming" in config.read_text()
    finally:
        daemon.terminate()
        daemon.wait(timeout=5)

    assert fanedit(["--session", "status"]) == 1
    assert "not running" in capsys.readouterr().err


# --------------------------------------------------------------------------- other services


class FakeSystemd:
    def __init__(self) -> None:
        self.calls = []
        self.masked = set()

    async def unit_file_state(self, unit):
        return "masked" if unit in self.masked else "static"

    async def stop(self, unit):
        self.calls.append(("stop", unit))
        self.masked.add(unit)

    async def start(self, unit):
        self.calls.append(("start", unit))
        self.masked.discard(unit)


def make_service_with_systemd(tmp_path, allowed_actions):
    from faneditor.daemon.dbus_service import ACTION_CHANGE

    systemd = FakeSystemd()

    async def authorize(_sender, action=ACTION_CHANGE):
        return action in allowed_actions

    def detector():
        if "asusd.service" in systemd.masked:
            return []
        return [{"service": "asusd", "level": "warning", "message": "x", "manageable": True}]

    controller = Controller(MockBackend(), tmp_path / "c.toml", conflict_detector=detector)
    controller.start()
    return FanEditorService(FakeBus(), controller, authorize, systemd=systemd), systemd


def test_stop_and_start_asusd(tmp_path):
    from faneditor.daemon.dbus_service import ACTION_CHANGE, ACTION_SERVICES

    service, systemd = make_service_with_systemd(tmp_path, {ACTION_CHANGE, ACTION_SERVICES})
    status = json.loads(call(service, "GetServiceStatus", "asusd")[1][0])
    assert status == {"unit": "asusd.service", "state": "static", "running": True}

    call(service, "SetServiceEnabled", "asusd", False)
    assert systemd.calls == [("stop", "asusd.service")]
    assert service.controller.services == []
    status = json.loads(call(service, "GetServiceStatus", "asusd")[1][0])
    assert status["state"] == "masked" and not status["running"]

    call(service, "SetServiceEnabled", "asusd", True)
    assert systemd.calls[-1] == ("start", "asusd.service")
    assert service.controller.services[0]["service"] == "asusd"


def test_stopping_services_needs_its_own_permission(tmp_path):
    from faneditor.daemon.dbus_service import ACTION_CHANGE

    service, systemd = make_service_with_systemd(tmp_path, {ACTION_CHANGE})
    with pytest.raises(_DBusFailure) as e:
        call(service, "SetServiceEnabled", "asusd", False)
    assert e.value.name == ERR_DENIED
    assert systemd.calls == []


def test_only_known_services_can_be_managed(tmp_path):
    from faneditor.daemon.dbus_service import ACTION_CHANGE, ACTION_SERVICES

    service, systemd = make_service_with_systemd(tmp_path, {ACTION_CHANGE, ACTION_SERVICES})
    with pytest.raises(_DBusFailure, match="doesn't manage 'sshd'"):
        call(service, "SetServiceEnabled", "sshd", False)
    assert systemd.calls == []


def test_policy_needs_no_password_at_the_laptop():
    """Settings and stopping/restoring asusd work without a password for the local user."""
    import xml.etree.ElementTree as ET
    from pathlib import Path

    policy = Path(__file__).parent.parent / "data/io.github.zorks00.FanEditor.policy"
    for action in ET.parse(policy).getroot().iter("action"):
        defaults = action.find("defaults")
        assert defaults is not None
        assert defaults.findtext("allow_active") == "yes", action.get("id")
        assert defaults.findtext("allow_any") != "yes", action.get("id")  # never for remote
