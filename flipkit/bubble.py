"""flipkit bubble: floating touch menu for tent/stand/tablet mode (X11, GTK3).

A small translucent circle appears only while the laptop is in tent/stand/
tablet posture (pushed live by the flipkit guard). Drag it anywhere; tap it to
open a menu:

  * Show / hide the on-screen keyboard (flipkit's own, see keyboard.py)
  * App launcher: a scrollable grid of installed apps (see launcher.py)
  * Whether the internal keyboard and touchpad are locked (status only)
  * Previous / next desktop (EWMH via libwnck)
  * Previous / next window on this desktop, like Alt+Tab (libwnck)
  * Auto-rotate / lock rotation
  * Screen brightness and volume sliders (with mute)

Rotation: in tablet posture the screen (and touchscreen + stylus mapping)
follows the accelerometer (iio-sensor-proxy), unless locked from the menu.
Each time you fold into tablet posture, rotation starts unlocked. Back in
laptop posture the screen returns to normal orientation.

Dependencies: python-gobject, gtk3, libwnck3, xorg-xrandr, xorg-xinput,
iio-sensor-proxy (all in Arch repos). The keyboard uses libX11/libXtst via ctypes.
"""

import argparse
import json
import os
import socket
import subprocess
import sys
import time

from . import protocol
from .controls import Brightness, Volume, volume_icon
from .keyboard import Keyboard
from .launcher import launch, list_apps

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("Wnck", "3.0")
from gi.repository import Gdk, Gio, GLib, Gtk, Pango, Wnck  # noqa: E402
try:
    from gi.repository import GLibUnix  # noqa: E402
except ImportError:
    GLibUnix = GLib
    GLibUnix.signal_add = GLib.unix_signal_add

APP_ID = "io.github.flipkit.Bubble"
CONFIG = os.path.join(os.environ.get("XDG_CONFIG_HOME", os.path.expanduser("~/.config")),
                      "flipkit", "bubble.json")

BUBBLE = 64          # px, diameter
DRAG_SLOP = 12       # px of movement before a press counts as a drag

# iio-sensor-proxy orientation -> (xrandr rotation, coordinate transformation matrix)
ROTATIONS = {
    "normal":    ("normal",   "1 0 0 0 1 0 0 0 1"),
    "bottom-up": ("inverted", "-1 0 1 0 -1 1 0 0 1"),
    "left-up":   ("left",     "0 -1 1 1 0 0 0 0 1"),
    "right-up":  ("right",    "0 1 0 -1 0 1 0 0 1"),
}

MODE_ICONS = {                       # Adwaita symbolic names
    "laptop": "computer-symbolic",
    "tent": "go-up-symbolic",
    "stand": "video-display-symbolic",
    "tablet": "input-tablet-symbolic",
}

CSS = b"""
.fk-panel {
    background-color: rgba(24, 25, 30, 0.97);
    border: 1px solid rgba(255, 255, 255, 0.10);
    border-radius: 20px;
    padding: 12px;
}
.fk-panel label { color: #e8e8ec; }
.fk-title { font-size: 13px; font-weight: bold; color: #9a9ca6; margin-left: 4px; }
.fk-panel button {
    background-image: none;
    background-color: rgba(255, 255, 255, 0.07);
    border: none;
    box-shadow: none;
    border-radius: 16px;
    padding: 0;
    color: #e8e8ec;
}
.fk-panel button:hover { background-color: rgba(255, 255, 255, 0.12); }
.fk-panel button:active { background-color: rgba(255, 255, 255, 0.20); }
.fk-tile { min-width: 84px; min-height: 84px; }
.fk-tile label { font-size: 12px; margin-top: 6px; color: #e8e8ec; }
.fk-tile.on label, .fk-tile.warn label { color: #ffffff; font-weight: bold; }
.fk-tile.on { background-color: rgba(98, 160, 234, 0.85); }
.fk-tile.on:hover { background-color: rgba(98, 160, 234, 0.95); }
.fk-tile.warn { background-color: rgba(230, 140, 50, 0.85); }
.fk-tile.warn:hover { background-color: rgba(230, 140, 50, 0.95); }
.fk-tile.fk-static:hover, .fk-tile.fk-static:active { background-color: rgba(255, 255, 255, 0.07); }
.fk-tile.fk-static.on:hover, .fk-tile.fk-static.on:active { background-color: rgba(98, 160, 234, 0.85); }
.fk-tile.fk-static.warn:hover, .fk-tile.fk-static.warn:active { background-color: rgba(230, 140, 50, 0.85); }
.fk-launcher { padding: 14px 10px 10px 14px; }
.fk-launcher scrollbar slider { background-color: rgba(255, 255, 255, 0.25); min-width: 4px; }
.fk-panel button.fk-app { background-color: transparent; border-radius: 14px; padding: 8px 4px; }
.fk-panel button.fk-app:hover { background-color: rgba(255, 255, 255, 0.06); }
.fk-panel button.fk-app:active { background-color: rgba(255, 255, 255, 0.16); }
.fk-app label { font-size: 12px; color: #e8e8ec; margin-top: 6px; }
.fk-round { min-width: 56px; min-height: 56px; border-radius: 28px; }
.fk-close { min-width: 36px; min-height: 36px; border-radius: 18px;
            background-color: transparent; }
.fk-desk { font-size: 14px; }
.fk-win-title { font-size: 13px; }
.fk-level { min-width: 44px; min-height: 44px; border-radius: 22px; }
.fk-level.muted { background-color: rgba(230, 140, 50, 0.85); }
.fk-pct { font-size: 12px; color: #9a9ca6; min-width: 36px; }
.fk-panel scale trough { min-height: 8px; border-radius: 4px; border: none;
                         background-color: rgba(255, 255, 255, 0.10); }
.fk-panel scale highlight { border-radius: 4px; background-color: rgba(98, 160, 234, 0.95); }
.fk-panel scale slider { min-width: 26px; min-height: 26px; border-radius: 13px;
                         background-color: #e8e8ec; border: none; box-shadow: none; }
.fk-panel scale.muted highlight { background-color: rgba(154, 156, 166, 0.6); }
.fk-sep { background-color: rgba(255, 255, 255, 0.08); min-height: 1px; margin: 2px 4px; }
.fk-status { color: #c9cbd3; font-size: 12px; margin: 0 4px; }
.fk-panel button:disabled { opacity: 0.4; }
"""


