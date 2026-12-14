# Native 7-Zip companion

The normal ARM32 app builds for J36 Ultra and Alcatel Pixi 7 use the official
[7-Zip 26.06 release](https://github.com/ip7z/7zip/releases/tag/26.06).
`prepare-sevenzip.py` pins the release tarball and corresponding source
tarball by exact length and SHA-256. It selects only upstream `7zzs` and
checks that it is ARM EABI5 hard-float, with no ELF interpreter or dynamic
table. It never selects the adjacent dynamic `7zz` binary. The unchanged
static executable is installed as `7zz` with a relative `7z` alias.

| Board | Native executable in a complete firmware release |
| --- | --- |
| J36 Ultra | `/usb/system/bin/7zz` on the read-only apps volume; `/usb/system/bin/7z` is also available to a shell on that system |
| Pixi 7 | `/opt/diamond/runtime/usr/bin/7zz` on the verified apps volume. A tiny `/bin/7zz` BusyBox-shell shim and `/bin/7z` link forward to it |

This is an external command next to BusyBox, not a new BusyBox applet. Only
the tiny Pixi shell forwarder touches its ramdisk; the binary, source
archive, license notice and `UPSTREAM.json` receipt all live in apps.
A recovery image without its matching apps volume cannot run the tool.

Both builds reuse the download cache under `DIAMOND_SHARED_BUILD_CACHE`
when provided by the normal build worker. The cache is reverified before
reuse. The 7-Zip LGPL/BSD/unRAR terms are in the unmodified upstream
`License.txt` shipped with the corresponding pinned source in each apps
image. This adds no separate target libraries or package-manager calls.

## Extracting from Storage

In the dashboard's **Storage** browser, choose **Extract** on an archive.
The touch dashboard also shows an **Extract** badge; the normal Play action
for zipped ROMs is unchanged. ZIP, 7z, RAR, TAR, gzip, bzip2, xz and zstd
extensions are recognized, including compressed TAR combinations such as
`.tar.gz`. A notification shows preparation, progress when the engine
reports it, and completion or failure. It does not pause dashboard input.

The result is a new adjacent folder; an existing destination is never
overwritten. The archive remains unchanged. Extraction needs a writable
local volume, not one exported to a computer or a read-only view. Encrypted
or multipart archives that need a password or extra setup are not supported
by the dashboard. Dashboard extraction is limited to one job, at most
32,768 entries, 2 GiB per file and 4 GiB of extracted data per stage.
A restricted source may need additional space for a temporary copy.

The dashboard runs the real static engine in private mount and network
namespaces, with read-only executable/source, a temporary writable output,
and no privileged user identity. Links or special files are not published.
The shell commands are regular CLI tools; they do not imply this dashboard
confinement.

## Device smoke test

1. Update the matching OS and apps images. Open a writable local Storage
   volume and extract ordinary ZIP, 7z and TAR.GZ files with known contents.
2. Confirm dashboard navigation still works, the notification reaches
   success, and the browser shows the new folder. Re-extract the same file
   and verify the existing output and original archive remain unchanged.
3. Try an invalid or encrypted archive and a read-only volume. The dashboard
   should report an error, not leave a published output folder.
4. On J36, switching to PC Mode during local work must cancel extraction
   before the USB export owns the volume. On Pixi, Storage lists the SD card once as DIAMOND. Archive extraction is unavailable on removable volumes.
