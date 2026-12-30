#!/bin/sh
# Puts this checkout in the app menu as "Peregrine (development)", with the command peregrine-dev, beside the
# packaged Peregrine. No root. Undo: ./install.sh --remove. Only one of the two can run at a time.
set -eu
here=$(dirname "$(readlink -f "$0")")
data=${XDG_DATA_HOME:-$HOME/.local/share}
bin=$HOME/.local/bin
# Earlier versions of this script used the packaged names: take them away, or they would hide the package.
rm -f "$bin/peregrine" "$data/applications/peregrine.desktop" "$data/icons/hicolor/scalable/apps/peregrine.svg"
for s in 16 22 32 48 64 128 256 512; do rm -f "$data/icons/hicolor/${s}x$s/apps/peregrine.png"; done
if [ "${1:-}" = --remove ]; then
  rm -f "$bin/peregrine-dev" "$data/applications/peregrine-dev.desktop"
  echo "Removed the development menu entry and command. The project folder is untouched."
else
  /usr/bin/python3 -c 'import gi; gi.require_version("Gst", "1.0"); from gi.repository import Gst; from PySide6 import QtWidgets
Gst.init(None); assert Gst.ElementFactory.find("pipewiresrc")' ||
    { echo "Missing system packages: PyGObject, PySide6 and GStreamer with its PipeWire plugin" >&2; exit 1; }
  command -v claude >/dev/null || { echo "Missing: the claude command, signed in" >&2; exit 1; }
  /usr/bin/python3 -c 'import cryptography, segno, websockets.sync.client' 2>/dev/null ||
    echo "For the iPhone app, install python3-websockets (13 or later), python3-cryptography and python3-segno as well"
  command -v ffmpeg >/dev/null || echo "For Peregrine's own voice in the iPhone app, install ffmpeg as well"
  mkdir -p "$bin" "$data/applications"
  ln -sf "$here/run-peregrine" "$bin/peregrine-dev"
  cat > "$data/applications/peregrine-dev.desktop" <<END
[Desktop Entry]
Type=Application
Name=Peregrine (development)
GenericName=Voice assistant
Comment=Peregrine from $here
Exec="$here/run-peregrine"
Icon=$here/assets/peregrine.svg
Categories=Development;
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
  echo "Installed. Open \"Peregrine (development)\" from the app menu, or run: peregrine-dev --help"
fi
command -v kbuildsycoca6 >/dev/null && kbuildsycoca6 >/dev/null 2>&1 || true
