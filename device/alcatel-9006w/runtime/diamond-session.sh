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
DASHBOARD=${DIAMOND_DASHBOARD:-/opt/mixos/bin/dashboard}
ROTATION=${DIAMOND_ROTATION:-}

case "$ROTATION" in ''|0|90|180|270) ;; *) echo 'Invalid DIAMOND_ROTATION.' >&2; exit 2;; esac
case "${1:-}" in ''|--prepare-only) ;; *) echo 'Usage: diamond-session.sh [--prepare-only]' >&2; exit 2;; esac
[ "$#" -le 1 ] || exit 2

log() { printf '[diamond] %s\n' "$*"; }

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
    "$BUSYBOX" mkdir -p "$RUN_ROOT/diagnostics" "$RUN_ROOT/mixos-userdata/mixos" \
        "$RUN_ROOT/mixos-userdata/Files" "$STORAGE_ROOT" "$DEV_ROOT/input" || return 1
    if [ ! -e "$STORAGE_ROOT/Device" ] && [ ! -L "$STORAGE_ROOT/Device" ]; then
        "$BUSYBOX" ln -s "$RUN_ROOT/mixos-userdata/Files" "$STORAGE_ROOT/Device" || return 1
    fi
    # Preferences are usable in this boot's RAM. No Android userdata partition
    # is formatted or mounted, and the UI reports this nonpersistent scope.
    printf 'ram\n' >"$RUN_ROOT/mixos-preferences-ready" || return 1
    printf 'ram\n' >"$RUN_ROOT/mixos-storage-kind" || return 1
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

prepare || exit 1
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

log "Starting Diamond for Alcatel 9006W; rotation=${ROTATION:-saved/default}; settings are in RAM."
while true; do
    # A framebuffer or input driver may register after the initial mdev scan.
    prepare || log 'Device-node preparation incomplete; the dashboard will report the missing interface.'
    if [ -n "$ROTATION" ]; then
        "$DASHBOARD" --rotation "$ROTATION" &
    else
        # Let the dashboard reload the orientation saved in this boot's RAM.
        "$DASHBOARD" &
    fi
    child=$!
    wait "$child"
    status=$?
    child=
    log "Dashboard exited with status $status. Retrying in 5 seconds; USB console remains available."
    "$BUSYBOX" sleep 5
done
