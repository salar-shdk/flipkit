#!/bin/bash
# flipkit installer. Usage: sudo ./install.sh [install|uninstall]
# Installs files only; it does NOT enable the service or touch your autostart
# (see README).
set -euo pipefail
cd "$(dirname "$0")"

PREFIX=/usr/local
LIB=$PREFIX/lib/flipkit
UNIT=/etc/systemd/system/flipkit-guard.service
DOC=$PREFIX/share/doc/flipkit

# Files from earlier layouts (tablet-mode-guard / flipkit-bubble era).
LEGACY_UNIT=/etc/systemd/system/tablet-mode-guard.service
LEGACY_BINS=("$PREFIX/bin/tablet-mode-guard" "$PREFIX/bin/flipkit-bubble")

[ "$(id -u)" -eq 0 ] || { echo "run with sudo" >&2; exit 1; }

remove_legacy() {
    if [ -e "$LEGACY_UNIT" ]; then
        systemctl disable --now tablet-mode-guard.service 2>/dev/null || true
        rm -f "$LEGACY_UNIT"
    fi
    rm -f "${LEGACY_BINS[@]}"
}

case "${1:-install}" in
install)
    for t in tests/test_*.py; do
        python3 -I -B "$t" >/dev/null 2>&1 || { echo "tests failed ($t); not installing" >&2; exit 1; }
    done
    remove_legacy
    rm -rf "$LIB"
    install -d "$LIB/flipkit"
    install -m644 flipkit/*.py "$LIB/flipkit/"
    python3 -I -m compileall -q "$LIB/flipkit"     # the sandboxed service can't write .pyc
    install -Dm755 bin/flipkit "$PREFIX/bin/flipkit"
    install -Dm644 systemd/flipkit-guard.service "$UNIT"
    install -Dm644 README.md "$DOC/README.md"
    systemctl daemon-reload
    if systemctl is-active --quiet flipkit-guard; then
        systemctl restart flipkit-guard
        echo "flipkit-guard restarted with the new version."
    fi
    cat <<'MSG'
installed.
  enable the guard:   sudo systemctl enable --now flipkit-guard
  start the bubble:   add to ~/.config/openbox/autostart:   sleep 1; flipkit bubble &
  restart the bubble: flipkit bubble --replace &      (after an upgrade)
  check:              flipkit status
  emergency off:      flipkit unlock     or     sudo systemctl disable --now flipkit-guard
MSG
    ;;
uninstall)
    systemctl disable --now flipkit-guard.service 2>/dev/null || true
    remove_legacy
    rm -rf "$LIB" "$DOC"
    rm -f "$PREFIX/bin/flipkit" "$UNIT"
    systemctl daemon-reload
    echo "uninstalled. Remove the 'flipkit bubble' line from your autostart if you added it."
    ;;
*)
    echo "usage: sudo $0 [install|uninstall]" >&2; exit 2 ;;
esac
