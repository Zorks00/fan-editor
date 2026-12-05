"""Change the power mode through power-profiles-daemon (or tuned-ppd) when it's running.

Writing /sys/firmware/acpi/platform_profile directly works, but the desktop's power menu
(GNOME/KDE) then shows a stale mode. Going through PPD keeps everything in sync.

The controller is synchronous, so calls go through ``faneditor.sync_dbus``.
"""

from __future__ import annotations

import logging

from dbus_fast import BusType, Message, MessageType, Variant

from faneditor import sync_dbus

log = logging.getLogger("faneditord")

PPD_NAME = "org.freedesktop.UPower.PowerProfiles"
PPD_PATH = "/org/freedesktop/UPower/PowerProfiles"

# kernel platform_profile -> PPD profile
TO_PPD = {
    "low-power": "power-saver",
    "quiet": "power-saver",
    "balanced": "balanced",
    "performance": "performance",
}


class PowerProfilesClient:
    def __init__(self, bus_type: BusType = BusType.SYSTEM) -> None:
        self.bus_type = bus_type

    def _call(self, member: str, signature: str, body: list) -> Message:
        return sync_dbus.call(
            self.bus_type,
            Message(
                destination=PPD_NAME,
                path=PPD_PATH,
                interface="org.freedesktop.DBus.Properties",
                member=member,
                signature=signature,
                body=body,
            ),
        )

    def available(self) -> bool:
        try:
            reply = self._call("Get", "ss", [PPD_NAME, "ActiveProfile"])
        except Exception:
            return False
        return reply.message_type == MessageType.METHOD_RETURN

    def set_platform_profile(self, profile: str) -> bool:
        """Ask PPD to switch. Returns False if this mode has no PPD equivalent or PPD failed."""
        target = TO_PPD.get(profile)
        if target is None:
            return False
        try:
            reply = self._call("Set", "ssv", [PPD_NAME, "ActiveProfile", Variant("s", target)])
        except Exception as e:
            log.warning("power-profiles service didn't respond: %s", e)
            return False
        if reply.message_type != MessageType.METHOD_RETURN:
            log.warning("power-profiles service refused %s: %s", target, reply.body)
            return False
        return True
