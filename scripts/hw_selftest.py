#!/usr/bin/env python3
"""Real-hardware self-test for the Linux ASUS backend. Needs root.

    sudo .venv/bin/python scripts/hw_selftest.py [--keyboard]

What it does:
1. Saves every current setting (fan curves and modes, power limits, GPU settings, power
   mode, battery limit, keyboard brightness).
2. Writes a test value for each one, reads it back and checks it.
3. Restores everything it saved, even after an error or Ctrl+C.

All test values are safe: fans run at 70% for a few seconds, power limits are 5 W LOWER,
and the battery limit only drops from 100% to 95%.

--keyboard also tests RGB colours. The kernel can't read the current colour back, so the
keyboard ends up static white afterwards (asusd, if running, may restore your colour).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import traceback
from pathlib import Path

from faneditor.backends.base import FanMode
from faneditor.backends.linux_asus import LinuxAsusBackend
from faneditor.core.models import FanCurve, GpuSettings, KeyboardLighting, KeyboardMode, PowerLimits
from faneditor.core.presets import GAMING_CURVE
from faneditor.probe import probe, read_text

RESULTS: list[dict] = []


def result(name: str, status: str, detail: str = "") -> None:
    RESULTS.append({"test": name, "status": status, "detail": detail})
    colour = {"PASS": "\033[32m", "FAIL": "\033[31m", "INFO": "\033[36m"}.get(status, "")
    print(f"  {colour}{status:4}\033[0m  {name}" + (f": {detail}" if detail else ""))


def check(name: str, ok: bool, detail: str = "") -> None:
    result(name, "PASS" if ok else "FAIL", detail)


def pending_reboot(be: LinuxAsusBackend) -> str | None:
    return read_text(be.attr_dir / "pending_reboot") if be.attr_dir else None


def save_state(be: LinuxAsusBackend) -> dict:
    return {
        "platform_profile": be.get_platform_profile(),
        "fans": {f: (be.get_fan_curve(f), be.get_fan_mode(f)) for f in ("cpu", "gpu")},
        "power": be.get_power_limits(),
        "gpu": be.get_gpu_settings(),
        "battery": be.get_battery_limit(),
        "kbd_brightness": be.get_keyboard_brightness(),
    }


def restore_state(be: LinuxAsusBackend, saved: dict) -> None:
    print("\nRestoring your original settings...")
    steps = [
        # Power mode first: changing it resets the fan curves.
        ("power mode", lambda: be.set_platform_profile(saved["platform_profile"])),
        ("power limits", lambda: be.set_power_limits(saved["power"])),
        ("GPU settings", lambda: be.set_gpu_settings(saved["gpu"])),
        ("battery limit", lambda: be.set_battery_limit(saved["battery"])),
    ]
    for fan, (curve, mode) in saved["fans"].items():

        def restore_fan(fan=fan, curve=curve, mode=mode):
            be.set_fan_curve(fan, curve)
            if mode is FanMode.FIRMWARE:
                be.set_fan_firmware(fan)

        steps.append((f"{fan} fan", restore_fan))
    if saved["kbd_brightness"] is not None:
        steps.append(
            (
                "keyboard brightness",
                lambda: be._write(be.kbd_dir / "brightness", saved["kbd_brightness"], "kbd"),
            )
        )
    for name, step in steps:
        try:
            step()
            print(f"  restored {name}")
        except Exception as e:  # keep restoring the rest
            print(f"  \033[31mCOULD NOT RESTORE {name}: {e}\033[0m")

    after = save_state(be)
    ok = after == saved
    print("  everything is back to how it was" if ok else "  \033[31mWARNING: state differs\033[0m")
    if not ok:
        for key in saved:
            if saved[key] != after[key]:
                print(f"    {key}: was {saved[key]!r}, now {after[key]!r}")


# --------------------------------------------------------------------------- tests


# 70% at every temperature: clearly audible, so you can hear the curve take effect.
LOUD_CURVE = FanCurve.from_pairs([[t, 70] for t in range(30, 110, 10)])


def test_fans(be: LinuxAsusBackend) -> None:
    print("\nFan curves")
    before = be.read_sensors()
    result(
        "fan speed before", "INFO", f"CPU {before.cpu_fan_rpm} RPM, GPU {before.gpu_fan_rpm} RPM"
    )

    for fan in ("cpu", "gpu"):
        be.set_fan_curve(fan, LOUD_CURVE)
        check(f"{fan} curve reads back", be.get_fan_curve(fan) == LOUD_CURVE)
        check(f"{fan} fan switched to custom", be.get_fan_mode(fan) is FanMode.CUSTOM)

    print("  ...both fans set to 70%. They should get LOUDER now. Waiting 8 s")
    time.sleep(8)
    after = be.read_sensors()
    result("fan speed at 70%", "INFO", f"CPU {after.cpu_fan_rpm} RPM, GPU {after.gpu_fan_rpm} RPM")
    for fan, b, a in (
        ("CPU", before.cpu_fan_rpm, after.cpu_fan_rpm),
        ("GPU", before.gpu_fan_rpm, after.gpu_fan_rpm),
    ):
        check(f"{fan} fan sped up", (a or 0) > (b or 0) + 500, f"{b} -> {a} RPM")

    be.set_fan_firmware("cpu")
    be.set_fan_firmware("gpu")
    check("fans back to firmware mode", be.get_fan_mode("cpu") is FanMode.FIRMWARE)
    print("  ...fans handed back to the firmware. They should get QUIETER now. Waiting 8 s")
    time.sleep(8)
    back = be.read_sensors()
    result(
        "fan speed on firmware curve",
        "INFO",
        f"CPU {back.cpu_fan_rpm} RPM, GPU {back.gpu_fan_rpm} RPM",
    )
    be.set_fan_curve("cpu", GAMING_CURVE)


def test_profile_resets_curves(be: LinuxAsusBackend, original: str) -> None:
    print("\nDoes changing the power mode reset our fan curves?")
    other = "balanced" if original != "balanced" else "performance"
    be.set_platform_profile(other)
    time.sleep(1.5)  # give asusd/firmware time to react
    mode = be.get_fan_mode("cpu")
    curve = be.get_fan_curve("cpu")
    result(
        f"after switching to '{other}'",
        "INFO",
        f"CPU fan mode = {mode.value}, curve kept = {curve == GAMING_CURVE}",
    )
    result("power limits after switching", "INFO", str(be.get_power_limits()))
    check("power mode changed", be.get_platform_profile() == other)


def test_power(be: LinuxAsusBackend, saved: dict) -> None:
    print("\nCPU power limits")
    p: PowerLimits = saved["power"]
    if p.pl1 is None:
        result("power limits", "INFO", "not supported, skipped")
        return
    before_reboot = pending_reboot(be)
    target = PowerLimits(
        pl1=max(p.pl1 - 5, 15),
        pl2=p.pl2 - 5 if p.pl2 else None,
        pl3=p.pl3 - 5 if p.pl3 else None,
    )
    be.set_power_limits(target)
    check("PL1/PL2/PL3 read back", be.get_power_limits() == target, f"{target}")
    result("pending_reboot", "INFO", f"before {before_reboot!r}, after {pending_reboot(be)!r}")

    print("\nGPU settings")
    g: GpuSettings = saved["gpu"]
    if g.dynamic_boost_w is not None:
        gt = GpuSettings(dynamic_boost_w=max(g.dynamic_boost_w - 5, 5), temp_target_c=None)
        be.set_gpu_settings(gt)
        check(
            "Dynamic Boost reads back", be.get_gpu_settings().dynamic_boost_w == gt.dynamic_boost_w
        )
    if g.temp_target_c is not None:
        be.set_gpu_settings(GpuSettings(temp_target_c=g.temp_target_c - 2))
        check(
            "GPU temp target reads back", be.get_gpu_settings().temp_target_c == g.temp_target_c - 2
        )
    result("pending_reboot", "INFO", f"{pending_reboot(be)!r}")


def test_battery(be: LinuxAsusBackend, saved: dict) -> None:
    print("\nBattery charge limit")
    if saved["battery"] is None:
        result("battery limit", "INFO", "not supported, skipped")
        return
    target = 95 if saved["battery"] != 95 else 90
    be.set_battery_limit(target)
    check("charge limit reads back", be.get_battery_limit() == target, f"{target}%")


def test_keyboard(be: LinuxAsusBackend, with_rgb: bool) -> None:
    print("\nKeyboard")
    if be.kbd_dir is None:
        result("keyboard", "INFO", "no backlight, skipped")
        return
    be._write(be.kbd_dir / "brightness", 3, "kbd")
    check("brightness reads back", be.get_keyboard_brightness() == 3)
    if with_rgb:
        for colour, mode in (("#ff0000", KeyboardMode.STATIC), ("#00ff00", KeyboardMode.BREATHING),
                             ("#0000ff", KeyboardMode.COLOR_CYCLE)):  # fmt: skip
            be.set_keyboard(KeyboardLighting(mode=mode, color=colour))
            result(f"RGB {mode.value} {colour}", "INFO", "look at the keyboard (2 s)")
            time.sleep(2)
        be.set_keyboard(KeyboardLighting(color="#ffffff"))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--keyboard", action="store_true", help="also test RGB colours")
    args = parser.parse_args()

    if os.geteuid() != 0:
        print("This test writes to the hardware and needs root:")
        print("  sudo .venv/bin/python scripts/hw_selftest.py")
        return 1

    report = probe()
    print(f"Fan Editor hardware self-test on {report['system']['product']}")
    if report["conflicts"]:
        print(f"Note: {', '.join(report['conflicts'])} is running and may change settings too.")

    be = LinuxAsusBackend()
    saved = save_state(be)
    print("\nSaved current settings:")
    for k, v in saved.items():
        print(f"  {k}: {v if k != 'fans' else {f: m.value for f, (_, m) in v.items()}}")

    try:
        test_fans(be)
        test_profile_resets_curves(be, saved["platform_profile"])
        test_power(be, saved)
        test_battery(be, saved)
        test_keyboard(be, args.keyboard)
    except KeyboardInterrupt:
        result("run", "FAIL", "interrupted with Ctrl+C")
    except Exception as e:
        result("run", "FAIL", f"{type(e).__name__}: {e}")
        traceback.print_exc()
    finally:
        restore_state(be, saved)

    failed = [r for r in RESULTS if r["status"] == "FAIL"]
    board = report["system"]["board"] or "unknown"
    out = Path(f"selftest-{board}.json")
    out.write_text(
        json.dumps(
            {
                "system": report["system"],
                "conflicts": report["conflicts"],
                "results": RESULTS,
                "saved_state": {k: str(v) for k, v in saved.items()},
            },
            indent=2,
        )  # fmt: skip
        + "\n"
    )
    if os.environ.get("SUDO_UID"):
        os.chown(out, int(os.environ["SUDO_UID"]), int(os.environ.get("SUDO_GID", "0")))
    print(f"\n{len(RESULTS) - len(failed)} ok, {len(failed)} failed. Report saved to {out}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
