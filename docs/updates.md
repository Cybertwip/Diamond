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
   `DIAMOND_UPDATE_KEY` and the verified J13 input archive URL and digest.
   The service needs public access to the release packs. Confirm permission
   to redistribute the stock J13 boot fallback before publishing.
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
