"""Find newer releases of Fan Editor and its extras on GitHub.

A release is offered only when it has the expected archive (``<id>-<version>.tar.gz``) and
GitHub reports that file's SHA-256 fingerprint. The download is checked against that
fingerprint before anything is unpacked (see ``faneditor.extras.download``), so a damaged or
swapped file is never installed.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

from faneditor import __version__
from faneditor.extras import EXTRAS, Extra, installed_version
from faneditor.root_install import VERSION_PATTERN

Fetch = Callable[[str], "dict[str, Any] | None"]

SELF = Extra(
    id="fan-editor",
    name="Fan Editor",
    description="Fan curves, power limits, battery limit and keyboard lighting.",
    repo="Zorks00/fan-editor",
    version=__version__,
    asset=f"fan-editor-{__version__}.tar.gz",
    sha256="",
    prefix=Path("/opt/fan-editor"),
    launch="fan-editor",
    cli="fanedit",
    installer="scripts/install.sh",
)


class UpdateError(Exception):
    """Checking for updates failed. The message is safe to show."""


def version_key(version: str) -> tuple:
    """'0.2.0' > '0.2.0rc1' > '0.2.0.dev0' > '0.1.9'. A '+local' part is ignored; other
    unknown text sorts lowest."""
    m = re.match(r"v?(\d+(?:\.\d+)*)(.*)", version.strip().split("+", 1)[0])
    if not m:
        return ((), 0, 0)
    nums = tuple(int(n) for n in m.group(1).split("."))
    nums += (0,) * (3 - len(nums))
    rest = m.group(2).lower().lstrip(".-")
    if not rest:
        return (nums, 3, 0)
    pre = re.match(r"(dev|a|alpha|b|beta|rc)(\d*)", rest)
    rank = {"dev": 0, "a": 1, "alpha": 1, "b": 1, "beta": 1, "rc": 2}
    if not pre:
        return (nums, 0, 0)
    return (nums, rank[pre.group(1)], int(pre.group(2) or 0))


def is_newer(candidate: str, current: str | None) -> bool:
    return current is None or version_key(candidate) > version_key(current)


def fetch_latest(repo: str) -> dict[str, Any] | None:
    """GitHub's latest-release JSON for ``repo``, or None if it has no releases."""
    if shutil.which("gh"):
        # The user's GitHub login: works for private repositories too.
        r = subprocess.run(
            ["gh", "api", f"repos/{repo}/releases/latest"],
            capture_output=True, text=True, timeout=30, check=False,
        )  # fmt: skip
        if r.returncode == 0:
            return json.loads(r.stdout)
        if "Not Found" in r.stderr or "404" in r.stderr:
            return None
    req = urllib.request.Request(
        f"https://api.github.com/repos/{repo}/releases/latest",
        headers={"Accept": "application/vnd.github+json", "User-Agent": "fan-editor"},
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            return json.load(resp)
    except urllib.error.HTTPError as e:
        if e.code == 404:  # no releases yet, or a private repo without a gh login
            return None
        raise UpdateError(f"GitHub answered {e.code} for {repo}") from e
    except (OSError, ValueError) as e:
        raise UpdateError(f"couldn't reach GitHub ({e})") from e


def latest(app: Extra, fetch: Fetch = fetch_latest) -> Extra | None:
    """``app`` pointed at its newest usable release, or None if there isn't one."""
    data = fetch(app.repo)
    if not data or data.get("draft") or data.get("prerelease"):
        return None
    version = str(data.get("tag_name", "")).removeprefix("v")
    if not re.fullmatch(VERSION_PATTERN, version):
        return None  # not a plain version number: never used in file names or commands
    asset = f"{app.id}-{version}.tar.gz"
    for a in data.get("assets", []):
        digest = str(a.get("digest") or "")
        if a.get("name") == asset and re.fullmatch(r"sha256:[0-9a-f]{64}", digest):
            return replace(app, version=version, asset=asset, sha256=digest.split(":", 1)[1])
    return None


def current_version(app: Extra) -> str | None:
    if app.id == SELF.id:
        return __version__
    return installed_version(app)


def self_updates(module_file: str | None = None) -> bool:
    """True if Fan Editor was installed by its own installer (into /opt/fan-editor).

    Distribution packages (dnf, pacman) and source checkouts are updated their own way, so
    the app doesn't offer to replace them.
    """
    import faneditor

    path = Path(module_file or faneditor.__file__).resolve()
    return SELF.prefix in path.parents


def watched() -> list[Extra]:
    """Fan Editor itself (when it updates itself) plus every extra that is installed."""
    extras = [e for e in EXTRAS.values() if installed_version(e) is not None]
    return [SELF, *extras] if self_updates() else extras


def check(apps: list[Extra] | None = None, fetch: Fetch = fetch_latest) -> list[Extra]:
    """Apps with a newer release, each pointed at that release. Raises UpdateError."""
    found = []
    for app in apps if apps is not None else watched():
        new = latest(app, fetch)
        if new is not None and is_newer(new.version, current_version(app)):
            found.append(new)
    return found
