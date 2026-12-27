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

Touch devices keep separate app sessions. J36 Ultra keeps up to three apps in
the background and closes the oldest when you put a fourth there. Low
memory can close a background app sooner. A closed app starts fresh the
next time you open it. Leaving Camera ends capture. Closing an app keeps
its installation, documents and saves.

## Virtua

Open **Virtua** on Home to find Linux, Android and Windows apps together.
Copy trusted apps to the public SD volume in PC Mode. Keep each split APK
set or Windows program with its companion files in a separate folder. After
transfers finish, eject the drive on the computer and return to Standard
mode before importing.

The selected tile has a blue highlight. When animations are enabled,
sparkles travel around its border. On J36 Ultra, use the D-pad or left
stick in **Virtua** and press **A** or **Start** to open the tile.
Press **X** to rearrange the selected tile or **Y** to review removal. To leave a collection, use **Menu**
on J36 Ultra or swipe up from the bottom edge on a touchscreen. Choose
whether to keep it open or close it in [Recent Apps](#recent-apps).

- Tap a tile or press the selection button to launch it. On a touchscreen,
  press and hold the tile to start rearranging it. A secondary click also
  starts rearranging. On a keyboard, use **X** to rearrange and **Delete**
  to review removal. The confirmation starts on **Cancel**.
- Installs and removals update the open collection automatically, including
  installs from the command line. Select an installer tile to start setup.
  To show hidden files again, choose **Manage**, then **Restore hidden apps**.
- Tap the new position or select it with the D-pad and press **A**.
  You can also drag tiles while arranging. **B** cancels the changes. Other tiles shift to fill the
  space. The first slot is double width. Choose **Done** to save to this
  card, **Cancel** to discard edits, or **Reset** followed by **Done** to
  restore catalog order.
- Put APK, APKS and XAPK files in `android/`. Keep split APKs together.
  Select the **Install APK** tile and confirm **Install**. The installed app
  uses its own artwork. **Aurora Store** also opens directly in Virtua.
  Choose **Manage** in the header to search, sort or change a package, then
  **Back to apps** to return.
- Select an EXE in `windows/` to run it normally.
  The first launch can take longer while Wine sets up the program's profile.
  Keep its companion files beside it. If it opens an installer or extracts
  files, follow the program's own prompts. Installers remain selectable
  alongside installed programs.
  Choose **Install MSI** and confirm **Install** to run an installer.
  For a USB installation, run `./diamond-debug install /path/to/folder`.
  If the folder contains multiple EXEs, add `--exec bin/program.exe` to
  choose the entry point. The tile runs that file with its companion
  files beside it. Installers can create and update files in their package
  folder. Replacing or removing the USB package also removes those files.
  Keep persistent saves on Wine's C drive. Programs installed
  inside Wine open in their original profiles. The launcher reads
  embedded EXE icons. A matching `.ico` or `.png` beside an EXE or MSI
  can supply artwork when the file has none.
- **Virtua** replaces Games on Home. Put Linux apps in `virtua/` on the
  public volume. Create the folder when adding apps to an older card.
  The collection also reads the existing `games/` library and installed
  Linux apps in the private profile. Media keeps its own Home tile.
- In **Game library**, press **Menu** on J36 Ultra or swipe up from the
  bottom edge on a touchscreen to open [Recent Apps](#recent-apps).
  Resume the library to return to the same folder and selected game.
  Closing the library clears that selection. On J36 Ultra, press **Y**
  on Home to open Settings while apps are in the background.
- Keep each Linux executable with its libraries and data. A local
  `.desktop` file can declare a name, relative executable path and icon.
  Virtua also looks for artwork beside the program, including `icon.png`.
  A Linux app without artwork keeps its label and a blank icon area.
- Games deployed from Power Engine appear directly in **Virtua**. The
  card shows the exported game name and icon. Virtua reads `icon.png`
  beside the player, the selected `Content/PowerGameIcon.png` export, or
  artwork embedded in a self-contained player. The PNG can be up to 4 MiB
  and 2048 pixels per side. After changing the game name or icon, deploy
  again to update the existing card. Package titles can include spaces and
  differ from the slug or folder name. The launcher uses the deployment ID
  when no display name is available.
- Installed apps, tile order and private settings stay on the original
  SD card. Keep it inserted while the app is open.

## Android Apps storage

Open **Manage** in the library header. On the J36, press Up from the first row to reach it.

- **Offload App** removes the installed APK/splits and that app's generated ART code. The app stays listed with the same icon and saved data. Close the app first.
- **Restore…** chooses the exact original APK or bundle. For split apps, include the original matching base and each installed split. There is no automatic re-download, and a different version or package cannot inherit the retained data. Keep your original APK files before offloading.
- **Delete App** removes the catalog entry; the confirmation includes a separate checkbox for deleting saved data. Aurora Store remains installed and cannot be offloaded. Core Google compatibility packages cannot be offloaded.
- Offload/install applies to the current SD card; do not detach it while the operation is in progress. If offload stops after its recovery identity was persisted, the entry remains recoverable using the original APK. No formatting, internal-storage migration, or firmware update is involved.
