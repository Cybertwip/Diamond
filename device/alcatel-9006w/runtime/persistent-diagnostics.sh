#!/bin/sh
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
# Bounded previous-boot evidence for portable builds. The already validated
# userdata/Diamond/system bind is the only persistent destination.
BB=/bin/busybox
ROOT=/run/diamond-data/system
DIR=$ROOT/diagnostics
RUN=/run/diagnostics
umask 077
safe_file() {
    [ ! -L "$1" ] || return 1
    [ ! -e "$1" ] || { [ -f "$1" ] && [ "$("$BB" stat -c '%u:%h' "$1")" = 0:1 ]; }
}
persistent_mount() {
    [ "$("$BB" cat /run/diamond-storage-kind 2>/dev/null)" = emmc ] &&
    "$BB" awk -v p="$ROOT" '
        $5==p { count++; if ($4=="/Diamond/system" && $6 ~ /^rw(,|$)/)
            for(i=7;i<NF;i++) if ($i=="-" && $(i+1)=="ext4") valid++ }
        END {exit !(count==1 && valid==1)}' /proc/self/mountinfo
}
[ "$("$BB" id -u)" = 0 ] && persistent_mount || exit 0
[ ! -L "$ROOT" ] && [ -d "$ROOT" ] || exit 1
[ ! -L "$DIR" ] || exit 1
"$BB" mkdir -p "$DIR" || exit 1
[ -d "$DIR" ] && [ "$("$BB" stat -c '%u:%a' "$DIR")" = 0:700 ] || exit 1
for f in "$DIR/current.log" "$DIR/previous.log" "$DIR/.snapshot.tmp"; do
    safe_file "$f" || exit 1
done
# Rotate once per boot; a repeated invocation must not destroy previous evidence.
"$BB" mkdir "$RUN/persistent-recorder-started" 2>/dev/null || exit 0
if [ -f "$DIR/current.log" ]; then
    "$BB" mv -f "$DIR/current.log" "$DIR/previous.log" || exit 1
fi
"$BB" rm -f "$DIR/.snapshot.tmp" || exit 1
snapshot() {
    persistent_mount || return 1
    for f in "$DIR/current.log" "$DIR/.snapshot.tmp"; do safe_file "$f" || return 1; done
    {
        printf 'Diamond bounded diagnostic snapshot (not a complete console)\n'
        printf '\n--- boot ID / kernel release ---\n'
        "$BB" cat /proc/sys/kernel/random/boot_id /proc/sys/kernel/osrelease
        printf '\n--- uptime ---\n'
        "$BB" cat /proc/uptime
        printf '\n--- CPU online / load ---\n'
        "$BB" cat /sys/devices/system/cpu/online /proc/loadavg /proc/stat
        printf '\n--- memory ---\n'
        "$BB" cat /proc/meminfo
        for f in /proc/pressure/cpu /proc/pressure/io /proc/pressure/memory; do
            [ -f "$f" ] || continue
            printf '\n--- %s ---\n' "$f"
            "$BB" head -c 512 "$f"
        done
        dashboard_pid=
        if [ -f "$RUN/dashboard-heartbeat" ] && [ ! -L "$RUN/dashboard-heartbeat" ]; then
            dashboard_pid=$("$BB" head -c 1024 "$RUN/dashboard-heartbeat" |
                "$BB" awk '$1 ~ /^pid=[1-9][0-9]*$/ {print substr($1,5); exit}')
        fi
        if [ -n "$dashboard_pid" ] && [ -r "/proc/$dashboard_pid/status" ]; then
            printf '\n--- dashboard process ---\n'
            "$BB" awk '
                NR==1 && ($1!="Name:" || $2!="dashboard") {exit}
                /^(Name:|State:|VmRSS:|VmHWM:|Threads:)/ ||
                /^(voluntary|nonvoluntary)_ctxt_switches:/
            ' "/proc/$dashboard_pid/status"
        fi
        for f in "$RUN"/dashboard-heartbeat "$RUN"/dashboard-startup "$RUN"/dashboard-last-exit \
                 "$RUN"/dashboard-renderer-policy /run/diamond-gpu-scanout-unconfirmed \
                 "$RUN"/gpu-dashboard-phase "$RUN"/gpu-dashboard-startup.json "$RUN"/renderer.json "$RUN"/gpu-frame-timing.json \
                 "$RUN"/dashboard-cpu-timing.json "$RUN"/boot-timing.log "$RUN"/modem-health.json \
                 "$RUN"/services-state.json "$RUN"/diamond.log "$RUN"/usb-mode.log; do
            [ -f "$f" ] && [ ! -L "$f" ] || continue
            printf '\n--- %s (last 8192 bytes) ---\n' "$f"
            "$BB" tail -c 8192 "$f"
            printf '\n'
        done
        for f in /sys/class/udc/*/state /sys/class/remoteproc/remoteproc*/state; do
            [ -f "$f" ] || continue
            printf '\n--- %s ---\n' "$f"
            "$BB" cat "$f"
        done
        printf '\n--- kernel console (last 65536 bytes) ---\n'
        "$BB" dmesg | "$BB" tail -c 65536
    } >"$DIR/.snapshot.tmp" || return 1
    # Optional BusyBox fdatasync support; ext4 still journals normal writes
    # when this older BusyBox was built without the sync options.
    "$BB" sync -d "$DIR/.snapshot.tmp" 2>/dev/null || :
    "$BB" mv -f "$DIR/.snapshot.tmp" "$DIR/current.log"
}
while [ ! -e /run/diamond-shutdown ]; do
    snapshot || exit 1
    "$BB" sleep 20
done
