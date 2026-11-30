"""Minimal X11 access for the on-screen keyboard (ctypes, no extra packages).

  * XTest: send key presses that are indistinguishable from a real keyboard,
    so they go to whichever window has focus and XKB applies the current layout.
  * XKB: read / switch the active layout group (us <-> ir, ...).
  * Window properties: reserve screen space (_NET_WM_STRUT_PARTIAL) so
    maximized windows end above the docked keyboard.

Needs libX11 and libXtst (xorg-server dependencies, always present on X11).
"""

import ctypes
from ctypes import POINTER, byref, c_char_p, c_int, c_long, c_uint, c_ulong, c_void_p

XKB_USE_CORE_KBD = 0x0100
XA_CARDINAL = 6
PROP_MODE_REPLACE = 0


class _XkbState(ctypes.Structure):
    _fields_ = [("group", ctypes.c_ubyte), ("locked_group", ctypes.c_ubyte),
                ("base_group", ctypes.c_ushort), ("latched_group", ctypes.c_ushort),
                ("mods", ctypes.c_ubyte), ("base_mods", ctypes.c_ubyte),
                ("latched_mods", ctypes.c_ubyte), ("locked_mods", ctypes.c_ubyte),
                ("compat_state", ctypes.c_ubyte), ("grab_mods", ctypes.c_ubyte),
                ("compat_grab_mods", ctypes.c_ubyte), ("lookup_mods", ctypes.c_ubyte),
                ("compat_lookup_mods", ctypes.c_ubyte), ("ptr_buttons", ctypes.c_ushort),
                ("_pad", ctypes.c_ubyte * 16)]


class XKeys:
    def __init__(self, display_name=None):
        self.x = ctypes.CDLL("libX11.so.6")
        self.xt = ctypes.CDLL("libXtst.so.6")
        x, xt = self.x, self.xt
        x.XOpenDisplay.restype = c_void_p
        x.XOpenDisplay.argtypes = [c_char_p]
        x.XFlush.argtypes = [c_void_p]
        x.XSync.argtypes = [c_void_p, c_int]
        x.XInternAtom.restype = c_ulong
        x.XInternAtom.argtypes = [c_void_p, c_char_p, c_int]
        x.XChangeProperty.argtypes = [c_void_p, c_ulong, c_ulong, c_ulong, c_int, c_int,
                                      c_void_p, c_int]
        x.XDeleteProperty.argtypes = [c_void_p, c_ulong, c_ulong]
        x.XkbGetState.argtypes = [c_void_p, c_uint, POINTER(_XkbState)]
        x.XkbLockGroup.argtypes = [c_void_p, c_uint, c_uint]
        x.XCloseDisplay.argtypes = [c_void_p]
        xt.XTestFakeKeyEvent.argtypes = [c_void_p, c_uint, c_int, c_ulong]
        xt.XTestFakeButtonEvent.argtypes = [c_void_p, c_uint, c_int, c_ulong]
        xt.XTestFakeMotionEvent.argtypes = [c_void_p, c_int, c_int, c_int, c_ulong]
        self.dpy = x.XOpenDisplay(display_name.encode() if display_name else None)
        if not self.dpy:
            raise OSError("cannot open X display")

    # --- typing ---
    def tap(self, keycode, modifier_keycodes=()):
        """Press modifiers, press+release the key, release modifiers (reverse)."""
        fake = self.xt.XTestFakeKeyEvent
        for m in modifier_keycodes:
            fake(self.dpy, m, 1, 0)
        fake(self.dpy, keycode, 1, 0)
        fake(self.dpy, keycode, 0, 0)
        for m in reversed(modifier_keycodes):
            fake(self.dpy, m, 0, 0)
        self.x.XFlush(self.dpy)

    def click(self, x, y, button=1):
        """Pointer click at root coordinates (used by tests)."""
        self.xt.XTestFakeMotionEvent(self.dpy, -1, int(x), int(y), 0)
        self.xt.XTestFakeButtonEvent(self.dpy, button, 1, 0)
        self.xt.XTestFakeButtonEvent(self.dpy, button, 0, 0)
        self.x.XFlush(self.dpy)

    # --- layouts ---
    def group(self):
        st = _XkbState()
        if self.x.XkbGetState(self.dpy, XKB_USE_CORE_KBD, byref(st)) != 0:
            return 0
        return st.group

    def lock_group(self, group):
        self.x.XkbLockGroup(self.dpy, XKB_USE_CORE_KBD, group)
        self.x.XFlush(self.dpy)

    # --- reserved screen space ---
    def set_bottom_strut(self, xid, bottom, x_start, x_end):
        partial = (c_long * 12)(0, 0, 0, bottom, 0, 0, 0, 0, 0, 0, x_start, x_end)
        simple = (c_long * 4)(0, 0, 0, bottom)
        for name, data, n in ((b"_NET_WM_STRUT_PARTIAL", partial, 12),
                              (b"_NET_WM_STRUT", simple, 4)):
            atom = self.x.XInternAtom(self.dpy, name, 0)
            self.x.XChangeProperty(self.dpy, xid, atom, XA_CARDINAL, 32, PROP_MODE_REPLACE,
                                   ctypes.cast(data, c_void_p), n)
        self.x.XFlush(self.dpy)

    def sync(self):
        self.x.XSync(self.dpy, 0)
