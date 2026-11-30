# flipkit

Make the touchscreen and tablet mode of 2-in-1 (convertible) laptops work well
on Linux. First target: **ASUS Vivobook 14 Flip TP3407SA** (Intel Lunar Lake),
Arch Linux, X11 (Openbox/XFCE). Written so other convertibles can be added.

## Features

- **Keyboard and touchpad off when folded.** In tent, stand or tablet
  position the internal keyboard and touchpad stop typing and clicking, like
  Windows does. They come back as soon as you unfold, and several escape
  hatches make sure you can never be locked out.
- **Knows the position:** laptop, tent, stand or tablet, from the hinge sensor
  and which way the keyboard half faces.
- **Floating touch bubble** (only while folded), labelled with the current
  mode. Tap it for a menu:
  - on-screen keyboard on/off
  - lock/unlock the internal keyboard and touchpad
  - auto-rotate on/off
  - previous/next desktop (cycling)
- **Built-in on-screen keyboard:** a docked, translucent, touch-friendly
  keyboard. Labels follow your layouts (English/Persian), modifiers are
  sticky, and it supports multi-touch, key repeat and real shortcuts.
- **Auto-rotation** of the screen, with the touchscreen and stylus remapped to
  match.
- **One command, kept in sync.** `flipkit` runs the system service, the
  session GUI and the CLI (`status`, `lock`, `unlock`, `watch`). Every change,
  wherever it comes from (menu, CLI, Ctrl+Alt+K+B), shows up everywhere
  immediately.

## Status

One application, one command (`flipkit`), two processes:

| Part | Runs as | Does |
|---|---|---|
| `flipkit guard` | system service `flipkit-guard` (unprivileged, sandboxed) | reads the hinge, decides the mode, blocks/unblocks the internal keyboard + touchpad, serves the socket |
| `flipkit bubble` | your X session | floating touch menu, mode display, lock/unlock, on-screen keyboard, desktops, auto-rotation |
| `flipkit status / lock / unlock / watch` | any terminal (or SSH) | inspect and control the guard |

They are kept in sync through one socket (`/run/flipkit/control`). The guard
**pushes** every state change to the bubble immediately.

| Component | State |
|---|---|
| Hinge sensor (needs ASUS ISH firmware) | **Working**, see [docs/tp3407sa.md](docs/tp3407sa.md) |
| Guard: block keyboard + touchpad when folded | Grab/release verified live; installed and running as `flipkit-guard`. Socket and push covered by integration tests |
| Mode detection: laptop / tent / stand / tablet | Verified live (service log shows the right mode while folding). Used only for display, never for blocking |
| Bubble: menu, mode display, live lock/unlock | Verified with the guard in dry-run |
| Auto-rotation (screen + touchscreen/stylus) | Verified live |
| On-screen keyboard | Typing, modifiers and focus verified end to end on a private Xvfb display; Persian labels checked against the live keymap. **Not yet tried with real touch on the device** |
| Ctrl+Alt+K+B escape chord | **Not yet confirmed on this keyboard** (rollover suspected). Check with `tools/chord-diag.py`. The bubble's Keys tile and `flipkit unlock` don't depend on it |
| Tablet-mode signal for other apps (virtual `SW_TABLET_MODE`) | Planned |

## Dependencies

### 1. ASUS ISH firmware (required: this is what exposes the hinge angle)

The hinge angle and the accelerometer come from Intel's sensor hub (ISH). The
generic `ish_lnlm.bin` in linux-firmware fails on this laptop
(`ISH loader: cmd 2 failed 10`), so there are no sensors. It needs ASUS's
model-specific firmware, which linux-firmware does not ship:

```sh
sudo install -Dm644 ish_lnlm_ef534c00_a5460864.bin \
    /usr/lib/firmware/updates/intel/ish/ish_lnlm_ef534c00_a5460864.bin
# reboot (the ISH driver is not in the Arch initramfs, so no mkinitcpio needed)
```

