"""Touchscreen gestures for X11: long-press = right click, two-finger scroll,
four-finger swipe left/right = next/previous desktop.

How: an XInput2 passive *touch grab* on the root window (what Touchegg does).
Every new touch is delivered to us first, and for each one we decide:

  * reject -> X replays the whole touch (begin, moves, end) to the app below,
              exactly as if we weren't there. Taps and drags end up here.
  * accept -> the app never sees it; we turn it into a right click / wheel
              steps / a desktop switch (XTest), or swallow it.

Safety rules (the touchscreen may be the only working input when folded):
  * a touch is never left undecided for longer than the long-press delay;
  * touches that start on flipkit's own windows (keyboard, menu, launcher,
    bubble) are rejected immediately, so they behave natively;
  * any error in the X thread releases the grab and turns gestures off;
  * if the process dies, the X server drops the grab by itself.

The decision logic (Recognizer) is pure Python and unit-tested; TouchGrabber
is the thin libXi/XTest layer around it.
"""

import ctypes
import math
import os
import select
import threading
import time
from ctypes import (POINTER, Structure, byref, c_char_p, c_double, c_int, c_long, c_uint,
                    c_ulong, c_ubyte, c_void_p)

# ------------------------------------------------------------- recognizer ---

LONG_PRESS = 0.5        # s held still -> right click
MOVE_TOL = 12           # px a finger may wander and still count as "still"
SCROLL_STEP = 30        # px of two-finger movement per wheel step
SWIPE_DIST = 150        # px of four-finger horizontal movement for a desktop switch
STALE = 20              # s without any event: forget the session (lost TouchEnd)


class _Touch:
    __slots__ = ("x0", "y0", "x", "y", "t0")

    def __init__(self, x, y, t):
        self.x0, self.y0, self.x, self.y, self.t0 = x, y, x, y, t


class Recognizer:
    """Feed it touches; it calls actions.accept(tid) / reject(tid) exactly once
    per touch it owns, plus right_click(x, y), scroll(x, y, dx_steps, dy_steps)
    and swipe(delta) (+1 = next desktop) when a gesture is recognised.

    Modes of one "session" (first finger down .. last finger up):
      pending  one finger, undecided (waiting for move / lift / long press)
      pass     handed to the app; later fingers are handed over too
      long     long press fired; the rest of the session is swallowed
      multi    two or more fingers: scroll (2) or swipe (4+)
    """

    def __init__(self, actions):
        self.a = actions
        self.reset()

    def reset(self):
        self.mode = None
        self.touches = {}        # tid -> _Touch (touches we accepted or hold pending)
        self.passed = set()      # tids already handed to the app
        self.max_fingers = 0
        self.sx = self.sy = 0.0  # scroll remainder (px)
        self.tx = self.ty = 0.0  # total movement for swipes (px)
        self.swiped = False
        self.origin = None       # where scroll events are aimed
        self.last = 0.0          # time of the last event

    @property
    def active(self):
        return bool(self.touches or self.passed)

    def pending_deadline(self):
        """Monotonic time at which tick() must run, or None."""
        if self.mode == "pending" and self.touches:
            return next(iter(self.touches.values())).t0 + LONG_PRESS
        return None

    def _centroid(self):
        n = len(self.touches)
        return (sum(t.x for t in self.touches.values()) / n,
                sum(t.y for t in self.touches.values()) / n)

    def begin(self, tid, x, y, now, ours=False):
        if self.active and now - self.last > STALE:
            self.reset()
        self.last = now
        if ours or self.mode in ("pass",):
            self.a.reject(tid)
            self.passed.add(tid)
            return
        t = _Touch(x, y, now)
        if self.mode is None:
            self.mode = "pending"
            self.touches[tid] = t
            return
        if self.mode == "pending":
            # A second finger while the first is still undecided: a multi-finger gesture.
            self.touches[tid] = t
            for other in self.touches:
                self.a.accept(other)
            self.mode = "multi"
            self.max_fingers = len(self.touches)
            self.origin = self._centroid()
            return
        # long / multi: swallow additional fingers
        self.a.accept(tid)
        self.touches[tid] = t
        if self.mode == "multi":
            self.max_fingers = max(self.max_fingers, len(self.touches))
            self.sx = self.sy = 0.0    # don't scroll from the jump in finger count

    def update(self, tid, x, y, now):
        self.last = now
        t = self.touches.get(tid)
        if t is None:
            return
        dx, dy = x - t.x, y - t.y
        t.x, t.y = x, y
        if self.mode == "pending":
            if math.hypot(x - t.x0, y - t.y0) > MOVE_TOL:
                self._pass(tid)
        elif self.mode == "multi":
            n = len(self.touches)
            self.tx += dx / n
            self.ty += dy / n
            if self.max_fingers >= 4:
                if (not self.swiped and abs(self.tx) >= SWIPE_DIST
                        and abs(self.tx) > 1.5 * abs(self.ty)):
                    self.swiped = True
                    self.a.swipe(+1 if self.tx < 0 else -1)   # fingers left -> next desktop
            elif self.max_fingers == 2:
                self.sx += dx / n
                self.sy += dy / n
                # Natural scrolling: fingers up -> content up -> wheel down.
                steps_y = int(-self.sy / SCROLL_STEP)
                steps_x = int(-self.sx / SCROLL_STEP)
                if steps_y or steps_x:
                    self.sy += steps_y * SCROLL_STEP
                    self.sx += steps_x * SCROLL_STEP
                    self.a.scroll(*self.origin, steps_x, steps_y)

    def _pass(self, tid):
        self.touches.pop(tid, None)
        self.passed.add(tid)
        self.a.reject(tid)
        self.mode = "pass"

    def end(self, tid, now):
        self.last = now
        if tid in self.passed:
            self.passed.discard(tid)
        elif tid in self.touches:
            if self.mode == "pending":
                self.touches.pop(tid)
                self.a.reject(tid)       # a tap: replayed to the app
            else:
                self.touches.pop(tid)
        if not self.active:
            self.reset()

    def tick(self, now):
        if self.mode != "pending" or not self.touches:
            return
        tid, t = next(iter(self.touches.items()))
        if now - t.t0 >= LONG_PRESS:
            if math.hypot(t.x - t.x0, t.y - t.y0) <= MOVE_TOL:
                self.mode = "long"
                self.a.accept(tid)
                self.a.right_click(t.x, t.y)
            else:
                self._pass(tid)


