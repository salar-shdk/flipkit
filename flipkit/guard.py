"""flipkit guard: disable the internal keyboard and touchpad in tent/stand/tablet mode.

ASUS Vivobook 14 Flip TP3407SA (needs the ASUS ISH firmware so the IIO "hinge"
sensor exists).

How input is disabled: EVIOCGRAB on the internal keyboard/touchpad evdev nodes.
While grabbed, every other consumer (X, Wayland, TTY, login screen) stops
receiving their events. The kernel drops the grab as soon as our file
descriptors close, so a crash, kill -9, OOM kill or watchdog kill ALWAYS gives
the keyboard back. Nothing is changed persistently.

Fail-safe rules (laptop mode = keyboard enabled):
  * unknown / unreadable / missing hinge sensor            -> laptop mode
  * tablet mode needs angle >= ENTER for ENTER_SAMPLES consecutive reads
  * EXIT_SAMPLES reads <= EXIT, or any sensor error         -> laptop mode
  * escape hatches, both work while grabbed (they release input until the hinge
    next goes below EXIT, so a stuck sensor can't re-lock you):
      - hold Ctrl + Alt + K + B together (and no other key)
      - type the word "unlock" then Enter
  * the keyboard is never grabbed while a key on it is held down (avoids keys
    getting stuck/auto-repeating in X)
  * systemd watchdog: if the loop hangs, systemd kills us -> grab released
"""

import argparse
import fcntl
import grp
import json
import os
import select
import signal
import socket
import struct
import sys
import time

from . import protocol

EVIOCGRAB = 0x40044590           # _IOW('E', 0x90, int)
EVIOCGKEY_96 = 0x80604518        # _IOR('E', 0x18, 96 bytes): currently held keys
EV_KEY = 0x01
INPUT_EVENT = struct.Struct("llHHi")  # struct input_event on 64-bit

KEY_LEFTCTRL, KEY_RIGHTCTRL, KEY_LEFTALT, KEY_RIGHTALT = 29, 97, 56, 100
KEY_K, KEY_B = 37, 48
KEY_U, KEY_N, KEY_L, KEY_O, KEY_C = 22, 49, 38, 24, 46
KEY_ENTER, KEY_KPENTER = 28, 96
UNLOCK_WORD = [KEY_U, KEY_N, KEY_L, KEY_O, KEY_C, KEY_K]

IIO_DIR = "/sys/bus/iio/devices"
INPUT_DIR = "/sys/class/input"
LID_DIR = "/proc/acpi/button/lid"


_UNDER_JOURNAL = bool(os.environ.get("JOURNAL_STREAM"))


def log(msg):
    if not _UNDER_JOURNAL:
        msg = time.strftime("%H:%M:%S ") + msg
    print(msg, flush=True)


# ---------------------------------------------------------------- systemd ----

def sd_notify(msg):
    addr = os.environ.get("NOTIFY_SOCKET")
    if not addr:
        return
    if addr.startswith("@"):
        addr = "\0" + addr[1:]
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as s:
            s.connect(addr)
            s.sendall(msg.encode())
    except OSError:
        pass


# ------------------------------------------------------------ sensors -------

def read_text(path):
    try:
        with open(path) as f:
            return f.read().strip()
    except OSError:
        return ""


def find_channel(label):
    """Path of in_anglN_raw with the given label on the IIO device named 'hinge'.
    Labels on the TP3407SA: 'hinge', 'screen', 'keyboard'."""
    try:
        devs = sorted(d for d in os.listdir(IIO_DIR) if d.startswith("iio:device"))
    except OSError:
        return None
    for d in devs:
        base = os.path.join(IIO_DIR, d)
        if read_text(os.path.join(base, "name")) != "hinge":
            continue
        try:
            entries = sorted(os.listdir(base))
        except OSError:
            continue
        for n in entries:
            if n.startswith("in_angl") and n.endswith("_label") \
                    and read_text(os.path.join(base, n)) == label:
                return os.path.join(base, n[: -len("_label")] + "_raw")
    return None


