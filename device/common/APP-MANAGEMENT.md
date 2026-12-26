# Diamond app management

## Recent Apps

On a touchscreen, swipe up from the bottom of an app to see a preview.
The app stays open. Tap the preview to return to it.

- Swipe up **from the bottom edge again** to return to the first dashboard
  tile. You can also tap the space outside the preview.
- Swipe up **on the preview itself** to close the app.
- From Settings, Storage or another dashboard page, swipe up from the bottom
  edge to return to the first tile. Swipe up from that tile to see the open
  app again.
- Swipe down from the status bar for the keyboard. In Xbox, Games and NeoGeo,
  the left half controls the keyboard and the right half controls the gamepad.

On **J36 Ultra**, press **Menu** twice to leave an app open and return to Home.

- The first press shows the current app alongside the apps already in
  the background. Use the D-pad or left stick to select a preview.
  Press **A** or **Start** to switch to it, **X** to close it, or
  **Menu** or **B** to return to Home.
- From Home, press **Menu** to open Recent Apps. Use the D-pad to select a
  preview. Press **A** or **Start** to resume, **X** to close the selected
  app, or **B** or **Menu** to leave Recent Apps.
- You can also reopen the same tile on Home. In either case, the saved
  preview expands to fill the screen without showing the Diamond spinner.

Touch devices keep one session open. J36 Ultra keeps up to three apps in
the background and closes the oldest when you put a fourth there. Low
memory can close a background app sooner. A closed app starts fresh the
next time you open it. Leaving Camera ends capture. Closing an app keeps
its installation, documents and saves.

## Android, Windows and Virtua collections

Copy trusted apps to the public SD volume in PC Mode. Keep each split APK
set or Windows program with its companion files in a separate folder. After
transfers finish, eject the drive on the computer and return to Standard
mode before importing.

The selected tile has a blue highlight. When animations are enabled,
sparkles travel around its border. On J36 Ultra, use the D-pad or left
stick in **Virtua** and press **A** or **Start** to open the tile.
Press **Y** for Virtua tile options. To leave a collection, use **Menu**
on J36 Ultra or swipe up from the bottom edge on a touchscreen. Choose
whether to keep it open or close it in [Recent Apps](#recent-apps).

- Tap a tile or press the selection button to launch it. Hold a tile or
  hold the selection button for options. A secondary click or the keyboard
  Menu key opens the same menu.
- Installs and removals update the open collection automatically, including
  installs from the command line. Use **Add apps** to browse the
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
- In **Windows**, select an EXE in `windows/` to run it normally.
  The first launch can take longer while Wine sets up the program's profile.
  Keep its companion files beside it. If it opens an installer or extracts
  files, follow the program's own prompts. Choose **Add apps** to browse
  for an installer whose installed program already has a tile.
  Choose **Install MSI** and confirm **Install** to run an installer.
  For a USB installation, run `./diamond-debug install /path/to/folder`.
  If the folder contains multiple EXEs, add `--exec bin/program.exe` to
  choose the entry point. The tile runs that file with its companion
  files beside it. Any setup or unpacking is up to you. Programs installed
  inside Wine open in their original profiles. The launcher reads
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
