#!/bin/sh
# SPDX-License-Identifier: GPL-2.0-only
# Read OEM radio firmware/calibration without modifying OEM filesystems.
# Installs at /sbin/diamond-firmware. Profile is generated from the captured GPT.
set -eu
BB=/bin/busybox
PROFILE=/etc/diamond/firmware-profile.conf
RUN=/run/diamond-firmware
FILES=$RUN/files
STATUS=$RUN/status

fail() { printf 'diamond-firmware: %s\n' "$*" >&2; exit 1; }
note() { printf 'diamond-firmware: %s\n' "$*" >&2; }
record() { printf '%s\n' "$*" >> "$STATUS"; note "$*"; }
numeric() { case "$1" in ''|*[!0-9]*|??????????*) return 1;; esac; [ "$1" -gt 0 ]; }

load_profile() {
    [ "$($BB id -u)" = 0 ] || fail 'root is required for the validated firmware mount'
    [ -r /proc/device-tree/compatible ] || fail 'device identity is absent'
    $BB tr '\000' '\n' < /proc/device-tree/compatible | $BB grep -qx 'alcatel,9006w' || fail 'not the captured 9006W board'
    [ -f "$PROFILE" ] && [ ! -L "$PROFILE" ] || fail 'capture-bound firmware profile is absent'
    seen='|'
    SCHEMA= DISK_SECTORS= GPT_PREFIX_SECTORS= GPT_PREFIX_SHA256= LAYOUT_MODE=
    MODEM_START= MODEM_SECTORS= PERSIST_START= PERSIST_SECTORS=
    TCTPERSIST_START= TCTPERSIST_SECTORS=
    MODEMST1_START= MODEMST1_SECTORS= MODEMST2_START= MODEMST2_SECTORS=
    FSG_START= FSG_SECTORS= FSC_START= FSC_SECTORS=
    TUNNING_START= TUNNING_SECTORS=
    while IFS='=' read -r key value; do
        case "$key" in ''|'#'*) continue;; esac
        case "$seen" in *"|$key|"*) fail 'duplicate firmware profile key';; esac
        seen="$seen$key|"
        case "$key" in
            SCHEMA) SCHEMA=$value;;
            DISK_SECTORS) DISK_SECTORS=$value;;
            GPT_PREFIX_SECTORS) GPT_PREFIX_SECTORS=$value;;
            GPT_PREFIX_SHA256) GPT_PREFIX_SHA256=$value;;
            LAYOUT_MODE) LAYOUT_MODE=$value;;
            MODEM_START) MODEM_START=$value;; MODEM_SECTORS) MODEM_SECTORS=$value;;
            PERSIST_START) PERSIST_START=$value;; PERSIST_SECTORS) PERSIST_SECTORS=$value;;
            TCTPERSIST_START) TCTPERSIST_START=$value;; TCTPERSIST_SECTORS) TCTPERSIST_SECTORS=$value;;
            MODEMST1_START) MODEMST1_START=$value;; MODEMST1_SECTORS) MODEMST1_SECTORS=$value;;
            MODEMST2_START) MODEMST2_START=$value;; MODEMST2_SECTORS) MODEMST2_SECTORS=$value;;
            FSG_START) FSG_START=$value;; FSG_SECTORS) FSG_SECTORS=$value;;
            FSC_START) FSC_START=$value;; FSC_SECTORS) FSC_SECTORS=$value;;
            TUNNING_START) TUNNING_START=$value;; TUNNING_SECTORS) TUNNING_SECTORS=$value;;
            *) fail 'unknown firmware profile key';;
        esac
    done < "$PROFILE"
    case "$SCHEMA:$LAYOUT_MODE" in
        diamond.pixi7.oem-firmware.v1:) ;;
        diamond.pixi7.oem-firmware.v2:model-crc) ;;
        *) fail 'firmware profile schema or live-layout policy differs';;
    esac
    for value in "$DISK_SECTORS" "$GPT_PREFIX_SECTORS" "$MODEM_START" "$MODEM_SECTORS" \
                 "$PERSIST_START" "$PERSIST_SECTORS" "$MODEMST1_START" "$MODEMST1_SECTORS" \
                 "$MODEMST2_START" "$MODEMST2_SECTORS" "$FSG_START" "$FSG_SECTORS" "$FSC_START" "$FSC_SECTORS" \
                 "$TCTPERSIST_START" "$TCTPERSIST_SECTORS" "$TUNNING_START" "$TUNNING_SECTORS"; do
        numeric "$value" || fail 'firmware profile has invalid measured geometry'
    done
    [ "$GPT_PREFIX_SECTORS" -le 131072 ] || fail 'GPT validation read exceeds its bound'
    [ "$($BB cat /sys/class/block/mmcblk0/removable)" = 0 ] || fail 'mmcblk0 is removable'
    [ "$($BB cat /sys/class/block/mmcblk0/size)" = "$DISK_SECTORS" ] || fail 'eMMC capacity differs from capture'
    [ -b /dev/mmcblk0 ] || fail 'eMMC block device is absent'
    if [ "$LAYOUT_MODE" = model-crc ]; then
        [ -z "$GPT_PREFIX_SHA256" ] || fail 'model firmware profile must not pin a donor GPT hash'
        $BB timeout 15 /sbin/diamond-target layout-check >/dev/null || fail 'live GPT/board differs from device.json; no firmware mount attempted'
    else
        [ "${#GPT_PREFIX_SHA256}" = 64 ] || fail 'invalid GPT hash'
        case "$GPT_PREFIX_SHA256" in *[!0-9a-f]*) fail 'invalid GPT hash';; esac
        actual=$($BB timeout 15 $BB dd if=/dev/mmcblk0 bs=512 count="$GPT_PREFIX_SECTORS" 2>/dev/null | $BB sha256sum)
        [ "${actual%% *}" = "$GPT_PREFIX_SHA256" ] || fail 'live GPT does not match the measured capture; no firmware mount attempted'
    fi
}

