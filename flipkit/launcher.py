"""Installed applications for the bubble's app launcher.

Reads the same .desktop entries your desktop's menus use (Gio.AppInfo), keeps
the ones meant to be shown (no NoDisplay/Hidden, OnlyShowIn respected), and
sorts them by name. Launching goes through Gio, so Exec field codes,
Terminal=true, DBusActivatable and startup notification are handled for us.
"""

import json
import os

import gi

gi.require_version("Gio", "2.0")
from gi.repository import Gio  # noqa: E402


FAVORITES = os.path.join(os.environ.get("XDG_CONFIG_HOME", os.path.expanduser("~/.config")),
                         "flipkit", "favorites.json")


class Favorites:
    """Ordered list of favorite desktop-file ids, saved as JSON."""

    def __init__(self, path=FAVORITES):
        self.path = path
        self.ids = self._load()

    def _load(self):
        try:
            with open(self.path) as f:
                data = json.load(f)
            return [i for i in data if isinstance(i, str)] if isinstance(data, list) else []
        except (OSError, ValueError):
            return []

    def save(self):
        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            tmp = self.path + ".tmp"
            with open(tmp, "w") as f:
                json.dump(self.ids, f, indent=1)
            os.replace(tmp, self.path)
            return True
        except OSError:
            return False

    def __contains__(self, app_id):
        return app_id in self.ids

    def toggle(self, app_id):
        """Add (at the end) or remove; returns True if it is now a favorite."""
        if app_id in self.ids:
            self.ids.remove(app_id)
            now = False
        else:
            self.ids.append(app_id)
            now = True
        self.save()
        return now

    def pick(self, apps):
        """The favorite entries among `apps`, in favorite order (uninstalled ones skipped)."""
        by_id = {a.id: a for a in apps}
        return [by_id[i] for i in self.ids if i in by_id]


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
