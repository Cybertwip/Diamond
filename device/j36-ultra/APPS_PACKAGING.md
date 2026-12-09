# Compact application packages

Both board pipelines use the same ext4 packager and size `mixos-apps.img` from
their complete staged application trees. The physical J36 ANDROID partition
remains 1,200 MiB at the already verified offset; the Alcatel system partition
retains its separately captured capacity and offsets. Changing image length
does not change either partition table or capacity.

The output layout is the same, but the application bundles differ. J36 includes
its browser, media/game applications and supporting libraries. Alcatel currently
includes the dashboard, utilities and BusyBox runtime. Equal filenames do not
mean those two images contain the same applications or should have equal sizes.

## 1. Build the normal compact package

```sh
make j36-ultra -j16
# Or, for the independently configured Alcatel board:
make alcatel-pixi7 -j16
```

The compact build calculates its initial image size from file blocks, directory
entries, symlink targets and extended attributes. It budgets inodes in proportion
to the actual number of objects instead of the partition capacity. The temporary
filesystem has no journal because both internal apps runtimes mount it read-only
and updates replace the complete image; mutable application data remains in its
existing separate locations.

After populating the image, the builder runs `e2fsck`, shrinks it with
`resize2fs -M`, and rounds the result up to a whole MiB. The default extra
headroom is zero. A final filesystem check and partition-capacity check precede
publication. Every construction and resize operation uses a private regular
file; a fit failure preserves the prior image and report.

Each board retains its existing staged applications, libraries, fonts,
certificates and licenses. This change reduces filesystem overhead without deleting
applications, changing browsers, or converting to a different filesystem.

Starting with the full partition and shrinking afterwards was insufficient:
`resize2fs -M` can retain a large minimum because of the initial filesystem
geometry. The user's J36 report showed compact mode and a 1,200 MiB final image
despite 472,289,280 free bytes. Its 734,693,390 bytes of unique regular-file
payload also explain why it cannot match the small Alcatel bundle merely by
removing unused blocks. The new content-derived starting geometry addresses the
unused-space problem; the exact rebuilt J36 size must be measured from its real
staged applications.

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
    ('Initial filesystem MiB', r['initial_filesystem']['filesystem_bytes'] / 1048576),
    ('Unique source file MiB', r['source_inventory']['unique_regular_file_bytes'] / 1048576),
    ('Filesystem used MiB', r['filesystem']['used_bytes'] / 1048576),
    ('Filesystem free MiB', r['filesystem']['free_bytes'] / 1048576),
    ('MiB saved against full slot', r['bytes_saved_against_full_slot'] / 1048576),
):
    print(f'{label}: {value:g}')
print('Mode:', r['mode'])
print('Layout policy:', r['layout_policy'])
print('Journal:', r['filesystem']['has_journal'])
print('Inodes total/free:', r['filesystem']['total_inodes'], r['filesystem']['free_inodes'])
print('SHA-256:', r['image_sha256'])
PY
```

For Alcatel, change the report path to
`build/reports/arm/alcatel-pixi7/apps-image.json`.

`apps-image.json` is copied from the Linux builder into the separate build
reports directory and included in its `SHA256SUMS`. The portable image directory
contains the image identity in `release.json`. It records the actual filesystem block/inode
counts, initial geometry, achieved shrink size, headroom, source metadata
fingerprint and image hash. `size_breakdown` separates logical source-file bytes,
used filesystem blocks, and free blocks. Logical file lengths do not equal
filesystem usage: files may contain sparse/zero extents, and the filesystem also
stores metadata and extended attributes. The final size depends on the real
application inputs. There is no fixed promised browser saving.

## 3. Account for the installed update verifier

The signed update still authenticates the manifest, entire ROMFS, and every
payload chunk; the installer still checks exact physical partition capacities,
rechecks each write buffer, syncs and verifies readback.

| Package | Apps payload | Installed verifier needed |
| --- | --- | --- |
| `J36CTW01` | Exactly 1,200 MiB | Original or r10-and-later verifier |
| `J36CTW02` | Positive whole-MiB size up to 1,200 MiB | r10-and-later verifier |

An original/r9 verifier rejects a compact CTW02 package. It cannot install the
new verifier from a package it cannot authenticate. For a device still using
that verifier, build one compatible migration package:

```sh
J36_APPS_IMAGE_MODE=legacy make j36-ultra -j16
```

That retains the original full-size filesystem creation policy, including its
journal and inode-density defaults, and produces a CTW01 update with the new
verifier in `boot.img`.
Install it through your existing signed-update flow, allow the update and
reboot to finish, and then use the normal compact build for subsequent updates.
The original private signing key and public verifier key are retained.

Alternatively, `./flash j36-ultra apps` followed by `./flash j36-ultra diamond`
can install a matching new boot/apps pair. The host tool does not reboot by
default; power the device on manually after both writes finish, or pass
`--reboot` to the final `diamond` command. Do not mix kernel/module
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

Actual e2fsprogs tests preserve file bytes, hardlinks, symlinks, executable modes
and copied extended attributes. Real Ed25519 producer/reader tests cover compact and legacy packages,
tampered inputs, geometry bounds, old-verifier rejection of compact packages,
and simulated regular-file installation/readback. No block device was written.

Repackaging the unchanged real r13 Alcatel tree with e2fsprogs 1.47.2 reduced its
image from **146,800,640 bytes (140 MiB) to 5,242,880 bytes (5 MiB)**. All 11
regular files, all directory/file modes, and all extracted file hashes matched;
the 4,621,300-byte logical payload was unchanged. Read-only `e2fsck` passed and
the actual ARM BusyBox identified the journal-free image as `TYPE="ext4"` with
the `MIXOS_APPS` label under QEMU. This checks packaging and runtime filesystem
identification, not physical tablet boot success.

A separate integration fixture uses 256 MiB of non-sparse data and the same
2,270-file, 905-directory, 53-symlink counts as the user's J36 report. It produces
an image below 300 MiB while preserving every path, mode, file hash and link
target. Additional real-filesystem fixtures cover 4,000 exactly-60-byte symlink
targets and 4,000 files with 3,000-byte extended attributes. These are filesystem
regressions, not measurements of the full J36 runtime or either browser. The
user's original J36 report used e2fsprogs 1.47.0; the local integration checks use
1.47.2.
