#!/bin/sh
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
# Attach only the captured Alcatel system partition and the apps release named
# by this ramdisk. The USB console and embedded dashboard run independently.
# No filesystem repair, formatting, writable mount or reboot is performed here.

export LC_ALL=C
BUSYBOX=/bin/busybox
ROOT=
WAIT_ATTEMPTS=5

# Tests use regular files for sysfs/devices and a command recorder instead of
# mount. Production has fixed paths and ignores environment path overrides.
case "$#:${1:-}" in
    0:) ;;
    2:--test-root)
        ROOT=$2
        case "$ROOT" in
            /*) ;;
            *) printf 'apps-mount: fixture root must be absolute.\n' >&2; exit 2 ;;
        esac
        case "$ROOT" in
            *[!a-zA-Z0-9_./-]*|*/../*|*/./*|*/|/)
                printf 'apps-mount: invalid fixture root.\n' >&2; exit 2 ;;
        esac
        if [ -L "$ROOT" ] || [ ! -f "$ROOT/diamond-apps-mount-fixture-v1" ] ||
           [ -L "$ROOT/mock-busybox" ] || [ ! -x "$ROOT/mock-busybox" ]; then
            printf 'apps-mount: explicit fixture marker and mock-busybox are required.\n' >&2
            exit 2
        fi
        BUSYBOX="$ROOT/mock-busybox"
        WAIT_ATTEMPTS=${DIAMOND_APPS_TEST_WAIT:-0}
        case "$WAIT_ATTEMPTS" in
            [0-5]) ;;
            *) printf 'apps-mount: fixture wait must be 0 to 5.\n' >&2; exit 2 ;;
        esac
        ;;
    *) printf 'Usage: %s\n' "$0" >&2; exit 2 ;;
esac

SYSFS="$ROOT/sys"
DEV="$ROOT/dev"
MOUNTS="$ROOT/proc/mounts"
CONFIG="$ROOT/etc/diamond-apps.conf"
MOUNTPOINT="$ROOT/run/diamond-apps"
TARGET="$ROOT/opt/diamond/runtime"
SUPERVISOR="$ROOT/opt/diamond/bin/diamond-app-supervisor"
work=
mounted=0
bound=0
complete=0
verity_open=0

log() { printf '[apps-mount] %s\n' "$*"; }
fail() { log "$*"; return 1; }

cleanup() {
    status=$?
    if [ "$complete" -ne 1 ]; then
        if [ "$bound" -eq 1 ]; then
            "$BUSYBOX" umount "$TARGET" || log 'Could not detach the apps bind mount.'
        fi
        if [ "$mounted" -eq 1 ]; then
            "$BUSYBOX" umount "$MOUNTPOINT" || log 'Could not detach the read-only apps filesystem.'
        fi
        if [ "$verity_open" -eq 1 ]; then
            "$ROOT/sbin/diamond-target" apps-verity-close "$verity_root_hash" || log 'Could not remove the apps verity mapping.'
        fi
        log 'Apps were not activated. Embedded Diamond and the USB console remain available.'
    fi
    if [ -n "$work" ]; then
        "$BUSYBOX" rm -rf "$work"
    fi
    return "$status"
}
trap cleanup 0
trap 'exit 130' INT
trap 'exit 143' TERM
trap 'exit 129' HUP

is_hex_sha256() {
    [ "${#1}" -eq 64 ] || return 1
    case "$1" in *[!0-9a-f]*) return 1 ;; esac
}

is_sector_count() {
    # Compare decimal strings with the kernel attributes, without overflowing
    # the ARM shell's arithmetic or accepting leading-zero interpretations.
    case "$1" in ''|0*|*[!0-9]*) return 1 ;; esac
    [ "${#1}" -le 18 ]
}

