#!/usr/bin/env python3
"""Show what the kernel sees while you press Ctrl+Alt+K+B. Does NOT grab anything.
Only chord keys are named; other keys are just counted."""
import os, select, struct, sys, time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from flipkit import guard as m  # noqa: E402
NAMES = {m.KEY_LEFTCTRL: "LCtrl", m.KEY_RIGHTCTRL: "RCtrl", m.KEY_LEFTALT: "LAlt",
         m.KEY_RIGHTALT: "RAlt", m.KEY_K: "K", m.KEY_B: "B"}
kbd = next(p for p, (_, k) in m.find_targets("isa0060/serio0", "").items() if k)
fd = os.open(kbd, os.O_RDONLY | os.O_NONBLOCK)
ev = struct.Struct("llHHi")
end = time.time() + 15
print(f"watching {kbd} for 15 s - press Ctrl+Alt+K+B a few times", flush=True)
while time.time() < end:
    if not select.select([fd], [], [], 0.5)[0]:
        continue
    data = os.read(fd, ev.size * 64)
    for off in range(0, len(data), ev.size):
        _, _, t, c, v = ev.unpack_from(data, off)
        if t == m.EV_KEY and v == 1 and c in NAMES:
            held = m.held_keys(fd) or set()
            chord = sorted(NAMES[k] for k in held if k in NAMES)
            print(f"pressed {NAMES[c]:5} | chord keys held: {' '.join(chord):24} | other keys held: "
                  f"{len(held - set(NAMES))} | chord OK: {m.chord_satisfied(held)}", flush=True)
print("done")
