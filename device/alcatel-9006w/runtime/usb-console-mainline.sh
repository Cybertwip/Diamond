#!/bin/sh
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
# Linux 6.12 MSM8916 exposes ChipIdea UDC + configfs instead of android_usb.
# Configure one local ACM port, then share the proven RDWR/setsid console.
# Neither this adapter nor the console requests a reboot or accesses storage.

BUSYBOX=${DIAMOND_BUSYBOX:-/bin/busybox}
SYSFS=${DIAMOND_SYSFS_ROOT:-/sys}
CONFIGFS="$SYSFS/kernel/config"
GADGET="$CONFIGFS/usb_gadget/diamond-9006w"
CONSOLE=${DIAMOND_USB_CONSOLE_HELPER:-/sbin/diamond-usb-console}
# Deferred suppliers can become available only after the kernel's module
# fallback timeout. Keep this background supervisor alive beyond that window.
WAIT_ATTEMPTS=${DIAMOND_USB_UDC_WAIT:-60}
UPTIME_PATH=${DIAMOND_USB_UPTIME_PATH:-/proc/uptime}
mode=serve
touched=0
console_pid=
mode_pid=

log() { printf '[usb-console-mainline] %s\n' "$*"; }
fail() { log "$*"; return 1; }

monotonic_seconds() {
    [ -r "$UPTIME_PATH" ] || return 1
    IFS=' ' read -r wait_uptime wait_idle <"$UPTIME_PATH" || return 1
    wait_uptime=${wait_uptime%%.*}
    case "$wait_uptime" in ''|*[!0-9]*) return 1 ;; esac
    # /proc/uptime has no leading zeroes. Reject noncanonical test/override
    # input rather than handing an octal-looking number to shell arithmetic.
    case "$wait_uptime" in 0?*) return 1 ;; esac
    printf '%s\n' "$wait_uptime"
}

wait_duration() {
    wait_now=$(monotonic_seconds) || wait_now=
    if [ -n "$wait_started" ] && [ -n "$wait_now" ] &&
       [ "$wait_now" -ge "$wait_started" ]; then
        printf '%ss elapsed (%s polling waits)' "$((wait_now - wait_started))" "$attempt"
    else
        printf '%s polling waits; elapsed time unavailable' "$attempt"
    fi
}

case "${1:-}" in
    '') ;;
    --configure-only) mode=configure ;;
    --mode-owner) mode=owner ;;
    *) printf 'Usage: %s [--configure-only|--mode-owner]\n' "$0" >&2; exit 2 ;;
esac
if [ "$#" -gt 1 ]; then
    printf 'Usage: %s [--configure-only|--mode-owner]\n' "$0" >&2
    exit 2
fi
case "${DIAMOND_USB_CONSOLE:-on}" in
    off|0|disabled) log 'Disabled explicitly; USB configuration was left unchanged.'; exit 0 ;;
esac
case "$WAIT_ATTEMPTS" in
    [0-9]|[1-5][0-9]|60) ;;
    *) fail 'DIAMOND_USB_UDC_WAIT must be an integer from 0 to 60.'; exit 1 ;;
esac

cleanup() {
    status=$?
    if [ "$status" -ne 0 ] && [ "$touched" -eq 1 ]; then
        # Unbind only our gadget, including when tty creation/supervision
        # fails after successful setup. Leave other gadgets untouched.
        printf '\n' >"$GADGET/UDC" 2>/dev/null || true
        log 'USB console setup stopped; the configfs gadget was unbound.'
    fi
}
stop() {
    if [ -n "$mode_pid" ]; then
        kill "$mode_pid" 2>/dev/null || true
        wait "$mode_pid" 2>/dev/null || true
    fi
    if [ -n "$console_pid" ]; then
        kill "$console_pid" 2>/dev/null || true
    fi
    exit "$1"
}
trap cleanup 0
trap 'stop 130' INT
trap 'stop 143' TERM
trap 'stop 129' HUP

has_compatible() {
    [ -f "$1" ] &&
        "$BUSYBOX" tr '\000' '\n' <"$1" | "$BUSYBOX" grep -qx "$2"
}

