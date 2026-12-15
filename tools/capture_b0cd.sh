#!/bin/sh
# capture_b0cd.sh <out_dir> <stage>: record 0xB0CD/0xB826 for 60 s while toggling airplane mode once (over USB).
E=$1; ST=$2
PY=${QCSUPER_PY:?set QCSUPER_PY to the QCSuper venv python}
D=$(cd "$(dirname "$0")" && pwd)
adb shell 'dumpsys telephony.registry | grep -m1 mCallState' | grep -q 'mCallState=0' || { echo "call active, abort"; exit 1; }
(cd "$D" && $PY logcap.py "$E/$ST.dlf" 60 b0cd b826 > "$E/$ST-logcap.out" 2>&1 &)
sleep 6; adb shell 'cmd connectivity airplane-mode enable'; sleep 5; adb shell 'cmd connectivity airplane-mode disable'
sleep 56
grep -E "DONE" "$E/$ST-logcap.out"
cd "$E" && python3 "$D/dlf_b0cd.py" "$ST.dlf" "$ST"
