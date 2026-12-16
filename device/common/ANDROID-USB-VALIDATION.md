# Android and touch USB integration

Targets: Alcatel Pixi 7 / 9006W and J36 Ultra. ARMhf only; ARM64-only APKs are not supported by this build. APK Starter/ATL/ART are compiled from the pinned native source stack, not copied from a desktop binary.

## Build acceptance

- Build on the existing Linux worker with mmdebstrap and ARMhf binfmt/QEMU available. Use the ordinary board make targets.
- The Android build step must produce an ARM32 ELF runtime, ART/dex2oat, launcher, and verified Aurora seed. Missing dependencies, failed compilation, and signature/digest failures are fatal rather than silently omitted.
- Verify both final apps images fit their board limits, and keep the existing firmware until the new images pass the board checks. GTK schemas are compiled at image staging; initial Aurora registration does not block the dashboard on first-time ART compilation. ART prepares the verified app when first opened.

## Hardware acceptance (not a claim of completed testing)

1. Flash the matching board build using the existing documented procedure. Open Android Apps. Without an unambiguous writable ext4 SD environment it must fail without creating an internal profile.
2. Insert a backed-up ext4 SD card; launch Android Apps. Verify Aurora is installed from the bundled verified APK, opens, and can install an ARMv7-compatible app, including a split APK. Confirm APK Starter does not permit removing mandatory Aurora.
3. Install an app on card A, exit the runtime, then switch to card B. Verify profiles, installed apps, data, and ART cache are independent and card A retains its data after reinsertion. Never hot-remove during writes.
4. On Alcatel, connect a wall adapter and verify Charge Only appears without a popup. Connect a computer and wait for enumeration. Verify the shared selector offers only PC Mode, Charge Only, and Gamepad. Dismiss the popup and verify Standard mode remains active. Neither the row nor the footer should mention GIP or HID. Test Charge Only and PC Mode. Confirm PC Mode with a disposable card and a trusted host that supports its filesystem. Verify Finder mounts DIAMOND as FAT32 on an ext4-backed card. Browse the same files in Storage during transfer and verify that private ext4 profiles stay off the USB disk. Safely eject the host volume before switching modes. After disconnect verify ACM returns and Storage / DIAMOND lists the public files.
5. Under **Settings → GAMEPAD**, select **Human Interface**. Connect a data cable and select **Gamepad**. On the Mac, look for a Generic Desktop / Game Pad HID device (for example via `hidutil list`), then verify input and release for both sticks, D-pad, buttons, and triggers in the app you intend to use. Select **Exit Gamepad** on the touchscreen controller and verify that Standard mode and ACM return. Select **Input Protocol** and repeat on a GIP-capable host. Check the HID fallback on a host without a GIP driver and confirm that native GIP input releases the HID controls. The preference is used the next time Gamepad is selected and should survive a reboot. Test HID host recognition and recognition in the target game separately.
6. Repeat attachment, selection, disconnect, shutdown, and boot cycles. Confirm no stuck gamepad reports, loop mounts, or active mass-storage gadgets. On J36, repeat with physical controls and confirm the existing PC-debug option remains independent of the GAMEPAD setting. Use the app card that contains the gamepad helper.

## App folders on the Pixi 7

1. Use [PC Mode](../alcatel-9006w/USB-DEBUG.md#transferring-files-in-pc-mode) with a writable ext4 SD card installed. Check that Storage shows a single DIAMOND entry before export. Create `android/`, `windows/` and `books/` if missing.
2. Copy a trusted APK to `android/`, then an MSI to `windows/` and a second MSI with its CAB files to `windows/Editor/`. Put a portable Windows app and its libraries together in `windows/Player/`. Eject DIAMOND before switching modes.
3. Open **Android → Add apps** while Aurora Store is being checked. Browse a nested folder and return with **Back**. Select the APK to install it. Tap the installed tile to launch the app, then check that **Manage → Back to apps** returns to the collection.
4. Open Windows. Check that the portable app and both **Install MSI** tiles appear automatically and that CAB files are absent. Use **Add apps** to enter the Player folder. Verify the portable app can read its companion files. Cancel the first install prompt, then confirm **Install** on the next attempt. Check that the **Installed** tile launches the program after removing the MSI.
5. Hold a tile or hold the selection button. Confirm that releasing it leaves the options open. Choose **Arrange**, move a tile to the first position and check that the grid fills the gap. Choose **Done**, reopen the launcher and verify the order persisted on that card. Switch cards and verify their profiles are independent. Without a writable ext4 card, verify that neither launcher creates a private profile on internal storage.