LOG = os.path.join(os.environ.get("XDG_STATE_HOME", os.path.expanduser("~/.local/state")),
                   "flipkit", "bubble.log")
LOG_MAX = 256 * 1024


def log(msg):
    """stdout (often lost: autostart output goes to the VT) and a small log
    file, ~/.local/state/flipkit/bubble.log (rotated to .1 at 256 KiB)."""
    print(msg, flush=True)
    try:
        os.makedirs(os.path.dirname(LOG), exist_ok=True)
        if os.path.exists(LOG) and os.path.getsize(LOG) > LOG_MAX:
            os.replace(LOG, LOG + ".1")
        with open(LOG, "a") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + msg + "\n")
    except OSError:
        pass


# --------------------------------------------------------------- helpers ----

def sh(cmd):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.TimeoutExpired) as e:
        log(f"command failed: {cmd[0]}: {e}")
        return None


def internal_output():
    """Name of the built-in panel (eDP/LVDS/DSI), else the first connected output."""
    r = sh(["xrandr", "--query"])
    if not r:
        return None
    connected = [ln.split()[0] for ln in r.stdout.splitlines() if " connected" in ln]
    for name in connected:
        if name.startswith(("eDP", "LVDS", "DSI")):
            return name
    return connected[0] if connected else None


def touch_devices():
    """xinput ids of absolute pointing devices (touchscreen, stylus): the ones with
    a libinput calibration matrix. Touchpads and mice don't have one."""
    r = sh(["xinput", "list", "--id-only"])
    ids = []
    for dev_id in (r.stdout.split() if r else []):
        p = sh(["xinput", "list-props", dev_id])
        if p and "libinput Calibration Matrix (" in p.stdout \
                and "Coordinate Transformation Matrix (" in p.stdout:
            ids.append(dev_id)
    return ids


# ---------------------------------------------------------------- guard -----

class GuardLink:
    """Live link to the guard: a 'watch' subscription delivers every state
    change immediately; commands go over short separate connections.
    If the guard is down, state is protocol.UNKNOWN_STATE (never 'locked')
    and we reconnect every 2 s.

    Safety net: every second the shown state is cross-checked against the
    state file the guard rewrites on every poll. If they disagree twice in a
    row (a lost push, a wedged connection), the file wins and the watch
    connection is re-established, so the menu can't stay wrong."""

    SYNC_KEYS = ("posture", "mode", "input", "target", "override", "unlocked_by", "dry_run")
    VERIFY_MS = 1000

    def __init__(self, run_dir, on_state):
        self.client = protocol.Client(run_dir)
        self.on_state = on_state
        self.sock = None
        self.buf = b""
        self.watch_src = 0
        self.connected = False
        self.reconnect_src = 0
        self.shown = dict(protocol.UNKNOWN_STATE)
        self.mismatch = 0
        GLib.idle_add(self._connect)
        GLib.timeout_add(self.VERIFY_MS, self._verify)

    def _emit(self, st):
        self.shown = st
        self.on_state(st)

    @classmethod
    def _key(cls, st):
        return tuple(st.get(k) for k in cls.SYNC_KEYS)

    def _verify(self):
        f = self.client.read_state_file()
        if f is None or f.get("stopped"):
            self.mismatch = 0
            return True              # guard down: the socket state already says so
        f["connected"] = self.connected
        if not self.connected:
            f["via"] = "file"
            # Socket unreachable but the guard is alive: show its real state anyway.
            if self._key(f) != self._key(self.shown):
                self._emit(f)
            return True
        if self._key(f) == self._key(self.shown):
            self.mismatch = 0
            return True
        self.mismatch += 1
        if self.mismatch >= 2:       # not just a push still in flight
            log(f"out of sync (shown input={self.shown.get('input')}, "
                f"guard input={f.get('input')}); resyncing")
            self.mismatch = 0
            self.resync()
        return True

    def resync(self):
        """Fetch the authoritative state now and restart the watch subscription."""
        st = self.client.status()
        if not st.get("connected"):
            f = self.client.read_state_file()
            if f is not None:
                st = dict(f, connected=False, via="file")
        self._emit(st)
        self._close()
        self._connect()

    def _connect(self):
        try:
            s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            s.settimeout(1.0)
            s.connect(self.client.sock_path)
            s.sendall(b"watch\n")
            s.setblocking(False)
        except OSError as e:
            if self.connected or self.connected is None:
                log(f"guard not reachable: {e.strerror or e}")
            self._down()
            return False
        self.sock, self.buf, self.connected = s, b"", True
        if self.reconnect_src:
            GLib.source_remove(self.reconnect_src)
            self.reconnect_src = 0
        log("connected to guard")
        self.watch_src = GLib.io_add_watch(
            s.fileno(), GLib.PRIORITY_DEFAULT,
            GLib.IOCondition.IN | GLib.IOCondition.HUP | GLib.IOCondition.ERR, self._readable)
        return False

    def _readable(self, _fd, cond):
        try:
            data = self.sock.recv(65536)
        except BlockingIOError:
            return True
        except OSError:
            data = b""
        if not data:
            log("guard connection closed")
            self._down()
            return False
        self.buf += data
        *lines, self.buf = self.buf.split(b"\n")
        for line in lines:
            try:
                st = json.loads(line)
            except ValueError:
                continue
            st["connected"] = not st.get("stopped", False)
            self._emit(st)
        return True

    def _close(self):
        if self.watch_src:
            GLib.source_remove(self.watch_src)
            self.watch_src = 0
        if self.sock:
            self.sock.close()
            self.sock = None
        self.connected = False

    def _down(self):
        self.watch_src = 0           # its callback returned False: already removed
        self._close()
        f = self.client.read_state_file()
        self._emit(dict(f, connected=False, via="file") if f and not f.get("stopped")
                   else dict(protocol.UNKNOWN_STATE))
        if not self.reconnect_src:
            self.reconnect_src = GLib.timeout_add_seconds(2, self._reconnect)

    def _reconnect(self):
        self.reconnect_src = 0
        if not self.connected:
            self._connect()
        return False



