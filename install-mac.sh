#!/bin/sh
# Sets up this checkout on a Mac: a Python of its own with what the app needs, and the command peregrine.
# No root. Undo: ./install-mac.sh --remove. Your settings, history and keys are never touched.
set -eu
[ "$(uname)" = Darwin ] || { echo "This is for a Mac. On Linux, run: ./install.sh" >&2; exit 1; }
here=$(dirname "$(readlink -f "$0")")
app=$HOME/.local/share/peregrine/app
link=$HOME/.local/bin/peregrine
bundle=$HOME/Applications/Peregrine.app
ours() { [ -L "$link" ] && [ "$(readlink "$link")" = "$here/run-peregrine" ]; }
our_bundle() { grep -qs io.github.randyyates.peregrine "$bundle/Contents/Info.plist"; }
forget() { for what in ScreenCapture Accessibility Microphone; do tccutil reset "$what" io.github.randyyates.peregrine >/dev/null 2>&1 || true; done; }
if [ "${1:-}" = --remove ]; then
  if ours; then rm "$link"; fi
  if our_bundle; then forget; rm -rf "$bundle"; fi
  rm -rf "$app"
  echo "Removed the peregrine command and its Python. The project folder is untouched."
  exit
fi
PATH=$PATH:$HOME/.local/bin:$HOME/.cargo/bin
command -v uv >/dev/null || { echo "Missing: the uv command. Install it with: curl -LsSf https://astral.sh/uv/install.sh | sh" >&2; exit 1; }
command -v claude >/dev/null || { echo "Missing: the claude command, signed in" >&2; exit 1; }
xcode-select -p >/dev/null 2>&1 || { echo "Missing: Apple's command line tools. Install them with: xcode-select --install" >&2; exit 1; }
if [ -e "$link" ] || [ -L "$link" ]; then
  ours || { echo "$link is something else already: move it away first" >&2; exit 1; }
fi
[ -x "$app/bin/python" ] || uv venv --python 3.13 "$app"
v=13.1
# On an Intel Mac, CoreMedia 13 does not load ("Library not loaded: libswiftCoreMedia.dylib"), and the others go with it.
[ "$("$app/bin/python" -c 'import platform; print(platform.machine())')" != x86_64 ] || v=12.2.1
uv pip install --python "$app/bin/python" PySide6==6.12.1 "pyobjc-framework-Cocoa==$v" "pyobjc-framework-Quartz==$v" \
  "pyobjc-framework-ScreenCaptureKit==$v" "pyobjc-framework-CoreMedia==$v" "pyobjc-framework-ApplicationServices==$v" \
  websockets==17.4 cryptography==51.0.1 segno==1.6.6          # for the iPhone app: see peregrine/phone.py
mkdir -p "$(dirname "$link")"
ln -sf "$here/run-peregrine" "$link"
# Peregrine.app in ~/Applications, so that it is in Launchpad and Spotlight, and has permissions of its own. It runs this
# folder's code, whatever it is now. macOS takes a changed app for another one and asks for its permissions again: so it is made
# anew only if what goes into it has changed.
parts=$here/packaging/mac
arch=$("$app/bin/python" -c 'import platform; print(platform.machine())')
stamp=$( { echo "$here $arch"; cat "$parts/launcher.c" "$parts/Info.plist" "$here/assets/peregrine.svg"; } | shasum -a 256 | cut -d' ' -f1)
if [ -e "$bundle" ] && ! our_bundle; then
  echo "$bundle is something else already: left alone" >&2
elif [ "$(cat "$bundle/Contents/Resources/stamp" 2>/dev/null)" != "$stamp" ] || ! codesign --verify --strict "$bundle" 2>/dev/null; then
  work=$(mktemp -d)
  trap 'rm -rf "$work"' EXIT
  new=$work/Peregrine.app
  mkdir -p "$new/Contents/MacOS" "$new/Contents/Resources"
  cp "$parts/Info.plist" "$new/Contents/Info.plist"
  echo "$here" > "$new/Contents/Resources/checkout"
  echo "$stamp" > "$new/Contents/Resources/stamp"
  headers=$("$app/bin/python" -c 'import sysconfig; print(sysconfig.get_config_var("INCLUDEPY"))')
  clang -O2 -Wall -arch "$arch" -mmacosx-version-min=14.0 -I"$headers" "$parts/launcher.c" -o "$new/Contents/MacOS/Peregrine"
  icons=$work/Peregrine.iconset
  mkdir -p "$icons"
  if "$app/bin/python" - "$here/assets/peregrine.svg" "$icons" <<'END'
import sys
from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication, QImage, QPainter
from PySide6.QtSvg import QSvgRenderer
QGuiApplication(["icon", "-platform", "offscreen"])
svg = QSvgRenderer(sys.argv[1])
for size in (16, 32, 128, 256, 512):
    for scale, suffix in ((1, ""), (2, "@2x")):
        px = size * scale
        image = QImage(px, px, QImage.Format.Format_ARGB32)
        image.fill(Qt.GlobalColor.transparent)
        margin = px // 10                      # the margin macOS's own icons keep
        painter = QPainter(image)
        svg.render(painter, image.rect().adjusted(margin, margin, -margin, -margin).toRectF())
        painter.end()
        image.save(f"{sys.argv[2]}/icon_{size}x{size}{suffix}.png")
END
  then iconutil -c icns "$icons" -o "$new/Contents/Resources/Peregrine.icns"
  fi
  codesign --force --sign - "$new"
  # What was allowed to the app before no longer counts, but would still be shown as switched on.
  if [ -e "$bundle" ]; then forget; fi
  rm -rf "$bundle"
  mkdir -p "$(dirname "$bundle")"
  mv "$new" "$bundle"
  touch "$bundle"
  echo "Peregrine.app is new: when you open it, macOS asks for Screen Recording, Accessibility and the Microphone. Switch on Peregrine in each."
fi
echo "Installed. Open Peregrine from Launchpad or Spotlight, or run: peregrine --help"
