"""`fanedit guide`: a quick how-to that works without a browser."""

from __future__ import annotations

from faneditor.cli import colors as c

SECTIONS: list[tuple[str, list[tuple[str, str]]]] = [
    (
        "First steps",
        [
            ("fanedit", "see the status: profile, temperatures, fans, limits"),
            ("fanedit profile list", "your profiles (* marks the active one)"),
            ("fanedit profile set Gaming", "switch profile (try Silent, Balanced, Gaming)"),
            ("fanedit status --watch", "live view, refreshed every 2 s (Ctrl+C to stop)"),
        ],
    ),
    (
        "Fan curves",
        [
            ("fanedit fan show", "the active profile's curves"),
            ("fanedit fan set cpu 45:0,60:30,75:60,85:90", "temperature:percent points"),
            ("fanedit fan set both 40:10,90:100 -p Gaming", "edit another profile with -p"),
            ("fanedit fan firmware gpu", "let the laptop's own curve run the GPU fan"),
        ],
    ),
    (
        "Power",
        [
            ("fanedit power show", "current limits, allowed ranges and defaults"),
            ("fanedit power set --pl1 45 --pl2 65", "CPU sustained and short boost (W)"),
            ("fanedit power set --boost 15", "GPU Dynamic Boost (W)"),
            ("fanedit power set --mode quiet", "quiet, balanced or performance"),
            ("fanedit power set --overdrive on", "screen overdrive: less motion blur"),
            ("fanedit power set --pl1 default", "back to the factory value"),
            ("fanedit gpu", "graphics mode; fanedit gpu eco saves battery"),
        ],
    ),
    (
        "Battery, keyboard and switching",
        [
            ("fanedit battery 80", "stop charging at 80% (battery lasts longer)"),
            ("fanedit screen 60", "refresh rate of the built-in screen (or max)"),
            ("fanedit keyboard --color ff2a6d --brightness 2", "colour (hex) and 0-3 brightness"),
            ("fanedit keyboard --mode breathing --speed slow", "static, breathing, color_cycle"),
            ("fanedit auto on --ac Gaming --battery Silent", "switch on charger plug/unplug"),
            ("fanedit fnkey on", "Fn+F5 switches profiles"),
        ],
    ),
    (
        "Profiles",
        [
            ("fanedit profile new Work --from Silent", "copy a profile"),
            ("fanedit profile show Work", "everything a profile sets"),
            ("fanedit profile restore Silent", "built-in profile back to its original"),
            ("fanedit profile export Gaming gaming.json", "share a profile"),
            ("fanedit profile import gaming.json", "add a shared profile"),
        ],
    ),
    (
        "Problems",
        [
            ("fanedit service stop asusd", "stop asusd if it undoes your settings"),
            ("fanedit service start asusd", "turn it back on"),
            ("fanedit reset", "give fans and power back to the firmware"),
            ("fanedit probe", "what this laptop supports (for bug reports)"),
        ],
    ),
    (
        "Updates and extras",
        [
            ("fanedit update --check", "is there a new version? (Fan Editor and extras)"),
            ("fanedit update", "download, check and install new versions"),
            ("fanedit extras", "add-on apps and whether they're installed"),
            ("fanedit extras install key-editor", "remap keys and make macros"),
        ],
    ),
]


def render() -> str:
    width = max(len(cmd) for _, rows in SECTIONS for cmd, _ in rows) + 2
    out = [c.bold("Fan Editor from the terminal"), ""]
    for title, rows in SECTIONS:
        out.append(c.bold(title))
        for cmd, what in rows:
            out.append(f"  {c.paint(cmd.ljust(width), 'cyan')}{c.dim(what)}")
        out.append("")
    return "\n".join(out).rstrip("\n") + "\n"


def show() -> int:
    # Printed straight into the terminal (no pager): scroll up to see the top, and the prompt
    # comes back at once. A pager like less looked frozen to people who didn't know "q".
    print(render(), end="")
    return 0
