#!/bin/sh
# Copies the bundled integration to <config>/custom_components/beurer_bf500.
# Replaces exactly that folder and nothing else. The swap goes through a sibling folder so that a
# half-copied integration is never loaded.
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
  echo "ERROR: $TARGET does not look like the Home Assistant configuration folder (no configuration.yaml)." >&2
  exit 1
fi
if [ ! -f "$SRC/manifest.json" ]; then
  echo "ERROR: the integration is missing from the add-on ($SRC)." >&2
  exit 1
fi

new_version="$(version_of "$SRC")"
old_version="$(version_of "$DEST")"

if [ -d "$DEST" ] && diff -r -q -x __pycache__ "$SRC" "$DEST" >/dev/null 2>&1; then
  echo "Beurer BF 500 $new_version is already installed. Nothing to do."
  exit 0
fi

mkdir -p "$DEST_PARENT"
rm -rf "$NEW" "$OLD"
cp -R "$SRC" "$NEW"
if [ -d "$DEST" ]; then mv "$DEST" "$OLD"; fi
mv "$NEW" "$DEST"
rm -rf "$OLD"

if [ -n "$old_version" ]; then
  echo "Beurer BF 500 updated: $old_version -> $new_version."
else
  echo "Beurer BF 500 $new_version installed."
fi
echo "Please restart Home Assistant (Settings -> System -> Restart) to load the integration."
