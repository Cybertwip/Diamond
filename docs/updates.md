# Diamond updates

Install a matching [boot and apps release](build-and-flash.md) once to get
the split updater and Wi-Fi client. Both the updater and dashboard live in
boot. Apps are shared by boards using the same architecture.

## Install over Wi-Fi

1. Connect to Wi-Fi and insert a writable SD card or USB drive. The device
   must support that storage type and mount it read-write.
2. When **An update is available** appears, choose **Download** or **Later**.
   The dashboard checks cybertwip.com while connected. It does not download
   the payload until you approve it.
3. Keep the drive attached. Choose **Restart now** or leave installation
   until the next startup. Keep power connected while installing.

The client checks the signed versions again after confirmation. It can skip
app blocks that already match the installed image. Leave an existing manual
`update/` folder intact or move it elsewhere before starting a Wi-Fi download.
If the device lacks working Wi-Fi or a writable mount, use prepared media.

## Update just one app

Use `build/package/arm/update/` for ARM32 or `build/package/arm64/update/`
for ARM64. Open `contents.txt` for the available folder names, sizes and block
counts. Each folder contains a signed `component.ctw` and its own blocks of
up to 4 MiB. The same folder works on all boards with that architecture
and a component-capable boot image.

For example, to update only Books and Camera on ARM32, start with an empty
`update/` folder on the drive and copy these two directories intact.

```text
update/
  books/
    component.ctw
    <hash>.ctw
  camera/
    component.ctw
    <hash>.ctw
```

To install Books alone, copy only `books/`. Do not flatten the folders.
Leave `full/` on the computer. If an app requires a new shared library, include
the corresponding library folder from the same release. The updater replaces
the files in each signed stream. It preserves files absent from that stream.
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
| Selected apps | `update/<name>/` with all its CTWs | `update/<name>/` |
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
   includes one signed pack per app and architecture, full-image and board
   packs, flash and tool ZIPs, and signed checksums. If tagging a historical revision requires additional permission
   for workflow changes, configure the optional `DIAMOND_RELEASE_TOKEN`.
3. Deploy the cybertwip.com changes with `migrations/0016_diamond.sql` and
   durable PostgreSQL storage. In **Dashboard → Diamond**, choose a release
   and the app folders for each architecture, select **Import and verify**, review the versions and
   digests, then select **Publish selected**. Devices only see published
   components. The website's `DIAMOND.md` covers capacity and resuming imports.

GitHub release packs are for the website importer. Use the extracted CTW
files above for removable media. A new GitHub release alone never changes
the versions served to devices.
