#!/usr/bin/env python3
"""mc-tray: lightweight Linux system tray app for systemd Minecraft servers.

Shows a grass-block tray icon (green = all running, amber = some running,
red = none running). Click it to see each server's state and uptime, and to
Start / Stop / Restart it or view its logs in a terminal.

Uses AyatanaAppIndicator3 / AppIndicator3 (GTK 3) when available, otherwise
Gtk.StatusIcon, otherwise PyQt5's QSystemTrayIcon.
"""

import fcntl
import json
import os
import shutil
import subprocess
import sys
import threading
import time

APP_ID = "mc-tray"
APP_NAME = "Minecraft Server Tray"

CONFIG_DIR = os.path.join(os.environ.get("XDG_CONFIG_HOME", os.path.expanduser("~/.config")), APP_ID)
CONFIG_PATH = os.path.join(CONFIG_DIR, "config.json")
DATA_HOME = os.environ.get("XDG_DATA_HOME", os.path.expanduser("~/.local/share"))

DEFAULT_CONFIG = {
    "refresh_seconds": 15,
    "terminal": "",
    "servers": [
        {"name": "Creative", "service": "mc-creative.service", "scope": "user"},
        {"name": "Survival", "service": "mc-survival.service", "scope": "user"},
    ],
}

ICON_NAMES = {
    "green": "mc-tray-green",
    "yellow": "mc-tray-yellow",
    "red": "mc-tray-red",
}


def log(msg):
    print(f"{APP_ID}: {msg}", file=sys.stderr, flush=True)


# --------------------------------------------------------------------------
# Config
# --------------------------------------------------------------------------

def load_config():
    cfg = json.loads(json.dumps(DEFAULT_CONFIG))
    if not os.path.exists(CONFIG_PATH):
        try:
            os.makedirs(CONFIG_DIR, exist_ok=True)
            with open(CONFIG_PATH, "w", encoding="utf-8") as fh:
                json.dump(DEFAULT_CONFIG, fh, indent=2)
                fh.write("\n")
        except OSError as exc:
            log(f"could not write default config {CONFIG_PATH}: {exc}")
        return cfg
    try:
        with open(CONFIG_PATH, encoding="utf-8") as fh:
            user = json.load(fh)
    except (OSError, ValueError) as exc:
        log(f"could not read {CONFIG_PATH} ({exc}); using defaults")
        return cfg
    if isinstance(user, dict):
        cfg.update(user)
    servers = []
    for s in cfg.get("servers") or []:
        if not isinstance(s, dict) or not s.get("service"):
            continue
        service = str(s["service"])
        if "." not in os.path.basename(service):
            service += ".service"
        scope = str(s.get("scope", "user")).lower()
        servers.append({
            "name": str(s.get("name") or service),
            "service": service,
            "scope": "system" if scope == "system" else "user",
        })
    cfg["servers"] = servers or DEFAULT_CONFIG["servers"]
    try:
        cfg["refresh_seconds"] = max(3, int(cfg.get("refresh_seconds", 15)))
    except (TypeError, ValueError):
        cfg["refresh_seconds"] = 15
    return cfg


def find_icon_dirs():
    here = os.path.dirname(os.path.realpath(__file__))
    candidates = [
        os.path.join(DATA_HOME, APP_ID, "icons"),
        os.path.join(here, "icons"),
        os.path.join(here, "..", "share", APP_ID, "icons"),
        os.path.join(DATA_HOME, "icons", "hicolor", "scalable", "apps"),
    ]
    return [os.path.abspath(c) for c in candidates]


def icon_path(color, ext):
    for d in find_icon_dirs():
        p = os.path.join(d, ICON_NAMES[color] + ext)
        if os.path.exists(p):
            return p
    return None


def icon_theme_dir():
    """Directory holding the SVG icons (AppIndicator wants a directory + name)."""
    for d in find_icon_dirs():
        if os.path.exists(os.path.join(d, ICON_NAMES["green"] + ".svg")):
            return d
    return None


# --------------------------------------------------------------------------
# systemd helpers (pure subprocess, safe to call from worker threads)
# --------------------------------------------------------------------------

SHOW_PROPS = [
    "Id", "LoadState", "ActiveState", "SubState",
    "ActiveEnterTimestampMonotonic", "UnitFileState", "Description",
]


def systemctl_base(scope):
    cmd = ["systemctl"]
    if scope == "user":
        cmd.append("--user")
    return cmd


