# Diamond app management

## Recent Apps

- **Pixi 7:** Swipe up from the bottom edge to go to Recent Apps. From an app, this keeps the same session open. Tap its card to resume, or swipe the card upward (or use **Close App**) to end the session. **Back** returns home without ending the session. **Pause** is still available in the app title bar.
- **J36 Ultra:** Press **Menu** from Home when apps are open in the background. Use the D-pad to select a card, **A** to resume, **X** to close, or **B** to return home.
- Closing a card stops that process, not the app installation; it does not delete documents or saved data. Pixi's single display supervisor still retains only one app at a time. J36's existing bounded background stack is unchanged. Cards display app names, not screenshots.

## Android, Windows and Virtua collections

Copy trusted apps to the public SD volume in PC Mode. Keep each split APK
set or Windows program with its companion files in a separate folder. After
transfers finish, eject the drive on the computer and return to Standard
mode before importing.

- Tap a tile or press the selection button to launch it. Hold a tile or
  hold the selection button for options. A secondary click or the Menu
  key opens the same menu. Choose **Close** to leave.
- The collections update automatically. Use **Add apps** to browse the
  SD card, open nested folders or select a package directly. The path at
  the top tracks your location. **Back** returns to the previous folder
  and then to the collection.
- Choose **Arrange**, then tap the new position for the selected tile.
  You can also drag tiles while arranging. Other tiles shift to fill the
  space. The first slot is double width. Choose **Done** to save to this
  card, **Cancel** to discard edits, or **Reset** followed by **Done** to
  restore catalog order.
- In **Android**, use **Add apps** to install APK, APKS or XAPK packages
  from `android/`. Keep all parts of a split APK in the same folder.
  You can browse while the launcher checks Aurora Store.
  Hold a tile and choose **Manage** to search, sort or
  change an app, then **Back to apps** to return.
- In **Windows**, tap a **Portable** tile to launch an EXE from `windows/`.
  If the EXE is a 7-Zip self-extractor with a single matching program name
  inside it, Windows unpacks the program and its companion files into the
  private SD profile. The first launch shows progress. Later launches of
  the same package reuse those files and keep local saves. Leave the EXE
  in `windows/` so its tile stays available.
  Choose **Install MSI** and confirm **Install** to run an installer.
  The collection refreshes when the installer closes. **Installed** tiles
  open programs in their original Wine profiles. The launcher reads
  embedded EXE icons. A matching `.ico` or `.png` beside an EXE or MSI
  can supply artwork when the file has none.
- **Virtua** replaces Games on Home. Put Linux apps in `virtua/` on the
  public volume. Create the folder when adding apps to an older card.
  The collection also reads the existing `games/` library and installed
  Linux apps in the private profile. **Game library** opens the original
  game browser. Media, Windows and Android have their own Home tiles.
- Keep each Linux executable with its libraries and data. A local
  `.desktop` file can declare a name, relative executable path and icon.
  Virtua also looks for artwork beside the program, including `icon.png`.
  A Linux app without artwork keeps its label and a blank icon area.
- Installed apps, tile order and private settings stay on the original
  SD card. Keep it inserted while the app is open.

## Android Apps storage

Hold an Android tile and choose **Manage** for these actions.

- **Offload App** removes the installed APK/splits and that app's generated ART code. The app stays listed with the same icon and saved data. Close the app first.
- **Restore…** chooses the exact original APK or bundle. For split apps, include the original matching base and each installed split. There is no automatic re-download, and a different version or package cannot inherit the retained data. Keep your original APK files before offloading.
- **Delete App** removes the catalog entry; the confirmation includes a separate checkbox for deleting saved data. Aurora Store remains installed and cannot be offloaded. Core Google compatibility packages cannot be offloaded.
- Offload/install applies to the current SD card; do not detach it while the operation is in progress. If offload stops after its recovery identity was persisted, the entry remains recoverable using the original APK. No formatting, internal-storage migration, or firmware update is involved.
