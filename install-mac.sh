#!/bin/sh
# Sets up this checkout on a Mac: a Python of its own with what the app needs, the command peregrine, and an app to start it
# from the Dock (only that: ./install-mac.sh --app).
# No root. Undo: ./install-mac.sh --remove. Your settings, history and keys are never touched.
set -eu
[ "$(uname)" = Darwin ] || { echo "This is for a Mac. On Linux, run: ./install.sh" >&2; exit 1; }
here=$(dirname "$(readlink -f "$0")")
app=$HOME/.local/share/peregrine/app
link=$HOME/.local/bin/peregrine
ours() { [ -L "$link" ] && [ "$(readlink "$link")" = "$here/run-peregrine" ]; }

# The app stays open while Peregrine runs, because macOS gives the permissions to the app that started it, and forgets which
# one that was when it closes. It is made again only if it would differ: a new one has to be allowed everything again.
bundle=$HOME/Applications/Peregrine.app
id=io.github.randyyates.peregrine
ours_too() { [ "$(plutil -extract CFBundleIdentifier raw "$bundle/Contents/Info.plist" 2>/dev/null)" = "$id" ]; }
script() {
  printf 'property command : "%s"\n' "$(printf %s "$here/run-peregrine" | sed 's/[\\"]/\\&/g')"
  cat <<'END'
on run
	do shell script quoted form of command
end run
on reopen
	do shell script quoted form of command
end reopen
on idle
	try
		do shell script "pgrep -f 'from peregrine.app import main'"
	on error
		quit
	end try
	return 5
end idle
on quit
	try
		do shell script quoted form of command & " --quit"
	end try
	continue quit
end quit
END
}
make_app() {
  if [ -e "$bundle" ]; then
    ours_too || { echo "$bundle is something else already: move it away first" >&2; exit 1; }
    if script | cmp -s - "$bundle/Contents/Resources/made-from"; then return; fi
  fi
  work=$(mktemp -d)
  new=$work/Peregrine.app
  script > "$work/made-from"
  osacompile -s -o "$new" "$work/made-from" 2>"$work/log" || { cat "$work/log" >&2; exit 1; }
  mkdir "$work/icon.iconset"
  for size in 16 32 128 256 512; do cp "$here/assets/icons/$size.png" "$work/icon.iconset/icon_${size}x$size.png"; done
  iconutil -c icns -o "$new/Contents/Resources/applet.icns" "$work/icon.iconset"
  cp "$work/made-from" "$new/Contents/Resources/"
  info=$new/Contents/Info.plist
  plutil -remove CFBundleIconName "$info" 2>/dev/null >&2 || true      # AppleScript's own icon
  plutil -replace CFBundleIdentifier -string "$id" "$info"
  plutil -replace CFBundleName -string Peregrine "$info"
  plutil -replace NSMicrophoneUsageDescription -string "Peregrine listens to what you ask. Speech is recognised on this Mac." "$info"
  codesign --force -s - "$new" 2>"$work/log" || { cat "$work/log" >&2; exit 1; }
  mkdir -p "$(dirname "$bundle")"
  rm -rf "$bundle"
  mv "$new" "$bundle"
  rm -rf "$work"
  echo "Made $bundle. Drag it to the Dock to keep it there."
}
case "${1:-}" in
--app)
  make_app
  exit;;
--remove)
  if ours; then rm "$link"; fi
  if ours_too; then rm -rf "$bundle"; fi
  rm -rf "$app"
  echo "Removed the peregrine command, its app and its Python. The project folder is untouched."
  exit;;
esac
PATH=$PATH:$HOME/.local/bin:$HOME/.cargo/bin
command -v uv >/dev/null || { echo "Missing: the uv command. Install it with: curl -LsSf https://astral.sh/uv/install.sh | sh" >&2; exit 1; }
command -v claude >/dev/null || { echo "Missing: the claude command, signed in" >&2; exit 1; }
if [ -e "$link" ] || [ -L "$link" ]; then
  ours || { echo "$link is something else already: move it away first" >&2; exit 1; }
fi
[ -x "$app/bin/python" ] || uv venv --python 3.13 "$app"
v=13.1
uv pip install --python "$app/bin/python" PySide6==6.12.1 "pyobjc-framework-Cocoa==$v" "pyobjc-framework-Quartz==$v" \
  "pyobjc-framework-ScreenCaptureKit==$v" "pyobjc-framework-CoreMedia==$v" "pyobjc-framework-ApplicationServices==$v"
mkdir -p "$(dirname "$link")"
ln -sf "$here/run-peregrine" "$link"
make_app
echo "Installed. Open Peregrine from your Applications folder, or run: peregrine --help"