def query_status(server):
    """Return a dict describing one server. Never raises."""
    cmd = systemctl_base(server["scope"]) + [
        "show", "--no-pager", "--property=" + ",".join(SHOW_PROPS), server["service"],
    ]
    info = {"active": "unknown", "sub": "", "load": "", "uptime": None, "error": None}
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired) as exc:
        info["error"] = str(exc)
        return info
    props = {}
    for line in out.stdout.splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            props[k] = v
    if not props:
        info["error"] = (out.stderr or "no output").strip()
        return info
    info["active"] = props.get("ActiveState", "unknown")
    info["sub"] = props.get("SubState", "")
    info["load"] = props.get("LoadState", "")
    if info["active"] == "active":
        try:
            entered_us = int(props.get("ActiveEnterTimestampMonotonic", "0"))
        except ValueError:
            entered_us = 0
        if entered_us > 0:
            now_us = time.clock_gettime(time.CLOCK_MONOTONIC) * 1_000_000
            info["uptime"] = max(0, int((now_us - entered_us) / 1_000_000))
    return info


def run_action(server, action):
    """Run start/stop/restart. Returns (ok, message)."""
    cmd = systemctl_base(server["scope"]) + [action, server["service"]]
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, str(exc)
    if out.returncode == 0:
        return True, ""
    return False, (out.stderr or out.stdout or f"exit code {out.returncode}").strip()


def format_uptime(seconds):
    if seconds is None:
        return ""
    days, rem = divmod(int(seconds), 86400)
    hours, rem = divmod(rem, 3600)
    minutes = rem // 60
    if days:
        return f"up {days}d {hours}h"
    if hours:
        return f"up {hours}h {minutes}m"
    if minutes:
        return f"up {minutes}m"
    return f"up {int(seconds)}s"


STATE_LABELS = {
    "active": "Running",
    "inactive": "Stopped",
    "failed": "Failed",
    "activating": "Starting",
    "deactivating": "Stopping",
    "reloading": "Reloading",
    "unknown": "Unknown",
}


def state_symbol(info):
    a = info["active"]
    if a == "active":
        return "\u25cf"  # ●
    if a in ("activating", "deactivating", "reloading"):
        return "\u25d0"  # ◐
    if a == "failed":
        return "\u2716"  # ✖
    return "\u25cb"  # ○


def status_text(server, info):
    label = STATE_LABELS.get(info["active"], info["active"].capitalize())
    if info["load"] == "not-found":
        label = "Not found"
    text = f"{state_symbol(info)} {server['name']} \u2014 {label}"
    if info["active"] == "active":
        up = format_uptime(info["uptime"])
        if up:
            text += f" ({up})"
    elif info["active"] in ("activating", "deactivating") and info["sub"]:
        text += f" ({info['sub']})"
    return text


def overall_color(statuses):
    if not statuses:
        return "red"
    running = sum(1 for s in statuses if s["active"] == "active")
    if running == len(statuses):
        return "green"
    if running == 0:
        return "red"
    return "yellow"


def summary_text(statuses):
    running = sum(1 for s in statuses if s["active"] == "active")
    return f"Minecraft Servers: {running}/{len(statuses)} Running"


def find_terminal(preferred=""):
    candidates = []
    if preferred:
        candidates.append(preferred)
    if os.environ.get("TERMINAL"):
        candidates.append(os.environ["TERMINAL"])
    candidates += ["xfce4-terminal", "x-terminal-emulator", "gnome-terminal",
                   "konsole", "mate-terminal", "lxterminal", "xterm"]
    for c in candidates:
        path = shutil.which(c)
        if path:
            return path
    return None


def logs_command(server, terminal):
    journal = ["journalctl"]
    if server["scope"] == "user":
        journal.append("--user")
    journal += ["-u", server["service"], "-n", "100", "-f"]
    base = os.path.basename(terminal)
    title = f"{server['name']} logs"
    if base in ("gnome-terminal",):
        return [terminal, f"--title={title}", "--"] + journal
    if base in ("xfce4-terminal", "mate-terminal", "lxterminal"):
        return [terminal, "--title", title, "-x"] + journal
    if base == "konsole":
        return [terminal, "-p", f"tabtitle={title}", "-e"] + journal
    # xterm and x-terminal-emulator generally accept -e
    return [terminal, "-T", title, "-e"] + journal


def open_logs(server, preferred_terminal=""):
    terminal = find_terminal(preferred_terminal)
    if not terminal:
        return False, "No terminal emulator found"
    cmd = logs_command(server, terminal)
    try:
        subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, start_new_session=True)
    except OSError as exc:
        return False, str(exc)
    return True, ""


