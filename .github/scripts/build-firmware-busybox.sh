#!/usr/bin/env bash
# SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
# Resolve the latest supported Debian source, then build Diamond's applet set.
set -euo pipefail
root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd -P)
output=${1:?Usage: build-firmware-busybox.sh OUTPUT_DIRECTORY}
compiler=${CROSS_COMPILE:-arm-linux-gnueabihf-}
command -v "${compiler}gcc" >/dev/null
mkdir -p -- "$output"
output=$(cd -- "$output" && pwd -P)
work=$(mktemp -d "${RUNNER_TEMP:-/tmp}/diamond-busybox-source.XXXXXXXX")
trap 'rm -rf -- "$work"' EXIT
keyring="$work/debian-archive-keyring.gpg"
keyroot="$root/device/alcatel-9006w/keys"
install -m 0644 "$keyroot/debian-archive-keyring.gpg" "$keyring"
python3 - "$keyring" "$keyroot/debian-archive-keyring.json" <<'PY'
import hashlib, json, pathlib, sys
key, receipt = map(pathlib.Path, sys.argv[1:])
if hashlib.sha256(key.read_bytes()).hexdigest() != json.loads(receipt.read_text())["keyring_sha256"]:
    raise SystemExit("Unexpected Debian archive keyring")
PY
mkdir -p "$work/"{lists/partial,archives/partial,source}
touch "$work/status"
cat > "$work/sources.list" <<EOF
deb-src [signed-by=$keyring] https://deb.debian.org/debian trixie main
deb-src [signed-by=$keyring] https://deb.debian.org/debian trixie-updates main
deb-src [signed-by=$keyring] https://deb.debian.org/debian-security trixie-security main
EOF
apt=(
  -o "Dir::Etc::sourcelist=$work/sources.list" -o Dir::Etc::sourceparts=-
  -o "Dir::State::lists=$work/lists" -o "Dir::State::status=$work/status"
  -o "Dir::Cache::archives=$work/archives"
  -o "Dir::Cache::pkgcache=$work/pkgcache.bin" -o "Dir::Cache::srcpkgcache=$work/srcpkgcache.bin"
  -o Acquire::Languages=none -o Acquire::Retries=2 -o APT::Update::Error-Mode=any
)
apt-get "${apt[@]}" update -qq
(cd "$work/source"; apt-get "${apt[@]}" source --only-source busybox)
sources=("$work/source"/busybox-*/)
[[ ${#sources[@]} == 1 && -f ${sources[0]}/Makefile ]]
src=${sources[0]}
version=$(cd "$src" && dpkg-parsechangelog -S Version)
# Apply the audited source fixes only to the Debian source revision tested.
# This does not pin resolution: a newer authenticated Debian release still builds.
warning_patch=
if [[ $version == 1:1.37.0-6 ]]; then
  warning_patch="$root/.github/scripts/patches/busybox-1.37.0-6-warnings.patch"
  patch -d "$src" -p1 --batch --forward --fuzz=0 -i "$warning_patch"
fi
export SOURCE_DATE_EPOCH
SOURCE_DATE_EPOCH=$(cd "$src" && dpkg-parsechangelog -S Timestamp)
mk=(make -C "$src" ARCH=arm CROSS_COMPILE="$compiler")
"${mk[@]}" -s defconfig >/dev/null
# Debian's prebuilt busybox-static omits blkid, which Diamond's apps volume
# requires. Start with upstream defconfig and retain all legacy diagnostics.
sed -i -E 's/^# CONFIG_(STATIC|NUKE|RFKILL) is not set$/CONFIG_\1=y/' "$src/.config"
"${mk[@]}" -s oldconfig </dev/null >/dev/null
for option in STATIC BLKID CTTYHACK MDEV NUKE RFKILL; do
  grep -qx "CONFIG_${option}=y" "$src/.config"
done
# Keep successful compiler output in the normal Actions log, not an artifact.
set +e
"${mk[@]}" -j"${DIAMOND_JOBS:-3}" 2>&1 | tee "$work/build.log"
statuses=("${PIPESTATUS[@]}")
set -e
status=${statuses[0]}
if (( status == 0 && statuses[1] != 0 )); then status=${statuses[1]}; fi
if [[ -n ${GITHUB_STEP_SUMMARY:-} ]]; then
  python3 "$root/.github/scripts/summarize-firmware-build.py" "$work/build.log" "$status" "$GITHUB_STEP_SUMMARY" --busybox || true
fi
if (( status != 0 )); then exit "$status"; fi

helper="$root/device/alcatel-9006w/prepare-busybox.py"
python3 "$helper" --arch arm --source "$src/busybox" --output "$output/busybox"
install -m 0644 "$src/.config" "$output/busybox.config"
install -m 0644 "${BASH_SOURCE[0]}" "$output/build-firmware-busybox.sh"
install -m 0644 "$src/LICENSE" "$output/COPYING"
mkdir "$output/debian-source"
install -m 0644 "$work/source"/busybox_*.{dsc,tar.*} "$output/debian-source/"
if [[ -n $warning_patch ]]; then
  install -m 0644 "$warning_patch" "$output/debian-source/"
fi
python3 - "$root" "$output" "$version" "$("${compiler}gcc" -dumpfullversion)" <<'PY'
import hashlib, importlib.util, json, pathlib, sys
root, out = map(pathlib.Path, sys.argv[1:3])
sys.path.insert(0, str(root / "device/alcatel-9006w"))
spec = importlib.util.spec_from_file_location("busybox_prepare", root / "device/alcatel-9006w/prepare-busybox.py")
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
data = (out / "busybox").read_bytes()
module._initramfs.require_full_runtime_applets(data)
missing = [a for a in module._initramfs.CONSOLE_APPLETS if b"\0" + a.encode() + b"\0" not in data]
if missing:
    raise SystemExit("BusyBox lacks required console applets: " + ", ".join(missing))
path = out / "busybox.provenance.json"
meta = json.loads(path.read_text())
meta["origin"] = {
    "kind": "debian-source-build",
    "source_package": "busybox",
    "source_version": sys.argv[3],
    "source_tracker_url": "https://tracker.debian.org/pkg/busybox",
    "compiler_version": sys.argv[4],
    "configuration_sha256": hashlib.sha256((out / "busybox.config").read_bytes()).hexdigest(),
    "source_sha256": {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted((out / "debian-source").iterdir())},
}
path.write_text(json.dumps(meta, indent=2, sort_keys=True) + "\n")
PY
(cd "$output"; sha256sum busybox busybox.provenance.json > SHA256SUMS)
printf 'BusyBox Debian source %s validated for both ARMhf boards.\n' "$version"
