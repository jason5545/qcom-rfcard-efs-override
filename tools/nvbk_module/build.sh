#!/bin/sh
# Build the KernelSU module zip.
#   build.sh <patched dynamic.img> <patched static.img> <static base.img> <out.zip>
# <static base.img> is the image fix-signal-oneplus13 serves (its nvbk/oplusstanvbk.img); the
# patched static must have been built from it with oem_nvbk_patch.py --rfid.
set -eu
[ $# -eq 4 ] || { sed -n 2,5p "$0"; exit 2; }
DYN=$1 STA=$2 BASE=$3 OUT=$4
HERE=$(cd "$(dirname "$0")" && pwd)
sha() { shasum -a 256 "$1" | cut -d' ' -f1; }
STAGE=$(mktemp -d)
trap 'rm -rf "$STAGE"' EXIT
mkdir "$STAGE/nvbk"
cp "$HERE/module.prop" "$HERE/post-mount.sh" "$HERE/service.sh" "$STAGE/"
cp "$DYN" "$STAGE/nvbk/oplusdycnvbk.img"
cp "$STA" "$STAGE/nvbk/oplusstanvbk.img"
cat >"$STAGE/images.conf" <<CONF
DYN_SHA=$(sha "$DYN")
STATIC_SHA=$(sha "$STA")
STATIC_BASE_SHA=$(sha "$BASE")
CONF
chmod 755 "$STAGE/post-mount.sh" "$STAGE/service.sh"
rm -f "$OUT"
OUTABS=$(cd "$(dirname "$OUT")" && pwd)/$(basename "$OUT")
(cd "$STAGE" && zip -qrX "$OUTABS" .)
cat "$STAGE/images.conf"
unzip -l "$OUTABS"
