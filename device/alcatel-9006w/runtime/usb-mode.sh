#!/bin/sh
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
# Single Qualcomm USB-mode owner. Only the reserved gadgets and the dedicated
# public transfer image are touched. The independent diagnostic ACM gadget is retained.
set -u
BB=/bin/busybox
G=/sys/kernel/config/usb_gadget
ACM=$G/diamond-9006w
PC=$G/diamond-pc
PAD=$G/diamond-pad
RUN=/run
REQ=$RUN/diamond-usb-mode-request
PROCESSING=$RUN/diamond-usb-mode-processing
STATE=$RUN/diamond-usb-mode-state
ATTACH=$RUN/diamond-usb-attachment
ERROR=$RUN/diamond-usb-mode-error
PWR=/sys/class/power_supply/pm8916-usb/online
# Prefer cable presence where available. The charger can temporarily stop
# drawing current during a gadget change without losing VBUS.
[ ! -r "${PWR%/*}/present" ] || PWR=${PWR%/*}/present
DRIVERS=/opt/diamond/drivers
IMAGE_DIR=$RUN/diamond-data/system/usb-share
IMAGE=$IMAGE_DIR/public.img
LOCAL=$RUN/diamond-usb-share
PAD_HELPER=$DRIVERS/usr/bin/diamond-gamepad-usb
UDC=${1:-}
DEBUG_ALLOWED=${2:-none}
MODE=
PAD_PID=
PAD_RECOVERIES=0
POWERED=0
ATTACHED=0
TOKEN=0
configured=0
unconfigured=0
LOCAL_OWNED=0
umask 077

case "$UDC" in ''|*[!a-zA-Z0-9_.:-]*) exit 2;; esac
[ -d "/sys/class/udc/$UDC" ] && [ "$("$BB" cat "$ACM/UDC" 2>/dev/null)" = "$UDC" ] || exit 1
LINK=/sys/class/udc/$UDC/state

publish() { printf '%s\n' "$2" >"$1.tmp" && "$BB" mv "$1.tmp" "$1"; }
error() { printf '[usb-mode] %s\n' "$*" >&2; publish "$ERROR" "$*"; }
attr() { printf '%s\n' "$2" >"$1"; }
mounted_local() { "$BB" awk -v p="$LOCAL" '$5==p {f=1} END {exit !f}' /proc/self/mountinfo; }

image_in_use() {
    for path in /sys/block/loop*/loop/backing_file; do
        [ -r "$path" ] || continue
        case "$("$BB" cat "$path")" in *"/usb-share/public.img") return 0;; esac
    done
    return 1
}

detach_local() {
    if mounted_local; then
        [ "$LOCAL_OWNED" = 1 ] || return 1
        "$BB" umount "$LOCAL" || return 1
        LOCAL_OWNED=0
    fi
    # AUTOCLEAR can finish after umount returns. Never force another
    # namespace's loop off the disk or share a still-mounted image.
    retries=0
    while image_in_use; do
        if [ "$retries" -ge 15 ]; then
            echo '[usb-mode] Public transfer volume still in local use' >&2
            return 1
        fi
        "$BB" usleep 100000
        retries=$((retries+1))
    done
}
attach_local() {
    [ "$("$BB" cat "$RUN/diamond-storage-kind" 2>/dev/null)" = emmc ] || return 0
    [ -d "$IMAGE_DIR" ] && [ ! -L "$IMAGE_DIR" ] || return 0
    [ "$("$BB" stat -c '%u:%a' "$IMAGE_DIR" 2>/dev/null)" = 0:700 ] || return 1
    [ -f "$IMAGE" ] && [ ! -L "$IMAGE" ] || return 0
    [ "$("$BB" stat -c '%u:%a:%h:%s' "$IMAGE")" = 0:600:1:134217728 ] || return 1
    [ ! -L "$LOCAL" ] || return 1
    "$BB" mkdir -p "$LOCAL" || return 1
    if mounted_local; then [ "$LOCAL_OWNED" = 1 ]; return; fi
    # A failed switch must not allocate another loop over the same file.
    image_in_use && return 1
    # Read-only locally: the host is the only writer while PC mode is active.
    if "$BB" mount -t vfat -o loop,ro,nodev,nosuid,noexec,dmask=0022,fmask=0133 "$IMAGE" "$LOCAL"; then
        LOCAL_OWNED=1
    else
        error "Public USB share is not locally mounted"
    fi
}