# --------------------------------------------------------------- rotation ---

class Rotator:
    """Follows iio-sensor-proxy's accelerometer orientation while enabled."""

    def __init__(self):
        self.enabled = False      # True in tablet posture
        self.locked = False       # user rotation lock
        self.current = "normal"   # orientation currently applied
        self.pending = None
        self.pending_src = 0
        self.proxy = None
        self.claimed = False
        self.output = internal_output()
        self.devices = None       # resolved lazily (xinput ids)
        try:
            self.proxy = Gio.DBusProxy.new_for_bus_sync(
                Gio.BusType.SYSTEM, Gio.DBusProxyFlags.NONE, None,
                "net.hadess.SensorProxy", "/net/hadess/SensorProxy",
                "net.hadess.SensorProxy", None)
            self.proxy.connect("g-properties-changed", self._on_props)
        except GLib.Error as e:
            log(f"iio-sensor-proxy unavailable, no auto-rotation: {e.message}")
            self.proxy = None

    def _sensor_orientation(self):
        if not self.proxy:
            return None
        v = self.proxy.get_cached_property("AccelerometerOrientation")
        o = v.unpack() if v is not None else None
        return o if o in ROTATIONS else None

    def _on_props(self, _proxy, changed, _invalidated):
        if "AccelerometerOrientation" in changed.keys():
            self._consider(self._sensor_orientation())

    def _consider(self, orientation):
        """Debounce: apply only if the orientation is still the same 400 ms later."""
        if not orientation or not self.enabled or self.locked:
            return
        self.pending = orientation
        if self.pending_src:
            GLib.source_remove(self.pending_src)
        self.pending_src = GLib.timeout_add(400, self._apply_pending)

    def _apply_pending(self):
        self.pending_src = 0
        if self.enabled and not self.locked and self.pending:
            self.apply(self.pending)
        return False

    def _claim(self, on):
        if not self.proxy or on == self.claimed:
            return
        try:
            self.proxy.call_sync("ClaimAccelerometer" if on else "ReleaseAccelerometer",
                                 None, Gio.DBusCallFlags.NONE, 2000, None)
            self.claimed = on
        except GLib.Error as e:
            log(f"accelerometer {'claim' if on else 'release'} failed: {e.message}")

    def set_enabled(self, on):
        if on == self.enabled:
            return
        self.enabled = on
        if on:
            self.locked = False                   # rotation unlocked on every fold
            self._claim(True)
            self._consider(self._sensor_orientation())
        else:
            self._claim(False)
            self.apply("normal")

    def set_locked(self, locked):
        self.locked = locked
        if not locked:
            self._consider(self._sensor_orientation())

    def apply(self, orientation):
        if orientation == self.current:
            return
        rot, matrix = ROTATIONS[orientation]
        if not self.output:
            self.output = internal_output()
        if not self.output:
            return
        r = sh(["xrandr", "--output", self.output, "--rotate", rot])
        if not r or r.returncode != 0:
            log(f"xrandr rotate {rot} failed: {r.stderr.strip() if r else ''}")
            return
        if self.devices is None:
            self.devices = touch_devices()
        for dev in self.devices:
            sh(["xinput", "set-prop", dev, "Coordinate Transformation Matrix", *matrix.split()])
        self.current = orientation
        log(f"rotated to {orientation} ({rot}); touch devices {self.devices}")


# ------------------------------------------------------------- keyboard -----

# ----------------------------------------------------------- desktops -------

class Desktops:
    """Prev/next desktop via EWMH (libwnck).

    Rapid taps: Wnck's notion of the active desktop lags behind our requests,
    so successive taps build on the last *requested* desktop (for 1.5 s), not on
    the possibly stale current one.
    """

    def __init__(self, on_change):
        self.screen = Wnck.Screen.get_default()
        self.screen.force_update()
        self.target = None
        self.target_time = 0.0
        self.screen.connect("active-workspace-changed", lambda *_: on_change())

    def current(self):
        ws = self.screen.get_active_workspace()
        return ws.get_number() if ws else 0

    def count(self):
        return self.screen.get_workspace_count()

    def shown(self):
        """Index to display: the pending target if one is in flight."""
        if self.target is not None and GLib.get_monotonic_time() / 1e6 - self.target_time < 1.5:
            return self.target
        self.target = None
        return self.current()

    def step(self, delta, timestamp):
        """Cycles: next after the last desktop is the first, and vice versa."""
        n = self.count()
        if n < 2:
            return
        new = (self.shown() + delta) % n
        ws = self.screen.get_workspace(new)
        if ws is None:
            return
        self.target = new
        self.target_time = GLib.get_monotonic_time() / 1e6
        ws.activate(timestamp)


