"""The root side of installing: re-check the archive on a private copy, unpack safely, run."""

from __future__ import annotations

import hashlib
import io
import os
import tarfile
from pathlib import Path

import pytest

from faneditor import root_install
from faneditor.root_install import InstallError, check_args, install


def make_archive(path: Path, files: dict[str, bytes], links: dict[str, str] | None = None) -> str:
    with tarfile.open(path, "w:gz") as tar:
        for name, data in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            info.mode = 0o755
            tar.addfile(info, io.BytesIO(data))
        for name, target in (links or {}).items():
            info = tarfile.TarInfo(name)
            info.type = tarfile.SYMTYPE
            info.linkname = target
            tar.addfile(info)
    return hashlib.sha256(path.read_bytes()).hexdigest()


GOOD = {"key-editor-0.2.0/scripts/install.sh": b"#!/bin/bash\necho hi\n"}


def run_install(archive: Path, sha: str, folder="key-editor-0.2.0", installer="scripts/install.sh"):
    ran = []

    def run(cmd, cwd):
        script = Path(cmd[1])
        ran.append((cmd, cwd, script.read_bytes(), oct(script.parents[3].stat().st_mode & 0o777)))
        return 0

    code = install(str(archive), sha, folder, installer, run=run, require_root=False)
    return code, ran


def test_installs_from_private_verified_copy(tmp_path):
    archive = tmp_path / "key-editor-0.2.0.tar.gz"
    sha = make_archive(archive, GOOD)
    code, ran = run_install(archive, sha)
    assert code == 0
    cmd, cwd, content, mode = ran[0]
    assert cmd[0] == "/bin/bash" and content == GOOD["key-editor-0.2.0/scripts/install.sh"]
    assert not str(cwd).startswith(str(tmp_path))  # never runs from the user's folder
    assert mode == "0o700"  # the work folder is private
    assert not Path(cmd[1]).exists()  # cleaned up afterwards


def test_tampered_archive_is_refused(tmp_path):
    archive = tmp_path / "key-editor-0.2.0.tar.gz"
    sha = make_archive(archive, GOOD)
    make_archive(archive, {"key-editor-0.2.0/scripts/install.sh": b"#!/bin/bash\nevil\n"})
    with pytest.raises(InstallError, match="doesn't match its fingerprint"):
        run_install(archive, sha)


def test_symlinked_archive_is_refused(tmp_path):
    real = tmp_path / "real.tar.gz"
    sha = make_archive(real, GOOD)
    link = tmp_path / "key-editor-0.2.0.tar.gz"
    link.symlink_to(real)
    with pytest.raises(InstallError, match="couldn't install"):
        run_install(link, sha)


def test_unsafe_archive_contents_are_refused(tmp_path):
    for i, (files, links) in enumerate(
        [
            ({"../escape.sh": b"x"}, None),
            ({}, {"key-editor-0.2.0/scripts/install.sh": "/etc/passwd"}),
        ]
    ):
        archive = tmp_path / f"bad{i}.tar.gz"
        sha = make_archive(archive, files, links)
        with pytest.raises(InstallError):
            run_install(archive, sha)
    assert not (tmp_path / "escape.sh").exists()


def test_missing_installer(tmp_path):
    archive = tmp_path / "key-editor-0.2.0.tar.gz"
    sha = make_archive(archive, {"key-editor-0.2.0/README.md": b"hi"})
    with pytest.raises(InstallError, match="no installer"):
        run_install(archive, sha)


@pytest.mark.parametrize(
    ("archive", "sha", "folder", "installer", "message"),
    [
        ("/c/a.tar.gz", "xyz", "key-editor-0.2.0", "scripts/install.sh", "fingerprint"),
        ("/c/a.tar.gz", "a" * 64, "../../etc", "scripts/install.sh", "folder"),
        ("/c/a.tar.gz", "a" * 64, "key-editor-0.2.0; rm -rf /", "scripts/install.sh", "folder"),
        ("/c/a.tar.gz", "a" * 64, "key-editor-latest", "scripts/install.sh", "folder"),
        ("/c/a.tar.gz", "a" * 64, "key-editor-0.2.0", "../../bin/sh", "installer"),
        ("relative.tar.gz", "a" * 64, "key-editor-0.2.0", "scripts/install.sh", "absolute"),
        ("/c/a.zip", "a" * 64, "key-editor-0.2.0", "scripts/install.sh", "absolute"),
    ],
)
def test_bad_arguments_are_refused(archive, sha, folder, installer, message):
    with pytest.raises(InstallError, match=message):
        check_args(archive, sha, folder, installer)


@pytest.mark.parametrize("folder", ["fan-editor-0.1.0.dev0", "key-editor-0.1.3", "x-1.0rc2"])
def test_real_folder_names_are_accepted(folder):
    check_args("/c/a.tar.gz", "a" * 64, folder, "scripts/install-dev.sh")


def test_main_needs_root_and_four_arguments(capsys):
    assert root_install.main([]) == 2
    if os.geteuid() != 0:
        assert root_install.main(["/c/a.tar.gz", "a" * 64, "key-editor-0.2.0",
                                  "scripts/install.sh"]) == 1  # fmt: skip
        assert "must run as root" in capsys.readouterr().err


def test_command_uses_isolated_python(tmp_path):
    cmd = root_install.command(tmp_path / "a.tar.gz", "a" * 64, "key-editor-0.2.0",
                               "scripts/install.sh")  # fmt: skip
    assert cmd[:5] == ["pkexec", root_install.sys.executable, "-I", "-m",
                       "faneditor.root_install"]  # fmt: skip