def find_hinge():
    return find_channel("hinge")


def read_angle(path):
    """Fresh synchronous read from the sensor hub. None on any failure."""
    try:
        v = int(read_text(path))
    except ValueError:
        return None
    return v if 0 <= v <= 360 else None


def lid_is_open():
    """True only if an ACPI lid reports 'open'. Unknown -> False (fail-safe)."""
    try:
        for d in os.listdir(LID_DIR):
            if "open" in read_text(os.path.join(LID_DIR, d, "state")):
                return True
    except OSError:
        pass
    return False


# ---------------------------------------------------------- escape hatch ----

CHORD_KEYS = {KEY_LEFTCTRL, KEY_RIGHTCTRL, KEY_LEFTALT, KEY_RIGHTALT, KEY_K, KEY_B}


def chord_satisfied(held):
    """Ctrl + Alt + K + B all held, and at most one other key (tolerates a resting key)."""
    ctrl = held & {KEY_LEFTCTRL, KEY_RIGHTCTRL}
    alt = held & {KEY_LEFTALT, KEY_RIGHTALT}
    if not (ctrl and alt and KEY_K in held and KEY_B in held):
        return False
    others = held - CHORD_KEYS
    return len(others) <= 1


class EscapeDetector:
    """Watches key events from the grabbed internal keyboard for the escape hatches.

    The chord is checked against `held_fn()`, the kernel's authoritative set of
    currently-held keys (EVIOCGKEY), so no self-tracked state can go stale.
    """

    def __init__(self, held_fn=None):
        self.held_fn = held_fn          # () -> set of held key codes
        self.held = set()               # fallback tracking (only if held_fn is None)
        self.word_pos = 0
        self.word_time = 0.0

    def reset(self):
        self.held.clear()
        self.word_pos = 0

    def feed(self, code, value, now=None):
        """value: 1 press, 0 release, 2 autorepeat. Returns a reason string or None."""
        if value == 0:
            self.held.discard(code)
            return None
        if value != 1:
            return None
        self.held.add(code)

        # Chord: Ctrl + Alt + K + B held together.
        if code in CHORD_KEYS:
            held = self.held_fn() if self.held_fn else None
            if held is None:          # kernel query unavailable: fall back, never disable the hatch
                held = self.held
            if chord_satisfied(held):
                self.reset()
                return "Ctrl+Alt+K+B"

        # Word: u n l o c k Enter, each key within 5 s of the previous one.
        now = time.monotonic() if now is None else now
        if now - self.word_time > 5:
            self.word_pos = 0
        self.word_time = now
        if self.word_pos == len(UNLOCK_WORD) and code in (KEY_ENTER, KEY_KPENTER):
            self.reset()
            return "unlock+Enter"
        if self.word_pos < len(UNLOCK_WORD) and code == UNLOCK_WORD[self.word_pos]:
            self.word_pos += 1
        else:
            self.word_pos = 1 if code == UNLOCK_WORD[0] else 0
        return None


# ---------------------------------------------------------- input devices ---

def find_targets(kbd_phys, tp_phys):
    """{'/dev/input/eventN': (description, is_keyboard)} for the internal keyboard/touchpad."""
    found = {}
    try:
        names = os.listdir(INPUT_DIR)
    except OSError:
        return found
    for n in names:
        if not n.startswith("event"):
            continue
        dev = os.path.join(INPUT_DIR, n, "device")
        phys = read_text(os.path.join(dev, "phys"))
        name = read_text(os.path.join(dev, "name"))
        is_kbd = bool(kbd_phys) and phys.startswith(kbd_phys)
        if is_kbd or (tp_phys and phys.startswith(tp_phys)):
            found["/dev/input/" + n] = (f"{name} ({phys})", is_kbd)
    return found


def held_keys(fd):
    """Set of key codes the kernel says are held right now on this device, or None."""
    buf = bytearray(96)
    try:
        fcntl.ioctl(fd, EVIOCGKEY_96, buf)
    except OSError:
        return None
    return {i * 8 + b for i, byte in enumerate(buf) if byte for b in range(8) if byte >> b & 1}


