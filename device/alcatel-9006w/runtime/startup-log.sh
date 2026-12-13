#!/bin/sh
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
# Finite, read-only startup snapshots for the mainline Alcatel runtime. The
# existing kernel console backend decides whether printk is persisted. This
# helper never opens storage, configures USB, or requests a restart.

BUSYBOX=${DIAMOND_BUSYBOX:-/bin/busybox}
SYSFS=${DIAMOND_SYSFS_ROOT:-/sys}
RUNROOT=${DIAMOND_RUN_ROOT:-/run}
DEVROOT=${DIAMOND_DEV_ROOT:-/dev}
ETCROOT=${DIAMOND_ETC_ROOT:-/etc}
PROCROOT=${DIAMOND_PROC_ROOT:-/proc}
KMSG="$DEVROOT/kmsg"

[ "$#" -eq 0 ] || exit 2
[ "$("$BUSYBOX" head -c 16 "$ETCROOT/diamond-usb-stack" 2>/dev/null)" = configfs ] || exit 0
if ! "$BUSYBOX" head -c 256 "$SYSFS/firmware/devicetree/base/compatible" 2>/dev/null |
     "$BUSYBOX" tr '\000' '\n' | "$BUSYBOX" grep -qx 'alcatel,9006w'; then
    exit 0
fi
[ ! -L "$KMSG" ] || exit 0
"$BUSYBOX" test -c "$KMSG" || exit 0
[ "$("$BUSYBOX" stat -c '%t:%T' "$KMSG" 2>/dev/null)" = '1:b' ] || exit 0

# Retain one open description for the whole helper. /dev/kmsg rate limiting
# remains in force; reopening once per record would bypass its per-open state.
exec 9>>"$KMSG" || exit 0

# At most 160 input bytes become at most 640 printable ASCII bytes. No record
# can reach Linux's 1024-byte /dev/kmsg write limit, including the fixed prefix.
# Newlines/control bytes are escaped rather than becoming extra printk records.
escaped_fragment() {
    "$BUSYBOX" head -c 160 |
        "$BUSYBOX" od -An -v -tu1 |
        "$BUSYBOX" awk '{
            for (i = 1; i <= NF; i++) {
                n = $i + 0
                if (n == 92) printf "\\\\"
                else if (n >= 32 && n <= 126) printf "%c", n
                else printf "\\x%02x", n
            }
        }'
}

record() {
    fragment=$(escaped_fragment)
    # The standalone printf applet flushes this short, single record once.
    # All dynamic data is already escaped; labels and checkpoint are internal.
    "$BUSYBOX" printf '%s\n' "<6>diamond-userspace checkpoint=$checkpoint $1: $fragment" >&9
}

attribute() {
    if [ -f "$1" ]; then
        "$BUSYBOX" head -c "$2" "$1" 2>/dev/null || printf '[read-failed]'
    else
        printf '[missing]'
    fi
}

log_tail() {
    if [ ! -f "$1" ] || [ -L "$1" ]; then
        printf '[missing or not a regular runtime log]'
        return
    fi
    # head also bounds a file that grows while tail is reading it. The record
    # label explicitly identifies this as a fragment, never a complete log.
    "$BUSYBOX" tail -c 160 "$1" 2>/dev/null | "$BUSYBOX" head -c 160
}

udc_snapshot() {
    count=0
    first=
    for entry in "$SYSFS"/class/udc/*; do
        [ -d "$entry" ] || continue
        count=$((count + 1))
        [ -n "$first" ] || first=$entry
        [ "$count" -lt 5 ] || break
    done
    printf 'count=%s(capped at 5)' "$count"
    [ -n "$first" ] || return
    printf ' first=%s state=' "${first##*/}"
    attribute "$first/state" 24
    printf ' speed='
    attribute "$first/current_speed" 16
    printf ' function='
    attribute "$first/function" 32
}

