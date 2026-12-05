"""Detect other programs that change the same settings, and explain what that means.

Each finding has a level ("info", "warning", "error") and a plain-language message the GUI
and CLI show as-is.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from faneditor.probe import read_text


def running_processes(root: Path) -> set[str]:
    names: set[str] = set()
    proc = root / "proc"
    if proc.is_dir():
        for entry in proc.iterdir():
            if entry.name.isdigit():
                comm = read_text(entry / "comm")
                if comm:
                    names.add(comm)
    return names


def _asusd_flags(root: Path) -> dict[str, bool]:
    text = read_text(root / "etc/asusd/asusd.ron") or ""

    def flag(name: str) -> bool:
        return re.search(rf"\b{name}\s*:\s*true\b", text) is not None

    return {
        "profile_on_charger": flag("change_platform_profile_on_ac")
        or flag("change_platform_profile_on_battery"),
    }


def detect(root: Path = Path("/")) -> list[dict[str, Any]]:
    procs = running_processes(root)
    found: list[dict[str, Any]] = []

    def add(service: str, level: str, message: str) -> None:
        manageable = service in ("asusd", "nbfc")
        found.append(
            {"service": service, "level": level, "message": message, "manageable": manageable}
        )

    if "asusd" in procs:
        msg = (
            "asusd (asusctl) is running. Fan Editor keeps your fan curves and battery limit "
            "in place, but asusd may change them back now and then."
        )
        if _asusd_flags(root)["profile_on_charger"]:
            msg += (
                " asusd is also set to change the power mode when the charger is plugged in "
                "or unplugged, which can clash with Fan Editor's automatic switching."
            )
        msg += " Stop asusd to let Fan Editor handle everything."
        add("asusd", "warning", msg)
    if procs & {"nbfc_service", "nbfc"}:
        add(
            "nbfc",
            "error",
            "NoteBook FanControl is running and drives the fans directly. It will override "
            "Fan Editor's curves. Stop it to use Fan Editor.",
        )
    if (root / "run/tlp").is_dir():  # TLP runs on events, not as a process
        add(
            "tlp",
            "warning",
            "TLP is installed and may set its own battery charge limit and power mode.",
        )
    if "auto-cpufreq" in procs:
        add(
            "auto-cpufreq",
            "warning",
            "auto-cpufreq changes the power mode by itself, which can undo Fan Editor's.",
        )
    return found