read_config() {
    if [ ! -f "$CONFIG" ] || [ -L "$CONFIG" ]; then
        fail 'This ramdisk has no regular apps configuration.'
        return 1
    fi
    config_size=$("$BUSYBOX" stat -c %s "$CONFIG") || return 1
    case "$config_size" in ''|*[!0-9]*) return 1 ;; esac
    if [ "$config_size" -gt 4096 ]; then
        fail 'Apps configuration is too large.'
        return 1
    fi
    seen='|'
    expected_arch=arm
    board= architecture= start_sector= num_sectors= filesystem_uuid= release_id= manifest_sha256=
    verity_data_blocks= verity_root_hash= verity_salt=
    while IFS= read -r line || [ -n "$line" ]; do
        case "$line" in ''|'#'*) continue ;; *=*) ;; *) fail 'Malformed apps configuration.'; return 1 ;; esac
        key=${line%%=*}
        value=${line#*=}
        case "$seen" in *"|$key|"*) fail "Repeated apps configuration key: $key"; return 1 ;; esac
        seen="$seen$key|"
        case "$key" in
            board) board=$value ;;
            architecture) architecture=$value ;;
            start_sector) start_sector=$value ;;
            num_sectors) num_sectors=$value ;;
            filesystem_uuid) filesystem_uuid=$value ;;
            release_id) release_id=$value ;;
            manifest_sha256) manifest_sha256=$value ;;
            verity_data_blocks) verity_data_blocks=$value ;;
            verity_root_hash) verity_root_hash=$value ;;
            verity_salt) verity_salt=$value ;;
            *) fail "Unknown apps configuration key: $key"; return 1 ;;
        esac
    done <"$CONFIG"
    if [ "$board" != alcatel-pixi7 ] || [ "$architecture" != "$expected_arch" ] ||
       ! is_sector_count "$start_sector" || ! is_sector_count "$num_sectors" ||
       ! is_hex_sha256 "$release_id" || ! is_hex_sha256 "$manifest_sha256" ||
       ! printf '%s\n' "$filesystem_uuid" | "$BUSYBOX" grep -Eq \
            '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'; then
        fail 'Apps configuration has an unsupported board, architecture or invalid pinned values.'
        return 1
    fi
    # An old, trusted boot contract can still use its original complete scan.
    # A partial or invalid verity contract must never fall back to raw ext4.
    case "$seen" in
        *'|verity_data_blocks|'*|*'|verity_root_hash|'*|*'|verity_salt|'*)
            if ! is_sector_count "$verity_data_blocks" ||
               ! is_hex_sha256 "$verity_root_hash" || ! is_hex_sha256 "$verity_salt"; then
                fail 'Incomplete or malformed boot-pinned verity parameters.'
                return 1
            fi
            ;;
    esac
}

partition_name() {
    "$BUSYBOX" awk -F= '
        $1 == "PARTNAME" { count++; name = substr($0, 10) }
        END { if (count != 1) exit 1; print name }
    ' "$1/uevent"
}

