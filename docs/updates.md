# Diamond updates

Install a matching [boot and apps release](build-and-flash.md) once to get
the local updater. The dashboard and the early installer ship in the board
boot image. The signed apps image supplies the OTA client and initial app
inventory. Boards using the same architecture share their apps.

## Send an update from a computer

For J36 Ultra, build the initial pair with `make -j16 j36-ultra WITH_APPS=1`.
A board-only build refreshes the dashboard package. Use `make apps -j16` for
later app changes. Signed builds require the configured release signing key.
A new build of identical app content may have a newer timestamp and still
have nothing to send.

1. Boot Diamond with a writable SD card or supported USB drive mounted.
   The drive must have space for the selected packages. The exported
   VIRTUA share is separate from the physical update drive.
2. Pair once in **PC Mode / USB Debug** with `./diamond-debug pair` and
   approve the computer on the device. A persistent pairing works over
   Wi-Fi with the cable disconnected. Pairing for one boot expires at restart.
3. Connect the computer and device to the same trusted private IPv4 LAN.
   Run a check, then send the selected update. The normal command discovers
   the device over Wi-Fi and falls back to USB Debug if no LAN connection
   is available. No browser, cloud upload or download mode is involved.

```sh
./flash j36-ultra --ota --list
./flash j36-ultra --ota --check
./flash j36-ultra --ota virtua xbox
```

On LAN and USB, `flash` reuses verified blocks and compresses data when useful.
**MiB sent** measures traffic. **Effective speed** includes reused blocks.
Older receivers need one full transfer of changed components to upgrade.
If you cancel before verification, repeat the command.

Every app depends on `system-runtime`, which includes the Diamond updater.
An apps OTA can update that dependency even when the selected app has identical
content. The running receiver handles the first transfer at its existing speed.
After restart, use `./flash j36-ultra --ota --check` to see the installed
runtime version and transfer features. On compact images, install the current
dashboard first so the boot installer can reuse large unchanged libraries.

Keep power and the update drive connected. After verification, Diamond
shows **Restarting to install**, even while an app is open. A blue bar fills
inside the popup over ten seconds. If the popup is hidden, the countdown
starts over when it returns. Diamond restarts when the bar fills and storage is ready.
To keep working, press **Y** on the J36 Ultra or tap **Restart Later** on a
touchscreen. The verified update stays on the drive and installs on the next
restart with the drive attached. On older builds, choose **Restart now** if prompted.
Wait for Home before staging another update. A cumulative release supersedes
an older managed download, including an apps download followed by a newer
dashboard. Only the selected update installs. All incoming versions must be
newer than every still-pending version they replace. The receiver checks signed
indexes before upload and verifies the contents of both downloads before
switching folders. An interrupted transfer leaves the previous download active.
Equal or newer pending releases and unrecognized folders remain protected.

After a successful installation, Diamond checks the installed dashboard,
apps and component versions against the signed download. It automatically
removes the verified OTA files from the card or USB drive when all selected
components are installed. Cleanup works offline and can finish when you
reinsert the drive. **Restart Later** keeps the download until installation.
Diamond leaves incomplete, modified and manually copied folders without a
matching OTA receipt in place. It also preserves backups made with
`--recover`.

On older receivers, a check can compare versions only. If a pending folder
blocks the first upgrade, restart with the drive attached to complete it or
use a different writable drive. The exported VIRTUA volume is separate.

| Command | Operation |
| --- | --- |
| `./flash j36-ultra --ota` | All newer changed apps and required dependencies |
| `./flash j36-ultra --ota android --dry-run` | Verify local packages offline without contacting a device |
| `./flash j36-ultra --ota windows --check` | Compare with a live device without writing to the drive |
| `./flash j36-ultra --ota --recover --usb` | Preserve a verified, already-installed download under `.diamond-installed-*` without starting an installation |
| `./flash j36-ultra --ota virtua --host 192.168.1.42` | Select a device when broadcasts are blocked or multiple devices respond |
| `./flash j36-ultra --ota xbox --usb` | Force the paired USB Debug transport |
| `./flash j36-ultra --ota dashboard` | Stage the signed dashboard and kernel from `build/package/arm/j36-ultra/update.ctw` |

