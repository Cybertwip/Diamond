#!/bin/sh
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
# Supervise the Alcatel build of the actual Diamond dashboard independently of
# the USB recovery console. No J36 init, disk formatting or GPU service runs.
set -u

BUSYBOX=${DIAMOND_BUSYBOX:-/bin/busybox}
SYS_ROOT=${DIAMOND_SYS_ROOT:-/sys}
DEV_ROOT=${DIAMOND_DEV_ROOT:-/dev}
RUN_ROOT=${DIAMOND_RUN_ROOT:-/run}
STORAGE_ROOT=${DIAMOND_STORAGE_ROOT:-/storage}
DASHBOARD=${DIAMOND_DASHBOARD:-/opt/diamond/bin/dashboard}
ROTATION=${DIAMOND_ROTATION:-}

case "$ROTATION" in 0) ROTATION=90;; 180) ROTATION=270;; ''|90|270) ;; *) echo 'Invalid DIAMOND_ROTATION.' >&2; exit 2;; esac
case "${1:-}" in ''|--prepare-only) ;; *) echo 'Usage: diamond-session.sh [--prepare-only]' >&2; exit 2;; esac
[ "$#" -le 1 ] || exit 2

log() { printf '[diamond] %s\n' "$*"; }
plain_directory() { [ ! -L "$1" ] && { [ ! -e "$1" ] || [ -d "$1" ]; }; }
map_directory() {
    destination=$1
    source=$2
    if [ -L "$destination" ]; then
        [ "$("$BUSYBOX" readlink "$destination")" = "$source" ] || {
            log "Existing directory link preserved; expected mapping is $destination -> $source"; return 1;
        }
    elif [ -e "$destination" ]; then
        log "Existing path preserved; cannot map application storage at $destination"; return 1
    else
        "$BUSYBOX" ln -s "$source" "$destination" || return 1
    fi
}

make_node() {
    attribute=$1
    target=$2
    [ -r "$attribute" ] || return 0
    device=$("$BUSYBOX" cat "$attribute") || return 1
    major=${device%:*}
    minor=${device#*:}
    case "$major:$minor" in *[!0-9:]*|:*|*:|*:*:*)
        log "Rejected invalid device number at $attribute"; return 1;; esac
    [ "$device" != "$major" ] || return 1
    [ ! -L "$target" ] || { log "Existing device link preserved: $target"; return 1; }
    if [ ! -c "$target" ]; then
        # This directory is /dev's runtime filesystem; never open disk nodes.
        [ ! -e "$target" ] && [ ! -L "$target" ] || {
            log "Existing non-character device preserved: $target"; return 1;
        }
        "$BUSYBOX" mknod "$target" c "$major" "$minor" || return 1
        "$BUSYBOX" chmod 600 "$target" || return 1
    fi
}

