"""Touch gesture decisions (pure logic, no X server needed)."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from flipkit.gestures import LONG_PRESS, STALE, Recognizer  # noqa: E402


class Log:
    def __init__(self):
        self.ev = []

    def accept(self, tid): self.ev.append(("accept", tid))
    def reject(self, tid): self.ev.append(("reject", tid))
    def right_click(self, x, y): self.ev.append(("right", round(x), round(y)))
    def scroll(self, x, y, sx, sy): self.ev.append(("scroll", sx, sy))
    def swipe(self, d): self.ev.append(("swipe", d))


class Gestures(unittest.TestCase):
    def setUp(self):
        self.log = Log()
        self.r = Recognizer(self.log)

    def decisions(self):
        """Each touch must be accepted or rejected exactly once."""
        seen = {}
        for e in self.log.ev:
            if e[0] in ("accept", "reject"):
                self.assertNotIn(e[1], seen, f"touch {e[1]} decided twice")
                seen[e[1]] = e[0]
        return seen

    def test_tap_goes_to_app(self):
        self.r.begin(1, 100, 100, 0.0)
        self.r.tick(0.1)
        self.r.end(1, 0.15)
        self.assertEqual(self.log.ev, [("reject", 1)])
        self.assertIsNone(self.r.mode)

    def test_drag_goes_to_app_immediately(self):
        self.r.begin(1, 100, 100, 0.0)
        self.r.update(1, 105, 100, 0.02)          # within tolerance: still undecided
        self.assertEqual(self.log.ev, [])
        self.r.update(1, 130, 100, 0.05)
        self.assertEqual(self.log.ev, [("reject", 1)])
        self.r.update(1, 200, 100, 0.6)           # the app handles the rest
        self.r.tick(0.7)
        self.r.end(1, 0.8)
        self.assertEqual(self.log.ev, [("reject", 1)])

    def test_long_press_right_click(self):
        self.r.begin(1, 300, 200, 0.0)
        self.r.update(1, 304, 203, 0.2)           # tiny wobble is fine
        self.r.tick(LONG_PRESS - 0.01)
        self.assertEqual(self.log.ev, [])
        self.r.tick(LONG_PRESS)
        self.assertEqual(self.log.ev, [("accept", 1), ("right", 304, 203)])
        self.r.update(1, 400, 200, 0.8)           # moving after the click does nothing
        self.r.end(1, 1.0)
        self.assertEqual(len(self.log.ev), 2)
        self.assertIsNone(self.r.mode)

    def test_deadline(self):
        self.assertIsNone(self.r.pending_deadline())
        self.r.begin(1, 0, 0, 5.0)
        self.assertEqual(self.r.pending_deadline(), 5.0 + LONG_PRESS)

    def test_two_finger_scroll(self):
        self.r.begin(1, 100, 300, 0.0)
        self.r.begin(2, 160, 300, 0.05)
        self.assertEqual(self.decisions(), {1: "accept", 2: "accept"})
        for i in range(1, 7):                     # both fingers move up 20 px each step
            self.r.update(1, 100, 300 - 20 * i, 0.1 * i)
            self.r.update(2, 160, 300 - 20 * i, 0.1 * i)
        steps = sum(e[2] for e in self.log.ev if e[0] == "scroll")
        self.assertEqual(steps, 4)                # 120 px up -> 4 wheel-down steps
        self.r.tick(2.0)                          # no long press in multi mode
        self.r.end(1, 2.0)
        self.r.end(2, 2.0)
        self.assertNotIn("right", [e[0] for e in self.log.ev])
        self.assertIsNone(self.r.mode)

    def test_scroll_down_and_sideways(self):
        self.r.begin(1, 100, 100, 0.0)
        self.r.begin(2, 150, 100, 0.0)
        for f, x in ((1, 100), (2, 150)):
            self.r.update(f, x - 70, 170, 0.2)
        sx = sum(e[1] for e in self.log.ev if e[0] == "scroll")
        sy = sum(e[2] for e in self.log.ev if e[0] == "scroll")
        self.assertEqual((sx, sy), (2, -2))       # fingers down+left -> wheel up, right

    def test_four_finger_swipe(self):
        for f in range(4):
            self.r.begin(f, 100 + 50 * f, 400, 0.01 * f)
        for step in range(1, 10):
            for f in range(4):
                self.r.update(f, 100 + 50 * f - 30 * step, 400 + 2 * step, 0.1 + 0.02 * step)
        self.assertEqual([e for e in self.log.ev if e[0] == "swipe"], [("swipe", +1)])
        self.assertFalse(any(e[0] == "scroll" for e in self.log.ev))
        self.assertEqual(set(self.decisions().values()), {"accept"})

    def test_four_finger_swipe_right(self):
        for f in range(4):
            self.r.begin(f, 100 + 50 * f, 400, 0.0)
        for f in range(4):
            self.r.update(f, 100 + 50 * f + 200, 400, 0.2)
        self.assertIn(("swipe", -1), self.log.ev)

    def test_vertical_four_finger_move_is_not_a_swipe(self):
        for f in range(4):
            self.r.begin(f, 100 + 50 * f, 400, 0.0)
        for f in range(4):
            self.r.update(f, 100 + 50 * f + 160, 600, 0.2)
        self.assertFalse(any(e[0] == "swipe" for e in self.log.ev))

    def test_own_ui_is_never_touched(self):
        self.r.begin(1, 10, 10, 0.0, ours=True)
        self.r.tick(2.0)
        self.r.end(1, 2.0)
        self.assertEqual(self.log.ev, [("reject", 1)])
        self.assertIsNone(self.r.mode)

    def test_second_finger_after_drag_goes_to_app(self):
        self.r.begin(1, 100, 100, 0.0)
        self.r.update(1, 150, 100, 0.05)          # drag -> app
        self.r.begin(2, 300, 100, 0.1)            # pinch in the app, say
        self.r.update(2, 350, 100, 0.2)
        self.r.end(1, 0.3)
        self.r.end(2, 0.3)
        self.assertEqual(self.decisions(), {1: "reject", 2: "reject"})
        self.assertIsNone(self.r.mode)

    def test_lost_end_event_recovers(self):
        self.r.begin(1, 100, 100, 0.0)
        self.r.update(1, 150, 100, 0.05)          # passed to the app, then TouchEnd lost
        self.r.begin(2, 300, 300, STALE + 1.0)    # much later: a fresh session
        self.assertEqual(self.r.mode, "pending")
        self.r.end(2, STALE + 1.1)
        self.assertEqual(self.log.ev[-1], ("reject", 2))

    def test_every_touch_decided(self):
        # A messy sequence: taps, a long press, a scroll; every touch decided once.
        r, t = self.r, 0.0
        r.begin(1, 0, 0, t); r.end(1, t + 0.1)
        r.begin(2, 0, 0, 1.0); r.tick(1.0 + LONG_PRESS); r.begin(3, 50, 0, 1.7); r.end(3, 1.8)
        r.end(2, 1.9)
        r.begin(4, 0, 0, 3.0); r.begin(5, 40, 0, 3.0); r.begin(6, 80, 0, 3.1)
        for tid in (4, 5, 6):
            r.end(tid, 3.5)
        self.assertEqual(set(self.decisions()), {1, 2, 3, 4, 5, 6})
        self.assertIsNone(r.mode)


if __name__ == "__main__":
    unittest.main(verbosity=1)
