#!/bin/ksh
# SPDX-License-Identifier: GPL-3.0-or-later
# Speed probe on the unit (MU1367 / 791, CarPlay Maps v1.7.3): speed-probe.sh install|arm|disarm|status|logs|uninstall
# install puts the JAR and one marked block in lsd.sh. The block does nothing until arm; arm covers exactly one HMI start.
# Only commands v1.7.3 itself uses on the unit; the unit has no printf, tail, du or rmdir.
set -u
ACTION=${1:-status}
P=${0%/*}
M=${CPMAP_TEST_ROOT:-}
APP=$M/mnt/app
LAYER=$APP/carplay-mu1367-openwl-s2
ROOT=$APP/carplay-mu1367-speed-probe
LSD=$APP/eso/hmi/lsd/lsd.sh
NEW=$LSD.speed-probe-new
FLAG=$M/mnt/persist/speed-probe.arm
LOG=$M/ramdisk/speed-probe
BOOT=$M/ramdisk/speed-probe-boot
LOCK=$M/ramdisk/.carplay-guidance-install-lock
VERIFY=$LAYER/verify
JAR_SHA=@JAR_SHA@
JXE_SHA=09167f1d0ae5340e992821bf92a56bcc5d45965b1dc24af3e4cc9d096a07507a
OWN=no
APP_RO=no
PERSIST_RO=no
say(){ echo "SPEED_PROBE_$*"; }
regular(){ [ -f "$1" ] && [ ! -L "$1" ]; }
absent(){ [ ! -e "$1" ] && [ ! -L "$1" ]; }
digest(){ "$VERIFY" "$1"; }
check(){ regular "$1" && [ -n "$2" ] && [ "$(digest "$1")" = "$2" ]; }
saved(){ cat "$ROOT/$1" 2>/dev/null; }
# The unit's mount prints no flags, so a test write is the only way to tell whether a partition is read-only.
try_write(){ ( : > "$1/.speed-probe-rw" ) 2>/dev/null && rm -f "$1/.speed-probe-rw"; }
open_app(){
 try_write "$APP" && return 0
 mount -uw "$APP" && APP_RO=yes
 try_write "$APP" || die APP_NOT_WRITABLE
}
open_persist(){
 try_write "$M/mnt/persist" && return 0
 mount -uw "$M/mnt/persist" && PERSIST_RO=yes
 try_write "$M/mnt/persist" || die PERSIST_NOT_WRITABLE
}
cleanup(){
 [ "$OWN" = yes ] || return 0
 rm -f "$NEW"
 sync
 [ "$APP_RO" = no ] || mount -ur "$APP" || say "NOTE=/mnt/app stays writable until the next restart"
 [ "$PERSIST_RO" = no ] || mount -ur "$M/mnt/persist" || say "NOTE=/mnt/persist stays writable until the next restart"
 rm -rf "$LOCK"
}
die(){ say "FAIL=$1"; exit 1; }
trap cleanup EXIT
trap 'exit 1' HUP INT TERM
lock(){
 for C in cat cp mv rm mkdir chmod sync mount awk grep;do command -v "$C" >/dev/null 2>&1 || die "MISSING_$C";done
 absent "$LOCK" && mkdir "$LOCK" || die ANOTHER_INSTALLER_IS_RUNNING
 OWN=yes
}
layer_ok(){
 [ "$(cat "$LAYER/STATE" 2>/dev/null)" = installed ] || return 1
 case "$(cat "$LAYER/VERSION" 2>/dev/null)" in MU1367-v1.7.3-*) :;; *) return 1;;esac
 regular "$VERIFY"
}
disarm(){
 absent "$FLAG" && return 0
 open_persist
 rm -f "$FLAG";sync
 absent "$FLAG"
}
# The block goes straight before the only J9 launch. It clears the flag first and loads the JAR only once the flag is gone.
merge(){
 awk '
 {
  lines[NR]=$0
  if($0 ~ /SPEED_PROBE/)bad=1
  if($0=="# OPENWL_BEGIN" || index($0,"# OPENWL_BEGIN ")==1)begins++
  if($0=="# OPENWL_END"){ends++;last=NR}
  if($0 ~ /^[ \t]*#/)next
  if($0 ~ /-Xbootclasspath\/p:/){fronts++;front=NR}
  if($0 ~ /^[ \t]*\$J9[ \t]/){launches++;j9=NR}
 }
 END {
  if(bad||begins!=1||ends!=1||fronts!=1||launches!=1||front>last||last>j9)exit 9
  for(row=1;row<=NR;row++){
   if(row==j9){
    print "# SPEED_PROBE_BEGIN one start only, when armed; removed by speed-probe.sh uninstall"
    print "SPF=/mnt/persist/speed-probe.arm"
    print "SPJ=/mnt/app/carplay-mu1367-speed-probe/SpeedProbe.jar"
    print "if [[ ${RUN_MODE} != \"swdl\" ]] && [ -e $SPF ]; then"
    print " ( unset LD_PRELOAD; rm -f $SPF; [ ! -e $SPF ] || { mount -uw /mnt/persist; rm -f $SPF; }; sync ) >/dev/null 2>&1"
    print " SPR=off"
    print " if [ ! -e $SPF ] && [ -r $SPJ ]; then"
    print "  case $BOOTCLASSPATH in"
    print "  *-Xbootclasspath/p:*) BOOTCLASSPATH=\"${BOOTCLASSPATH%%-Xbootclasspath/p:*}-Xbootclasspath/p:$SPJ:${BOOTCLASSPATH#*-Xbootclasspath/p:}\"; SPR=on;;"
    print "  esac"
    print " fi"
    print " ( echo \"probe=$SPR\" > /ramdisk/speed-probe-boot ) 2>/dev/null"
    print "fi"
    print "# SPEED_PROBE_END"
   }
   print lines[row]
  }
 }' "$1"
}
state(){
 if absent "$ROOT";then if grep -q SPEED_PROBE "$LSD" 2>/dev/null;then echo unknown;else echo absent;fi
 elif check "$LSD" "$(saved installed.sha256)";then echo installed
 elif check "$LSD" "$(saved original.sha256)";then echo not-in-lsd
 else echo lsd-changed;fi
}
case "$ACTION" in
install)
 layer_ok || die CARPLAY_MAPS_V1.7.3_WITH_WIRELESS_REQUIRED
 regular "$LSD" && absent "$NEW" || die LSD_SH_LAYOUT
 [ "$(state)" = absent ] || die "ALREADY_THERE_$(state)_RUN_UNINSTALL_FIRST"
 check "$M/ifs/lsd.jxe" "$JXE_SHA" || die MU1367_K4525_FIRMWARE_REQUIRED
 check "$P/SpeedProbe.jar" "$JAR_SHA" || die JAR_CHECKSUM
 FREE=$(df -k "$APP" 2>/dev/null | awk 'NR>1&&NF>=5{print $(NF-2);exit}')
 case "$FREE" in ''|*[!0123456789]*) say FREE_KB=unknown;; *) [ "$FREE" -ge 2048 ] || die "ONLY_${FREE}_KB_FREE";;esac
 lock
 open_app
 H=$(digest "$LSD") && [ "${#H}" = 64 ] || die DIGEST
 grep -q " $H\$" "$LAYER/installed.index" 2>/dev/null || say "NOTE=lsd.sh was changed after v1.7.3 was installed; its structure is checked next"
 mkdir "$ROOT" || die CREATE_DIRECTORY
 # From here on uninstall can always clean up: lsd.sh is either still the original or exactly the new file.
 cp -p "$LSD" "$ROOT/original" && check "$ROOT/original" "$H" && echo "$H" > "$ROOT/original.sha256" &&
  merge "$ROOT/original" > "$ROOT/installed" && /bin/ksh -n "$ROOT/installed" &&
  N=$(digest "$ROOT/installed") && [ "${#N}" = 64 ] && [ "$N" != "$H" ] && echo "$N" > "$ROOT/installed.sha256" &&
  cp "$P/SpeedProbe.jar" "$ROOT/SpeedProbe.jar" && chmod 644 "$ROOT/SpeedProbe.jar" && check "$ROOT/SpeedProbe.jar" "$JAR_SHA" &&
  cp "$P/speed-probe.sh" "$ROOT/speed-probe.sh" && chmod 755 "$ROOT/speed-probe.sh" || { rm -rf "$ROOT"; die PREPARE_NOTHING_CHANGED; }
 disarm || { rm -rf "$ROOT"; die OLD_FLAG_NOTHING_CHANGED; }
 # a copy with -p first, so that the new file keeps mode and owner
 cp -p "$LSD" "$NEW" && cat "$ROOT/installed" > "$NEW" && check "$NEW" "$N" && sync && check "$LSD" "$H" && mv "$NEW" "$LSD" ||
  { check "$LSD" "$H" && rm -rf "$ROOT"; die SWAP_LSD_SH; }
 sync
 [ "$(state)" = installed ] || die READBACK_RUN_UNINSTALL
 say "install=OK nothing is loaded until arm";;
arm)
 [ "$(state)" = installed ] && check "$ROOT/SpeedProbe.jar" "$JAR_SHA" || die "NOT_INSTALLED_CORRECTLY_$(state)"
 lock
 open_persist
 : > "$FLAG" && sync && regular "$FLAG" || die CANNOT_ARM
 say "arm=OK restart the unit; the probe runs in that one start";;
disarm)
 lock
 disarm || die CANNOT_REMOVE_FLAG
 say "disarm=OK";;
status)
 say "STATE=$(state)"
 if absent "$FLAG";then say ARMED=no;else say ARMED=yes;fi
 if regular "$BOOT";then say "THIS_START_$(cat "$BOOT")";else say THIS_START_probe=not-armed;fi
 if regular "$LOG/status.txt";then while read -r L;do say "LOG $L";done < "$LOG/status.txt";else say "LOG none (no callback yet)";fi;;
logs)
 [ -f "$LOG/speed.csv" ] || die NO_LOG_YET
 cat "$LOG/speed.csv";;
uninstall)
 S=$(state)
 case "$S" in
  absent) say "uninstall=OK nothing was installed"; exit 0;;
  installed) check "$ROOT/original" "$(saved original.sha256)" || die SAVED_ORIGINAL_DAMAGED_NOTHING_CHANGED;;
  not-in-lsd) :;;
  *) say "NOTE=lsd.sh is not the file this script wrote, so something else changed it. It is left alone; the block in it does nothing unless armed."
     lock
     disarm || say "NOTE=the flag could not be removed"
     die "LSD_SH_$S";;
 esac
 lock
 open_app
 disarm || die CANNOT_REMOVE_FLAG
 if [ "$S" = installed ];then
  H=$(saved original.sha256)
  cp -p "$ROOT/original" "$NEW" && check "$NEW" "$H" && sync && mv "$NEW" "$LSD" && check "$LSD" "$H" || die RESTORE_RUN_AGAIN
  sync
 fi
 rm -rf "$ROOT" || die LEFTOVER_FILES
 say "uninstall=OK lsd.sh is the original again; restart the unit if the probe is running";;
*) die UNKNOWN_ACTION;;
esac
exit 0
