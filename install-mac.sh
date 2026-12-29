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
if [ "${1:-}" = --remove ]; then
  if ours; then rm "$link"; fi
  if our_bundle; then rm -rf "$bundle"; fi
  rm -rf "$app"
  echo "Removed the peregrine command and its Python. The project folder is untouched."
  exit
fi
PATH=$PATH:$HOME/.local/bin:$HOME/.cargo/bin
command -v uv >/dev/null || { echo "Missing: the uv command. Install it with: curl -LsSf https://astral.sh/uv/install.sh | sh" >&2; exit 1; }
command -v claude >/dev/null || { echo "Missing: the claude command, signed in" >&2; exit 1; }
if [ -e "$link" ] || [ -L "$link" ]; then
  ours || { echo "$link is something else already: move it away first" >&2; exit 1; }
fi
[ -x "$app/bin/python" ] || uv venv --python 3.13 "$app"
v=13.1
# On an Intel Mac, CoreMedia 13 does not load ("Library not loaded: libswiftCoreMedia.dylib"), and the others go with it.
[ "$("$app/bin/python" -c 'import platform; print(platform.machine())')" != x86_64 ] || v=12.2.1
uv pip install --python "$app/bin/python" PySide6==6.12.1 "pyobjc-framework-Cocoa==$v" "pyobjc-framework-Quartz==$v" \
  "pyobjc-framework-ScreenCaptureKit==$v" "pyobjc-framework-CoreMedia==$v" "pyobjc-framework-ApplicationServices==$v"
mkdir -p "$(dirname "$link")"
ln -sf "$here/run-peregrine" "$link"
# Peregrine.app in ~/Applications, so that it is in Launchpad and Spotlight. It starts this folder's code, whatever it is now.
if [ -e "$bundle" ] && ! our_bundle; then
  echo "$bundle is something else already: left alone" >&2
else
  rm -rf "$bundle"
  mkdir -p "$bundle/Contents/MacOS" "$bundle/Contents/Resources"
  cat > "$bundle/Contents/MacOS/Peregrine" <<END
#!/bin/sh
# Started from Finder, the PATH has none of the user's own commands, such as claude and uv.
PATH=\$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:\$PATH
export PATH
exec "$here/run-peregrine" "\$@"
END
  chmod +x "$bundle/Contents/MacOS/Peregrine"
  cat > "$bundle/Contents/Info.plist" <<END
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>CFBundleName</key><string>Peregrine</string>
  <key>CFBundleDisplayName</key><string>Peregrine</string>
  <key>CFBundleIdentifier</key><string>io.github.randyyates.peregrine</string>
  <key>CFBundleExecutable</key><string>Peregrine</string>
  <key>CFBundleIconFile</key><string>Peregrine</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>$(cat "$here/VERSION")</string>
  <key>LSMinimumSystemVersion</key><string>12.0</string>
  <key>NSMicrophoneUsageDescription</key><string>Peregrine listens for what you ask it.</string>
  <key>NSHighResolutionCapable</key><true/>
</dict></plist>
END
  icons=$(mktemp -d)/Peregrine.iconset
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
  then iconutil -c icns "$icons" -o "$bundle/Contents/Resources/Peregrine.icns"
  fi
  rm -rf "$(dirname "$icons")"
  touch "$bundle"
fi
echo "Installed. Open Peregrine from Launchpad or Spotlight, or run: peregrine --help"
