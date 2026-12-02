"""Auto-rotation against a fake iio-sensor-proxy (no D-Bus, no xrandr).

Regressions: a slow ClaimAccelerometer (the sensor hub powering up) used to
time out after 2 s and freeze the UI; and right after a claim the cached
orientation is stale, so the screen must follow a fresh read, not the cache.
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
os.environ.pop("DISPLAY", None)
from flipkit import bubble  # noqa: E402
from gi.repository import GLib  # noqa: E402

bubble.log = lambda m: None


class FakeProxy:
    def __init__(self):
        self.orient, self.cached = "normal", "normal"
        self.calls, self.fail_claim, self.claim_delay = [], 0, 1500

    def get_cached_property(self, _name):
        return GLib.Variant("s", self.cached)

    def call(self, method, _params, _flags, _timeout, _cancel, cb):
        self.calls.append(method)
        delay = self.claim_delay if method == "ClaimAccelerometer" else 10
        GLib.timeout_add(delay, lambda: (cb(self, method), False)[1])

    def call_finish(self, res):
        if res == "ClaimAccelerometer" and self.fail_claim:
            self.fail_claim -= 1
            raise GLib.Error("Timeout was reached")
        if res == "org.freedesktop.DBus.Properties.Get":
            return GLib.Variant("(v)", (GLib.Variant("s", self.orient),))
        return GLib.Variant("()", ())


def make():
    r = bubble.Rotator.__new__(bubble.Rotator)
    r.enabled = r.locked = r.claimed = r.claiming = False
    r.current, r.pending, r.pending_src, r.poll_src, r.last_seen = "normal", None, 0, 0, None
    r.proxy = FakeProxy()
    r.applied = []

    def apply(o):
        if o != r.current:
            r.applied.append(o)
            r.current = o
    r.apply = apply
    return r


def run_for(ms):
    loop = GLib.MainLoop()
    GLib.timeout_add(ms, loop.quit)
    loop.run()


class Rotation(unittest.TestCase):
    def test_slow_claim_then_fresh_orientation_without_signal(self):
        r = make()
        r.proxy.orient = "bottom-up"          # tent: upside down; cache still says normal
        r.set_enabled(True)                   # returns at once (async claim)
        self.assertFalse(r.claimed)
        run_for(3000)
        self.assertEqual(r.applied, ["bottom-up"])     # never flipped back to the stale cache
        r.proxy.orient = "left-up"            # change with no PropertiesChanged signal
        run_for(2000)
        self.assertEqual(r.applied, ["bottom-up", "left-up"])
        r.set_enabled(False)
        run_for(200)
        self.assertEqual(r.current, "normal")
        self.assertIn("ReleaseAccelerometer", r.proxy.calls)

    def test_unfold_during_claim_releases(self):
        r = make()
        r.set_enabled(True)
        r.set_enabled(False)
        run_for(2000)
        self.assertFalse(r.claimed)
        self.assertEqual(r.proxy.calls.count("ReleaseAccelerometer"), 1)
        self.assertEqual(r.applied, [])

    def test_failed_claim_is_retried(self):
        r = make()
        r.proxy.fail_claim, r.proxy.claim_delay, r.proxy.orient = 1, 100, "right-up"
        r.set_enabled(True)
        run_for(4000)
        self.assertTrue(r.claimed)
        self.assertEqual(r.applied, ["right-up"])

    def test_rotation_lock(self):
        r = make()
        r.proxy.claim_delay = 50
        r.set_enabled(True)
        run_for(1500)
        r.set_locked(True)
        r.proxy.orient = "left-up"
        run_for(2000)
        self.assertEqual(r.applied, [])
        r.set_locked(False)
        run_for(1000)
        self.assertEqual(r.applied, ["left-up"])


if __name__ == "__main__":
    unittest.main(verbosity=1)
