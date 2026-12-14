#!/usr/bin/env bash
#
# Install (or remove) the Photo Importer desktop launcher for the current user.
#
# The launcher is installed into the per-user XDG data dirs, so no root/sudo is
# needed. Paths are derived from this script's own location, so if you move the
# project folder just re-run this script to repair the launcher.
#
# Usage:
#   ./install.sh              install / update the launcher
#   ./install.sh --uninstall  remove it
#
set -euo pipefail

APP_ID="io.github.photo_importer"
APP_NAME="Photo Importer"

# Absolute path to the project directory (the dir containing this script).
PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

DATA_HOME="${XDG_DATA_HOME:-$HOME/.local/share}"
APPS_DIR="$DATA_HOME/applications"
ICONS_DIR="$DATA_HOME/icons/hicolor/scalable/apps"

DESKTOP_DST="$APPS_DIR/$APP_ID.desktop"
ICON_SRC="$PROJECT_DIR/data/$APP_ID.svg"
ICON_DST="$ICONS_DIR/$APP_ID.svg"

refresh_caches() {
    if command -v update-desktop-database >/dev/null 2>&1; then
        update-desktop-database "$APPS_DIR" 2>/dev/null || true
    fi
    if command -v gtk-update-icon-cache >/dev/null 2>&1; then
        gtk-update-icon-cache -f -t "$DATA_HOME/icons/hicolor" 2>/dev/null || true
    fi
}

uninstall() {
    rm -f "$DESKTOP_DST" "$ICON_DST"
    refresh_caches
    echo "Removed $APP_NAME launcher."
}

install_launcher() {
    # Pick the best launch command: the venv console script if present, then a
    # venv module invocation, then a system-wide install on PATH, then (NixOS)
    # the project's flake devShell. The venv is only used if its interpreter actually
    # runs: a venv built on another distro is executable but broken on NixOS.
    local exec_cmd venv_ok=false
    if [[ -x "$PROJECT_DIR/.venv/bin/python" ]] \
        && "$PROJECT_DIR/.venv/bin/python" -c 'import gi, rawpy' >/dev/null 2>&1; then
        venv_ok=true
    fi
    if $venv_ok && [[ -x "$PROJECT_DIR/.venv/bin/photo-importer" ]]; then
        exec_cmd="$PROJECT_DIR/.venv/bin/photo-importer"
    elif $venv_ok; then
        exec_cmd="$PROJECT_DIR/.venv/bin/python -m photo_importer"
    elif command -v photo-importer >/dev/null 2>&1; then
        exec_cmd="photo-importer"
    elif command -v nix >/dev/null 2>&1 && [[ -f "$PROJECT_DIR/flake.nix" ]]; then
        exec_cmd="env PYTHONPATH=$PROJECT_DIR $(command -v nix) develop $PROJECT_DIR -c python -m photo_importer"
    else
        echo "error: no way to launch the app found." >&2
        echo "       Create the venv (python -m venv .venv && .venv/bin/pip install -e .)" >&2
        echo "       or install the package, then re-run this script." >&2
        exit 1
    fi

    if [[ ! -f "$ICON_SRC" ]]; then
        echo "error: icon not found at $ICON_SRC" >&2
        exit 1
    fi

    mkdir -p "$APPS_DIR" "$ICONS_DIR"

    # Install the icon into the theme so the entry can reference it by name
    # (survives folder moves and icon-cache refreshes).
    install -m 644 "$ICON_SRC" "$ICON_DST"

    # Generate the desktop entry with the resolved absolute Exec path.
    cat > "$DESKTOP_DST" <<EOF
[Desktop Entry]
Version=1.0
Type=Application
Name=$APP_NAME
GenericName=Photo Import Tool
Comment=Import photos, RAW files, and video from an SSD
Exec=$exec_cmd
Path=$PROJECT_DIR
Icon=$APP_ID
Terminal=false
Categories=Graphics;Photography;GTK;
Keywords=photo;import;raw;camera;ssd;video;
StartupNotify=true
StartupWMClass=$APP_ID
EOF
    chmod 644 "$DESKTOP_DST"

    if command -v desktop-file-validate >/dev/null 2>&1; then
        desktop-file-validate "$DESKTOP_DST"
    fi

    refresh_caches

    echo "Installed $APP_NAME launcher:"
    echo "  desktop entry : $DESKTOP_DST"
    echo "  icon          : $ICON_DST"
    echo "  launches      : $exec_cmd"
    echo
    echo "Search \"$APP_NAME\" in your app grid to launch it."
}

case "${1:-}" in
    --uninstall|-u|uninstall) uninstall ;;
    ""|--install|-i|install)  install_launcher ;;
    *) echo "usage: $0 [--install|--uninstall]" >&2; exit 2 ;;
esac
