# Pixi 7 application image integrity (r22.3.65)

New full builds create a compact, journal-free ext4 filesystem followed by a
Linux dm-verity format-1 SHA-256 tree on the existing system partition. The
4096-byte data and hash block size is fixed. The tree is root-first, has no
on-disk superblock, and starts immediately after the filesystem. Zero padding
after the tree rounds the flash file to a whole MiB; it is not mapped as data
or part of the hash tree and is checked by the offline verifier. The trusted
boot ramdisk's `/etc/diamond-apps.conf` pins the data block count, root digest,
salt, filesystem UUID, release identity, and captured partition geometry.

## Build and installation

The normal Multipass build provisions `cryptsetup-bin` alongside the existing
`e2fsprogs` dependency. Native Linux builders must provide both tools. The builder retains e2fsck, source inventory and link
policy checks, performs a full top-down authentication of the sealed image,
and requires an independent `veritysetup verify` before publication. Release
publication again authenticates the image using the matching configuration.
The existing Qualcomm flasher retains full SHA-256 readback checks for each
flashed image. Flash both apps and boot from the same successful release;
never reboot in between these two writes. No new partitions are created.

## Normal boot

The existing board/GPT, partition geometry and device-node checks remain.
The static trusted ARM32 helper opens a single read-only verity mapping by
UUID. The mount script checks the filesystem UUID through that mapped device
and reads a small authenticated release marker. It binds only the verified
read-only filesystem. It does not run `apps-verify` on new releases. A failed
mapping, UUID check, or mount leaves the embedded dashboard/USB recovery
available and never falls back to unchecked raw ext4. The normal kernel
verity policy returns an I/O error for corrupt data; no ignore-corruption,
ignore-zero-blocks, or check-at-most-once option is enabled.

Older boot contracts still use their original full inventory/hash verification;
partial new verity contracts are rejected. The new image and boot are a pair.

## Update/OTA contract

The existing Pixi7 offline flash/update path is unchanged except for the new
sealed image format and publication verification. There is not a native
Pixi7 OTA updater in the source used for this change. A future updater must
first authenticate the new boot/release metadata using its update-signature
policy, verify the exact complete image against its trusted pinned config,
then install and verify readback of the matching image pair. Do not update the
live mapped partition in place. Do not treat a root hash stored beside an
untrusted download as a signature.

Offline image verification (regular image or exact regular readback file):

```sh
python3 device/alcatel-9006w/apps_verity.py verify \
  build/package/arm/alcatel-pixi7/diamond-apps.img \
  build/reports/arm/alcatel-pixi7/apps-runtime.conf
```

Explicit maintenance/recovery file-inventory verification on an already
verified mount, if requested:

```sh
release=$(/bin/busybox sed -n 's/^release_id=//p' /etc/diamond-apps.conf)
manifest=$(/bin/busybox sed -n 's/^manifest_sha256=//p' /etc/diamond-apps.conf)
/sbin/diamond-target apps-verify /run/diamond-apps "$release" "$manifest"
```

## Check boot

```sh
cat /run/diagnostics/boot-timing.log
cat /run/diagnostics/apps.log
cat /proc/mounts | /bin/busybox grep -E 'diamond-apps|/opt/diamond'
for d in /sys/class/block/dm-*; do
    [ -d "$d/dm" ] || continue
    cat "$d/dm/name" "$d/ro" "$d/size"
done
/bin/busybox dmesg | /bin/busybox grep -Ei 'device-mapper|dm-verity|verity|I/O error'
```

The integrity root is only as trustworthy as the boot/release distribution
chain. This change does not claim to add hardware verified boot or a new OTA
signature trust chain. It does not alter OEM firmware, radio, SMP, or shutdown
policy. Live kernel activation and boot timing require device testing.