def keys_held(fd):
    return bool(held_keys(fd))


class Grabber:
    def __init__(self, kbd_phys, tp_phys, dry_run):
        self.kbd_phys = kbd_phys
        self.tp_phys = tp_phys
        self.dry_run = dry_run
        self.fds = {}            # path -> (fd, desc)
        self.expected = set()    # target paths seen on the last grab() pass
        self.kbd_fd = None       # fd of the grabbed internal keyboard
        self.dry_logged = set()
        self.waiting_logged = False
        self.escape = EscapeDetector(held_fn=self._kbd_held)

    def _kbd_held(self):
        return held_keys(self.kbd_fd) if self.kbd_fd is not None else None

    @property
    def active(self):
        return bool(self.fds or self.dry_logged)

    def state(self):
        """What is really blocked right now: 'locked' only when every internal
        keyboard/touchpad node found on the last pass is grabbed, 'partial' when
        some are (e.g. waiting for a held key to be released), else 'unlocked'."""
        held = set(self.fds) | self.dry_logged
        if not held:
            return "unlocked"
        return "locked" if self.expected and self.expected <= held else "partial"

    def grab(self):
        """Grab any target not yet grabbed. Safe to call repeatedly."""
        targets = find_targets(self.kbd_phys, self.tp_phys)
        self.expected = set(targets)
        for path, (desc, is_kbd) in targets.items():
            if path in self.fds or path in self.dry_logged:
                continue
            if self.dry_run:
                log(f"[dry-run] would grab {path} {desc}")
                self.dry_logged.add(path)
                continue
            try:
                fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_CLOEXEC)
            except OSError as e:
                log(f"warning: open {path}: {e}")
                continue
            if is_kbd and keys_held(fd):
                # Grabbing now would swallow the key-up and leave the key stuck in X.
                if not self.waiting_logged:
                    log("keyboard has a key held; waiting for release before grabbing")
                    self.waiting_logged = True
                os.close(fd)
                continue
            try:
                fcntl.ioctl(fd, EVIOCGRAB, 1)
            except OSError as e:
                log(f"warning: grab {path}: {e}")
                os.close(fd)
                continue
            if not self.fds:
                self.escape.reset()   # only when a fresh grab session starts
            self.fds[path] = (fd, desc)
            if is_kbd:
                self.kbd_fd = fd
            self.waiting_logged = False
            log(f"grabbed {path} {desc}")

    def release(self):
        for path, (fd, desc) in list(self.fds.items()):
            try:
                fcntl.ioctl(fd, EVIOCGRAB, 0)
            except OSError:
                pass
            try:
                os.close(fd)
            except OSError:
                pass
            log(f"released {path} {desc}")
        self.fds.clear()
        self.expected.clear()
        self.kbd_fd = None
        if self.dry_logged:
            log("[dry-run] would release all")
            self.dry_logged.clear()
        self.waiting_logged = False
        self.escape.reset()

    def drain(self, timeout, wake=()):
        """Read and discard events from grabbed devices for up to `timeout` s,
        returning early when any fd in `wake` (the control socket) is readable.
        Returns an escape reason string if an escape hatch was used."""
        fd_to_path = {fd: p for p, (fd, _) in self.fds.items()}
        try:
            ready, _, _ = select.select(list(fd_to_path) + list(wake), [], [], timeout)
        except (OSError, ValueError):
            return None
        reason = None
        for fd in ready:
            path = fd_to_path.get(fd)
            if path is None:
                continue              # a wake fd: the main loop handles it
            try:
                data = os.read(fd, INPUT_EVENT.size * 64)
            except BlockingIOError:
                continue
            except OSError as e:
                # Device vanished (e.g. re-enumerated after resume): drop it;
                # it is re-grabbed on the next pass if still in tablet mode.
                log(f"device {path} went away: {e}")
                os.close(fd)
                self.fds.pop(path, None)
                if fd == self.kbd_fd:
                    self.kbd_fd = None
                continue
            if fd != self.kbd_fd:
                continue              # touchpad events: discard (its BTN_* codes must not
                                      # interfere with the keyboard escape hatches)
            for off in range(0, len(data) - INPUT_EVENT.size + 1, INPUT_EVENT.size):
                _, _, etype, code, value = INPUT_EVENT.unpack_from(data, off)
                if etype == EV_KEY:
                    r = self.escape.feed(code, value)
                    if r:
                        reason = r
        return reason


