#!/bin/sh
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
# Stock 9006W evidence: init.target.usb.rc uses android0/f_acm/acm_transports
# with a tty transport; ueventd.qcom.rc names ttyGS0. The actual stock IKCONFIG
# enables USB_G_ANDROID, USB_F_ACM and USB_U_SERIAL. No configfs, Android
# property service, adbd authentication changes or storage-backed LUN is used.
# Stock Android's multifunction USB product IDs do not describe this pure ACM
# composition: preserve the descriptors exported by the kernel instead.

BUSYBOX=${DIAMOND_BUSYBOX:-/bin/busybox}
SYSFS=${DIAMOND_SYSFS_ROOT:-/sys}
DEVROOT=${DIAMOND_DEV_ROOT:-/dev}
RUNROOT=${DIAMOND_RUN_ROOT:-/run}
GADGET="$SYSFS/class/android_usb/android0"
TTY="$DEVROOT/ttyGS0"
DIAGNOSTICS="$RUNROOT/diagnostics"
WAIT_ATTEMPTS=${DIAMOND_USB_TTY_WAIT:-10}
touched=0
mode=serve

log() { printf '[usb-console] %s\n' "$*"; }
fail() { log "$*"; return 1; }

case "${1:-}" in
    '') ;;
    --configure-only) mode=configure ;;
    --serve-only) mode=serve-only ;;
    *) printf 'Usage: %s [--configure-only|--serve-only]\n' "$0" >&2; exit 2 ;;
esac
if [ "$#" -gt 1 ]; then
    printf 'Usage: %s [--configure-only|--serve-only]\n' "$0" >&2
    exit 2
fi
case "${DIAMOND_USB_CONSOLE:-on}" in
    off|0|disabled) log 'Disabled explicitly; USB configuration was left unchanged.'; exit 0 ;;
esac
case "$WAIT_ATTEMPTS" in
    [0-9]|[1-5][0-9]|60) ;;
    *) fail 'DIAMOND_USB_TTY_WAIT must be an integer from 0 to 60.'; exit 1 ;;
esac

write_attribute() {
    if ! printf '%s\n' "$2" >"$GADGET/$1"; then
        fail "Could not write USB attribute $1."
        return 1
    fi
}

cleanup() {
    status=$?
    if [ "$status" -ne 0 ] && [ "$touched" -eq 1 ]; then
        # A partially configured gadget must not appear ready to the host.
        printf '0\n' >"$GADGET/enable" 2>/dev/null || true
        log 'USB console setup stopped; the gadget was disabled.'
    fi
}
trap cleanup 0
trap 'exit 130' INT
trap 'exit 143' TERM
trap 'exit 129' HUP

validate_identifier() {
    value=$1
    value=${value#0x}
    value=${value#0X}
    case "$value" in
        ???? ) case "$value" in *[!0-9a-fA-F]*) return 1 ;; esac ;;
        *) return 1 ;;
    esac
}

configure() {
    for attribute in enable functions idVendor idProduct f_acm/acm_transports; do
        if [ ! -f "$GADGET/$attribute" ]; then
            fail "Required legacy ACM attribute is missing: $GADGET/$attribute"
            return 1
        fi
    done
    vendor=$("$BUSYBOX" cat "$GADGET/idVendor") || return 1
    product=$("$BUSYBOX" cat "$GADGET/idProduct") || return 1
    if ! validate_identifier "$vendor" || ! validate_identifier "$product"; then
        fail 'Kernel-exported USB vendor/product IDs are not valid 16-bit hexadecimal values.'
        return 1
    fi
    log "Preserving kernel USB descriptors $vendor:$product; selecting one local CDC ACM tty."
    touched=1
    write_attribute enable 0 || return 1
    # The stock init.usb.rc none-state resets this to 0. Interface descriptors
    # then advertise the ACM control/data classes to the host.
    if [ -f "$GADGET/bDeviceClass" ]; then
        write_attribute bDeviceClass 0 || return 1
    fi
    write_attribute f_acm/acm_transports tty || return 1
    write_attribute functions acm || return 1
    if [ -f "$GADGET/iProduct" ]; then
        write_attribute iProduct 'Diamond 9006W diagnostic' || return 1
    fi
    write_attribute enable 1 || return 1
    log 'ACM function enabled. No modem, network or mass-storage function was selected.'
}