partition() {
    wanted=$1
    case "$wanted" in
        modem) start=$MODEM_START; sectors=$MODEM_SECTORS;;
        persist) start=$PERSIST_START; sectors=$PERSIST_SECTORS;;
        tctpersist) start=$TCTPERSIST_START; sectors=$TCTPERSIST_SECTORS;;
        modemst1) start=$MODEMST1_START; sectors=$MODEMST1_SECTORS;;
        modemst2) start=$MODEMST2_START; sectors=$MODEMST2_SECTORS;;
        fsg) start=$FSG_START; sectors=$FSG_SECTORS;;
        fsc) start=$FSC_START; sectors=$FSC_SECTORS;;
        tunning) start=$TUNNING_START; sectors=$TUNNING_SECTORS;;
        *) fail 'only measured radio firmware/NV partitions are exposed';;
    esac
    found=
    for entry in /sys/class/block/mmcblk0p*/uevent; do
        [ -f "$entry" ] || continue
        $BB grep -qx "PARTNAME=$wanted" "$entry" || continue
        [ -z "$found" ] || fail "ambiguous $wanted partition"
        base=${entry%/uevent}
        [ "$($BB cat "$base/start")" = "$start" ] && [ "$($BB cat "$base/size")" = "$sectors" ] || fail "$wanted geometry differs from capture"
        found=/dev/${base##*/}
        [ -b "$found" ] || fail "$wanted block node is absent"
    done
    [ -n "$found" ] || fail "$wanted partition not found"
    printf '%s\n' "$found"
}

mount_readonly() {
    name=$1; fs=$2; opts=$3
    block=$(partition "$name") || return 1
    point=$RUN/$name
    [ ! -L "$point" ] || fail 'firmware mount point is a link'
    $BB mkdir -p "$point"
    existing=$($BB awk -v p="$point" '$2==p {print $1 " " $3 " " $4}' /proc/mounts)
    if [ -n "$existing" ]; then
        set -- $existing
        [ "$#" = 3 ] && [ "$1" = "$block" ] && [ "$2" = "$fs" ] || fail 'existing firmware mount has a different source/type'
        for required in ro nodev nosuid noexec; do
            case ",$3," in *",$required,"*) :;; *) fail 'existing firmware mount has unexpected permissions';; esac
        done
        if [ "$fs" = ext4 ]; then
            case ",$3," in *,noload,*|*,norecovery,*) :;; *) fail 'persist mount does not disable journal replay';; esac
        fi
        return 0
    fi
    $BB timeout 15 $BB mount -t "$fs" -o "$opts" "$block" "$point"
}