prepare_image() {
    [ "$("$BB" cat "$RUN/diamond-storage-kind" 2>/dev/null)" = emmc ] || return 1
    [ -d "$RUN/diamond-data/system" ] && [ ! -L "$RUN/diamond-data/system" ] || return 1
    [ ! -L "$IMAGE_DIR" ] || return 1
    "$BB" mkdir -p "$IMAGE_DIR" || return 1
    [ "$("$BB" stat -c '%u:%a' "$IMAGE_DIR" 2>/dev/null)" = 0:700 ] || return 1
    [ ! -L "$IMAGE" ] || return 1
    if [ ! -e "$IMAGE" ]; then
        template=$DRIVERS/usr/share/diamond/usb-share.img.gz
        [ -f "$template" ] || return 1
        tmp=$("$BB" mktemp "$IMAGE_DIR/.new-XXXXXX") || return 1
        if ! "$BB" gzip -dc "$template" >"$tmp" ||
           [ "$("$BB" stat -c '%s' "$tmp")" != 134217728 ] ||
           ! "$BB" chmod 600 "$tmp" || ! "$BB" mv "$tmp" "$IMAGE"; then
            "$BB" rm -f "$tmp"; return 1
        fi
        "$BB" sync
        detach_local
        return
    fi
    [ -f "$IMAGE" ] && [ "$("$BB" stat -c '%u:%a:%h:%s' "$IMAGE")" = 0:600:1:134217728 ] || return 1
    # Older DIAMOND volumes predate the app folders. Provision missing
    # directories only while detached from both the UI and the computer.
    if mounted_local && [ -d "$LOCAL/android" ] && [ -d "$LOCAL/windows" ] && [ -d "$LOCAL/books" ]; then
        detach_local
        return
    fi
    detach_local || return 1
    setup=$IMAGE_DIR/setup
    [ ! -L "$setup" ] && "$BB" mkdir -p "$setup" || return 1
    if "$BB" mount -t vfat -o loop,rw,nodev,nosuid,noexec "$IMAGE" "$setup"; then
        for folder in android windows books; do
            [ -e "$setup/$folder" ] || "$BB" mkdir "$setup/$folder" ||
                echo "[usb-mode] Cannot create DIAMOND/$folder" >&2
        done
        "$BB" umount "$setup" || return 1
    fi
    detach_local
}

