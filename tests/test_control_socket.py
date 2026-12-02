"""Integration test: runs flipkit guard in --dry-run (never grabs anything)
with a simulated hinge angle and drives it through the control socket."""
import json
import os
import signal
import socket
import subprocess
import sys
import tempfile
import time
import unittest

FLIPKIT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "bin", "flipkit")


def send(path, cmd):
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
        s.settimeout(2)
        s.connect(path)
        s.sendall(cmd.encode())
        return s.recv(512).decode().strip()


def wait_for(pred, timeout=3.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        try:
            if pred():
                return True
        except (OSError, ValueError):
            pass
        time.sleep(0.05)
    return False


class ControlSocket(unittest.TestCase):
    def run_guard(self, angle, kb=None, poll_ms=50):
        d = tempfile.mkdtemp()
        env = dict(os.environ, RUNTIME_DIRECTORY=d)
        extra = ["--simulate-keyboard-angle", str(kb)] if kb is not None else []
        p = subprocess.Popen([sys.executable, "-I", FLIPKIT, "guard", "--dry-run",
                              "--simulate-angle", str(angle), "--poll-ms", str(poll_ms), *extra],
                             env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        self.run_dir, self.guard_pid = d, p.pid
        self.addCleanup(lambda: (p.terminate(), p.wait(5)))
        state = os.path.join(d, "state")
        ctl = os.path.join(d, "control")
        self.assertTrue(wait_for(lambda: os.path.exists(ctl) and os.path.exists(state)))
        return state, ctl

    def read(self, state):
        with open(state) as f:
            return json.load(f)

    def test_tablet_lock_unlock(self):
        state, ctl = self.run_guard(360)
        self.assertTrue(wait_for(lambda: self.read(state)["input"] == "locked"))
        self.assertEqual(self.read(state)["posture"], "tablet")
        self.assertEqual(send(ctl, "unlock"), "ok")
        self.assertTrue(wait_for(lambda: self.read(state)["input"] == "unlocked"))
        self.assertEqual(self.read(state)["posture"], "tablet")      # bubble must stay visible
        self.assertEqual(send(ctl, "lock"), "ok")
        self.assertTrue(wait_for(lambda: self.read(state)["input"] == "locked"))
        self.assertEqual(json.loads(send(ctl, "status"))["posture"], "tablet")
        self.assertTrue(send(ctl, "rm -rf /").startswith("error"))

    def test_laptop_lock_ignored(self):
        state, ctl = self.run_guard(100)
        self.assertTrue(wait_for(lambda: self.read(state)["posture"] == "laptop"))
        self.assertTrue(send(ctl, "lock").startswith("ignored"))
        time.sleep(0.3)
        self.assertEqual(self.read(state)["input"], "unlocked")

    def test_stop_writes_unlocked(self):
        state, ctl = self.run_guard(360)
        self.assertTrue(wait_for(lambda: self.read(state)["input"] == "locked"))
        self.doCleanups()  # stop the guard now
        st = self.read(state)
        self.assertEqual((st["input"], st.get("stopped")), ("unlocked", True))
        self.assertFalse(os.path.exists(ctl))


class Accuracy(unittest.TestCase):
    """What the guard reports must be what is in effect, right when it replies."""
    run_guard = ControlSocket.run_guard

    def test_commands_apply_before_reply(self):
        # Slow poll: a command must wake the loop and take effect before the reply.
        state, ctl = self.run_guard(360, poll_ms=3000)
        self.assertTrue(wait_for(lambda: json.loads(send(ctl, "status"))["input"] == "locked", 5))
        for cmd, want in (("unlock gui", "unlocked"), ("lock gui", "locked"),
                          ("unlock gui", "unlocked"), ("lock gui", "locked")):
            t0 = time.monotonic()
            self.assertEqual(send(ctl, cmd), "ok")
            st = json.loads(send(ctl, "status"))
            self.assertLess(time.monotonic() - t0, 1.0)
            self.assertEqual((st["input"], st["target"]), (want, want), cmd)

    def test_state_file_freshness(self):
        sys.path.insert(0, os.path.join(os.path.dirname(FLIPKIT), ".."))
        from flipkit import protocol
        state, ctl = self.run_guard(360)
        c = protocol.Client(self.run_dir)
        self.assertTrue(wait_for(lambda: (c.read_state_file() or {}).get("input") == "locked"))
        os.kill(self.guard_pid, signal.SIGSTOP)  # a hung guard: file goes stale
        time.sleep(0.1)
        old = time.time() - 10
        os.utime(state, (old, old))
        self.assertIsNone(c.read_state_file())
        os.kill(self.guard_pid, signal.SIGCONT)
        self.doCleanups()                      # final "stopped" state is always valid
        self.assertEqual(c.read_state_file()["stopped"], True)


class GrabberState(unittest.TestCase):
    def test_partial_and_full(self):
        sys.path.insert(0, os.path.join(os.path.dirname(FLIPKIT), ".."))
        from flipkit.guard import Grabber
        g = Grabber("x", "y", dry_run=True)
        self.assertEqual(g.state(), "unlocked")
        g.expected = {"/dev/input/event3", "/dev/input/event8"}
        g.dry_logged = {"/dev/input/event8"}          # keyboard still waiting
        self.assertEqual(g.state(), "partial")
        g.dry_logged.add("/dev/input/event3")
        self.assertEqual(g.state(), "locked")
        g.release()
        self.assertEqual(g.state(), "unlocked")


class Watch(unittest.TestCase):
    run_guard = ControlSocket.run_guard

    def test_push_on_change(self):
        state, ctl = self.run_guard(287, kb=192)
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.settimeout(3)
            s.connect(ctl)
            s.sendall(b"watch\n")
            f = s.makefile("r")
            first = json.loads(f.readline())
            # wait until folded + mode settled
            st = first
            while st["input"] != "locked":
                st = json.loads(f.readline())
            self.assertEqual((st["posture"], st["mode"]), ("tablet", "stand"))
            t0 = time.monotonic()
            self.assertEqual(send(ctl, "unlock gui"), "ok")
            st = json.loads(f.readline())          # pushed, no polling
            self.assertLess(time.monotonic() - t0, 1.0)
            self.assertEqual((st["input"], st["unlocked_by"], st["mode"]), ("unlocked", "gui", "stand"))

    def test_cli_status(self):
        state, ctl = self.run_guard(360, kb=193)
        self.assertTrue(wait_for(lambda: json.load(open(state))["mode"] == "tablet"))
        env = dict(os.environ, FLIPKIT_RUN_DIR=self.run_dir)
        out = subprocess.run([sys.executable, "-I", FLIPKIT, "status", "--json"], env=env,
                             capture_output=True, text=True, timeout=5).stdout
        st = json.loads(out)
        self.assertEqual((st["mode"], st["connected"]), ("tablet", True))


if __name__ == "__main__":
    unittest.main(verbosity=1)