bounded_file() {
    [ -f "$1" ] && [ ! -L "$1" ] || return 1
    canonical=$($BB readlink -f "$1") || return 1
    case "$canonical" in "$RUN/modem/"*|"$RUN/persist/"*) :;; *) return 1;; esac
    bytes=$($BB stat -c '%s' "$1")
    numeric "$bytes" && [ "$bytes" -le "$2" ]
}

install_firmware_view() {
    $BB mkdir -p "$FILES/wlan/prima"
    count=0
    # OEM FAT layouts place the signed PIL files at root or in image/.
    for dir in "$RUN/modem/image" "$RUN/modem"; do
        for src in "$dir"/wcnss.mdt "$dir"/wcnss.b[0-9][0-9] \
                   "$dir"/modem.mdt "$dir"/modem.b[0-9][0-9] "$dir"/mba.mbn; do
            [ -e "$src" ] || continue
            bounded_file "$src" 67108864 || fail 'OEM firmware is not a bounded regular file'
            name=${src##*/}
            if [ -e "$FILES/$name" ]; then
                $BB cmp -s "$src" "$FILES/$name" || fail "conflicting OEM firmware files: $name"
                continue
            fi
            $BB ln -s "$src" "$FILES/$name"
            count=$((count + 1))
        done
    done
    # Calibration may contain per-device RF settings. Only this device's OEM
    # filesystems are candidates. Never substitute another tablet's NV blob.
    nv=
    for src in "$RUN/persist/WCNSS_qcom_wlan_nv.bin" \
               "$RUN/persist/wlan/prima/WCNSS_qcom_wlan_nv.bin" \
               "$RUN/modem/image/wlan/prima/WCNSS_qcom_wlan_nv.bin" \
               "$RUN/modem/wlan/prima/WCNSS_qcom_wlan_nv.bin"; do
        [ -e "$src" ] || continue
        # SOURCE-MANIFEST.json records the 9006W OEM NV table as 29816
        # bytes (including the WCN36xx validity bitmap). A tiny placeholder
        # is not a complete calibration table. Check every same-device path.
        # Do not follow external links or synthesize calibration from another board.
        if ! bounded_file "$src" 65536; then
            record "Wi-Fi calibration rejected: ${src#"$RUN/"} outside NV format bounds"
            continue
        fi
        if [ "$bytes" -ne 29816 ]; then
            record "Wi-Fi calibration rejected: ${src#"$RUN/"} ($bytes bytes; expected 29816)"
            continue
        fi
        nv=$src
        break
    done
    if [ -n "$nv" ]; then
        dest=$FILES/wlan/prima/WCNSS_qcom_wlan_nv.bin
        if [ -e "$dest" ]; then
            $BB cmp -s "$nv" "$dest" || fail 'staged Wi-Fi calibration changed during this boot'
        else
            $BB ln -s "$nv" "$dest"
        fi
        record "Wi-Fi calibration: same-device ${nv#"$RUN/"} ($bytes bytes)"
    else
        record 'Wi-Fi unavailable: matching WCNSS_qcom_wlan_nv.bin is absent from OEM persist/modem'
    fi
    [ -e "$FILES/wcnss.mdt" ] || record 'WCNSS firmware missing: wcnss.mdt'
    [ -e "$FILES/modem.mdt" ] || record 'Modem firmware missing: modem.mdt'
    [ -e "$FILES/mba.mbn" ] || record 'Modem boot firmware missing: mba.mbn'
    [ -w /sys/module/firmware_class/parameters/path ] || fail 'kernel firmware search path is unavailable'
    printf '%s\n' "$FILES" > /sys/module/firmware_class/parameters/path
    record "OEM firmware prepared read-only ($count new signed firmware files); modem remains under service control"
}

prepare() {
    load_profile
    [ ! -L "$RUN" ] && [ ! -L "$FILES" ] || fail 'firmware RAM directory is a link'
    $BB mkdir -p "$RUN"
    $BB chmod 700 "$RUN"
    : > "$STATUS"
    mount_readonly modem vfat ro,nodev,nosuid,noexec,shortname=lower || fail 'read-only OEM modem FAT mount failed'
    if ! mount_readonly persist ext4 ro,noload,nodev,nosuid,noexec; then
        record 'OEM persist could not be mounted read-only without journal replay'
    fi
    # Alcatel's stock WCNSS service obtains its per-device address from this
    # separate factory filesystem. It is not the shared ini's template MAC.
    if mount_readonly tctpersist ext4 ro,noload,nodev,nosuid,noexec; then
        record 'OEM Wi-Fi address source mounted read-only: tctpersist/data/param/macaddr'
    else
        record 'OEM Wi-Fi address source unavailable; supervisor must use a labeled local address'
    fi
    install_firmware_view
}

factory_wifi_address() {
    # Output is private supervisor input, never a shared template or a guessed
    # OUI. The Go caller validates the complete six-byte unicast address.
    source=$RUN/tctpersist/data/param/macaddr
    [ -f "$source" ] && [ ! -L "$source" ] || fail 'OEM Wi-Fi address file is absent'
    canonical=$($BB readlink -f "$source") || fail 'OEM Wi-Fi address cannot be resolved'
    case "$canonical" in "$RUN/tctpersist/"*) :;; *) fail 'OEM Wi-Fi address leaves the measured filesystem';; esac
    bytes=$($BB stat -c '%s' "$source")
    numeric "$bytes" && [ "$bytes" -le 64 ] || fail 'OEM Wi-Fi address file has invalid bounds'
    $BB cat "$source"
}

