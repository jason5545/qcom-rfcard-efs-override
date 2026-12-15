#!/system/bin/sh
# Restart only the modem DSP (remoteproc mss); the phone and Wi-Fi stay up.
# Run detached: nohup setsid sh mss_restart.sh > /data/local/tmp/mss_restart.log 2>&1 &
#
# The kernel counts sysfs "start" writes: every start while the modem is already up (or
# while SSR is bringing it back after a crash) adds one, and each "stop" only takes one
# away. On 2026-12-15 an older version wrote start five times during a crash loop, and a
# single stop then did nothing. So: stop until it is really offline, start exactly once,
# then only watch.
R=""
for r in /sys/class/remoteproc/remoteproc*; do
  [ "$(cat $r/name)" = "4080000.remoteproc-mss" ] && R=$r
done
log() { echo "$(date +%H:%M:%S) $*"; }
[ -n "$R" ] || { log "mss remoteproc not found"; exit 1; }
log "rproc=$R state=$(cat $R/state)"
for i in 1 2 3 4 5 6 7 8 9 10 11 12; do
  [ "$(cat $R/state)" = offline ] && break
  echo stop > $R/state; log "stop#$i rc=$? state=$(cat $R/state)"
  sleep 1
done
[ "$(cat $R/state)" = offline ] || { log "still not offline, not starting"; exit 1; }
sleep 2
echo start > $R/state; log "start rc=$? state=$(cat $R/state)"
for i in 1 2 3 4 5 6; do
  sleep 5
  log "watch state=$(cat $R/state) crashes=$(dmesg | grep -c 'handling crash #')"
done
