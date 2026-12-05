"""D-Bus interface of faneditord.

Bus name / interface: ``io.github.zorks00.FanEditor`` at ``/io/github/zorks00/FanEditor``.

Structured data (state, config, profiles, sensors) travels as JSON strings: easy to use
from Python, Qt, shell scripts (``busctl``) and, later, other languages.

Every method that changes something asks polkit first (action
``io.github.zorks00.FanEditor.change-settings``); read-only methods are open to everyone.
We use dbus-fast's low-level message handler instead of its ``ServiceInterface`` because we
need to know *who* is calling to ask polkit about them.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from dbus_fast import Message, MessageType, Variant
from dbus_fast.aio import MessageBus

from faneditor.daemon.controller import Controller, ControllerError, issues_to_list

log = logging.getLogger("faneditord")

BUS_NAME = "io.github.zorks00.FanEditor"
OBJECT_PATH = "/io/github/zorks00/FanEditor"
INTERFACE = BUS_NAME
ACTION_CHANGE = "io.github.zorks00.FanEditor.change-settings"
ACTION_SERVICES = "io.github.zorks00.FanEditor.manage-services"

# Other programs Fan Editor may stop (mask) and start again (unmask). Nothing else, ever.
MANAGEABLE_SERVICES = {"asusd": "asusd.service", "nbfc": "nbfc_service.service"}

ERR_FAILED = f"{INTERFACE}.Error.Failed"
ERR_DENIED = f"{INTERFACE}.Error.AccessDenied"
ERR_UNKNOWN_METHOD = "org.freedesktop.DBus.Error.UnknownMethod"
ERR_INVALID_ARGS = "org.freedesktop.DBus.Error.InvalidArgs"

Authorizer = Callable[..., Awaitable[bool]]  # (sender, action=ACTION_CHANGE) -> allowed


def _json(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False)


def _json_object(text: str) -> dict[str, Any]:
    try:
        data = json.loads(text)
    except json.JSONDecodeError as e:
        raise ControllerError(f"not valid JSON: {e}") from e
    if not isinstance(data, dict):
        raise ControllerError("expected a JSON object")
    return data


@dataclass(frozen=True)
class _Method:
    in_sig: str
    out_sig: str
    needs_auth: bool
    run: Callable[..., Any]
    args: tuple[str, ...] = ()  # argument names, for introspection


def _methods() -> dict[str, _Method]:
    def save(c: Controller, profile_json: str) -> str:
        try:
            data = json.loads(profile_json)
        except json.JSONDecodeError as e:
            raise ControllerError(f"profile is not valid JSON: {e}") from e
        if not isinstance(data, dict):
            raise ControllerError("profile must be a JSON object")
        return _json(issues_to_list(c.save_profile(data)))

    def validate(c: Controller, profile_json: str) -> str:
        try:
            data = json.loads(profile_json)
        except json.JSONDecodeError as e:
            return _json([{"severity": "error", "field": "profile", "message": str(e)}])
        if not isinstance(data, dict):
            return _json([{"severity": "error", "field": "profile", "message": "not an object"}])
        return _json(issues_to_list(c.validate_profile_dict(data)))

    from faneditor import __version__

    return {
        "GetVersion": _Method("", "s", False, lambda c: __version__),
        "GetState": _Method("", "s", False, lambda c: _json(c.state())),
        "GetSensors": _Method("", "s", False, lambda c: _json(c.sensors())),
        "GetConfig": _Method("", "s", False, lambda c: _json(c.config_dict())),
        "ValidateProfile": _Method("s", "s", False, validate, ("profile_json",)),
        "ApplyProfile": _Method("s", "", True, lambda c, n: c.apply_profile(n), ("name",)),
        "SaveProfile": _Method("s", "s", True, save, ("profile_json",)),
        "RestoreProfile": _Method("s", "", True, lambda c, n: c.restore_profile(n), ("name",)),
        "DeleteProfile": _Method("s", "", True, lambda c, n: c.delete_profile(n), ("name",)),
        "RenameProfile": _Method(
            "ss", "", True, lambda c, a, b: c.rename_profile(a, b), ("old_name", "new_name")
        ),
        "SetBatteryLimit": _Method(
            "i", "", True, lambda c, p: c.set_battery_limit(int(p)), ("percent",)
        ),
        "SetAutoSwitch": _Method(
            "bss",
            "",
            True,
            lambda c, e, ac, bat: c.set_auto_switch(e, ac, bat),
            ("enabled", "on_ac", "on_battery"),
        ),
        "SetPowerModeLink": _Method(
            "bs",
            "",
            True,
            lambda c, e, links: c.set_power_mode_link(e, _json_object(links)),
            ("enabled", "profiles_json"),
        ),
        "SetKeyboardBrightness": _Method(
            "i", "", True, lambda c, level: c.set_keyboard_brightness(int(level)), ("level",)
        ),
        "SetGpuMode": _Method("s", "", True, lambda c, m: c.set_gpu_mode(m), ("mode",)),
        "ResetToFirmware": _Method("", "", True, lambda c: c.reset_to_firmware()),
    }


METHODS = _methods()
# Methods that talk to systemd, so they run asynchronously: name -> (in, out signature).
ASYNC_METHODS = {"SetServiceEnabled": ("sb", ""), "GetServiceStatus": ("s", "s")}
SIGNALS = {
    "StateChanged": ("s", ("state_json",)),
    "SensorsUpdated": ("s", ("sensors_json",)),
    "Alert": ("ss", ("level", "message")),
}


def introspection_xml() -> str:
    def args(sig: str, names: tuple[str, ...], direction: str | None) -> str:
        out = []
        # Our signatures are all single-character basic types.
        for ch, name in zip(sig, names or tuple(f"arg{i}" for i in range(len(sig))), strict=False):
            d = f' direction="{direction}"' if direction else ""
            out.append(f'      <arg name="{name}" type="{ch}"{d}/>')
        return "\n".join(out)

    parts = []
    for name, m in METHODS.items():
        body = args(m.in_sig, m.args, "in")
        if m.out_sig:
            body += ("\n" if body else "") + args(m.out_sig, ("result",), "out")
        parts.append(f'    <method name="{name}">\n{body}\n    </method>')
    for name, (in_sig, out_sig) in ASYNC_METHODS.items():
        body = args(in_sig, ("name", "enabled")[: len(in_sig)], "in")
        if out_sig:
            body += "\n" + args(out_sig, ("result",), "out")
        parts.append(f'    <method name="{name}">\n{body}\n    </method>')
    for name, (sig, names) in SIGNALS.items():
        parts.append(f'    <signal name="{name}">\n{args(sig, names, None)}\n    </signal>')
    return (
        '<!DOCTYPE node PUBLIC "-//freedesktop//DTD D-BUS Object Introspection 1.0//EN"\n'
        ' "http://www.freedesktop.org/standards/dbus/1.0/introspect.dtd">\n'
        "<node>\n"
        '  <interface name="org.freedesktop.DBus.Introspectable">\n'
        '    <method name="Introspect"><arg name="xml" type="s" direction="out"/></method>\n'
        "  </interface>\n"
        f'  <interface name="{INTERFACE}">\n' + "\n".join(parts) + "\n  </interface>\n</node>\n"
    )


class PolkitAuthorizer:
    """Asks polkit whether the D-Bus caller may change settings."""

    def __init__(self, bus: MessageBus) -> None:
        self.bus = bus

    async def __call__(self, sender: str, action: str = ACTION_CHANGE) -> bool:
        try:
            uid_reply = await self.bus.call(
                Message(
                    destination="org.freedesktop.DBus",
                    path="/org/freedesktop/DBus",
                    interface="org.freedesktop.DBus",
                    member="GetConnectionUnixUser",
                    signature="s",
                    body=[sender],
                )
            )
            if uid_reply.message_type == MessageType.METHOD_RETURN and uid_reply.body[0] == 0:
                return True  # root
            reply = await self.bus.call(
                Message(
                    destination="org.freedesktop.PolicyKit1",
                    path="/org/freedesktop/PolicyKit1/Authority",
                    interface="org.freedesktop.PolicyKit1.Authority",
                    member="CheckAuthorization",
                    signature="(sa{sv})sa{ss}us",
                    body=[
                        ["system-bus-name", {"name": Variant("s", sender)}],
                        action,
                        {},
                        1,  # AllowUserInteraction: polkit may show a password dialog
                        "",
                    ],
                )
            )
        except Exception:
            log.exception("polkit check failed")
            return False
        if reply.message_type != MessageType.METHOD_RETURN:
            log.error("polkit refused the check: %s %s", reply.error_name, reply.body)
            return False
        return bool(reply.body[0][0])


async def allow_all(_sender: str, _action: str = ACTION_CHANGE) -> bool:
    """For development on the session bus only."""
    return True


class Systemd:
    """Stop/start another program's service through systemd's own D-Bus API.

    systemd (PID 1) makes the changes, so this works under our ProtectSystem=strict sandbox.
    Stopping masks the unit, so nothing (udev, D-Bus activation, another app) can start it
    again; starting unmasks it, which restores exactly how it was installed.
    """

    def __init__(self, bus: MessageBus) -> None:
        self.bus = bus

    async def _call(self, member: str, signature: str, body: list) -> list:
        reply = await self.bus.call(
            Message(
                destination="org.freedesktop.systemd1",
                path="/org/freedesktop/systemd1",
                interface="org.freedesktop.systemd1.Manager",
                member=member,
                signature=signature,
                body=body,
            )
        )
        if reply.message_type == MessageType.ERROR:
            text = reply.body[0] if reply.body else reply.error_name
            raise ControllerError(f"systemd refused: {text}")
        return reply.body

    async def unit_file_state(self, unit: str) -> str:
        try:
            return (await self._call("GetUnitFileState", "s", [unit]))[0]
        except ControllerError:
            return "not-found"

    async def stop(self, unit: str) -> None:
        await self._call("MaskUnitFiles", "asbb", [[unit], False, True])
        await self._call("Reload", "", [])
        await self._call("StopUnit", "ss", [unit, "replace"])

    async def start(self, unit: str) -> None:
        await self._call("UnmaskUnitFiles", "asb", [[unit], False])
        await self._call("Reload", "", [])
        await self._call("StartUnit", "ss", [unit, "replace"])


class FanEditorService:
    def __init__(
        self,
        bus: MessageBus,
        controller: Controller,
        authorize: Authorizer,
        systemd: Systemd | None = None,
    ) -> None:
        self.bus = bus
        self.controller = controller
        self.authorize = authorize
        self.systemd = systemd
        self._tasks: set[asyncio.Task] = set()

    # ------------------------------------------------------------------ incoming

    def handle(self, msg: Message) -> Message | bool | None:
        if msg.message_type != MessageType.METHOD_CALL or msg.path != OBJECT_PATH:
            return None
        if msg.interface == "org.freedesktop.DBus.Introspectable" and msg.member == "Introspect":
            return Message.new_method_return(msg, "s", [introspection_xml()])
        if msg.interface not in (INTERFACE, None):
            return None
        task = asyncio.get_running_loop().create_task(self._reply(msg))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return True

    async def _reply(self, msg: Message) -> None:
        try:
            sig, body = await self.call(msg.member or "", list(msg.body), msg.sender, msg.signature)
            reply = Message.new_method_return(msg, sig, body)
        except _DBusFailure as f:
            reply = Message.new_error(msg, f.name, f.text)
        except Exception:
            log.exception("unexpected error in %s", msg.member)
            reply = Message.new_error(msg, ERR_FAILED, "internal error, see the daemon log")
        if not msg.flags & 0x1:  # NO_REPLY_EXPECTED
            await self.bus.send(reply)

    async def call(
        self, member: str, args: list[Any], sender: str | None, signature: str | None = None
    ) -> tuple[str, list[Any]]:
        """Run a method. Separate from the wire format so tests can call it directly."""
        if member in ASYNC_METHODS:
            return await self._call_async(member, args, sender, signature)
        method = METHODS.get(member)
        if method is None:
            raise _DBusFailure(ERR_UNKNOWN_METHOD, f"no method {member}")
        if signature is not None and signature != method.in_sig:
            raise _DBusFailure(
                ERR_INVALID_ARGS, f"{member} expects ({method.in_sig}), got ({signature})"
            )
        if method.needs_auth and not await self.authorize(sender or ""):
            raise _DBusFailure(ERR_DENIED, "you are not allowed to change Fan Editor settings")
        try:
            result = method.run(self.controller, *args)
        except ControllerError as e:
            raise _DBusFailure(ERR_FAILED, str(e)) from e
        if method.needs_auth:
            log.info("%s%s by %s", member, tuple(args), sender)
        return method.out_sig, ([result] if method.out_sig else [])

    async def _call_async(
        self, member: str, args: list[Any], sender: str | None, signature: str | None
    ) -> tuple[str, list[Any]]:
        in_sig, out_sig = ASYNC_METHODS[member]
        if signature is not None and signature != in_sig:
            raise _DBusFailure(ERR_INVALID_ARGS, f"{member} expects ({in_sig}), got ({signature})")
        name = args[0]
        unit = MANAGEABLE_SERVICES.get(name)
        if unit is None:
            raise _DBusFailure(ERR_FAILED, f"Fan Editor doesn't manage '{name}'")
        if self.systemd is None:
            raise _DBusFailure(ERR_FAILED, "managing other services isn't available here")

        if member == "GetServiceStatus":
            state = await self.systemd.unit_file_state(unit)
            running = any(s["service"] == name for s in self.controller.services)
            return out_sig, [_json({"unit": unit, "state": state, "running": running})]

        enabled = bool(args[1])
        if not await self.authorize(sender or "", ACTION_SERVICES):
            raise _DBusFailure(ERR_DENIED, "you are not allowed to stop or start other services")
        try:
            if enabled:
                await self.systemd.start(unit)
            else:
                await self.systemd.stop(unit)
        except ControllerError as e:
            raise _DBusFailure(ERR_FAILED, str(e)) from e
        log.info("%s %s by %s", "started" if enabled else "stopped", unit, sender)

        # Wait (briefly) for the process list to reflect it, then refresh the warnings.
        for _ in range(30):
            self.controller._check_services(force=True)
            still = any(s["service"] == name for s in self.controller.services)
            if still == enabled:
                break
            await asyncio.sleep(0.1)
        if not enabled and self.controller.config.active_profile:
            # Put back anything the stopped program changed on its way out.
            with contextlib.suppress(ControllerError):
                self.controller.apply_profile(
                    self.controller.config.active_profile, reason=f"{name} stopped"
                )
        self.controller._state_changed()
        return out_sig, []

    # ------------------------------------------------------------------ outgoing

    def _signal(self, name: str, body: list[Any]) -> None:
        sig = SIGNALS[name][0]
        fut = self.bus.send(Message.new_signal(OBJECT_PATH, INTERFACE, name, sig, body))
        if isinstance(fut, asyncio.Future):
            fut.add_done_callback(lambda f: f.exception())  # don't warn on disconnect

    def on_controller_event(self, kind: str, data: dict[str, Any]) -> None:
        if kind == "state":
            self._signal("StateChanged", [_json(data)])
        elif kind == "alert":
            self._signal("Alert", [data["level"], data["message"]])

    def publish_sensors(self) -> None:
        self._signal("SensorsUpdated", [_json(self.controller.sensors())])


class _DBusFailure(Exception):
    def __init__(self, name: str, text: str) -> None:
        super().__init__(text)
        self.name = name
        self.text = text
