"""Read-only hardware probe.

Collects everything Fan Editor can control or monitor on this laptop and returns it as a
plain dict (JSON-serialisable). It NEVER writes to the hardware.

All paths are resolved relative to ``root`` so tests can point it at a fake sysfs tree.
"""

from __future__ import annotations

import os
import platform
import shutil
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

from faneditor import __version__

FAN_CURVE_POINTS = 8
CPU_TEMP_DRIVERS = ("k10temp", "coretemp", "zenpower")
CONFLICTING_PROCESSES = ("asusd", "tuned", "power-profiles-daemon", "nbfc_service", "nbfc")
NVIDIA_QUERY = (
    "name,temperature.gpu,power.draw,power.limit,power.min_limit,"
    "power.max_limit,power.default_limit"
)

# Firmware attributes we care about. Newer kernels expose them under
# /sys/class/firmware-attributes/asus-armoury, older ones under asus-nb-wmi.
POWER_ATTRIBUTES = (
    "ppt_pl1_spl",
    "ppt_pl2_sppt",
    "ppt_pl3_fppt",
    "ppt_apu_sppt",
    "ppt_platform_sppt",
    "nv_dynamic_boost",
    "nv_temp_target",
)

Runner = Callable[[list[str]], str | None]


def read_text(path: Path) -> str | None:
    """Return the stripped contents of a sysfs file, or None if missing/unreadable."""
    try:
        return path.read_text().strip()
    except (OSError, UnicodeDecodeError):
        return None


def read_int(path: Path) -> int | None:
    value = read_text(path)
    if value is None:
        return None
    try:
        return int(value)
    except ValueError:
        return None


def pwm_to_percent(pwm: int) -> int:
    return round(pwm * 100 / 255)


def find_hwmon(root: Path, *names: str) -> Path | None:
    """Find a hwmon device by its ``name`` file. hwmon numbers change between boots."""
    base = root / "sys/class/hwmon"
    if not base.is_dir():
        return None
    for dev in sorted(base.iterdir()):
        if read_text(dev / "name") in names:
            return dev
    return None


def default_runner(cmd: list[str]) -> str | None:
    if shutil.which(cmd[0]) is None:
        return None
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=5, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return result.stdout if result.returncode == 0 else None


# --------------------------------------------------------------------------- sections


def probe_system(root: Path) -> dict[str, Any]:
    dmi = root / "sys/class/dmi/id"
    return {
        "vendor": read_text(dmi / "sys_vendor"),
        "product": read_text(dmi / "product_name"),
        "board": read_text(dmi / "board_name"),
        "bios": read_text(dmi / "bios_version"),
        "kernel": platform.release(),
        "fan_editor": __version__,
    }


def probe_fans(root: Path) -> list[dict[str, Any]]:
    dev = find_hwmon(root, "asus")
    if dev is None:
        return []
    fans = []
    for n in range(1, 4):
        rpm = read_int(dev / f"fan{n}_input")
        if rpm is None:
            continue
        fans.append({"index": n, "label": read_text(dev / f"fan{n}_label"), "rpm": rpm})
    return fans


def probe_fan_curves(root: Path) -> dict[str, Any] | None:
    dev = find_hwmon(root, "asus_custom_fan_curve")
    if dev is None:
        return None
    labels = {1: "cpu", 2: "gpu", 3: "mid"}
    curves: dict[str, Any] = {}
    for n, label in labels.items():
        if not (dev / f"pwm{n}_enable").exists():
            continue
        points = []
        for p in range(1, FAN_CURVE_POINTS + 1):
            temp = read_int(dev / f"pwm{n}_auto_point{p}_temp")
            pwm = read_int(dev / f"pwm{n}_auto_point{p}_pwm")
            if temp is None or pwm is None:
                continue
            points.append({"temp_c": temp, "pwm": pwm, "percent": pwm_to_percent(pwm)})
        curves[label] = {
            "pwm_index": n,
            "enable": read_int(dev / f"pwm{n}_enable"),
            "points": points,
        }
    return {"hwmon": dev.name, "curves": curves}


def probe_temperatures(root: Path) -> dict[str, float | str | None]:
    temps: dict[str, float | str | None] = {}
    cpu = find_hwmon(root, *CPU_TEMP_DRIVERS)
    if cpu is not None:
        milli = read_int(cpu / "temp1_input")
        temps["cpu"] = milli / 1000 if milli is not None else None
        temps["cpu_driver"] = read_text(cpu / "name")
    return temps


def _attribute(path: Path) -> dict[str, Any]:
    info: dict[str, Any] = {"current": read_text(path / "current_value")}
    for key in ("min_value", "max_value", "default_value", "possible_values", "display_name"):
        value = read_text(path / key)
        if value is not None:
            info[key.removesuffix("_value")] = value
    return info


