#!/bin/sh
# Build the KernelSU module zip.
#   build.sh <dynamic base.img> <patched dynamic.img> <static base.img> <patched static.img> <out.zip>
# Each base is what the modem reads now: the oplusdycnvbk partition; for static, the image
# fix-signal-oneplus13 serves (its nvbk/oplusstanvbk.img) or else the oplusstanvbk partition. The
# patched images are oem_nvbk_patch.py outputs built from them (static with --rfid).
set -eu
[ $# -eq 5 ] || { sed -n 2,6p "$0"; exit 2; }
DYNBASE=$1 DYN=$2 BASE=$3 STA=$4 OUT=$5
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
DYN_BASE_SHA=$(sha "$DYNBASE")
STATIC_SHA=$(sha "$STA")
STATIC_BASE_SHA=$(sha "$BASE")
CONF
chmod 755 "$STAGE/post-mount.sh" "$STAGE/service.sh"
rm -f "$OUT"
OUTABS=$(cd "$(dirname "$OUT")" && pwd)/$(basename "$OUT")
(cd "$STAGE" && zip -qrX "$OUTABS" .)
cat "$STAGE/images.conf"
unzip -l "$OUTABS"
