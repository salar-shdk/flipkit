"""Screen brightness and audio volume backends for the bubble menu.

Brightness: reads /sys/class/backlight and sets it through systemd-logind
(org.freedesktop.login1.Session.SetBrightness), which any user may call for
their own active session, so no root, udev rule or extra package is needed.
Falls back to brightnessctl if logind refuses.

Volume: PipeWire's wpctl on the default sink (falls back to pactl).
Volume is capped at 100%.
"""

import os
import re
import shutil
import subprocess

BACKLIGHT = "/sys/class/backlight"
TYPE_ORDER = {"firmware": 0, "platform": 1, "raw": 2}     # kernel's recommended order


def _run(cmd, timeout=2):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return r.returncode == 0, r.stdout
    except (OSError, subprocess.SubprocessError):
        return False, ""


def _read_int(path):
    with open(path) as f:
        return int(f.read().strip())


class Brightness:
    MIN_PERCENT = 1          # never turn the panel fully off from a touch menu

    def __init__(self, root=BACKLIGHT, bus=None):
        self.root = root
        self.bus = bus       # Gio system bus (optional; created on first use)
        self.device = self._pick()

    def _pick(self):
        try:
            names = os.listdir(self.root)
        except OSError:
            return None

        def rank(n):
            try:
                with open(os.path.join(self.root, n, "type")) as f:
                    return TYPE_ORDER.get(f.read().strip(), 9)
            except OSError:
                return 9
        names.sort(key=rank)
        return names[0] if names else None

    @property
    def available(self):
        return self.device is not None

    def _max(self):
        return _read_int(os.path.join(self.root, self.device, "max_brightness"))

    def get(self):
        """Percent 0-100, or None."""
        if not self.device:
            return None
        try:
            cur = _read_int(os.path.join(self.root, self.device, "brightness"))
            return round(cur * 100 / self._max())
        except (OSError, ValueError, ZeroDivisionError):
            return None

    def set(self, percent):
        if not self.device:
            return False
        percent = max(self.MIN_PERCENT, min(100, percent))
        try:
            mx = self._max()
        except (OSError, ValueError):
            return False
        value = max(1, round(mx * percent / 100))
        return self._logind(value) or _run(["brightnessctl", "-q", "-d", self.device,
                                            "set", str(value)])[0]

    def _logind(self, value):
        try:
            from gi.repository import Gio, GLib
            if self.bus is None:
                self.bus = Gio.bus_get_sync(Gio.BusType.SYSTEM, None)
            self.bus.call_sync("org.freedesktop.login1", "/org/freedesktop/login1/session/auto",
                               "org.freedesktop.login1.Session", "SetBrightness",
                               GLib.Variant("(ssu)", ("backlight", self.device, value)),
                               None, Gio.DBusCallFlags.NONE, 2000, None)
            return True
        except Exception:     # GLib.Error, no session, no gi
            return False


class Volume:
    SINK_WP, SINK_PA = "@DEFAULT_AUDIO_SINK@", "@DEFAULT_SINK@"

    def __init__(self):
        self.tool = "wpctl" if shutil.which("wpctl") else "pactl" if shutil.which("pactl") else None

    @property
    def available(self):
        return self.tool is not None

    def get(self):
        """(percent, muted) or (None, False)."""
        if self.tool == "wpctl":
            ok, out = _run(["wpctl", "get-volume", self.SINK_WP])
            return parse_wpctl(out) if ok else (None, False)
        if self.tool == "pactl":
            ok, out = _run(["pactl", "get-sink-volume", self.SINK_PA])
            ok2, mute = _run(["pactl", "get-sink-mute", self.SINK_PA])
            m = re.search(r"(\d+)%", out) if ok else None
            return (int(m.group(1)) if m else None), ("yes" in mute if ok2 else False)
        return None, False

    def set(self, percent):
        percent = max(0, min(100, round(percent)))
        if self.tool == "wpctl":
            return _run(["wpctl", "set-volume", "-l", "1.0", self.SINK_WP, f"{percent / 100:.2f}"])[0]
        if self.tool == "pactl":
            return _run(["pactl", "set-sink-volume", self.SINK_PA, f"{percent}%"])[0]
        return False

    def set_muted(self, muted):
        if self.tool == "wpctl":
            return _run(["wpctl", "set-mute", self.SINK_WP, "1" if muted else "0"])[0]
        if self.tool == "pactl":
            return _run(["pactl", "set-sink-mute", self.SINK_PA, "1" if muted else "0"])[0]
        return False

    def toggle_mute(self):
        _pct, muted = self.get()
        return self.set_muted(not muted)


def parse_wpctl(out):
    """'Volume: 0.43 [MUTED]' -> (43, True)."""
    m = re.search(r"Volume:\s*([\d.]+)", out)
    if not m:
        return None, False
    return round(float(m.group(1)) * 100), "MUTED" in out


def volume_icon(percent, muted):
    if muted or not percent:
        return "audio-volume-muted-symbolic"
    if percent < 34:
        return "audio-volume-low-symbolic"
    if percent < 67:
        return "audio-volume-medium-symbolic"
    return "audio-volume-high-symbolic"