def probe_power(root: Path) -> dict[str, Any]:
    result: dict[str, Any] = {"interface": None, "attributes": {}}

    fw_base = root / "sys/class/firmware-attributes"
    if fw_base.is_dir():
        for driver in sorted(fw_base.iterdir()):
            attrs = driver / "attributes"
            found = {a: _attribute(attrs / a) for a in POWER_ATTRIBUTES if (attrs / a).is_dir()}
            if found:
                result["interface"] = f"firmware-attributes/{driver.name}"
                result["attributes"] = found
                return result

    legacy = root / "sys/devices/platform/asus-nb-wmi"
    found = {
        a: {"current": read_text(legacy / a)} for a in POWER_ATTRIBUTES if (legacy / a).exists()
    }
    if found:
        result["interface"] = "asus-nb-wmi (legacy)"
        result["attributes"] = found
    return result


PANEL_OVERDRIVE = (
    "sys/class/firmware-attributes/asus-armoury/attributes/panel_overdrive/current_value",
    "sys/devices/platform/asus-nb-wmi/panel_od",
)


def probe_display(root: Path) -> dict[str, Any]:
    """Screen overdrive (faster pixel response): 1 = on, 0 = off, None = not available."""
    for rel in PANEL_OVERDRIVE:
        value = read_int(root / rel)
        if value is not None:
            return {"panel_overdrive": value}
    return {"panel_overdrive": None}


def probe_platform_profile(root: Path) -> dict[str, Any] | None:
    acpi = root / "sys/firmware/acpi"
    current = read_text(acpi / "platform_profile")
    if current is None:
        return None
    choices = read_text(acpi / "platform_profile_choices") or ""
    return {"current": current, "choices": choices.split()}


def probe_power_supplies(root: Path) -> dict[str, Any]:
    base = root / "sys/class/power_supply"
    batteries, chargers = [], []
    if base.is_dir():
        for dev in sorted(base.iterdir()):
            kind = read_text(dev / "type")
            if kind == "Battery":
                full = read_int(dev / "charge_full") or read_int(dev / "energy_full")
                design = read_int(dev / "charge_full_design") or read_int(
                    dev / "energy_full_design"
                )
                batteries.append(
                    {
                        "name": dev.name,
                        "capacity_percent": read_int(dev / "capacity"),
                        "status": read_text(dev / "status"),
                        "charge_limit": read_int(dev / "charge_control_end_threshold"),
                        "health_percent": round(full * 100 / design, 1)
                        if full and design
                        else None,
                    }
                )
            elif kind == "Mains":
                chargers.append({"name": dev.name, "online": read_int(dev / "online") == 1})
    return {"batteries": batteries, "chargers": chargers}


def probe_keyboard(root: Path) -> dict[str, Any] | None:
    base = root / "sys/class/leds"
    if not base.is_dir():
        return None
    for dev in sorted(base.iterdir()):
        if "kbd_backlight" not in dev.name:
            continue
        return {
            "led": dev.name,
            "brightness": read_int(dev / "brightness"),
            "max_brightness": read_int(dev / "max_brightness"),
            "rgb": (dev / "kbd_rgb_mode").exists(),
            "rgb_mode_format": read_text(dev / "kbd_rgb_mode_index"),
            "rgb_power_states": (dev / "kbd_rgb_state").exists(),
        }
    return None


def probe_gpu(run: Runner) -> dict[str, Any] | None:
    out = run(["nvidia-smi", f"--query-gpu={NVIDIA_QUERY}", "--format=csv,noheader,nounits"])
    if not out:
        return None
    values = [v.strip() for v in out.strip().splitlines()[0].split(",")]
    keys = [k.replace(".", "_") for k in NVIDIA_QUERY.split(",")]
    gpu: dict[str, Any] = {"vendor": "nvidia"}
    for key, value in zip(keys, values, strict=False):
        if key == "name":
            gpu[key] = value
            continue
        try:
            gpu[key] = float(value)
        except ValueError:
            gpu[key] = None  # e.g. "[N/A]": laptop GPUs don't allow a power cap
    gpu["power_limit_settable"] = gpu.get("power_limit") is not None
    return gpu


def probe_conflicts(root: Path) -> list[str]:
    proc = root / "proc"
    running: set[str] = set()
    if proc.is_dir():
        for entry in proc.iterdir():
            if entry.name.isdigit():
                comm = read_text(entry / "comm")
                if comm in CONFLICTING_PROCESSES:
                    running.add(comm)
    return sorted(running)


