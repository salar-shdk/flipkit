#!/usr/bin/env python3
"""Does the hardware still send anything while folded and unlocked?

Prints, once a second, the guard's state and how many events the kernel
delivered from the internal keyboard and touchpad. Never grabs anything and
never records which keys were pressed: it only counts events.

  python3 -I tools/input-diag.py [seconds]      (default 60, needs the 'input' group)

Run it, fold the laptop, unlock from the bubble, then type and move on the
touchpad. If the counts stay at 0 while the guard says "unlocked", the
keyboard is being turned off below Linux (by the laptop's firmware), not by
flipkit.
"""
import json
import os
import select
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from flipkit import guard as m, protocol  # noqa: E402

secs = int(sys.argv[1]) if len(sys.argv) > 1 else 60
targets = m.find_targets("isa0060/serio0", "i2c-ASCE1205:00")
fds = {}
for path, (desc, is_kbd) in targets.items():
    try:
        fds[os.open(path, os.O_RDONLY | os.O_NONBLOCK)] = ("keyboard" if is_kbd else
                                                           desc.split()[2].lower(), path)
    except OSError as e:
        print(f"cannot open {path}: {e}")
labels = sorted({v[0] for v in fds.values()})
state_path, _ = protocol.paths()
print(f"watching {', '.join(f'{l}={p}' for _, (l, p) in fds.items())} for {secs} s")
print("time      posture  input     hinge  " + "  ".join(f"{l:>9}" for l in labels))

end = time.time() + secs
while time.time() < end:
    counts = dict.fromkeys(labels, 0)
    tick = time.time() + 1
    while (left := tick - time.time()) > 0:
        for fd in select.select(list(fds), [], [], left)[0]:
            try:
                data = os.read(fd, m.INPUT_EVENT.size * 64)
            except OSError:
                continue
            for off in range(0, len(data) - m.INPUT_EVENT.size + 1, m.INPUT_EVENT.size):
                if m.INPUT_EVENT.unpack_from(data, off)[2] != 0:     # skip EV_SYN
                    counts[fds[fd][0]] += 1
    try:
        st = json.load(open(state_path))
    except (OSError, ValueError):
        st = {}
    print(f"{time.strftime('%H:%M:%S')}  {st.get('posture', '?'):7}  {st.get('input', '?'):8}  "
          f"{str(st.get('angle')):>5}  " + "  ".join(f"{counts[l]:>9}" for l in labels), flush=True)
print("done")
