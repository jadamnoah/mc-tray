# mc-tray

A lightweight Linux system tray app for checking and controlling Minecraft servers that run as systemd services. Built for XFCE on Ubuntu, and it works on other desktops that have a system tray.

The tray icon is a Minecraft-style grass block:

| Icon | Meaning |
| --- | --- |
| Green | All configured servers are running |
| Amber | Some servers are running |
| Red | No servers are running |

Click the icon to open the menu:

- **Minecraft Servers: 2/2 Running**: a summary line
- One entry per server, e.g. `● Creative — Running (up 18h 12m)`, `○ Survival — Stopped`, `✖ Survival — Failed`
  - **Start**, **Stop**, **Restart**
  - **View Logs**: opens a terminal running `journalctl --user -u <service> -n 100 -f`
- **Refresh Now**
- **Quit**

Hovering over the icon shows the same summary as a tooltip. Status refreshes every 15 seconds in the background, so the menu never freezes.

## Requirements

- Python 3
- One of these tray toolkits (all normally packaged by the distro, no pip needed):
  - PyGObject + GTK 3, optionally with AyatanaAppIndicator3 or AppIndicator3 (preferred)
  - PyQt5 (used as a fallback; this is what `adam-server` uses)
- `systemctl` / `journalctl`
- A terminal emulator for **View Logs** (`xfce4-terminal` is picked first)

On Ubuntu/XFCE: `sudo apt install python3-gi gir1.2-gtk-3.0` or `sudo apt install python3-pyqt5`.

## Install

```bash
git clone https://github.com/jadamnoah/mc-tray.git
cd mc-tray
./install.sh
~/.local/bin/mc-tray &
```

`install.sh` installs, for the current user only:

| Path | What |
| --- | --- |
| `~/.local/bin/mc-tray` | the app |
| `~/.local/share/mc-tray/` | a copy of the script plus `icons/` (SVG + PNG) |
| `~/.local/share/icons/hicolor/scalable/apps/mc-tray-*.svg` | icons for the icon theme |
| `~/.local/share/applications/mc-tray.desktop` | application launcher |
| `~/.config/autostart/mc-tray.desktop` | starts the app when you log in |
| `~/.config/mc-tray/config.json` | config (created only if missing) |

## Configuration

`~/.config/mc-tray/config.json`:

```json
{
  "refresh_seconds": 15,
  "terminal": "",
  "servers": [
    {"name": "Creative", "service": "mc-creative.service", "scope": "user"},
    {"name": "Survival", "service": "mc-survival.service", "scope": "user"}
  ]
}
```

- `scope`: `"user"` for `systemctl --user` services, or `"system"` for system services. System services may ask for authentication through polkit when you start or stop them.
- `terminal`: optionally force a terminal emulator for **View Logs**.
- Restart mc-tray after editing the config.

## Command line

```bash
mc-tray --status    # print the server status to the terminal and exit
MC_TRAY_BACKEND=qt mc-tray    # force the PyQt5 backend (or =gtk)
```

Only one instance runs at a time (a lock file in `$XDG_RUNTIME_DIR`).

## Uninstall

```bash
pkill -f mc-tray
rm -f ~/.local/bin/mc-tray ~/.local/share/applications/mc-tray.desktop ~/.config/autostart/mc-tray.desktop
rm -rf ~/.local/share/mc-tray
rm -f ~/.local/share/icons/hicolor/scalable/apps/mc-tray-*.svg
```

## License

MIT
