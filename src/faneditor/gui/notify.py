"""Desktop notifications via org.freedesktop.Notifications (works on GNOME without a tray)."""

from __future__ import annotations

import logging

from dbus_fast import BusType, Message, MessageType, Variant

from faneditor import sync_dbus

log = logging.getLogger(__name__)
ICON = "io.github.zorks00.FanEditor"


class Notifier:
    def __init__(self) -> None:
        self._last_id = 0  # replace our previous popup instead of stacking them

    def notify(self, body: str, urgent: bool = False, replace: bool = True) -> None:
        msg = Message(
            destination="org.freedesktop.Notifications",
            path="/org/freedesktop/Notifications",
            interface="org.freedesktop.Notifications",
            member="Notify",
            signature="susssasa{sv}i",
            body=[
                "Fan Editor",
                self._last_id if replace else 0,
                ICON,
                "Fan Editor",
                body,
                [],
                {"urgency": Variant("y", 2 if urgent else 1)},
                -1 if urgent else 3000,
            ],
        )
        try:
            reply = sync_dbus.call(BusType.SESSION, msg, timeout=2.0)
        except Exception as e:
            log.debug("notification failed: %s", e)
            return
        if reply.message_type == MessageType.METHOD_RETURN:
            self._last_id = reply.body[0]
