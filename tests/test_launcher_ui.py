"""App launcher UI on a private Xvfb display.

Regression: toggling a favorite used to rebuild the app grid, destroying the
button under the user's finger; GTK's scrolled window then stayed stuck in a
half-finished touch and the list could no longer be scrolled. Toggling must
only show/hide widgets, never destroy any in the scrolled list.
Skipped if Xvfb is not installed.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")

CHILD = r'''
import json, sys
sys.path.insert(0, sys.argv[1])
from flipkit import bubble
from flipkit.bubble import AppLauncher, Gtk, GLib

class StubApp:
    def add_window(self, w): pass

class StubBubble:
    app = StubApp()
    def _screen_size(self): return 1280, 800
    def close_launcher(self): pass

L = AppLauncher(StubBubble())
res = {"apps": len(L.apps)}
destroyed = []
for child in L.all_grid.get_children():
    child.connect("destroy", lambda *_: destroyed.append(1))
before = len(L.all_grid.get_children())
if len(L.apps) >= 3:
    a, b, c = L.apps[:3]
    L._toggle_fav(a); L._toggle_fav(b); L._toggle_fav(a); L._toggle_fav(c); L._toggle_fav(a)
    L._toggle_edit(); L._toggle_edit()
res["destroyed"] = len(destroyed)
res["same_children"] = before == len(L.all_grid.get_children())
res["favs"] = list(L.favs.ids)
visible = [cid for cid, (child, _s) in L.fav_items.items() if child.get_visible()]
res["fav_row"] = visible
res["badges"] = sorted(i for i, s in L.stars.items() if s.get_visible())
res["names"] = [x.id for x in L.apps[:3]]
print(json.dumps(res))
'''


@unittest.skipUnless(shutil.which("Xvfb"), "needs Xvfb")
class LauncherUI(unittest.TestCase):
    def test_toggling_favorites_never_destroys_list_widgets(self):
        r, w = os.pipe()
        xvfb = subprocess.Popen(["Xvfb", "-displayfd", str(w), "-screen", "0", "1280x800x24",
                                 "-nolisten", "tcp"], pass_fds=(w,),
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        os.close(w)
        self.addCleanup(lambda: (xvfb.terminate(), xvfb.wait(5)))
        disp = ":" + os.read(r, 32).decode().strip()
        os.close(r)
        cfg = tempfile.mkdtemp()                    # never touch the real favorites
        env = dict(os.environ, DISPLAY=disp, GDK_BACKEND="x11", XDG_CONFIG_HOME=cfg,
                   XDG_STATE_HOME=cfg)
        env.pop("WAYLAND_DISPLAY", None)
        out = subprocess.run([sys.executable, "-I", "-B", "-c", CHILD, ROOT], env=env,
                             capture_output=True, text=True, timeout=30)
        lines = [l for l in out.stdout.splitlines() if l.startswith("{")]
        self.assertTrue(lines, out.stdout + out.stderr)
        res = json.loads(lines[-1])
        if res["apps"] < 3:
            self.skipTest("fewer than 3 apps installed")
        a, b, c = res["names"]
        self.assertEqual(res["destroyed"], 0)
        self.assertTrue(res["same_children"])
        self.assertEqual(res["favs"], [b, c, a])        # a: added, removed, re-added at the end
        self.assertEqual(res["fav_row"], [b, c, a])
        self.assertEqual(res["badges"], sorted([a, b, c]))


if __name__ == "__main__":
    unittest.main(verbosity=1)