class Windows:
    """Cycle through the open windows on the current desktop, like Alt+Tab.

    Uses a stable order (the order windows were opened), so repeated taps walk
    through every window instead of flipping between the last two. Like
    Desktops, rapid taps build on the last *requested* window for 1.5 s.
    """

    def __init__(self, on_change):
        self.screen = Wnck.Screen.get_default()
        self.screen.force_update()
        self.target = None
        self.target_time = 0.0
        for sig in ("active-window-changed", "window-opened", "window-closed",
                    "active-workspace-changed"):
            self.screen.connect(sig, lambda *_: on_change())

    def list(self):
        ws = self.screen.get_active_workspace()
        out = []
        for w in self.screen.get_windows():
            if w.get_window_type() != Wnck.WindowType.NORMAL or w.is_skip_tasklist():
                continue
            if ws is not None and not (w.is_pinned() or w.is_on_workspace(ws)):
                continue
            out.append(w)
        return out

    def shown(self):
        """The window to display: the pending target if one is in flight."""
        wins = self.list()
        if (self.target is not None and self.target in wins
                and GLib.get_monotonic_time() / 1e6 - self.target_time < 1.5):
            return self.target
        self.target = None
        active = self.screen.get_active_window()
        return active if active in wins else None

    def step(self, delta, timestamp):
        wins = self.list()
        if not wins:
            return
        cur = self.shown()
        i = wins.index(cur) if cur in wins else (-1 if delta > 0 else 0)
        w = wins[(i + delta) % len(wins)]
        self.target = w
        self.target_time = GLib.get_monotonic_time() / 1e6
        w.activate(timestamp)        # also un-minimizes

    def icon(self):
        """The window's own 16 px icon, or None."""
        w = self.shown()
        return w.get_mini_icon() if w is not None else None

    def title(self):
        w = self.shown()
        n = len(self.list())
        if w is None:
            return "No window" if n == 0 else f"{n} window{'s' if n != 1 else ''}"
        return w.get_name() or w.get_class_group_name() or "Untitled"


# -------------------------------------------------------------- icons -------

_ICON_THEME = None


def icon(name, size=26, color="#e8e8ec"):
    """Symbolic icon from Adwaita (regardless of the user's theme), recolored."""
    global _ICON_THEME
    if _ICON_THEME is None:
        _ICON_THEME = Gtk.IconTheme()
        _ICON_THEME.set_custom_theme("Adwaita")
    info = _ICON_THEME.lookup_icon(name, size, Gtk.IconLookupFlags.FORCE_SYMBOLIC) \
        or Gtk.IconTheme.get_default().lookup_icon(name, size, Gtk.IconLookupFlags.FORCE_SYMBOLIC)
    if info is None:
        return Gtk.Image.new_from_icon_name("image-missing", Gtk.IconSize.LARGE_TOOLBAR)
    rgba = Gdk.RGBA()
    rgba.parse(color)
    try:
        pixbuf, _ = info.load_symbolic(rgba, None, None, None)
    except GLib.Error:
        pixbuf = info.load_icon()
    return Gtk.Image.new_from_pixbuf(pixbuf)


# ---------------------------------------------------------------- windows ---

def rgba_popup():
    """Undecorated, unmanaged (override-redirect) window with an alpha channel."""
    w = Gtk.Window(type=Gtk.WindowType.POPUP)
    visual = w.get_screen().get_rgba_visual()
    if visual:
        w.set_visual(visual)
    w.set_app_paintable(True)
    w.set_accept_focus(False)       # never steal keyboard focus from apps
    w.connect("draw", _clear_bg)
    return w


def _clear_bg(_w, cr):
    cr.set_operator(0)               # CLEAR: fully transparent window background
    cr.paint()
    cr.set_operator(2)               # OVER
    return False                     # GTK then draws the styled widgets on top


def tap_guard(cb, min_gap=0.3, name=None):
    """Ignore duplicate activations: one touch tap can arrive as two clicks
    (touch + emulated pointer). The gap is counted from when the previous
    action *finished*, because a slow action delays the
    delivery of the duplicate click until after it returns."""
    last = [0.0]

    def mono():
        return GLib.get_monotonic_time() / 1e6

    def handler(_btn):
        if mono() - last[0] < min_gap:
            if name:
                log(f"{name}: ignored duplicate tap")
            return
        last[0] = mono()
        try:
            cb(Gtk.get_current_event_time())
        finally:
            last[0] = mono()
    return handler


class Tile(Gtk.Button):
    """Square tile: icon over a caption. With cb=None it is a status display
    that ignores taps (no click, no press highlight)."""

    def __init__(self, cb, min_gap=0.6, name=None):
        super().__init__()
        self.get_style_context().add_class("fk-tile")
        self.box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, valign=Gtk.Align.CENTER)
        self.img_slot = Gtk.Box(halign=Gtk.Align.CENTER)
        self.label = Gtk.Label()
        self.box.pack_start(self.img_slot, False, False, 0)
        self.box.pack_start(self.label, False, False, 0)
        self.add(self.box)
        if cb is None:
            self.get_style_context().add_class("fk-static")
            self.set_can_focus(False)
            for sig in ("button-press-event", "button-release-event", "touch-event"):
                self.connect(sig, lambda *_: True)      # swallow: never "clicked"
        else:
            self.connect("clicked", tap_guard(cb, min_gap, name))
        self._key = None

    def set(self, icon_name, caption, style=None):
        key = (icon_name, caption, style)
        if key == self._key:
            return
        self._key = key
        for c in self.img_slot.get_children():
            self.img_slot.remove(c)
        self.img_slot.add(icon(icon_name))
        self.label.set_text(caption)
        ctx = self.get_style_context()
        for c in ("on", "warn"):
            ctx.remove_class(c)
        if style:
            ctx.add_class(style)
        self.show_all()


def round_button(icon_name, cb, css="fk-round", size=26):
    b = Gtk.Button()
    b.get_style_context().add_class(css)
    b.add(icon(icon_name, size))
    b.connect("clicked", tap_guard(cb))
    return b


