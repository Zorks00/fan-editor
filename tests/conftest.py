"""Builds a fake sysfs tree modelled on a TUF Gaming A15 FA507NVR."""

from __future__ import annotations

from pathlib import Path

import pytest

CPU_CURVE = [(60, 5), (63, 22), (66, 38), (69, 45), (72, 56), (75, 63), (78, 81), (78, 81)]


def write(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"{value}\n")


def make_tuf_a15(root: Path) -> Path:
    dmi = root / "sys/class/dmi/id"
    write(dmi / "sys_vendor", "ASUSTeK COMPUTER INC.")
    write(dmi / "product_name", "ASUS TUF Gaming A15 FA507NVR_FA507NVR")
    write(dmi / "board_name", "FA507NVR")
    write(dmi / "bios_version", "FA507NVR.307")

    hwmon = root / "sys/class/hwmon"
    # Deliberately "wrong" numbering to prove we look devices up by name.
    write(hwmon / "hwmon2/name", "acpitz")
    write(hwmon / "hwmon7/name", "k10temp")
    write(hwmon / "hwmon7/temp1_input", 54250)
    write(hwmon / "hwmon8/name", "asus")
    write(hwmon / "hwmon8/fan1_input", 2900)
    write(hwmon / "hwmon8/fan1_label", "cpu_fan")
    write(hwmon / "hwmon8/fan2_input", 3100)
    write(hwmon / "hwmon8/fan2_label", "gpu_fan")
    curve = hwmon / "hwmon9"
    write(curve / "name", "asus_custom_fan_curve")
    for n in (1, 2):
        write(curve / f"pwm{n}_enable", 2)
        for i, (temp, pwm) in enumerate(CPU_CURVE, start=1):
            write(curve / f"pwm{n}_auto_point{i}_temp", temp)
            write(curve / f"pwm{n}_auto_point{i}_pwm", pwm)

    attrs = root / "sys/class/firmware-attributes/asus-armoury/attributes"
    for name, cur, lo, hi in [
        ("ppt_pl1_spl", 80, 15, 80),
        ("ppt_pl2_sppt", 80, 35, 80),
        ("ppt_pl3_fppt", 80, 35, 80),
        ("nv_dynamic_boost", 25, 5, 25),
        ("nv_temp_target", 87, 75, 87),
    ]:
        write(attrs / name / "current_value", cur)
        write(attrs / name / "min_value", lo)
        write(attrs / name / "max_value", hi)
        write(attrs / name / "default_value", hi)
    write(attrs / "panel_overdrive/current_value", 1)

    write(root / "sys/firmware/acpi/platform_profile", "balanced")
    write(root / "sys/firmware/acpi/platform_profile_choices", "quiet balanced performance")

    ps = root / "sys/class/power_supply"
    write(ps / "BAT1/type", "Battery")
    write(ps / "BAT1/capacity", 76)
    write(ps / "BAT1/status", "Charging")
    write(ps / "BAT1/charge_control_end_threshold", 100)
    write(ps / "BAT1/charge_full", 4500000)
    write(ps / "BAT1/charge_full_design", 5000000)
    write(ps / "ACAD/type", "Mains")
    write(ps / "ACAD/online", 1)
    write(ps / "ucsi-source-psy-USBC000:001/type", "USB")

    kbd = root / "sys/class/leds/asus::kbd_backlight"
    write(kbd / "brightness", 1)
    write(kbd / "max_brightness", 3)
    write(kbd / "kbd_rgb_mode", "")
    write(kbd / "kbd_rgb_mode_index", "cmd mode red green blue speed")
    write(kbd / "kbd_rgb_state", "")

    gpu = root / "sys/bus/pci/devices/0000:01:00.0"
    write(gpu / "vendor", "0x10de")
    write(gpu / "class", "0x030000")
    write(gpu / "power/runtime_status", "suspended")
    write(root / "sys/bus/pci/devices/0000:00:00.0/vendor", "0x1022")

    rapl = root / "sys/class/powercap/intel-rapl:0"
    write(rapl / "energy_uj", 1_000_000)
    write(rapl / "max_energy_range_uj", 65_532_610_987)

    write(root / "proc/1/comm", "systemd")
    write(root / "proc/812/comm", "asusd")
    write(root / "proc/900/comm", "tuned")
    return root


NVIDIA_OUTPUT = "NVIDIA GeForce RTX 4060 Laptop GPU, 48, 12.34, [N/A], 5.00, 140.00, 80.00\n"


@pytest.fixture
def tuf_root(tmp_path: Path) -> Path:
    return make_tuf_a15(tmp_path)


@pytest.fixture
def nvidia_runner():
    return lambda cmd: NVIDIA_OUTPUT if cmd[0] == "nvidia-smi" else None


@pytest.fixture
def no_gpu_runner():
    return lambda cmd: None
