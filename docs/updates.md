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

## Look up a CTW file

Open `build/package/arm/update/contents.txt` for ARM32 or
`build/package/arm64/update/contents.txt` for ARM64. Search for an app name
or paste a hashed filename. The list shows which apps and shared components
have file data in each 4 MiB block. One app can span several blocks and a
single block can contain several apps. Install the complete signed set or
a matching delta. The text list is optional and the device ignores it.

To inspect a signed update on the host, run one of these commands.

```sh
python3 device/common/split_ctw.py list build/package/arm/update/apps.ctw
python3 device/common/split_ctw.py list build/package/arm/alcatel-pixi7/update.ctw
```

You can replace `apps.ctw` with an individual block filename in the same
directory. The command checks the signed index and matching `apps.img`.
Use `--image /path/to/apps.img` if you moved the image. File mapping uses
`debugfs` from e2fsprogs in read-only mode. Board updates identify their
target, architecture, version and boot image digest without an apps image.

## Prepare SD or USB on a computer

Use the matching [signed artifacts](nightly-firmware.md#optional-signed-updates).
For local builds set `DIAMOND_UPDATE_KEY` to the **path** of the matching
Ed25519 signing key. Keep it outside the checkout. Without a configured or
locally provisioned key, the build can still produce raw images.

| Component | ARM32 source under `build/package/arm/` | Destination on the drive |
| --- | --- | --- |
| Shared apps | Contents of `update/`, including `apps.ctw` and its blocks | `update/` |
| Board boot | `<board>/update.ctw` | `update/update.ctw` |
| J13 boot fallback | `joinet-j13/stock-boot.img` | `update/stock-boot.img` |

For experimental Pixi ARM64 use `build/package/arm64/` throughout. Copy only
the desired components. Include the J13 fallback whenever updating J13 boot.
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

The J36 apps slot is 1,200 MiB. A larger image cannot be installed there.
USB host mode, SD and Wi-Fi depend on the board drivers. The current Pixi
USB port runs in peripheral mode. See [board limitations](build-and-flash.md).

## Release and publish

1. Configure [GitHub Actions](nightly-firmware.md) with the signing PEM in
   `DIAMOND_UPDATE_KEY`. The [J13 inputs](nightly-firmware.md#joinet-j13-arm32)
   are bundled in the repository. The service needs public access to the release packs.
2. The monthly workflow uses the last default-branch push through the 25th
   UTC. It runs on the 26th with retries on the 27th and 28th. Later pushes
   enter the next cycle. No source changes means no new release. The release
   contains six signed-component packs, nine flash or tool ZIPs and signed
   checksums. If tagging a historical revision requires additional permission
   for workflow changes, configure the optional `DIAMOND_RELEASE_TOKEN`.
3. Deploy the cybertwip.com changes with `migrations/0016_diamond.sql` and
   durable PostgreSQL storage. In **Dashboard → Diamond**, choose a release
   and components, select **Import and verify**, review the versions and
   digests, then select **Publish selected**. Devices only see published
   components. The website's `DIAMOND.md` covers capacity and resuming imports.

GitHub release packs are for the website importer. Use the extracted CTW
files above for removable media. A new GitHub release alone never changes
the versions served to devices.