remoteproc_path() {
    family=$1; result=
    for path in /sys/class/remoteproc/remoteproc*; do
        [ -r "$path/name" ] && [ -r "$path/device/of_node/compatible" ] || continue
        case "$family" in wifi) compatible=qcom,pronto-v2-pil;; modem) compatible=qcom,msm8916-mss-pil;; esac
        $BB tr '\000' '\n' < "$path/device/of_node/compatible" | $BB grep -qx "$compatible" || continue
        [ -z "$result" ] || fail "ambiguous $family remote processor"
        result=$path
    done
    [ -n "$result" ] || return 1
    printf '%s\n' "$result"
}

wifi_firmware_profile() {
    upstream_marker=/run/diamond-data/system/wifi-upstream-firmware
    oem_marker=/run/diamond-data/system/wifi-oem-firmware
    upstream_root=/opt/diamond/drivers
    upstream_image=$upstream_root/usr/lib/firmware/qcom/apq8016/wcnss.mbn
    upstream_receipt=$upstream_root/opt/diamond/wcnss-firmware.sha256
    # Explicit overrides remain private eMMC diagnostic settings. A malformed
    # or conflicting override is a configuration error, not a silent fallback.
    explicit_upstream=0; explicit_oem=0
    for marker in "$upstream_marker" "$oem_marker"; do
        if [ -e "$marker" ] || [ -L "$marker" ]; then
            [ -f "$marker" ] && [ ! -L "$marker" ] && \
                [ "$($BB stat -c '%a:%s:%u' "$marker")" = 600:0:0 ] && \
                [ "$($BB cat /run/diamond-storage-kind 2>/dev/null)" = emmc ] || {
                record "Invalid private eMMC Wi-Fi firmware marker: ${marker##*/}"; return 1;
            }
            if [ "$marker" = "$upstream_marker" ]; then explicit_upstream=1; else explicit_oem=1; fi
        fi
    done
    if [ "$explicit_upstream:$explicit_oem" = 1:1 ]; then
        record 'Conflicting Wi-Fi upstream and OEM firmware overrides'; return 1
    fi
    if [ "$explicit_oem" = 1 ]; then
        selected_wifi_profile=oem
        record 'WCNSS profile: explicit OEM diagnostic override'
    elif [ "$explicit_upstream" = 1 ]; then
        selected_wifi_profile=upstream
        record 'WCNSS profile: explicit upstream diagnostic override; PAS authentication required'
    else
        # The 9006W hardware test rejected the APQ8016 package during
        # PAS image initialization (-EINVAL). Its presence is not proof
        # that this board can authenticate it. Keep the signed OEM image
        # as the normal boot choice; never bypass PAS.
        selected_wifi_profile=oem
        record 'WCNSS profile: OEM signed firmware (default)'
    fi
}

