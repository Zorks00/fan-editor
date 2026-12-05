"""``fanedit`` command-line tool.

Everything except ``probe`` talks to the faneditord service. Commands that edit a profile
change the *active* profile unless ``--profile NAME`` is given; if that profile is active,
the service applies the change immediately.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any

from faneditor import __version__
from faneditor.core.models import FAN_CURVE_POINTS, KeyboardMode, KeyboardSpeed
from faneditor.probe import format_report, probe

# Tests replace this to run the CLI against an in-process controller.
client_factory = None


EXAMPLES = """examples:
  fanedit                                   status: profile, temperatures, fans, limits
  fanedit status --watch                    keep refreshing every 2 seconds
  fanedit profile set Gaming                switch profile
  fanedit fan set cpu 45:0,60:30,75:60,85:90   edit the active profile's CPU fan curve
  fanedit power set --pl1 45 --pl2 65       CPU power limits in watts
  fanedit battery 80                        stop charging at 80%
  fanedit keyboard --color ff2a6d --brightness 2
  fanedit auto on --ac Gaming --battery Silent
  fanedit fnkey on                          Fn+F5 switches profiles
  fanedit service stop asusd                stop asusd if it undoes your settings

new here?  fanedit guide        a quick how-to, right in the terminal
manual:     man fanedit
Each command has its own help, for example: fanedit fan set --help
"""


def _client_or_none():
    try:
        return _client(argparse.Namespace(session=False))
    except Exception:
        return None


def cmd_guide(args: argparse.Namespace) -> int:
    from faneditor.cli.guide import show

    return show()


def cmd_completion(args: argparse.Namespace) -> int:
    from faneditor.cli.completion import SCRIPTS

    print(SCRIPTS[args.shell], end="")
    return 0


class CliError(Exception):
    """A user mistake on the command line. Printed without a traceback."""


def _client(args: argparse.Namespace):
    if client_factory is not None:
        return client_factory()
    from faneditor.client import DaemonClient

    return DaemonClient(session=args.session)


def _fmt(value, unit: str = "") -> str:
    return "—" if value is None else f"{value}{unit}"


# --------------------------------------------------------------------------- profile helpers


def _target_profile(c, args: argparse.Namespace) -> dict[str, Any]:
    """The profile a command edits: --profile NAME, else the active one."""
    name = getattr(args, "profile", None)
    if name is None:
        name = c.state()["active_profile"]
        if name is None:
            raise CliError("no profile is active; pick one with --profile NAME")
    for p in c.config().get("profiles", []):
        if p["name"] == name:
            return p
    raise CliError(f"there is no profile named '{name}'")


def _save(c, profile: dict[str, Any], active: str | None) -> None:
    warnings = c.save_profile(profile)
    applied = " and applied it" if profile["name"] == active else ""
    print(f"Saved profile '{profile['name']}'{applied}.")
    for w in warnings:
        print(f"  warning: {w['message']}")


def parse_curve(text: str) -> list[list[int]]:
    """'40:0,50:20,...' -> [[40, 0], [50, 20], ...], padded to 8 points.

    Fewer than 8 points are allowed: the last point is repeated, as the firmware itself does.
    """
    pairs = []
    for part in text.replace(" ", "").split(","):
        if not part:
            continue
        temp, sep, pct = part.partition(":")
        if not sep or not temp.isdigit() or not pct.rstrip("%").isdigit():
            raise CliError(f"'{part}' should look like TEMP:PERCENT, for example 60:40")
        pairs.append([int(temp), int(pct.rstrip("%"))])
    if not pairs:
        raise CliError("give at least one point, for example 40:0,60:40,80:80,90:100")
    if len(pairs) > FAN_CURVE_POINTS:
        raise CliError(f"a curve has at most {FAN_CURVE_POINTS} points, got {len(pairs)}")
    return pairs + [pairs[-1]] * (FAN_CURVE_POINTS - len(pairs))


def format_curve(pairs: list[list[int]], width: int = 30) -> list[str]:
    lines = []
    for i, (temp, pct) in enumerate(pairs):
        if i and pairs[i - 1] == [temp, pct]:
            continue  # padding points repeat the last one; show it once
        bar = "█" * round(pct / 100 * width)
        lines.append(f"  {temp:>3} °C  {pct:>3}%  {bar}")
    return lines


# --------------------------------------------------------------------------- commands


def cmd_probe(args: argparse.Namespace) -> int:
    report = probe()
    print(format_report(report))
    if args.json:
        Path(args.json).write_text(json.dumps(report, indent=2) + "\n")
        print(f"\nSaved full report to {args.json}")
    return 0


def _print_status(st: dict, se: dict) -> None:
    from faneditor.cli import colors as c

    p, g = st["power"], st["gpu"]
    auto, link = st["auto_switch"], st.get("power_mode_link", {})

    def row(label: str, value: str) -> None:
        print(f"  {c.dim(f'{label:<13}')}{value}")

    def rpm(v):
        return c.dim("—") if v is None else ("off" if v == 0 else f"{v:,} RPM")

    def watts(v):
        return c.dim("—") if v is None else f"{v:.0f} W"

    active = st["active_profile"]
    print(c.bold(f"Profile  {active}") if active else c.bold("Profile  none")
          + c.dim("  (the firmware is in control)"))  # fmt: skip
    modes = {v["mode"] for v in st["fans"].values()}
    fan_text = ("your curves" if modes == {"custom"} else "firmware curves"
                if modes == {"firmware"} else ", ".join(sorted(modes)) or "—")  # fmt: skip
    row("Power mode", f"{_fmt(st['platform_profile'])}, {fan_text}")
    print()
    gpu_asleep = se.get("gpu_temp_c") is None
    row("CPU", f"{c.temp(se['cpu_temp_c'])}   fan {rpm(se['cpu_fan_rpm'])}, "
               f"{watts(se['cpu_power_w'])}")  # fmt: skip
    row("GPU", f"{c.temp(se['gpu_temp_c'], 'asleep')}   fan {rpm(se['gpu_fan_rpm'])}"
               + ("" if gpu_asleep else f", {watts(se['gpu_power_w'])}"))  # fmt: skip
    print()
    row("CPU limits", f"{_fmt(p['pl1'])} / {_fmt(p['pl2'])} / {_fmt(p['pl3'])} W "
                      + c.dim("(sustained / short / fast boost)"))  # fmt: skip
    row("GPU", f"Dynamic Boost {_fmt(g['dynamic_boost_w'], ' W')}, "
               f"temp target {_fmt(g['temp_target_c'], ' °C')}")  # fmt: skip
    od = st.get("panel_overdrive")
    if od is not None:
        row("Screen", "overdrive on" if od else "overdrive off")
    gm = st.get("gpu_mode") or {}
    if gm.get("mode"):
        after = f", {gm['pending']} after restart" if gm.get("pending") else ""
        row("Graphics", f"{gm['mode']}{after}")
    charger = {True: "plugged in", False: "on battery", None: "—"}[se["on_ac"]]
    limit = st["battery_limit"]
    stops = f", stops charging at {limit}%" if limit is not None and limit < 100 else ""
    row("Battery", f"{_fmt(se['battery_percent'], '%')} {charger}{stops}")
    if auto["enabled"]:
        row("On charger", f"{auto['on_ac']}, on battery {auto['on_battery']}")
    if link.get("enabled"):
        row("Fn+F5", ", ".join(f"{m} → {n}" for m, n in link.get("profiles", {}).items()))
    if st["watchdog_tripped"]:
        print("\n" + c.error("Safety watchdog:") + " it got very hot, so the firmware controls "
              "the fans until temperatures drop below 85 °C.")  # fmt: skip
    if st["conflicts"]:
        labels = {"cpu": "CPU fan curve", "gpu": "GPU fan curve", "battery": "battery limit"}
        what = ", ".join(labels.get(x) or str(x) for x in st["conflicts"])
        print("\n" + c.error("Conflict:") + f" another program keeps changing the {what}. "
              "Stop it, then apply a profile again.")  # fmt: skip
    for svc in st.get("services", []):
        print("\n" + c.warn(f"Note ({svc['service']})"))
        print(c.wrap(svc["message"]))
        if svc.get("manageable"):
            print(c.dim(f"  Stop it with: fanedit service stop {svc['service']}"))


def cmd_status(args: argparse.Namespace) -> int:
    c = _client(args)
    if args.json:
        print(json.dumps({"state": c.state(), "sensors": c.sensors()}, indent=2))
        return 0
    if not args.watch:
        _print_status(c.state(), c.sensors())
        return 0
    try:
        while True:
            st, se = c.state(), c.sensors()
            print("\033[H\033[J", end="")  # clear screen
            _print_status(st, se)
            print("\n(refreshing every 2 s, Ctrl+C to stop)")
            time.sleep(2)
    except KeyboardInterrupt:
        return 0


# ---- profiles


def cmd_profile_list(args: argparse.Namespace) -> int:
    from faneditor.cli import colors as col

    c = _client(args)
    if getattr(args, "names", False):
        for p in c.config().get("profiles", []):
            print(p["name"])
        return 0
    cfg, st = c.config(), c.state()
    for p in cfg.get("profiles", []):
        marker = col.ok("*") if p["name"] == st["active_profile"] else " "
        extras = [p.get("platform_profile")] if p.get("platform_profile") else []
        if p.get("power") or p.get("gpu"):
            extras.append("custom power")
        if p.get("keyboard"):
            extras.append("keyboard")
        print(f"{marker} {p['name']}" + (f"  ({', '.join(extras)})" if extras else ""))
    return 0


def cmd_profile_set(args: argparse.Namespace) -> int:
    _client(args).apply_profile(args.name)
    print(f"Applied profile '{args.name}'")
    return 0


def cmd_profile_show(args: argparse.Namespace) -> int:
    c = _client(args)
    p = _target_profile(c, args)
    print(f"Profile '{p['name']}'")
    print(f"  Power mode:    {p.get('platform_profile') or 'unchanged'}")
    for fan in ("cpu", "gpu"):
        curve = p.get(f"{fan}_fan")
        print(f"  {fan.upper()} fan:       {'custom curve' if curve else 'firmware curve'}")
        if curve:
            print("\n".join("  " + line for line in format_curve(curve)))
    power, gpu = p.get("power", {}), p.get("gpu", {})

    def val(table: dict, key: str, unit: str) -> str:
        return f"{table[key]}{unit}" if key in table else "firmware default"

    print(f"  CPU power:     PL1 {val(power, 'pl1', ' W')}, PL2 {val(power, 'pl2', ' W')}, "
          f"PL3 {val(power, 'pl3', ' W')}")  # fmt: skip
    print(f"  GPU:           Dynamic Boost {val(gpu, 'dynamic_boost_w', ' W')}, "
          f"temp target {val(gpu, 'temp_target_c', ' °C')}")  # fmt: skip
    kb = p.get("keyboard")
    if kb:
        mode, color = kb.get("mode", "static"), kb.get("color", "#ffffff")
        print(f"  Keyboard:      {mode} {color}, speed {kb.get('speed', 'medium')}, "
              f"brightness {_fmt(kb.get('brightness'))}")  # fmt: skip
    else:
        print("  Keyboard:      unchanged")
    od = p.get("panel_overdrive")
    print(f"  Overdrive:     {'unchanged' if od is None else 'on' if od else 'off'}")
    return 0


def cmd_profile_new(args: argparse.Namespace) -> int:
    c = _client(args)
    profiles = c.config().get("profiles", [])
    if any(p["name"] == args.name for p in profiles):
        raise CliError(f"a profile named '{args.name}' already exists")
    if args.copy_from:
        source = next((p for p in profiles if p["name"] == args.copy_from), None)
        if source is None:
            raise CliError(f"there is no profile named '{args.copy_from}'")
        profile = {**source, "name": args.name}
    else:
        profile = {"name": args.name}
    _save(c, profile, None)
    return 0


def cmd_profile_rename(args: argparse.Namespace) -> int:
    _client(args).rename_profile(args.old, args.new)
    print(f"Renamed '{args.old}' to '{args.new}'.")
    return 0


def cmd_profile_restore(args: argparse.Namespace) -> int:
    _client(args).restore_profile(args.name)
    print(f"Restored '{args.name}' to its original settings.")
    return 0


def cmd_profile_delete(args: argparse.Namespace) -> int:
    _client(args).delete_profile(args.name)
    print(f"Deleted profile '{args.name}'.")
    return 0


def cmd_profile_export(args: argparse.Namespace) -> int:
    c = _client(args)
    args.profile = args.name
    data = json.dumps(_target_profile(c, args), indent=2, ensure_ascii=False) + "\n"
    if args.file in (None, "-"):
        print(data, end="")
    else:
        Path(args.file).write_text(data)
        print(f"Exported '{args.name}' to {args.file}")
    return 0


def cmd_profile_import(args: argparse.Namespace) -> int:
    c = _client(args)
    try:
        profile = json.loads(Path(args.file).read_text())
    except (OSError, json.JSONDecodeError) as e:
        raise CliError(f"can't read {args.file}: {e}") from e
    if not isinstance(profile, dict):
        raise CliError(f"{args.file} doesn't contain a profile")
    if args.name:
        profile["name"] = args.name
    _save(c, profile, c.state()["active_profile"])
    return 0


# ---- fans


def cmd_fan_show(args: argparse.Namespace) -> int:
    c = _client(args)
    p = _target_profile(c, args)
    for fan in args.fans or ("cpu", "gpu"):
        curve = p.get(f"{fan}_fan")
        print(
            f"{fan.upper()} fan in '{p['name']}': {'custom curve' if curve else 'firmware curve'}"
        )
        if curve:
            print("\n".join(format_curve(curve)))
    return 0


def cmd_fan_set(args: argparse.Namespace) -> int:
    c = _client(args)
    p = _target_profile(c, args)
    pairs = parse_curve(args.curve)
    fans = ("cpu", "gpu") if args.fan == "both" else (args.fan,)
    for fan in fans:
        p[f"{fan}_fan"] = pairs
    _save(c, p, c.state()["active_profile"])
    return 0


def cmd_fan_firmware(args: argparse.Namespace) -> int:
    c = _client(args)
    p = _target_profile(c, args)
    fans = ("cpu", "gpu") if args.fan == "both" else (args.fan,)
    for fan in fans:
        p.pop(f"{fan}_fan", None)
    _save(c, p, c.state()["active_profile"])
    return 0


# ---- power


def _apply_value(table: dict, key: str, value: str | None) -> None:
    if value is None:
        return
    if value == "default":
        table.pop(key, None)
    elif value.isdigit():
        table[key] = int(value)
    else:
        raise CliError(f"'{value}' should be a whole number or 'default'")


def cmd_power_show(args: argparse.Namespace) -> int:
    st = _client(args).state()
    ranges, defaults = st["limits"]["ranges"], st["limits"]["defaults"]
    rows = [
        ("CPU sustained (PL1)", "ppt_pl1_spl", st["power"]["pl1"], "W"),
        ("CPU short boost (PL2)", "ppt_pl2_sppt", st["power"]["pl2"], "W"),
        ("CPU fast boost (PL3)", "ppt_pl3_fppt", st["power"]["pl3"], "W"),
        ("GPU Dynamic Boost", "nv_dynamic_boost", st["gpu"]["dynamic_boost_w"], "W"),
        ("GPU temp target", "nv_temp_target", st["gpu"]["temp_target_c"], "°C"),
    ]
    for label, attr, value, unit in rows:
        if attr not in ranges:
            continue
        lo, hi = ranges[attr]
        print(f"{label:<22} {_fmt(value):>4} {unit:<3} (range {lo}–{hi}, default "
              f"{_fmt(defaults.get(attr))})")  # fmt: skip
    print(f"{'Power mode':<22} {_fmt(st['platform_profile'])} "
          f"(choices: {', '.join(st['limits']['platform_profiles'])})")  # fmt: skip
    return 0


def cmd_power_set(args: argparse.Namespace) -> int:
    c = _client(args)
    values = (args.pl1, args.pl2, args.pl3, args.boost, args.temp_target, args.mode,
              args.overdrive)  # fmt: skip
    if all(v is None for v in values):
        raise CliError("nothing to change; see fanedit power set --help")
    p = _target_profile(c, args)
    power = dict(p.get("power", {}))
    gpu = dict(p.get("gpu", {}))
    _apply_value(power, "pl1", args.pl1)
    _apply_value(power, "pl2", args.pl2)
    _apply_value(power, "pl3", args.pl3)
    _apply_value(gpu, "dynamic_boost_w", args.boost)
    _apply_value(gpu, "temp_target_c", args.temp_target)
    p["power"], p["gpu"] = power, gpu
    if args.mode is not None:
        if args.mode == "default":
            p.pop("platform_profile", None)
        else:
            p["platform_profile"] = args.mode
    if args.overdrive is not None:
        if args.overdrive == "keep":
            p.pop("panel_overdrive", None)
        else:
            p["panel_overdrive"] = args.overdrive == "on"
    _save(c, p, c.state()["active_profile"])
    return 0


# ---- battery, keyboard, auto-switch, reset


def cmd_battery(args: argparse.Namespace) -> int:
    c = _client(args)
    if args.percent is None:
        st, se = c.state(), c.sensors()
        print(f"Charge limit: {_fmt(st['battery_limit'], '%')}   "
              f"battery now: {_fmt(se['battery_percent'], '%')}")  # fmt: skip
        return 0
    c.set_battery_limit(args.percent)
    print(f"Battery will stop charging at {args.percent}%.")
    return 0


def cmd_gpu(args: argparse.Namespace) -> int:
    from faneditor.backends.base import GPU_MODE_LABELS
    from faneditor.cli import colors as c

    client = _client(args)
    if args.mode is None:
        gm = client.state().get("gpu_mode") or {}
        print(f"Graphics mode: {gm.get('mode') or 'unknown'}")
        if gm.get("pending"):
            print(c.warn(f"After the next restart: {gm['pending']}"))
        if gm.get("modes"):
            for m in gm["modes"]:
                what = GPU_MODE_LABELS[m].split(": ", 1)[1]
                print(f"  {c.paint(m.ljust(9), 'cyan')}{c.dim(what)}")
        elif gm.get("note"):
            print(c.wrap(gm["note"]))
        return 0
    client.set_gpu_mode(args.mode)
    gm = client.state().get("gpu_mode") or {}
    if gm.get("pending"):
        print(f"{args.mode.capitalize()} is set. Restart the laptop to switch.")
    else:
        print(f"Graphics mode is now {gm.get('mode', args.mode)}.")
    return 0


def cmd_screen(args: argparse.Namespace) -> int:
    from faneditor import display

    d = display.detect()
    if d is None:
        raise display.DisplayError("changing the refresh rate isn't supported on this desktop")
    panel = d.panel()
    if args.rate is None:
        rates = ", ".join(f"{r:.0f}" for r in panel.rates)
        print(f"Built-in screen ({panel.connector}): {panel.current:.0f} Hz. Available: {rates} Hz")
        print("The app can switch to 60 Hz on battery automatically (Battery page).")
        return 0
    want = args.rate if args.rate in ("max", "battery") else _hz(args.rate)
    target = display.pick(panel, want)
    if not display.same(target, panel.current):
        d.set_rate(target)
    print(f"Built-in screen: {target:.0f} Hz.")
    return 0


def _hz(text: str) -> float:
    try:
        return float(text.lower().removesuffix("hz"))
    except ValueError:
        raise CliError("give a number of Hz, max or battery") from None


def cmd_keyboard(args: argparse.Namespace) -> int:
    c = _client(args)
    p = _target_profile(c, args)
    if args.off:
        p.pop("keyboard", None)
        _save(c, p, c.state()["active_profile"])
        return 0
    kb = dict(p.get("keyboard", {}))
    if args.color is not None:
        color = args.color if args.color.startswith("#") else f"#{args.color}"
        kb["color"] = color.lower()
    for key in ("mode", "speed", "brightness"):
        if getattr(args, key) is not None:
            kb[key] = getattr(args, key)
    p["keyboard"] = kb
    _save(c, p, c.state()["active_profile"])
    return 0


def cmd_auto(args: argparse.Namespace) -> int:
    c = _client(args)
    if args.state == "off":
        auto = c.state()["auto_switch"]
        c.set_auto_switch(False, auto["on_ac"] or "", auto["on_battery"] or "")
        print("Automatic charger switching is off.")
        return 0
    if args.state is None:
        auto = c.state()["auto_switch"]
        status = "on" if auto["enabled"] else "off"
        print(f"Automatic switching is {status}: charger → {_fmt(auto['on_ac'])}, "
              f"battery → {_fmt(auto['on_battery'])}")  # fmt: skip
        return 0
    if not args.ac or not args.battery:
        raise CliError("give both profiles: fanedit auto on --ac Gaming --battery Silent")
    c.set_auto_switch(True, args.ac, args.battery)
    print(f"On charger: '{args.ac}'. On battery: '{args.battery}'.")
    return 0


def cmd_fnkey(args: argparse.Namespace) -> int:
    c = _client(args)
    link = c.state()["power_mode_link"]
    profiles = dict(link["profiles"])
    for item in args.map or []:
        mode, sep, name = item.partition("=")
        if not sep:
            raise CliError(f"'{item}' should look like MODE=PROFILE, e.g. performance=Gaming")
        profiles[mode] = name
    if args.state is None and not args.map:
        status = "on" if link["enabled"] else "off"
        print(f"Fn+F5 / power mode switches profiles: {status}")
        for mode, name in profiles.items():
            print(f"  {mode:<12} → {name}")
        return 0
    enabled = link["enabled"] if args.state is None else args.state == "on"
    c.set_power_mode_link(enabled, profiles)
    print(f"Fn+F5 switches profiles: {'on' if enabled else 'off'}")
    for mode, name in profiles.items():
        print(f"  {mode:<12} → {name}")
    return 0


def cmd_service(args: argparse.Namespace) -> int:
    from faneditor.cli import colors as c

    client = _client(args)
    if args.action == "status":
        st = client.service_status(args.name)
        state = {"masked": "stopped by Fan Editor", "not-found": "not installed"}.get(
            st["state"], st["state"]
        )
        running = c.warn("running") if st["running"] else "not running"
        print(f"{args.name}: {running} ({state})")
        return 0
    if args.action == "stop":
        print(f"Stopping {args.name}...")
        client.set_service_enabled(args.name, False)
        print(c.ok(f"{args.name} is stopped and won't start again until: "
                   f"fanedit service start {args.name}"))  # fmt: skip
    else:
        client.set_service_enabled(args.name, True)
        print(c.ok(f"{args.name} is running again."))
    return 0


def cmd_extras(args: argparse.Namespace) -> int:
    import subprocess

    from faneditor.cli import colors as c
    from faneditor.extras import EXTRAS, installed_version, status, uninstall_command

    if args.action == "list":
        for extra in EXTRAS.values():
            s = status(extra)
            label = {"missing": c.dim("not installed"),
                     "installed": c.ok(f"installed {installed_version(extra)}"),
                     "update": c.warn(f"update to {extra.version} available")}[s]  # fmt: skip
            print(f"{extra.id:<12} {label}  {extra.description}")
            if s != "missing":
                print(c.dim(f"{'':<12} open: {extra.launch}   terminal: {extra.cli} --help"))
        return 0
    extra = EXTRAS.get(args.name or "")
    if extra is None:
        raise CliError(f"choose one of: {', '.join(EXTRAS)}")
    if args.action == "uninstall":
        return subprocess.run(uninstall_command(extra), check=False).returncode
    code = _install_release(extra)
    if code == 0:
        print(c.ok(f"{extra.name} is installed. Open it with: {extra.launch}"))
    return code


def _install_release(app) -> int:
    """Download ``app``'s release, check its fingerprint, run its installer. Returns its code."""
    import shutil
    import subprocess
    import tempfile

    from faneditor.extras import download, install_command

    work = Path(tempfile.mkdtemp(prefix=f"{app.id}-"))
    try:
        print(f"Downloading {app.name} {app.version} and checking its fingerprint...")
        archive = download(app, work)
        print("Installing (you'll be asked for your password)...")
        return subprocess.run(install_command(archive, app), check=False).returncode
    finally:
        shutil.rmtree(work, ignore_errors=True)


