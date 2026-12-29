#!/bin/sh
# Wrap dist/Poseidon.app in a .dmg with an Applications shortcut to drag it to.
#   packaging/make_dmg.sh dist/Poseidon.app dist/Poseidon-macos-arm64.dmg
set -eu
app="$1"; out="$2"
stage="$(mktemp -d)"
trap 'rm -rf "$stage"' EXIT
cp -R "$app" "$stage/"
ln -s /Applications "$stage/Applications"
rm -f "$out"
hdiutil create -volname Poseidon -srcfolder "$stage" -fs HFS+ -format UDZO -ov "$out"
