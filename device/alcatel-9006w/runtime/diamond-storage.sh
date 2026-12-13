#!/bin/sh
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
# Use only captured, existing userdata/Diamond. Never format a filesystem.
# Root overrides let fixture tests supply fake BusyBox/sysfs/proc; init uses
# the fixed defaults and never passes a device or offset on the command line.
set -eu
BB=${DIAMOND_BUSYBOX:-/bin/busybox}
SYS=${DIAMOND_SYS_ROOT:-/sys}
DEV=${DIAMOND_DEV_ROOT:-/dev}
PROC=${DIAMOND_PROC_ROOT:-/proc}
RUNTIME=${DIAMOND_RUN_ROOT:-/run}
RUN=$RUNTIME/diamond-data
VOLUME=$RUNTIME/diamond-data-volume
PROFILE=${DIAMOND_STORAGE_PROFILE:-/etc/diamond/storage-profile.conf}
MOUNTS=$PROC/self/mountinfo
BOUND=
VOLUME_OWNED=no
COMMITTED=no
PERSISTENT='{"persistent":true,"kind":"ext4","directory":"userdata/Diamond","original_files_preserved":true}'

log() { printf 'diamond-storage: %s\n' "$*" >&2; }
number() { case "$1" in ''|0*|*[!0-9]*|???????????*) return 1;; esac; [ "$1" -gt 0 ]; }
plain_directory() { [ ! -L "$1" ] && { [ ! -e "$1" ] || [ -d "$1" ]; }; }
mounted() { "$BB" awk -v p="$1" '$5==p {found=1} END {exit !found}' "$MOUNTS"; }
owned_mount() {
    "$BB" awk -v p="$1" -v r="$2" -v d="$3" '
        $5==p {count++; valid=0; if ($4==r) for (i=7;i<=NF;i++)
            if ($i=="-" && $(i+1)=="ext4" && $(i+2)==d) valid++}
        END {exit !(count==1 && valid==1)}' "$MOUNTS"
}
any_mount() {
    mounted "$RUN" && return 0
    mounted "$VOLUME" && return 0
    for mount_name in native apps media system; do mounted "$RUN/$mount_name" && return 0; done
    return 1
}
rollback() {
    remaining=
    for mount_name in $BOUND; do
        if ! "$BB" umount "$RUN/$mount_name"; then remaining="$remaining $mount_name"; fi
    done
    BOUND=$remaining
    [ -z "$BOUND" ] || return 1
    if [ "$VOLUME_OWNED" = yes ]; then
        "$BB" umount "$VOLUME" || return 1
        VOLUME_OWNED=no
    fi
}
on_exit() {
    # Only mounts made by this invocation are eligible for rollback.
    if [ "$COMMITTED" != yes ]; then rollback || log 'owned mount cleanup remains incomplete'; fi
}
trap on_exit EXIT