extcon_snapshot() {
    count=0
    first=
    for entry in "$SYSFS"/class/extcon/*; do
        [ -d "$entry" ] || continue
        count=$((count + 1))
        [ -n "$first" ] || first=$entry
        [ "$count" -lt 5 ] || break
    done
    printf 'count=%s(capped at 5)' "$count"
    [ -n "$first" ] || return
    printf ' first=%s name=' "${first##*/}"
    attribute "$first/name" 32
    printf ' state='
    # The extcon state attribute reports USB=0/1 and USB-HOST=0/1, including
    # VBUS detection. Read it only; never synthesize a cable state.
    attribute "$first/state" 64
}

binding_snapshot() {
    if [ -f "$RUNROOT/diamond-ui-ready" ]; then
        printf 'ui-ready=present'
    else
        printf 'ui-ready=absent'
    fi
    printf ' fb0.dev='
    attribute "$SYSFS/class/graphics/fb0/dev" 16
    if [ -L "$DEVROOT/fb0" ]; then
        printf ' fb0.node=symlink'
    elif [ -c "$DEVROOT/fb0" ]; then
        printf ' fb0.node=character'
    elif [ -e "$DEVROOT/fb0" ]; then
        printf ' fb0.node=other'
    else
        printf ' fb0.node=missing'
    fi
    printf ' configfs.UDC='
    attribute "$SYSFS/kernel/config/usb_gadget/diamond-9006w/UDC" 32
    printf ' ttyGS0.dev='
    attribute "$SYSFS/class/tty/ttyGS0/dev" 24
}

driver_name() {
    link=$("$BUSYBOX" readlink "$1/driver" 2>/dev/null) || link='[missing]'
    printf '%s' "${link##*/}"
}

supplier_snapshot() {
    controller="$SYSFS/bus/platform/devices/78d9000.usb"
    phy="$SYSFS/bus/ulpi/devices/ci_hdrc.0.ulpi"
    printf 'controller.driver='
    driver_name "$controller"
    printf ' runtime='
    attribute "$controller/power/runtime_status" 16
    printf ' ULPI.driver='
    driver_name "$phy"
    printf ' runtime='
    phy_runtime=$(attribute "$phy/power/runtime_status" 16)
    printf '%s' "$phy_runtime"
    [ "$phy_runtime" != unsupported ] || printf ' (runtime-PM disabled)'
}

boot_keys_snapshot() {
    printf 'ready='
    attribute "$SYSFS/kernel/diamond_edl/ready" 32
    printf ' method='
    attribute "$SYSFS/kernel/diamond_edl/method" 32
    printf ' log-tail='
    log_tail "$RUNROOT/diagnostics/boot-keys.log" | "$BUSYBOX" head -c 72
}

audio_snapshot() {
    printf 'cards='
    attribute "$PROCROOT/asound/cards" 64
    printf ' status='
    attribute "$RUNROOT/diamond-audio/status.json" 80
}

checkpoint=0
delay_total=0
# Three checkpoints, ten records each; the gaps exceed printk's default
# five-second rate-limit interval. PID 1 launches this helper in the background.
for delay in 2 8 55; do
    "$BUSYBOX" sleep "$delay" || exit 0
    checkpoint=$((checkpoint + 1))
    delay_total=$((delay_total + delay))
    {
        printf 'startup snapshot; scheduled-delay=%ss uptime=' "$delay_total"
        attribute "$PROCROOT/uptime" 32
    } | record 'stage (first 160B; truncated if longer)'
    log_tail "$RUNROOT/diagnostics/boot.log" | record 'boot.log (last 160B only; earlier bytes omitted)'
    log_tail "$RUNROOT/diagnostics/apps.log" | record 'apps.log (last 160B only; earlier bytes omitted)'
    log_tail "$RUNROOT/diagnostics/diamond.log" | record 'diamond.log (last 160B only; earlier bytes omitted)'
    udc_snapshot | record 'UDC (first 160B; truncated if longer)'
    extcon_snapshot | record 'extcon (first 160B; truncated if longer)'
    binding_snapshot | record 'binding (first 160B; truncated if longer)'
    supplier_snapshot | record 'USB suppliers (first 160B; truncated if longer)'
    boot_keys_snapshot | record 'boot keys (first 160B; truncated if longer)'
    audio_snapshot | record 'audio (first 160B; truncated if longer)'
done
exit 0
