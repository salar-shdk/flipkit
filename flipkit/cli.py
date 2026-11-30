"""flipkit command line: one entry point for the whole application.

  flipkit guard  [options]   system service: blocks keyboard/touchpad when folded
  flipkit bubble [options]   session GUI: floating touch menu, on-screen keyboard, auto-rotation
  flipkit status [--json]    current mode / input state
  flipkit lock | unlock      lock or release the internal keyboard + touchpad
  flipkit watch              print every state change (debugging)
"""

import json
import socket
import sys

from . import __version__, protocol


def _status(argv):
    st = protocol.Client().status()
    if "--json" in argv:
        print(json.dumps(st))
        return 0
    src = "live" if st.get("connected") else "guard not running"
    print(f"mode:   {st.get('mode')}  (posture {st.get('posture')}, hinge {st.get('angle')})")
    by = f" by {st['unlocked_by']}" if st.get("unlocked_by") else ""
    print(f"input:  {st.get('input')}{by}")
    print(f"source: {src}" + ("  [dry-run]" if st.get("dry_run") else ""))
    return 0


def _command(cmd):
    ok, reply = protocol.Client().command(cmd, source="cli")
    print(reply)
    return 0 if ok else 1


def _watch(_argv):
    _, path = protocol.paths()
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.connect(path)
            s.sendall(b"watch\n")
            f = s.makefile("r")
            for line in f:
                print(line.rstrip(), flush=True)
    except OSError as e:
        print(f"guard not reachable: {e}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        pass
    return 0


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or argv[0] in ("-h", "--help", "help"):
        print(__doc__.strip())
        return 0
    if argv[0] in ("-V", "--version"):
        print(f"flipkit {__version__}")
        return 0
    cmd, rest = argv[0], argv[1:]
    if cmd == "guard":
        from . import guard
        return guard.run(rest)
    if cmd == "bubble":
        from . import bubble          # imports GTK; only needed in the session
        return bubble.run(rest)
    if cmd == "status":
        return _status(rest)
    if cmd in ("lock", "unlock"):
        return _command(cmd)
    if cmd == "watch":
        return _watch(rest)
    print(f"flipkit: unknown command '{cmd}'\n\n{__doc__.strip()}", file=sys.stderr)
    return 2
