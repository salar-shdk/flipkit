import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from flipkit import guard as m  # noqa: E402

CTRL, ALT, K, B = m.KEY_LEFTCTRL, m.KEY_LEFTALT, m.KEY_K, m.KEY_B


def press(d, codes, t=0.0):
    out = None
    for c in codes:
        out = d.feed(c, 1, now=t) or out
    return out


class Chord(unittest.TestCase):
    def test_chord_any_order(self):
        for order in ([CTRL, ALT, K, B], [B, K, ALT, CTRL], [K, CTRL, B, ALT]):
            d = m.EscapeDetector()
            self.assertEqual(press(d, order), "Ctrl+Alt+K+B", order)

    def test_right_modifiers(self):
        d = m.EscapeDetector()
        self.assertEqual(press(d, [m.KEY_RIGHTCTRL, m.KEY_RIGHTALT, K, B]), "Ctrl+Alt+K+B")

    def test_one_extra_key_tolerated(self):
        d = m.EscapeDetector()
        self.assertEqual(press(d, [CTRL, ALT, m.KEY_U, K, B]), "Ctrl+Alt+K+B")

    def test_palm_mash_blocked(self):
        d = m.EscapeDetector()
        self.assertIsNone(press(d, [CTRL, ALT, m.KEY_U, m.KEY_N, K, B]))  # 2 extra keys

    def test_kernel_state_wins_over_stale_tracking(self):
        """Regression: stale entries in self-tracked state must not block the chord."""
        kernel = set()
        d = m.EscapeDetector(held_fn=lambda: set(kernel))
        d.held |= {330, 325, 272}          # stale BTN_TOUCH/BTN_TOOL_FINGER/BTN_LEFT
        r = None
        for c in (CTRL, ALT, K, B):
            kernel.add(c)
            r = d.feed(c, 1) or r
        self.assertEqual(r, "Ctrl+Alt+K+B")

    def test_kernel_says_not_held(self):
        d = m.EscapeDetector(held_fn=lambda: {CTRL, K, B})   # Alt not actually down
        self.assertIsNone(press(d, [CTRL, ALT, K, B]))

    def test_held_keys_decoder(self):
        import fcntl
        orig = fcntl.ioctl
        def fake(fd, req, buf):
            buf[29 // 8] |= 1 << (29 % 8); buf[48 // 8] |= 1 << (48 % 8); buf[96 // 8] |= 1 << (96 % 8)
        fcntl.ioctl = fake
        try:
            self.assertEqual(m.held_keys(0), {29, 48, 96})
        finally:
            fcntl.ioctl = orig

    def test_released_key_not_counted(self):
        d = m.EscapeDetector()
        press(d, [CTRL, ALT, K])
        d.feed(K, 0)
        self.assertIsNone(d.feed(B, 1))           # K no longer held
        self.assertEqual(d.feed(K, 1), "Ctrl+Alt+K+B")

    def test_autorepeat_ignored(self):
        d = m.EscapeDetector()
        press(d, [CTRL, ALT, K])
        self.assertIsNone(d.feed(K, 2))


class Word(unittest.TestCase):
    def typ(self, d, codes, t=0.0):
        r = None
        for c in codes:
            r = d.feed(c, 1, now=t) or r
            d.feed(c, 0, now=t)
        return r

    def test_unlock(self):
        d = m.EscapeDetector()
        self.assertEqual(self.typ(d, m.UNLOCK_WORD + [m.KEY_ENTER]), "unlock+Enter")

    def test_typo_restart(self):
        d = m.EscapeDetector()
        self.assertEqual(self.typ(d, [m.KEY_U] + m.UNLOCK_WORD + [m.KEY_KPENTER]), "unlock+Enter")
        self.assertIsNone(self.typ(d, m.UNLOCK_WORD + [m.KEY_C, m.KEY_ENTER]))

    def test_timeout(self):
        d = m.EscapeDetector()
        self.typ(d, m.UNLOCK_WORD[:3], t=0)
        self.assertIsNone(self.typ(d, m.UNLOCK_WORD[3:] + [m.KEY_ENTER], t=10))


class RegrabDoesNotResetEscape(unittest.TestCase):
    """Regression: the main loop calls grab() every poll; it must not reset escape progress."""

    def test(self):
        g = m.Grabber("kbd", "tp", dry_run=False)
        g.fds = {"/dev/input/event3": (-1, "fake kbd")}
        orig = m.find_targets
        m.find_targets = lambda *_: {"/dev/input/event3": ("fake kbd", True)}
        try:
            r = None
            for c in m.UNLOCK_WORD + [m.KEY_ENTER]:
                g.grab()                      # what the loop does between keys
                r = g.escape.feed(c, 1) or r
                g.escape.feed(c, 0)
            self.assertEqual(r, "unlock+Enter")
            for c in (CTRL, ALT, K):
                g.grab()
                g.escape.feed(c, 1)
            g.grab()
            self.assertEqual(g.escape.feed(B, 1), "Ctrl+Alt+K+B")
        finally:
            m.find_targets = orig
            g.fds = {}


class Modes(unittest.TestCase):
    """Measured on the TP3407SA: tent ~270/263, stand ~285/190, tablet 360/193."""

    def test_classify(self):
        self.assertEqual(m.classify_mode(271, 263, 330), "tent")
        self.assertEqual(m.classify_mode(287, 192, 330), "stand")
        self.assertEqual(m.classify_mode(360, 193, 330), "tablet")
        self.assertEqual(m.classify_mode(366, 190, 330), "tablet")   # wrapped
        self.assertEqual(m.classify_mode(280, None, 330), "tent")    # no keyboard channel

    def test_filter_needs_consecutive(self):
        f = m.ModeFilter(need=3)
        f.force("tent")
        self.assertEqual([f.update(x) for x in ("stand", "tent", "stand", "stand")],
                         ["tent", "tent", "tent", "tent"])
        self.assertEqual(f.update("stand"), "stand")


if __name__ == "__main__":
    unittest.main(verbosity=1)
