from __future__ import annotations

import json
import os
from pathlib import Path

from conftest import write

from faneditor.probe import (
    find_hwmon,
    format_report,
    probe,
    probe_power,
    pwm_to_percent,
)


def snapshot(root: Path) -> dict[str, tuple[str, int]]:
    """Every file's content and mtime, to prove the probe writes nothing."""
    out = {}
    for dirpath, _, files in os.walk(root):
        for f in files:
            p = Path(dirpath) / f
            out[str(p)] = (p.read_text(), p.stat().st_mtime_ns)
    return out


def test_pwm_to_percent():
    assert pwm_to_percent(0) == 0
    assert pwm_to_percent(255) == 100
    assert pwm_to_percent(128) == 50


def test_find_hwmon_by_name_not_number(tuf_root):
    assert find_hwmon(tuf_root, "asus_custom_fan_curve").name == "hwmon9"
    assert find_hwmon(tuf_root, "k10temp", "coretemp").name == "hwmon7"
    assert find_hwmon(tuf_root, "does-not-exist") is None


def test_full_report_on_tuf_a15(tuf_root, nvidia_runner):
    r = probe(tuf_root, nvidia_runner)

    assert r["system"]["product"].startswith("ASUS TUF Gaming A15")
    assert r["temperatures"]["cpu"] == 54.25
    assert [f["label"] for f in r["fans"]] == ["cpu_fan", "gpu_fan"]

    curves = r["fan_curves"]["curves"]
    assert set(curves) == {"cpu", "gpu"}
    assert len(curves["cpu"]["points"]) == 8
    assert curves["cpu"]["points"][0] == {"temp_c": 60, "pwm": 5, "percent": 2}
    assert curves["cpu"]["enable"] == 2

    power = r["power"]
    assert power["interface"] == "firmware-attributes/asus-armoury"
    pl1 = power["attributes"]["ppt_pl1_spl"]
    assert (pl1["current"], pl1["min"], pl1["max"]) == ("80", "15", "80")
    assert "panel_overdrive" not in power["attributes"]

    assert r["platform_profile"] == {
        "current": "balanced",
        "choices": ["quiet", "balanced", "performance"],
    }

    assert r["gpu"]["name"] == "NVIDIA GeForce RTX 4060 Laptop GPU"
    assert r["gpu"]["power_limit"] is None
    assert r["gpu"]["power_limit_settable"] is False

    bat = r["power_supplies"]["batteries"][0]
    assert bat["charge_limit"] == 100
    assert bat["health_percent"] == 90.0
    assert r["power_supplies"]["chargers"] == [{"name": "ACAD", "online": True}]

    assert r["keyboard"]["rgb"] is True
    assert r["keyboard"]["max_brightness"] == 3
    assert r["conflicts"] == ["asusd", "tuned"]

    json.dumps(r)  # the report must be JSON-serialisable


def test_probe_is_read_only(tuf_root, nvidia_runner):
    before = snapshot(tuf_root)
    probe(tuf_root, nvidia_runner)
    assert snapshot(tuf_root) == before


def test_empty_machine_does_not_crash(tmp_path, no_gpu_runner):
    r = probe(tmp_path, no_gpu_runner)
    assert r["fan_curves"] is None
    assert r["fans"] == []
    assert r["power"]["interface"] is None
    assert r["gpu"] is None
    assert r["keyboard"] is None
    text = format_report(r)
    assert "NOT SUPPORTED" in text


def test_legacy_ppt_path(tmp_path):
    legacy = tmp_path / "sys/devices/platform/asus-nb-wmi"
    write(legacy / "ppt_pl1_spl", 45)
    write(legacy / "nv_dynamic_boost", 15)
    power = probe_power(tmp_path)
    assert power["interface"] == "asus-nb-wmi (legacy)"
    assert power["attributes"]["ppt_pl1_spl"] == {"current": "45"}


def test_unreadable_file_is_skipped(tuf_root, no_gpu_runner):
    # kbd_rgb_mode is write-only on real hardware; a directory stands in for "unreadable".
    target = tuf_root / "sys/class/leds/asus::kbd_backlight/brightness"
    target.unlink()
    target.mkdir()
    r = probe(tuf_root, no_gpu_runner)
    assert r["keyboard"]["brightness"] is None


def test_format_report_mentions_key_facts(tuf_root, nvidia_runner):
    text = format_report(probe(tuf_root, nvidia_runner))
    assert "CPU fan [firmware auto]: 60°C→2%" in text
    assert "CPU sustained power (PL1): 80 W  range 15–80" in text
    assert "GPU temperature target: 87 °C" in text
    assert "no (laptop GPU)" in text
    assert "charge limit: 100%" in text
    assert "asusd, tuned" in text
