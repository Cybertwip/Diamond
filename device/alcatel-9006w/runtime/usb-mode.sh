#!/bin/sh
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
# Single Qualcomm USB-mode owner. Only the reserved gadgets and the SD card selected
# by the removable storage service are used. The independent diagnostic ACM gadget is retained.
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
IDLE=$RUN/diamond-usb-idle
PWR=/sys/class/power_supply/pm8916-usb/online
# Prefer cable presence where available. The charger can temporarily stop
# drawing current during a gadget change without losing VBUS.
power_state() {
    "$BB" cat "${PWR%/*}/present" 2>/dev/null || "$BB" cat "$PWR" 2>/dev/null || :
}
DRIVERS=/opt/diamond/drivers
EXPORT=$RUN/diamond-sd-export
EXPORTED=$RUN/diamond-sd-export-ready
PAD_HELPER=$DRIVERS/usr/bin/diamond-gamepad-usb
UDC=${1:-}
DEBUG_ALLOWED=${2:-none}
MODE=
VAULT=/opt/diamond/runtime/usr/bin/diamond-vault
VAULT_TRIED=0
PAD_PID=
PAD_RECOVERIES=0
POWERED=0
ATTACHED=0
TOKEN=0
configured=0
unconfigured=0
umask 077

case "$UDC" in ''|*[!a-zA-Z0-9_.:-]*) exit 2;; esac
[ -d "/sys/class/udc/$UDC" ] && [ "$("$BB" cat "$ACM/UDC" 2>/dev/null)" = "$UDC" ] || exit 1
LINK=/sys/class/udc/$UDC/state

publish() { printf '%s\n' "$2" >"$1.tmp" && "$BB" mv "$1.tmp" "$1"; }
# USB Debug changes the very configuration being diagnosed. Retain the
# latest non-debug policy so switching to Debug doesn't hide a lost budget.
sample_power() {
    [ -n "$MODE" ] && [ "$MODE" != debug ] && [ "$online" = 1 ] || return 0
    battery=/sys/class/power_supply/pm8916-battery
    [ -r "$battery/device/charging_policy" ] || return 0
    IFS= read -r policy <"$battery/device/charging_policy" || return 0
    IFS= read -r status <"$battery/status" || return 0
    publish "$RUN/diamond-previous-power" "mode=$MODE battery=$status $policy"
}
error() { printf '[usb-mode] %s\n' "$*" >&2; publish "$ERROR" "$*"; }
attr() { printf '%s\n' "$2" >"$1"; }
# The card service owns mount/unmount, validates the block device and
# writes the LUN itself. Never take a backing path from the dashboard.
export_card() {
    "$BB" rm -f "$EXPORTED"
    publish "$EXPORT" "$TOKEN" || return 1
    tries=0
    while [ "$tries" -lt 30 ]; do
        grant=$("$BB" cat "$EXPORTED" 2>/dev/null || :)
        [ "$grant" != busy ] || return 1
        if [ "$grant" = "$TOKEN" ]; then
            [ -n "$("$BB" cat "$PC/functions/mass_storage.share/lun.0/file" 2>/dev/null)" ]
            return
        fi
        tries=$((tries+1))
        "$BB" usleep 100000
    done
    return 1
}

