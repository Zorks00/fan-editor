"""Linux backend for ASUS TUF/ROG laptops (asus-wmi, asus-armoury, asus_custom_fan_curve).

Kernel interfaces used:
- Fan curves: hwmon ``asus_custom_fan_curve`` -> pwmN_auto_pointK_{temp,pwm}, pwmN_enable
  (1 = custom curve, 2 = firmware curve, 3 = reset curve to firmware defaults).
  Writing a point disables the custom curve until ``pwmN_enable`` is written 1 again.
- Power: /sys/class/firmware-attributes/asus-armoury/attributes/<name>/current_value,
  or the older /sys/devices/platform/asus-nb-wmi/<name>.
- Platform profile: /sys/firmware/acpi/platform_profile.
- Battery: /sys/class/power_supply/BAT*/charge_control_end_threshold.
- Keyboard: /sys/class/leds/asus::kbd_backlight/{brightness,kbd_rgb_mode}.
- Graphics mode: firmware attributes ``gpu_mux_mode`` (0 = NVIDIA only, 1 = hybrid; applies
  after a restart) and ``dgpu_disable`` (1 = NVIDIA GPU powered off, applies at once).

All paths are relative to ``root`` so tests can run against a fake sysfs tree.
"""

from __future__ import annotations

import errno
import time
from pathlib import Path

from faneditor.backends.base import (
    BackendError,
    FanMode,
    GpuModeInfo,
    HardwareBackend,
    Sensors,
    UnsupportedError,
    check_fan,
)
from faneditor.core.models import (
    FAN_CURVE_POINTS,
    FanCurve,
    GpuSettings,
    KeyboardLighting,
    KeyboardMode,
    KeyboardSpeed,
    PowerLimits,
)
from faneditor.core.validation import ATTRIBUTE_NAMES, HardwareLimits
from faneditor.probe import (
    CPU_TEMP_DRIVERS,
    Runner,
    default_runner,
    find_hwmon,
    probe,
    read_int,
    read_text,
)

FAN_INDEX = {"cpu": 1, "gpu": 2}
PWM_ENABLE_CUSTOM = 1
PWM_ENABLE_FIRMWARE = 2

# asus-wmi kbd_rgb_mode: "cmd mode R G B speed". cmd 0 = apply now without saving to the
# keyboard's flash (the daemon re-applies on boot/resume, so no need to wear the flash).
KBD_CMD_APPLY = 0
KBD_MODES = {
    KeyboardMode.STATIC: 0,
    KeyboardMode.BREATHING: 1,
    KeyboardMode.COLOR_CYCLE: 2,
    KeyboardMode.STROBE: 10,
}
KBD_SPEEDS = {KeyboardSpeed.SLOW: 0, KeyboardSpeed.MEDIUM: 1, KeyboardSpeed.FAST: 2}

NVIDIA_VENDOR = "0x10de"
IGPU_VENDORS = ("0x1002", "0x8086")  # AMD, Intel integrated graphics
NO_GPU_SWITCH_NOTE = (
    "This laptop doesn't let Linux change the graphics mode. Use its BIOS setup if it has "
    "the option, or Armoury Crate / G-Helper on Windows."
)


def percent_to_pwm(percent: int) -> int:
    return max(0, min(255, round(percent * 255 / 100)))


def pwm_to_percent(pwm: int) -> int:
    return max(0, min(100, round(pwm * 100 / 255)))