ensure_tty_node() {
    if [ -c "$TTY" ]; then return 0; fi
    "$BUSYBOX" mdev -s || true
    if [ -c "$TTY" ]; then return 0; fi
    # mdev normally creates this node. Fall back only to the major/minor the
    # running kernel publishes, never a hardcoded tty or storage device number.
    if [ ! -f "$SYSFS/class/tty/ttyGS0/dev" ]; then return 1; fi
    number=$("$BUSYBOX" cat "$SYSFS/class/tty/ttyGS0/dev") || return 1
    major=${number%%:*}
    minor=${number#*:}
    case "$major:$minor" in ''|*[!0-9:]*|:*|*:) return 1 ;; esac
    case "$major$minor" in *[!0-9]*) return 1 ;; esac
    if [ "$number" != "$major:$minor" ]; then return 1; fi
    "$BUSYBOX" mknod "$TTY" c "$major" "$minor" || return 1
    "$BUSYBOX" chmod 600 "$TTY" || return 1
    [ -c "$TTY" ]
}

if [ "$mode" = serve-only ]; then
    # The mainline adapter has already bound its configfs ACM function. This
    # explicit entry point shares only tty setup/supervision, never Android
    # USB configuration. Keep it restricted to the live MSM8916 device tree;
    # it is not a way to override the target helper's independent EDL checks.
    compatible="$SYSFS/firmware/devicetree/base/compatible"
    if [ ! -f "$compatible" ] ||
       ! "$BUSYBOX" tr '\000' '\n' <"$compatible" | "$BUSYBOX" grep -qx 'qcom,msm8916'; then
        fail 'Mainline console requires the live device-tree token qcom,msm8916.'
        exit 1
    fi
else
    configure || exit 1
fi
if [ "$mode" = configure ]; then exit 0; fi

attempt=0
while ! ensure_tty_node; do
    if [ "$attempt" -ge "$WAIT_ATTEMPTS" ]; then
        fail "The kernel did not expose $TTY; inspect /run/diagnostics/boot.log."
        exit 1
    fi
    attempt=$((attempt + 1))
    "$BUSYBOX" sleep 1
done
"$BUSYBOX" mkdir -p "$DIAGNOSTICS" || exit 1
TERM=${TERM:-vt100}
PS1='diamond-9006w# '
export TERM PS1
log "Supervising $TTY. On the Mac, inspect /dev/cu.usbmodem* and open the matching port at 115200 baud."

serve_tty() {
    # FD 3 is held open read/write by the supervisor throughout this function.
    # This driver uses TTY_DRIVER_RESET_TERMIOS and clears ACM carrier on its
    # last close, so a separate stty -F open/close loses the configured state.
    while true; do
        # Do not request a baud change. The stock gserial tty has no set_termios
        # callback: tty_termios_copy_hw retains B9600. BusyBox 1.31 verifies the
        # readback and rejects a requested 115200 before any shell can start.
        # USB ACM line coding does not set a physical UART rate on this path.
        if ! "$BUSYBOX" stty raw -echo clocal -crtscts opost onlcr <&3; then
            log 'TTY attributes unavailable; reopening the USB tty.'
            return 1
        fi
        (
            printf '\nDiamond 9006W USB diagnostic console (r8)\n'
            printf 'Starting BusyBox shell. Internal filesystems remain unmounted.\n'
            printf 'Logs: /run/diagnostics/boot.log and /run/diagnostics/dmesg.log\n'
            printf 'Status: /sbin/diamond-target status\n'
            printf 'Return to Qualcomm EDL: /sbin/diamond-target edl\n\n'
            if [ -x /opt/diamond/bin/dashboard ]; then
                printf 'Diamond UI log: /run/diagnostics/diamond.log\n'
                printf 'UI commit marker: /run/diamond-ui-ready\n\n'
            fi
            # Attach the known tty directly. cttyhack searches the kernel's
            # active console and may select an unrelated UART or virtual tty.
            # Keep the first output small; request bulk logs from the shell.
            exec "$BUSYBOX" setsid -c "$BUSYBOX" sh -i
        ) <&3 >&3 2>&3 3>&-
        log "USB shell ended (status $?). Waiting for the next session."
        "$BUSYBOX" sleep 1
    done
}

while true; do
    # One RDWR open is shared by stty, the banner and the shell. A true hangup
    # invalidates the old descriptor; returning closes it before the next open.
    serve_tty 3<>"$TTY"
    log 'Retrying the USB tty after a disconnect or open failure.'
    "$BUSYBOX" sleep 1
done