# A UDC's generated ci_hdrc child does not necessarily own an OF node. Walk
# its real device ancestry to find the parent actually matched by the upstream
# ci_hdrc_msm driver. Never select the first arbitrary UDC in /sys/class/udc.
is_msm_udc() (
    parent=$("$BUSYBOX" readlink -f "$1/device") || exit 1
    case "$parent" in "$SYSFS"/devices/*) ;; *) exit 1 ;; esac
    depth=0
    while [ "$depth" -lt 8 ]; do
        if has_compatible "$parent/of_node/compatible" 'qcom,ci-hdrc'; then
            exit 0
        fi
        parent=${parent%/*}
        case "$parent" in "$SYSFS"/devices/*) ;; *) break ;; esac
        depth=$((depth + 1))
    done
    exit 1
)

select_udc() {
    count=0
    SELECTED_UDC=
    for entry in "$SYSFS"/class/udc/*; do
        [ -d "$entry" ] || continue
        if is_msm_udc "$entry"; then
            count=$((count + 1))
            SELECTED_UDC=${entry##*/}
        fi
    done
    if [ "$count" -gt 1 ]; then
        fail 'Multiple Qualcomm ChipIdea UDCs match; no controller was selected.'
        return 2
    fi
    [ "$count" -eq 1 ]
}

write_attribute() {
    if [ ! -f "$GADGET/$1" ]; then
        fail "Required configfs attribute is missing: $GADGET/$1"
        return 1
    fi
    if ! printf '%s\n' "$2" >"$GADGET/$1"; then
        fail "Could not write configfs USB attribute $1."
        return 1
    fi
}

