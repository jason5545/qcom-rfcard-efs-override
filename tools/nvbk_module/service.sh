#!/system/bin/sh
# After boot: record which block devices rmt_storage actually has open.
MODDIR=${0%/*}
LOG="$MODDIR/service.log"
exec >"$LOG" 2>&1
sleep 30
date
P="$(pidof rmt_storage)"
echo "rmt_storage $P"
ls -l /proc/$P/fd | grep /dev/block
ls -l /dev/block/bootdevice/by-name/oplusdycnvbk /dev/block/bootdevice/by-name/oplusstanvbk*
