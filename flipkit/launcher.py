"""Installed applications for the bubble's app launcher.

Reads the same .desktop entries your desktop's menus use (Gio.AppInfo), keeps
the ones meant to be shown (no NoDisplay/Hidden, OnlyShowIn respected), and
sorts them by name. Launching goes through Gio, so Exec field codes,
Terminal=true, DBusActivatable and startup notification are handled for us.
"""

import gi

gi.require_version("Gio", "2.0")
from gi.repository import Gio  # noqa: E402


class AppEntry:
    __slots__ = ("id", "name", "icon", "info")

    def __init__(self, info):
        self.info = info
        self.id = info.get_id() or ""
        self.name = info.get_display_name() or info.get_name() or self.id
        self.icon = info.get_icon()          # Gio.Icon or None

    def __repr__(self):
        return f"AppEntry({self.id!r}, {self.name!r})"


def list_apps(infos=None):
    """Visible apps, one per desktop-file id, sorted by name (case-insensitive)."""
    infos = Gio.AppInfo.get_all() if infos is None else infos
    seen, out = set(), []
    for info in infos:
        try:
            if not info.should_show():
                continue
        except Exception:                   # broken .desktop files: skip them
            continue
        e = AppEntry(info)
        if not e.id or e.id in seen or not e.name:
            continue
        seen.add(e.id)
        out.append(e)
    out.sort(key=lambda e: e.name.casefold())
    return out


def launch(entry, context=None):
    """Start the app. Returns (ok, error message)."""
    try:
        entry.info.launch([], context)
        return True, ""
    except Exception as e:                  # GLib.Error: missing binary, bad Exec, ...
        return False, getattr(e, "message", None) or str(e)
