# Shared touch dashboard

The [dashboard binary](../../j36-ultra/rust/src/bin/dashboard.rs) builds the
J36 Ultra interface by default. The `touch-dashboard` feature selects the
shared tablet event loop in [ui.rs](ui.rs). Both use the same Rust crate,
Home scene, mesh rotation, drawing routines, settings, on-screen keyboard,
USB picker and pairing revocation code.

## Virtua and Game library

[Watch the Home carousel and Virtua in motion (MP4)](../../../docs/images/dashboard-carousel.mp4)

![Virtua moving the selection across sample Linux, Windows and Android apps](../../../docs/images/virtua-launcher.webp)

The sample library shows an APK icon, an embedded Windows icon, a Linux
app with its own artwork and a ReganX deployment with a text-only card.

<details>
<summary>Home tiles on a device with a modem</summary>

![The eleven Home tiles in carousel order](../../../docs/images/dashboard-mesh-collection.webp)

</details>

On J36 Ultra, use the D-pad or left stick to move the highlight, A or
Start to open a tile, and B to go back. Press X to pick up a tile, move
it, and press X again to save. Y opens the removal prompt for an app.
Move down to the Aurora Store icon and press Y for Android settings.
On a touchscreen, hold a tile, drag it and release it to save. Hold the
store icon to open settings. In apps that
accept pointer input the arrow appears on pointer activity and disappears
after 3.5 seconds of inactivity. Touch launchers keep their touch controls.

A single Virtua grid shows installed APK artwork, Windows EXE or ICO
artwork and Linux icons. A Linux deployment can include `icon.png` at
the package root. For a folder deployment, Virtua reads the manifest
`title` or Power Engine’s exported `gameName` in `Content/game.settings`.
The supervisor shares the title, icon and package marker in a read-only
directory. Launch, removal and saved tile positions still use the original
deployment ID. A title change takes effect when the new build is deployed.

The J36 app runner passes selections to the dashboard over a private
socket. The dashboard parks Virtua and opens the guest with its own
input and display. Install the dashboard and apps from the same build.
Virtua displays programs directly, including executables found in nested
Windows installation folders. The dashboard's native game browser excludes
deployments marked as Windows programs.

Use Recent Apps to leave a launcher. Swipe up from the bottom edge on
touchscreens or press Menu on J36 Ultra. The first Menu press shows the
current preview and the background apps together.

The handheld and touch dashboards share [the game grid](../../j36-ultra/rust/src/shared_dashboard.rs).
Move down past the last row or swipe up on a touchscreen for another page.
Package tiles open the current private installation through the same
supervisor as USB Debug. The visible copy on the card can lag an update.
Keep package IDs intact for launch even when shortening a display label.

## Launcher startup and resume

The apps build prepares the Fontconfig and Python caches. Once Home and
storage are ready and no app is starting or running, J36 Ultra calls
`app-runner --warm-launchers` once to request read-ahead for shared
launcher files. This leaves programs on the SD card untouched.

Virtua uses GTK's Cairo renderer for the collection. The guest receives a
separate graphics environment. J36 Ultra checks the Mali presentation
path before starting an Android app. While browsing, Virtua checks
Aurora Store in the background and requests Android runtime pages.
Launching a package does not wait for a new ART boot image.
Only the focused tile animates its
blue border, capped at 24 updates per second. The sparkles stop when the
tile loses focus or the menu is hidden. Disabling GTK animations keeps
the highlight static.

Virtua checks directory and file metadata once per second and
rescans changed sources. The launcher sees a read-only view of Windows USB
installs. Each package supplies one tile from its declared EXE. The runner
holds the selected directory open while Wine uses it.

