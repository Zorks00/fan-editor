"""Graphics mode (Eco / Standard / Ultimate): sysfs, safety checks, controller, CLI, window."""

from __future__ import annotations

import os

import pytest
from conftest import write

from faneditor.backends.base import BackendError, UnsupportedError
from faneditor.backends.linux_asus import NO_GPU_SWITCH_NOTE, LinuxAsusBackend
from faneditor.backends.mock import MockBackend
from faneditor.daemon.controller import Controller, ControllerError

ATTRS = "sys/class/firmware-attributes/asus-armoury/attributes"
NVIDIA = "sys/bus/pci/devices/0000:01:00.0"
NVIDIA_AUDIO = "sys/bus/pci/devices/0000:01:00.1"


def read(root, rel):
    return (root / rel).read_text().strip()


def switchable(root, mux=1, dgpu=0, legacy=False):
    """Turn the fake A15 into a laptop whose firmware lets Linux switch graphics mode."""
    write(root / "sys/bus/pci/devices/0000:05:00.0/vendor", "0x1002")  # AMD iGPU visible
    write(root / "sys/bus/pci/devices/0000:05:00.0/class", "0x030000")
    if legacy:
        base = root / "sys/devices/platform/asus-nb-wmi"
        write(base / "gpu_mux_mode", mux)
        write(base / "dgpu_disable", dgpu)
    else:
        write(root / ATTRS / "gpu_mux_mode/current_value", mux)
        write(root / ATTRS / "dgpu_disable/current_value", dgpu)
    for dev in (NVIDIA, NVIDIA_AUDIO):
        write(root / dev / "driver/unbind", "")
        write(root / dev / "remove", "")
    write(root / NVIDIA_AUDIO / "vendor", "0x10de")
    write(root / NVIDIA_AUDIO / "class", "0x040300")
    write(root / "sys/bus/pci/rescan", "")
    return root


@pytest.fixture
def be(tuf_root, no_gpu_runner):
    return LinuxAsusBackend(switchable(tuf_root), run=no_gpu_runner)


def test_laptop_without_switch_explains_and_refuses(tuf_root, no_gpu_runner):
    # The FA507NVR: only the NVIDIA GPU is visible and the firmware offers no switch.
    be = LinuxAsusBackend(tuf_root, run=no_gpu_runner)
    info = be.get_gpu_mode()
    assert (info.mode, info.modes, info.pending) == ("ultimate", (), None)
    assert info.note == NO_GPU_SWITCH_NOTE
    with pytest.raises(UnsupportedError, match="BIOS"):
        be.set_gpu_mode("eco")


def test_switchable_laptop_starts_in_standard(be):
    info = be.get_gpu_mode()
    assert (info.mode, info.modes, info.pending) == ("standard", ("eco", "standard", "ultimate"),
                                                     None)  # fmt: skip


def test_ultimate_waits_for_restart_and_can_be_cancelled(be, tuf_root):
    be.set_gpu_mode("ultimate")
    assert read(tuf_root, f"{ATTRS}/gpu_mux_mode/current_value") == "0"
    info = be.get_gpu_mode()
    assert (info.mode, info.pending) == ("standard", "ultimate")
    be.set_gpu_mode("standard")  # changed my mind before restarting
    assert read(tuf_root, f"{ATTRS}/gpu_mux_mode/current_value") == "1"
    assert be.get_gpu_mode().pending is None


def test_eco_is_refused_while_a_program_uses_the_gpu(be, tuf_root):
    write(tuf_root / "proc/4242/comm", "steam")
    (tuf_root / "proc/4242/fd").mkdir()
    os.symlink("/dev/nvidia0", tuf_root / "proc/4242/fd/7")
    write(tuf_root / NVIDIA / "drm/card1/dev", "226:1")
    write(tuf_root / "proc/4300/comm", "gnome-shell")
    (tuf_root / "proc/4300/fd").mkdir()
    os.symlink("/dev/dri/card1", tuf_root / "proc/4300/fd/3")
    os.symlink("/dev/dri/card0", tuf_root / "proc/4300/fd/4")  # the AMD one: fine
    with pytest.raises(BackendError, match="gnome-shell, steam"):
        be.set_gpu_mode("eco")
    assert read(tuf_root, f"{ATTRS}/dgpu_disable/current_value") == "0"  # nothing changed
    assert read(tuf_root, f"{NVIDIA}/remove") == ""


