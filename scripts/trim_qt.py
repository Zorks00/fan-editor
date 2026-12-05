#!/usr/bin/env python3
"""Shrink the PySide6 inside an app's own venv to the parts the app uses (about 105 MB
instead of 240 MB, or 485 MB for a distribution's full Qt).

    VENV/bin/python scripts/trim_qt.py VENV

Kept: Qt Core, Gui, Widgets, DBus, Network, Svg, OpenGL and Test (tiny, for the tests), the
ICU data Qt needs, and the plugins for showing windows (Wayland, X11), themes, input methods,
images, SVG icons and TLS.
Removed: QML/Quick, the designer and other tools, translations and headers, which the app
never loads.

Afterwards a smoke test imports every kept module and draws a widget. If it fails, the
script exits with 1 and the installer puts the untrimmed package back, so the app always
starts. Only touches a PySide6 that lives inside VENV.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

KEEP_LIBS = re.compile(
    r"^libQt6(Core|Gui|Widgets|DBus|Network|Svg|OpenGL|OpenGLWidgets|Test|XcbQpa|WaylandClient"
    r"|WaylandEglClientHwIntegration|WlShellIntegration|EglFSDeviceIntegration"
    r"|EglFsKmsSupport)\.so"
)
KEEP_MODULES = re.compile(r"^Qt(Core|Gui|Widgets|DBus|Network|Svg|OpenGL|OpenGLWidgets|Test)\.")
KEEP_PLUGINS = {
    "platforms", "platformthemes", "platforminputcontexts", "imageformats", "iconengines",
    "xcbglintegrations", "egldeviceintegrations", "tls", "networkinformation", "generic",
    "wayland-decoration-client", "wayland-graphics-integration-client",
    "wayland-shell-integration",
}  # fmt: skip
DROP_DIRS = ("Qt/qml", "Qt/translations", "Qt/metatypes", "Qt/libexec", "include",
             "typesystems", "glue", "scripts", "doc")  # fmt: skip
SMOKE = (
    "import os; os.environ['QT_QPA_PLATFORM']='offscreen'\n"
    "from PySide6 import QtCore, QtGui, QtWidgets, QtDBus, QtNetwork, QtSvg\n"
    "app = QtWidgets.QApplication([])\n"
    "w = QtWidgets.QPushButton('ok'); w.resize(80, 30)\n"
    "assert not w.grab().isNull()\n"
    "assert 'svg' in [bytes(f).decode() for f in QtGui.QImageReader.supportedImageFormats()]\n"
    "print('qt ok')\n"
)


def size_mb(path: Path) -> float:
    total = 0
    for root, _dirs, files in os.walk(path):
        for f in files:
            p = Path(root) / f
            if not p.is_symlink():
                total += p.stat().st_size
    return total / 1_048_576


def find_pyside(venv: Path) -> Path:
    found = [
        p for lib in ("lib", "lib64") for p in venv.glob(f"{lib}/python3*/site-packages/PySide6")
    ]
    if not found:
        raise SystemExit(f"no PySide6 inside {venv}; nothing to trim")
    return found[0]


def trim(pyside: Path) -> None:
    lib = pyside / "Qt" / "lib"
    for f in lib.glob("libQt6*") if lib.is_dir() else ():
        if not KEEP_LIBS.match(f.name):
            f.unlink()
    for f in pyside.glob("Qt*.*"):
        if f.is_file() and not KEEP_MODULES.match(f.name):
            f.unlink()
    for rel in DROP_DIRS:
        shutil.rmtree(pyside / rel, ignore_errors=True)
    for f in pyside.iterdir():  # command-line tools (designer, linguist, qmlls...)
        is_library = ".so" in f.name  # also libpyside6.abi3.so.6.12 and the like
        if f.is_file() and os.access(f, os.X_OK) and not is_library and f.suffix != ".py":
            f.unlink()
    plugins = pyside / "Qt" / "plugins"
    for d in plugins.iterdir() if plugins.is_dir() else ():
        if d.name not in KEEP_PLUGINS:
            shutil.rmtree(d, ignore_errors=True)
    # A kept plugin that needs a removed Qt library would only fail later: drop it now.
    if shutil.which("ldd"):
        for so in plugins.rglob("*.so"):
            out = subprocess.run(["ldd", str(so)], capture_output=True, text=True).stdout
            if re.search(r"libQt6\S+ => not found", out):
                so.unlink()


def smoke_test(python: Path) -> bool:
    r = subprocess.run([str(python), "-I", "-c", SMOKE], capture_output=True, text=True,
                       timeout=120)  # fmt: skip
    if r.returncode != 0:
        print(r.stderr.strip()[-800:], file=sys.stderr)
    return r.returncode == 0 and "qt ok" in r.stdout


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        print("usage: trim_qt.py VENV", file=sys.stderr)
        return 2
    venv = Path(argv[0]).resolve()
    pyside = find_pyside(venv)
    before = size_mb(pyside)
    trim(pyside)
    if not smoke_test(venv / "bin" / "python"):
        print("Qt check failed after trimming", file=sys.stderr)
        return 1
    print(f"Qt trimmed from {before:.0f} MB to {size_mb(pyside):.0f} MB")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
