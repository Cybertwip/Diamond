# Pixi 7 application image integrity

New full builds create a compact, journal-free ext4 filesystem followed by a
Linux dm-verity format-1 SHA-256 tree on the existing system partition. The
4096-byte data and hash block size is fixed. The tree is root-first, has no
on-disk superblock, and starts immediately after the filesystem. Zero padding
after the tree rounds the flash file to a whole MiB. The offline verifier checks this padding separately. The trusted
boot ramdisk's `/etc/diamond-apps.conf` pins the data block count, root digest,
salt, filesystem UUID, release identity, and captured partition geometry.

## Build and installation

The normal Multipass build provisions `cryptsetup-bin` alongside the existing
`e2fsprogs` dependency. Native Linux builders must provide both tools. The builder retains e2fsck, source inventory and link
policy checks, performs a full top-down authentication of the sealed image,
and requires an independent `veritysetup verify` before publication. Release
publication again authenticates the image using the matching configuration.
Add `--verify` to each flash command for full SHA-256 readback. The default
skips post-write verification. Flash both apps and boot from the same successful release.
Never reboot in between these two writes. No new partitions are created.

## Normal boot

The host checks the application image at build and flash time. Boot checks the
board, partition geometry, device node and ext4 UUID. It mounts the partition
directly with `ro,noload,nodev,nosuid` and reads small release and architecture
markers. Missing or mismatched media leaves the embedded dashboard available.
Boot performs no full-file hash, fsck or dm-verity mapping. Corruption after a
successful flash may go undetected.

## Offline verification

Run the following with the image or an exact readback file and its matching
boot configuration. For an ARM64 build, replace both `arm` paths with `arm64`.

```sh
python3 device/alcatel-9006w/apps_verity.py verify \
  build/package/arm/apps.img \
  build/stage/reports/arm/alcatel-pixi7/apps-runtime.conf
```

For startup diagnostics, inspect `/run/diagnostics/boot-timing.log`,
`/run/diagnostics/apps.log` and `/proc/mounts` on the tablet.
