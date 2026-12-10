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
        WAIT_ATTEMPTS=${MIXOS_APPS_TEST_WAIT:-0}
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
CONFIG="$ROOT/etc/mixos-apps.conf"
MOUNTPOINT="$ROOT/run/mixos-apps"
TARGET="$ROOT/opt/mixos"
work=
mounted=0
bound=0
complete=0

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
    board= architecture= start_sector= num_sectors= filesystem_uuid= release_id= manifest_sha256=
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
            *) fail "Unknown apps configuration key: $key"; return 1 ;;
        esac
    done <"$CONFIG"
    if [ "$board" != alcatel-pixi7 ] || [ "$architecture" != arm ] ||
       ! is_sector_count "$start_sector" || ! is_sector_count "$num_sectors" ||
       ! is_hex_sha256 "$release_id" || ! is_hex_sha256 "$manifest_sha256" ||
       ! printf '%s\n' "$filesystem_uuid" | "$BUSYBOX" grep -Eq \
            '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'; then
        fail 'Apps configuration has an unsupported board, architecture or invalid pinned values.'
        return 1
    fi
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
    if ! "$BUSYBOX" awk -v source="$device" -v target="$TARGET" -v staging="$MOUNTPOINT" '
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
    for directory in "$MOUNTPOINT/etc" "$MOUNTPOINT/opt" "$MOUNTPOINT/opt/mixos"; do
        if [ ! -d "$directory" ] || [ -L "$directory" ]; then
            fail 'Apps filesystem has a missing or linked release directory.'
            return 1
        fi
    done
    release="$MOUNTPOINT/etc/diamond-apps-release"
    manifest="$MOUNTPOINT/etc/diamond-apps.sha256"
    for regular in "$release" "$manifest" "$MOUNTPOINT/etc/diamond-apps-board" "$MOUNTPOINT/etc/diamond-apps-kernel"; do
        if [ ! -f "$regular" ] || [ -L "$regular" ]; then
            fail 'Apps release marker or manifest is missing or linked.'
            return 1
        fi
        if [ "$("$BUSYBOX" stat -c %h "$regular")" != 1 ]; then
            fail 'Apps release metadata contains a hard link.'
            return 1
        fi
    done
    release_size=$("$BUSYBOX" stat -c %s "$release") || return 1
    if { [ "$release_size" != 64 ] && [ "$release_size" != 65 ]; } ||
       [ "$("$BUSYBOX" cat "$release")" != "$release_id" ]; then
        fail 'Apps release marker does not match this boot image.'
        return 1
    fi
    manifest_size=$("$BUSYBOX" stat -c %s "$manifest") || return 1
    case "$manifest_size" in ''|*[!0-9]*) return 1 ;; esac
    if [ "$manifest_size" -eq 0 ] || [ "$manifest_size" -gt 16777216 ]; then
        fail 'Apps manifest size is invalid.'
        return 1
    fi
    actual_manifest=$("$BUSYBOX" sha256sum "$manifest") || return 1
    if [ "${actual_manifest%% *}" != "$manifest_sha256" ]; then
        fail 'Apps manifest hash differs from the value pinned in this boot image.'
        return 1
    fi
    if ! "$BUSYBOX" awk '
        {
            digest = substr($0, 1, 64); separator = substr($0, 65, 2); path = substr($0, 67)
            metadata = (path == "etc/diamond-apps-release" || path == "etc/diamond-apps-board" ||
                        path == "etc/diamond-apps-kernel" || path == "etc/diamond-apps.links")
            if (length(digest) != 64 || digest ~ /[^0-9a-f]/ || separator != "  " ||
                (!metadata && path !~ /^opt\/mixos\//) || path ~ /[^ -~]/ || index(path, "\\")) exit 1
            count = split(path, components, "/")
            for (i = 1; i <= count; i++)
                if (components[i] == "" || components[i] == "." || components[i] == "..") exit 1
            if (seen[path]++) exit 1
            print path
            rows++
        }
        END { if (!rows) exit 1 }
    ' "$manifest" >"$work/expected"; then
        fail 'Apps manifest has an invalid, escaping or duplicate path.'
        return 1
    fi
    if ! (
        cd "$MOUNTPOINT" || exit 1
        "$BUSYBOX" find opt/mixos ! -type d ! -type f ! -type l -print >"$work/links" || exit 1
        "$BUSYBOX" find opt/mixos -type f -links +1 -print >>"$work/links" || exit 1
    ) || [ -s "$work/links" ]; then
        fail 'Apps tree contains a hard link or special file.'
        return 1
    fi
    # Debian ELF/library layouts need internal symlinks. Their complete link
    # inventory is hash-pinned by the regular-file manifest. Only relative,
    # resolvable links confined to the private runtime root are admitted.
    links_manifest="$MOUNTPOINT/etc/diamond-apps.links"
    : >"$work/expected-links"
    if [ -e "$links_manifest" ] || [ -L "$links_manifest" ]; then
        if [ ! -f "$links_manifest" ] || [ -L "$links_manifest" ] ||
           [ "$("$BUSYBOX" stat -c %h "$links_manifest")" != 1 ]; then
            fail 'Apps link inventory is not a regular independent file.'
            return 1
        fi
        links_size=$("$BUSYBOX" stat -c %s "$links_manifest") || return 1
        if [ "$links_size" -gt 4194304 ]; then
            fail 'Apps link inventory is too large.'
            return 1
        fi
        links_hash=$("$BUSYBOX" sha256sum "$links_manifest") || return 1
        expected_links_hash=$("$BUSYBOX" awk '
            substr($0,67) == "etc/diamond-apps.links" { print substr($0,1,64); n++ }
            END { if (n != 1) exit 1 }
        ' "$manifest") || return 1
        if [ "${links_hash%% *}" != "$expected_links_hash" ]; then
            fail 'Apps link inventory hash is not the boot-pinned inventory.'
            return 1
        fi
        if ! "$BUSYBOX" awk -F '\t' '
            {
                if (NF != 2 || $1 !~ /^opt\/mixos\/runtime\// || $2 == "" ||
                    $1 ~ /[^ -~]/ || $2 ~ /[^ -~]/ || index($1,"\\") ||
                    index($2,"\\") || substr($2,1,1) == "/" || seen[$1]++) exit 1
                n = split($1,c,"/")
                for (i=1;i<=n;i++) if (c[i] == "" || c[i] == "." || c[i] == "..") exit 1
                print $0
            }
        ' "$links_manifest" >"$work/expected-links"; then
            fail 'Apps link inventory contains an unsupported path or target.'
            return 1
        fi
    fi
    runtime_root="$MOUNTPOINT/opt/mixos/runtime"
    if ! (
        cd "$MOUNTPOINT" || exit 1
        "$BUSYBOX" find opt/mixos -type l -exec "$BUSYBOX" sh -c '
            invalid=$1; runtime=$2; busybox=$3; shift 3
            for path do
                case "$path" in opt/mixos/runtime/*) ;; *) printf bad >"$invalid"; continue ;; esac
                case "$path" in *[!\ -~]*|*\\*) printf bad >"$invalid"; continue ;; esac
                target=$("$busybox" readlink "$path") || { printf bad >"$invalid"; continue; }
                case "$target" in ""|/*|*[!\ -~]*|*\\*) printf bad >"$invalid"; continue ;; esac
                resolved=$("$busybox" readlink -f "$path") || { printf bad >"$invalid"; continue; }
                case "$resolved" in "$runtime"/*) ;; *) printf bad >"$invalid"; continue ;; esac
                [ -e "$resolved" ] || { printf bad >"$invalid"; continue; }
                printf "%s\t%s\n" "$path" "$target"
            done
        ' apps-links "$work/invalid-link" "$runtime_root" "$BUSYBOX" '{}' + >"$work/actual-links"
    ) || [ -e "$work/invalid-link" ]; then
        fail 'Apps tree contains an escaping, dangling or unsupported link.'
        return 1
    fi
    "$BUSYBOX" sort "$work/expected-links" >"$work/expected-links.sorted" || return 1
    "$BUSYBOX" sort "$work/actual-links" >"$work/actual-links.sorted" || return 1
    if ! "$BUSYBOX" cmp -s "$work/expected-links.sorted" "$work/actual-links.sorted"; then
        fail 'Apps links differ from the exact boot-pinned link inventory.'
        return 1
    fi
    # Validate path arguments before converting to lines. In particular, a
    # filename containing a newline cannot masquerade as two manifest rows.
    if ! (
        cd "$MOUNTPOINT" || exit 1
        "$BUSYBOX" find opt/mixos -type f -exec "$BUSYBOX" sh -c '
            invalid=$1; shift
            for path do
                case "$path" in *[!\ -~]*|*\\*) printf bad >"$invalid"; continue ;; esac
                printf "%s\n" "$path"
            done
        ' apps-paths "$work/invalid-path" '{}' + >"$work/actual"
    ) || [ -e "$work/invalid-path" ]; then
        fail 'Apps tree contains an unsupported filename.'
        return 1
    fi
    printf '%s\n' etc/diamond-apps-release etc/diamond-apps-board etc/diamond-apps-kernel >>"$work/actual"
    if [ -f "$links_manifest" ]; then
        printf '%s\n' etc/diamond-apps.links >>"$work/actual"
    fi
    "$BUSYBOX" sort "$work/expected" >"$work/expected.sorted" || return 1
    "$BUSYBOX" sort "$work/actual" >"$work/actual.sorted" || return 1
    if ! "$BUSYBOX" cmp -s "$work/expected.sorted" "$work/actual.sorted"; then
        fail 'Apps manifest does not cover exactly the regular apps files.'
        return 1
    fi
    if ! (cd "$MOUNTPOINT" && "$BUSYBOX" sha256sum -c -s etc/diamond-apps.sha256); then
        fail 'Apps file checksum verification failed.'
        return 1
    fi
    for executable in dashboard mixos-target; do
        if [ ! -f "$MOUNTPOINT/opt/mixos/bin/$executable" ] ||
           [ ! -x "$MOUNTPOINT/opt/mixos/bin/$executable" ]; then
            fail "Apps release has no executable $executable."
            return 1
        fi
    done
}

main() {
    read_config || return 1
    if [ -e "$ROOT/etc/mixos/device-layout.json" ] || [ -L "$ROOT/etc/mixos/device-layout.json" ]; then
        "$BUSYBOX" timeout 15 "$ROOT/sbin/mixos-target" layout-check || {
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
    verify_uuid || return 1
    for directory in "$ROOT/run" "$ROOT/opt" "$MOUNTPOINT" "$TARGET"; do
        if [ -L "$directory" ] || { [ -e "$directory" ] && [ ! -d "$directory" ]; }; then
            fail "Apps mount path is linked or not a directory: $directory"
            return 1
        fi
    done
    "$BUSYBOX" mkdir -p "$MOUNTPOINT" "$TARGET" || return 1
    work=$("$BUSYBOX" mktemp -d "$ROOT/run/mixos-apps-check.XXXXXX") || return 1
    "$BUSYBOX" find "$MOUNTPOINT" -mindepth 1 -maxdepth 1 -print >"$work/existing" || return 1
    if [ -s "$work/existing" ]; then
        fail 'Apps staging mount point is not empty; its contents were preserved.'
        return 1
    fi
    "$BUSYBOX" mount -t ext4 -o ro,noload,nodev,nosuid "$device" "$MOUNTPOINT" || return 1
    mounted=1
    if ! is_readonly_mount "$MOUNTPOINT"; then
        fail 'The apps filesystem did not acquire the requested read-only mount restrictions.'
        return 1
    fi
    verify_release || return 1
    "$BUSYBOX" mount -o bind "$MOUNTPOINT/opt/mixos" "$TARGET" || return 1
    bound=1
    "$BUSYBOX" mount -o remount,bind,ro,nodev,nosuid "$MOUNTPOINT/opt/mixos" "$TARGET" || return 1
    if ! is_readonly_mount "$TARGET"; then
        fail 'The apps bind mount did not retain the requested read-only restrictions.'
        return 1
    fi
    complete=1
    log "Activated verified read-only apps release $release_id from $SELECTED."
}

main
