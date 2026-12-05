#!/usr/bin/env bash
# Remove Fan Editor installed by scripts/install.sh.
#   sudo /opt/fan-editor/uninstall.sh           keeps your settings in /etc/fan-editor
#   sudo /opt/fan-editor/uninstall.sh --purge   also deletes them
set -euo pipefail

if [[ $EUID -ne 0 ]]; then
    echo "Please run with sudo: sudo $0" >&2
    exit 1
fi

systemctl disable --now faneditord.service 2>/dev/null || true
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
rm -f /etc/systemd/system/faneditord.service \
      /etc/dbus-1/system.d/io.github.zorks00.FanEditor.conf \
      /usr/share/polkit-1/actions/io.github.zorks00.FanEditor.policy \
      /usr/share/dbus-1/system-services/io.github.zorks00.FanEditor.service \
      /usr/local/bin/fanedit \
      /usr/local/bin/fan-editor \
      /usr/local/share/applications/io.github.zorks00.FanEditor.desktop \
      /usr/local/share/icons/hicolor/scalable/apps/io.github.zorks00.FanEditor.svg \
      /usr/local/share/man/man1/fanedit.1 \
      /usr/share/bash-completion/completions/fanedit \
      /usr/share/zsh/site-functions/_fanedit \
      /usr/share/fish/vendor_completions.d/fanedit.fish
rm -rf /opt/fan-editor
systemctl daemon-reload
systemctl reload dbus-broker.service 2>/dev/null || systemctl reload dbus.service || true

if [[ "${1:-}" == "--purge" ]]; then
    rm -rf /etc/fan-editor
    echo "Removed Fan Editor and its settings."
else
    echo "Removed Fan Editor. Your settings are kept in /etc/fan-editor."
fi
echo "Fan curves stay active in the firmware until the next power-mode change or reboot."