- Source: [KY0000l/ASUS-TP3407SA-FIX-NIX-NIXOS](https://github.com/KY0000l/ASUS-TP3407SA-FIX-NIX-NIXOS),
  `firmware/`. The author says it was extracted from the ASUS Windows ISH
  driver; it is under the Intel Simplified Software License. You can also
  extract your own copy from that driver package.
- sha256 `d06bbaf0857078cef6cc4ceb4705af02987f9d65a481467f655a46af3b2c689f`
- This file is not managed by pacman. Reinstall it if you reinstall the system.
- The file name is model-specific (CRC32s of the DMI vendor and product name,
  see [docs/tp3407sa.md](docs/tp3407sa.md)). Other models need their own.

Check that it worked:

```sh
journalctl -k | grep "ISH loader"    # "firmware loaded", "FW base version: 5.8.0.7724"
cat /sys/bus/iio/devices/*/name      # accel_3d, hinge
cat /sys/bus/iio/devices/iio:device1/in_angl0_raw   # hinge angle in degrees
```

### 2. Kernel modules (stock Arch `linux`, load automatically)

`intel_ish_ipc`, `intel_ishtp`, `intel_ishtp_hid` (sensor-hub transport),
`hid_sensor_hub`, `hid_sensor_custom_intel_hinge` (the `hinge` IIO device),
`hid_sensor_accel_3d` (accelerometer, used for auto-rotation). Tested on
7.3.6-arch1-1.

### 3. Userspace

**`flipkit guard`** (system service):

- `python` ≥ 3.8, standard library only (tested with 3.14). No pip packages.
- `systemd` (the unit uses `Type=notify`, the watchdog and `DynamicUser=`).

**`flipkit bubble`** (runs in your X session). All from the official repos:

```sh
sudo pacman -S --needed python-gobject gtk3 libwnck3 iio-sensor-proxy \
    xorg-xrandr xorg-xinput
```

| Package | Used for |
|---|---|
| `python-gobject`, `gtk3` | the bubble and menu |
| `libwnck3` | previous/next desktop (EWMH) |
| `libxtst`, `libx11` | the built-in on-screen keyboard sends keys through XTest (already installed with Xorg) |
| `iio-sensor-proxy` | accelerometer orientation for auto-rotation (system service) |
| `xorg-xrandr`, `xorg-xinput` | rotating the screen and remapping touchscreen + stylus |
| a compositor (`picom`) | real transparency and the keyboard's shadow; without one the bubble's corners and the keyboard's background are opaque |
| `xorg-server-xvfb` (optional) | only for `tests/test_keyboard.py`, which is skipped without it |

Other:

- To control the guard from the bubble, and to run the tools and tests
  without sudo, your user must be in the `input` group.
- X11 only for now. Rotation and the always-on-top popups use X11 APIs.

## Install

```sh
cd ~/py/flipkit
sudo ./install.sh                          # runs all tests first; installs, does NOT enable
sudo systemctl enable --now flipkit-guard
echo 'sleep 1; flipkit bubble &' >> ~/.config/openbox/autostart
flipkit bubble &                           # start it now without logging out
flipkit status
```

Installed files: `/usr/local/bin/flipkit`, `/usr/local/lib/flipkit/flipkit/`,
`/etc/systemd/system/flipkit-guard.service`, `/usr/local/share/doc/flipkit/`.
Re-running `install.sh` upgrades and restarts the guard if it is running. It
also removes files from the older `tablet-mode-guard` / `flipkit-bubble` layout.
`sudo ./install.sh uninstall` removes everything.

Openbox runs `~/.config/openbox/autostart`. `~/.config/autostart/*.desktop`
entries do not run here because `python-pyxdg` is not installed.

## flipkit guard

Reads the hinge angle from the IIO `hinge` sensor. When folded (tent, stand or
tablet) it takes exclusive control of the internal keyboard and touchpad
(`EVIOCGRAB`), so their input reaches nothing: not X, not the TTY, not the
login screen. Touchscreen, stylus, power and volume buttons keep working.

### Safety design (the keyboard must always come back)

- **Nothing persistent.** The grab lives only as long as the daemon's file
  descriptors. A crash, `kill -9`, OOM kill or stop makes the kernel release
  the keyboard immediately.
- **Watchdog.** systemd kills the daemon if its loop stalls for 5 s.
- **Unknown means laptop mode.** A missing or unreadable sensor, a read error,
  startup and resume all leave the keyboard enabled. Every sysfs read is a
  fresh, synchronous query to the sensor hub, so a dead hub returns an error,
  never a stale angle.
- **Hysteresis and debounce.** Folded posture turns on at ≥200° held for 4 reads
  (0.8 s). It turns off at ≤185° after 2 reads (0.4 s): slow to lock, quick to
  unlock.
- **Wrap-around.** Folding past 360° reads as a small angle (like a closed
  lid). Such a reading counts as 360+x only if the previous reading was ≥300°
  *and* the ACPI lid is open.
- **No stuck keys.** The keyboard is never grabbed while one of its keys is
  held down.
- **Escape hatches** (they release input until the hinge next returns to the
  laptop range):
  - hold **Ctrl + Alt + K + B** (checked against the kernel's held-key state)
  - type **`unlock`** then **Enter**
  - tap the bubble's **Keys** tile (touchscreen; never grabbed)
  - run `flipkit unlock` (terminal on the touchscreen, or SSH)
- **Last resort.** `sudo systemctl stop flipkit-guard`, or reboot.

### Modes

`posture` is the safety decision: `laptop` or `tablet` (folded), using the
hysteresis above. `mode` only names the folded posture for display:

| mode | rule | measured (hinge / keyboard half) |
|---|---|---|
| laptop | not folded | ~100 / ~27 |
| tent | folded, keyboard half not face-down | ~270 / ~263 |
| stand | folded, keyboard half face-down (150–230°) | ~285 / ~190 |
| tablet | hinge ≥ 330° | 360 / ~193 |

A mode change must be seen on 3 reads in a row, so the label doesn't flicker.

### Socket protocol (`flipkit/protocol.py`)

`/run/flipkit/control` is a Unix socket, mode 0660, group `input`. Being in
`input` already lets you read the keyboard, so access grants nothing new. Each
connection sends one line:

| command | reply |
|---|---|
| `status` | one JSON state line |
| `lock` | `ok`, or `ignored: ...` in laptop posture |
| `unlock [source]` | `ok`; `source` comes back as `unlocked_by` |
| `watch` | the connection stays open: one JSON line now and one on every change |

State, also written to `/run/flipkit/state` (world-readable):

```json
{"posture": "tablet", "mode": "stand", "input": "unlocked", "override": true,
 "unlocked_by": "Ctrl+Alt+K+B", "angle": 287, "sensor": true, "dry_run": false}
```

An unlock from any source lasts until the laptop returns to laptop posture.
The next fold locks again. If the guard stops, it pushes an "unlocked,
stopped" state before exiting.

### Options

```
--enter 200 --exit 185            folded/laptop hinge thresholds (degrees)
--enter-samples 4 --exit-samples 2
--tablet-from 330                 mode "tablet" at/above this angle
--poll-ms 200
--wrap-max 30 --wrap-from 300     wrap-around handling
--keyboard-phys isa0060/serio0    which devices to grab (by phys prefix)
--touchpad-phys i2c-ASCE1205:00
--state-file PATH                 default $RUNTIME_DIRECTORY/state   (/run/flipkit/state)
--control-socket PATH             default $RUNTIME_DIRECTORY/control (/run/flipkit/control)
--dry-run                         log decisions, never grab
--simulate-angle N                testing only: pretend the hinge reads N
--simulate-keyboard-angle N       testing only: keyboard-half angle (mode detection)
```

Change options with `sudo systemctl edit flipkit-guard` (override `ExecStart=`).
Logs: `journalctl -u flipkit-guard -f`.

## flipkit bubble

A small translucent circle labelled with the current mode (TENT, STAND,
TABLET). It appears when the laptop is folded. Drag it anywhere; its position
is remembered, as fractions of the screen, in `~/.config/flipkit/bubble.json`,
so it survives rotation. Tap it to open the panel, and tap again or press
**✕** to close. The panel never closes on its own.

| Control | What it does |
|---|---|
| header | current mode with an icon, e.g. "Stand mode" |
| **Keyboard** tile | toggle flipkit's on-screen keyboard. It stays until you tap again or press its ⌄ key |
| **Keys** tile | lock/unlock the internal keyboard and touchpad. Orange (and an orange bubble ring) means unlocked |
| **Rotation** tile | auto-rotate ↔ locked. Every fold starts on auto |
| **‹ Desktop N of M ›** | previous/next desktop, cycling (after the last comes the first). Fast taps build on the last requested desktop |
| status line | who unlocked the keyboard (this menu, the command line, Ctrl+Alt+K+B), dry-run, or "guard not running" |

Behaviour:

- **Live sync:** the bubble holds a `watch` subscription. If the guard
  restarts, the bubble reconnects every 2 s, and meanwhile treats the keyboard
  as unlocked and unmanaged. It never shows "locked" unless the guard says so.
- **Rotation** follows `iio-sensor-proxy` (debounced 400 ms). It rotates the
  internal panel with `xrandr` and sets the Coordinate Transformation Matrix on
  every absolute input device (touchscreen and stylus: the ones with a libinput
  calibration matrix).
- **Back to laptop posture:** the bubble, panel and keyboard hide, and the
  screen returns to normal. Quitting the bubble also restores normal
  orientation.
- The bubble, panel and keyboard never take keyboard focus, so typing goes to
  the app you were using.

### On-screen keyboard (`flipkit/keyboard.py`)

flipkit has its own keyboard. onboard is not used and can be uninstalled.

![](docs/keyboard-en.png)
![](docs/keyboard.png)

- **Look:** a dark translucent card with rounded corners and a soft shadow,
  floating just above the bottom edge. Keys have a little depth, icons are
  drawn as vectors, Enter and active keys are blue, and a key lights up blue
  while pressed (briefly after a quick tap). One-shot modifiers are dim blue,
  locked ones bright blue. Clicks in the transparent margins go to the
  windows behind.
- **Docked at the bottom** of the screen, nearly full width in portrait and
  centred in landscape. It reserves its space (`_NET_WM_STRUT_PARTIAL`), so
  maximized windows shrink to end above it instead of hiding under it. It
  follows rotation.
- **Real keys:** every key is a physical key position sent through XTest. The
  app with focus sees an ordinary key press and XKB applies your layout, so
  shortcuts (Ctrl+C, Alt+Tab, Super), dead keys and Persian all behave like
  the real keyboard.
- **Labels follow your layout:** they are read from the live keymap for the
  active layout and the Shift/Caps state. A key's shifted character is shown
  small in its corner. The **EN/FA** key cycles through your XKB layouts
  (`us,ir` here); switching with Super+Space on the real keyboard updates the
  labels too. Invisible characters are named (ZWNJ on Shift+Space in Persian,
  ZWJ).
- **Sticky modifiers:** tap Shift/Ctrl/Alt/Super once for the next key only,
  twice to lock (blue with a bar), and once more to release. Modifiers are only
  pressed around each key, so nothing can stay stuck down.
- **Top row:** Esc, F1–F12, Home, End, PgUp, PgDn, Del, and ⌄ to hide.
- **Multi-touch** (two-thumb typing). Held keys repeat after 450 ms, except
  Esc, Tab, Enter and Caps.

Options: `--show-in-laptop` (keep the bubble visible in laptop mode, labelled
LAPTOP), `--run-dir DIR` (default `/run/flipkit`, or `$FLIPKIT_RUN_DIR`).

## Layout

```
bin/flipkit                  launcher (finds the package in the repo or /usr/local/lib/flipkit)
flipkit/cli.py               flipkit guard | bubble | status | lock | unlock | watch
flipkit/protocol.py          socket protocol + state schema shared by all parts
flipkit/guard.py             the service (Python standard library only)
flipkit/bubble.py            the GUI (GTK3, X11)
flipkit/keyboard.py          on-screen keyboard (GTK3 + cairo)
flipkit/xkeys.py             XTest typing, XKB layout group, struts (ctypes)
docs/keyboard*.png           keyboard previews (landscape English, portrait Persian)
systemd/flipkit-guard.service
tests/                       python3 -I tests/test_tablet_mode_guard.py
                             python3 -I tests/test_control_socket.py  (guard in --dry-run)
                             python3 -I tests/test_keyboard.py  (types into a text field on a private Xvfb)
tools/chord-diag.py          shows which escape-chord keys the kernel sees (no grab)
docs/tp3407sa.md             hardware notes and measurements for the TP3407SA
install.sh
```

## Testing a change safely

Always cap live tests with a hard kill, so a bug can never lock the keyboard
for long:

```sh
timeout -s KILL 20 python3 -I bin/flipkit guard --simulate-angle 360 --state-file '' --control-socket ''
```

To try everything without blocking anything, run the guard in dry-run with a
private runtime dir:

```sh
export FLIPKIT_RUN_DIR=$(mktemp -d) RUNTIME_DIRECTORY=$FLIPKIT_RUN_DIR
timeout -s KILL 600 python3 -I bin/flipkit guard --dry-run --simulate-angle 287 --simulate-keyboard-angle 192 &
python3 -I bin/flipkit bubble &
python3 -I bin/flipkit status
```

When stopping test processes, don't run `pkill -f 'flipkit bubble'` from a
shell command line that also contains that text, because it will kill that
shell too.

## Adding another laptop

You need three things: an angle source (IIO `hinge`, or two accelerometers),
the `phys` prefixes of the internal keyboard and touchpad, and that machine's
angle quirks (wrap-around, readings in each position, keyboard-half angle per
mode). Record them in `docs/<model>.md`.
