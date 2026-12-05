#!/usr/bin/env bash
# One-line install (published with every release as install.sh):
#   curl -fsSL https://github.com/Zorks00/fan-editor/releases/latest/download/install.sh | sudo bash
# Downloads the latest Fan Editor, runs its installer, then removes the download.
set -euo pipefail

if [[ $(id -u) -ne 0 ]]; then
    echo "Please run it with sudo:  curl -fsSL https://github.com/Zorks00/fan-editor/releases/latest/download/install.sh | sudo bash" >&2
    exit 1
fi

TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
echo "==> Downloading Fan Editor"
curl -fsSL "https://github.com/Zorks00/fan-editor/releases/latest/download/fan-editor.tar.gz" | tar xz -C "$TMP"
bash "$TMP"/fan-editor-*/scripts/install.sh
