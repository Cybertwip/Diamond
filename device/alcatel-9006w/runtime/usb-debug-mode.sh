#!/bin/sh
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
# Sourced only by the single USB-mode owner. No USB request starts a shell.
DEBUG_GADGET=$G/diamond-debug
DEBUG_RUN=$RUN/diamond-usb-debug
DEBUG_STORE=$RUN/diamond-data/system/usb-debug
DEBUG_HELPER=$DRIVERS/usr/bin/diamond-usb-debug
DEBUG_PID=
DEBUG_OWNED=0
DEBUG_SERIAL=

debug_dir() {
    [ ! -L "$1" ] && { [ -d "$1" ] || "$BB" mkdir -m "$2" "$1"; } &&
        [ "$("$BB" stat -c '%u:%a' "$1")" = "0:$2" ]
}

debug_files_dir() {
    # Early builds created files with 0770. The Pixi bridge requires a
    # root-owned, private directory and otherwise serves diagnostics only.
    files_dir=$DEBUG_STORE/files
    if [ ! -L "$files_dir" ] && [ -d "$files_dir" ] &&
       [ "$("$BB" stat -c '%u:%g:%a' "$files_dir")" = 0:0:770 ]; then
        "$BB" chmod 700 "$files_dir" || return 1
    fi
    debug_dir "$files_dir" 700
}

debug_prepare_store() {
    [ "$("$BB" cat "$RUN/diamond-storage-kind" 2>/dev/null)" = emmc ] || return 1
    disk=$("$BB" cat "$RUN/diamond-data/volume-device" 2>/dev/null) || return 1
    case "$disk" in /dev/mmcblk0p*) ;; *) return 1;; esac
    # Verify the exact root of the dedicated bind, never the Android mount or
    # RAM fallback. Require the active mount itself to be read/write ext4.
    "$BB" awk -v p="$RUN/diamond-data/system" -v d="$disk" '
      $5 == p { seen++; if ($4 == "/Diamond/system" && $6 ~ /(^|,)rw(,|$)/)
        for (i=7;i<NF-2;i++) if ($i == "-" && $(i+1) == "ext4" && $(i+2) == d) good++ }
      END {exit !(seen == 1 && good == 1)}' /proc/self/mountinfo || return 1
    [ "$("$BB" stat -c '%u:%a' "$RUN/diamond-data/system")" = 0:700 ] &&
        debug_dir "$DEBUG_STORE" 700 &&
        debug_dir "$DEBUG_STORE/apps" 755 &&
        debug_files_dir &&
        debug_dir "$DEBUG_STORE/paired-hosts" 700 &&
        publish "$DEBUG_RUN/persistent" enabled
}