unbind_acm() {
    current=$("$BB" cat "$ACM/UDC" 2>/dev/null) || return 1
    case "$current" in '') return 0;; "$UDC") attr "$ACM/UDC" '';; *) return 1;; esac
}
stop_pc() {
    [ -d "$PC" ] || return 0
    current=$("$BB" cat "$PC/UDC" 2>/dev/null) || return 1
    case "$current" in '') ;; "$UDC") attr "$PC/UDC" '' || return 1;; *) return 1;; esac
    [ ! -e "$PC/functions/mass_storage.share/lun.0/file" ] ||
        attr "$PC/functions/mass_storage.share/lun.0/file" '' || return 1
    [ ! -L "$PC/configs/c.1/share" ] || "$BB" rm "$PC/configs/c.1/share" || return 1
    "$BB" rmdir "$PC/configs/c.1/strings/0x409" 2>/dev/null || :
    "$BB" rmdir "$PC/configs/c.1" 2>/dev/null || :
    "$BB" rmdir "$PC/functions/mass_storage.share" 2>/dev/null || :
    "$BB" rmdir "$PC/strings/0x409" 2>/dev/null || :
    "$BB" rmdir "$PC" || return 1
    "$BB" sync
}
start_pc() {
    prepare_image || return 1
    [ ! -e "$PC" ] || return 1
    "$BB" mkdir "$PC" || return 1
    attr "$PC/idVendor" 0x1209 && attr "$PC/idProduct" 0x0003 &&
    "$BB" mkdir -p "$PC/strings/0x409" "$PC/configs/c.1/strings/0x409" "$PC/functions/mass_storage.share" &&
    attr "$PC/strings/0x409/manufacturer" Diamond &&
    attr "$PC/strings/0x409/product" DIAMOND &&
    attr "$PC/strings/0x409/serialnumber" DIAMOND9006W &&
    attr "$PC/configs/c.1/strings/0x409/configuration" 'Public transfer volume' &&
    attr "$PC/configs/c.1/MaxPower" 500 &&
    attr "$PC/functions/mass_storage.share/lun.0/removable" 1 &&
    attr "$PC/functions/mass_storage.share/lun.0/ro" 0 &&
    attr "$PC/functions/mass_storage.share/lun.0/file" "$IMAGE" &&
    "$BB" ln -s "$PC/functions/mass_storage.share" "$PC/configs/c.1/share" &&
    attr "$PC/UDC" "$UDC"
}
. /sbin/diamond-usb-debug-mode