validate_existing_gadget() {
    # Our reserved gadget may be configured again, but never silently remove
    # someone else's function/configuration or attach an unexpected interface.
    [ -d "$GADGET" ] || return 0
    for entry in "$GADGET"/functions/*; do
        [ -e "$entry" ] || [ -L "$entry" ] || continue
        if [ "$entry" != "$GADGET/functions/acm.usb0" ] || [ -L "$entry" ]; then
            fail "Unexpected function in the console gadget: $entry"
            return 1
        fi
    done
    for entry in "$GADGET"/configs/*; do
        [ -e "$entry" ] || [ -L "$entry" ] || continue
        if [ "$entry" != "$GADGET/configs/c.1" ] || [ -L "$entry" ]; then
            fail "Unexpected configuration in the console gadget: $entry"
            return 1
        fi
    done
    for entry in "$GADGET"/configs/c.1/*; do
        [ -e "$entry" ] || [ -L "$entry" ] || continue
        if [ -L "$entry" ]; then
            linked=$("$BUSYBOX" readlink -f "$entry") || return 1
            if [ "$entry" != "$GADGET/configs/c.1/acm.usb0" ] ||
               [ "$linked" != "$GADGET/functions/acm.usb0" ]; then
                fail "Unexpected function link in the console gadget: $entry"
                return 1
            fi
        fi
    done
    bound=$("$BUSYBOX" cat "$GADGET/UDC") || return 1
    if [ -n "$bound" ] && [ "$bound" != "$SELECTED_UDC" ]; then
        fail "The existing console gadget is bound to a different UDC: $bound"
        return 1
    fi
}

configure() {
    if ! has_compatible "$SYSFS/firmware/devicetree/base/compatible" 'qcom,msm8916'; then
        fail 'Mainline console requires the live device-tree token qcom,msm8916.'
        return 1
    fi
    attempt=0
    wait_started=$(monotonic_seconds) || wait_started=
    while true; do
        select_udc
        selected_status=$?
        if [ "$selected_status" -eq 0 ]; then
            log "Found Qualcomm ChipIdea UDC $SELECTED_UDC after $(wait_duration)."
            break
        fi
        [ "$selected_status" -eq 2 ] && return 1
        if [ "$attempt" -ge "$WAIT_ATTEMPTS" ]; then
            fail "No Qualcomm ChipIdea UDC was found after $(wait_duration); inspect the USB controller/PHY kernel drivers and board DT."
            return 1
        fi
        if [ "$attempt" -eq 0 ]; then
            log "Waiting up to ${WAIT_ATTEMPTS}s for the Qualcomm ChipIdea USB controller and its suppliers."
        fi
        attempt=$((attempt + 1))
        "$BUSYBOX" sleep 1
    done
    if [ "$mode" = serve ] && [ ! -r "$CONSOLE" ]; then
        fail "The shared console helper is missing: $CONSOLE"
        return 1
    fi
    if [ ! -d "$CONFIGFS/usb_gadget" ]; then
        "$BUSYBOX" mkdir -p "$CONFIGFS" || return 1
        "$BUSYBOX" mount -t configfs none "$CONFIGFS" || return 1
    fi
    if [ ! -d "$CONFIGFS/usb_gadget" ]; then
        fail 'The kernel did not expose configfs usb_gadget; enable USB_CONFIGFS and USB_CONFIGFS_ACM.'
        return 1
    fi
    for other in "$CONFIGFS"/usb_gadget/*; do
        [ "$other" = "$GADGET" ] && continue
        [ -f "$other/UDC" ] || continue
        if [ "$("$BUSYBOX" cat "$other/UDC")" = "$SELECTED_UDC" ]; then
            fail "The selected UDC is already owned by another gadget: $other"
            return 1
        fi
    done
    validate_existing_gadget || return 1
    "$BUSYBOX" mkdir -p "$GADGET" || return 1
    touched=1
    bound=$("$BUSYBOX" cat "$GADGET/UDC") || return 1
    if [ -n "$bound" ]; then
        write_attribute UDC '' || return 1
    fi
    write_attribute idVendor 0x18d1 || return 1
    write_attribute idProduct 0x0001 || return 1
    write_attribute bcdUSB 0x0200 || return 1
    write_attribute bcdDevice 0x0100 || return 1
    write_attribute bDeviceClass 0 || return 1
    write_attribute bDeviceSubClass 0 || return 1
    write_attribute bDeviceProtocol 0 || return 1
    "$BUSYBOX" mkdir -p "$GADGET/strings/0x409" \
        "$GADGET/configs/c.1/strings/0x409" "$GADGET/functions/acm.usb0" || return 1
    write_attribute strings/0x409/manufacturer Diamond || return 1
    write_attribute strings/0x409/product 'Diamond 9006W diagnostic' || return 1
    write_attribute configs/c.1/strings/0x409/configuration 'USB diagnostic console' || return 1
    write_attribute configs/c.1/bmAttributes 0x80 || return 1
    # Request a USB2 configuration budget. The charger receives 500mA only
    # after the host selects this configuration; reset/suspend/disconnect
    # callbacks reduce it to 100/2/0mA and the board policy rounds down.
    write_attribute configs/c.1/MaxPower 500 || return 1
    # f_acm reports the actual allocated gserial port. An earlier consumer can
    # take port zero; refuse to offer a shell on a tty belonging to that gadget.
    port=$("$BUSYBOX" cat "$GADGET/functions/acm.usb0/port_num") || return 1
    if [ "$port" != 0 ]; then
        fail "The ACM function received ttyGS$port; ttyGS0 is unavailable for this console."
        return 1
    fi
    if [ ! -L "$GADGET/configs/c.1/acm.usb0" ]; then
        "$BUSYBOX" ln -s "$GADGET/functions/acm.usb0" "$GADGET/configs/c.1/acm.usb0" || return 1
    fi
    write_attribute UDC "$SELECTED_UDC" || return 1
    log "Bound one CDC ACM port on $SELECTED_UDC as 18d1:0001 (Diamond 9006W diagnostic)."
}

configure || exit 1
if [ "$mode" = configure ]; then exit 0; fi
# The integrated path never starts the ttyGS0 reader. Keep its ACM function
# allocated so the separate Debug function cannot turn into that console.
if [ "$mode" = owner ]; then
    if [ "$SYSFS" = /sys ] && [ -x /sbin/diamond-usb-mode ]; then
        debug_policy=owner
        [ ! -f /etc/diamond-application-runtime ] || debug_policy=debug
        exec /bin/sh /sbin/diamond-usb-mode "$SELECTED_UDC" "$debug_policy" >>/run/diagnostics/usb-mode.log 2>&1
    fi
    exit 1
fi

# The shared helper creates ttyGS0 from the running kernel's sysfs major/minor,
# retains its open RDWR descriptor, and starts a shell with setsid -c. It never
# requests target-side stty 115200 (unsupported by the legacy gserial path).
"$BUSYBOX" sh "$CONSOLE" --serve-only &
console_pid=$!
# Only the real board uses the mode supervisor, not configfs fixtures.
if [ "$SYSFS" = /sys ] && [ -x /sbin/diamond-usb-mode ]; then
    # Explicit recovery may expose an unauthenticated ttyGS0 shell. Never
    # offer the paired developer service for the same boot.
    /bin/sh /sbin/diamond-usb-mode "$SELECTED_UDC" none >>/run/diagnostics/usb-mode.log 2>&1 &
    mode_pid=$!
fi
wait "$console_pid"
status=$?
console_pid=
if [ -n "$mode_pid" ]; then
    kill "$mode_pid" 2>/dev/null || true
    wait "$mode_pid" 2>/dev/null || true
fi
exit "$status"
