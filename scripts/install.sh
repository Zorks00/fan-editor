#!/usr/bin/env bash
# Install Fan Editor from a release archive or a source checkout.
#   sudo ./scripts/install.sh            (also updates an existing install)
# Everything goes in /opt/fan-editor plus a few system files; undo it with
#   sudo /opt/fan-editor/uninstall.sh    (or scripts/uninstall.sh from here)
# Distribution packages (Fedora COPR, Arch AUR) install the same files under /usr instead.
set -euo pipefail

if [[ $EUID -ne 0 ]]; then
    echo "Please run with sudo: sudo $0" >&2
    exit 1
fi

SRC="$(cd "$(dirname "$0")/.." && pwd)"
PREFIX=/opt/fan-editor
VERSION="$(sed -n 's/^version = "\(.*\)"/\1/p' "$SRC/pyproject.toml")"

if ! python3 -c 'import sys; sys.exit(sys.version_info < (3, 11))' 2>/dev/null; then
    echo "Fan Editor needs Python 3.11 or newer (python3 --version)." >&2
    exit 1
fi

echo "==> Creating $PREFIX/venv"
# A private environment: nothing from the system's Python packages is used or changed.
python3 -m venv --clear "$PREFIX/venv"
"$PREFIX/venv/bin/pip" install --quiet --upgrade pip

echo "==> Installing Fan Editor (downloads about 90 MB of Qt the first time)"
# Build from a temporary copy so no root-owned build files end up in your source folder.
BUILD="$(mktemp -d)"
trap 'rm -rf "$BUILD"' EXIT
cp -r "$SRC/pyproject.toml" "$SRC/README.md" "$SRC/LICENSE" "$SRC/src" "$BUILD/"
"$PREFIX/venv/bin/pip" install --quiet --no-cache-dir --prefer-binary "$BUILD[gui]"

echo "==> Keeping only the parts of Qt that Fan Editor uses"
# PySide6-Essentials is ~240 MB; the app needs ~105 MB of it. If the trimmed Qt fails its
# check, the untrimmed one is put back so the app always starts.
if ! "$PREFIX/venv/bin/python" -I "$SRC/scripts/trim_qt.py" "$PREFIX/venv"; then
    echo "    Keeping the full Qt instead."
    "$PREFIX/venv/bin/pip" install --quiet --no-cache-dir --force-reinstall --no-deps PySide6-Essentials
fi

# Older installs left root-owned Python caches in the source folder; remove them.
find "$SRC/src" "$SRC/tests" -name __pycache__ -user root -prune -exec rm -rf {} + 2>/dev/null || true

echo "$VERSION" > "$PREFIX/VERSION"
install -Dm755 "$SRC/scripts/uninstall.sh" "$PREFIX/uninstall.sh"

# Files left by an earlier app ID (io.github.<old name>.FanEditor): remove every match of
# the pattern except the current ID.
NEW_ID=io.github.zorks00.FanEditor
for old in /etc/dbus-1/system.d/io.github.*.FanEditor.conf \
           /usr/share/polkit-1/actions/io.github.*.FanEditor.policy \
           /usr/share/dbus-1/system-services/io.github.*.FanEditor.service \
           /usr/local/share/applications/io.github.*.FanEditor.desktop \
           /usr/local/share/icons/hicolor/scalable/apps/io.github.*.FanEditor.svg; do
    case "$old" in *"$NEW_ID"* | *"*"*) ;; *) rm -f "$old" ;; esac
done

echo "==> Installing system files"
sed "s|^ExecStart=.*|ExecStart=$PREFIX/venv/bin/faneditord|" \
    "$SRC/data/faneditord.service" > /etc/systemd/system/faneditord.service
install -Dm644 "$SRC/data/io.github.zorks00.FanEditor.conf" \
    /etc/dbus-1/system.d/io.github.zorks00.FanEditor.conf
install -Dm644 "$SRC/data/io.github.zorks00.FanEditor.policy" \
    /usr/share/polkit-1/actions/io.github.zorks00.FanEditor.policy
install -Dm644 "$SRC/data/io.github.zorks00.FanEditor.service" \
    /usr/share/dbus-1/system-services/io.github.zorks00.FanEditor.service
ln -sf "$PREFIX/venv/bin/fanedit" /usr/local/bin/fanedit
ln -sf "$PREFIX/venv/bin/fan-editor" /usr/local/bin/fan-editor
install -Dm644 "$SRC/data/io.github.zorks00.FanEditor.desktop" \
    /usr/local/share/applications/io.github.zorks00.FanEditor.desktop
install -Dm644 "$SRC/src/faneditor/gui/icons/fan-editor.svg" \
    /usr/local/share/icons/hicolor/scalable/apps/io.github.zorks00.FanEditor.svg
gtk-update-icon-cache -q /usr/local/share/icons/hicolor 2>/dev/null || true

echo "==> Installing the manual page (man fanedit)"
install -Dm644 "$SRC/data/fanedit.1" /usr/local/share/man/man1/fanedit.1

echo "==> Installing tab-completion for bash, zsh and fish"
FANEDIT="$PREFIX/venv/bin/fanedit"
install -d /usr/share/bash-completion/completions /usr/share/zsh/site-functions \
    /usr/share/fish/vendor_completions.d
"$FANEDIT" completion bash > /usr/share/bash-completion/completions/fanedit
"$FANEDIT" completion zsh > /usr/share/zsh/site-functions/_fanedit
"$FANEDIT" completion fish > /usr/share/fish/vendor_completions.d/fanedit.fish

echo "==> Closing any running Fan Editor windows (they'd keep showing the old version)"
if [[ -n "${SUDO_USER:-}" ]]; then
    pkill -u "$SUDO_USER" -f "bin/fan-editor( |$)" 2>/dev/null || true
fi

echo "==> Starting the service"
systemctl reload dbus-broker.service 2>/dev/null || systemctl reload dbus.service
systemctl daemon-reload
systemctl enable --now faneditord.service
systemctl restart faneditord.service
sleep 1
systemctl --no-pager --lines=8 status faneditord.service || true

echo
echo "Done: Fan Editor $VERSION. Open \"Fan Editor\" from your app menu, or try:  fanedit status"