select_upstream_wcnss() {
    # The application runtime comes from the authenticated package builder
    # and verified apps mount. Never touch OEM partitions or NV.
    [ "$($BB cat "$path/state")" = offline ] || { record 'WCNSS firmware selection requires offline processor'; return 1; }
    [ -f "$upstream_image" ] && [ ! -L "$upstream_image" ] && \
        [ -f "$upstream_receipt" ] && [ ! -L "$upstream_receipt" ] || {
        record 'WCNSS upstream image/receipt absent; deploy matching apps image'; return 1;
    }
    [ "$($BB stat -c '%s' "$upstream_receipt")" = 65 ] || { record 'WCNSS upstream receipt length invalid'; return 1; }
    expected=$($BB cat "$upstream_receipt")
    case "$expected" in *[!0-9a-f]*) record 'WCNSS upstream receipt invalid'; return 1;; esac
    [ "${#expected}" = 64 ] || { record 'WCNSS upstream receipt invalid'; return 1; }
    bytes=$($BB stat -c '%s' "$upstream_image")
    numeric "$bytes" && [ "$bytes" -ge 64 ] && [ "$bytes" -le 8388608 ] || {
        record 'WCNSS upstream image size invalid'; return 1;
    }
    actual=$($BB sha256sum "$upstream_image") || return 1
    [ "${actual%% *}" = "$expected" ] || { record 'WCNSS upstream image hash mismatch'; return 1; }
    nv=$FILES/wlan/prima/WCNSS_qcom_wlan_nv.bin
    [ -e "$nv" ] && [ "$($BB stat -L -c '%s' "$nv")" = 29816 ] || {
        record 'WCNSS upstream profile requires same-device OEM NV'; return 1;
    }
    name=diamond-wcnss-apq8016.mbn
    target=$FILES/$name
    if [ -e "$target" ] || [ -L "$target" ]; then
        [ -L "$target" ] && [ "$($BB readlink "$target")" = "$upstream_image" ] || {
            record 'Conflicting WCNSS upstream firmware staging path'; return 1;
        }
    else
        $BB ln -s "$upstream_image" "$target" || return 1
    fi
    [ -w "$path/firmware" ] && printf '%s\n' "$name" > "$path/firmware" && \
        [ "$($BB cat "$path/firmware")" = "$name" ] || {
        record 'WCNSS upstream remoteproc firmware selection failed'; return 1;
    }
    record "WCNSS upstream firmware selected: $name SHA256=$expected bytes=$bytes; normal PAS authentication and OEM NV retained"
}

