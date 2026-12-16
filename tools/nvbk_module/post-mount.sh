#!/system/bin/sh
# Serve patched OPLUS NV backups (/oem/nvbk/dynamic, /oem/nvbk/static) to the modem without writing
# the partitions. The modem restores /nv/item_files/rfnv from these at every start; rmt_storage reads
# them through /dev/block/bootdevice/by-name/<name>. Each image is copied, attached to a loop device
# named like the real partition (/dev/block/sdXN_rfc) and the by-name link is pointed at it.
#
# Technique from K58/fix-signal-oneplus13 (post-fs-data.sh, credit rapperskull, Apache-2.0), which
# does the same for oplusstanvbk. This runs at KernelSU's post-mount stage, after every module's
# post-fs-data and still before rmt_storage starts (class core, on boot). For static it checks that
# fix-signal-oneplus13 serves the image ours was built from (STATIC_BASE_SHA) and takes the link
# over. Any check that fails leaves that link alone. Removing or disabling this module gives the
# stock bytes back on the next boot.
MODDIR=${0%/*}
LOG="$MODDIR/post-mount.log"
exec >"$LOG" 2>&1
date

SLOT="$(getprop ro.boot.slot_suffix)"
BYNAME=${BYNAME:-/dev/block/bootdevice/by-name}   # override only to rehearse
. "$MODDIR/images.conf"   # DYN_SHA, STATIC_SHA, STATIC_BASE_SHA

sha() { sha256sum "$1" | cut -d' ' -f1; }

# Attach a file to an unused loop device and print its number. At post-mount every existing loop
# device is taken (APEXes, fix-signal-oneplus13), so a new one usually has to be allocated: `losetup -f`
# asks loop-control for one, and its node may not exist yet, so make it from sysfs when ueventd has
# not (seen 2026-12-17). The attachment is checked through sysfs before it is used.
try_loop() {   # try_loop <n> <file> <size>
  n=$1
  [ -e /sys/block/loop$n ] || return 1
  [ -b /dev/block/loop$n ] || { mknod /dev/block/loop$n b $(tr ':' ' ' < /sys/block/loop$n/dev) && chcon u:object_r:loop_device:s0 /dev/block/loop$n; } || return 1
  [ "$(cat /sys/block/loop$n/size)" = 0 ] && [ ! -e /sys/block/loop$n/loop/backing_file ] || return 1
  losetup /dev/block/loop$n "$2" 2>/dev/null || return 1
  if [ "$(cat /sys/block/loop$n/loop/backing_file 2>/dev/null)" = "$2" ] && \
     [ "$(($(cat /sys/block/loop$n/size) * 512))" = "$3" ]; then
    return 0
  fi
  losetup -d /dev/block/loop$n 2>/dev/null
  return 1
}
attach() {
  size=$(stat -c %s "$1")
  for n in $(seq 0 255); do
    [ -b /dev/block/loop$n ] && try_loop $n "$1" $size && { echo $n; return 0; }
  done
  for i in 1 2 3; do
    free="$(losetup -f 2>/dev/null)"; free="${free##*loop}"
    case "$free" in ''|*[!0-9]*) sleep 0.2; continue;; esac
    j=0; while [ ! -e /sys/block/loop$free ] && [ $j -lt 10 ]; do sleep 0.1; j=$((j + 1)); done
    try_loop $free "$1" $size && { echo $free; return 0; }
  done
  return 1
}

serve() {   # serve <image> <expected sha> <by-name link> <real partition> <selinux type>
  img=$1 want=$2 link=$3 real=$4 ctx=$5
  copy="$MODDIR/nvbk/$(basename "$img").served"
  dev="${real}_rfc"
  [ -f "$img" ] || { echo "skip $link: $img missing"; return 1; }
  [ "$(sha "$img")" = "$want" ] || { echo "skip $link: $img sha mismatch"; return 1; }
  [ -b "$real" ] || { echo "skip $link: $real is not a block device"; return 1; }
  [ ${#copy} -lt 64 ] || { echo "skip $link: $copy is too long for losetup (64)"; return 1; }
  cp -f "$img" "$copy" || { echo "skip $link: copy failed"; return 1; }
  [ "$(sha "$copy")" = "$want" ] || { echo "skip $link: copy sha mismatch"; return 1; }
  # The loop worker reads the file under the kernel's own context: system_file works (as in
  # fix-signal-oneplus13), adb_data_file and shell_data_file give I/O errors (2026-12-17).
  chcon u:object_r:system_file:s0 "$copy"
  [ "$(blockdev --getsize64 "$real")" -ge "$(stat -c %s "$copy")" ] || { echo "skip $link: image larger than $real"; return 1; }
  rm -f "$dev"
  n="$(attach "$copy")" || { echo "skip $link: no loop device took $copy"; return 1; }
  mknod "$dev" b $(tr ':' ' ' < /sys/block/loop$n/dev) || { losetup -d /dev/block/loop$n; echo "skip $link: mknod failed"; return 1; }
  chcon "u:object_r:${ctx}:s0" "$dev"
  [ "$(sha "$dev")" = "$want" ] || { rm -f "$dev"; losetup -d /dev/block/loop$n; echo "skip $link: $dev does not read back"; return 1; }
  ln -sf "$dev" "$link"
  chcon -h "u:object_r:${ctx}:s0" "$link"
  echo "served $(basename "$img") on $dev for $link"
  ls -lZ "$link" "$dev"
}

# Dynamic: the link points straight at the partition.
DYN_LINK="$BYNAME/oplusdycnvbk"
DYN_REAL="$(readlink -fn "$DYN_LINK")"
case "$DYN_REAL" in
  /dev/block/sd*_rfc) echo "dynamic already served by us";;
  /dev/block/sd[a-z][0-9]*) serve "$MODDIR/nvbk/oplusdycnvbk.img" "$DYN_SHA" "$DYN_LINK" "$DYN_REAL" vendor_modem_efs_partition_device;;
  *) echo "skip dynamic: unexpected target $DYN_REAL";;
esac

# Static: take over the link fix-signal-oneplus13 set up in its post-fs-data.
STA_LINK="$BYNAME/oplusstanvbk$SLOT"
STA_CUR="$(readlink -fn "$STA_LINK")"
STA_REAL="${STA_CUR%_mod}"
echo "static link now $STA_CUR (real $STA_REAL)"
case "$STA_CUR" in
  *_mod)
    base="$(sha "$STA_CUR")"
    if [ "$base" = "$STATIC_BASE_SHA" ]; then
      serve "$MODDIR/nvbk/oplusstanvbk.img" "$STATIC_SHA" "$STA_LINK" "$STA_REAL" vendor_custom_ab_block_device
    else
      echo "skip static: fix-signal serves $base, ours is built on $STATIC_BASE_SHA"
    fi;;
  *) echo "skip static: fix-signal-oneplus13 is not serving it; not built for the partition";;
esac
echo done
