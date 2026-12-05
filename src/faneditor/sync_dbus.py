"""Blocking D-Bus calls for code that isn't async (the controller, the Qt GUI).

Each call runs a short-lived asyncio loop with its own connection in a worker thread, so it
never clashes with an event loop already running in the caller's thread.
"""

from __future__ import annotations

import asyncio
import threading
from typing import Any

from dbus_fast import BusType, Message
from dbus_fast.aio import MessageBus


def call(bus_type: BusType, msg: Message, timeout: float = 5.0) -> Message:
    result: dict[str, Any] = {}

    async def run() -> Message:
        bus = await MessageBus(bus_type=bus_type).connect()
        try:
            return await bus.call(msg)
        finally:
            bus.disconnect()

    def worker() -> None:
        try:
            result["value"] = asyncio.run(asyncio.wait_for(run(), timeout))
        except BaseException as e:  # noqa: BLE001 - re-raised in the caller's thread
            result["error"] = e

    t = threading.Thread(target=worker, name="dbus-call", daemon=True)
    t.start()
    t.join(timeout + 1)
    if "error" in result:
        raise result["error"]
    if "value" not in result:
        raise TimeoutError("D-Bus call timed out")
    return result["value"]