class LevelRow(Gtk.Box):
    """[icon button] [slider] [NN%] for brightness or volume."""

    def __init__(self, on_icon, on_set):
        super().__init__(spacing=6)
        self.on_set = on_set
        self.icon_btn = Gtk.Button()
        self.icon_btn.get_style_context().add_class("fk-level")
        if on_icon:
            self.icon_btn.connect("clicked", tap_guard(lambda _t: on_icon()))
        else:
            self.icon_btn.set_can_focus(False)
            self.icon_btn.set_relief(Gtk.ReliefStyle.NONE)
        self._icon_name = None
        self.pack_start(self.icon_btn, False, False, 0)
        self.scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0, 100, 1)
        self.scale.set_draw_value(False)
        self.scale.set_size_request(220, -1)
        self.scale.set_can_focus(False)
        self._updating = False
        self._pending = None
        self.last_user_change = 0.0
        self.scale.connect("value-changed", self._changed)
        self.pack_start(self.scale, True, True, 0)
        self.pct = Gtk.Label(xalign=1)
        self.pct.get_style_context().add_class("fk-pct")
        self.pack_start(self.pct, False, False, 0)

    def _changed(self, scale):
        if self._updating:
            return
        self.last_user_change = GLib.get_monotonic_time() / 1e6
        self.pct.set_text(f"{int(scale.get_value())}%")
        if self._pending is None:                 # coalesce drags: at most ~15 sets/s
            self._pending = GLib.timeout_add(70, self._apply)

    def _apply(self):
        self._pending = None
        self.on_set(int(self.scale.get_value()))
        return False

    def update(self, percent, icon_name, muted=False):
        """Show a value read from the system (skipped while the user is dragging)."""
        if GLib.get_monotonic_time() / 1e6 - self.last_user_change < 1.0:
            return
        if percent is None:
            self.set_sensitive(False)
            self.pct.set_text("–")
            return
        self.set_sensitive(True)
        self._updating = True
        self.scale.set_value(percent)
        self._updating = False
        self.pct.set_text(f"{percent}%")
        ctx = self.scale.get_style_context()
        (ctx.add_class if muted else ctx.remove_class)("muted")
        bctx = self.icon_btn.get_style_context()
        (bctx.add_class if muted else bctx.remove_class)("muted")
        if icon_name != self._icon_name:
            self._icon_name = icon_name
            child = self.icon_btn.get_child()
            if child:
                self.icon_btn.remove(child)
            self.icon_btn.add(icon(icon_name, 20))
            self.icon_btn.show_all()


