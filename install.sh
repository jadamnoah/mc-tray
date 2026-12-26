#!/usr/bin/env bash
# Install mc-tray for the current user (no root needed).
set -euo pipefail

SRC_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BIN_DIR="${HOME}/.local/bin"
APP_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/mc-tray"
ICON_DIR="${APP_DIR}/icons"
HICOLOR_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/icons/hicolor/scalable/apps"
APPS_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
AUTOSTART_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/autostart"
CONFIG_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/mc-tray"

mkdir -p "$BIN_DIR" "$ICON_DIR" "$HICOLOR_DIR" "$APPS_DIR" "$AUTOSTART_DIR" "$CONFIG_DIR"

install -m 755 "${SRC_DIR}/mc_tray.py" "${BIN_DIR}/mc-tray"
install -m 644 "${SRC_DIR}"/icons/*.svg "${ICON_DIR}/"
install -m 644 "${SRC_DIR}"/icons/*.png "${ICON_DIR}/" 2>/dev/null || true
install -m 644 "${SRC_DIR}"/icons/*.svg "${HICOLOR_DIR}/"
cp -f "${SRC_DIR}/mc_tray.py" "${APP_DIR}/mc_tray.py"

if [ ! -f "${CONFIG_DIR}/config.json" ]; then
  cat > "${CONFIG_DIR}/config.json" <<'JSON'
{
  "refresh_seconds": 15,
  "terminal": "",
  "servers": [
    {"name": "Creative", "service": "mc-creative.service", "scope": "user"},
    {"name": "Survival", "service": "mc-survival.service", "scope": "user"}
  ]
}
JSON
fi

desktop() {
  cat <<DESKTOP
[Desktop Entry]
Type=Application
Version=1.0
Name=Minecraft Server Tray
Comment=Check and control your Minecraft servers from the system tray
Exec=${BIN_DIR}/mc-tray
Icon=${ICON_DIR}/mc-tray-green.svg
Terminal=false
Categories=Utility;System;Monitor;
StartupNotify=false
X-GNOME-Autostart-enabled=true
DESKTOP
}

desktop > "${APPS_DIR}/mc-tray.desktop"
desktop > "${AUTOSTART_DIR}/mc-tray.desktop"
chmod 644 "${APPS_DIR}/mc-tray.desktop" "${AUTOSTART_DIR}/mc-tray.desktop"

command -v update-desktop-database >/dev/null 2>&1 && update-desktop-database "${APPS_DIR}" >/dev/null 2>&1 || true
command -v gtk-update-icon-cache >/dev/null 2>&1 && gtk-update-icon-cache -q -t "${XDG_DATA_HOME:-$HOME/.local/share}/icons/hicolor" >/dev/null 2>&1 || true

echo "Installed mc-tray:"
echo "  ${BIN_DIR}/mc-tray"
echo "  ${APP_DIR}/"
echo "  ${APPS_DIR}/mc-tray.desktop"
echo "  ${AUTOSTART_DIR}/mc-tray.desktop"
echo "  ${CONFIG_DIR}/config.json"
echo
echo "Start it now with:  ${BIN_DIR}/mc-tray &"