stop_debug() {
    if [ -n "$DEBUG_PID" ]; then
        # The service owns no application child; that belongs to Dashboard.
        # Terminate the protocol session before unbinding its ACM function.
        kill "$DEBUG_PID" 2>/dev/null || :
        wait "$DEBUG_PID" 2>/dev/null || :
        DEBUG_PID=
    fi
    if [ -d "$DEBUG_RUN" ] && [ ! -L "$DEBUG_RUN" ]; then
        # The verified private store is also used for local Games launches.
        # Stopping the serial service does not unmount userdata.
        "$BB" rm -f "$DEBUG_RUN/serial"
        for socket in "$DEBUG_RUN"/launch.[0-9]*.[0-9]*; do
            [ ! -S "$socket" ] || "$BB" rm -f "$socket"
        done
    fi
    [ "$DEBUG_OWNED" = 1 ] || return 0
    current=$("$BB" cat "$DEBUG_GADGET/UDC" 2>/dev/null) || return 1
    case "$current" in '') ;; "$UDC") attr "$DEBUG_GADGET/UDC" '' || return 1;; *) return 1;; esac
    [ ! -L "$DEBUG_GADGET/configs/c.1/acm.debug" ] ||
        "$BB" rm "$DEBUG_GADGET/configs/c.1/acm.debug" || return 1
    for directory in configs/c.1/strings/0x409 configs/c.1 functions/acm.debug strings/0x409; do
        [ ! -d "$DEBUG_GADGET/$directory" ] || "$BB" rmdir "$DEBUG_GADGET/$directory" || return 1
    done
    "$BB" rmdir "$DEBUG_GADGET" || return 1
    DEBUG_OWNED=0
}
debug_serial() {
    # Some Pixi kernels lack the SoC serial. Keep the fallback stable
    # across USB switches so a host can reopen the same port this boot.
    if [ -z "$DEBUG_SERIAL" ] && [ -r /sys/devices/soc0/serial_number ]; then
        DEBUG_SERIAL=$("$BB" tr -cd 'a-zA-Z0-9' </sys/devices/soc0/serial_number 2>/dev/null) || DEBUG_SERIAL=
    fi
    case "$DEBUG_SERIAL" in ''|0) DEBUG_SERIAL=$("$BB" od -A n -t x1 -N 8 /dev/urandom | "$BB" tr -d ' \n');; esac
    [ -n "$DEBUG_SERIAL" ] && [ "${#DEBUG_SERIAL}" -le 32 ] || return 1
    publish "$DEBUG_RUN/serial" "$DEBUG_SERIAL"
}
debug_tty() {
    port=$1
    case "$port" in [1-7]) ;; *) return 1;; esac
    tty=/dev/ttyGS$port
    count=0
    while [ "$count" -lt 20 ]; do
        number=$("$BB" cat "/sys/class/tty/ttyGS$port/dev" 2>/dev/null) || number=
        [ -z "$number" ] || break
        count=$((count+1)); "$BB" usleep 50000
    done
    major=${number%:*}; minor=${number#*:}
    case "$major" in ''|*[!0-9]*) return 1;; esac
    case "$minor" in ''|*[!0-9]*) return 1;; esac
    [ "$number" = "$major:$minor" ] && [ "${#major}" -le 4 ] && [ "${#minor}" -le 4 ] || return 1
    [ ! -L "$tty" ] || return 1
    if [ ! -e "$tty" ]; then "$BB" mknod -m 600 "$tty" c "$major" "$minor" || return 1; fi
    [ -c "$tty" ] && [ "$("$BB" stat -c '%t:%T' "$tty")" = "$(printf '%x:%x' "$major" "$minor")" ] &&
        "$BB" chmod 600 "$tty"
}
start_debug() {
    [ "$DEBUG_ALLOWED" = debug ] && [ -x "$DEBUG_HELPER" ] && [ ! -e "$DEBUG_GADGET" ] &&
        debug_dir "$DEBUG_RUN" 700 || return 1
    "$BB" rm -f "$DEBUG_RUN/persistent" || return 1
    # If userdata cannot be trusted, the bridge exposes paired diagnostics
    # only, never deployment, uploads or files from a fallback filesystem.
    debug_prepare_store || :
    debug_serial || return 1
    "$BB" mkdir "$DEBUG_GADGET" || return 1
    DEBUG_OWNED=1
    attr "$DEBUG_GADGET/idVendor" 0x1209 && attr "$DEBUG_GADGET/idProduct" 0x0004 &&
    attr "$DEBUG_GADGET/bcdUSB" 0x0200 &&
    "$BB" mkdir -p "$DEBUG_GADGET/strings/0x409" "$DEBUG_GADGET/configs/c.1/strings/0x409" "$DEBUG_GADGET/functions/acm.debug" &&
    attr "$DEBUG_GADGET/strings/0x409/manufacturer" Diamond &&
    attr "$DEBUG_GADGET/strings/0x409/product" 'Diamond Pixi 7 USB Debug' &&
    attr "$DEBUG_GADGET/strings/0x409/serialnumber" "$("$BB" cat "$DEBUG_RUN/serial")" &&
    attr "$DEBUG_GADGET/configs/c.1/strings/0x409/configuration" 'Paired ACM debug' &&
    attr "$DEBUG_GADGET/configs/c.1/MaxPower" 500 &&
    "$BB" ln -s "$DEBUG_GADGET/functions/acm.debug" "$DEBUG_GADGET/configs/c.1/acm.debug" || return 1
    port=$("$BB" cat "$DEBUG_GADGET/functions/acm.debug/port_num") || return 1
    debug_tty "$port" && attr "$DEBUG_GADGET/UDC" "$UDC" || return 1
    "$DEBUG_HELPER" "ttyGS$port" </dev/null >>"$RUN/diagnostics/usb-debug.log" 2>&1 &
    DEBUG_PID=$!
}
