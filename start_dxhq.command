#!/usr/bin/env bash
# DX-HQ one-click launcher for macOS (double-click in Finder).
# First time: if macOS says it "cannot be opened", right-click (Control-click) the file -> Open -> Open,
# or System Settings -> Privacy & Security -> "Open Anyway". See docs/INSTALL.md.
cd "$(dirname "$0")" || exit 1
PY=""
# python.org / Homebrew Pythons first; the system /usr/bin/python3 is 3.9 on many Macs (too old)
for c in python3.13 python3.12 python3.11 python3.10 python3 \
         /Library/Frameworks/Python.framework/Versions/Current/bin/python3 \
         /opt/homebrew/bin/python3 /usr/local/bin/python3; do
  if command -v "$c" >/dev/null 2>&1 && "$c" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' 2>/dev/null; then
    PY="$c"; break
  fi
done
if [ -z "$PY" ]; then
  echo ""
  echo " DX-HQ needs Python 3.10 or newer."
  echo " The Python that comes with macOS is too old (or missing)."
  echo ""
  echo "  - Easiest: install the macOS package from https://www.python.org/downloads/macos/"
  echo "  - Or with Homebrew:  brew install python@3.12"
  echo ""
  echo " Then double-click start_dxhq.command again."
  open "https://www.python.org/downloads/macos/" 2>/dev/null
  read -r -p "Press Enter to close..."
  exit 1
fi
"$PY" launcher.py "$@"
status=$?
if [ $status -ne 0 ]; then read -r -p "Press Enter to close..."; fi
exit $status