def test_eco_detaches_the_card_then_powers_it_off(be, tuf_root):
    be.set_gpu_mode("eco")
    for dev in (NVIDIA, NVIDIA_AUDIO):
        assert read(tuf_root, f"{dev}/driver/unbind") == dev.rsplit("/", 1)[1]
        assert read(tuf_root, f"{dev}/remove") == "1"
    assert read(tuf_root, f"{ATTRS}/dgpu_disable/current_value") == "1"
    assert be.get_gpu_mode().mode == "eco"

    with pytest.raises(BackendError, match="switch to Standard first"):
        be.set_gpu_mode("ultimate")
    be.set_gpu_mode("standard")
    assert read(tuf_root, f"{ATTRS}/dgpu_disable/current_value") == "0"
    assert read(tuf_root, "sys/bus/pci/rescan") == "1"  # the card comes back
    assert be.get_gpu_mode().mode == "standard"


def test_eco_is_refused_while_ultimate_is_set(tuf_root, no_gpu_runner):
    be = LinuxAsusBackend(switchable(tuf_root, mux=0), run=no_gpu_runner)
    assert be.get_gpu_mode().pending == "ultimate"
    with pytest.raises(BackendError, match="restart, then choose Eco"):
        be.set_gpu_mode("eco")


def test_running_in_ultimate(tuf_root, no_gpu_runner):
    root = switchable(tuf_root, mux=0)
    (root / "sys/bus/pci/devices/0000:05:00.0/class").unlink()  # iGPU hidden by the MUX
    info = LinuxAsusBackend(root, run=no_gpu_runner).get_gpu_mode()
    assert (info.mode, info.pending) == ("ultimate", None)


def test_legacy_attribute_paths(tmp_path, no_gpu_runner):
    from conftest import make_tuf_a15

    root = make_tuf_a15(tmp_path)
    import shutil

    shutil.rmtree(root / "sys/class/firmware-attributes")
    switchable(root, legacy=True)
    be = LinuxAsusBackend(root, run=no_gpu_runner)
    assert be.get_gpu_mode().modes == ("eco", "standard", "ultimate")
    be.set_gpu_mode("ultimate")
    assert read(root, "sys/devices/platform/asus-nb-wmi/gpu_mux_mode") == "0"


# --------------------------------------------------------------------------- controller


def test_controller_switches_and_reports(tmp_path):
    mock = MockBackend()
    c = Controller(mock, tmp_path / "config.toml")
    alerts = []
    c.listeners.append(lambda kind, data: alerts.append(data) if kind == "alert" else None)
    c.set_gpu_mode("ultimate")
    gm = c.state()["gpu_mode"]
    assert (gm["mode"], gm["pending"]) == ("standard", "ultimate")
    assert any("Restart the laptop" in a["message"] for a in alerts)
    mock.restart()
    assert c.state()["gpu_mode"]["mode"] == "ultimate"
    with pytest.raises(ControllerError, match="restart, then choose Eco"):
        c.set_gpu_mode("eco")
    with pytest.raises(ControllerError, match="must be one of"):
        c.set_gpu_mode("turbo")


def test_dbus_method_needs_permission():
    from faneditor.daemon.dbus_service import METHODS, introspection_xml

    assert METHODS["SetGpuMode"].needs_auth and METHODS["SetGpuMode"].in_sig == "s"
    assert 'name="SetGpuMode"' in introspection_xml()


# --------------------------------------------------------------------------- CLI