def probe(root: Path = Path("/"), run: Runner = default_runner) -> dict[str, Any]:
    """Collect a full hardware report. Read-only."""
    return {
        "system": probe_system(root),
        "running_as_root": os.geteuid() == 0,
        "temperatures": probe_temperatures(root),
        "fans": probe_fans(root),
        "fan_curves": probe_fan_curves(root),
        "power": probe_power(root),
        "platform_profile": probe_platform_profile(root),
        "gpu": probe_gpu(run),
        "power_supplies": probe_power_supplies(root),
        "keyboard": probe_keyboard(root),
        "display": probe_display(root),
        "conflicts": probe_conflicts(root),
    }


# --------------------------------------------------------------------------- formatting

POWER_LABELS = {
    "ppt_pl1_spl": "CPU sustained power (PL1)",
    "ppt_pl2_sppt": "CPU short boost (PL2)",
    "ppt_pl3_fppt": "CPU fast boost (PL3)",
    "ppt_apu_sppt": "APU boost",
    "ppt_platform_sppt": "Platform boost",
    "nv_dynamic_boost": "GPU Dynamic Boost",
    "nv_temp_target": "GPU temperature target",
}
POWER_UNITS = {"nv_temp_target": "°C"}


def _yes(value: bool) -> str:
    return "yes" if value else "no"


def format_report(report: dict[str, Any]) -> str:
    lines: list[str] = []
    add = lines.append
    s = report["system"]
    add(f"Fan Editor {s['fan_editor']} hardware probe (read-only)")
    add(f"Laptop:  {s['vendor'] or '?'} {s['product'] or '?'} (BIOS {s['bios'] or '?'})")
    add(f"Kernel:  {s['kernel']}")
    add("")

    t = report["temperatures"]
    add("Temperatures")
    cpu_temp = t.get("cpu")
    add(f"  CPU: {f'{cpu_temp:.1f} °C' if cpu_temp is not None else 'not found'}")
    gpu = report["gpu"]
    if gpu and gpu.get("temperature_gpu") is not None:
        add(f"  GPU: {gpu['temperature_gpu']:.0f} °C ({gpu['name']})")
    add("")

    add("Fans")
    for fan in report["fans"] or []:
        label = fan["label"] or f"fan{fan['index']}"
        add(f"  {label}: {fan['rpm']} RPM")
    if not report["fans"]:
        add("  no ASUS fan sensors found")
    add("")

    fc = report["fan_curves"]
    add("Custom fan curves")
    if fc is None:
        add("  NOT SUPPORTED (no asus_custom_fan_curve device)")
    for name, curve in (fc or {}).get("curves", {}).items():
        mode = {1: "custom curve", 2: "firmware auto"}.get(curve["enable"], str(curve["enable"]))
        pts = "  ".join(f"{p['temp_c']}°C→{p['percent']}%" for p in curve["points"])
        add(f"  {name.upper()} fan [{mode}]: {pts}")
    add("")

    pw = report["power"]
    add(f"Power limits ({pw['interface'] or 'NOT SUPPORTED'})")
    for key, attr in pw["attributes"].items():
        unit = POWER_UNITS.get(key, "W")
        rng = f"  range {attr['min']}–{attr['max']}" if "min" in attr else ""
        add(f"  {POWER_LABELS.get(key, key)}: {attr['current']} {unit}{rng}")
    pp = report["platform_profile"]
    if pp:
        add(f"  Platform profile: {pp['current']} (choices: {', '.join(pp['choices'])})")
    if gpu:
        settable = gpu["power_limit_settable"]
        add(f"  GPU hard power cap via nvidia-smi: {'yes' if settable else 'no (laptop GPU)'}")
    add("")

    ps = report["power_supplies"]
    add("Battery")
    for b in ps["batteries"]:
        limit = b["charge_limit"]
        add(f"  {b['name']}: {b['capacity_percent']}% ({b['status']})")
        add(f"    charge limit: {f'{limit}%' if limit is not None else 'NOT SUPPORTED'}")
        if b["health_percent"] is not None:
            add(f"    health: {b['health_percent']}% of design capacity")
    for c in ps["chargers"]:
        add(f"  Charger {c['name']}: {'plugged in' if c['online'] else 'unplugged'}")
    add("")

    kb = report["keyboard"]
    add("Keyboard backlight")
    if kb is None:
        add("  NOT FOUND")
    else:
        add(f"  brightness {kb['brightness']}/{kb['max_brightness']}, RGB: {_yes(kb['rgb'])}")
    add("")

    conflicts = report["conflicts"]
    add("Other programs that change the same settings")
    add(f"  {', '.join(conflicts) if conflicts else 'none running'}")
    return "\n".join(lines)