def cmd_update(args: argparse.Namespace) -> int:
    from faneditor.cli import colors as c
    from faneditor.updates import check, current_version, self_updates, watched

    if not self_updates():
        print(c.dim("Fan Editor itself is updated by your package manager (or git)."))
    apps = watched()
    if not apps:
        return 0
    print(f"Checking GitHub for new versions of {', '.join(a.name for a in apps)}...")
    found = check(apps)  # UpdateError is reported by main() with exit code 1
    if not found:
        print(c.ok("Everything is up to date."))
        return 0
    for app in found:
        print(f"{app.name}: {current_version(app) or '?'} -> {c.ok(app.version)}")
    if args.check:
        print(c.dim("Install with: fanedit update"))
        return 0
    for app in found:
        code = _install_release(app)
        if code != 0:
            return code
        print(c.ok(f"{app.name} {app.version} is installed."))
    return 0


def cmd_reset(args: argparse.Namespace) -> int:
    _client(args).reset_to_firmware()
    print("Fans and power limits are back under firmware control.")
    return 0


# --------------------------------------------------------------------------- parser


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="fanedit",
        description="Fan Editor: fan curves, power limits, battery limit and keyboard "
        "lighting for ASUS TUF laptops. Run without a command to see the status.",
        epilog=EXAMPLES,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument(
        "--session", action="store_true", help="talk to a development daemon on the session bus"
    )
    parser.add_argument("--no-color", action="store_true", help="plain output without colours")
    parser.set_defaults(func=cmd_status, json=False, watch=False)
    sub = parser.add_subparsers(dest="command", metavar="COMMAND")

    def target(p: argparse.ArgumentParser) -> None:
        p.add_argument("--profile", "-p", metavar="NAME", help="profile to edit (default: active)")

    p = sub.add_parser("probe", help="show what this laptop supports (read-only)")
    p.add_argument("--json", metavar="FILE", help="also save the full report as JSON")
    p.set_defaults(func=cmd_probe)

    p = sub.add_parser("status", help="current profile, temperatures, fans and limits")
    p.add_argument("--json", action="store_true", help="print raw JSON")
    p.add_argument("--watch", "-w", action="store_true", help="keep refreshing")
    p.set_defaults(func=cmd_status)

    # profile
    prof = sub.add_parser("profile", help="list, switch and manage profiles")
    ps = prof.add_subparsers(dest="profile_command", required=True, metavar="ACTION")
    p = ps.add_parser("list", help="list profiles (* = active)")
    p.add_argument("--names", action="store_true", help="names only, one per line (scripts)")
    p.set_defaults(func=cmd_profile_list)
    p = ps.add_parser("set", help="apply a profile")
    p.add_argument("name")
    p.set_defaults(func=cmd_profile_set)
    p = ps.add_parser("show", help="show a profile's settings")
    p.add_argument("profile", nargs="?", metavar="NAME", help="default: active profile")
    p.set_defaults(func=cmd_profile_show)
    p = ps.add_parser("new", help="create a profile")
    p.add_argument("name")
    p.add_argument("--from", dest="copy_from", metavar="NAME", help="copy another profile")
    p.set_defaults(func=cmd_profile_new)
    p = ps.add_parser("rename", help="rename a profile")
    p.add_argument("old")
    p.add_argument("new")
    p.set_defaults(func=cmd_profile_rename)
    p = ps.add_parser("restore", help="put a built-in profile back to its original settings")
    p.add_argument("name", help="Silent, Balanced or Gaming")
    p.set_defaults(func=cmd_profile_restore)
    p = ps.add_parser("delete", help="delete a profile")
    p.add_argument("name")
    p.set_defaults(func=cmd_profile_delete)
    p = ps.add_parser("export", help="save a profile to a JSON file")
    p.add_argument("name")
    p.add_argument("file", nargs="?", help="default: print to the terminal")
    p.set_defaults(func=cmd_profile_export)
    p = ps.add_parser("import", help="add a profile from a JSON file")
    p.add_argument("file")
    p.add_argument("--name", help="save it under a different name")
    p.set_defaults(func=cmd_profile_import)

    # fan
    fan = sub.add_parser("fan", help="show or edit fan curves")
    fs = fan.add_subparsers(dest="fan_command", required=True, metavar="ACTION")
    p = fs.add_parser("show", help="show fan curves")
    p.add_argument("fans", nargs="*", choices=["cpu", "gpu"], metavar="FAN")
    target(p)
    p.set_defaults(func=cmd_fan_show)
    p = fs.add_parser(
        "set",
        help="set a fan curve",
        description="Example: fanedit fan set cpu 40:0,55:20,65:40,75:60,85:85,90:100",
    )
    p.add_argument("fan", choices=["cpu", "gpu", "both"])
    p.add_argument("curve", help="TEMP:PERCENT points, comma separated (up to 8)")
    target(p)
    p.set_defaults(func=cmd_fan_set)
    p = fs.add_parser("firmware", help="use the firmware's own curve for a fan")
    p.add_argument("fan", choices=["cpu", "gpu", "both"])
    target(p)
    p.set_defaults(func=cmd_fan_firmware)

    # power
    pw = sub.add_parser("power", help="show or set CPU/GPU power limits")
    pws = pw.add_subparsers(dest="power_command", required=True, metavar="ACTION")
    pws.add_parser("show", help="current limits and allowed ranges").set_defaults(
        func=cmd_power_show
    )
    p = pws.add_parser(
        "set",
        help="set limits in a profile",
        description="Values are whole numbers, or 'default' for the firmware default. "
        "Example: fanedit power set --pl1 45 --pl2 65 --boost 15",
    )
    p.add_argument("--pl1", metavar="W", help="CPU sustained power")
    p.add_argument("--pl2", metavar="W", help="CPU short boost power")
    p.add_argument("--pl3", metavar="W", help="CPU fast boost power")
    p.add_argument("--boost", metavar="W", help="GPU Dynamic Boost")
    p.add_argument("--temp-target", metavar="C", help="GPU temperature target")
    p.add_argument("--mode", metavar="MODE", help="power mode: quiet, balanced, performance")
    p.add_argument("--overdrive", choices=["on", "off", "keep"],
                   help="screen overdrive (less motion blur); keep = don't change it")  # fmt: skip
    target(p)
    p.set_defaults(func=cmd_power_set)

    # battery
    p = sub.add_parser("battery", help="show or set the battery charge limit")
    p.add_argument("percent", nargs="?", type=int, help="stop charging at this percent")
    p.set_defaults(func=cmd_battery)

    # graphics mode
    p = sub.add_parser(
        "gpu",
        help="show or switch graphics mode (eco, standard, ultimate)",
        description="eco turns the NVIDIA GPU off for battery life; standard uses both GPUs; "
        "ultimate uses only the NVIDIA GPU (needs a restart). Not every laptop allows this.",
    )
    p.add_argument("mode", nargs="?", choices=["eco", "standard", "ultimate"])
    p.set_defaults(func=cmd_gpu)

    # screen
    p = sub.add_parser(
        "screen",
        help="show or set the built-in screen's refresh rate",
        description="Examples: fanedit screen 60, fanedit screen max. Runs in your desktop "
        "session (GNOME, KDE or X11), not through the service.",
    )
    p.add_argument("rate", nargs="?", help="Hz, max or battery (60 Hz)")
    p.set_defaults(func=cmd_screen)

    # keyboard
    p = sub.add_parser(
        "keyboard",
        help="set keyboard lighting in a profile",
        description="Example: fanedit keyboard --color ff0000 --mode breathing --brightness 2",
    )
    p.add_argument("--color", metavar="RRGGBB")
    p.add_argument("--mode", choices=[m.value for m in KeyboardMode])
    p.add_argument("--speed", choices=[s.value for s in KeyboardSpeed])
    p.add_argument("--brightness", type=int, metavar="0-3")
    p.add_argument("--off", action="store_true", help="profile stops changing the keyboard")
    target(p)
    p.set_defaults(func=cmd_keyboard)

    # auto
    p = sub.add_parser("auto", help="switch profile when the charger is plugged in/out")
    p.add_argument("state", nargs="?", choices=["on", "off"])
    p.add_argument("--ac", metavar="PROFILE", help="profile on charger")
    p.add_argument("--battery", metavar="PROFILE", help="profile on battery")
    p.set_defaults(func=cmd_auto)

    p = sub.add_parser(
        "fnkey",
        help="let Fn+F5 (and the desktop power menu) switch profiles",
        description="Example: fanedit fnkey on --map quiet=Silent --map performance=Gaming",
    )
    p.add_argument("state", nargs="?", choices=["on", "off"])
    p.add_argument("--map", action="append", metavar="MODE=PROFILE", help="link a power mode")
    p.set_defaults(func=cmd_fnkey)

    p = sub.add_parser(
        "service",
        help="stop or start asusd / NoteBook FanControl, which fight Fan Editor",
        description="Stopping masks the service so nothing restarts it; start undoes that. "
        "Only asusd and nbfc can be managed.",
    )
    p.add_argument("action", choices=["status", "stop", "start"])
    p.add_argument("name", choices=["asusd", "nbfc"])
    p.set_defaults(func=cmd_service)

    p = sub.add_parser("extras", help="install add-on apps such as Key Editor")
    p.add_argument("action", nargs="?", default="list", choices=["list", "install", "uninstall"])
    p.add_argument("name", nargs="?", help="e.g. key-editor")
    p.set_defaults(func=cmd_extras)

    p = sub.add_parser(
        "update",
        help="check GitHub for new versions of Fan Editor and its extras, and install them",
    )
    p.add_argument("--check", action="store_true", help="only report, don't install")
    p.set_defaults(func=cmd_update)

    p = sub.add_parser("guide", help="a quick how-to for using Fan Editor from the terminal")
    p.set_defaults(func=cmd_guide)

    p = sub.add_parser(
        "completion",
        help="print a tab-completion script for bash, zsh or fish",
        description="Example: fanedit completion bash > ~/.local/share/bash-completion/"
        "completions/fanedit (the installer sets this up for you)",
    )
    p.add_argument("shell", choices=["bash", "zsh", "fish"])
    p.set_defaults(func=cmd_completion)

    p = sub.add_parser("reset", help="hand fans and power limits back to the firmware")
    p.set_defaults(func=cmd_reset)
    return parser


def main(argv: list[str] | None = None) -> int:
    from faneditor.cli import colors

    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["__complete"]:  # hidden: used by the shell completion scripts
        from faneditor.cli.completion import complete

        print("\n".join(complete(build_parser(), argv[1:], _client_or_none)))
        return 0
    args = build_parser().parse_args(argv)
    colors.setup(no_color=args.no_color)
    try:
        return args.func(args)
    except CliError as e:
        print(f"fanedit: {e}", file=sys.stderr)
        return 2
    except Exception as e:
        from faneditor.client import DaemonError
        from faneditor.display import DisplayError
        from faneditor.extras import ExtraError
        from faneditor.updates import UpdateError

        if isinstance(e, DaemonError | ExtraError | UpdateError | DisplayError):
            from faneditor.cli import colors

            colors.setup(stream=sys.stderr)
            print(f"fanedit: {colors.error('error:')} {e}", file=sys.stderr)
            return 1
        raise


if __name__ == "__main__":
    sys.exit(main())