# -------------------------------------------------------------- modes -------

def classify_mode(angle, keyboard_angle, tablet_from):
    """Name the folded posture. Only called while posture is 'tablet' (folded),
    so it never affects whether input is blocked; it is for display.

    Measured on the TP3407SA (hinge / keyboard-half orientation):
      tent   ~270 / ~263   (keyboard half standing on its edge)
      stand  ~285 / ~190   (keyboard face down on the table)
      tablet  360 / ~193
    """
    if angle is not None and angle >= tablet_from:
        return "tablet"
    if keyboard_angle is not None and 150 <= keyboard_angle <= 230:
        return "stand"
    return "tent"


class ModeFilter:
    """A mode change must be seen on `need` consecutive reads (avoids flicker)."""

    def __init__(self, need=3):
        self.need = need
        self.mode = "laptop"
        self.cand = None
        self.count = 0

    def update(self, observed):
        if observed == self.mode:
            self.cand, self.count = None, 0
        elif observed == self.cand:
            self.count += 1
            if self.count >= self.need:
                self.mode, self.cand, self.count = observed, None, 0
        else:
            self.cand, self.count = observed, 1
        return self.mode

    def force(self, mode):
        self.mode, self.cand, self.count = mode, None, 0


# ---------------------------------------------------------- control socket ---

class ControlServer:
    """Unix socket for clients (see protocol.py): status, lock, unlock, watch.

    Permissions: 0660, group "input". Anyone in "input" can already read the
    keyboard directly, so this grants nothing new. Watchers get one JSON line
    per state change; a watcher that stops reading is dropped, never waited on.
    """

    MAX_WATCHERS = 16

    def __init__(self, path, group="input"):
        self.path = path
        self.sock = None
        self.watchers = []
        if not path:
            return
        try:
            os.unlink(path)
        except FileNotFoundError:
            pass
        try:
            s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            s.bind(path)
            s.listen(8)
            s.setblocking(False)
            self.sock = s
        except OSError as e:
            log(f"warning: control socket {path}: {e}")
            return
        try:
            os.chown(path, -1, grp.getgrnam(group).gr_gid)
            os.chmod(path, 0o660)
        except (OSError, KeyError) as e:
            log(f"warning: control socket permissions: {e}")
        log(f"control socket: {path}")

    def poll(self, handler, state):
        """Accept pending connections. handler(cmd) -> reply string.
        `state()` returns the current public state (for watch/status)."""
        if not self.sock:
            return
        for _ in range(8):
            try:
                conn, _ = self.sock.accept()
            except (BlockingIOError, OSError):
                return
            try:
                conn.settimeout(0.2)
                cmd = conn.recv(64).decode(errors="replace").strip().lower()
            except OSError:
                conn.close()
                continue
            if cmd == "watch":
                if len(self.watchers) >= self.MAX_WATCHERS:
                    self._send_close(conn, b"error: too many watchers\n")
                    continue
                conn.setblocking(False)
                if self._push_one(conn, protocol.encode(state())):
                    self.watchers.append(conn)
                continue
            reply = handler(cmd)
            self._send_close(conn, (reply + "\n").encode())

    @staticmethod
    def _send_close(conn, data):
        try:
            conn.sendall(data)
        except OSError:
            pass
        conn.close()

    @staticmethod
    def _push_one(conn, data):
        try:
            sent = conn.send(data)
            if sent == len(data):
                return True
        except OSError:
            pass
        conn.close()                 # slow or gone: drop, never block the guard
        return False

    def fds(self):
        return (self.sock.fileno(),) if self.sock else ()

    def broadcast(self, state):
        if self.watchers:
            data = protocol.encode(state)
            self.watchers = [c for c in self.watchers if self._push_one(c, data)]

    def close(self):
        for c in self.watchers:
            c.close()
        self.watchers = []
        if self.sock:
            self.sock.close()
            try:
                os.unlink(self.path)
            except OSError:
                pass