unbind_acm() {
    current=$("$BB" cat "$ACM/UDC" 2>/dev/null) || return 1
    case "$current" in '') return 0;; "$UDC") attr "$ACM/UDC" '';; *) return 1;; esac
}
stop_pc() {
    "$BB" rm -f "$EXPORT"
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
    [ -f "$RUN/diamond-sd-ready" ] || return 1
    [ ! -e "$PC" ] || return 1
    "$BB" mkdir "$PC" || return 1
    attr "$PC/idVendor" 0x1209 && attr "$PC/idProduct" 0x0003 &&
    "$BB" mkdir -p "$PC/strings/0x409" "$PC/configs/c.1/strings/0x409" "$PC/functions/mass_storage.share" &&
    attr "$PC/strings/0x409/manufacturer" Diamond &&
    attr "$PC/strings/0x409/product" DIAMOND &&
    attr "$PC/strings/0x409/serialnumber" DIAMOND9006W &&
    attr "$PC/configs/c.1/strings/0x409/configuration" 'DIAMOND SD card' &&
    attr "$PC/configs/c.1/MaxPower" 500 &&
    attr "$PC/functions/mass_storage.share/lun.0/removable" 1 &&
    attr "$PC/functions/mass_storage.share/lun.0/ro" 0 &&
    export_card &&
    [ "$(power_state)" = 1 ] &&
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
# explicitly keeps the host's power negotiation on normal console-free boots.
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
        TOKEN=$((TOKEN+1))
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
stop_vault() {
    VAULT_TRIED=0
    [ ! -d "$G/diamond-vault" ] || "$VAULT" --unbind
}
# Only the integrated idle gadget can yield the controller. Recovery
# sessions with a console and explicitly selected modes never participate.
vault_discovery() {
    [ "$DEBUG_ALLOWED" != none ] && [ "$MODE" = standard ] || return 0
    if [ ! -f "$RUN/diamond-vault-ready" ]; then
        if [ -d "$G/diamond-vault" ]; then
            stop_vault && disconnect_interval && attr "$ACM/UDC" "$UDC" || return 1
        fi
        VAULT_TRIED=0
        return 0
    fi
    [ "$VAULT_TRIED" = 0 ] && [ -x "$VAULT" ] || return 0
    VAULT_TRIED=1
    unbind_acm && disconnect_interval || return 1
    if ! "$VAULT" --bind "$UDC"; then
        attr "$ACM/UDC" "$UDC" || return 1
        error "Vault HID unavailable"
    fi
    configured=0
    unconfigured=0
}
standard() {
    stop_vault || return 1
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
        online=$(power_state)
        link=$("$BB" cat "$LINK" 2>/dev/null || :)
        [ "$ATTACHED" = 1 ] && [ "$online" = 1 ] || break
        case "$link" in
            configured) configured=$((configured+1));;
            suspended) if [ "$configured" -gt 0 ]; then configured=2; fi;;
            *) configured=0;;
        esac
        attempts=$((attempts+1))
        [ "$configured" -lt 2 ] && [ "$attempts" -lt 12 ] || break
        "$BB" usleep 200000
    done
    # A final single configured sample still needs confirmation by the loop.
    if [ "$configured" = 1 ]; then configured=0; link=unknown; fi
    automatic_mode
    return 0
}
switch_mode() {
    requested=$1
    [ "$requested" != "$MODE" ] || return 0
    case "$requested" in standard|charge|pc|gip|hid|debug) ;; *) return 1;; esac
    if [ "$requested" = standard ]; then standard; return; fi
    [ "$ATTACHED" = 1 ] || return 1
    # Unbinding all functions withdraws the host's current allowance. On
    # normal boots ttyGS0 has no reader, shell, storage or debug protocol.
    # Keep that discovery configuration for power, including after PC mode.
    # Recovery boots with a real console must still disconnect it.
    stop_vault || return 1
    if [ "$requested" = charge ] && [ "$DEBUG_ALLOWED" != none ]; then
        stop_debug && stop_pad && stop_pc || return 1
        current=$("$BB" cat "$ACM/UDC" 2>/dev/null) || return 1
        [ "$current" = "$UDC" ] || { [ -z "$current" ] && disconnect_interval && attr "$ACM/UDC" "$UDC"; } || return 1
        MODE=charge
        PAD_RECOVERIES=0
        publish "$STATE" "$MODE"
        return
    fi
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
    if stop_vault && stop_debug && stop_pad && stop_pc; then
        current=$("$BB" cat "$ACM/UDC" 2>/dev/null || :)
        [ -n "$current" ] || attr "$ACM/UDC" "$UDC" || :
    else
        error "USB mode cleanup incomplete"
    fi
    "$BB" sync
    "$BB" rm -f "$ATTACH" "$REQ" "$PROCESSING" "$STATE" "$RUN/diamond-usb-debug-available" "$DEBUG_RUN/persistent"
}
trap 'shutdown_modes; exit 0' INT TERM HUP
if [ "$DEBUG_ALLOWED" = debug ]; then
    publish "$RUN/diamond-usb-debug-available" enabled
    # Restore an existing Games store without binding ACM or starting the
    # debug service. Require the same verified ext4 mount as a fresh deploy.
    if debug_dir "$DEBUG_RUN" 700; then
        "$BB" rm -f "$DEBUG_RUN/persistent"
        if [ -d "$DEBUG_STORE/apps" ]; then debug_prepare_store || :; fi
    fi