def test_cli_gpu(tmp_path, monkeypatch, capsys):
    from test_cli import InProcessClient

    from faneditor.cli import main as cli

    c = Controller(MockBackend(), tmp_path / "config.toml")
    monkeypatch.setattr(cli, "client_factory", lambda: InProcessClient(c))
    assert cli.main(["--no-color", "gpu"]) == 0
    out = capsys.readouterr().out
    assert "Graphics mode: standard" in out and "eco" in out and "ultimate" in out
    assert cli.main(["--no-color", "gpu", "eco"]) == 0
    assert "now eco" in capsys.readouterr().out
    assert cli.main(["--no-color", "gpu", "ultimate"]) == 1
    assert "switch to Standard first" in capsys.readouterr().err
    assert cli.main(["--no-color", "gpu", "standard"]) == 0
    assert cli.main(["--no-color", "gpu", "ultimate"]) == 0
    assert "Restart the laptop" in capsys.readouterr().out
    assert cli.main(["--no-color", "status"]) == 0
    assert "standard, ultimate after restart" in capsys.readouterr().out


# --------------------------------------------------------------------------- window

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
QtWidgets = pytest.importorskip("PySide6.QtWidgets", exc_type=ImportError)


def test_window_graphics_section(tmp_path, monkeypatch):
    from PySide6.QtWidgets import QApplication, QMessageBox

    from faneditor.gui import compact as compact_mod
    from faneditor.gui import dialogs
    from faneditor.gui.compact import CompactWindow
    from faneditor.gui.connection import DemoConnection
    from faneditor.gui.pages import PowerPage
    from faneditor.gui.window import MainWindow

    QApplication.instance() or QApplication([])
    shown = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: shown.append(a[2]))
    answers = [True, False, True]  # Yes (then refused), No, Yes
    monkeypatch.setattr(dialogs, "confirm", lambda *a, **k: answers.pop(0))
    monkeypatch.setattr(compact_mod.dialogs, "confirm", dialogs.confirm)
    conn = DemoConnection(tmp_path / "config.toml")
    conn.timer.stop()
    win = MainWindow(conn)
    w = CompactWindow(conn, win)
    assert w.gpu_frame.isVisibleTo(w)
    buttons = {b.property("gpu_mode"): b for b in w.gpu_modes.buttons()}
    assert buttons["standard"].isChecked()

    buttons["eco"].click()
    assert conn.controller.backend.state.gpu_mode == "eco"
    assert buttons["eco"].isChecked() and "off" in w.gpu_hint.text()

    buttons["ultimate"].click()  # refused by the firmware rule: Eco must end first
    assert "switch to Standard first" in shown[-1]
    buttons["standard"].click()
    buttons["ultimate"].click()  # confirm answers No
    assert conn.controller.backend.state.gpu_mux_after == "standard"
    buttons["ultimate"].click()  # confirm answers Yes
    assert "Restart the laptop to switch to Ultimate" in w.gpu_hint.text()

    page = next(p for p in win.pages if isinstance(p, PowerPage))
    page.on_state(conn.state())
    assert "Ultimate</b> after the next restart" in page.gpu_now.text()
    w.really_quit = win.really_quit = True
    w.close()
    win.close()


def test_window_hides_graphics_when_laptop_cannot_switch(tmp_path):
    from PySide6.QtWidgets import QApplication

    from faneditor.backends.base import GpuModeInfo
    from faneditor.gui.compact import CompactWindow
    from faneditor.gui.connection import DemoConnection
    from faneditor.gui.pages import PowerPage
    from faneditor.gui.window import MainWindow

    QApplication.instance() or QApplication([])
    conn = DemoConnection(tmp_path / "config.toml")
    conn.timer.stop()
    conn.controller.backend.get_gpu_mode = lambda: GpuModeInfo("ultimate", (), None, "Use BIOS")
    win = MainWindow(conn)
    w = CompactWindow(conn, win)
    assert not w.gpu_frame.isVisibleTo(w)
    page = next(p for p in win.pages if isinstance(p, PowerPage))
    page.on_state(conn.state())
    assert page.gpu_note.text() == "Use BIOS"
    assert not any(b.isVisibleTo(page) for b in page.gpu_buttons.values())
    w.really_quit = win.really_quit = True
