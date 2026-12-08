# Compact J36 application packages

The current build sizes `mixos-apps.img` from the complete staged application tree.
The physical ANDROID partition remains 1,200 MiB at the already verified offset.
Changing image length does not change the partition table or its capacity.

## 1. Build the normal compact package

```sh
make j36-ultra -j16
```

The build populates a temporary ext4 image, checks it with `e2fsck`, shrinks it
with `resize2fs -M`, then adds 32 MiB of extra space, rounded up to MiB and
bounded by the existing partition. It checks the resulting filesystem again
before publishing it. The apps filesystem is mounted read-only; downloads and
mutable application state use their existing separate locations.

The same browser, applications, libraries, fonts, certificates and licenses are
staged. This change removes fixed image padding; it does not remove application
features or substitute a different browser.

## 2. Read the actual size report

```sh
python3 - <<'PY'
import json
from pathlib import Path
p = Path('build/reports/arm/j36-ultra/apps-image.json')
r = json.loads(p.read_text())
for label, value in (
    ('Image MiB', r['image_bytes'] / 1048576),
    ('Partition MiB', r['partition_capacity_bytes'] / 1048576),
    ('MiB removed from full-slot padding', r['bytes_saved_against_full_slot'] / 1048576),
    ('Filesystem free MiB', r['filesystem']['free_bytes'] / 1048576),
):
    print(f'{label}: {value:g}')
print('Mode:', r['mode'])
print('SHA-256:', r['image_sha256'])
PY
```

`apps-image.json` is copied from the Linux builder into the separate build
reports directory and included in its `SHA256SUMS`. The portable image directory
contains the image identity in `release.json`. It records the actual filesystem block/inode
counts, achieved shrink size, headroom, source metadata fingerprint and image
hash. The final size depends on your real ARMhf application inputs. There is no
fixed promised browser saving.

## 3. Account for the installed update verifier

The signed update still authenticates the manifest, entire ROMFS, and every
payload chunk; the installer still checks exact physical partition capacities,
rechecks each write buffer, syncs and verifies readback.

| Package | Apps payload | Installed verifier needed |
| --- | --- | --- |
| `J36CTW01` | Exactly 1,200 MiB | Original or r10 verifier |
| `J36CTW02` | Positive whole-MiB size up to 1,200 MiB | r10 verifier |

An original/r9 verifier rejects a compact CTW02 package. It cannot install the
new verifier from a package it cannot authenticate. For a device still using
that verifier, build one compatible migration package:

```sh
J36_APPS_IMAGE_MODE=legacy make j36-ultra -j16
```

That produces a full-size CTW01 update with the new verifier in `boot.img`.
Install it through your existing signed-update flow, allow the update and
reboot to finish, and then use the normal compact build for subsequent updates.
The original private signing key and public verifier key are retained.

Alternatively, `./flash j36-ultra apps` followed by `./flash j36-ultra diamond`
can install a matching new boot/apps pair. The host tool does not reboot; power
the device on manually after both writes finish. Do not mix kernel/module
generations. The host flasher already accepts bounded apps images within the
fixed slot; see the root README's internal-apps installation procedure.

## Browser status

The request to replace Firefox with current Ladybird is blocked by Ladybird's
unconditional 64-bit engine assumptions. Both current board builds use ARM32.
Firefox remains the J36 browser. Alcatel now has a compact apps filesystem
for its dashboard and utilities, but no packaged browser. See [LADYBIRD_COMPATIBILITY.md](LADYBIRD_COMPATIBILITY.md) for
the inspected source commit, concrete pointer/address-space restrictions and
the work required for a real port. This package does not claim that replacement
is complete or that Ladybird has been measured as smaller on these devices.

## Validation boundary

Actual e2fsprogs tests preserve file bytes, hardlinks, symlinks and executable
modes. Real Ed25519 producer/reader tests cover compact and legacy packages,
tampered inputs, geometry bounds, old-verifier rejection of compact packages,
and simulated regular-file installation/readback. No block device was written.

A 4,194,368-byte synthetic tree produced a 91 MiB compact image and a 1,200 MiB
legacy image with identical extracted payload hashes. This is a filesystem
mechanics test, not a measurement of the full J36 runtime or either browser.
