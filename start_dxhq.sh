#!/usr/bin/env bash
# DX-HQ one-click launcher (Linux / macOS terminal).  ./start_dxhq.sh   or   ./start_dxhq.sh --demo
cd "$(dirname "$0")" || exit 1
PY=""
for c in python3.13 python3.12 python3.11 python3.10 python3 python; do
  if command -v "$c" >/dev/null 2>&1 && "$c" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' 2>/dev/null; then
    PY="$c"; break
  fi
done
if [ -z "$PY" ]; then
  echo "Python 3.10+ not found. Install it, e.g.:"
  echo "  Debian/Ubuntu:  sudo apt install python3 python3-venv"
  echo "  Fedora:         sudo dnf install python3"
  echo "  macOS:          https://www.python.org/downloads/macos/  or  brew install python@3.12"
  exit 1
fi
if [ "$(uname)" = "Linux" ]; then
  # the venv module is a separate package on Debian/Ubuntu
  "$PY" -c 'import venv, ensurepip' 2>/dev/null || echo "Note: install the venv module first:  sudo apt install python3-venv"
  # PortAudio is needed by sounddevice for audio capture
  ldconfig -p 2>/dev/null | grep -q libportaudio || echo "Note: install PortAudio for audio capture:  sudo apt install libportaudio2"
fi
exec "$PY" launcher.py "$@"
