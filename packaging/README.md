# Packaging

How each package is built from a GitHub release. Release first:

```bash
# 1. Set the version in pyproject.toml and src/faneditor/__init__.py, update CHANGELOG.md
# 2. Commit and push, then build the archive and publish it as release vVERSION:
scripts/make-release.sh
gh release create vVERSION dist/fan-editor-VERSION.tar.gz dist/fan-editor.tar.gz dist/install.sh --title "Fan Editor VERSION" --notes-file CHANGELOG.md
```

GitHub records the archive's SHA-256, which the app's update check requires.

Size: the installer uses PySide6-Essentials and trims it to what the app uses (about 105 MB of
Qt, see `scripts/trim_qt.py`). Distribution packages depend on the distribution's PySide6
instead, which can pull in all of Qt (Fedora: about 450 MB) unless it is already installed.

## Fedora (COPR)

`fedora/fan-editor.spec`. Set `srcversion` and `Version` (use `~` for pre-releases, e.g.
`0.1.0~rc1`), then on [copr.fedorainfracloud.org](https://copr.fedorainfracloud.org) create a
project named `fan-editor` and build from the spec (SCM source: this repository, spec path
`packaging/fedora/fan-editor.spec`), or locally:

```bash
spectool -g -R packaging/fedora/fan-editor.spec
rpmbuild -ba packaging/fedora/fan-editor.spec
```

## Arch Linux (AUR)

`arch/PKGBUILD`. Set `pkgver`, run `updpkgsums` to fill in the checksum, check with
`makepkg -si`, then push `PKGBUILD` and `.SRCINFO` (`makepkg --printsrcinfo > .SRCINFO`) to
`ssh://aur@aur.archlinux.org/fan-editor.git`.

## Any distribution

The release archive contains `scripts/install.sh`, which installs into `/opt/fan-editor`.
