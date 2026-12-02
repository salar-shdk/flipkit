"""Brightness/volume backends with a fake /sys/class/backlight (no real changes)."""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from flipkit import controls  # noqa: E402


def fake_backlight(devices):
    root = tempfile.mkdtemp()
    for name, (cur, mx, typ) in devices.items():
        d = os.path.join(root, name)
        os.makedirs(d)
        for f, v in (("brightness", cur), ("max_brightness", mx), ("type", typ)):
            with open(os.path.join(d, f), "w") as fh:
                fh.write(f"{v}\n")
    return root


class FakeBrightness(controls.Brightness):
    def __init__(self, root):
        super().__init__(root)
        self.sent = []

    def _logind(self, value):
        self.sent.append(value)
        with open(os.path.join(self.root, self.device, "brightness"), "w") as f:
            f.write(str(value))
        return True


class BrightnessTests(unittest.TestCase):
    def test_prefers_firmware_over_raw(self):
        root = fake_backlight({"intel_backlight": (160, 400, "raw"),
                               "acpi_video0": (5, 10, "firmware")})
        self.assertEqual(controls.Brightness(root).device, "acpi_video0")

    def test_get_set_and_floor(self):
        b = FakeBrightness(fake_backlight({"intel_backlight": (160, 400, "raw")}))
        self.assertEqual(b.get(), 40)
        b.set(75)
        self.assertEqual(b.sent[-1], 300)
        b.set(0)                                   # never fully black
        self.assertEqual(b.sent[-1], 4)
        b.set(150)
        self.assertEqual(b.sent[-1], 400)

    def test_no_backlight(self):
        b = controls.Brightness(tempfile.mkdtemp())
        self.assertFalse(b.available)
        self.assertIsNone(b.get())
        self.assertFalse(b.set(50))


class VolumeTests(unittest.TestCase):
    def test_parse_wpctl(self):
        self.assertEqual(controls.parse_wpctl("Volume: 0.43\n"), (43, False))
        self.assertEqual(controls.parse_wpctl("Volume: 0.80 [MUTED]\n"), (80, True))
        self.assertEqual(controls.parse_wpctl("error"), (None, False))

    def test_icon(self):
        self.assertEqual(controls.volume_icon(50, True), "audio-volume-muted-symbolic")
        self.assertEqual(controls.volume_icon(20, False), "audio-volume-low-symbolic")
        self.assertEqual(controls.volume_icon(90, False), "audio-volume-high-symbolic")


if __name__ == "__main__":
    unittest.main(verbosity=1)
