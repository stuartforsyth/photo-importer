#!/usr/bin/env bash
# Start Photo Importer. Works the same on NixOS and Fedora (the repo is on the
# /data disk shared by both): NixOS runs it in the flake dev shell, Fedora with
# the .venv built there. The app-grid launcher (install.sh) calls this script.
set -euo pipefail
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
cd "$DIR"

if command -v nix >/dev/null 2>&1; then
    exec nix develop "$DIR" -c python -m photo_importer "$@"
elif [[ -x .venv/bin/python ]]; then
    exec .venv/bin/python -m photo_importer "$@"
else
    echo "No Python environment found." >&2
    echo "  Fedora: python3 -m venv --system-site-packages .venv && .venv/bin/pip install -e ." >&2
    echo "  NixOS:  install nix (the flake provides everything)" >&2
    exit 1
fi