# ---------------------------------------------------------------- libXi -----

GenericEvent = 35
XI_TouchBegin, XI_TouchUpdate, XI_TouchEnd, XI_TouchOwnership = 18, 19, 20, 21
XIAllMasterDevices = 1
XIAcceptTouch, XIRejectTouch = 6, 7
XIAnyModifier = 1 << 31


class XGenericEventCookie(Structure):
    _fields_ = [("type", c_int), ("serial", c_ulong), ("send_event", c_int),
                ("display", c_void_p), ("extension", c_int), ("evtype", c_int),
                ("cookie", c_uint), ("data", c_void_p)]


class XEvent(ctypes.Union):
    _fields_ = [("type", c_int), ("xcookie", XGenericEventCookie), ("pad", c_long * 24)]


class XIButtonState(Structure):
    _fields_ = [("mask_len", c_int), ("mask", POINTER(c_ubyte))]


class XIValuatorState(Structure):
    _fields_ = [("mask_len", c_int), ("mask", POINTER(c_ubyte)), ("values", POINTER(c_double))]


class XIModifierState(Structure):
    _fields_ = [("base", c_int), ("latched", c_int), ("locked", c_int), ("effective", c_int)]


class XIDeviceEvent(Structure):
    _fields_ = [("type", c_int), ("serial", c_ulong), ("send_event", c_int),
                ("display", c_void_p), ("extension", c_int), ("evtype", c_int),
                ("time", c_ulong), ("deviceid", c_int), ("sourceid", c_int),
                ("detail", c_int), ("root", c_ulong), ("event", c_ulong), ("child", c_ulong),
                ("root_x", c_double), ("root_y", c_double),
                ("event_x", c_double), ("event_y", c_double), ("flags", c_int),
                ("buttons", XIButtonState), ("valuators", XIValuatorState),
                ("mods", XIModifierState), ("group", XIModifierState)]


class XIEventMask(Structure):
    _fields_ = [("deviceid", c_int), ("mask_len", c_int), ("mask", POINTER(c_ubyte))]