unavailable() {
    log "$1; existing mount/state was preserved"
    printf '{"persistent":false,"kind":"unavailable","reason":"%s"}\n' "$1" >"$RUN/status.json"
    printf 'unavailable\n' >"$RUNTIME/diamond-storage-kind"
    return 1
}
fallback() {
    if ! rollback; then unavailable 'persistent mount rollback failed'; return 1; fi
    log "$1; using temporary RAM data"
    printf '{"persistent":false,"kind":"ram","reason":"%s"}\n' "$1" >"$RUN/status.json"
    printf 'ram\n' >"$RUNTIME/diamond-storage-kind"
}
directories() {
    directory_base=$1
    # Validate every destination before modifying even one existing child.
    for directory_name in native apps media system; do plain_directory "$directory_base/$directory_name" || return 1; done
    for directory_name in native apps media system; do
        "$BB" mkdir -p "$directory_base/$directory_name" || return 1
        "$BB" chmod 700 "$directory_base/$directory_name" || return 1
    done
    "$BB" chown 1000:1000 "$directory_base/native" || return 1
    "$BB" chown 65534:65534 "$directory_base/apps" "$directory_base/media" || return 1
    "$BB" chown 0:0 "$directory_base/system" || return 1
    "$BB" chmod 755 "$directory_base/media"
}
diamond_path_usable() {
    plain_directory "$VOLUME/Diamond" || return 1
    [ -d "$VOLUME/Diamond" ] || return 0
    [ "$("$BB" stat -c %u "$VOLUME/Diamond")" = 0 ] || return 1
    marker=$VOLUME/Diamond/.diamond-data-v1
    [ ! -L "$marker" ] && [ -f "$marker" ] || return 1
    [ "$("$BB" stat -c %u "$marker")" = 0 ] && [ "$("$BB" stat -c %h "$marker")" = 1 ] || return 1
    [ "$("$BB" cat "$marker")" = diamond.pixi7.data.v1 ] || return 1
    for directory_name in native apps media system; do plain_directory "$VOLUME/Diamond/$directory_name" || return 1; done
}
read_record() {
    [ ! -L "$RUN/volume-device" ] && [ -f "$RUN/volume-device" ] || return 1
    recorded=$("$BB" cat "$RUN/volume-device")
    case "$recorded" in "$DEV"/mmcblk0p*) suffix=${recorded#"$DEV"/mmcblk0p};; *) return 1;; esac
    number "$suffix"
}
current_persistent_mounts() {
    read_record || return 1
    owned_mount "$VOLUME" / "$recorded" || return 1
    for mount_name in native apps media system; do owned_mount "$RUN/$mount_name" "/Diamond/$mount_name" "$recorded" || return 1; done
}
prepare_paths() {
    [ "$("$BB" id -u)" = 0 ] || return 1
    [ -r "$MOUNTS" ] || { log 'mount ownership information unavailable'; return 1; }
    plain_directory "$RUN" && plain_directory "$VOLUME" || return 1
    if mounted "$RUN"; then log 'application data root is already a mount; preserved without modification'; return 1; fi
    "$BB" mkdir -p "$RUN" "$VOLUME"
    "$BB" chmod 755 "$RUN"
    # A repeated start/stop must never chmod the mounted Android userdata root.
    if ! mounted "$VOLUME"; then "$BB" chmod 700 "$VOLUME"; fi
    for marker_path in "$RUN/status.json" "$RUN/volume-device" "$RUNTIME/diamond-storage-kind"; do
        [ ! -L "$marker_path" ] && { [ ! -e "$marker_path" ] || [ -f "$marker_path" ]; } || return 1
    done
}
start() {
    prepare_paths || return 1
    if [ -f "$RUN/status.json" ]; then
        if [ "$("$BB" cat "$RUN/status.json")" = "$PERSISTENT" ] && current_persistent_mounts &&
           [ "$("$BB" cat "$RUNTIME/diamond-storage-kind" 2>/dev/null)" = emmc ]; then
            return 0
        fi
        if ! any_mount && "$BB" grep -Fq '"kind":"ram"' "$RUN/status.json" &&
           [ "$("$BB" cat "$RUNTIME/diamond-storage-kind" 2>/dev/null)" = ram ]; then return 0; fi
        unavailable 'storage marker does not match owned mounts'; return 1
    fi
    if any_mount; then unavailable 'pre-existing storage mount'; return 1; fi
    directories "$RUN" || return 1
    if ! [ -r "$PROFILE" ] || [ -L "$PROFILE" ]; then fallback 'capture profile absent'; return; fi
    [ "$("$BB" stat -c %s "$PROFILE")" -le 2048 ] || { fallback 'capture profile too large'; return; }
    DISK_SECTORS= START= SECTORS= GPT_SECTORS= GPT_SHA256= LAYOUT_MODE= seen='|'
    while IFS='=' read -r key value; do
        case "$seen" in *"|$key|"*) fallback 'duplicate storage profile field'; return;; esac
        seen="$seen$key|"
        case "$key" in
            DISK_SECTORS) DISK_SECTORS=$value;; START) START=$value;; SECTORS) SECTORS=$value;;
            GPT_SECTORS) GPT_SECTORS=$value;; GPT_SHA256) GPT_SHA256=$value;;
            LAYOUT_MODE) LAYOUT_MODE=$value;;
            *) fallback 'invalid storage profile field'; return;;
        esac
    done <"$PROFILE"
    for value in "$DISK_SECTORS" "$START" "$SECTORS" "$GPT_SECTORS"; do
        number "$value" || { fallback 'invalid storage geometry'; return; }
    done
    [ "$GPT_SECTORS" -ge 2 ] && [ "$GPT_SECTORS" -le 131072 ] &&
    [ "$GPT_SECTORS" -le "$START" ] && [ "$START" -lt "$DISK_SECTORS" ] &&
    [ "$SECTORS" -lt "$((DISK_SECTORS - START))" ] || {
        fallback 'invalid GPT or userdata bound'; return;
    }
    "$BB" tr '\000' '\n' <"$PROC/device-tree/compatible" | "$BB" grep -qx alcatel,9006w || {
        fallback 'board identity differs'; return;
    }
    [ "$("$BB" cat "$SYS/class/block/mmcblk0/removable")" = 0 ] &&
    [ "$("$BB" cat "$SYS/class/block/mmcblk0/size")" = "$DISK_SECTORS" ] &&
    "$BB" test -b "$DEV/mmcblk0" || { fallback 'eMMC identity differs'; return; }
    case "$LAYOUT_MODE" in
        model-crc)
            [ -z "$GPT_SHA256" ] || { fallback 'model profile contains unit GPT hash'; return; }
            "$BB" timeout 15 /sbin/diamond-target layout-check || { fallback 'live model GPT validation failed'; return; }
            ;;
        '')
            [ "${#GPT_SHA256}" = 64 ] || { fallback 'invalid GPT hash'; return; }
            case "$GPT_SHA256" in *[!0-9a-f]*) fallback 'invalid GPT hash'; return;; esac
            actual=$("$BB" timeout 15 "$BB" dd if="$DEV/mmcblk0" bs=512 count="$GPT_SECTORS" 2>/dev/null | "$BB" sha256sum)
            [ "${actual%% *}" = "$GPT_SHA256" ] || { fallback 'GPT differs from capture'; return; }
            ;;
        *) fallback 'invalid live-layout validation policy'; return;;
    esac
    block=
    for entry in "$SYS"/class/block/mmcblk0p*/uevent; do
        "$BB" grep -qx PARTNAME=userdata "$entry" 2>/dev/null || continue
        [ -z "$block" ] || { fallback 'ambiguous userdata'; return; }
        partition_base=${entry%/uevent}; partition_name=${partition_base##*/}; suffix=${partition_name#mmcblk0p}
        number "$suffix" || { fallback 'invalid userdata device name'; return; }
        [ "$("$BB" cat "$partition_base/start")" = "$START" ] && [ "$("$BB" cat "$partition_base/size")" = "$SECTORS" ] || {
            fallback 'userdata geometry differs'; return;
        }
        block=$DEV/$partition_name
    done
    [ -n "$block" ] && "$BB" test -b "$block" || { fallback 'userdata absent'; return; }
    device_number=$("$BB" cat "$partition_base/dev")
    case "$device_number" in ''|*[!0-9:]*|:*|*:|*:*:*) fallback 'userdata device identity unavailable'; return;; esac
    case "$device_number" in *:*) :;; *) fallback 'userdata device identity unavailable'; return;; esac
    if "$BB" awk -v d="$device_number" '$3==d {found=1} END {exit !found}' "$MOUNTS"; then
        fallback 'userdata is already mounted elsewhere'; return;
    fi
    info=$("$BB" blkid "$block" 2>/dev/null || true)
    case "$info" in *' TYPE="ext4"'*) :;; *) fallback 'userdata is not usable unencrypted ext4'; return;; esac
    if ! "$BB" mount -t ext4 -o ro,noload,nodev,nosuid,noexec "$block" "$VOLUME"; then
        fallback 'userdata read-only inspection failed'; return;
    fi
    VOLUME_OWNED=yes
    if ! diamond_path_usable; then fallback 'existing Diamond path was preserved'; return; fi
    if ! rollback; then unavailable 'userdata inspection unmount failed'; return 1; fi
    if ! "$BB" mount -t ext4 -o rw,nodev,nosuid,noexec "$block" "$VOLUME"; then
        fallback 'userdata writable mount failed'; return;
    fi
    VOLUME_OWNED=yes
    # Journal replay may change directory contents compared with ro,noload.
    # Revalidate before creating, changing ownership or binding any path.
    if ! diamond_path_usable; then fallback 'Diamond path changed after journal replay'; return; fi
    dir=$VOLUME/Diamond
    if [ ! -d "$dir" ]; then
        if ! (umask 077; "$BB" mkdir "$dir" && printf 'diamond.pixi7.data.v1\n' >"$dir/.diamond-data-v1"); then
            fallback 'Diamond directory creation failed'; return;
        fi
    fi
    if ! "$BB" chmod 700 "$dir" || ! directories "$dir"; then fallback 'Diamond directories could not be prepared'; return; fi
    for mount_name in native apps media system; do
        if ! "$BB" mount --bind "$dir/$mount_name" "$RUN/$mount_name"; then fallback 'persistent directory bind failed'; return; fi
        BOUND="$mount_name $BOUND"
    done
    printf '%s\n' "$block" >"$RUN/volume-device"
    printf '%s\n' "$PERSISTENT" >"$RUN/status.json"
    printf 'emmc\n' >"$RUNTIME/diamond-storage-kind"
    COMMITTED=yes
    log 'using only userdata/Diamond for app data; no filesystem was formatted'
}
stop() {
    prepare_paths || return 1
    if ! any_mount; then return 0; fi
    # A previous failed stop may have removed some owned bind mounts. Validate
    # the recorded backing volume and EVERY remaining mount before retrying.
    # Never detach a foreign mount merely because it occupies a familiar path.
    if ! read_record || ! owned_mount "$VOLUME" / "$recorded"; then
        unavailable 'cannot stop unowned storage mounts'; return 1
    fi
    pending=
    for mount_name in system media apps native; do
        if mounted "$RUN/$mount_name"; then
            if ! owned_mount "$RUN/$mount_name" "/Diamond/$mount_name" "$recorded"; then
                unavailable 'cannot stop unowned storage mounts'; return 1
            fi
            pending="$pending $mount_name"
        fi
    done
    "$BB" sync
    BOUND=$pending
    VOLUME_OWNED=yes
    if ! rollback; then unavailable 'persistent storage is still busy'; return 1; fi
    "$BB" rm -f "$RUN/volume-device"
    fallback 'persistent storage stopped'
}
case "${1:-}" in start) start;; stop) stop;; *) log 'usage: diamond-storage start|stop'; exit 2;; esac
