# Nightly firmware ZIPs

The **Nightly firmware** Actions workflow builds ARM32 firmware independently
for Pixi 7 and J36 Ultra. GitHub runs the daily build at 08:37 UTC once the
workflow is on the default branch. Scheduled runs report build status but do
not store ZIPs. This workflow runs only while the repository is public.

Select **Run workflow** in **Actions → Nightly firmware** to request a
download. Pushes to the review branch `ci/nightly-firmware` also publish ZIPs.
Successful ZIPs appear in **Artifacts** and expire after one day. A ZIP
contains `boot.img` (Diamond), `diamond-apps.img` (apps) and the board-specific
splash (`splash.img` on Pixi 7; `diamond-lk.img` on J36 Ultra). It also contains
the matching flash loader, `release.json`, `SHA256SUMS` and the version file.
Extract the matching ZIP to `build/package/arm/<board>` in the corresponding
checkout and follow [the flash guide](build-and-flash.md). Nothing is flashed
or deployed by Actions. These builds are not hardware-tested releases.

J36 CI uses `--raw-images-only`. It does **not** produce a signed USB
`update.ctw` or use a signing key. The normal signed J36 build remains the
default outside CI; keep its private signing key off GitHub.

The workflow uses standard GitHub-hosted Ubuntu 24.04 x64 runners. It does not
create Releases or retain remote build caches. Building ARMhf Android ART
needs QEMU ARM binfmt, mount namespaces, passwordless sudo and enough time
and disk space for a Debian cross-build. A failed board build publishes no
ZIP.
