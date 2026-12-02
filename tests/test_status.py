"""Battery / Wi-Fi / Bluetooth backends: fake sysfs and canned command output."""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from flipkit import status as s  # noqa: E402


def supply(root, name, **files):
    d = os.path.join(root, name)
    os.makedirs(d)
    for k, v in files.items():
        with open(os.path.join(d, k), "w") as f:
            f.write(f"{v}\n")


class BatteryTest(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        supply(self.root, "AC0", type="Mains", online=0)
        supply(self.root, "hid-stylus-battery", type="Battery", scope="Device", capacity=50)
        supply(self.root, "BAT0", type="Battery", capacity=79, status="Discharging",
               energy_now=51_000_000, energy_full=65_000_000, power_now=5_100_000)

    def test_picks_system_battery(self):
        b = s.Battery(self.root)
        self.assertTrue(b.dir.endswith("BAT0"))
        info = b.get()
        self.assertEqual((info["percent"], info["status"], info["minutes"]), (79, "Discharging", 600))
        self.assertEqual(s.battery_text(info), "79% · 10h 00m left")
        self.assertEqual(s.battery_icon(info), "battery-good-symbolic")

    def test_charging_and_full(self):
        self.assertEqual(s.battery_text({"percent": 40, "status": "Charging", "minutes": 75}),
                         "40% · 1h 15m to full")
        self.assertEqual(s.battery_text({"percent": 100, "status": "Full", "minutes": None}),
                         "100% · full")
        self.assertEqual(s.battery_text({"percent": 80, "status": "Not charging", "minutes": None}),
                         "80% · plugged in")
        self.assertEqual(s.battery_icon({"percent": 5, "status": "Discharging"}),
                         "battery-empty-symbolic")

    def test_no_battery(self):
        b = s.Battery(tempfile.mkdtemp())
        self.assertFalse(b.available)
        self.assertIsNone(b.get())
        self.assertEqual(s.battery_text(None), "No battery")


class ParseTest(unittest.TestCase):
    def test_nmcli(self):
        out = "no:Other:40\nyes:My\\:Net:72\nno::30\n"
        self.assertEqual(s.parse_nmcli_active(out), ("My:Net", 72))
        self.assertEqual(s.parse_nmcli_active("no:A:1\n"), (None, None))
        self.assertEqual(s.wifi_text({"enabled": True, "ssid": None, "signal": None}), "Not connected")
        self.assertEqual(s.wifi_text({"enabled": False, "ssid": None, "signal": None}), "Off")
        self.assertEqual(s.wifi_icon({"enabled": True, "ssid": "x", "signal": 60}),
                         "network-wireless-signal-good-symbolic")

    def test_bluetoothctl(self):
        show = "Controller AA:BB (public)\n\tName: x\n\tPowered: yes\n\tPowerState: on\n"
        self.assertTrue(s.parse_powered(show))
        self.assertFalse(s.parse_powered(show.replace("Powered: yes", "Powered: no")))
        devs = "Device 14:CB:65:94:C6:1B Xbox Wireless Controller\nDevice AA:BB:CC:DD:EE:FF Buds\n"
        self.assertEqual(s.parse_devices(devs), ["Xbox Wireless Controller", "Buds"])
        self.assertEqual(s.bluetooth_text({"powered": True, "devices": ["Buds", "Mouse"]}), "Buds +1")
        self.assertEqual(s.bluetooth_text({"powered": True, "devices": []}), "On")


if __name__ == "__main__":
    unittest.main(verbosity=1)
