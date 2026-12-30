#!/bin/sh
# Builds dist/peregrine_VERSION_all.deb from this checkout: the program in /usr/lib/peregrine, the peregrine command,
# the menu entry and the icons. The speech libraries and the voice are set up per user on first start.
set -eu
here=$(dirname "$(dirname "$(readlink -f "$0")")")
version=$(cat "$here/VERSION")
out="$here/dist"
root=$(mktemp -d "${TMPDIR:-/var/tmp}/peregrine-deb.XXXXXX")
trap 'rm -rf "$root"' EXIT
lib=$root/usr/lib/peregrine

mkdir -p "$lib/peregrine" "$lib/assets" "$root/usr/bin" "$root/usr/share/applications" "$root/usr/share/doc/peregrine" \
  "$root/usr/share/icons/hicolor/scalable/apps" "$root/DEBIAN"
cp "$here"/peregrine/*.py "$lib/peregrine/"
(cd "$here/peregrine" && find backends -name '*.py') | while read -r f; do      # every system's backend: they are small
  mkdir -p "$lib/peregrine/$(dirname "$f")"
  cp "$here/peregrine/$f" "$lib/peregrine/$f"
done
cp "$here/run-peregrine" "$here/VERSION" "$lib/"
cp -r "$here/assets/." "$lib/assets/"
ln -s ../lib/peregrine/run-peregrine "$root/usr/bin/peregrine"
cp "$here/assets/peregrine.svg" "$root/usr/share/icons/hicolor/scalable/apps/"
for png in "$here"/assets/icons/*.png; do
  s=$(basename "$png" .png)
  mkdir -p "$root/usr/share/icons/hicolor/${s}x$s/apps"
  cp "$png" "$root/usr/share/icons/hicolor/${s}x$s/apps/peregrine.png"
done
cp "$here/LICENSE" "$root/usr/share/doc/peregrine/copyright"
gzip -9n -c "$here/README.md" > "$root/usr/share/doc/peregrine/README.md.gz"

cat > "$root/usr/share/applications/peregrine.desktop" <<END
[Desktop Entry]
Type=Application
Name=Peregrine
GenericName=Voice assistant
Comment=Talk, and it uses your computer
Exec=/usr/bin/peregrine
Icon=peregrine
Categories=Utility;
Keywords=voice;assistant;claude;
StartupWMClass=peregrine
Actions=Listen;Quit;

[Desktop Action Listen]
Name=Start or stop listening
Exec=/usr/bin/peregrine --listen

[Desktop Action Quit]
Name=Quit
Exec=/usr/bin/peregrine --quit
END

cat > "$root/DEBIAN/control" <<END
Package: peregrine
Version: $version
Architecture: all
Maintainer: Peregrine contributors <https://github.com/randyyates/peregrine>
Section: utils
Priority: optional
Depends: python3 (>= 3.12), python3-gi, python3-websockets (>= 13), python3-cryptography, python3-segno, python3-pyside6.qtwidgets, gir1.2-gstreamer-1.0, gir1.2-gst-plugins-base-1.0,
 gir1.2-secret-1, gstreamer1.0-pipewire, gstreamer1.0-plugins-base, gstreamer1.0-plugins-good, pulseaudio-utils,
 xdg-desktop-portal-kde
Recommends: ffmpeg, pipewire-bin, libpipewire-0.3-modules, libspa-0.2-modules, kwin-wayland, plasma-workspace, dbus-daemon, dbus-bin, libglib2.0-bin
Installed-Size: $(du -sk "$root/usr" | cut -f1)
Homepage: https://github.com/randyyates/peregrine
Description: voice assistant that uses the KDE Plasma desktop
 Say what you want, and Peregrine looks at the screen, clicks, types, opens apps and
 tells you what it found. It answers aloud, with subtitles, keeps an eye on builds and
 Claude Code sessions, and carries out scheduled tasks on its own.
 .
 It needs KDE Plasma 6 on Wayland, an NVIDIA GPU, the signed-in claude command and uv.
 The speech libraries (about 4 GB) and the voice are set up for each user on first start.
END

find "$root" -type d -exec chmod 755 {} +
find "$root/usr" -type f -exec chmod 644 {} +
chmod 755 "$lib/run-peregrine"
mkdir -p "$out"
dpkg-deb --root-owner-group --build "$root" "$out/peregrine_${version}_all.deb" >/dev/null
echo "$out/peregrine_${version}_all.deb"