To measure a fresh launcher start on J36 Ultra, close it with **X** in
[Recent Apps](../APP-MANAGEMENT.md#recent-apps) and open it from Home.
Find `Diamond first frame (ms)` in `/usb/config/media.log`. The runner logs
setup, display startup and time to the first app frame separately.
`total` measures from runner startup to the first frame it presents.
Launching a program from the collection takes additional time.

To check resume, press **Menu** twice, then **Menu** from Home. Select
a preview and press **A**. The saved frame should expand from the selected
card to full screen over 165 ms without a Diamond spinner. The dashboard
presents the full frame before it resumes the process. For changes to
both the runner and the launchers, install the [dashboard and app updates](../../../docs/build-and-flash.md#signed-updates)
separately.

## Add a device

1. In [Cargo.toml](../../j36-ultra/rust/Cargo.toml), enable
   `touch-dashboard` from the board feature. Build the generic feature
   alone for direct evdev touch, framebuffer output and ordinary keys.
2. Add a [Board](board.rs) with `..GENERIC`. Supply the board name,
   rotation and settings path. Select a renderer and USB or recovery
   support only where the firmware provides the matching services.
3. Use `accepts_touch` if the panel lacks direct-input metadata.
   Extend `extra_keys` for a keypad and map its hardware codes to Linux
   input codes with `keymap`. Both touchscreen and physical controls
   dispatch the same actions. Keep device probes in a board adapter.
4. Pass the feature in the board build. For the static ARMv7 builder,
   register the board in [build-diamond-ui.py](../../alcatel-9006w/build-diamond-ui.py).
   Its build receipt includes the shared Rust tree. Include any external
   board adapter in `input_files` too.

## Storage and USB

The shared [setup prompt](sd_prompt.rs) handles both touch and key input.
The storage service identifies the external slot and asks the
[SD helper](sd_format.rs) whether a card needs ext4 setup. The user
must choose Initialize and then confirm erasure of the whole card.
The helper rechecks the insertion and the disk layout under an exclusive
claim. Existing ext filesystems on the disk or its partitions block setup.
The service prepares the [public library](sd_library.rs) after formatting.

For userspace ext4 mounts, [sdcheck](../sdcheck/check.go) runs a read-only
check after an interrupted unmount. A successful check allows the normal
mount sequence. Storage and the app launchers distinguish a running check,
an incomplete check, a pending journal and a filesystem that needs repair.
Native ext4 mounts continue to use the kernel's journal handling.

The card service chooses the public volume and owns mode transitions.
[volumes.rs](volumes.rs) lists the card only while that service reports
it ready. For a shared FAT32 image, the [directory reader](../../j36-ultra/rust/src/virtua.rs)
opens the backing image read-only for each scan. This lets the computer
own FAT writes while Storage displays the folders. The J13 uses that
reader in Standard mode as well. See the [J13 storage notes](../../joinet-j13/KERNEL_PORT.md#sd-storage-on-the-stock-kernel).

## Power and redraws

Hold Power to open the system menu over the current app, including
Vault. The volume keys display the volume bar above the menu. Swipe
right or tap outside Power, USB Connected or USB Settings to dismiss
the top panel. Dismissing a USB picker preserves the current mode.
Controller users can still press Back.

Landscape half-turns keep the active GPU worker and its color conversion.
The framebuffer transforms the scene coordinates relative to the worker's
starting orientation. Touch input follows the new orientation once the
turn finishes.

Touch dashboards and the handheld USB worker share the
[idle charger policy](../../j36-ultra/rust/src/usb.rs). After 15 seconds
of continuous incoming power with a disconnected data link, the USB
worker can release its idle discovery function. It checks the live link
again before doing so and resumes discovery after unplugging. A host
that starts enumerating or suspends keeps the connection. Explicit USB
modes and storage transfers take priority.

On J36 Ultra, open **Settings → Auto-lock** beside **Passcode Lock**.
Press **A** to move forward or **X** to move back through 1, 5, 10 and
20 minutes and **Never**. The default is five minutes. The dashboard
saves changes immediately. Foreground apps and USB gamepad use pause
the timer. Returning to the dashboard starts a fresh interval.

When the timer expires, the screen turns off and the device stays on.
Press Power to show the lock screen, then press Power again to resume
or enter your passcode. Choosing **Never** still allows manual locking
with a short Power press.

The touch and handheld dashboards share the [gauge reader](../../j36-ultra/rust/src/battery_gauge.rs).
The compact indicator shows a percentage such as `52%` beside the battery. While the gauge
reports charging, a lightning bolt appears inside the battery. During charging above 20% and
3.3 V it averages up to 60 readings. Low readings and unplugging clear
the average. Device Info still shows the battery status and percentage.
They check online power supplies independently of the battery's charging
label. If measured capacity stays below its previous level for 15 seconds
on external power, they defer automatic update checks. A sustained gain
for 30 seconds or disconnecting power restores normal polling. Estimated
percentages never trigger this policy.

Touch dashboards pause redundant black frames after the lock frame
reaches the display. The X11 input helper uses XDamage to notify the
dashboard of changes through the private input socket. The dashboard
coalesces events, wakes on input and checks once a second in case a
notification was lost. Older helpers keep adaptive polling. This leaves
Home animation, screen brightness and hardware charging controls unchanged.

On an idle app screen check `app_damage_events`, `app_reads` and
`app_unchanged` together. A static screen should need only about two
fallback reads per two-second reporting interval after the first frame.
Apps that keep drawing even when idle can generate more events.

On Linux the dashboard waits on input devices and the application redraw
socket while the display is static. Input wakes it immediately. Other
services run at least every 64 ms while awake and every 200 ms after
the lock frame is visible. Animation and live controller reports keep
their existing cadence. Only a visible Wi-Fi panel or a pending operation
needs the network list. Status bar connectivity is monitored separately.

Each two-second report includes the loop count (`polls`), the number of
idle waits (`idle_waits`) and the number of submitted render attempts
(`samples`), including intervals with zero frames. Compare changes in
`ui_ticks` and `renderer_ticks` with system CPU ticks over the same
period. These are cumulative user and system CPU times for each process.
An unavailable counter is null. Start a new comparison after a restart.
An intentional idle wait can increase `max_poll_ms` on a static page.

## Tracking pauses

The touch dashboard keeps one input discovery worker. It checks device
identity and probes new evdev nodes while the main thread continues
reading known devices. A scan can include driver wakeup time even when
the event descriptor uses nonblocking reads.

Compare `max_home_gap_ms` and `max_service_ms` in
`/run/diagnostics/dashboard-cpu-timing.json` over multiple two-second
intervals on Home. `slowest_service` and `slowest_service_ms` identify the
longest individual stage on the UI thread. `input_scan_ms` measures a
background scan that finished in the interval. It may overlap multiple
frames. Zero means no completed scan was reported. On targets exposing
these timings over USB, use `./diamond-debug services` to see them.

## Check a change

Run the dashboard tests on Linux for the board being changed and for the
shared entry points. The following commands use the generic touch profile
and the J36 Ultra.

```sh
cargo test --locked --manifest-path device/j36-ultra/rust/Cargo.toml --bin dashboard --features touch-dashboard
cargo test --locked --manifest-path device/j36-ultra/rust/Cargo.toml --bin dashboard
```
