from __future__ import annotations

import hashlib
import io
import tarfile
from dataclasses import replace
from pathlib import Path

import pytest

from faneditor import extras
from faneditor.extras import EXTRAS, ExtraError, download, install_command, status


def make_archive(path: Path, files: dict[str, bytes]) -> str:
    with tarfile.open(path, "w:gz") as tar:
        for name, data in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            info.mode = 0o755
            tar.addfile(info, io.BytesIO(data))
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.fixture
def extra(tmp_path):
    return replace(EXTRAS["key-editor"], prefix=tmp_path / "opt")


def fake_fetch(monkeypatch, archive: Path):
    """Pretend GitHub serves ``archive``."""
    monkeypatch.setattr(extras.shutil, "which", lambda _: None)

    class Resp(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    monkeypatch.setattr(extras.urllib.request, "urlopen",
                        lambda url, timeout: Resp(archive.read_bytes()))  # fmt: skip


def test_pinned_release_details():
    e = EXTRAS["key-editor"]
    assert e.url == (
        "https://github.com/Zorks00/key-editor/releases/download/v0.1.7/key-editor-0.1.7.tar.gz"
    )
    assert len(e.sha256) == 64


def test_download_verifies_fingerprint(tmp_path, monkeypatch, extra):
    good = tmp_path / "good.tar.gz"
    sha = make_archive(good, {"key-editor-0.1.7/scripts/install.sh": b"#!/bin/sh\n"})
    fake_fetch(monkeypatch, good)
    pinned = replace(extra, sha256=sha)
    path = download(pinned, tmp_path / "dl")
    assert path.read_bytes() == good.read_bytes()
    cmd = install_command(path, pinned)
    assert cmd[0] == "pkexec" and cmd[3:5] == ["-m", "faneditor.root_install"]
    assert cmd[5:] == [str(path), sha, "key-editor-0.1.7", "scripts/install.sh"]

    with pytest.raises(ExtraError, match="doesn't match its fingerprint"):
        download(replace(extra, sha256="0" * 64), tmp_path / "dl2")
    assert not (tmp_path / "dl2" / extra.asset).exists()  # a bad download is deleted


def test_status(extra):
    assert status(extra) == "missing"
    extra.prefix.mkdir()
    (extra.prefix / "VERSION").write_text("0.0.9\n")
    assert status(extra) == "update"
    (extra.prefix / "VERSION").write_text(extra.version)
    assert status(extra) == "installed"