class LinuxAsusBackend(HardwareBackend):
    name = "linux-asus"

    def __init__(self, root: Path = Path("/"), run: Runner = default_runner) -> None:
        self.root = root
        self.run = run
        self._rapl_last: tuple[int, float] | None = None
        self.refresh()

    # ------------------------------------------------------------------ discovery

    def refresh(self) -> None:
        """(Re)discover device paths. hwmon numbers change between boots."""
        r = self.root
        self.curve_dev = find_hwmon(r, "asus_custom_fan_curve")
        self.fan_dev = find_hwmon(r, "asus")
        self.cpu_temp_dev = find_hwmon(r, *CPU_TEMP_DRIVERS)

        self.attr_dir: Path | None = None
        self.legacy_dir: Path | None = None
        fw = r / "sys/class/firmware-attributes"
        if fw.is_dir():
            for driver in sorted(fw.iterdir()):
                attrs = driver / "attributes"
                if any((attrs / a).is_dir() for a in ATTRIBUTE_NAMES.values()):
                    self.attr_dir = attrs
                    break
        legacy = r / "sys/devices/platform/asus-nb-wmi"
        if self.attr_dir is None and legacy.is_dir():
            self.legacy_dir = legacy

        self.battery_dir: Path | None = None
        self.ac_dir: Path | None = None
        ps = r / "sys/class/power_supply"
        if ps.is_dir():
            for dev in sorted(ps.iterdir()):
                kind = read_text(dev / "type")
                if kind == "Battery" and self.battery_dir is None:
                    self.battery_dir = dev
                elif kind == "Mains" and self.ac_dir is None:
                    self.ac_dir = dev

        self.kbd_dir: Path | None = None
        leds = r / "sys/class/leds"
        if leds.is_dir():
            self.kbd_dir = next(
                (d for d in sorted(leds.iterdir()) if "kbd_backlight" in d.name), None
            )

        self.nvidia_pci: Path | None = None
        pci = r / "sys/bus/pci/devices"
        if pci.is_dir():
            for dev in sorted(pci.iterdir()):
                cls = read_text(dev / "class") or ""
                if read_text(dev / "vendor") == NVIDIA_VENDOR and cls.startswith("0x03"):
                    self.nvidia_pci = dev
                    break

        self.igpu_pci: Path | None = None
        if pci.is_dir():
            for dev in sorted(pci.iterdir()):
                cls = read_text(dev / "class") or ""
                if cls.startswith("0x03") and read_text(dev / "vendor") in IGPU_VENDORS:
                    self.igpu_pci = dev
                    break

        self.rapl = r / "sys/class/powercap/intel-rapl:0"

    def limits(self) -> HardwareLimits:
        return HardwareLimits.from_probe(probe(self.root, lambda _cmd: None))

    # ------------------------------------------------------------------ low-level I/O

    def _write(self, path: Path, value: object, what: str) -> None:
        if not path.exists():
            raise UnsupportedError(f"{what} is not supported on this laptop")
        try:
            with open(path, "w") as f:
                f.write(str(value))
        except PermissionError as e:
            raise BackendError(
                f"permission denied changing {what}; the Fan Editor daemon must run as root"
            ) from e
        except OSError as e:
            if e.errno in (errno.EINVAL, errno.ERANGE):
                raise BackendError(f"the firmware rejected {value!r} for {what}") from e
            raise BackendError(f"couldn't change {what}: {e.strerror}") from e

    def _read_required_int(self, path: Path, what: str) -> int:
        value = read_int(path)
        if value is None:
            raise UnsupportedError(f"{what} is not available on this laptop")
        return value

    # ------------------------------------------------------------------ sensors

    def _gpu_awake(self) -> bool:
        """True unless the NVIDIA GPU is runtime-suspended. Querying it would wake it up."""
        if self.nvidia_pci is None:
            return False
        status = read_text(self.nvidia_pci / "power/runtime_status")
        return status != "suspended"

    def _gpu_sensors(self) -> tuple[float | None, float | None]:
        if not self._gpu_awake():
            return None, None
        out = self.run(
            [
                "nvidia-smi",
                "--query-gpu=temperature.gpu,power.draw",
                "--format=csv,noheader,nounits",
            ]
        )
        if not out:
            return None, None
        parts = [p.strip() for p in out.strip().splitlines()[0].split(",")]

        def num(s: str) -> float | None:
            try:
                return float(s)
            except ValueError:
                return None

        return num(parts[0]), num(parts[1]) if len(parts) > 1 else None

    def _cpu_power(self) -> float | None:
        """Package power from RAPL energy counters (needs root). None on first call."""
        energy = read_int(self.rapl / "energy_uj")
        if energy is None:
            return None
        now = time.monotonic()
        last, self._rapl_last = self._rapl_last, (energy, now)
        if last is None or now <= last[1]:
            return None
        delta = energy - last[0]
        if delta < 0:  # counter wrapped around
            delta += read_int(self.rapl / "max_energy_range_uj") or 0
        return round(delta / 1e6 / (now - last[1]), 1)

    def read_sensors(self) -> Sensors:
        cpu_temp = None
        if self.cpu_temp_dev is not None:
            milli = read_int(self.cpu_temp_dev / "temp1_input")
            cpu_temp = milli / 1000 if milli is not None else None
        fan = self.fan_dev
        gpu_temp, gpu_power = self._gpu_sensors()
        ac = read_int(self.ac_dir / "online") if self.ac_dir else None
        return Sensors(
            cpu_temp_c=cpu_temp,
            gpu_temp_c=gpu_temp,
            cpu_fan_rpm=read_int(fan / "fan1_input") if fan else None,
            gpu_fan_rpm=read_int(fan / "fan2_input") if fan else None,
            cpu_power_w=self._cpu_power(),
            gpu_power_w=gpu_power,
            on_ac=None if ac is None else ac == 1,
            battery_percent=read_int(self.battery_dir / "capacity") if self.battery_dir else None,
        )

    # ------------------------------------------------------------------ fans

    def _curve_path(self, fan: str, suffix: str) -> Path:
        check_fan(fan)
        if self.curve_dev is None:
            raise UnsupportedError("custom fan curves are not supported on this laptop")
        return self.curve_dev / f"pwm{FAN_INDEX[fan]}_{suffix}"

    def get_fan_curve(self, fan: str) -> FanCurve:
        pairs = []
        for i in range(1, FAN_CURVE_POINTS + 1):
            temp = self._read_required_int(
                self._curve_path(fan, f"auto_point{i}_temp"), "fan curve"
            )
            pwm = self._read_required_int(self._curve_path(fan, f"auto_point{i}_pwm"), "fan curve")
            pairs.append([temp, pwm_to_percent(pwm)])
        return FanCurve.from_pairs(pairs)

    def get_fan_mode(self, fan: str) -> FanMode:
        enable = self._read_required_int(self._curve_path(fan, "enable"), f"{fan} fan mode")
        return FanMode.CUSTOM if enable == PWM_ENABLE_CUSTOM else FanMode.FIRMWARE

    def set_fan_curve(self, fan: str, curve: FanCurve) -> None:
        if len(curve.points) != FAN_CURVE_POINTS:
            raise BackendError(f"a fan curve needs exactly {FAN_CURVE_POINTS} points")
        what = f"{fan} fan curve"
        for i, point in enumerate(curve.points, start=1):
            self._write(self._curve_path(fan, f"auto_point{i}_temp"), point.temp_c, what)
            self._write(
                self._curve_path(fan, f"auto_point{i}_pwm"), percent_to_pwm(point.percent), what
            )
        self._write(self._curve_path(fan, "enable"), PWM_ENABLE_CUSTOM, what)

    def set_fan_firmware(self, fan: str) -> None:
        self._write(self._curve_path(fan, "enable"), PWM_ENABLE_FIRMWARE, f"{fan} fan mode")

    # ------------------------------------------------------------------ power

    def _attr_path(self, attribute: str) -> Path:
        if self.attr_dir is not None:
            return self.attr_dir / attribute / "current_value"
        if self.legacy_dir is not None:
            return self.legacy_dir / attribute
        return self.root / "nonexistent" / attribute

    def _get_attr(self, key: str) -> int | None:
        return read_int(self._attr_path(ATTRIBUTE_NAMES[key]))

    def _set_attr(self, key: str, value: int | None, what: str) -> None:
        if value is not None:
            self._write(self._attr_path(ATTRIBUTE_NAMES[key]), value, what)

    def get_power_limits(self) -> PowerLimits:
        return PowerLimits(
            pl1=self._get_attr("pl1"), pl2=self._get_attr("pl2"), pl3=self._get_attr("pl3")
        )

    def set_power_limits(self, power: PowerLimits) -> None:
        # Raise boost limits before sustained when going up, and lower sustained first when
        # going down, so the firmware never sees PL1 > PL2 in between.
        current = self.get_power_limits()
        order = ["pl3", "pl2", "pl1"]
        if power.pl1 is not None and current.pl1 is not None and power.pl1 < current.pl1:
            order.reverse()
        labels = {"pl1": "CPU sustained power", "pl2": "CPU short boost", "pl3": "CPU fast boost"}
        for key in order:
            self._set_attr(key, getattr(power, key), labels[key])

    def get_gpu_settings(self) -> GpuSettings:
        return GpuSettings(
            dynamic_boost_w=self._get_attr("dynamic_boost_w"),
            temp_target_c=self._get_attr("temp_target_c"),
        )

    def set_gpu_settings(self, gpu: GpuSettings) -> None:
        self._set_attr("dynamic_boost_w", gpu.dynamic_boost_w, "GPU Dynamic Boost")
        self._set_attr("temp_target_c", gpu.temp_target_c, "GPU temperature target")

    def get_platform_profile(self) -> str | None:
        return read_text(self.root / "sys/firmware/acpi/platform_profile")

    def set_platform_profile(self, profile: str) -> None:
        acpi = self.root / "sys/firmware/acpi"
        choices = (read_text(acpi / "platform_profile_choices") or "").split()
        if profile not in choices:
            raise BackendError(f"power mode '{profile}' isn't available (choices: {choices})")
        self._write(acpi / "platform_profile", profile, "power mode")

    # ------------------------------------------------------------------ battery & keyboard

    def get_battery_limit(self) -> int | None:
        if self.battery_dir is None:
            return None
        return read_int(self.battery_dir / "charge_control_end_threshold")

    def set_battery_limit(self, percent: int) -> None:
        if self.battery_dir is None:
            raise UnsupportedError("no battery found")
        self._write(
            self.battery_dir / "charge_control_end_threshold", percent, "battery charge limit"
        )

    def get_battery_health(self) -> float | None:
        if self.battery_dir is None:
            return None
        d = self.battery_dir
        full = read_int(d / "charge_full") or read_int(d / "energy_full")
        design = read_int(d / "charge_full_design") or read_int(d / "energy_full_design")
        return round(full * 100 / design, 1) if full and design else None

    def get_keyboard_brightness(self) -> int | None:
        return read_int(self.kbd_dir / "brightness") if self.kbd_dir else None

    def set_keyboard_brightness(self, level: int) -> None:
        if self.kbd_dir is None:
            raise UnsupportedError("no keyboard backlight found")
        self._write(self.kbd_dir / "brightness", level, "keyboard brightness")

    # ------------------------------------------------------------------ screen

    def _overdrive_path(self) -> Path | None:
        from faneditor.probe import PANEL_OVERDRIVE

        return next(
            (self.root / rel for rel in PANEL_OVERDRIVE if (self.root / rel).exists()), None
        )

    def get_panel_overdrive(self) -> bool | None:
        path = self._overdrive_path()
        value = read_int(path) if path else None
        return None if value is None else value == 1

    def set_panel_overdrive(self, on: bool) -> None:
        path = self._overdrive_path()
        if path is None:
            raise UnsupportedError("this laptop has no screen overdrive switch")
        self._write(path, 1 if on else 0, "screen overdrive")

    # ------------------------------------------------------------------ graphics mode

    def _gpu_attr(self, name: str) -> Path | None:
        for base in (self.attr_dir, self.legacy_dir):
            if base is None:
                continue
            path = base / name / "current_value" if base == self.attr_dir else base / name
            if path.exists():
                return path
        return None

    def get_gpu_mode(self) -> GpuModeInfo:
        mux_path, dgpu_path = self._gpu_attr("gpu_mux_mode"), self._gpu_attr("dgpu_disable")
        mux = read_int(mux_path) if mux_path else None
        dgpu_off = read_int(dgpu_path) == 1 if dgpu_path else False
        # What is running now comes from the hardware actually visible, because a new MUX
        # setting only takes effect after a restart.
        if self.nvidia_pci is not None and self.igpu_pci is None:
            now = "ultimate"
        elif dgpu_off or self.nvidia_pci is None:
            now = "eco" if self.igpu_pci is not None else None
        else:
            now = "standard"
        if mux_path is None and dgpu_path is None:
            return GpuModeInfo(mode=now, note=NO_GPU_SWITCH_NOTE if now else "")
        modes = ["standard"]
        if dgpu_path is not None:
            modes.insert(0, "eco")
        if mux_path is not None:
            modes.append("ultimate")
        after = {0: "ultimate", 1: "standard"}.get(mux) if mux is not None else None
        if after == "standard" and dgpu_off:
            after = "eco"
        pending = after if after not in (None, now) else None
        return GpuModeInfo(mode=now, modes=tuple(modes), pending=pending)

    def _gpu_users(self) -> list[str]:
        """Names of programs holding the NVIDIA GPU open (which makes Eco unsafe)."""
        nodes = {"/dev/nvidia"}
        if self.nvidia_pci is not None and (self.nvidia_pci / "drm").is_dir():
            nodes |= {f"/dev/dri/{d.name}" for d in (self.nvidia_pci / "drm").iterdir()}
        users: set[str] = set()
        proc = self.root / "proc"
        for pid in proc.iterdir() if proc.is_dir() else ():
            if not pid.name.isdigit():
                continue
            try:
                for fd in (pid / "fd").iterdir():
                    try:
                        target = str(fd.readlink())
                    except OSError:
                        continue
                    if any(target.startswith(n) for n in nodes):
                        users.add(read_text(pid / "comm") or pid.name)
                        break
            except OSError:
                continue  # the process ended or isn't readable
        return sorted(users)

    def _power_off_nvidia(self) -> None:
        """Detach every function of the NVIDIA card (GPU, audio) so it can be switched off."""
        assert self.nvidia_pci is not None
        slot = self.nvidia_pci.name.rsplit(".", 1)[0]
        for dev in sorted(self.nvidia_pci.parent.glob(f"{slot}.*")):
            driver = dev / "driver"
            if driver.exists():
                self._write(driver / "unbind", dev.name, "the NVIDIA driver")
            self._write(dev / "remove", 1, "the NVIDIA GPU")

    def set_gpu_mode(self, mode: str) -> None:
        info = self.get_gpu_mode()
        if mode not in info.modes:
            raise UnsupportedError(info.note or f"{mode} mode isn't available on this laptop")
        mux_path, dgpu_path = self._gpu_attr("gpu_mux_mode"), self._gpu_attr("dgpu_disable")
        dgpu_off = dgpu_path is not None and read_int(dgpu_path) == 1
        if mode == "ultimate":
            if dgpu_off:
                raise BackendError("Eco is on: switch to Standard first, then to Ultimate")
            assert mux_path is not None
            self._write(mux_path, 0, "graphics mode")
            return
        if mode == "standard":
            if mux_path is not None and read_int(mux_path) != 1:
                self._write(mux_path, 1, "graphics mode")
            if dgpu_off:
                assert dgpu_path is not None
                self._write(dgpu_path, 0, "the NVIDIA GPU")
                self._write(self.root / "sys/bus/pci/rescan", 1, "the NVIDIA GPU")
                self.refresh()
            return
        # eco
        assert dgpu_path is not None
        if dgpu_off:
            return
        if info.mode == "ultimate" or (mux_path is not None and read_int(mux_path) == 0):
            raise BackendError("Ultimate is on: switch to Standard and restart, then choose Eco")
        if self.nvidia_pci is not None:
            users = self._gpu_users()
            if users:
                raise BackendError(
                    "close the programs using the NVIDIA GPU first: " + ", ".join(users)
                )
            self._power_off_nvidia()
        self._write(dgpu_path, 1, "the NVIDIA GPU")
        self.refresh()

    def set_keyboard(self, kb: KeyboardLighting) -> None:
        if self.kbd_dir is None:
            raise UnsupportedError("no keyboard backlight found")
        rgb_file = self.kbd_dir / "kbd_rgb_mode"
        if rgb_file.exists():
            r, g, b = kb.rgb
            cmd = f"{KBD_CMD_APPLY} {KBD_MODES[kb.mode]} {r} {g} {b} {KBD_SPEEDS[kb.speed]}"
            self._write(rgb_file, cmd, "keyboard lighting")
        if kb.brightness is not None:
            self._write(self.kbd_dir / "brightness", kb.brightness, "keyboard brightness")