start_remoteproc() {
    family=$1
    path=$(remoteproc_path "$family") || { record "$family remoteproc absent; inspect kernel SCM/PAS or regulator probe errors"; return 1; }
    # A Wi-Fi-only cold boot must never start or stop the modem. Mirror the
    # supervisor's opt-in gate here, before any recovery or state writes.
    if [ "$family" = modem ]; then
        isolation_marker=/run/diamond-data/system/wifi-isolate-modem
        if [ -e "$isolation_marker" ] || [ -L "$isolation_marker" ]; then
            if [ -f "$isolation_marker" ] && [ ! -L "$isolation_marker" ] && \
                [ "$($BB stat -c '%a:%s' "$isolation_marker")" = 600:0 ] && \
                [ "$($BB cat /run/diamond-storage-kind 2>/dev/null)" = emmc ]; then
                record 'Wi-Fi isolation: modem startup deliberately omitted'
            else
                record 'Invalid Wi-Fi isolation marker; modem startup refused'
            fi
            return 1
        fi
    fi
    # Contain a failed firmware boot, not the hardware watchdog. In particular,
    # WCNSS recovery recreates wlan0 with an uninitialized address and loses the
    # initial supervisor's interface identity. Keep the first crash observable.
    # No raw modem/NV storage is modified here.
    case "$family" in modem|wifi) :;; *) return 1;; esac
    [ -w "$path/recovery" ] || { record "$family recovery control is unavailable; start refused"; return 1; }
    printf 'disabled\n' > "$path/recovery" || { record "$family recovery policy write failed"; return 1; }
    [ "$($BB cat "$path/recovery")" = disabled ] || { record "$family recovery policy readback failed"; return 1; }
    record "$family automatic crash recovery disabled; this boot makes one explicit start attempt"
    state=$($BB cat "$path/state")
    if [ "$state" = running ]; then record "$family remoteproc already running"; return 0; fi
    [ "$state" = offline ] || { record "$family remoteproc state=$state; automatic restart refused"; return 1; }
    # Experimental resource retention is opt-in, control-only and eMMC-backed.
    # Never change voltages, frequencies, remoteproc recovery or authentication.
    if [ "$family" = wifi ]; then
        vote_param=/sys/module/qcom_wcnss_pil/parameters/diamond_hold_boot_votes
        vote_marker=/run/diamond-data/system/wifi-hold-boot-votes
        control_marker=/run/diamond-data/system/wifi-control-only
        legacy_param=/sys/module/wcnss_ctrl/parameters/diamond_legacy_nv_header
        legacy_marker=/run/diamond-data/system/wifi-legacy-nv-header
        wifi_firmware_profile || return 1
        if [ "$selected_wifi_profile" = upstream ]; then
            # Legacy CTRL framing and boot vote changes are OEM experiments.
            # A stale marker cannot override the chosen packaged profile.
            for marker in "$legacy_marker" "$vote_marker"; do
                if [ -e "$marker" ] || [ -L "$marker" ]; then
                    record "WCNSS upstream profile ignores OEM experiment: ${marker##*/}"
                fi
            done
            for param in "$legacy_param" "$vote_param"; do
                if [ -w "$param" ]; then
                    printf 'N\n' > "$param" || return 1
                    [ "$($BB cat "$param")" = N ] || return 1
                fi
            done
            select_upstream_wcnss || return 1
        else
            # Only one OEM experiment per boot. Never change the original NV file.
            if [ -e "$legacy_marker" ] || [ -L "$legacy_marker" ]; then
                [ -f "$legacy_marker" ] && [ ! -L "$legacy_marker" ] && \
                    [ "$( $BB stat -c '%a:%s' "$legacy_marker" )" = 600:0 ] && \
                    [ "$( $BB cat /run/diamond-storage-kind 2>/dev/null )" = emmc ] && \
                    [ ! -e "$vote_marker" ] && [ ! -L "$vote_marker" ] || {
                    record 'WCNSS legacy NV experiment requires a private eMMC marker and no boot-vote marker'; return 1;
                }
                [ -w "$legacy_param" ] || { record 'WCNSS legacy NV experiment requires matching kernel'; return 1; }
                printf 'Y\n' > "$legacy_param" || { record 'WCNSS legacy NV parameter write failed'; return 1; }
                [ "$($BB cat "$legacy_param")" = Y ] || { record 'WCNSS legacy NV parameter readback failed'; return 1; }
                record 'WCNSS legacy NV control framing experiment enabled'
            elif [ -w "$legacy_param" ]; then
                printf 'N\n' > "$legacy_param" || { record 'WCNSS legacy NV parameter reset failed'; return 1; }
            fi
            if [ -e "$vote_marker" ] || [ -L "$vote_marker" ]; then
                [ -f "$vote_marker" ] && [ ! -L "$vote_marker" ] && \
                    [ -f "$control_marker" ] && [ ! -L "$control_marker" ] && \
                    [ "$($BB stat -c '%a:%s' "$vote_marker")" = 600:0 ] && \
                    [ "$($BB stat -c '%a:%s' "$control_marker")" = 600:0 ] && \
                    [ "$($BB cat /run/diamond-storage-kind 2>/dev/null)" = emmc ] || {
                    record 'WCNSS boot-vote experiment requires private eMMC control-only markers'; return 1;
                }
                [ -w "$vote_param" ] || { record 'WCNSS boot-vote experiment requires matching kernel'; return 1; }
                printf 'Y\n' > "$vote_param" || { record 'WCNSS boot-vote parameter write failed'; return 1; }
                [ "$($BB cat "$vote_param")" = Y ] || { record 'WCNSS boot-vote parameter readback failed'; return 1; }
                record 'WCNSS boot-vote experiment enabled for 90 seconds; control-only'
            elif [ -w "$vote_param" ]; then
                printf 'N\n' > "$vote_param" || { record 'WCNSS boot-vote parameter reset failed'; return 1; }
            fi
        fi # OEM-only experiment configuration
    fi
    if [ "$family" = wifi ]; then
        record "WCNSS start firmware: $($BB cat "$path/firmware")"
    fi
    # The captured BusyBox 1.31 timeout supports -s but has no -k option.
    # Use its supported hard deadline; an unsupported flag prevents the
    # kernel's start write entirely, leaving both processors offline.
    if ! $BB timeout -s KILL 30 $BB sh -c 'printf "start\n" > "$1/state"' sh "$path"; then
        record "$family remoteproc start failed; OEM authentication/firmware errors remain in dmesg"
        return 1
    fi
    state=$($BB cat "$path/state")
    [ "$state" = running ] || { record "$family remoteproc did not reach running (state=$state)"; return 1; }
    record "$family remoteproc running; service/interface readiness is checked separately"
}