class XIGrabModifiers(Structure):
    _fields_ = [("modifiers", c_int), ("status", c_int)]


class TouchGrabber:
    """Runs the Recognizer on real touches in a background thread.

    on_swipe(delta) and on_error(msg) are called from that thread; the caller
    marshals them to the GTK main loop. is_ours(x, y) must be thread-safe.
    """

    def __init__(self, is_ours, on_swipe, on_error, display_name=None):
        self.is_ours, self.on_swipe, self.on_error = is_ours, on_swipe, on_error
        self.display_name = display_name
        self.thread = None
        self.stop_r, self.stop_w = None, None
        self.ready = threading.Event()
        self.error = None

    # --- lifecycle (main thread) ---
    def start(self):
        if self.thread and self.thread.is_alive():
            return
        self.stop_r, self.stop_w = os.pipe()
        self.ready.clear()
        self.error = None
        self.thread = threading.Thread(target=self._run, name="flipkit-gestures", daemon=True)
        self.thread.start()
        self.ready.wait(2)

    def stop(self):
        if self.thread and self.thread.is_alive():
            os.write(self.stop_w, b"x")
            self.thread.join(2)
        for fd in (self.stop_r, self.stop_w):
            if fd is not None:
                try:
                    os.close(fd)
                except OSError:
                    pass
        self.stop_r = self.stop_w = None
        self.thread = None

    @property
    def running(self):
        return bool(self.thread and self.thread.is_alive())

    # --- X thread ---
    def _libs(self):
        x = ctypes.CDLL("libX11.so.6")
        xi = ctypes.CDLL("libXi.so.6")
        xt = ctypes.CDLL("libXtst.so.6")
        x.XOpenDisplay.restype = c_void_p
        x.XOpenDisplay.argtypes = [c_char_p]
        x.XDefaultRootWindow.restype = c_ulong
        x.XDefaultRootWindow.argtypes = [c_void_p]
        x.XConnectionNumber.argtypes = [c_void_p]
        x.XPending.argtypes = [c_void_p]
        x.XNextEvent.argtypes = [c_void_p, POINTER(XEvent)]
        x.XGetEventData.argtypes = [c_void_p, POINTER(XGenericEventCookie)]
        x.XFreeEventData.argtypes = [c_void_p, POINTER(XGenericEventCookie)]
        x.XQueryExtension.argtypes = [c_void_p, c_char_p, POINTER(c_int), POINTER(c_int),
                                      POINTER(c_int)]
        x.XFlush.argtypes = [c_void_p]
        x.XSync.argtypes = [c_void_p, c_int]
        x.XCloseDisplay.argtypes = [c_void_p]
        xi.XIQueryVersion.argtypes = [c_void_p, POINTER(c_int), POINTER(c_int)]
        xi.XIGrabTouchBegin.argtypes = [c_void_p, c_int, c_ulong, c_int, POINTER(XIEventMask),
                                        c_int, POINTER(XIGrabModifiers)]
        xi.XIUngrabTouchBegin.argtypes = [c_void_p, c_int, c_ulong, c_int,
                                          POINTER(XIGrabModifiers)]
        xi.XIAllowTouchEvents.argtypes = [c_void_p, c_int, c_uint, c_ulong, c_int]
        xt.XTestFakeButtonEvent.argtypes = [c_void_p, c_uint, c_int, c_ulong]
        xt.XTestFakeMotionEvent.argtypes = [c_void_p, c_int, c_int, c_int, c_ulong]
        return x, xi, xt

    def _run(self):
        dpy = None
        try:
            x, xi, xt = self._libs()
            dpy = x.XOpenDisplay(self.display_name.encode() if self.display_name else None)
            if not dpy:
                raise OSError("cannot open X display")
            opcode, ev, err = c_int(), c_int(), c_int()
            if not x.XQueryExtension(dpy, b"XInputExtension", byref(opcode), byref(ev), byref(err)):
                raise OSError("XInput extension missing")
            major, minor = c_int(2), c_int(2)
            if xi.XIQueryVersion(dpy, byref(major), byref(minor)) != 0 or \
                    (major.value, minor.value) < (2, 2):
                raise OSError("XInput 2.2 (multitouch) not supported")
            root = x.XDefaultRootWindow(dpy)
            bits = (c_ubyte * 4)()
            for e in (XI_TouchBegin, XI_TouchUpdate, XI_TouchEnd, XI_TouchOwnership):
                bits[e >> 3] |= 1 << (e & 7)
            mask = XIEventMask(XIAllMasterDevices, 4, ctypes.cast(bits, POINTER(c_ubyte)))
            mods = XIGrabModifiers(XIAnyModifier, 0)
            failed = xi.XIGrabTouchBegin(dpy, XIAllMasterDevices, root, 0, byref(mask), 1,
                                         byref(mods))
            x.XSync(dpy, 0)
            if failed:
                raise OSError("touch grab refused (another program owns the touchscreen?)")
            self.ready.set()
            self._loop(x, xi, xt, dpy, root, opcode.value)
            xi.XIUngrabTouchBegin(dpy, XIAllMasterDevices, root, 1, byref(mods))
            x.XSync(dpy, 0)
        except Exception as e:        # never leave a half-working grab behind
            self.error = str(e)
            self.ready.set()
            try:
                self.on_error(str(e))
            except Exception:
                pass
        finally:
            if dpy:
                x.XCloseDisplay(dpy)  # also drops any grab

    def _loop(self, x, xi, xt, dpy, root, opcode):
        devs = {}                              # tid -> master device id
        decided = set()

        class Actions:
            def accept(_, tid):
                self._allow(xi, dpy, devs, decided, tid, root, XIAcceptTouch)

            def reject(_, tid):
                self._allow(xi, dpy, devs, decided, tid, root, XIRejectTouch)

            def right_click(_, px, py):
                xt.XTestFakeMotionEvent(dpy, -1, int(px), int(py), 0)
                xt.XTestFakeButtonEvent(dpy, 3, 1, 0)
                xt.XTestFakeButtonEvent(dpy, 3, 0, 0)
                x.XFlush(dpy)

            def scroll(_, px, py, sx, sy):
                xt.XTestFakeMotionEvent(dpy, -1, int(px), int(py), 0)
                for button, n in ((5 if sy > 0 else 4, abs(sy)), (7 if sx > 0 else 6, abs(sx))):
                    for _i in range(n):
                        xt.XTestFakeButtonEvent(dpy, button, 1, 0)
                        xt.XTestFakeButtonEvent(dpy, button, 0, 0)
                x.XFlush(dpy)

            def swipe(_, delta):
                self.on_swipe(delta)

        rec = Recognizer(Actions())
        fd = x.XConnectionNumber(dpy)
        event = XEvent()
        while True:
            deadline = rec.pending_deadline()
            timeout = None if deadline is None else max(0.0, deadline - time.monotonic())
            if not x.XPending(dpy):
                r, _, _ = select.select([fd, self.stop_r], [], [], timeout)
                if self.stop_r in r:
                    return
            rec.tick(time.monotonic())
            while x.XPending(dpy):
                x.XNextEvent(dpy, byref(event))
                if event.type != GenericEvent:
                    continue
                cookie = event.xcookie
                if cookie.extension != opcode or not x.XGetEventData(dpy, byref(cookie)):
                    continue
                try:
                    if cookie.evtype in (XI_TouchBegin, XI_TouchUpdate, XI_TouchEnd):
                        d = ctypes.cast(cookie.data, POINTER(XIDeviceEvent)).contents
                        tid, px, py, now = d.detail, d.root_x, d.root_y, time.monotonic()
                        if cookie.evtype == XI_TouchBegin:
                            devs[tid] = d.deviceid
                            rec.begin(tid, px, py, now, ours=self.is_ours(px, py))
                        elif cookie.evtype == XI_TouchUpdate:
                            rec.update(tid, px, py, now)
                        else:
                            rec.end(tid, now)
                            devs.pop(tid, None)
                            decided.discard(tid)
                finally:
                    x.XFreeEventData(dpy, byref(cookie))
                rec.tick(time.monotonic())
            x.XFlush(dpy)

    @staticmethod
    def _allow(xi, dpy, devs, decided, tid, root, mode):
        if tid in decided or tid not in devs:
            return
        decided.add(tid)
        xi.XIAllowTouchEvents(dpy, devs[tid], tid, root, mode)
