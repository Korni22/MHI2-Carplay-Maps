#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Run the speed probe from a Mac on the car's hotspot. Each step is one SSH connection (install needs two), because the
# unit's inetd stops sshd for minutes after too many. Never restarts the unit: it tells you when to do that.
#   probe.sh OUT_DIR install|arm|disarm|status|logs|uninstall      OUT_DIR = the output folder of build.py
# MIB_HOST: address or ssh alias (default root@10.173.189.1). MIB_KEY: key file. LOGDIR: where logs puts the CSV.
set -euo pipefail
H=$(cd "$(dirname "$0")" && pwd)
OUT=${1:?usage: probe.sh OUT_DIR install|arm|disarm|status|logs|uninstall}
STEP=${2:-status}
HOST=${MIB_HOST:-root@10.173.189.1}
LOGDIR=${LOGDIR:-$H/logs}
IN=/ramdisk/speed-probe-in
SAVED=/mnt/app/carplay-mu1367-speed-probe/speed-probe.sh
OPT=(-o HostKeyAlgorithms=+ssh-rsa -o PubkeyAcceptedAlgorithms=+ssh-rsa -o ConnectTimeout=10 -o ServerAliveInterval=5 -o ServerAliveCountMax=3)
if [ -n "${MIB_KEY:-}" ]; then OPT+=(-i "$MIB_KEY"); fi
mib() { ssh "${OPT[@]}" "$HOST" "$@"; }
step() {   # $1 action, $2 the word its last line must hold
    local R
    R=$(mib "if [ -f $SAVED ];then ksh $SAVED $1;else echo SPEED_PROBE_STATE=absent;fi" 2>&1) || true
    echo "$R"
    grep -q "^SPEED_PROBE_$2" <<< "$R" || { echo "FAIL: $1 did not finish. Do not go on; run: $0 $OUT status"; exit 1; }
}
case "$STEP" in
install)
    JAR=$OUT/SpeedProbe.jar; SH=$OUT/speed-probe.sh
    grep -q "^JAR_SHA=$(shasum -a 256 "$JAR" | cut -c1-64)\$" "$SH" || { echo "FAIL: JAR and script are not from one build"; exit 1; }
    mib "mkdir -p $IN && cat > $IN/SpeedProbe.jar" < "$JAR"
    R=$(mib "cat > $IN/speed-probe.sh && ksh $IN/speed-probe.sh install; rm -rf $IN" < "$SH" 2>&1) || true
    echo "$R"
    grep -q '^SPEED_PROBE_install=OK' <<< "$R" || { echo "FAIL: install did not finish. Run: $0 $OUT status"; exit 1; }
    echo ">>> next: $0 $OUT arm";;
arm) step arm arm=OK; echo ">>> now restart the unit yourself (hold the power knob about 10 s), parked";;
disarm) step disarm disarm=OK;;
status) step status STATE=;;
uninstall) step uninstall uninstall=OK;;
logs)
    mkdir -p "$LOGDIR"; F=$LOGDIR/speed-$(date +%Y%m%d-%H%M%S).csv
    if ! mib "ksh $SAVED logs" > "$F.part"; then cat "$F.part"; rm -f "$F.part"; exit 1; fi
    mv "$F.part" "$F"; echo "log: $F"
    python3 "$H/analyze.py" "$F";;
*) echo "unknown step: $STEP"; exit 1;;
esac