The dashboard is an explicit, separate board update and requires a newer
signed boot version. J13 also needs the matching `stock-boot.img`. LK is
outside this flow. The J36 has a single bootloader slot. Use the
[host backup and verification procedure](build-and-flash.md#pixi-7-and-j36-ultra)
if LK needs replacement.

Use the same commands with `joinet-j13` or `alcatel-pixi7`. Use
`--arch arm64` for the experimental ARM64 Pixi build. The default source
for apps is `build/package/arm/update/` or `build/package/arm64/update/`.
Use `--source DIR` to point to an extracted signed app catalog or, for
`dashboard`, the extracted board directory. The host needs Python 3,
OpenSSL with Ed25519 support and OpenSSH with `ssh-keygen -Y sign`.

Discovery uses UDP port 47784 and the transfer uses TCP on the same port.
The receiver accepts local subnet peers and authenticates the paired
computer using a fresh challenge. The computer signs the selection again
at commit. The device checks pairing again, verifies the release signatures
and validates every transferred block. This transfer is unencrypted. Use a
trusted network or force USB. A failed authentication never switches to a
different USB device.

## Install over Wi-Fi

1. Connect to Wi-Fi and insert a writable SD card or USB drive. The device
   must support that storage type and mount it read-write.
2. When **An update is available** appears, choose **Download** or **Later**.
   The dashboard checks cybertwip.com while connected. It does not download
   the payload until you approve it.
3. Keep the drive and power connected. After verification, let Diamond
   restart automatically or choose **Restart Later** to defer installation.

The client checks the signed versions again after confirmation. It can skip
app blocks that already match the installed image. Leave an existing manual
`update/` folder intact or move it elsewhere before starting a Wi-Fi download.
If the device lacks working Wi-Fi or a writable mount, use prepared media.

## App dependencies and installed versions

The local sender and the website resolve the same dependency groups. The
device checks signed component indexes before deciding which payloads it
needs. Each installed component has a version floor and, on current builds,
a content digest covering the file stream. Equal content can be skipped
across releases. A changed dependency can be installed even when the app
itself still matches. Older installations without digests use version
checks until a verified update records the content.

| App | Required bundles |
| --- | --- |
| Windows | `system-runtime`, `launcher-runtime`, `windows-runtime` |
| Virtua and Android | `system-runtime`, `launcher-runtime` |
| All other apps, including Xbox (`openxcloud`) | `system-runtime` |

Selecting Virtua with `./flash BOARD --ota virtua` also selects the
Windows, Android runtime and Aurora Store components. They retain separate
signed manifests so the updater can skip unchanged files.

Shared system libraries, glibc and command-line tools travel in the system
bundle. The device installs dependencies first. For manual removable media,
copy the selected app folders **and** their required runtime folders from
the same signed release, once each. Use the generated `contents.txt` for
the folder names. Each folder contains its signed `component.ctw` and
blocks of up to 4 MiB. Preserve the folder structure and leave `full/` on
the computer. File updates preserve files absent from the signed stream.
Use a full replacement to remove obsolete files or change filesystem layout.

These commands inspect a catalog, a single signed folder and a board update.

```sh
python3 device/common/split_ctw.py list build/package/arm/update
python3 device/common/split_ctw.py list build/package/arm/update/books
python3 device/common/split_ctw.py list build/package/arm/alcatel-pixi7/update.ctw
```

The installer verifies signatures, architecture, versions, block hashes and
paths before replacing files on the internal apps filesystem. Each component
has its own installed version. The full image must be newer than every
installed component. The original inventory and offline verity tree describe
the factory image only. After a file update use a complete signed release
for recovery. A delta from the original image can lack required blocks.

## Prepare SD or USB on a computer

Use the matching [signed artifacts](nightly-firmware.md#optional-signed-updates).
For local builds set `DIAMOND_UPDATE_KEY` to the **path** of the matching
Ed25519 signing key. Keep it outside the checkout. Without a configured or
locally provisioned key, the build can still produce raw images. Signed apps
packaging also needs the e2fsprogs `debugfs` utility on the signing host.

| Component | ARM32 source under `build/package/arm/` | Destination on the drive |
| --- | --- | --- |
| Selected apps and required runtimes | `update/<name>/` with all its CTWs | `update/<name>/` |
| Complete apps replacement | Contents of `update/full/`, including `apps.ctw` | `update/` |
| Board boot | `<board>/update.ctw` | `update/update.ctw` |
| J13 boot fallback | `joinet-j13/stock-boot.img` | `update/stock-boot.img` |

For experimental Pixi ARM64 use `build/package/arm64/` throughout. Copy only
the desired components. Keep full and individual apps updates separate.
Include the J13 fallback whenever updating J13 boot.
For faster transfers, [generate a delta](nightly-firmware.md#optional-signed-updates)
against the exact previously installed apps index. Use the complete set of
blocks if you are unsure which version is installed.

Insert the drive before powering on. The boot helper looks for a newer
signed update on SD first, then USB if SD has none. It checks the target,
version and payload before installation. An apps update continues straight
to the dashboard. A boot update replaces the kernel and ramdisk together
and restarts. Equal versions are skipped and older versions are rejected.
If installation is interrupted, keep the same update media available for
retry. Retain the stock recovery files and a working host flash method.

J36 accepts a full update up to the size of the installed layout. Only the
[direct host installation](build-and-flash.md#pixi-7-and-j36-ultra) can
select the expanded layout.
USB host mode, SD and Wi-Fi depend on the board drivers. The current Pixi
USB port runs in peripheral mode. See [board limitations](build-and-flash.md).

## Release and publish

1. Configure [GitHub Actions](nightly-firmware.md) with the signing PEM in
   `DIAMOND_UPDATE_KEY`. The [J13 inputs](nightly-firmware.md#joinet-j13-arm32)
   are bundled in the repository. The service needs public access to the release packs.
2. The monthly workflow uses the last default-branch push through the 25th
   UTC. It runs on the 26th with retries on the 27th and 28th. Later pushes
   enter the next cycle. No source changes means no new release. The release
   includes signed app and runtime packs per architecture, full-image and board
   packs, flash and tool ZIPs, and signed checksums. If tagging a historical revision requires additional permission
   for workflow changes, configure the optional `DIAMOND_RELEASE_TOKEN`.
3. Deploy the cybertwip.com changes with all migrations through
   `migrations/0024_diamond_dependencies.sql` and durable PostgreSQL storage.
   Discard and reimport old app drafts. In **Dashboard → Diamond**, choose a release
   and the apps for each architecture. The importer adds shared dependencies.
   Select **Import and verify**, review the versions and
   digests, then select **Publish selected**. Devices only see published
   components. The website's `DIAMOND.md` covers capacity and resuming imports.

GitHub release packs are for the website importer. Use the extracted CTW
files above for removable media. A new GitHub release alone never changes
the versions served to devices.