stop_pad() {
    if [ -n "$PAD_PID" ]; then
        kill "$PAD_PID" 2>/dev/null || :
        count=0
        while kill -0 "$PAD_PID" 2>/dev/null && [ "$count" -lt 30 ]; do
            "$BB" usleep 100000
            count=$((count+1))
        done
        if kill -0 "$PAD_PID" 2>/dev/null; then kill -KILL "$PAD_PID" 2>/dev/null || :; fi
        wait "$PAD_PID" 2>/dev/null || :
        PAD_PID=
    fi
    [ ! -d "$PAD" ] || "$PAD_HELPER" --clean || return 1
    "$BB" rm -f "$RUN/diamond-usb-touch-pad"
}
start_pad() {
    [ -x "$PAD_HELPER" ] && [ ! -d "$PAD" ] || return 1
    "$BB" rm -f "$RUN/diamond-usb-touch-pad"
    "$PAD_HELPER" "$1" "$UDC" DIAMOND9006W touch >>"$RUN/diagnostics/usb-gamepad.log" 2>&1 &
    PAD_PID=$!
    count=0
    while [ "$count" -lt 40 ]; do
        kill -0 "$PAD_PID" 2>/dev/null || return 1
        [ "$("$BB" cat "$PAD/UDC" 2>/dev/null)" = "$UDC" ] && return 0
        "$BB" usleep 100000
        count=$((count+1))
    done
    return 1
}
# A transient helper exit on the same cable must not expose another
# USB personality. Give the selected protocol a small retry budget.
recover_pad() {
    stopping_mode=$MODE
    while [ "$PAD_RECOVERIES" -lt 2 ]; do
        PAD_RECOVERIES=$((PAD_RECOVERIES+1))
        [ "$ATTACHED" = 1 ] || break
        printf '[usb-mode] gamepad exited; retry %s in %s mode\n' "$PAD_RECOVERIES" "$stopping_mode" >&2
        if stop_pad && disconnect_interval && start_pad "$stopping_mode"; then return 0; fi
    done
    error "USB gamepad unavailable after retry"
    standard || error "USB gamepad cleanup incomplete"
}
# This board's ChipIdea port is peripheral-only. PM8916 reports incoming
# power, while only a configured UDC proves a host selected a configuration.
# Keep the discovery ACM bound for a late host. Selecting Charge Only
# explicitly unbinds ACM and preserves the session until a real unplug.
automatic_mode() {
    if [ "$POWERED" = 0 ] && [ "$online" = 0 ]; then
        idle=standard
    elif [ "$POWERED" = 1 ] && [ "$online" = 1 ] && [ "$configured" -ge 2 ]; then
        idle=standard
    elif [ "$online" = 1 ] && [ "$link" = configured ]; then
        return 0
    else
        idle=charge
    fi
    if [ "$idle" = charge ] && [ "$ATTACHED" = 1 ]; then
        ATTACHED=0
        "$BB" rm -f "$ATTACH" "$REQ"
    fi
    if [ "$MODE" != "$idle" ]; then
        MODE=$idle
        publish "$STATE" "$MODE"
    fi
    if [ "$idle" = standard ] && [ "$POWERED" = 1 ] && [ "$ATTACHED" = 0 ] &&
       [ "$configured" -ge 2 ]; then
        publish "$ATTACH" "$TOKEN" && ATTACHED=1
    fi
}
# Give the host time to retire the previous device before reusing the
# same port with different descriptors. This applies to every personality.
disconnect_interval() { "$BB" usleep 350000; }
standard() {
    stop_debug && stop_pad && stop_pc || return 1
    current=$("$BB" cat "$ACM/UDC" 2>/dev/null) || return 1
    [ "$current" = "$UDC" ] || { [ -z "$current" ] && disconnect_interval && attr "$ACM/UDC" "$UDC"; } || return 1
    # Teardown can take seconds. Recheck both inputs before announcing a
    # fallback, including after a helper failure or a cable change.
    configured=0
    unconfigured=0
    PAD_RECOVERIES=0
    # Keep the same attachment through ACM enumeration. Publishing Charge
    # here on the first "addressed" sample would close a live settings menu.
    attempts=0
    while :; do
        online=$("$BB" cat "$PWR" 2>/dev/null || :)
        link=$("$BB" cat "$LINK" 2>/dev/null || :)
        [ "$ATTACHED" = 1 ] && [ "$online" = 1 ] || break
        if [ "$link" = configured ]; then configured=$((configured+1)); else configured=0; fi
        attempts=$((attempts+1))
        [ "$configured" -lt 2 ] && [ "$attempts" -lt 12 ] || break
        "$BB" usleep 200000
    done
    # A final single configured sample still needs confirmation by the loop.
    if [ "$configured" = 1 ]; then configured=0; link=unknown; fi
    automatic_mode
    attach_local || :
}
switch_mode() {
    requested=$1
    [ "$requested" != "$MODE" ] || return 0
    case "$requested" in standard|charge|pc|gip|hid|debug) ;; *) return 1;; esac
    if [ "$requested" = standard ]; then standard; return; fi
    [ "$ATTACHED" = 1 ] || return 1
    stop_debug && stop_pad && stop_pc && unbind_acm || return 1
    [ "$requested" = charge ] || disconnect_interval || return 1
    case "$requested" in
        charge) ;;
        debug) start_debug || return 1;;
        pc) start_pc || return 1;;
        gip|hid) start_pad "$requested" || return 1;;
    esac
    MODE=$requested
    PAD_RECOVERIES=0
    publish "$STATE" "$MODE"
}
shutdown_modes() {
    if stop_debug && stop_pad && stop_pc && detach_local; then
        current=$("$BB" cat "$ACM/UDC" 2>/dev/null || :)
        [ -n "$current" ] || attr "$ACM/UDC" "$UDC" || :
    else
        error "USB mode cleanup incomplete"
    fi
    "$BB" sync
    "$BB" rm -f "$ATTACH" "$REQ" "$PROCESSING" "$STATE" "$RUN/diamond-usb-debug-available"
}
trap 'shutdown_modes; exit 0' INT TERM HUP
[ "$DEBUG_ALLOWED" != debug ] || publish "$RUN/diamond-usb-debug-available" enabled
"$BB" rm -f "$ATTACH" "$REQ" "$PROCESSING" "$ERROR" "$STATE"
last=unknown
stable=0
local_checked=0
while [ ! -e "$RUN/diamond-shutdown" ]; do
    online=$("$BB" cat "$PWR" 2>/dev/null || :)
    case "$online" in
        0|1)
            if [ "$online" = "$last" ]; then stable=$((stable+1)); else stable=1;last=$online;fi
            # Require nine low samples over at least two seconds before
            # treating a power dip as unplug, even for an unbound gadget.
            required=2
            [ "$online" = 1 ] || required=9
            if [ "$stable" -ge "$required" ] && [ "$online" != "$POWERED" ]; then
                POWERED=$online
                if [ "$online" = 1 ]; then
                    TOKEN=$((TOKEN+1))
                else
                    ATTACHED=0
                    "$BB" rm -f "$ATTACH" "$REQ"
                    standard || error "Could not restore USB detection after cable removal"
                fi
            fi;;
        *) last=unknown;stable=0;;
    esac
    # Only the idle gadget participates in discovery. A host reset during a
    # mode change must never withdraw a live disk or restart the gamepad.
    if [ "$ATTACHED" = 0 ] || [ "$MODE" = standard ]; then
        link=$("$BB" cat "$LINK" 2>/dev/null || :)
        case "$online:$link" in
            1:configured)
                [ "$configured" -ge 2 ] || configured=$((configured+1))
                unconfigured=0;;
            1:suspended)
                configured=0; unconfigured=0;;
            1:*)
                configured=0
                [ "$unconfigured" -ge 9 ] || unconfigured=$((unconfigured+1));;
            *) configured=0; unconfigured=0;;
        esac
        # A computer passes through addressed/powered before configured.
        # Avoid flashing Charge Only during this initial enumeration.
        if [ "$ATTACHED" = 0 ] || [ "$unconfigured" -ge 9 ]; then
            if [ "$online" = 1 ] && { [ "$stable" -ge 3 ] || [ "$configured" -ge 2 ]; }; then
                automatic_mode
            elif [ "$POWERED" = 0 ] && [ "$online" = 0 ]; then
                automatic_mode
            fi
        fi
    fi
    if [ -n "$DEBUG_PID" ] && ! kill -0 "$DEBUG_PID" 2>/dev/null; then
        error "USB Debug service stopped"
        standard || error "USB Debug cleanup incomplete"
    fi
    if [ -n "$PAD_PID" ] && ! kill -0 "$PAD_PID" 2>/dev/null; then
        recover_pad
    fi
    if [ -f "$REQ" ] && [ ! -L "$REQ" ] &&
       { [ "$ATTACHED" = 0 ] || [ "$online" = 1 ]; } &&
       { [ "$MODE" != standard ] || [ "$unconfigured" = 0 ] || [ "$unconfigured" -ge 3 ] || [ "$ATTACHED" = 0 ]; } &&
       "$BB" mv -f "$REQ" "$PROCESSING"; then
        request=
        [ ! -L "$PROCESSING" ] && request=$("$BB" cat "$PROCESSING")
        "$BB" rm -f "$PROCESSING" "$ERROR"
        # Bind a mode request to the physical attachment that opened the modal.
        # A delayed UI write must not change the next cable's gadget mode.
        request_token=${request%% *}
        requested=${request#* }
        # A tap from an open menu can arrive during the unplug debounce.
        # Manual Charge Only keeps its token even with the UDC unbound.
        if [ "$ATTACHED" = 1 ] && [ "$request_token" = "$TOKEN" ] &&
           [ "$online" = 1 ] && { [ "$MODE" != standard ] || [ "$link" = configured ]; }; then
            if ! switch_mode "$requested"; then
                error "USB mode $requested unavailable"
                standard || error "USB mode cleanup incomplete"
            fi
        fi
    fi
    # The USB console can start before the persistent storage service.
    if [ "$local_checked" = 0 ] && { [ "$MODE" = standard ] || [ "$ATTACHED" = 0 ]; } &&
       [ "$("$BB" cat "$RUN/diamond-storage-kind" 2>/dev/null)" = emmc ]; then
        local_checked=1
        attach_local || error "Public USB share unavailable"
    fi
    # Avoid overflowing the shell counter on an indefinitely attached cable.
    [ "$stable" -lt 9 ] || stable=9
    "$BB" usleep 250000
done
shutdown_modes
