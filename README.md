# flipkit

**Tablet mode for 2-in-1 laptops on Linux.**

When you fold a convertible laptop into tent, stand or tablet position,
Windows turns off the keyboard and touchpad and gives you touch controls.
Linux doesn't. flipkit adds that:

- **The keyboard and touchpad turn off while the laptop is folded**, so the
  keys under your hands don't type or click. They come back when you unfold.
- **A floating touch bubble** appears while folded. Tap it for a menu:
  clock and battery, Wi-Fi and Bluetooth, on-screen keyboard, keyboard lock
  status, auto-rotate, desktops, switching, minimizing and closing windows,
  an app launcher, brightness and volume.
- **A built-in on-screen keyboard** that follows your keyboard layouts.
- **Auto-rotation**: the screen, touchscreen and stylus turn with the device.
- **Touch gestures**: long-press for right-click, two-finger scrolling,
  four-finger swipes to change desktops, and double-tap that works as a
  double-click (to open folders in Thunar, for example).

It was built for the **ASUS Vivobook 14 Flip TP3407SA** (Arch Linux, X11,
Openbox). Other convertibles can be added (see the end of this file).

![The bubble and its menu](docs/bubble.png)

## Install

```sh
cd ~/py/flipkit
sudo ./install.sh                          # runs the tests, then installs
sudo systemctl enable --now flipkit-guard  # the background service
echo 'sleep 1; flipkit bubble &' >> ~/.config/openbox/autostart
flipkit bubble &                           # start it now without logging out
```

To upgrade, run `sudo ./install.sh` again (it restarts the service), then
`flipkit bubble --replace &` to restart the bubble. To remove everything, run
`sudo ./install.sh uninstall`.