# ------------------------------------------------------------------- main ---

def write_state(path, state):
    """Atomically write the JSON status (world-readable)."""
    if not path:
        return
    try:
        tmp = path + ".tmp"
        with open(tmp, "w") as f:
            json.dump(state, f)
            f.write("\n")
        os.chmod(tmp, 0o644)
        os.replace(tmp, path)
    except OSError:
        pass


def build_parser():
    rt = os.environ.get("RUNTIME_DIRECTORY", "").split(":")[0] or protocol.RUN_DIR
    state_default, control_default = protocol.paths(rt)
    ap = argparse.ArgumentParser(prog="flipkit guard", description=__doc__.split("\n")[0])
    ap.add_argument("--enter", type=int, default=200, help="folded at/above this hinge angle (default 200)")
    ap.add_argument("--exit", type=int, default=185, help="laptop at/below this hinge angle (default 185)")
    ap.add_argument("--enter-samples", type=int, default=4, help="consecutive reads >= enter needed (default 4)")
    ap.add_argument("--exit-samples", type=int, default=2, help="consecutive reads <= exit needed (default 2)")
    ap.add_argument("--tablet-from", type=int, default=330, help="mode 'tablet' at/above this angle (default 330)")
    ap.add_argument("--poll-ms", type=int, default=200)
    ap.add_argument("--wrap-max", type=int, default=30, help="raw readings <= this may be wrapped past 360 (default 30)")
    ap.add_argument("--wrap-from", type=int, default=300, help="...only if the previous angle was >= this (default 300)")
    ap.add_argument("--keyboard-phys", default="isa0060/serio0", help="phys prefix of internal keyboard")
    ap.add_argument("--touchpad-phys", default="i2c-ASCE1205:00", help="phys prefix of internal touchpad")
    ap.add_argument("--state-file", default=state_default, help=f"JSON status file (default {state_default})")
    ap.add_argument("--control-socket", default=control_default, help=f"command socket (default {control_default})")
    ap.add_argument("--dry-run", action="store_true", help="log decisions, never grab")
    ap.add_argument("--simulate-angle", type=int, help="testing only: pretend the hinge always reads this")
    ap.add_argument("--simulate-keyboard-angle", type=int, help="testing only: keyboard-half angle (mode detection)")
    return ap


