#!/bin/bash
# Consumer acceptance test. Runs on a stock Mac (an Azure macOS agent stands in for
# the customer's machine) against the release built on Linux/Windows. It builds nothing.
# Apple's own tools are the judges here: codesign, lipo, pkgutil, installer, hdiutil.
#
#   bash tests/acceptance_macos.sh <release-dir> <evidence-dir>
set -uo pipefail
REL="$(cd "$1" && pwd)"
OUT="$2"
mkdir -p "$OUT"
LOG="$OUT/acceptance.log"
exec > >(tee "$LOG") 2>&1

fail=0
ok()   { echo "  [ok]   $*"; }
bad()  { echo "  [FAIL] $*"; fail=$((fail + 1)); }
note() { echo "  [note] $*"; }
step() { echo; echo "== $*"; }
# run a command for at most N seconds (macOS has no `timeout`)
limit() { local n=$1; shift; perl -e 'alarm shift; exec @ARGV' "$n" "$@"; }

step "This Mac"
sw_vers; uname -m
HOST_ARCH=$(uname -m)
ROSETTA=no
if [ "$HOST_ARCH" = arm64 ] && arch -x86_64 /usr/bin/true 2>/dev/null; then ROSETTA=yes; fi
echo "Rosetta 2 available: $ROSETTA"

cd "$REL"
PKG=$(ls *.pkg | head -1)
DMG=$(ls *.dmg 2>/dev/null | head -1)
STEM=${PKG%.pkg}
APP=${STEM%%-*}

step "Checksums"
if shasum -a 256 -c SHA256SUMS; then ok "SHA256SUMS"; else bad "SHA256SUMS"; fi

step "Standalone executables"
for label in universal arm64 x86_64; do
  b="$STEM-$label"
  chmod +x "$b"                       # a browser download loses the x bit; this is the user's one step
  echo "-- $b: $(lipo -archs "$b")"
  otool -L "$b" | sed 's/^/     /'
  if codesign --verify --strict --verbose=2 "$b" 2>&1; then ok "codesign --verify $b"; else bad "codesign --verify $b"; fi
  codesign -dv --verbose=2 "$b" 2>&1 | grep -E 'Identifier|Format|Signature|CodeDirectory' | sed 's/^/     /'
  case "$label" in
    universal) runs="$HOST_ARCH"; [ "$ROSETTA" = yes ] && runs="arm64 x86_64" ;;
    arm64)     runs=""; [ "$HOST_ARCH" = arm64 ] && runs=arm64 ;;
    x86_64)    runs=""; { [ "$HOST_ARCH" = x86_64 ] || [ "$ROSETTA" = yes ]; } && runs=x86_64 ;;
  esac
  for a in $runs; do
    if out=$(arch -"$a" "./$b" --version 2>&1); then ok "$b as $a: $out"; else bad "$b as $a: $out"; fi
  done
  [ -z "$runs" ] && note "$b cannot execute on this $HOST_ARCH host (expected)"
done

step "Installer package: $PKG"
pkgutil --check-signature "$PKG" || note "package is unsigned (ad-hoc build; Developer ID builds sign it)"
rm -rf /tmp/pkg-expanded
if pkgutil --expand "$PKG" /tmp/pkg-expanded; then ok "pkgutil --expand"; else bad "pkgutil --expand"; fi
ls -R /tmp/pkg-expanded | head -30
if lsbom -p MUGsf /tmp/pkg-expanded/*.pkg/Bom > "$OUT/bom.txt"; then ok "Apple lsbom reads the Bom ($(wc -l < "$OUT/bom.txt") entries)"; else bad "lsbom"; fi
cat "$OUT/bom.txt"
installer -pkginfo -pkg "$PKG" && ok "installer -pkginfo" || bad "installer -pkginfo"
if sudo installer -pkg "$PKG" -target / -verboseR; then ok "installer -pkg (installed)"; else bad "installer -pkg"; fi
pkgutil --pkgs | grep -i "$APP" && pkgutil --pkg-info "$(pkgutil --pkgs | grep -i "$APP" | head -1)"
INSTALLED="/Applications/$APP.app"
ls -la "$INSTALLED/Contents" "$INSTALLED/Contents/MacOS"
if codesign --verify --deep --strict --verbose=2 "$INSTALLED"; then ok "codesign --verify --deep $INSTALLED"; else bad "codesign --verify --deep $INSTALLED"; fi
spctl --assess --type execute -vv "$INSTALLED" 2>&1 || note "Gatekeeper does not *approve* ad-hoc apps; it lets the user open them once (expected without Developer ID)"
if out=$("$INSTALLED/Contents/MacOS/$APP" --self-test 2>&1); then ok "self-test"; echo "$out" | sed 's/^/     /'; else bad "self-test: $out"; fi
if [ "$ROSETTA" = yes ] && [ "$HOST_ARCH" = arm64 ]; then
  if out=$(arch -x86_64 "$INSTALLED/Contents/MacOS/$APP" --self-test 2>&1); then ok "self-test under Rosetta 2"; else bad "self-test under Rosetta: $out"; fi
fi

step "Render the window (light and dark)"
for mode in light dark; do
  flag=""; [ $mode = dark ] && flag="--dark"
  if limit 60 "$INSTALLED/Contents/MacOS/$APP" --render "$OUT/$APP-window-$mode.png" $flag; then
    ok "rendered $mode window: $(sips -g pixelWidth -g pixelHeight "$OUT/$APP-window-$mode.png" | tail -2 | awk '{print $2}' | paste -sd x -)"
  else bad "render $mode"; fi
done

step "Launch like a user, take a screenshot"
open -a "$INSTALLED" && sleep 6
if limit 20 screencapture -x "$OUT/screen-after-open.png"; then ok "screencapture"; else note "screencapture unavailable on this agent"; fi
pgrep -x "$APP" >/dev/null && ok "$APP is running" || bad "$APP is not running after open"
osascript -e "tell application \"$APP\" to quit" 2>/dev/null || pkill -x "$APP" || true

if [ -n "$DMG" ]; then
  step "Disk image: $DMG"
  if hdiutil verify "$DMG"; then ok "hdiutil verify"; else bad "hdiutil verify"; fi
  hdiutil imageinfo "$DMG" | grep -E 'Format:|Format Description|Checksum Type|Partition|Compressed' | head -8
  MNT=/tmp/dmg-mount
  if hdiutil attach -nobrowse -readonly -mountpoint "$MNT" "$DMG"; then
    ok "hdiutil attach"
    ls -la "$MNT"
    [ "$(readlink "$MNT/Applications")" = /Applications ] && ok "Applications symlink" || bad "Applications symlink"
    if codesign --verify --deep --strict "$MNT/$APP.app"; then ok "app on the image verifies"; else bad "app on the image"; fi
    if out=$("$MNT/$APP.app/Contents/MacOS/$APP" --version 2>&1); then ok "runs from the image: $out"; else bad "run from image: $out"; fi
    hdiutil detach "$MNT" >/dev/null
  else
    bad "hdiutil attach"
  fi
fi

echo
if [ "$fail" -eq 0 ]; then echo "ACCEPTANCE PASSED"; else echo "ACCEPTANCE FAILED: $fail check(s)"; fi
exit "$fail"