select_partition() {
    matches=0
    SELECTED=
    for entry in "$SYSFS"/class/block/*; do
        [ -d "$entry" ] || continue
        name=${entry##*/}
        case "$name" in mmcblk*p*) ;; *) continue ;; esac
        parent=${name%p*}
        disk_number=${parent#mmcblk}
        part_number=${name#"$parent"p}
        case "$disk_number:$part_number" in *[!0-9:]*|:*|*:) continue ;; esac
        case "$part_number" in 0*) continue ;; esac
        [ "$(partition_name "$entry" 2>/dev/null)" = system ] || continue
        [ "$("$BUSYBOX" cat "$entry/start" 2>/dev/null)" = "$start_sector" ] || continue
        [ "$("$BUSYBOX" cat "$entry/size" 2>/dev/null)" = "$num_sectors" ] || continue
        [ "$("$BUSYBOX" cat "$entry/partition" 2>/dev/null)" = "$part_number" ] || continue
        parent_entry="$SYSFS/class/block/$parent"
        [ "$("$BUSYBOX" cat "$parent_entry/removable" 2>/dev/null)" = 0 ] || continue
        [ "$("$BUSYBOX" cat "$parent_entry/device/type" 2>/dev/null)" = MMC ] || continue
        real_parent=$("$BUSYBOX" readlink -f "$parent_entry") || continue
        real_entry=$("$BUSYBOX" readlink -f "$entry") || continue
        case "$real_parent" in "$SYSFS"/devices/*/block/"$parent") ;; *) continue ;; esac
        [ "$real_entry" = "$real_parent/$name" ] || continue
        matches=$((matches + 1))
        SELECTED=$name
    done
    if [ "$matches" -gt 1 ]; then
        fail 'Multiple eMMC system partitions match the capture; none was selected.'
        return 2
    fi
    [ "$matches" -eq 1 ]
}

validate_device_node() {
    device="$DEV/$SELECTED"
    if ! "$BUSYBOX" test -b "$device" || [ -L "$device" ]; then
        fail "Selected system partition has no direct block device node: $device"
        return 1
    fi
    device_numbers=$("$BUSYBOX" cat "$SYSFS/class/block/$SELECTED/dev") || return 1
    major=${device_numbers%:*}
    minor=${device_numbers#*:}
    case "$major:$minor" in *[!0-9:]*|:*|*:) return 1 ;; esac
    case "$major$minor" in *:*) return 1 ;; esac
    expected_hex=$(printf '%x:%x' "$major" "$minor") || return 1
    actual_hex=$("$BUSYBOX" stat -c '%t:%T' "$device") || return 1
    if [ "$actual_hex" != "$expected_hex" ]; then
        fail 'System block device numbers differ from the captured sysfs selection.'
        return 1
    fi
}

verify_uuid() {
    # BusyBox 1.31.0's blkid only accepts device paths, not util-linux's
    # -s/-o options. Query this one node and parse quoted fields as data.
    identity=$("$BUSYBOX" blkid "$device") || return 1
    case "$identity" in "$device: "*) ;; *) fail 'blkid did not identify the selected node.'; return 1 ;; esac
    case "$identity" in *'
'*) fail 'blkid returned more than one identity.'; return 1 ;; esac
    uuid_tail=${identity#*' UUID="'}
    type_tail=${identity#*' TYPE="'}
    if [ "$uuid_tail" = "$identity" ] || [ "$type_tail" = "$identity" ]; then
        fail 'The selected partition has no ext4 UUID.'
        return 1
    fi
    actual_uuid=${uuid_tail%%\"*}
    actual_type=${type_tail%%\"*}
    case "${uuid_tail#*\"}" in *' UUID="'*) fail 'blkid returned repeated UUID fields.'; return 1 ;; esac
    case "${type_tail#*\"}" in *' TYPE="'*) fail 'blkid returned repeated TYPE fields.'; return 1 ;; esac
    if [ "$actual_uuid" != "$filesystem_uuid" ] || [ "$actual_type" != ext4 ]; then
        fail 'System filesystem UUID/type does not match this apps release.'
        return 1
    fi
}

check_existing_mounts() {
    [ -r "$MOUNTS" ] || return 1
    if ! "$BUSYBOX" awk -v source="$device" -v target="$ROOT/opt/diamond" -v staging="$MOUNTPOINT" '
        $1 == source || $2 == target || $2 == staging ||
        index($2, target "/") == 1 || index($2, staging "/") == 1 { found = 1 }
        END { exit found ? 1 : 0 }
    ' "$MOUNTS"; then
        fail 'Apps device or mount point is already mounted; existing mounts were left unchanged.'
        return 1
    fi
}

is_readonly_mount() {
    "$BUSYBOX" awk -v source="$device" -v target="$1" '
        $1 == source && $2 == target && $3 == "ext4" {
            count++; options = "," $4 ","
            if (index(options, ",ro,") && index(options, ",nodev,") && index(options, ",nosuid,")) ok++
        }
        END { exit (count == 1 && ok == 1) ? 0 : 1 }
    ' "$MOUNTS"
}

verify_release() {
    # Use the trusted helper from the boot ramdisk, never an executable from
    # the apps image before its complete file and link inventory is verified.
    "$ROOT/sbin/diamond-target" apps-verify "$MOUNTPOINT" "$release_id" "$manifest_sha256" 2>&1
}

main() {
    read_config || return 1
    if [ -e "$ROOT/etc/diamond/device-layout.json" ] || [ -L "$ROOT/etc/diamond/device-layout.json" ]; then
        "$BUSYBOX" timeout 15 "$ROOT/sbin/diamond-target" layout-check || {
            fail 'Live board/GPT does not match the portable device model.'
            return 1
        }
    fi
    attempt=0
    while true; do
        select_partition
        selected_status=$?
        [ "$selected_status" -eq 0 ] && break
        [ "$selected_status" -eq 2 ] && return 1
        if [ "$attempt" -ge "$WAIT_ATTEMPTS" ]; then
            fail 'No unique non-removable eMMC system partition matches the captured start/size.'
            return 1
        fi
        attempt=$((attempt + 1))
        "$BUSYBOX" sleep 1 || return 1
    done
    validate_device_node || return 1
    check_existing_mounts || return 1
    if [ -z "$verity_data_blocks" ]; then
        verify_uuid || return 1
    fi
    for directory in "$ROOT/run" "$ROOT/opt" "$ROOT/opt/diamond" "$ROOT/opt/diamond/bin" "$MOUNTPOINT" "$TARGET"; do
        if [ -L "$directory" ] || { [ -e "$directory" ] && [ ! -d "$directory" ]; }; then
            fail "Apps mount path is linked or not a directory: $directory"
            return 1
        fi
    done
    "$BUSYBOX" mkdir -p "$MOUNTPOINT" "$TARGET" || return 1
    work=$("$BUSYBOX" mktemp -d "$ROOT/run/diamond-apps-check.XXXXXX") || return 1
    "$BUSYBOX" find "$MOUNTPOINT" -mindepth 1 -maxdepth 1 -print >"$work/existing" || return 1
    if [ -s "$work/existing" ]; then
        fail 'Apps staging mount point is not empty; its contents were preserved.'
        return 1
    fi
    if [ -n "$verity_data_blocks" ]; then
        mapped=$("$ROOT/sbin/diamond-target" apps-verity-open "$device" "$verity_data_blocks" \
            "$verity_root_hash" "$verity_salt" "$num_sectors") || {
            fail 'Boot-pinned verity activation failed; raw mount is prohibited.'
            return 1
        }
        verity_open=1
        case "$mapped" in "$DEV"/dm-[0-9]*) ;; *) fail 'Unexpected verity mapping path.'; return 1 ;; esac
        case "${mapped#"$DEV"/dm-}" in ''|*[!0-9]*) return 1 ;; esac
        device=$mapped
        check_existing_mounts || return 1
        verify_uuid || return 1
        log 'Activated read-only dm-verity mapping; integrity is verified on demand.'
    fi
    "$BUSYBOX" mount -t ext4 -o ro,noload,nodev,nosuid "$device" "$MOUNTPOINT" || return 1
    mounted=1
    if ! is_readonly_mount "$MOUNTPOINT"; then
        fail 'The apps filesystem did not acquire the requested read-only mount restrictions.'
        return 1
    fi
    if [ "$verity_open" -eq 1 ]; then
        # Only read a small authenticated identity marker. All ext4 metadata,
        # executables and other content pass through dm-verity as accessed.
        marker="$MOUNTPOINT/etc/diamond-apps-release"
        [ -f "$marker" ] && [ ! -L "$marker" ] || return 1
        [ "$("$BUSYBOX" stat -c %s "$marker")" = 65 ] || return 1
        [ "$("$BUSYBOX" cat "$marker")" = "$release_id" ] || return 1
        marker="$MOUNTPOINT/etc/diamond-apps-board"
        [ -f "$marker" ] && [ ! -L "$marker" ] &&
            [ "$("$BUSYBOX" cat "$marker")" = "$(printf 'diamond-tablet\n%s' "$architecture")" ] || {
            fail 'Apps image is for a different platform or architecture.'
            return 1
        }
        [ -d "$MOUNTPOINT/opt/diamond" ] && [ ! -L "$MOUNTPOINT/opt" ] &&
            [ ! -L "$MOUNTPOINT/opt/diamond" ] || return 1
    else
        log 'Legacy image: full SHA-256 verification required.'
        verify_release || return 1
    fi
    # Leave the dashboard, board helpers and firmware in the boot ramdisk.
    # Only the chroot needs its own bind mount. The static supervisor runs
    # directly from the authenticated, read-only staging mount.
    source_tree="$MOUNTPOINT/opt/diamond/runtime"
    supervisor="$MOUNTPOINT/opt/diamond/bin/diamond-app-supervisor"
    [ -d "$source_tree" ] && [ ! -L "$source_tree" ] &&
        [ ! -L "$MOUNTPOINT/opt/diamond/bin" ] && [ -f "$supervisor" ] &&
        [ ! -L "$supervisor" ] && [ -x "$supervisor" ] || return 1
    [ ! -e "$SUPERVISOR" ] && [ ! -L "$SUPERVISOR" ] || return 1
    "$BUSYBOX" mount -o bind "$source_tree" "$TARGET" || return 1
    bound=1
    "$BUSYBOX" mount -o remount,bind,ro,nodev,nosuid "$source_tree" "$TARGET" || return 1
    if ! is_readonly_mount "$TARGET"; then
        fail 'The apps bind mount did not retain the requested read-only restrictions.'
        return 1
    fi
    "$BUSYBOX" ln -s "$supervisor" "$SUPERVISOR" || return 1
    complete=1
    log "Activated verified read-only apps release $release_id from $SELECTED."
}

main
