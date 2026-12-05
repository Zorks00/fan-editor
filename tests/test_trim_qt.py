"""scripts/trim_qt.py: what is kept, what is removed, and the fallback when Qt breaks."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

SPEC = importlib.util.spec_from_file_location(
    "trim_qt", Path(__file__).parent.parent / "scripts" / "trim_qt.py"
)
trim_qt = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(trim_qt)


def touch(path: Path, executable: bool = False) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x" * 10)
    if executable:
        path.chmod(0o755)


@pytest.fixture
def venv(tmp_path):
    ps = tmp_path / "lib64/python3.15/site-packages/PySide6"
    for name in (
        "libQt6Core.so.6",
        "libQt6Widgets.so.6",
        "libQt6DBus.so.6",
        "libQt6Test.so.6",
        "libQt6Quick.so.6",
        "libQt6Qml.so.6",
        "libQt6Designer.so.6",
        "libicudata.so.73",
    ):
        touch(ps / "Qt/lib" / name)  # fmt: skip
    for name in ("QtCore.abi3.so", "QtWidgets.pyi", "QtQuick.abi3.so", "QtQml.pyi"):
        touch(ps / name)
    touch(ps / "libpyside6.abi3.so.6.12", executable=True)  # must survive
    touch(ps / "designer", executable=True)
    touch(ps / "__init__.py")
    for d in ("Qt/qml/QtQuick/x", "Qt/translations/qt_de.qm", "include/x.h"):
        touch(ps / d)
    for d in (
        "platforms/libqwayland.so",
        "imageformats/libqsvg.so",
        "sqldrivers/libqsqlite.so",
        "qmltooling/libqmldbg.so",
    ):
        touch(ps / "Qt/plugins" / d)  # fmt: skip
    return tmp_path


def names(root: Path) -> set[str]:
    return {str(p.relative_to(root)) for p in root.rglob("*") if p.is_file()}


def test_trim_keeps_what_the_app_needs(venv, monkeypatch):
    monkeypatch.setattr(trim_qt.shutil, "which", lambda _name: None)  # no ldd check
    ps = trim_qt.find_pyside(venv)
    trim_qt.trim(ps)
    left = names(ps)
    for kept in (
        "Qt/lib/libQt6Core.so.6",
        "Qt/lib/libQt6Widgets.so.6",
        "Qt/lib/libQt6DBus.so.6",
        "Qt/lib/libQt6Test.so.6",
        "Qt/lib/libicudata.so.73",
        "QtCore.abi3.so",
        "QtWidgets.pyi",
        "libpyside6.abi3.so.6.12",
        "__init__.py",
        "Qt/plugins/platforms/libqwayland.so",
        "Qt/plugins/imageformats/libqsvg.so",
    ):
        assert kept in left, kept  # fmt: skip
    for gone in (
        "Qt/lib/libQt6Quick.so.6",
        "Qt/lib/libQt6Qml.so.6",
        "Qt/lib/libQt6Designer.so.6",
        "QtQuick.abi3.so",
        "QtQml.pyi",
        "designer",
        "include/x.h",
        "Qt/plugins/sqldrivers/libqsqlite.so",
        "Qt/plugins/qmltooling/libqmldbg.so",
    ):
        assert gone not in left, gone  # fmt: skip
    assert not (ps / "Qt/qml").exists() and not (ps / "Qt/translations").exists()


def test_main_reports_failure_so_the_installer_restores_qt(venv, monkeypatch, capsys):
    monkeypatch.setattr(trim_qt.shutil, "which", lambda _name: None)
    monkeypatch.setattr(trim_qt, "smoke_test", lambda python: False)
    assert trim_qt.main([str(venv)]) == 1
    assert "check failed" in capsys.readouterr().err
    monkeypatch.setattr(trim_qt, "smoke_test", lambda python: True)
    assert trim_qt.main([str(venv)]) == 0
    assert trim_qt.main([]) == 2


def test_no_pyside_in_venv(tmp_path):
    with pytest.raises(SystemExit, match="no PySide6"):
        trim_qt.find_pyside(tmp_path)