Before installing, check the [dependencies](#dependencies). The hinge sensor
needs a firmware file that is not in linux-firmware.

## How to use it

Just fold the laptop. Past about 200° the internal keyboard and touchpad stop
working, and the bubble appears at the edge of the screen, labelled with the
current mode (TENT, STAND or TABLET). Unfold it, and the keys work again and
the bubble goes away.

### The bubble

Drag the bubble anywhere; it remembers its position. Tap it to open the menu,
and tap it again or press ✕ to close.

| Control | What it does |
|---|---|
| **clock** | time, date, and battery charge with the time left (or time to full) |
| **Wi-Fi** | shows the connected network. Tap to turn Wi-Fi off or on. |
| **Bluetooth** | shows the connected device. Tap to turn Bluetooth off or on. |
| **Apps** | open the app launcher: your favorites in a row at the top, and all your installed apps below. Drag to scroll and tap an app to start it. Long-press an app (or right-click it) to add it to favorites or remove it; the ★ button switches to a mode where each tap does that. Tap ✕ or the bubble to close it. |
| **Keyboard** | show or hide the on-screen keyboard |
| **Keys locked / unlocked** | status only (not a button): whether the internal keyboard and touchpad are locked. If they were unlocked (from the command line or a shortcut), the tile and the bubble's ring turn orange until you next unfold. |
| **Auto-rotate** | lock the screen in its current orientation, or let it rotate again |
| **‹ Desktop N of M ›** | previous or next desktop (wraps around) |
| **Current window** | the heading shows which window you're on (*2 of 3*), and the wide button shows its icon and name. Tap it to switch to the next open window on this desktop, like Alt+Tab. |
| **Minimize / Close** | minimize or close that window. An app with unsaved work still asks first. A quick double tap never closes two windows. |
| **☀ slider** | screen brightness |
| **🔊 slider** | volume. Tap the speaker to mute. |

![The app launcher](docs/launcher.png)

The menu always shows the real state, and updates right away when it
changes.

### Touch gestures

While the laptop is folded, the touchscreen understands:

| Gesture | Does |
|---|---|
| tap, drag | the same as always (the app gets the touch) |
| double-tap | double-click, e.g. to open a folder in Thunar (see below) |
| hold one finger still for half a second | right-click there, for context menus |
| drag two fingers | scroll (up/down and sideways) |
| swipe four fingers left / right | next / previous desktop |

Touches on flipkit's own windows (the keyboard, menu and launcher) are never
changed. Start the bubble with `--no-gestures` to turn gestures off.

GTK apps only count two taps as a double-click if they land within 5 px of
each other, which fingers rarely manage. While folded, the bubble raises Xfce's
*Double click distance* (`Net/DoubleClickDistance`) to 32 px. It puts your own
value back when you unfold or quit, and after a crash at the next start.

### On-screen keyboard

![](docs/keyboard-en.png)
![](docs/keyboard.png)

- It docks at the bottom of the screen, and maximized windows shrink so they
  aren't hidden under it.
- It types into whichever app you were using, exactly like the real keyboard,
  so shortcuts like Ctrl+C and Alt+Tab work.
- The key labels follow your current layout. The **EN/FA** key switches
  layouts.
- **Shift, Ctrl, Alt and Super** are sticky: tap once to apply to the next
  key, twice to lock, and once more to release.
- Holding a key repeats it. You can type with several fingers at once.
- The top row has Esc, F1–F12, Home/End/PgUp/PgDn/Del, **PrtSc** (takes a
  screenshot with your desktop's screenshot tool), and **⌄** to hide the
  keyboard.

### Getting the keyboard back

The keyboard can never get stuck disabled. Any of these turns it back on:

- unfold the laptop
- hold **Ctrl + Alt + K + B** on the disabled keyboard
- type `unlock` and press **Enter** on the disabled keyboard
- run `flipkit unlock` in a terminal or over SSH
- run `sudo systemctl stop flipkit-guard`, or reboot

On the TP3407SA the laptop's firmware also turns the keyboard and touchpad
off when it's folded, so unlocking there doesn't bring them back. flipkit's
lock is still useful as a backstop. `python3 -I tools/input-diag.py` shows
whether the hardware sends any events while folded.

If the service crashes or is stopped, the kernel releases the keyboard
immediately. If the hinge sensor is missing or fails, flipkit treats the
laptop as unfolded.

### Command line

```sh
flipkit status         # mode, hinge angle, whether input is locked
flipkit lock           # lock the keyboard + touchpad (only while folded)
flipkit unlock         # unlock until you next unfold
flipkit watch          # print every state change as it happens
```

Logs: `journalctl -u flipkit-guard -f` for the service, and
`~/.local/state/flipkit/bubble.log` for the bubble. To change the service's
settings (fold angles, which devices to disable), see `flipkit guard --help`
and `sudo systemctl edit flipkit-guard`.

## How it works

flipkit is one command with two parts:

- **`flipkit guard`** is a small sandboxed system service. It reads the hinge
  angle from the sensor hub, works out the mode (laptop, tent, stand or
  tablet), and takes exclusive control of the internal keyboard and touchpad
  while folded (`EVIOCGRAB`). The touchscreen, stylus and power and volume
  buttons are never touched.
- **`flipkit bubble`** runs in your X session. It shows the bubble, the menu
  and the on-screen keyboard, and handles rotation, touch gestures and the
  double-tap distance while folded.

They talk over a Unix socket, `/run/flipkit/control`, which is described in
`flipkit/protocol.py`. Every change is pushed to the bubble as it happens.

Tests: `for t in tests/test_*.py; do python3 -I "$t"; done`. The guard is always tested in `--dry-run`,
which never disables anything. Hardware notes and measurements are in
[docs/tp3407sa.md](docs/tp3407sa.md).

## Dependencies

### 1. Hinge sensor firmware (required)

On the TP3407SA, the hinge angle and the accelerometer come from Intel's
sensor hub (ISH). The generic firmware in linux-firmware fails on this model
(`ISH loader: cmd 2 failed 10`). It needs ASUS's model-specific file:

```sh
sudo install -Dm644 ish_lnlm_ef534c00_a5460864.bin \
    /usr/lib/firmware/updates/intel/ish/ish_lnlm_ef534c00_a5460864.bin
# then reboot
```

- Source: [KY0000l/ASUS-TP3407SA-FIX-NIX-NIXOS](https://github.com/KY0000l/ASUS-TP3407SA-FIX-NIX-NIXOS)
  (`firmware/`). It was extracted from the ASUS Windows ISH driver and is under
  the Intel Simplified Software License.
- sha256 `d06bbaf0857078cef6cc4ceb4705af02987f9d65a481467f655a46af3b2c689f`
- pacman doesn't manage this file, so reinstall it if you reinstall the
  system.

Check that it works: `cat /sys/bus/iio/devices/*/name` should list `hinge`
and `accel_3d`.

### 2. Kernel

Use the stock Arch `linux` kernel; the modules load automatically:
`intel_ish_ipc`, `intel_ishtp_hid`, `hid_sensor_hub`,
`hid_sensor_custom_intel_hinge`, `hid_sensor_accel_3d`.

### 3. Packages

```sh
sudo pacman -S --needed python python-gobject gtk3 libwnck3 iio-sensor-proxy \
    xorg-xrandr xorg-xinput
```

| Package | Used for |
|---|---|
| `python` ≥ 3.8 | everything. The service uses only the standard library. |
| `systemd` | runs the service. Its logind also sets the brightness without root. |
| `python-gobject`, `gtk3` | the bubble, menu and on-screen keyboard |
| `libwnck3` | switching desktops and windows, minimizing and closing them |
| `iio-sensor-proxy` | screen orientation for auto-rotation |
| `xorg-xrandr`, `xorg-xinput` | rotating the screen, touchscreen and stylus |
| `wireplumber` (or `libpulse`) | volume control |
| `networkmanager` (`nmcli`) | Wi-Fi status and on/off |
| `bluez-utils` (`bluetoothctl`) | Bluetooth status and on/off |
| `libx11`, `libxtst`, `libxi` | typing from the on-screen keyboard, and touch gestures (installed with Xorg) |
| `picom` (recommended) | transparency and shadows. Without a compositor, these areas are drawn opaque. |
| `brightnessctl` (optional) | brightness fallback |
| `xfconf` (part of Xfce, optional) | finger-friendly double-tap while folded. Without Xfce's settings daemon this is skipped. |
| `xorg-server-xvfb` (optional) | the on-screen keyboard and app launcher tests |

Also:

- Your user must be in the `input` group: the bubble uses the guard's
  socket for live status, and `flipkit lock`/`unlock` need it too.
- flipkit supports X11 only for now.

### Other laptops

To support another model you need three things:

- a hinge angle source (an IIO `hinge` sensor, or two accelerometers)
- the `phys` names of its internal keyboard and touchpad, passed to the guard
  as `--keyboard-phys` and `--touchpad-phys`
- the angles it reports in each position

Record them in `docs/<model>.md`, like [docs/tp3407sa.md](docs/tp3407sa.md).
