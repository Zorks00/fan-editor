"""``faneditord``: the Fan Editor background service.

Production: started by systemd as root on the system bus, with polkit checks.

Development without root or ASUS hardware::

    faneditord --mock --session

runs the fake laptop on your user's session bus, so the CLI/GUI can be tried safely
(use ``fanedit --session ...`` to talk to it).
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import logging
import os
import signal
import sys
from pathlib import Path

from dbus_fast import BusType, Message, MessageType, NameFlag, RequestNameReply
from dbus_fast.aio import MessageBus

from faneditor import __version__
from faneditor.backends.mock import MockBackend
from faneditor.core.config import SYSTEM_CONFIG_PATH
from faneditor.daemon.controller import Controller
from faneditor.daemon.dbus_service import (
    BUS_NAME,
    FanEditorService,
    PolkitAuthorizer,
    Systemd,
    allow_all,
)

log = logging.getLogger("faneditord")
RESUME_SETTLE_S = 2.0  # firmware needs a moment after waking up
POWER_MODE_POLL_S = 0.4


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    p = argparse.ArgumentParser(prog="faneditord", description="Fan Editor background service")
    p.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    p.add_argument("--mock", action="store_true", help="use the simulated laptop")
    p.add_argument("--session", action="store_true", help="use the session bus (development)")
    p.add_argument("--config", type=Path, help=f"config file (default {SYSTEM_CONFIG_PATH})")
    p.add_argument("--interval", type=float, default=2.0, help="seconds between checks")
    p.add_argument("-v", "--verbose", action="store_true")
    args = p.parse_args(argv)
    if args.mock and args.config is None:
        args.config = Path(os.environ.get("XDG_RUNTIME_DIR", "/tmp")) / "faneditor-mock.toml"
    if args.config is None:
        args.config = SYSTEM_CONFIG_PATH
    return args


async def watch_sleep(bus: MessageBus, controller: Controller) -> None:
    """Re-apply settings when logind reports we woke up."""
    rule = "type='signal',interface='org.freedesktop.login1.Manager',member='PrepareForSleep'"
    await bus.call(
        Message(
            destination="org.freedesktop.DBus",
            path="/org/freedesktop/DBus",
            interface="org.freedesktop.DBus",
            member="AddMatch",
            signature="s",
            body=[rule],
        )
    )
    loop = asyncio.get_running_loop()

    def handler(msg: Message) -> None:
        if (
            msg.message_type == MessageType.SIGNAL
            and msg.member == "PrepareForSleep"
            and msg.body == [False]
        ):
            loop.call_later(RESUME_SETTLE_S, controller.on_resume)

    bus.add_message_handler(handler)


async def run(args: argparse.Namespace) -> int:
    if args.mock:
        backend = MockBackend()
    else:
        if os.geteuid() != 0:
            log.error("faneditord must run as root (or use --mock --session for development)")
            return 1
        from faneditor.backends.linux_asus import LinuxAsusBackend

        backend = LinuxAsusBackend()

    setter = None
    detector = None
    if not args.mock:
        from faneditor.backends.ppd import PowerProfilesClient
        from faneditor.conflicts import detect

        detector = detect
        ppd = PowerProfilesClient()
        if ppd.available():
            log.info("power modes will be changed through power-profiles-daemon")
            setter = ppd.set_platform_profile
    controller = Controller(
        backend, args.config, platform_profile_setter=setter, conflict_detector=detector
    )
    bus = await MessageBus(bus_type=BusType.SESSION if args.session else BusType.SYSTEM).connect()
    service = FanEditorService(
        bus,
        controller,
        allow_all if args.session else PolkitAuthorizer(bus),
        systemd=None if args.session else Systemd(bus),
    )
    bus.add_message_handler(service.handle)

    reply = await bus.request_name(BUS_NAME, NameFlag.DO_NOT_QUEUE)
    if reply not in (RequestNameReply.PRIMARY_OWNER, RequestNameReply.ALREADY_OWNER):
        log.error("another faneditord is already running (%s)", reply)
        return 1
    if not args.session:
        await watch_sleep(bus, controller)

    controller.listeners.append(service.on_controller_event)
    log.info(
        "faneditord %s started (backend=%s, config=%s, bus=%s)",
        __version__,
        backend.name,
        args.config,
        "session" if args.session else "system",
    )
    controller.start()

    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop.set)

    async def watch_power_mode() -> None:
        # Fn+F5 should feel instant, so check the power mode more often than everything else.
        while not stop.is_set():
            try:
                controller.check_power_mode()
            except Exception:
                log.exception("power mode check failed")
            await asyncio.sleep(POWER_MODE_POLL_S)

    mode_task = asyncio.create_task(watch_power_mode())

    while not stop.is_set():
        if isinstance(backend, MockBackend):
            backend.tick(args.interval)
        try:
            controller.tick()
            service.publish_sensors()
        except Exception:
            log.exception("periodic check failed")
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(stop.wait(), timeout=args.interval)

    mode_task.cancel()
    log.info("faneditord stopping; fan curves stay active in the firmware")
    bus.disconnect()
    return 0


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(levelname)s %(message)s" if os.environ.get("INVOCATION_ID") else
        "%(asctime)s %(levelname)s %(message)s",
    )  # fmt: skip
    return asyncio.run(run(args))


if __name__ == "__main__":
    sys.exit(main())
