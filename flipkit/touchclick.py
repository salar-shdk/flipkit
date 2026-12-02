"""Make double-tap work with a finger while folded.

GTK only turns two presses into a double-click when they land within
Net/DoubleClickDistance pixels of each other (5 px by default in Xfce). A
mouse manages that; two finger taps almost never do, so double-tapping a
folder in Thunar (or any GTK app) just selects it twice.

While folded we raise the distance to a finger-sized value through xfconf
(xfsettingsd pushes it to every running app live), and put the user's own value
back when unfolded or when the bubble exits. The original value is saved to a
file first, so a crash while folded is repaired at the next start.
Does nothing unless Xfce's settings daemon (xfsettingsd) runs on this same X
display and D-Bus session, so test runs on a private display never touch the
real desktop settings.
"""

import json
import os
import shutil
import subprocess

PROP = "/Net/DoubleClickDistance"
TOUCH_DISTANCE = 32          # px; GTK default is 5
SAVED = os.path.join(os.environ.get("XDG_STATE_HOME", os.path.expanduser("~/.local/state")),
                     "flipkit", "double-click.json")


def xfsettingsd_here():
    """True if this user's xfsettingsd serves our DISPLAY over our session bus."""
    want = {b"DISPLAY=" + os.environ.get("DISPLAY", "").encode(),
            b"DBUS_SESSION_BUS_ADDRESS=" + os.environ.get("DBUS_SESSION_BUS_ADDRESS", "").encode()}
    uid = os.getuid()
    for d in os.listdir("/proc"):
        if not d.isdigit():
            continue
        try:
            if os.stat(f"/proc/{d}").st_uid != uid:
                continue
            with open(f"/proc/{d}/comm", "rb") as f:
                if f.read().strip() != b"xfsettingsd":
                    continue
            with open(f"/proc/{d}/environ", "rb") as f:
                env = set(f.read().split(b"\0"))
        except OSError:
            continue
        if want <= env:
            return True
    return False


def _xfconf(*args):
    return subprocess.run(["xfconf-query", "-c", "xsettings", "-p", PROP, *args],
                          capture_output=True, text=True, timeout=5)


class TouchDoubleClick:
    def __init__(self, saved=SAVED, run=None, available=None):
        self.saved = saved
        self.run = run or _xfconf
        if available is None:
            available = shutil.which("xfconf-query") is not None and xfsettingsd_here()
        self.available = available
        self.active = False

    def _get(self):
        r = self.run()
        try:
            return int(r.stdout.strip()) if r.returncode == 0 else None
        except ValueError:
            return None

    def _set(self, value):
        # -n -t int creates the property if Xfce never stored it.
        r = self.run("-n", "-t", "int", "-s", str(value))
        if r.returncode != 0:
            r = self.run("-s", str(value))
        return r.returncode == 0

    def _read_saved(self):
        try:
            with open(self.saved) as f:
                v = json.load(f).get("distance")
            return v if isinstance(v, int) else None
        except (OSError, ValueError, AttributeError):
            return None

    def enable(self):
        """Folded: finger-friendly distance (remembering the user's value)."""
        if not self.available or self.active:
            return
        orig = self._read_saved()
        if orig is None:
            orig = self._get()
            if orig is None:
                return
            if orig >= TOUCH_DISTANCE:       # already generous: leave it alone
                return
            try:
                os.makedirs(os.path.dirname(self.saved), exist_ok=True)
                tmp = self.saved + ".tmp"
                with open(tmp, "w") as f:
                    json.dump({"distance": orig}, f)
                os.replace(tmp, self.saved)
            except OSError:
                return                       # can't promise to restore: don't change it
        if self._set(TOUCH_DISTANCE):
            self.active = True

    def restore(self):
        """Laptop / exit / startup after a crash: put the user's value back."""
        if not self.available:
            return
        orig = self._read_saved()
        if orig is not None and self._set(orig):
            try:
                os.unlink(self.saved)
            except OSError:
                pass
        self.active = False
