"""Talk to faneditord over D-Bus. Used by the CLI (and later the GUI).

Each call opens a short-lived connection, which is simple and fine for a CLI. The GUI will
keep one connection open and listen to signals.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

from dbus_fast import BusType, Message, MessageFlag, MessageType
from dbus_fast.aio import MessageBus

from faneditor.daemon.dbus_service import BUS_NAME, INTERFACE, METHODS, OBJECT_PATH

NOT_RUNNING_ERRORS = (
    "org.freedesktop.DBus.Error.ServiceUnknown",
    "org.freedesktop.DBus.Error.NameHasNoOwner",
)


class DaemonError(Exception):
    def __init__(self, message: str, name: str = "") -> None:
        super().__init__(message)
        self.name = name


class DaemonNotRunning(DaemonError):
    pass


class DaemonClient:
    def __init__(self, session: bool = False) -> None:
        self.bus_type = BusType.SESSION if session else BusType.SYSTEM

    async def _call(self, member: str, args: list[Any]) -> Any:
        from faneditor.daemon.dbus_service import ASYNC_METHODS

        in_sig = METHODS[member].in_sig if member in METHODS else ASYNC_METHODS[member][0]
        try:
            bus = await MessageBus(bus_type=self.bus_type).connect()
        except OSError as e:
            raise DaemonNotRunning(f"can't connect to D-Bus: {e}") from e
        try:
            reply = await bus.call(
                Message(
                    destination=BUS_NAME,
                    path=OBJECT_PATH,
                    interface=INTERFACE,
                    member=member,
                    signature=in_sig,
                    body=args,
                    flags=MessageFlag.ALLOW_INTERACTIVE_AUTHORIZATION,
                )
            )
        finally:
            bus.disconnect()
        if reply.message_type == MessageType.ERROR:
            name = reply.error_name or ""
            text = str(reply.body[0]) if reply.body else name
            if reply.error_name in NOT_RUNNING_ERRORS:
                raise DaemonNotRunning(
                    "the Fan Editor service is not running "
                    "(start it with: sudo systemctl start faneditord)",
                    name,
                )
            raise DaemonError(text, name)
        return reply.body[0] if reply.body else None

    def call(self, member: str, *args: Any) -> Any:
        return asyncio.run(self._call(member, list(args)))

    # ---- convenience wrappers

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

    def validate_profile(self, profile: dict[str, Any]) -> list[dict[str, str]]:
        return json.loads(self.call("ValidateProfile", json.dumps(profile)))

    def restore_profile(self, name: str) -> None:
        self.call("RestoreProfile", name)

    def delete_profile(self, name: str) -> None:
        self.call("DeleteProfile", name)

    def rename_profile(self, old: str, new: str) -> None:
        self.call("RenameProfile", old, new)

    def set_battery_limit(self, percent: int) -> None:
        self.call("SetBatteryLimit", percent)

    def set_auto_switch(self, enabled: bool, on_ac: str = "", on_battery: str = "") -> None:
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
