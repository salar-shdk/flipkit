"""Shared contract between the guard (system service) and its clients (bubble, CLI).

Transport: a Unix stream socket, /run/flipkit/control (mode 0660, group "input").
Each connection sends one command line:

  status            -> one JSON state line, then the server closes
  lock | unlock [source]
                    -> "ok" | "ok: partial" | "ignored: ..." | "error: ..."
                       source (e.g. "gui", "cli") is reported back as unlocked_by
  watch             -> the connection stays open; the server sends one JSON
                       state line now and another on every change

State (also written to /run/flipkit/state, world-readable):

  {
    "posture": "laptop" | "tablet",   # tablet = any folded mode (input may be blocked)
    "mode":    "laptop" | "tent" | "stand" | "tablet",
    "input":   "locked" | "partial" | "unlocked",
                                      # what is really grabbed right now: locked =
                                      # every internal keyboard/touchpad node
    "target":  "locked" | "unlocked", # what the guard is trying to achieve
    "override": bool,                 # user released input (GUI, chord, word)
    "unlocked_by": str | null,        # "gui", "cli", "Ctrl+Alt+K+B", "unlock+Enter"
    "angle":   int | null,            # hinge angle in degrees (360+x when wrapped)
    "sensor":  bool | "simulated",
    "dry_run": bool,
  }
"""

import json
import os
import socket
import time

RUN_DIR = os.environ.get("FLIPKIT_RUN_DIR", "/run/flipkit")
STATE_NAME = "state"
CONTROL_NAME = "control"

MODES = ("laptop", "tent", "stand", "tablet")
MODE_TITLES = {"laptop": "Laptop", "tent": "Tent", "stand": "Stand", "tablet": "Tablet"}

# What a client should assume when the guard is unreachable: never "locked".
UNKNOWN_STATE = {"posture": "laptop", "mode": "laptop", "input": "unlocked", "target": "unlocked",
                 "override": False, "unlocked_by": None, "angle": None,
                 "sensor": False, "dry_run": False, "connected": False}


def paths(run_dir=None):
    d = run_dir or RUN_DIR
    return os.path.join(d, STATE_NAME), os.path.join(d, CONTROL_NAME)


def encode(state):
    return (json.dumps(state, separators=(",", ":")) + "\n").encode()


class Client:
    """Synchronous client for one-shot commands (CLI, GUI button presses)."""

    def __init__(self, run_dir=None):
        self.state_path, self.sock_path = paths(run_dir)

    def _request(self, cmd, timeout=1.5):
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.settimeout(timeout)
            s.connect(self.sock_path)
            s.sendall(cmd.encode() + b"\n")
            buf = b""
            while not buf.endswith(b"\n"):
                chunk = s.recv(4096)
                if not chunk:
                    break
                buf += chunk
        return buf.decode(errors="replace").strip()

    def command(self, cmd, source=None):
        """Returns (ok, reply). Never raises."""
        try:
            reply = self._request(f"{cmd} {source}" if source else cmd)
        except OSError as e:
            return False, f"guard not reachable ({e.strerror or e})"
        return reply == "ok" or reply.startswith("ok:"), reply

    def read_state_file(self, max_age=2.0):
        """The state file the guard rewrites on every poll (~200 ms), or None if
        missing or stale (guard hung / stopped without writing a final state)."""
        try:
            with open(self.state_path) as f:
                st = json.load(f)
                age = time.time() - os.fstat(f.fileno()).st_mtime
            if age > max_age and not st.get("stopped"):
                return None
            return st
        except (OSError, ValueError):
            return None

    def status(self):
        """Live state from the socket, else the state file, else UNKNOWN_STATE."""
        try:
            st = json.loads(self._request("status"))
            st["connected"] = True
            return st
        except (OSError, ValueError):
            pass
        try:
            with open(self.state_path) as f:
                st = json.load(f)
            st["connected"] = False
            return st
        except (OSError, ValueError):
            return dict(UNKNOWN_STATE)