case "${1:-start}" in
    prepare) [ "$#" = 1 ] || fail 'usage: diamond-firmware prepare'; prepare;;
    start)
        [ "$#" -le 1 ] || fail 'usage: diamond-firmware start'
        prepare
        [ -e "$FILES/wcnss.mdt" ] && [ -e "$FILES/wlan/prima/WCNSS_qcom_wlan_nv.bin" ] || exit 1
        start_remoteproc wifi;;
    modem-start)
        [ "$#" = 1 ] || fail 'usage: diamond-firmware modem-start'
        [ -f /run/diamond/rmtfs.ready ] && [ ! -L /run/diamond/rmtfs.ready ] && $BB pidof rmtfs >/dev/null || fail 'modem stays stopped until the remote-filesystem service is ready'
        [ -e "$FILES/mba.mbn" ] && [ -e "$FILES/modem.mdt" ] || fail 'prepare matching OEM modem firmware first'
        start_remoteproc modem;;
    partition)
        [ "$#" = 2 ] || fail 'usage: diamond-firmware partition modem|persist|modemst1|modemst2|fsg|fsc|tctpersist|tunning'
        load_profile
        partition "$2";;
    wifi-address)
        [ "$#" = 1 ] || fail 'usage: diamond-firmware wifi-address'
        load_profile
        mount_readonly tctpersist ext4 ro,noload,nodev,nosuid,noexec || fail 'OEM Wi-Fi address filesystem is unavailable'
        factory_wifi_address;;
    status)
        [ "$#" = 1 ] || fail 'usage: diamond-firmware status'
        if [ -f "$STATUS" ]; then $BB cat "$STATUS"; else note 'firmware has not been prepared in this boot'; fi
        for family in wifi modem; do
            path=$(remoteproc_path "$family") || { printf '%s: unavailable\n' "$family"; continue; }
            printf '%s: ' "$family"; $BB cat "$path/state"
        done;;
    *) fail 'usage: diamond-firmware start|prepare|modem-start|wifi-address|status|partition NAME';;
esac