def run(argv=None):
    ap = build_parser()
    a = ap.parse_args(argv)
    if a.exit >= a.enter:
        ap.error("--exit must be lower than --enter")

    g = Grabber(a.keyboard_phys, a.touchpad_phys, a.dry_run)
    ctl = ControlServer(a.control_socket)
    stop = False

    def on_signal(_signum, _frame):
        nonlocal stop
        stop = True

    signal.signal(signal.SIGTERM, on_signal)
    signal.signal(signal.SIGINT, on_signal)

    poll = a.poll_ms / 1000.0
    posture = False       # physical posture: True = folded (tent/stand/tablet), hysteresis decision
    override = False      # input released by the user; cleared in laptop posture
    unlocked_by = None
    modes = ModeFilter()
    above = below = 0
    hinge = kbd_chan = None
    sensor_ok = None
    last_angle = None
    simulated = a.simulate_angle is not None

    def status():
        return {
            "posture": "tablet" if posture else "laptop",
            "mode": modes.mode,
            "input": g.state(),
            "target": "locked" if posture and not override else "unlocked",
            "override": override,
            "unlocked_by": unlocked_by if override else None,
            "angle": last_angle,
            "sensor": "simulated" if simulated else bool(sensor_ok),
            "dry_run": a.dry_run,
        }

    def release_by(who):
        nonlocal override, unlocked_by
        if not override:
            log(f"input released by {who} (until laptop posture)")
        override, unlocked_by = True, who
        g.release()

    def handle(line):
        nonlocal override
        cmd, _, source = line.partition(" ")
        if cmd == "unlock":
            release_by(source.strip()[:20] or "client")
            return "ok"
        if cmd == "lock":
            if not posture:
                return "ignored: not folded (laptop posture)"
            if override:
                log("lock requested by client")
            override = False
            g.grab()                  # apply now, so the reply reflects reality
            return "ok" if g.state() == "locked" else f"ok: {g.state()}"
        if cmd == "status":
            return json.dumps(status())
        return "error: commands are status, lock, unlock, watch"

    sd_notify("READY=1")
    log(f"started: enter>={a.enter} ({a.enter_samples}x) exit<={a.exit} ({a.exit_samples}x) "
        f"poll={a.poll_ms}ms" + (" DRY-RUN" if a.dry_run else "")
        + (f" SIMULATE={a.simulate_angle}" if simulated else ""))

    last_public = None
    try:
        while not stop:
            sd_notify("WATCHDOG=1")
            if simulated:
                angle = a.simulate_angle
            else:
                if hinge is None:
                    hinge = find_hinge()
                    kbd_chan = find_channel("keyboard")
                    if hinge:
                        log(f"hinge sensor: {hinge}")
                angle = read_angle(hinge) if hinge else None

            if angle is None:
                if sensor_ok is not False:
                    log("hinge sensor unavailable -> laptop mode")
                    sensor_ok = False
                hinge = None            # rediscover (device may come back after resume)
                above = below = 0
                if posture:
                    posture = False
                    log("posture: laptop (sensor error)")
            else:
                sensor_ok = True
                # Unwrap: folding past 360 makes the sensor report small values
                # (seen: 6, 8), same as a closed lid. Treat a small reading as
                # 360+x only if we were just near full fold AND the lid is open.
                if (angle <= a.wrap_max and last_angle is not None
                        and last_angle >= a.wrap_from and lid_is_open()):
                    angle += 360
                last_angle = angle
                above = above + 1 if angle >= a.enter else 0
                below = below + 1 if angle <= a.exit else 0
                if not posture and above >= a.enter_samples:
                    posture = True
                    log(f"posture: folded (hinge {angle})")
                elif posture and below >= a.exit_samples:
                    posture = False
                    log(f"posture: laptop (hinge {angle})")

            if posture:
                if a.simulate_keyboard_angle is not None:
                    kb = a.simulate_keyboard_angle
                else:
                    kb = read_angle(kbd_chan) if kbd_chan else None
                prev = modes.mode
                if prev == "laptop":
                    modes.force(classify_mode(last_angle, kb, a.tablet_from))
                else:
                    modes.update(classify_mode(last_angle, kb, a.tablet_from))
                if modes.mode != prev:
                    log(f"mode: {modes.mode} (hinge {last_angle}, keyboard half {kb})")
            elif modes.mode != "laptop":
                modes.force("laptop")
                log("mode: laptop")

            if not posture and override:
                override, unlocked_by = False, None
                log("unlock override cleared (laptop posture)")

            ctl.poll(handle, status)

            if posture and not override:
                g.grab()
            elif g.active:
                g.release()

            st = status()
            write_state(a.state_file, st)
            public = {k: v for k, v in st.items() if k != "angle"}
            if public != last_public:
                ctl.broadcast(st)          # push every real change immediately
                last_public = public

            reason = g.drain(poll, ctl.fds())
            if reason:
                release_by(reason)
    finally:
        g.release()
        final = dict(protocol.UNKNOWN_STATE, stopped=True)
        final.pop("connected", None)
        ctl.broadcast(final)
        ctl.close()
        write_state(a.state_file, final)
        log("stopped")
    return 0
