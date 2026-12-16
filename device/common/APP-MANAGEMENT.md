# Diamond app management

## Recent Apps

- **Pixi 7:** Swipe up from the bottom edge to go to Recent Apps. From an app, this keeps the same session open. Tap its card to resume, or swipe the card upward (or use **Close App**) to end the session. **Back** returns home without ending the session. **Pause** is still available in the app title bar.
- **J36 Ultra:** Press **Menu** from Home when apps are open in the background. Use the D-pad to select a card, **A** to resume, **X** to close, or **B** to return home.
- Closing a card stops that process, not the app installation; it does not delete documents or saved data. Pixi's single display supervisor still retains only one app at a time. J36's existing bounded background stack is unchanged. Cards display app names, not screenshots.

## Android and Windows collections

Copy trusted apps to the public SD volume in PC Mode. Keep each split APK
set or Windows program with its companion files in a separate folder. After
transfers finish, eject the drive on the computer and return to Standard
mode before importing.

- In **Android**, tap a tile to open an installed app. Choose **Add apps**
  to install APK, APKS or XAPK packages from `android/`. Choose **Manage**
  to search, sort or change an app, then **Back to apps** to return.
- In **Windows**, tap a **Portable** tile to launch an EXE from `windows/`.
  Choose **Install MSI** and confirm **Install** to run an installer.
  The collection refreshes when the installer closes. **Installed** tiles
  open programs in their original Wine profiles. **Linux** opens the
  collection of compatible Linux programs.
- **Refresh** rescans the collection. Installed apps and their private
  settings stay on their original SD card. Keep the card inserted while
  the app is open.

## Android Apps storage

These actions are available from **Android → Manage**.

- **Offload App** removes the installed APK/splits and that app's generated ART code. The app stays listed with the same icon and saved data. Close the app first.
- **Restore…** chooses the exact original APK or bundle. For split apps, include the original matching base and each installed split. There is no automatic re-download, and a different version or package cannot inherit the retained data. Keep your original APK files before offloading.
- **Delete App** removes the catalog entry; the confirmation includes a separate checkbox for deleting saved data. Aurora Store remains installed and cannot be offloaded. Core Google compatibility packages cannot be offloaded.
- Offload/install applies to the current SD card; do not detach it while the operation is in progress. If offload stops after its recovery identity was persisted, the entry remains recoverable using the original APK. No formatting, internal-storage migration, or firmware update is involved.
