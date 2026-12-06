#!/usr/bin/env bash
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
set -euo pipefail
cd "$(dirname "$0")"
case "${1:-}" in ""|--kernel-only|--mali) ;; *) echo "Usage: $0 [--kernel-only|--mali]" >&2; exit 2;; esac
work="$PWD/build/stage/j36-ultra"
mkdir -p "$work"
if [[ "${1:-}" != --kernel-only ]]; then
    # Bind a warm snapshot to the actual loader that will be published.
    python3 device/j36-ultra/generate-localized-font.py
    LK_HEADLESS=0 LK_DISPLAY_TEST=0 LK_STOCK_RECOVERY=0 LK_PANEL=jd9365 \
        bash MVII/lk/build.sh "$work/release-lk"
    export J36_LK_ID="$(python3 -c 'import hashlib,sys; print(hashlib.sha256(open(sys.argv[1], "rb").read()).hexdigest())' "$work/release-lk/mixos-lk.img")"
fi
if [[ "$(uname -s)" == Linux ]]; then
    export J36_WORK_DIR="${J36_WORK_DIR:-$work}"
    bash device/j36-ultra/build-in-vm.sh "$@"
    artifacts="$J36_WORK_DIR/artifacts"
else
    vm="${J36_VM:-darkos-r36}"
    if ! multipass info "$vm" >/dev/null 2>&1; then
        multipass launch 24.04 --name "$vm" --cpus "$(sysctl -n hw.logicalcpu)" --memory 8G --disk 40G
    fi
    multipass start "$vm"
    archive="$(mktemp "$work/mixos-source.XXXXXX")"
    trap 'rm -f "$archive"' EXIT
    COPYFILE_DISABLE=1 tar --no-xattrs --no-acls --no-fflags --no-mac-metadata \
        --exclude=device/j36-ultra/rust/target --exclude=apps/openxcloud/target --exclude=apps/openxcloud/.git -czf "$archive" build-j36-ultra-dtb.sh device/j36-ultra apps/openxcloud
    multipass transfer "$archive" "$vm:/tmp/mixos-source.tar.gz"
    multipass exec "$vm" -- mkdir -p /home/ubuntu/mixos-j36
    multipass exec "$vm" -- tar -xzf /tmp/mixos-source.tar.gz -C /home/ubuntu/mixos-j36
    vm_env=(J36_APP_SMP="${J36_APP_SMP:-staged}" J36_JOBS="${J36_JOBS:-}" J36_LK_ID="${J36_LK_ID:-}")
    if [[ -n ${SOURCE_DATE_EPOCH:-} ]]; then
        vm_env+=(SOURCE_DATE_EPOCH="$SOURCE_DATE_EPOCH")
    fi
    multipass exec "$vm" -- env "${vm_env[@]}" bash /home/ubuntu/mixos-j36/device/j36-ultra/build-in-vm.sh "$@"
    artifacts="$work/artifacts"
    mkdir -p "$artifacts"
    for file in zImage zImage-j36-ultra mt6592-j36-ultra.dtb kernel.config; do
        multipass transfer "$vm:/home/ubuntu/j36-ultra-work/artifacts/$file" "$artifacts/"
    done
    if [[ "${1:-}" != --kernel-only ]]; then
        for file in boot.img mixos-apps.img initramfs-j36-ultra.cpio.compressed SHA256SUMS debug-hello firmware-version.txt; do
            multipass transfer "$vm:/home/ubuntu/j36-ultra-work/artifacts/$file" "$artifacts/"
        done
    fi
fi

if [[ "${1:-}" == --kernel-only ]]; then
    exit 0
fi

if command -v sha256sum >/dev/null 2>&1; then
    (cd "$artifacts"; sha256sum -c SHA256SUMS)
else
    (cd "$artifacts"; shasum -a 256 -c SHA256SUMS)
fi

package="${J36_PACKAGE_DIR:-build/package}"
mkdir -p "$package"/j36-ultra "$package"/mixos "$package"/tools
mkdir -p "$package/examples/usb-debug"
install -m 755 "$artifacts/debug-hello" "$package/examples/usb-debug/hello"
cp device/j36-ultra/examples/usb-debug/{message.txt,expected-result.txt} "$package/examples/usb-debug/"
install -m 755 tools/mixos-debug.py "$package"/tools/mixos-debug
install -m 755 tools/mixos-media.py "$package"/tools/mixos-media
cp "$work/release-lk/mixos-lk.img" "$package"/j36-ultra/mixos-lk.img.new
cp "$artifacts/boot.img" "$package"/j36-ultra/boot.img.new
cp "$artifacts/mixos-apps.img" "$package"/mixos/mixos-apps.img.new
install -m 644 "$artifacts/firmware-version.txt" "$package/j36-ultra/firmware-version.txt.new"
mv "$package"/j36-ultra/mixos-lk.img.new "$package"/j36-ultra/mixos-lk.img
mv "$package"/j36-ultra/boot.img.new "$package"/j36-ultra/boot.img
mv "$package"/mixos/mixos-apps.img.new "$package"/mixos/mixos-apps.img
mv "$package/j36-ultra/firmware-version.txt.new" "$package/j36-ultra/firmware-version.txt"

# Retire the former SD runtime from incremental builds after publication succeeds.
for obsolete in "$package/mixos/mixos-usb.img" "$artifacts/mixos-usb.img"; do
    if [[ -f "$obsolete" ]]; then
        archive_dir=$(mktemp -d "$work/previous-sd-image.XXXXXX")
        mv "$obsolete" "$archive_dir/"
    fi
done

# Preserve old builds and recovery images outside the release tree.
if [[ -d build/j36-ultra && "$artifacts" != "$PWD/build/j36-ultra/artifacts" ]]; then
    legacy="$(mktemp -d build/stage/legacy-j36-ultra.XXXXXX)"
    mv build/j36-ultra "$legacy/"
fi
cat "$artifacts/firmware-version.txt"
printf 'Release: %s\n' "$package"/j36-ultra/mixos-lk.img "$package"/j36-ultra/boot.img "$package"/mixos/mixos-apps.img
python3 device/j36-ultra/build-update.py "$package"
