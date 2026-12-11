# Android and touch USB integration

Targets: Alcatel Pixi 7 / 9006W and J36 Ultra. ARMhf only; ARM64-only APKs are not supported by this build. APK Starter/ATL/ART are compiled from the pinned native source stack, not copied from a desktop binary.

## Build acceptance

- Build on the existing Linux worker with mmdebstrap and ARMhf binfmt/QEMU available. Use the ordinary board make targets.
- The Android build step must produce an ARM32 ELF runtime, ART/dex2oat, launcher, and verified Aurora seed. Missing dependencies, failed compilation, and signature/digest failures are fatal rather than silently omitted.
- Verify both final apps images fit their board limits, and keep the existing firmware until the new images pass the board checks.

## Hardware acceptance (not a claim of completed testing)

1. Flash the matching board build using the existing documented procedure. Open Android Apps. Without an unambiguous writable ext4 SD environment it must fail without creating an internal profile.
2. Insert a backed-up ext4 SD card; launch Android Apps. Verify Aurora is installed from the bundled verified APK, opens, and can install an ARMv7-compatible app, including a split APK. Confirm APK Starter does not permit removing mandatory Aurora.
3. Install an app on card A, exit the runtime, then switch to card B. Verify profiles, installed apps, data, and ART cache are independent and card A retains its data after reinsertion. Never hot-remove during writes.
4. On Alcatel, plug in USB; verify the shared J36 selector opens. Test Charge Only and PC Mode. PC mode must expose only the dedicated 128 MiB FAT image, not SD or raw eMMC. Safely eject the host volume before switching modes. After disconnect verify ACM returns and Storage / USB Share lists the public files.
5. Test both GIP and HID using the touchscreen gamepad and host controller diagnostics. Test button/trigger/stick input, release, and disconnect. Verify Standard Mode restores the ACM interface.
6. Repeat attachment, selection, disconnect, shutdown, and boot cycles. Confirm no stuck gamepad reports, loop mounts, or active mass-storage gadgets. Confirm J36's physical-control selector is unchanged.