def notify(title, body):
    exe = shutil.which("notify-send")
    if not exe:
        return
    try:
        subprocess.Popen([exe, "-a", APP_NAME, "-i", ICON_NAMES["green"], title, body],
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, start_new_session=True)
    except OSError:
        pass


# --------------------------------------------------------------------------
# Controller shared by both GUI backends
# --------------------------------------------------------------------------

class Controller:
    """Holds config + latest statuses. GUI toolkit specifics live in the view."""

    def __init__(self, view):
        self.view = view
        self.config = load_config()
        self.servers = self.config["servers"]
        self.statuses = [query_status(s) for s in self.servers]
        self._busy = set()
        self._refresh_lock = threading.Lock()

    def refresh_async(self):
        if not self._refresh_lock.acquire(blocking=False):
            return

        def work():
            try:
                statuses = [query_status(s) for s in self.servers]
            finally:
                self._refresh_lock.release()
            self.view.post(lambda: self._apply(statuses))

        threading.Thread(target=work, daemon=True).start()

    def _apply(self, statuses):
        self.statuses = statuses
        self.view.render()

    def action(self, index, action):
        server = self.servers[index]
        key = (index, action)
        if key in self._busy:
            return
        self._busy.add(key)

        def work():
            ok, msg = run_action(server, action)
            self._busy.discard(key)
            if not ok:
                log(f"{action} {server['service']} failed: {msg}")
                notify(f"{server['name']}: {action} failed", msg[:300])
            # give systemd a moment to settle, then refresh
            time.sleep(0.8)
            self.view.post(self.refresh_async)

        threading.Thread(target=work, daemon=True).start()

    def view_logs(self, index):
        ok, msg = open_logs(self.servers[index], self.config.get("terminal", ""))
        if not ok:
            log(msg)
            notify("Could not open logs", msg)


# --------------------------------------------------------------------------
# GTK 3 backend (AyatanaAppIndicator3 / AppIndicator3 / Gtk.StatusIcon)
# --------------------------------------------------------------------------

