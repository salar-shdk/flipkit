"""Battery, Wi-Fi and Bluetooth status for the bubble menu.

  Battery:   /sys/class/power_supply (the system battery, not stylus/HID ones)
  Wi-Fi:     NetworkManager via nmcli (radio on/off, connected network, signal)
  Bluetooth: BlueZ via bluetoothctl (power on/off, connected devices)

All reads are quick (tens of ms) but they run commands, so the bubble calls
them from a worker thread, never from the GTK main loop.
"""

import os
import shutil
import subprocess

POWER_SUPPLY = "/sys/class/power_supply"


def _run(cmd, timeout=3):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return r.returncode == 0, r.stdout
    except (OSError, subprocess.SubprocessError):
        return False, ""


def _read(path):
    try:
        with open(path) as f:
            return f.read().strip()
    except OSError:
        return None


# ----------------------------------------------------------------- battery ---

class Battery:
    def __init__(self, root=POWER_SUPPLY):
        self.root = root
        self.dir = self._find()
        self._rate = None                    # smoothed power draw (instant values jump)

    def _find(self):
        try:
            names = sorted(os.listdir(self.root))
        except OSError:
            return None
        for n in names:
            d = os.path.join(self.root, n)
            if _read(os.path.join(d, "type")) != "Battery":
                continue
            if (_read(os.path.join(d, "scope")) or "System") != "System":
                continue                     # stylus, mouse, gamepad batteries
            return d
        return None

    @property
    def available(self):
        return self.dir is not None

    def get(self):
        """{'percent', 'status', 'minutes'} or None. minutes = time to empty
        while discharging, time to full while charging, None if unknown."""
        if not self.dir:
            return None
        pct = _read(os.path.join(self.dir, "capacity"))
        if pct is None or not pct.isdigit():
            return None
        status = _read(os.path.join(self.dir, "status")) or "Unknown"
        return {"percent": int(pct), "status": status, "minutes": self._minutes(status)}

    def _minutes(self, status):
        def num(name):
            v = _read(os.path.join(self.dir, name))
            return int(v) if v and v.lstrip("-").isdigit() else None
        now, full, rate = num("energy_now"), num("energy_full"), num("power_now")
        if now is None:                      # some batteries report charge (µAh) + current (µA)
            now, full, rate = num("charge_now"), num("charge_full"), num("current_now")
        if not now or not rate or rate <= 0:
            self._rate = None
            return None
        self._rate = rate if self._rate is None else 0.8 * self._rate + 0.2 * rate
        rate = self._rate
        if status == "Discharging":
            return round(now / rate * 60)
        if status == "Charging" and full and full > now:
            return round((full - now) / rate * 60)
        return None


def battery_icon(info):
    if not info:
        return "battery-missing-symbolic"
    pct, st = info["percent"], info["status"]
    if st in ("Charging",) or (st in ("Full", "Not charging") and pct >= 95):
        return "battery-full-charging-symbolic" if pct >= 95 else "battery-good-charging-symbolic"
    level = "full" if pct >= 90 else "good" if pct >= 50 else "low" if pct >= 20 else \
        "caution" if pct >= 8 else "empty"
    return f"battery-{level}-symbolic"


def battery_text(info):
    if not info:
        return "No battery"
    pct, st, mins = info["percent"], info["status"], info["minutes"]
    if st == "Full" or (st == "Not charging" and pct >= 95):
        return f"{pct}% · full"
    if st == "Not charging":
        return f"{pct}% · plugged in"
    if mins is not None and 0 < mins < 48 * 60:
        h, m = divmod(mins, 60)
        t = f"{h}h {m:02d}m" if h else f"{m}m"
        return f"{pct}% · {t} {'to full' if st == 'Charging' else 'left'}"
    return f"{pct}% · charging" if st == "Charging" else f"{pct}%"


# ------------------------------------------------------------------- wi-fi ---

