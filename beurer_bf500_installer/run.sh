#!/bin/sh
# Kopiert die mitgelieferte Integration nach <config>/custom_components/beurer_bf500.
# Ersetzt nur genau diesen Ordner, sonst nichts. Der Tausch läuft über einen Nachbarordner, damit
# nie eine halb kopierte Integration geladen wird.
set -eu

SRC="${SRC:-/integration/beurer_bf500}"
TARGET="${TARGET:-/homeassistant}"
DEST_PARENT="$TARGET/custom_components"
DEST="$DEST_PARENT/beurer_bf500"
NEW="$DEST_PARENT/.beurer_bf500.new"
OLD="$DEST_PARENT/.beurer_bf500.old"

version_of() {
  sed -n 's/.*"version"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p' "$1/manifest.json" 2>/dev/null | head -n 1
}

if [ ! -f "$TARGET/configuration.yaml" ]; then
  echo "FEHLER: $TARGET sieht nicht wie der Home-Assistant-Konfigurationsordner aus (keine configuration.yaml)." >&2
  exit 1
fi
if [ ! -f "$SRC/manifest.json" ]; then
  echo "FEHLER: Integration fehlt im Add-on ($SRC)." >&2
  exit 1
fi

new_version="$(version_of "$SRC")"
old_version="$(version_of "$DEST")"

if [ -d "$DEST" ] && diff -r -q -x __pycache__ "$SRC" "$DEST" >/dev/null 2>&1; then
  echo "Beurer BF 500 $new_version ist bereits installiert. Nichts zu tun."
  exit 0
fi

mkdir -p "$DEST_PARENT"
rm -rf "$NEW" "$OLD"
cp -R "$SRC" "$NEW"
if [ -d "$DEST" ]; then mv "$DEST" "$OLD"; fi
mv "$NEW" "$DEST"
rm -rf "$OLD"

if [ -n "$old_version" ]; then
  echo "Beurer BF 500 aktualisiert: $old_version -> $new_version."
else
  echo "Beurer BF 500 $new_version installiert."
fi
echo "Bitte Home Assistant neu starten (Einstellungen -> System -> Neu starten), damit die Integration geladen wird."