class AppLauncher:
    """Full-size popup with a scrollable grid of installed apps. Drag (touch)
    or wheel to scroll; tap an app to start it. Closes after launching."""

    CELL_W, CELL_H, ICON = 104, 108, 48

    def __init__(self, bubble):
        self.b = bubble
        w = self.win = rgba_popup()
        bubble.app.add_window(w)
        sw, sh = bubble._screen_size()
        cols = max(3, min(6, int((sw * 0.9 - 40) // self.CELL_W)))
        width = cols * self.CELL_W + 48
        height = int(min(sh * 0.75, 640))

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        ctx = root.get_style_context()
        ctx.add_class("fk-panel")
        ctx.add_class("fk-launcher")
        w.add(root)

        header = Gtk.Box(spacing=6)
        header.pack_start(icon("view-app-grid-symbolic", 16, "#9a9ca6"), False, False, 0)
        title = Gtk.Label(label="Apps", xalign=0)
        title.get_style_context().add_class("fk-title")
        header.pack_start(title, True, True, 0)
        header.pack_end(round_button("window-close-symbolic", lambda _t: bubble.close_launcher(),
                                     css="fk-close", size=18), False, False, 0)
        root.pack_start(header, False, False, 0)

        self.error = Gtk.Label(xalign=0, wrap=True)
        self.error.get_style_context().add_class("fk-status")

        scroller = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER,
                                      vscrollbar_policy=Gtk.PolicyType.AUTOMATIC)
        scroller.set_kinetic_scrolling(True)          # finger drag scrolls (touchscreens)
        scroller.set_capture_button_press(True)       # a drag on an icon scrolls, not launches
        grid = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, homogeneous=True,
                           min_children_per_line=cols, max_children_per_line=cols,
                           row_spacing=4, column_spacing=4, valign=Gtk.Align.START)
        apps = list_apps()
        for entry in apps:
            grid.add(self._item(entry))
        if not apps:
            grid.add(Gtk.Label(label="No applications found"))
        scroller.add(grid)
        root.pack_start(scroller, True, True, 0)
        root.pack_start(self.error, False, False, 0)

        w.set_default_size(width, height)
        w.set_size_request(width, height)
        w.show_all()
        self.error.hide()
        w.move(max(0, (sw - width) // 2), max(0, (sh - height) // 2))

    def _item(self, entry):
        b = Gtk.Button()
        b.get_style_context().add_class("fk-app")
        b.set_size_request(self.CELL_W - 8, self.CELL_H)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, valign=Gtk.Align.START)
        img = Gtk.Image()
        if entry.icon is not None:
            img.set_from_gicon(entry.icon, Gtk.IconSize.DIALOG)
        else:
            img.set_from_icon_name("application-x-executable", Gtk.IconSize.DIALOG)
        img.set_pixel_size(self.ICON)
        label = Gtk.Label(label=entry.name, justify=Gtk.Justification.CENTER,
                          wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR,
                          ellipsize=Pango.EllipsizeMode.END, lines=2,
                          max_width_chars=11, width_chars=11)
        box.pack_start(img, False, False, 0)
        box.pack_start(label, False, False, 0)
        b.add(box)
        b.set_tooltip_text(entry.name)
        b.connect("clicked", tap_guard(lambda t: self._launch(entry, t), min_gap=1.0))
        return b

    def _launch(self, entry, timestamp):
        ctx = Gdk.Display.get_default().get_app_launch_context()
        ctx.set_timestamp(timestamp)
        ok, msg = launch(entry, ctx)
        log(f"launch {entry.id}: {'ok' if ok else msg}")
        if ok:
            self.b.close_launcher()
        else:
            self.error.set_text(f"Couldn't start {entry.name}: {msg}")
            self.error.show()

    def destroy(self):
        self.win.destroy()


class Panel:
    """The menu that opens from the bubble. Built once per opening, updated in place."""

    def __init__(self, bubble):
        self.b = bubble
        w = self.win = rgba_popup()
        bubble.app.add_window(w)

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        root.get_style_context().add_class("fk-panel")
        w.add(root)

        header = Gtk.Box(spacing=6)
        self.mode_icon = Gtk.Box()
        header.pack_start(self.mode_icon, False, False, 0)
        self.title = Gtk.Label(xalign=0)
        self.title.get_style_context().add_class("fk-title")
        header.pack_start(self.title, True, True, 0)
        header.pack_end(round_button("window-close-symbolic", lambda _t: bubble.close_menu(),
                                     css="fk-close", size=18), False, False, 0)
        root.pack_start(header, False, False, 0)

        tiles = Gtk.Box(spacing=8, homogeneous=True)
        self.t_apps = Tile(lambda _t: bubble.open_launcher())
        self.t_apps.set("view-app-grid-symbolic", "Apps")
        self.t_kbd = Tile(lambda _t: self._act(bubble.kbd.toggle))
        self.t_keys = Tile(None)      # status only: shows whether the guard has them locked
        self.t_rot = Tile(lambda _t: self._act(lambda: bubble.rot.set_locked(not bubble.rot.locked)))
        for t in (self.t_apps, self.t_kbd, self.t_keys, self.t_rot):
            tiles.pack_start(t, True, True, 0)
        root.pack_start(tiles, False, False, 0)

        desk = Gtk.Box(spacing=8)
        desk.pack_start(round_button("go-previous-symbolic",
                                     lambda t: self._desk(-1, t)), False, False, 0)
        self.desk_label = Gtk.Label()
        self.desk_label.get_style_context().add_class("fk-desk")
        desk.pack_start(self.desk_label, True, True, 0)
        desk.pack_end(round_button("go-next-symbolic",
                                   lambda t: self._desk(+1, t)), False, False, 0)
        root.pack_start(desk, False, False, 0)

        wrow = Gtk.Box(spacing=8)
        wrow.pack_start(round_button("go-previous-symbolic",
                                     lambda t: self._win(-1, t)), False, False, 0)
        mid = Gtk.Box(spacing=6, halign=Gtk.Align.CENTER)
        self.win_icon = Gtk.Image()
        self.win_label = Gtk.Label(ellipsize=Pango.EllipsizeMode.END, max_width_chars=20)
        self.win_label.get_style_context().add_class("fk-win-title")
        mid.pack_start(self.win_icon, False, False, 0)
        mid.pack_start(self.win_label, False, True, 0)
        wrow.pack_start(mid, True, True, 0)
        wrow.pack_end(round_button("go-next-symbolic",
                                   lambda t: self._win(+1, t)), False, False, 0)
        root.pack_start(wrow, False, False, 0)

        sep = Gtk.Box()
        sep.get_style_context().add_class("fk-sep")
        root.pack_start(sep, False, False, 0)
        light, vol = bubble.brightness, bubble.volume
        self.r_light = LevelRow(None, light.set)
        self.r_vol = LevelRow(lambda: self._level(vol.toggle_mute()), vol.set)
        if light.available:
            root.pack_start(self.r_light, False, False, 0)
        if vol.available:
            root.pack_start(self.r_vol, False, False, 0)
        self.level_src = GLib.timeout_add(1000, self._poll_levels)   # hardware keys etc.

        self.status = Gtk.Label(xalign=0, wrap=True, max_width_chars=34)
        self.status.get_style_context().add_class("fk-status")
        root.pack_start(self.status, False, False, 0)


        w.show_all()
        self._mode_key = None
        self._poll_levels()
        self.refresh()

    def _act(self, fn):
        fn()
        self.refresh()

    def _level(self, _ok):
        self.r_light.last_user_change = self.r_vol.last_user_change = 0
        self._poll_levels()

    def _poll_levels(self):
        b = self.b
        if b.brightness.available:
            self.r_light.update(b.brightness.get(), "display-brightness-symbolic")
        if b.volume.available:
            pct, muted = b.volume.get()
            self.r_vol.update(pct, volume_icon(pct, muted), muted)
        return True

    def _win(self, delta, timestamp):
        self.b.windows.step(delta, timestamp)
        self.refresh()

    def _desk(self, delta, timestamp):
        self.b.desktops.step(delta, timestamp)
        self.refresh()


    def refresh(self):
        b = self.b
        st = b.state
        mode = st.get("mode", "laptop")
        folded = st.get("posture") == "tablet"
        if mode != self._mode_key:
            self._mode_key = mode
            for c in self.mode_icon.get_children():
                self.mode_icon.remove(c)
            self.mode_icon.add(icon(MODE_ICONS.get(mode, "computer-symbolic"), 16, "#9a9ca6"))
            self.mode_icon.show_all()
        self.title.set_text(f"{protocol.MODE_TITLES.get(mode, mode)} mode")

        if not st.get("connected", False) and st.get("via") == "file":
            self.status.set_text("Can't reach the guard's control socket; showing its state file.")
        elif not st.get("connected", False):
            self.status.set_text("Guard service not running: keyboard is not managed.")
        elif st.get("input") == "partial":
            self.status.set_text("Locking: waiting for keys on the keyboard to be released.")
        elif st.get("input") == "unlocked" and folded:
            who = st.get("unlocked_by")
            how = {"gui": "from this menu", "cli": "from the command line"}.get(
                who, f"with {who}" if who else "")
            self.status.set_text(f"Keyboard unlocked {how}. It locks again next time you fold.")
        elif st.get("dry_run"):
            self.status.set_text("Guard is in dry-run: nothing is actually blocked.")
        else:
            self.status.set_text("")
        self.status.set_visible(bool(self.status.get_text()))

        self.t_rot.set_sensitive(folded)
        vis = b.kbd.visible()
        self.t_kbd.set("input-keyboard-symbolic", "Keyboard", "on" if vis else None)
        if b.kbd.error:
            self.t_kbd.set_sensitive(False)
        inp = b.state.get("input")
        if not st.get("connected", False) and st.get("via") != "file":
            self.t_keys.set("changes-allow-symbolic", "Not managed", None)
        elif inp == "locked":
            self.t_keys.set("changes-prevent-symbolic", "Keys locked", "on")
        elif inp == "partial":
            self.t_keys.set("changes-prevent-symbolic", "Locking…", "warn")
        else:
            self.t_keys.set("changes-allow-symbolic", "Keys unlocked", "warn")
        if b.rot.locked:
            self.t_rot.set("rotation-locked-symbolic", "Rotation locked", "on")
        else:
            self.t_rot.set("rotation-allowed-symbolic", "Auto-rotate", None)
        d = b.desktops
        self.desk_label.set_text(f"Desktop {d.shown() + 1} of {d.count()}")
        self.win_label.set_text(b.windows.title())
        pix = b.windows.icon()
        if pix is not None:
            self.win_icon.set_from_pixbuf(pix)
        else:
            self.win_icon.set_from_icon_name("view-restore-symbolic", Gtk.IconSize.MENU)

    def destroy(self):
        GLib.source_remove(self.level_src)
        self.win.destroy()


class Bubble:
    def __init__(self, app, run_dir, rotator, keyboard, show_in_laptop=False):
        self.app, self.rot, self.kbd = app, rotator, keyboard
        self.brightness, self.volume = Brightness(), Volume()
        keyboard.on_change = lambda _vis: self.menu and self.menu.refresh()
        self.show_in_laptop = show_in_laptop
        self.posture = None
        self.visible = False
        self.state = dict(protocol.UNKNOWN_STATE)
        self.menu = None
        self.launcher = None
        self.press = None          # (x_root, y_root, win_x, win_y) at press
        self.dragging = False
        self.rel = self._load_pos()

        w = self.win = rgba_popup()
        app.add_window(w)
        w.set_default_size(BUBBLE, BUBBLE)
        w.set_size_request(BUBBLE, BUBBLE)
        w.add_events(Gdk.EventMask.BUTTON_PRESS_MASK | Gdk.EventMask.BUTTON_RELEASE_MASK
                     | Gdk.EventMask.POINTER_MOTION_MASK)
        w.connect("draw", self._draw)
        self.desktops = Desktops(lambda: self.menu and self.menu.refresh())
        self.windows = Windows(lambda: self.menu and self.menu.refresh())
        w.connect("button-press-event", self._on_press)
        w.connect("motion-notify-event", self._on_motion)
        w.connect("button-release-event", self._on_release)
        Gdk.Screen.get_default().connect("size-changed", lambda *_: self._place())

        self.guard = GuardLink(run_dir, self.on_state)
        self.on_state(self.state)
        GLib.timeout_add(500, self._keep_on_top)

    # --- position (stored as fractions so it survives rotation) ---
    def _load_pos(self):
        try:
            with open(CONFIG) as f:
                d = json.load(f)
            return float(d["x"]), float(d["y"])
        except (OSError, ValueError, KeyError, TypeError):
            return 0.97, 0.5

    def _save_pos(self):
        try:
            os.makedirs(os.path.dirname(CONFIG), exist_ok=True)
            with open(CONFIG, "w") as f:
                json.dump({"x": self.rel[0], "y": self.rel[1]}, f)
        except OSError:
            pass

    def _screen_size(self):
        root = Gdk.get_default_root_window()
        return root.get_width(), root.get_height()

    def _place(self):
        sw, sh = self._screen_size()
        x = int(self.rel[0] * (sw - BUBBLE))
        y = int(self.rel[1] * (sh - BUBBLE))
        self.win.move(max(0, min(x, sw - BUBBLE)), max(0, min(y, sh - BUBBLE)))
        if self.menu:
            self._place_menu()

    # --- drawing ---
    def _draw(self, _w, cr):
        cr.set_operator(0)                       # CLEAR
        cr.paint()
        cr.set_operator(2)                       # OVER
        r = BUBBLE / 2
        locked = self.state.get("input") == "locked"
        cr.arc(r, r, r - 2, 0, 6.2832)
        cr.set_source_rgba(0.12, 0.12, 0.14, 0.45)
        cr.fill_preserve()
        cr.set_line_width(2.5)
        if locked:
            cr.set_source_rgba(1, 1, 1, 0.75)
        else:
            cr.set_source_rgba(1.0, 0.65, 0.3, 0.9)   # orange ring = keyboard unlocked
        cr.stroke()
        cr.set_source_rgba(1, 1, 1, 0.85)
        for dx in (-11, 0, 11):                  # three dots: "menu"
            cr.arc(r + dx, r - 5, 3.0, 0, 6.2832)
            cr.fill()
        text = self.state.get("mode", "laptop").upper()   # current mode
        cr.select_font_face("Sans", 0, 1)        # normal, bold
        cr.set_font_size(9)
        ext = cr.text_extents(text)
        cr.move_to(r - ext.width / 2 - ext.x_bearing, r + 14)
        cr.set_source_rgba(1, 1, 1, 0.75)
        cr.show_text(text)
        return True

    # --- touch / mouse ---
    def _on_press(self, w, ev):
        if ev.button != 1:
            return False
        x, y = w.get_position()
        self.press = (ev.x_root, ev.y_root, x, y)
        self.dragging = False
        return True

    def _on_motion(self, w, ev):
        if not self.press:
            return False
        px, py, wx, wy = self.press
        dx, dy = ev.x_root - px, ev.y_root - py
        if not self.dragging and (abs(dx) > DRAG_SLOP or abs(dy) > DRAG_SLOP):
            self.dragging = True
            self.close_menu()
        if self.dragging:
            sw, sh = self._screen_size()
            nx = max(0, min(int(wx + dx), sw - BUBBLE))
            ny = max(0, min(int(wy + dy), sh - BUBBLE))
            w.move(nx, ny)
        return True

    def _on_release(self, w, ev):
        if not self.press or ev.button != 1:
            return False
        self.press = None
        if self.dragging:
            self.dragging = False
            sw, sh = self._screen_size()
            x, y = w.get_position()
            self.rel = (x / max(1, sw - BUBBLE), y / max(1, sh - BUBBLE))
            self._save_pos()
        else:
            self.toggle_menu()
        return True

    # --- state (pushed by the guard) ---
    def on_state(self, st):
        self.state = st
        posture = st.get("posture") == "tablet"
        if posture != self.posture:
            self.posture = posture
            log(f"posture: {'folded' if posture else 'laptop'} (mode {st.get('mode')})")
            self.rot.set_enabled(posture)
            if not posture:
                self.kbd.hide()
        want = posture or (self.show_in_laptop and st.get("connected", False))
        if want != self.visible:
            self.visible = want
            if want:
                self._place()
                self.win.show_all()
            else:
                self.close_menu()
                self.close_launcher()
                self.win.hide()
        self.win.queue_draw()
        if self.menu:
            self.menu.refresh()

    def _keep_on_top(self):
        """Override-redirect windows aren't stacked by the WM: re-raise them."""
        if self.visible:
            gw = self.win.get_window()
            if gw:
                gw.raise_()
            for pop in (self.menu, self.launcher):
                if pop:
                    pw = pop.win.get_window()
                    if pw:
                        pw.raise_()
        return True

    # --- menu ---
    def toggle_menu(self):
        if self.launcher:               # tapping the bubble closes the launcher
            self.close_launcher()
            return
        if self.menu:
            self.close_menu()
        else:
            self.open_menu()

    def open_menu(self):
        self.close_menu()
        self.menu = Panel(self)
        self._place_menu()

    def close_menu(self):
        if self.menu:
            self.menu.destroy()
            self.menu = None

    # --- app launcher ---
    def open_launcher(self):
        self.close_launcher()
        self.close_menu()               # one popup at a time; the bubble reopens the menu
        self.launcher = AppLauncher(self)

    def close_launcher(self):
        if self.launcher:
            self.launcher.destroy()
            self.launcher = None


    def _place_menu(self):
        if not self.menu:
            return
        sw, sh = self._screen_size()
        bx, by = self.win.get_position()
        mw, mh = self.menu.win.get_size()
        # Open toward the screen centre so it stays on screen.
        x = bx - mw - 10 if bx + BUBBLE / 2 > sw / 2 else bx + BUBBLE + 10
        y = by + BUBBLE / 2 - mh / 2
        self.menu.win.move(int(max(0, min(x, sw - mw))), int(max(0, min(y, sh - mh))))


class App(Gtk.Application):
    def __init__(self, run_dir, open_menu=False, show_in_laptop=False):
        # --open-menu (debug) runs beside an installed bubble instead of handing off to it
        flags = Gio.ApplicationFlags.NON_UNIQUE if open_menu else Gio.ApplicationFlags.FLAGS_NONE
        super().__init__(application_id=APP_ID, flags=flags)
        self.run_dir = run_dir
        self.open_menu_at_start = open_menu
        self.show_in_laptop = show_in_laptop
        self.bubble = None

    def do_startup(self):
        Gtk.Application.do_startup(self)
        provider = Gtk.CssProvider()
        provider.load_from_data(CSS)
        Gtk.StyleContext.add_provider_for_screen(Gdk.Screen.get_default(), provider,
                                                 Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)

    def do_activate(self):
        if self.bubble:
            return
        self.hold()                              # keep running while the bubble is hidden
        self.bubble = Bubble(self, self.run_dir, Rotator(), Keyboard(), self.show_in_laptop)
        log(f"flipkit bubble running (guard at {self.run_dir})")
        if self.open_menu_at_start:
            GLib.timeout_add(1500, lambda: (self.bubble.visible and self.bubble.open_menu(), False)[1])


def build_parser():
    ap = argparse.ArgumentParser(prog="flipkit bubble", description=__doc__.split("\n")[0])
    ap.add_argument("--run-dir", default=protocol.RUN_DIR,
                    help=f"guard runtime dir (default {protocol.RUN_DIR})")
    ap.add_argument("--show-in-laptop", action="store_true",
                    help="keep the bubble visible in laptop mode too")
    ap.add_argument("--replace", action="store_true",
                    help="stop an already running bubble first (e.g. after upgrading)")
    ap.add_argument("--open-menu", action="store_true", help=argparse.SUPPRESS)  # debug/screenshots
    return ap


def stop_other_bubbles(timeout=3.0):
    """SIGTERM this user's other 'flipkit bubble' processes on the same X
    display and wait for them. Matches on argv (a python interpreter running
    .../flipkit bubble), never on a shell command line that merely contains
    the words."""
    import signal
    me, uid, pids = os.getpid(), os.getuid(), []
    display = os.environ.get("DISPLAY", "").encode()
    for d in os.listdir("/proc"):
        if not d.isdigit() or int(d) == me:
            continue
        try:
            if os.stat(f"/proc/{d}").st_uid != uid:
                continue
            with open(f"/proc/{d}/cmdline", "rb") as f:
                argv = f.read().split(b"\0")
            with open(f"/proc/{d}/environ", "rb") as f:
                env = f.read().split(b"\0")
        except OSError:
            continue
        names = [os.path.basename(x).decode(errors="replace") for x in argv[:8]]
        if names and names[0].startswith("python") and "bubble" in names \
                and any(n == "flipkit" or n == "__main__.py" for n in names) \
                and b"DISPLAY=" + display in env:
            pids.append(int(d))
    for pid in pids:
        try:
            os.kill(pid, signal.SIGTERM)
            log(f"--replace: stopping bubble pid {pid}")
        except OSError:
            pass
    end = time.monotonic() + timeout
    while pids and time.monotonic() < end:
        pids = [p for p in pids if os.path.exists(f"/proc/{p}")]
        time.sleep(0.05)


def run(argv=None):
    a = build_parser().parse_args(argv)
    if a.replace:
        stop_other_bubbles()
    app = App(a.run_dir, a.open_menu, a.show_in_laptop)
    GLibUnix.signal_add(GLib.PRIORITY_DEFAULT, 15, app.quit)   # SIGTERM
    GLibUnix.signal_add(GLib.PRIORITY_DEFAULT, 2, app.quit)    # SIGINT
    try:
        return app.run([sys.argv[0]])
    finally:
        # Never leave the screen rotated if we exit.
        if app.bubble and app.bubble.rot.current != "normal":
            app.bubble.rot.apply("normal")