class Wifi:
    def __init__(self):
        self.available = shutil.which("nmcli") is not None

    def get(self):
        """{'enabled', 'ssid', 'signal'} or None if NetworkManager isn't reachable."""
        if not self.available:
            return None
        ok, out = _run(["nmcli", "-t", "-f", "WIFI", "radio"])
        if not ok:
            return None
        enabled = out.strip() == "enabled"
        ssid = signal = None
        if enabled:
            ok, out = _run(["nmcli", "-t", "-f", "ACTIVE,SSID,SIGNAL", "device", "wifi",
                            "list", "--rescan", "no"])
            if ok:
                ssid, signal = parse_nmcli_active(out)
        return {"enabled": enabled, "ssid": ssid, "signal": signal}

    def set_enabled(self, on):
        return _run(["nmcli", "radio", "wifi", "on" if on else "off"], timeout=10)[0]


def _split_terse(line):
    """nmcli -t escapes ':' and '\\' inside fields with a backslash."""
    out, cur, esc = [], "", False
    for ch in line:
        if esc:
            cur += ch
            esc = False
        elif ch == "\\":
            esc = True
        elif ch == ":":
            out.append(cur)
            cur = ""
        else:
            cur += ch
    out.append(cur)
    return out


def parse_nmcli_active(out):
    """'yes:My Net:72' among the lines -> ('My Net', 72); none active -> (None, None)."""
    for line in out.splitlines():
        f = _split_terse(line)
        if len(f) >= 3 and f[0] == "yes":
            return (f[1] or None), (int(f[2]) if f[2].isdigit() else None)
    return None, None


def wifi_icon(info):
    if not info or not info["enabled"]:
        return "network-wireless-disabled-symbolic"
    if not info["ssid"]:
        return "network-wireless-offline-symbolic"
    s = info["signal"] or 0
    level = "excellent" if s >= 75 else "good" if s >= 50 else "ok" if s >= 25 else "weak"
    return f"network-wireless-signal-{level}-symbolic"


def wifi_text(info):
    if info is None:
        return "Unavailable"
    if not info["enabled"]:
        return "Off"
    return info["ssid"] or "Not connected"


# --------------------------------------------------------------- bluetooth ---

class Bluetooth:
    def __init__(self):
        self.available = shutil.which("bluetoothctl") is not None

    def get(self):
        """{'powered', 'devices': [names]} or None if there's no adapter / bluetoothd."""
        if not self.available:
            return None
        ok, out = _run(["bluetoothctl", "show"])
        if not ok or "Controller" not in out:
            return None
        powered = parse_powered(out)
        devices = []
        if powered:
            ok, out = _run(["bluetoothctl", "devices", "Connected"])
            if ok:
                devices = parse_devices(out)
        return {"powered": powered, "devices": devices}

    def set_powered(self, on):
        if on:
            _run(["rfkill", "unblock", "bluetooth"])    # harmless if not blocked / not allowed
        return _run(["bluetoothctl", "power", "on" if on else "off"], timeout=10)[0]


def parse_powered(show_out):
    for line in show_out.splitlines():
        line = line.strip()
        if line.startswith("Powered:"):
            return line.split(":", 1)[1].strip() == "yes"
    return False


def parse_devices(out):
    """'Device AA:BB:..:FF Name with spaces' lines -> ['Name with spaces']."""
    names = []
    for line in out.splitlines():
        parts = line.strip().split(" ", 2)
        if len(parts) == 3 and parts[0] == "Device":
            names.append(parts[2])
    return names


def bluetooth_icon(info):
    if not info or not info["powered"]:
        return "bluetooth-disabled-symbolic"
    return "bluetooth-active-symbolic"


def bluetooth_text(info):
    if info is None:
        return "Unavailable"
    if not info["powered"]:
        return "Off"
    d = info["devices"]
    if not d:
        return "On"
    return d[0] if len(d) == 1 else f"{d[0]} +{len(d) - 1}"