fi
"$BB" rm -f "$ATTACH" "$REQ" "$PROCESSING" "$ERROR" "$STATE" "$IDLE"
last=unknown
stable=0
sample_in=0
while [ ! -e "$RUN/diamond-shutdown" ]; do
    online=$(power_state)
    if [ "$sample_in" = 0 ]; then
        sample_power
        sample_in=8
    fi
    sample_in=$((sample_in-1))
    # A short unplug can retain PMIC power through the debounce interval.
    # A disconnected discovery controller plus absent VBUS can immediately
    # retire the menu. Active storage and gamepad still use the full delay.
    if [ "$MODE" = standard ] && [ "$ATTACHED" = 1 ] && [ "$online" = 0 ] &&
       [ "$("$BB" cat "$LINK" 2>/dev/null)" = "not attached" ]; then
        ATTACHED=0
        TOKEN=$((TOKEN+1))
        "$BB" rm -f "$ATTACH" "$REQ"
    fi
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
    vault_discovery || error "Could not restore USB detection"
    # Only the idle gadget participates in discovery. A host reset during a
    # mode change must never withdraw a live disk or restart the gamepad.
    if [ "$ATTACHED" = 0 ] || [ "$MODE" = standard ]; then
        link=$("$BB" cat "$LINK" 2>/dev/null || :)
        case "$online:$link" in
            1:configured)
                [ "$configured" -ge 2 ] || configured=$((configured+1))
                unconfigured=0;;
            1:suspended)
                # A host may suspend ACM immediately after configuring it.
                if [ "$configured" -gt 0 ]; then configured=2; fi
                unconfigured=0;;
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
           [ "$online" = 1 ] && { [ "$MODE" != standard ] || { [ "$link" = configured ] || [ "$link" = suspended ]; }; }; then
            sample_power
            if ! switch_mode "$requested"; then
                if [ "$requested" = pc ]; then
                    error "The SD card is unavailable or still saving files."
                else
                    error "USB mode $requested unavailable"
                fi
                standard || error "USB mode cleanup incomplete"
            fi
        fi
    fi
    # The shared dashboard waits through enumeration. Release only our
    # unused discovery ACM, never an attached host, Vault or a console.
    # The existing debounced unplug path rebinds it via standard().
    if [ -f "$IDLE" ]; then
        observation=$("$BB" cat "$IDLE" 2>/dev/null || :)
        "$BB" rm -f "$IDLE"
        if [ "$observation" = unattached ] && [ "$DEBUG_ALLOWED" != none ] &&
           [ "$MODE" = charge ] && [ "$ATTACHED" = 0 ] && [ "$POWERED" = 1 ] &&
           [ "$stable" -ge 9 ] && [ ! -d "$G/diamond-vault" ] &&
           [ "$(power_state)" = 1 ] && [ "$("$BB" cat "$LINK" 2>/dev/null)" = "not attached" ]; then
            unbind_acm || error "Could not release idle USB discovery"
        fi
    fi
    if [ "$MODE" = pc ]; then
        if [ "$("$BB" cat "$EXPORTED" 2>/dev/null || :)" != "$TOKEN" ]; then
            error "SD card removed during PC mode"
            standard || error "USB storage cleanup incomplete"
        elif medium=$("$BB" cat "$PC/functions/mass_storage.share/lun.0/file" 2>/dev/null) && [ -z "$medium" ]; then
            # Host ejected the LUN. Restore the library and power negotiation
            # even when the cable remains attached.
            standard || error "USB storage cleanup incomplete"
        fi
    fi
    # Avoid overflowing the shell counter on an indefinitely attached cable.
    [ "$stable" -lt 9 ] || stable=9
    "$BB" usleep 250000
done
shutdown_modes
