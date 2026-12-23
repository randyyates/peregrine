#!/bin/sh
# Sets up this checkout on a Mac: a Python of its own with what the app needs, and the command peregrine.
# No root. Undo: ./install-mac.sh --remove. Your settings, history and keys are never touched.
set -eu
[ "$(uname)" = Darwin ] || { echo "This is for a Mac. On Linux, run: ./install.sh" >&2; exit 1; }
here=$(dirname "$(readlink -f "$0")")
app=$HOME/.local/share/peregrine/app
link=$HOME/.local/bin/peregrine
ours() { [ -L "$link" ] && [ "$(readlink "$link")" = "$here/run-peregrine" ]; }
if [ "${1:-}" = --remove ]; then
  if ours; then rm "$link"; fi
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
echo "Installed. Run: peregrine --help"
