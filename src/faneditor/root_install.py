"""Root side of installing a release. Run through pkexec:

    pkexec /opt/fan-editor/venv/bin/python -I -m faneditor.root_install \\
        ARCHIVE SHA256 FOLDER INSTALLER

The archive was downloaded into the user's cache, where any program running as that user
could change it after the user-side check. So, as root, this copies it into a fresh folder
only root can write to, checks the SHA-256 of *that copy*, unpacks it safely and runs the
installer from there. Nothing in the user's folders is ever run as root.
"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
from collections.abc import Callable
from pathlib import Path

# "<app>-<version>": the top folder inside every release archive.
VERSION_PATTERN = r"\d+(?:\.\d+){1,3}(?:(?:a|b|rc|\.dev|\.post)\d+)?"
FOLDER_RE = re.compile(rf"[a-z][a-z0-9-]*-{VERSION_PATTERN}")
INSTALLERS = ("scripts/install.sh", "scripts/install-dev.sh")


class InstallError(Exception):
    """Refused or failed. The message is safe to show."""


def check_args(archive: str, sha256: str, folder: str, installer: str) -> None:
    if not re.fullmatch(r"[0-9a-f]{64}", sha256):
        raise InstallError("invalid fingerprint")
    if not FOLDER_RE.fullmatch(folder):
        raise InstallError(f"invalid release folder name {folder!r}")
    if installer not in INSTALLERS:
        raise InstallError(f"unexpected installer {installer!r}")
    if not archive.endswith(".tar.gz") or not Path(archive).is_absolute():
        raise InstallError("the archive must be an absolute path to a .tar.gz file")


def copy_verified(archive: Path, dest: Path, sha256: str) -> Path:
    """Copy ``archive`` into ``dest`` (not following links), then check the copy."""
    target = dest / "release.tar.gz"
    h = hashlib.sha256()
    fd = os.open(archive, os.O_RDONLY | os.O_NOFOLLOW)
    with os.fdopen(fd, "rb") as src, target.open("wb") as out:
        for chunk in iter(lambda: src.read(1 << 16), b""):
            h.update(chunk)
            out.write(chunk)
    # The hash was taken from exactly the bytes written to our copy.
    if h.hexdigest() != sha256:
        raise InstallError("the download doesn't match its fingerprint, so it was not installed")
    return target


def install(
    archive: str,
    sha256: str,
    folder: str,
    installer: str,
    run: Callable[[list[str], Path], int] | None = None,
    require_root: bool = True,
) -> int:
    check_args(archive, sha256, folder, installer)
    if require_root and os.geteuid() != 0:
        raise InstallError("must run as root (through pkexec)")
    work = Path(tempfile.mkdtemp(prefix="fan-editor-install-"))  # mode 0700, owned by us
    try:
        copy = copy_verified(Path(archive), work, sha256)
        with tarfile.open(copy) as tar:
            tar.extractall(work / "src", filter="data")
        script = work / "src" / folder / installer
        if not script.is_file():
            raise InstallError("the download has no installer")
        runner = run or (lambda cmd, cwd: subprocess.run(cmd, cwd=cwd, check=False).returncode)
        return runner(["/bin/bash", str(script)], script.parent.parent)
    except (OSError, tarfile.TarError) as e:
        raise InstallError(f"couldn't install: {e}") from e
    finally:
        shutil.rmtree(work, ignore_errors=True)


def command(archive: Path, sha256: str, folder: str, installer: str) -> list[str]:
    """The pkexec command line the (unprivileged) app runs."""
    return [
        "pkexec", sys.executable, "-I", "-m", "faneditor.root_install",
        str(archive), sha256, folder, installer,
    ]  # fmt: skip


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 4:
        print("usage: root_install ARCHIVE SHA256 FOLDER INSTALLER", file=sys.stderr)
        return 2
    try:
        archive, sha256, folder, installer = args
        return install(archive, sha256, folder, installer)
    except InstallError as e:
        print(f"Fan Editor: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
