"""Extras: separate apps (in their own repos) that Fan Editor can install with one button.

Safety: each extra is pinned to one exact release file and its SHA-256 fingerprint. The file is
downloaded as the user (so a private repo works through the user's ``gh`` login) and checked
against the fingerprint. Then ``pkexec`` (which asks for the password) runs
``faneditor.root_install``, which copies the file somewhere only root can write, checks the
fingerprint again on that copy, unpacks it safely and runs its installer. Nothing else from the
internet is ever run.
"""

from __future__ import annotations

import hashlib
import shutil
import subprocess
import urllib.request
from dataclasses import dataclass
from pathlib import Path


class ExtraError(Exception):
    """Something went wrong installing an extra. The message is safe to show."""


@dataclass(frozen=True)
class Extra:
    id: str
    name: str
    description: str
    repo: str  # "owner/name" on GitHub
    version: str
    asset: str  # release file name
    sha256: str  # fingerprint of that exact file
    prefix: Path  # where it installs; holds VERSION and uninstall.sh
    launch: str  # command that opens it
    cli: str  # its terminal command
    installer: str = "scripts/install.sh"  # inside the release archive, run as root

    @property
    def tag(self) -> str:
        return f"v{self.version}"

    @property
    def url(self) -> str:
        return f"https://github.com/{self.repo}/releases/download/{self.tag}/{self.asset}"


EXTRAS: dict[str, Extra] = {
    "key-editor": Extra(
        id="key-editor",
        name="Key Editor",
        description="Turn unused keys into other keys, shortcuts, text or macros.",
        repo="Zorks00/key-editor",
        version="0.1.7",
        asset="key-editor-0.1.7.tar.gz",
        sha256="a1874af784a1e5e5628aa3a952ef6c5c80210bca25b717f93671d35d9d708d1d",
        prefix=Path("/opt/key-editor"),
        launch="key-editor",
        cli="keyedit",
    ),
}


def installed_version(extra: Extra) -> str | None:
    try:
        return (extra.prefix / "VERSION").read_text().strip() or None
    except OSError:
        return None


def status(extra: Extra) -> str:
    """'missing', 'installed' or 'update'."""
    current = installed_version(extra)
    if current is None:
        return "missing"
    return "installed" if current == extra.version else "update"


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def download(extra: Extra, dest: Path) -> Path:
    """Fetch the pinned release file into ``dest`` and verify it. Returns its path."""
    dest.mkdir(parents=True, exist_ok=True)
    target = dest / extra.asset
    if shutil.which("gh"):
        # Uses the user's GitHub login, so private repos work too.
        result = subprocess.run(
            ["gh", "release", "download", extra.tag, "-R", extra.repo, "-p", extra.asset,
             "-D", str(dest), "--clobber"],
            capture_output=True, text=True, timeout=300, check=False,
        )  # fmt: skip
        if result.returncode != 0:
            target.unlink(missing_ok=True)
    if not target.exists():
        try:
            with urllib.request.urlopen(extra.url, timeout=60) as r, target.open("wb") as f:
                shutil.copyfileobj(r, f)
        except OSError as e:
            target.unlink(missing_ok=True)
            raise ExtraError(
                f"couldn't download {extra.name} ({e}). If the repository is private, "
                "log in with: gh auth login"
            ) from e
    actual = sha256_of(target)
    if actual != extra.sha256:
        target.unlink(missing_ok=True)
        raise ExtraError(
            f"the downloaded {extra.name} doesn't match its fingerprint, so it was not installed"
        )
    return target


def install_command(archive: Path, extra: Extra) -> list[str]:
    """pkexec command that re-checks ``archive`` as root and runs its installer.

    The archive sits in the user's cache, so it is verified again on the root side (see
    ``faneditor.root_install``) instead of running anything from that folder.
    """
    from faneditor.root_install import command

    return command(archive, extra.sha256, f"{extra.id}-{extra.version}", extra.installer)


def uninstall_command(extra: Extra) -> list[str]:
    return ["pkexec", str(extra.prefix / "uninstall.sh")]
