"""Double-click distance raised while folded and always restored.
Uses a fake xfconf-query; the real desktop settings are never touched."""
import json
import os
import sys
import tempfile
import unittest
from types import SimpleNamespace

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from flipkit.touchclick import TOUCH_DISTANCE, TouchDoubleClick  # noqa: E402


class FakeXfconf:
    def __init__(self, value=5, fail_set=False):
        self.value, self.fail_set, self.sets = value, fail_set, []

    def __call__(self, *args):
        if "-s" in args:
            if self.fail_set:
                return SimpleNamespace(returncode=1, stdout="")
            self.value = int(args[args.index("-s") + 1])
            self.sets.append(self.value)
            return SimpleNamespace(returncode=0, stdout="")
        return SimpleNamespace(returncode=0, stdout=f"{self.value}\n")


class TouchClick(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.saved = os.path.join(self.dir, "sub", "double-click.json")

    def make(self, x):
        return TouchDoubleClick(saved=self.saved, run=x, available=True)

    def test_fold_unfold_restores_user_value(self):
        x = FakeXfconf(7)
        t = self.make(x)
        t.enable()
        self.assertEqual(x.value, TOUCH_DISTANCE)
        self.assertEqual(json.load(open(self.saved)), {"distance": 7})
        t.enable()                                   # repeated posture events: no-op
        self.assertEqual(x.sets, [TOUCH_DISTANCE])
        t.restore()
        self.assertEqual(x.value, 7)
        self.assertFalse(os.path.exists(self.saved))

    def test_crash_while_folded_is_repaired_at_start(self):
        x = FakeXfconf(5)
        self.make(x).enable()                        # ... and the process dies here
        self.make(x).restore()                       # next start
        self.assertEqual(x.value, 5)
        self.assertFalse(os.path.exists(self.saved))

    def test_refold_after_crash_keeps_true_original(self):
        x = FakeXfconf(5)
        self.make(x).enable()                        # crash: value stays 32, file says 5
        t = self.make(x)
        t.enable()                                   # must not record 32 as "original"
        t.restore()
        self.assertEqual(x.value, 5)

    def test_generous_value_left_alone(self):
        x = FakeXfconf(40)
        t = self.make(x)
        t.enable()
        t.restore()
        self.assertEqual(x.sets, [])

    def test_restore_without_saved_file_does_nothing(self):
        x = FakeXfconf(5)
        self.make(x).restore()
        self.assertEqual(x.sets, [])

    def test_unavailable_does_nothing(self):
        x = FakeXfconf(5)
        t = TouchDoubleClick(saved=self.saved, run=x, available=False)
        t.enable()
        t.restore()
        self.assertEqual(x.sets, [])

    def test_set_failure_keeps_saved_value_for_later(self):
        x = FakeXfconf(5, fail_set=True)
        t = self.make(x)
        t.enable()
        self.assertFalse(t.active)
        x.fail_set = False
        t.restore()
        self.assertEqual(x.value, 5)


if __name__ == "__main__":
    unittest.main(verbosity=1)