def run_gtk():
    import gi
    gi.require_version("Gtk", "3.0")
    from gi.repository import Gtk, GLib, GdkPixbuf

    GLib.set_prgname(APP_ID)

    indicator_mod = None
    indicator_kind = None
    for ns in ("AyatanaAppIndicator3", "AppIndicator3"):
        try:
            gi.require_version(ns, "0.1")
            indicator_mod = __import__("gi.repository", fromlist=[ns])
            indicator_mod = getattr(indicator_mod, ns)
            indicator_kind = ns
            break
        except (ValueError, ImportError, AttributeError):
            indicator_mod = None

    class GtkView:
        def __init__(self):
            self.controller = None
            self.menu = Gtk.Menu()
            self.indicator = None
            self.status_icon = None
            self.color = None
            self.theme_dir = icon_theme_dir()

        def post(self, fn):
            def cb():
                fn()
                return False
            GLib.idle_add(cb)

        # ---- icon ----
        def setup_tray(self):
            if indicator_mod is not None and self.theme_dir:
                self.indicator = indicator_mod.Indicator.new(
                    APP_ID, ICON_NAMES["red"],
                    indicator_mod.IndicatorCategory.APPLICATION_STATUS)
                self.indicator.set_icon_theme_path(self.theme_dir)
                self.indicator.set_status(indicator_mod.IndicatorStatus.ACTIVE)
                self.indicator.set_title(APP_NAME)
                self.indicator.set_menu(self.menu)
                log(f"using {indicator_kind}")
            else:
                self.status_icon = Gtk.StatusIcon()
                self.status_icon.set_title(APP_NAME)
                self.status_icon.connect("popup-menu", self._on_popup)
                self.status_icon.connect("activate", self._on_activate)
                self.status_icon.set_visible(True)
                log("using Gtk.StatusIcon")

        def _on_popup(self, icon, button, activate_time):
            self.controller.refresh_async()
            self.menu.popup(None, None, Gtk.StatusIcon.position_menu, icon,
                            button, activate_time)

        def _on_activate(self, icon):
            self.controller.refresh_async()
            self.menu.popup(None, None, Gtk.StatusIcon.position_menu, icon,
                            0, Gtk.get_current_event_time())

        def set_icon(self, color, tooltip):
            if color != self.color:
                self.color = color
                if self.indicator is not None:
                    self.indicator.set_icon_full(ICON_NAMES[color], tooltip)
                elif self.status_icon is not None:
                    pix = self._load_pixbuf(color)
                    if pix is not None:
                        self.status_icon.set_from_pixbuf(pix)
                    else:
                        self.status_icon.set_from_icon_name(ICON_NAMES[color])
            if self.indicator is not None:
                self.indicator.set_icon_full(ICON_NAMES[color], tooltip)
            if self.status_icon is not None:
                self.status_icon.set_tooltip_text(tooltip)

        def _load_pixbuf(self, color):
            for ext in (".png", ".svg"):
                p = icon_path(color, ext)
                if p:
                    try:
                        return GdkPixbuf.Pixbuf.new_from_file_at_size(p, 48, 48)
                    except GLib.Error:
                        continue
            return None

        # ---- menu ----
        def render(self):
            c = self.controller
            for child in self.menu.get_children():
                self.menu.remove(child)

            summary = summary_text(c.statuses)
            header = Gtk.MenuItem(label=summary)
            header.set_sensitive(False)
            self.menu.append(header)
            self.menu.append(Gtk.SeparatorMenuItem())

            for i, server in enumerate(c.servers):
                info = c.statuses[i]
                item = Gtk.MenuItem(label=status_text(server, info))
                sub = Gtk.Menu()
                running = info["active"] in ("active", "activating", "reloading")

                start = Gtk.MenuItem(label="Start")
                start.set_sensitive(not running)
                start.connect("activate", lambda _w, idx=i: c.action(idx, "start"))
                sub.append(start)

                stop = Gtk.MenuItem(label="Stop")
                stop.set_sensitive(running or info["active"] == "failed")
                stop.connect("activate", lambda _w, idx=i: c.action(idx, "stop"))
                sub.append(stop)

                restart = Gtk.MenuItem(label="Restart")
                restart.connect("activate", lambda _w, idx=i: c.action(idx, "restart"))
                sub.append(restart)

                sub.append(Gtk.SeparatorMenuItem())
                logs = Gtk.MenuItem(label="View Logs")
                logs.connect("activate", lambda _w, idx=i: c.view_logs(idx))
                sub.append(logs)

                item.set_submenu(sub)
                self.menu.append(item)

            self.menu.append(Gtk.SeparatorMenuItem())
            refresh = Gtk.MenuItem(label="Refresh Now")
            refresh.connect("activate", lambda _w: c.refresh_async())
            self.menu.append(refresh)

            quit_item = Gtk.MenuItem(label="Quit")
            quit_item.connect("activate", lambda _w: Gtk.main_quit())
            self.menu.append(quit_item)

            self.menu.show_all()

            color = overall_color(c.statuses)
            tip = summary + "\n" + "\n".join(
                status_text(s, c.statuses[i]) for i, s in enumerate(c.servers))
            self.set_icon(color, tip)

        def tick(self):
            self.controller.refresh_async()
            return True

    view = GtkView()
    controller = Controller(view)
    view.controller = controller
    view.setup_tray()
    view.render()
    GLib.timeout_add_seconds(controller.config["refresh_seconds"], view.tick)
    Gtk.main()


# --------------------------------------------------------------------------
# PyQt5 backend (QSystemTrayIcon)
# --------------------------------------------------------------------------

