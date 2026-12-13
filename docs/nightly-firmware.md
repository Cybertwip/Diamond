# Nightly firmware ZIPs

The **Nightly firmware (32-bit)** workflow builds ARM32 firmware for Pixi 7
and J36 Ultra daily at 08:37 UTC. **Nightly firmware (64-bit)** builds and
verifies the experimental Pixi 7 AArch64 profile at 09:17 UTC. J36 Ultra's
CPU is 32-bit and never runs in the 64-bit workflow. Both workflows use
standard runners, run only while the repository is public, and can be
scheduled once their workflow files are on the default branch.

The 64-bit check uses an AArch64 kernel and Box64, with ARMhf BusyBox and
Android compatibility components. The stock bootloader's AArch64 handoff is
unverified and Diamond's flash tool only accepts the ARM32 packages, so this
workflow does not publish a flash ZIP. Its badge reports build verification
only, not hardware boot. Neither scheduled workflow stores firmware ZIPs.

Select **Run workflow** in **Actions → Nightly firmware (32-bit)** to request a
download. Pushes to the review branch `ci/nightly-firmware` also publish ZIPs.
Successful ZIPs appear in **Artifacts** and expire after one day. A ZIP
contains `boot.img`, a local copy of `apps.img` (or `diamond-apps.img` for the
legacy layout) and the board-specific splash (`splash.img` on Pixi 7,
`diamond-lk.img` on J36 Ultra). It also contains
the matching flash loader, `release.json`, `SHA256SUMS` and the version file.
Extract the matching ZIP to `build/package/arm/<board>` in the corresponding
checkout and follow [the flash guide](build-and-flash.md). Some Pixi 7 tablets
need the [switched EDL cable](build-and-flash.md#pixi-7-edl-cable). Nothing is flashed
or deployed by Actions. These builds are not hardware-tested releases.

J36 CI uses `--raw-images-only`. It does **not** produce a signed USB
`update.ctw` or use a signing key. The normal signed J36 build remains the
default outside CI; keep its private signing key off GitHub.

The workflow uses standard GitHub-hosted Ubuntu 24.04 x64 runners. It does not
create Releases or retain remote build caches. Building ARMhf Android ART
needs QEMU ARM binfmt, mount namespaces, passwordless sudo and enough time
and disk space for a Debian cross-build. A failed board build publishes no
ZIP.
