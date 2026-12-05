"""Built-in screen refresh rate: read the choices and switch, in the user's desktop session.

The refresh rate belongs to the desktop (not the root service), so this runs in the app or
``fanedit``. Supported: GNOME (Mutter's DisplayConfig D-Bus API), KDE (``kscreen-doctor``)
and X11 (``xrandr``). Only the laptop's own panel is changed; external monitors are kept.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

BUILT_IN = ("eDP", "LVDS", "DSI")  # connector names of laptop panels
MIN_BATTERY_HZ = 60.0


class DisplayError(Exception):
    """Reading or changing the refresh rate failed. The message is safe to show."""


@dataclass(frozen=True)
class Panel:
    connector: str
    width: int
    height: int
    current: float  # Hz
    rates: tuple[float, ...]  # Hz at the current resolution, highest first


def is_built_in(connector: str) -> bool:
    return connector.startswith(BUILT_IN)


def pick(panel: Panel, want: str | float) -> float:
    """'max', 'battery' (lowest rate that is still at least 60 Hz) or a number in Hz."""
    rates = panel.rates
    if not rates:
        raise DisplayError("the screen reports no refresh rates")
    if want == "max":
        return rates[0]
    if want == "battery":
        smooth = [r for r in rates if r >= MIN_BATTERY_HZ - 0.5]
        return min(smooth) if smooth else rates[0]
    target = float(want)
    return min(rates, key=lambda r: abs(r - target))


def same(a: float, b: float) -> bool:
    return abs(a - b) < 0.5


# --------------------------------------------------------------------------- GNOME


class Gnome:
    name = "GNOME"
    DEST = "org.gnome.Mutter.DisplayConfig"
    PATH = "/org/gnome/Mutter/DisplayConfig"
    METHOD_TEMPORARY = 1  # like GNOME's own power saving: not written to monitors.xml

    def __init__(self, call: Callable[[str, str, list], list] | None = None) -> None:
        self._call = call or _session_call

    def _state(self) -> list:
        return self._call("GetCurrentState", "", [])

    def panel(self) -> Panel:
        _, monitors, _, _ = self._state()
        for (connector, *_), modes, _props in monitors:
            if not is_built_in(connector):
                continue
            current = next((m for m in modes if _v(m[6].get("is-current"))), None)
            if current is None:
                raise DisplayError("the built-in screen is off")
            w, h = current[1], current[2]
            rates = sorted({round(m[3], 3) for m in modes if (m[1], m[2]) == (w, h)},
                           reverse=True)  # fmt: skip
            return Panel(connector, w, h, round(current[3], 3), tuple(rates))
        raise DisplayError("no built-in screen found")

    def set_rate(self, hz: float) -> None:
        serial, monitors, logical, props = self._state()
        chosen: dict[str, str] = {}
        for (connector, *_), modes, _p in monitors:
            current = next((m for m in modes if _v(m[6].get("is-current"))), None)
            if current is None:
                continue
            mode_id = current[0]
            if is_built_in(connector):
                same_size = [m for m in modes if (m[1], m[2]) == (current[1], current[2])]
                mode_id = min(same_size, key=lambda m: abs(m[3] - hz))[0]
            chosen[connector] = mode_id
        config = []
        for x, y, scale, transform, primary, monitors_in, _p in logical:
            assigned = [(spec[0], chosen[spec[0]], {}) for spec in monitors_in
                        if spec[0] in chosen]  # fmt: skip
            if assigned:
                config.append([x, y, scale, transform, primary, assigned])
        properties: dict[str, Any] = {}
        if _v(props.get("supports-changing-layout-mode")) and "layout-mode" in props:
            from dbus_fast import Variant

            properties["layout-mode"] = Variant("u", _v(props["layout-mode"]))
        self._call(
            "ApplyMonitorsConfig",
            "uua(iiduba(ssa{sv}))a{sv}",
            [serial, self.METHOD_TEMPORARY, config, properties],
        )


def _v(value: Any) -> Any:
    """Unwrap a dbus-fast Variant."""
    return getattr(value, "value", value)


def _session_call(member: str, signature: str, body: list) -> list:
    from dbus_fast import BusType, Message, MessageType

    from faneditor import sync_dbus

    reply = sync_dbus.call(
        BusType.SESSION,
        Message(destination=Gnome.DEST, path=Gnome.PATH, interface=Gnome.DEST,
                member=member, signature=signature, body=body),
    )  # fmt: skip
    if reply.message_type == MessageType.ERROR:
        text = reply.body[0] if reply.body else reply.error_name
        raise DisplayError(f"GNOME refused: {text}")
    return reply.body


# --------------------------------------------------------------------------- KDE and X11

Runner = Callable[[list[str]], str]


def _run(cmd: list[str]) -> str:
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=10, check=False)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise DisplayError(f"couldn't run {cmd[0]}: {e}") from e
    if r.returncode != 0:
        raise DisplayError(f"{cmd[0]} failed: {(r.stderr or r.stdout).strip()[:200]}")
    return r.stdout


class Kde:
    name = "KDE"

    def __init__(self, run: Runner = _run) -> None:
        self.run = run

    def _output(self) -> dict:
        data = json.loads(self.run(["kscreen-doctor", "-j"]))
        for out in data.get("outputs", []):
            if is_built_in(out.get("name", "")) and out.get("enabled", True):
                return out
        raise DisplayError("no built-in screen found")

    def panel(self) -> Panel:
        out = self._output()
        modes = {str(m["id"]): m for m in out.get("modes", [])}
        cur = modes.get(str(out.get("currentModeId")))
        if cur is None:
            raise DisplayError("the built-in screen is off")
        w, h = cur["size"]["width"], cur["size"]["height"]
        same_size = [
            m for m in modes.values() if (m["size"]["width"], m["size"]["height"]) == (w, h)
        ]
        rates = sorted({round(m["refreshRate"], 3) for m in same_size}, reverse=True)
        return Panel(out["name"], w, h, round(cur["refreshRate"], 3), tuple(rates))

    def set_rate(self, hz: float) -> None:
        out = self._output()
        modes = out.get("modes", [])
        cur = next(m for m in modes if str(m["id"]) == str(out.get("currentModeId")))
        size = (cur["size"]["width"], cur["size"]["height"])
        best = min((m for m in modes if (m["size"]["width"], m["size"]["height"]) == size),
                   key=lambda m: abs(m["refreshRate"] - hz))  # fmt: skip
        self.run(["kscreen-doctor", f"output.{out['name']}.mode.{best['id']}"])


class Xrandr:
    name = "X11"
    OUTPUT = re.compile(r"^(\S+) connected")
    MODE = re.compile(r"^\s+(\d+)x(\d+)\S*\s+(.*)$")

    def __init__(self, run: Runner = _run) -> None:
        self.run = run

    def panel(self) -> Panel:
        name = None
        for line in self.run(["xrandr", "--query"]).splitlines():
            m = self.OUTPUT.match(line)
            if m:
                name = m.group(1) if is_built_in(m.group(1)) else None
                continue
            m = self.MODE.match(line)
            if name and m and "*" in m.group(3):
                rates = [float(r.rstrip("*+")) for r in m.group(3).split() if r.rstrip("*+")]
                current = next(float(r.rstrip("*+")) for r in m.group(3).split() if "*" in r)
                return Panel(name, int(m.group(1)), int(m.group(2)), current,
                             tuple(sorted(set(rates), reverse=True)))  # fmt: skip
        raise DisplayError("no built-in screen found")

    def set_rate(self, hz: float) -> None:
        p = self.panel()
        rate = pick(p, hz)
        self.run(["xrandr", "--output", p.connector, "--mode", f"{p.width}x{p.height}",
                  "--rate", f"{rate:.2f}"])  # fmt: skip


def detect(env: dict[str, str] | None = None, which=shutil.which):
    """The right way to change the refresh rate in this session, or None."""
    env = dict(os.environ if env is None else env)
    desktop = env.get("XDG_CURRENT_DESKTOP", "").upper()
    if "GNOME" in desktop or "UNITY" in desktop or "BUDGIE" in desktop:
        return Gnome()
    if "KDE" in desktop and which("kscreen-doctor"):
        return Kde()
    if env.get("DISPLAY") and not env.get("WAYLAND_DISPLAY") and which("xrandr"):
        return Xrandr()
    return None


def apply_for_power(on_ac: bool, display=None) -> float | None:
    """Highest rate on the charger, 60 Hz on battery. Returns the new rate, or None if unchanged."""
    display = display or detect()
    if display is None:
        raise DisplayError("changing the refresh rate isn't supported on this desktop")
    panel = display.panel()
    target = pick(panel, "max" if on_ac else "battery")
    if same(target, panel.current):
        return None
    display.set_rate(target)
    return target