def run_qt():
    from PyQt5 import QtCore, QtGui, QtWidgets

    class QtView(QtCore.QObject):
        call = QtCore.pyqtSignal(object)

        def __init__(self, app):
            super().__init__()
            self.app = app
            self.controller = None
            self.call.connect(self._dispatch)
            self.tray = QtWidgets.QSystemTrayIcon()
            self.menu = QtWidgets.QMenu()
            self.tray.setContextMenu(self.menu)
            self.tray.activated.connect(self._activated)
            self.color = None
            self.icons = {}
            for color in ICON_NAMES:
                for ext in (".svg", ".png"):
                    p = icon_path(color, ext)
                    if p:
                        ic = QtGui.QIcon(p)
                        if not ic.isNull():
                            self.icons[color] = ic
                            break

        def _dispatch(self, fn):
            fn()

        def post(self, fn):
            self.call.emit(fn)

        def _activated(self, reason):
            # Left click: refresh and pop the menu up (right click shows it natively).
            if reason == QtWidgets.QSystemTrayIcon.Trigger:
                self.controller.refresh_async()
                pos = QtGui.QCursor.pos()
                geo = self.tray.geometry()
                if geo.isValid() and not geo.isEmpty():
                    pos = QtCore.QPoint(geo.left(), geo.top())
                self.menu.popup(pos)

        def show(self):
            self.tray.show()

        def render(self):
            c = self.controller
            self.menu.clear()
            summary = summary_text(c.statuses)
            header = self.menu.addAction(summary)
            header.setEnabled(False)
            self.menu.addSeparator()

            for i, server in enumerate(c.servers):
                info = c.statuses[i]
                sub = self.menu.addMenu(status_text(server, info))
                running = info["active"] in ("active", "activating", "reloading")

                start = sub.addAction("Start")
                start.setEnabled(not running)
                start.triggered.connect(lambda _c=False, idx=i: c.action(idx, "start"))

                stop = sub.addAction("Stop")
                stop.setEnabled(running or info["active"] == "failed")
                stop.triggered.connect(lambda _c=False, idx=i: c.action(idx, "stop"))

                restart = sub.addAction("Restart")
                restart.triggered.connect(lambda _c=False, idx=i: c.action(idx, "restart"))

                sub.addSeparator()
                logs = sub.addAction("View Logs")
                logs.triggered.connect(lambda _c=False, idx=i: c.view_logs(idx))

            self.menu.addSeparator()
            refresh = self.menu.addAction("Refresh Now")
            refresh.triggered.connect(lambda _c=False: c.refresh_async())
            quit_action = self.menu.addAction("Quit")
            quit_action.triggered.connect(self.app.quit)

            color = overall_color(c.statuses)
            if color in self.icons:
                self.tray.setIcon(self.icons[color])
            self.color = color
            tip = summary + "\n" + "\n".join(
                status_text(s, c.statuses[i]) for i, s in enumerate(c.servers))
            self.tray.setToolTip(tip)

        def tick(self):
            self.controller.refresh_async()

    app = QtWidgets.QApplication(sys.argv[:1])
    app.setApplicationName(APP_ID)
    app.setQuitOnLastWindowClosed(False)
    if not QtWidgets.QSystemTrayIcon.isSystemTrayAvailable():
        log("system tray not available yet; waiting")
        for _ in range(30):
            if QtWidgets.QSystemTrayIcon.isSystemTrayAvailable():
                break
            time.sleep(1)

    view = QtView(app)
    controller = Controller(view)
    view.controller = controller
    view.render()
    view.show()
    timer = QtCore.QTimer()
    timer.timeout.connect(view.tick)
    timer.start(controller.config["refresh_seconds"] * 1000)
    log("using PyQt5 QSystemTrayIcon")
    sys.exit(app.exec_())


# --------------------------------------------------------------------------

def acquire_lock():
    runtime = os.environ.get("XDG_RUNTIME_DIR") or f"/tmp/{APP_ID}-{os.getuid()}"
    try:
        os.makedirs(runtime, exist_ok=True)
    except OSError:
        runtime = "/tmp"
    path = os.path.join(runtime, f"{APP_ID}.lock")
    fh = open(path, "w")
    try:
        fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return None
    fh.write(str(os.getpid()))
    fh.flush()
    return fh


def print_status():
    cfg = load_config()
    statuses = [query_status(s) for s in cfg["servers"]]
    print(summary_text(statuses))
    for i, s in enumerate(cfg["servers"]):
        print("  " + status_text(s, statuses[i]) + f"  [{s['scope']}: {s['service']}]")
    print("icon:", overall_color(statuses))


def main():
    if "--status" in sys.argv[1:]:
        print_status()
        return
    if "--help" in sys.argv[1:] or "-h" in sys.argv[1:]:
        print("usage: mc-tray [--status]\n\n"
              "System tray monitor for systemd Minecraft servers.\n"
              f"Config: {CONFIG_PATH}")
        return

    lock = acquire_lock()
    if lock is None:
        log("already running; exiting")
        return

    backend = os.environ.get("MC_TRAY_BACKEND", "").lower()
    errors = []
    if backend in ("", "gtk"):
        try:
            run_gtk()
            return
        except Exception as exc:  # noqa: BLE001 - fall back to Qt
            errors.append(f"GTK backend unavailable: {exc!r}")
            if backend == "gtk":
                raise
    if backend in ("", "qt"):
        try:
            run_qt()
            return
        except Exception as exc:  # noqa: BLE001
            errors.append(f"PyQt5 backend unavailable: {exc!r}")
    for e in errors:
        log(e)
    sys.exit(1)


if __name__ == "__main__":
    main()