prepare() {
    for directory in "$RUN_ROOT/diagnostics" "$RUN_ROOT/diamond-userdata" "$STORAGE_ROOT" "$DEV_ROOT/input"; do
        plain_directory "$directory" || { log "Existing non-directory path preserved: $directory"; return 1; }
    done
    "$BUSYBOX" mkdir -p "$RUN_ROOT/diagnostics" "$RUN_ROOT/diamond-userdata" \
        "$STORAGE_ROOT" "$DEV_ROOT/input" || return 1
    media="$RUN_ROOT/diamond-userdata/Files"
    kind=$("$BUSYBOX" cat "$RUN_ROOT/diamond-storage-kind" 2>/dev/null || true)
    data_ready=no
    if [ ! -L "$RUN_ROOT/diamond-data/status.json" ] && [ -f "$RUN_ROOT/diamond-data/status.json" ] &&
       plain_directory "$RUN_ROOT/diamond-data" && plain_directory "$RUN_ROOT/diamond-data/native" &&
       plain_directory "$RUN_ROOT/diamond-data/media" && [ -d "$RUN_ROOT/diamond-data/native" ] && [ -d "$RUN_ROOT/diamond-data/media" ]; then
        case "$kind" in
            emmc) "$BUSYBOX" grep -Fq '"persistent":true' "$RUN_ROOT/diamond-data/status.json" && data_ready=yes;;
            ram) "$BUSYBOX" grep -Fq '"kind":"ram"' "$RUN_ROOT/diamond-data/status.json" && data_ready=yes;;
        esac
    fi
    if [ "$data_ready" = yes ]; then
        plain_directory "$RUN_ROOT/diamond-data/native/diamond" || {
            log 'Existing native/diamond path preserved; preferences are not redirected through a link'; return 1;
        }
        "$BUSYBOX" mkdir -p "$RUN_ROOT/diamond-data/native/diamond" || return 1
        "$BUSYBOX" chown 1000:1000 "$RUN_ROOT/diamond-data/native/diamond" || return 1
        map_directory "$RUN_ROOT/diamond-userdata/diamond" "$RUN_ROOT/diamond-data/native/diamond" || return 1
        media="$RUN_ROOT/diamond-data/media"
    else
        plain_directory "$RUN_ROOT/diamond-userdata/diamond" && plain_directory "$media" || {
            log 'Existing recovery data paths were preserved'; return 1;
        }
        "$BUSYBOX" mkdir -p "$RUN_ROOT/diamond-userdata/diamond" "$media" || return 1
        kind=ram
        # Do not conceal an unavailable persistent app namespace from services.
        if [ ! -e "$RUN_ROOT/diamond-storage-kind" ] && [ ! -L "$RUN_ROOT/diamond-storage-kind" ]; then
            printf 'ram\n' >"$RUN_ROOT/diamond-storage-kind" || return 1
        fi
    fi
    map_directory "$STORAGE_ROOT/Device" "$media" || return 1
    # The storage service owns mount validation; this only maps its prepared
    # directories. A recovery-only session has its own explicit RAM scope.
    [ ! -L "$RUN_ROOT/diamond-preferences-ready" ] || return 1
    printf '%s\n' "$kind" >"$RUN_ROOT/diamond-preferences-ready" || return 1
    make_node "$SYS_ROOT/class/graphics/fb0/dev" "$DEV_ROOT/fb0" || return 1
    for entry in "$SYS_ROOT"/class/input/event*; do
        [ -d "$entry" ] || continue
        event=${entry##*/}
        case "$event" in event[0-9]*) ;; *) continue;; esac
        suffix=${event#event}
        case "$suffix" in ''|*[!0-9]*) continue;; esac
        make_node "$entry/dev" "$DEV_ROOT/input/$event" || return 1
    done
}

prepare || {
    log 'Dashboard startup aborted during storage/device-node preparation.'
    printf '%s\n' preparation-failed >"$RUN_ROOT/diagnostics/dashboard-startup" 2>/dev/null || true
    exit 1
}
[ "${1:-}" != --prepare-only ] || exit 0
[ -x "$DASHBOARD" ] || { log "Dashboard executable missing: $DASHBOARD"; exit 1; }

child=
stop() {
    if [ -n "$child" ]; then
        kill -TERM "$child" 2>/dev/null || true
        wait "$child" 2>/dev/null || true
    fi
    exit 0
}
trap stop TERM INT

log "Starting Diamond for Alcatel 9006W; rotation=${ROTATION:-saved/default}; storage=$("$BUSYBOX" cat "$RUN_ROOT/diamond-storage-kind")."
while true; do
    [ ! -e "$RUN_ROOT/diamond-shutdown" ] || { "$BUSYBOX" sleep 1; continue; }
    # A framebuffer or input driver may register after the initial mdev scan.
    prepare || log 'Device-node preparation incomplete; the dashboard will report the missing interface.'
    printf '%s\n' launching-dashboard >"$RUN_ROOT/diagnostics/dashboard-startup"
    if [ -n "$ROTATION" ]; then
        "$DASHBOARD" --rotation "$ROTATION" &
    else
        # Let the dashboard reload its mapped preferences (eMMC or RAM).
        "$DASHBOARD" &
    fi
    child=$!
    wait "$child"
    status=$?
    child=
    log "Dashboard exited with status $status. Retrying in 5 seconds; USB console remains available."
    printf 'exit=%s stage=%s\n' "$status" "$("$BUSYBOX" cat "$RUN_ROOT/diagnostics/dashboard-startup" 2>/dev/null || true)" >"$RUN_ROOT/diagnostics/dashboard-last-exit"
    "$BUSYBOX" sleep 5
done
