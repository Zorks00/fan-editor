"""Terminal colours for fanedit.

Colour is on only when writing to a terminal, and never when ``NO_COLOR`` is set
(https://no-color.org) or ``--no-color`` is passed. ``FORCE_COLOR`` turns it on for pipes.
Temperatures use the app's cool -> hot meaning: cyan, then yellow, then red.
"""

from __future__ import annotations

import os
import sys
import textwrap

_enabled: bool | None = None

CODES = {
    "bold": "1",
    "dim": "2",
    "red": "31",
    "green": "32",
    "yellow": "33",
    "blue": "34",
    "cyan": "36",
}


def setup(no_color: bool = False, stream=None) -> None:
    global _enabled
    stream = stream or sys.stdout
    if no_color or "NO_COLOR" in os.environ:
        _enabled = False
    elif os.environ.get("FORCE_COLOR"):
        _enabled = True
    else:
        _enabled = hasattr(stream, "isatty") and stream.isatty()


def enabled() -> bool:
    if _enabled is None:
        setup()
    return bool(_enabled)


def paint(text: str, *styles: str) -> str:
    if not enabled() or not styles:
        return text
    codes = ";".join(CODES[s] for s in styles)
    return f"\033[{codes}m{text}\033[0m"


def bold(text: str) -> str:
    return paint(text, "bold")


def dim(text: str) -> str:
    return paint(text, "dim")


def temp(value: float | None, empty: str = "—") -> str:
    if value is None:
        return dim(empty)
    color = "cyan" if value < 55 else "yellow" if value < 75 else "red"
    return paint(f"{value:.0f} °C", color, "bold")


def ok(text: str) -> str:
    return paint(text, "green")


def warn(text: str) -> str:
    return paint(text, "yellow")


def error(text: str) -> str:
    return paint(text, "red", "bold")


def wrap(text: str, indent: str = "  ", width: int | None = None) -> str:
    """Wrap a long note to the terminal width."""
    if width is None:
        try:
            width = min(os.get_terminal_size().columns, 100)
        except OSError:
            width = 80
    return textwrap.fill(text, width=width, initial_indent=indent, subsequent_indent=indent)
