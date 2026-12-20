#!/bin/sh
# Adds Peregrine to this user's app menu and PATH. No root. Undo: ./install.sh --remove
set -eu
here=$(dirname "$(readlink -f "$0")")
data=${XDG_DATA_HOME:-$HOME/.local/share}
bin=$HOME/.local/bin
sizes="16 22 32 48 64 128 256 512"
if [ "${1:-}" = --remove ]; then
  rm -f "$bin/peregrine" "$data/applications/peregrine.desktop" "$data/icons/hicolor/scalable/apps/peregrine.svg"
  for s in $sizes; do rm -f "$data/icons/hicolor/${s}x$s/apps/peregrine.png"; done
  echo "Removed the menu entry, icons and command. The project folder is untouched."
else
  /usr/bin/python3 -c 'import gi; gi.require_version("Gst", "1.0"); from gi.repository import Gst; from PySide6 import QtWidgets
Gst.init(None); assert Gst.ElementFactory.find("pipewiresrc")' ||
    { echo "Missing system packages: PyGObject, PySide6 and GStreamer with its PipeWire plugin" >&2; exit 1; }
  command -v claude >/dev/null || { echo "Missing: the claude command, signed in" >&2; exit 1; }
  [ -x "$here/.venv/bin/python" ] || { echo "Missing .venv: see Setup in README.md" >&2; exit 1; }
  mkdir -p "$bin" "$data/applications" "$data/icons/hicolor/scalable/apps"
  ln -sf "$here/run-peregrine" "$bin/peregrine"
  cp "$here/assets/peregrine.svg" "$data/icons/hicolor/scalable/apps/"
  for s in $sizes; do
    mkdir -p "$data/icons/hicolor/${s}x$s/apps"
    cp "$here/assets/icons/$s.png" "$data/icons/hicolor/${s}x$s/apps/peregrine.png"
  done
  cat > "$data/applications/peregrine.desktop" <<END
[Desktop Entry]
Type=Application
Name=Peregrine
GenericName=Voice assistant
Comment=Talk, and it uses your computer
Exec="$here/run-peregrine"
Icon=peregrine
Categories=Utility;
Keywords=voice;assistant;claude;
StartupWMClass=peregrine
Actions=Listen;Quit;

[Desktop Action Listen]
Name=Start or stop listening
Exec="$here/run-peregrine" --listen

[Desktop Action Quit]
Name=Quit
Exec="$here/run-peregrine" --quit
END
  echo "Installed. Open Peregrine from the app menu, or run: peregrine --help"
fi
command -v kbuildsycoca6 >/dev/null && kbuildsycoca6 >/dev/null 2>&1 || true
