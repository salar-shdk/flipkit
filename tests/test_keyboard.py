"""End-to-end test of the on-screen keyboard on a private Xvfb display:
a text field has focus, we click keys of the flipkit keyboard with XTest and
check what the text field received. Never touches the real screen.
Skipped if Xvfb is not installed. (Xvfb ignores extra XKB layout groups, so
layout switching is checked against the live keymap by tools/ only.)"""
import os
import shutil
import subprocess
import sys
import unittest

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")

CHILD = r'''
import json, sys
sys.path.insert(0, sys.argv[1])
import gi
gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GLib, Gtk
from flipkit.keyboard import Keyboard

win = Gtk.Window(); entry = Gtk.Entry(); win.add(entry); win.move(100, 100); win.show_all()
kb = Keyboard(reserve_space=True)
result = {}
steps = []

def click(code=None, kind="key"):
    steps.append(lambda: kb.x.click(*kb.key_center(code, kind)))

def check(name, fn):
    steps.append(lambda: result.__setitem__(name, fn()))

steps.append(lambda: (win.get_window().focus(0), kb.show()))
for code in (35, 23):                     # h i
    click(code)
click("shift", "mod"); click(2)           # Shift(one-shot) + 1 -> !
click(2)                                  # shift released -> 1
click("ctrl", "mod"); click(30)           # Ctrl+A selects all (no text change)
click(14)                                 # Backspace on selection -> clears
check("after_clear", lambda: entry.get_text())
for code in (35, 23):
    click(code)
check("label_a_group0", lambda: kb._label(30)[0])
click(kind="lang")                        # one layout on Xvfb: must be a harmless no-op
check("group", lambda: kb.x.group())
click("shift", "mod"); click("shift", "mod")   # locked shift
click(35); click(23)
pressed = []
entry.connect("key-press-event", lambda _w, e: pressed.append(Gdk.keyval_name(e.keyval)))
click(99)                                 # PrtSc on the top row
check("prtsc_sent_print", lambda: "Print" in pressed)
for code in (103, 105, 108, 106):         # half-height arrows: Up, Left, Down, Right
    click(code)
check("arrows", lambda: [k for k in pressed if k in ("Up", "Left", "Down", "Right")])
check("focus_kept", lambda: entry.has_focus() and win.is_active() or entry.has_focus())
check("strut_height_ok", lambda: kb.geom[3] > 200)
check("text", lambda: entry.get_text())

def run(i=0):
    if i < len(steps):
        steps[i]()
        GLib.timeout_add(120, run, i + 1)
    else:
        print(json.dumps(result)); Gtk.main_quit()
    return False

GLib.timeout_add(500, run)
GLib.timeout_add(15000, Gtk.main_quit)
Gtk.main()
'''


@unittest.skipUnless(shutil.which("Xvfb") and shutil.which("setxkbmap"), "needs Xvfb")
class KeyboardE2E(unittest.TestCase):
    def test_typing(self):
        r, w = os.pipe()
        xvfb = subprocess.Popen(["Xvfb", "-displayfd", str(w), "-screen", "0", "1920x1200x24",
                                 "-nolisten", "tcp"], pass_fds=(w,),
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        os.close(w)
        self.addCleanup(lambda: (xvfb.terminate(), xvfb.wait(5)))
        disp = ":" + os.read(r, 32).decode().strip()
        os.close(r)
        env = dict(os.environ, DISPLAY=disp, GDK_BACKEND="x11")
        env.pop("WAYLAND_DISPLAY", None)
        out = subprocess.run([sys.executable, "-I", "-B", "-c", CHILD, ROOT], env=env,
                             capture_output=True, text=True, timeout=30)
        lines = [l for l in out.stdout.splitlines() if l.startswith("{")]
        self.assertTrue(lines, out.stdout + out.stderr)
        import json
        res = json.loads(lines[-1])
        self.assertEqual(res["after_clear"], "")
        self.assertEqual(res["label_a_group0"], "a")
        self.assertEqual(res["group"], 0)
        self.assertTrue(res["strut_height_ok"])
        self.assertEqual(res["text"], "hiHI")
        self.assertTrue(res["prtsc_sent_print"])
        self.assertEqual(res["arrows"], ["Up", "Left", "Down", "Right"])


if __name__ == "__main__":
    unittest.main(verbosity=1)
