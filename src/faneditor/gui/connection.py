"""How the GUI talks to the service.

``DBusConnection`` talks to faneditord via Qt's own D-Bus support, so calls and signals run
on the Qt event loop. ``DemoConnection`` runs the controller and the simulated laptop inside
the GUI process (``fan-editor --demo``): handy for development, screenshots and tests, and it
never touches real hardware.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from PySide6.QtCore import SLOT, QObject, QTimer, Signal, Slot
from PySide6.QtDBus import QDBusConnection, QDBusMessage

from faneditor.daemon.dbus_service import BUS_NAME, INTERFACE, OBJECT_PATH


class ServiceError(Exception):
    """A call to the service failed. The message is safe to show to users."""


class Connection(QObject):
    stateChanged = Signal(dict)
    sensorsUpdated = Signal(dict)
    alert = Signal(str, str)  # level, message
    connectedChanged = Signal(bool)

    # ---- implemented by subclasses
    def call(self, member: str, *args: Any) -> Any:
        raise NotImplementedError

    def call_async(self, member: str, *args: Any, done=None) -> None:
        """Like ``call`` but never blocks the window (for slow calls such as a password
        prompt). ``done(result, error_text)`` runs on the GUI thread when it finishes."""

        def run() -> None:
            try:
                result, error = self.call(member, *args), ""
            except ServiceError as e:
                result, error = None, str(e)
            if done is not None:
                done(result, error)

        QTimer.singleShot(0, run)

    # ---- typed helpers shared by both
    def state(self) -> dict[str, Any]:
        return json.loads(self.call("GetState"))

    def sensors(self) -> dict[str, Any]:
        return json.loads(self.call("GetSensors"))

    def config(self) -> dict[str, Any]:
        return json.loads(self.call("GetConfig"))

    def apply_profile(self, name: str) -> None:
        self.call("ApplyProfile", name)

    def save_profile(self, profile: dict[str, Any]) -> list[dict[str, str]]:
        return json.loads(self.call("SaveProfile", json.dumps(profile)))

    def restore_profile(self, name: str) -> None:
        self.call("RestoreProfile", name)

    def delete_profile(self, name: str) -> None:
        self.call("DeleteProfile", name)

    def rename_profile(self, old: str, new: str) -> None:
        self.call("RenameProfile", old, new)

    def set_battery_limit(self, percent: int) -> None:
        self.call("SetBatteryLimit", percent)

    def set_auto_switch(self, enabled: bool, on_ac: str, on_battery: str) -> None:
        self.call("SetAutoSwitch", enabled, on_ac, on_battery)

    def set_power_mode_link(self, enabled: bool, profiles: dict[str, str]) -> None:
        self.call("SetPowerModeLink", enabled, json.dumps(profiles))

    def set_service_enabled(self, name: str, enabled: bool) -> None:
        self.call("SetServiceEnabled", name, enabled)

    def service_status(self, name: str) -> dict[str, Any]:
        return json.loads(self.call("GetServiceStatus", name))

    def set_keyboard_brightness(self, level: int) -> None:
        self.call("SetKeyboardBrightness", level)

    def set_gpu_mode(self, mode: str) -> None:
        self.call("SetGpuMode", mode)

    def reset_to_firmware(self) -> None:
        self.call("ResetToFirmware")


class DBusConnection(Connection):
    def __init__(self, session: bool = False, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.bus = QDBusConnection.sessionBus() if session else QDBusConnection.systemBus()
        for name, slot in (
            ("StateChanged", "_on_state(QString)"),
            ("SensorsUpdated", "_on_sensors(QString)"),
            ("Alert", "_on_alert(QString,QString)"),
        ):
            self.bus.connect(BUS_NAME, OBJECT_PATH, INTERFACE, name, self, SLOT(slot))  # pyright: ignore[reportArgumentType] (stub says bytes; str works)

    def call(self, member: str, *args: Any) -> Any:
        msg = QDBusMessage.createMethodCall(BUS_NAME, OBJECT_PATH, INTERFACE, member)
        msg.setArguments(list(args))
        msg.setInteractiveAuthorizationAllowed(True)
        reply = self.bus.call(msg, timeout=120_000)  # polkit may show a password dialog
        if reply.type() == QDBusMessage.MessageType.ErrorMessage:
            name = reply.errorName()
            if name in (
                "org.freedesktop.DBus.Error.ServiceUnknown",
                "org.freedesktop.DBus.Error.NameHasNoOwner",
            ):
                self.connectedChanged.emit(False)
                raise ServiceError(
                    "The Fan Editor service is not running. "
                    "Start it with: sudo systemctl start faneditord"
                )
            raise ServiceError(reply.errorMessage() or name)
        self.connectedChanged.emit(True)
        values = reply.arguments()
        return values[0] if values else None

    def call_async(self, member: str, *args: Any, done=None) -> None:
        from PySide6.QtDBus import QDBusPendingCallWatcher

        msg = QDBusMessage.createMethodCall(BUS_NAME, OBJECT_PATH, INTERFACE, member)
        msg.setArguments(list(args))
        msg.setInteractiveAuthorizationAllowed(True)
        pending = self.bus.asyncCall(msg, 300_000)  # the user may take a while to type
        watcher = QDBusPendingCallWatcher(pending, self)
        self._watchers = getattr(self, "_watchers", set())
        self._watchers.add(watcher)

        def finished(w) -> None:
            self._watchers.discard(w)
            reply = w.reply()
            if reply.type() == QDBusMessage.MessageType.ErrorMessage:
                result, error = None, reply.errorMessage() or reply.errorName()
            else:
                values = reply.arguments()
                result, error = (values[0] if values else None), ""
            w.deleteLater()
            if done is not None:
                done(result, error)

        watcher.finished.connect(finished)

    @Slot(str)
    def _on_state(self, payload: str) -> None:
        self.stateChanged.emit(json.loads(payload))

    @Slot(str)
    def _on_sensors(self, payload: str) -> None:
        self.sensorsUpdated.emit(json.loads(payload))

    @Slot(str, str)
    def _on_alert(self, level: str, message: str) -> None:
        self.alert.emit(level, message)


class DemoConnection(Connection):
    """Runs the real controller on the simulated laptop, in-process."""

    def __init__(self, config_path: Path | None = None, parent: QObject | None = None) -> None:
        super().__init__(parent)
        from faneditor.backends.mock import MockBackend
        from faneditor.daemon.controller import Controller
        from faneditor.daemon.dbus_service import FanEditorService

        self.backend = MockBackend()
        self.backend.set_load(0.35, 0.2)
        self.systemd = _DemoSystemd()
        self.controller = Controller(
            self.backend, config_path, conflict_detector=_demo_detector(self.systemd)
        )
        self.controller.listeners.append(self._on_event)
        self._service = FanEditorService(
            None,  # type: ignore[arg-type]
            self.controller,
            _allow,
            systemd=self.systemd,  # type: ignore[arg-type]
        )
        self.controller.start()
        self.controller.tick()

        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick)
        self.timer.start(1000)

    def _on_event(self, kind: str, data: dict[str, Any]) -> None:
        # Queue the signal: it may fire in the middle of a call, and handlers make calls.
        data = json.loads(json.dumps(data))
        if kind == "state":
            QTimer.singleShot(0, lambda: self.stateChanged.emit(data))
        elif kind == "alert":
            QTimer.singleShot(0, lambda: self.alert.emit(data["level"], data["message"]))

    def _tick(self) -> None:
        self.backend.tick(1.0)
        self.controller.tick()
        self.sensorsUpdated.emit(self.sensors())

    def call(self, member: str, *args: Any) -> Any:
        from faneditor.daemon.dbus_service import _DBusFailure

        try:
            _, body = _run_sync(self._service.call(member, list(args), "demo"))
        except _DBusFailure as e:
            raise ServiceError(e.text) from e
        return body[0] if body else None


def _run_sync(coro):
    """Run a coroutine that never actually waits (true in demo mode) without an event loop."""
    try:
        coro.send(None)
    except StopIteration as done:
        return done.value
    coro.close()
    raise RuntimeError("demo call tried to wait")


async def _allow(_sender: str, _action: str = "") -> bool:
    return True


class _DemoSystemd:
    """Pretend systemd for demo mode: a fake asusd that can be stopped and started."""

    def __init__(self) -> None:
        self.masked: set[str] = set()

    async def unit_file_state(self, unit: str) -> str:
        return "masked" if unit in self.masked else "static"

    async def stop(self, unit: str) -> None:
        self.masked.add(unit)

    async def start(self, unit: str) -> None:
        self.masked.discard(unit)


def _demo_detector(systemd: _DemoSystemd):
    def detect() -> list[dict[str, Any]]:
        if "asusd.service" in systemd.masked:
            return []
        return [
            {
                "service": "asusd",
                "level": "warning",
                "manageable": True,
                "message": "asusd (asusctl) is running. Fan Editor keeps your fan curves and "
                "battery limit in place, but asusd may change them back now and then. "
                "Stop asusd to let Fan Editor handle everything. (Demo: nothing real is stopped.)",
            }
        ]

    return detect
