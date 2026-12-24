# RAM64

Use `make arduino` for the [RAM64 C/C++ library for Arduino AVR](arduino/RAM64/README.md). Use `make test-arduino` to check both example sketches on Uno and Mega toolchains.

Use `make mega` for the [Arduino Mega simulator and serial panel](mega/README.md). The [handover](HANDOVER.md) covers build targets, package locations and verification.

From the Diamond root, use `make dram` for [J36 RAM64 and DRAM images](dram/README.md) or `make hyper` for [HyperRAM](HyperLauncher/README.md), the local memory launcher. These builds are separate from the LAN worker apps.

RAM64 turns a set of ARM boards into a pool of memory and FP32 math workers.
Each board runs a freestanding ARMv7 program. The Android boot image carries
the worker in the kernel slot. J36 and Pixi also load a fixed-address control
panel after a minimal newc archive in the ramdisk slot. The firmware runs
without Linux, Android or ADB.

**Hardware status** — Two J36 Ultras and one Pixi 7 solved a 384 × 128 × 128
matrix multiply together over USB CDC ACM. Each worker completed two tiles.
All 49,152 outputs were within 0.00001 of a host reference using the same
FP32 inputs. The Pixi boot image `9f745c058b27` passed flash readback,
rebooted, showed the static diamond and cleared its USB code. The earlier
`152bfd8baffb` image could compute while still showing Microsoft.

The manifest's `hardware_verified` flag covers boot, display and USB math
on an exact tested image. The J36 image hashes were not read back. Their
earlier intermittent power loss remains unexplained. The J13 USB driver
still needs hardware testing. Physical compute pools use DRAM only.

## Complete RAM64 package

From the Diamond root on a Mac with the board and app toolchains, run

```sh
make -C RAM64 package
```

The existing `bundle` target is an alias. Both leave ready-to-use files
in `build/package/ram64/` without a wrapping archive.

* `apps/<platform>/` contains each native app. Windows and Linux have
  separate `amd64/` and `arm64/` directories.
* `boards/<board>/` contains `boot.img` and `image.json`. The J36 directory
  also contains `ram64-lk.img`. The Pixi directory includes the optional
  `splash.img`.
* `build/stage/ram64/` holds compiler caches, raw workers, the Android debug
  key and test inputs. LK compiler files stay in `build/stage/ram64-lk/`.

Use `make -C RAM64 release` for the board set alone. The installer verifies
the worker embedded in each published boot image against its manifest.
It never chooses an older single-core image for J36 or Pixi.

## GitHub Actions artifacts

The [RAM64 apps workflow](../.github/workflows/ram64-apps.yml) runs nightly,
on relevant pushes and pull requests, and from **Actions → RAM64 apps → Run
workflow**. The run keeps the following downloads for seven days.

| Build from the Diamond root | Artifact | Contents |
| --- | --- | --- |
| `make arduino` | `RAM64-arduino` | Installable `RAM64.zip` library |
| `make mega` | `RAM64-mega-{linux,windows,macos}` | Linux tarball, Windows ZIP, or macOS app ZIP |
| `make dram` | `RAM64-dram` | J36 `ram64.img`, `dram.img` and both SHA-256 files |
| `make hyper` | `RAM64-hyper-{linux,windows,macos,android}` | Desktop launcher ZIP or Android debug APK |
| `make platform` | `RAM64-<platform>` | LAN worker and activity graph, including the web and iOS simulator builds |

The DRAM images boot standalone workers. For Linux on Diamond use the
[kernel RAM64 instructions](../device/common/hyperram/README.md).

## Run the app

| Platform | Launch from `build/package/ram64/apps/` |
| --- | --- |
| Windows | Open `windows/<arch>/RAM64.exe`. |
| Linux | Run `linux/<arch>/RAM64`. The adjacent `install-linux.sh` adds a per-user menu entry and icon. |
| macOS | Open the ad hoc signed universal `macos/RAM64.app` on macOS 13 or newer. |
| Android | Install `android/RAM64-debug.apk` on Android 8 or newer with an up-to-date WebView. Keep the debug key in staging for updates. |
| iOS | Sign and provision `ios/RAM64.app` for an iOS 16+ device. For an explicit simulator build, use `xcrun simctl install booted ios-simulator/RAM64.app`. |
| Web | Open `web/RAM64.html` to preview the graph. LAN discovery requires the native launcher. |

For Android distribution, set `RAM64_ANDROID_KEYSTORE`, `RAM64_ANDROID_KEY_ALIAS`
and `RAM64_ANDROID_STORE_PASS` in a private build environment. If the key
password differs, also set `RAM64_ANDROID_KEY_PASS`. Run
`python3 RAM64/app/build.py android` from the repository root. This produces
`build/package/ram64/apps/android/RAM64.apk` using the release key. Keep
the key for future updates. Without a configured keystore the build produces
`RAM64-debug.apk` for local testing.

For Windows and Linux, choose `amd64` or `arm64` for `<arch>`. If a GitHub
Actions download loses executable permissions, restore them with `chmod +x`
on the Linux launcher and install script, `RAM64.app/Contents/MacOS/RAM64`
for macOS, or `RAM64.app/RAM64` for iOS.

Windows and Linux open the graph in Chromium app mode when available,
with the default browser as a fallback. The graph shows completed tiles
per second over the last minute. Connection checks and heartbeats do not
count. Zero while connected means the coordinator has no eligible work
for this device. To enter calculations yourself, use the separate
[solver sample](#try-the-solver).

**CPU limit** sets the maximum number of parallel workers, up to the
available logical CPUs or 32. A tile uses at most one worker per row.
**RAM limit** caps the math buffers, with at least 4 MiB per worker.
The maximum is a quarter of reported device memory up to 1 GiB, subject
to the minimum. Native workers allocate only what the current tile uses.
The OS, runtime and browser have separate memory overhead. Changing
limits reconnects the worker.

### Background sharing

The native process owns the LAN connection, jobs and 60 seconds of counters.
The graph refreshes from those counters when it becomes visible.

* On Windows, macOS and Linux, minimizing or closing the graph leaves
  sharing active while the computer is awake. Reopen RAM64 to see the graph.
  The Windows notification area and macOS menu bar offer **Show RAM64** and
  **Quit RAM64**. Linux and Windows also have **Quit RAM64** below the sliders.
  The local dashboard on Windows and Linux uses loopback port 47665.
* On Android, allow notifications to see the active connection and
  **Stop sharing**. A [connected device foreground service](https://developer.android.com/develop/background-work/services/fgs/service-types#connected-device)
  keeps working when the graph is hidden. It holds a partial wake lock
  only during a live connection. Android power restrictions and Wi-Fi
  availability can still interrupt sharing.
* On iOS 26 or newer, connect to Conquest and tap **Start background session**
  before leaving the app or locking the screen. Each [continued processing task](https://developer.apple.com/documentation/backgroundtasks/performing-long-running-tasks-on-ios-and-ipados/)
  ends at 10,000 tiles, 15 minutes or one minute idle, whichever comes first.
  iOS can decline or end it earlier. Without a session, including on iOS
  16–18, the app uses the brief time iOS grants to finish work and then
  disconnects. Returning to the foreground resumes discovery.

### Join Power Intelligence automatically on a trusted LAN

1. In Conquest on Mac or Linux, open the worker pool and choose **Start
   LAN**. Select the private IPv4 address on the same subnet as the phone.
2. Open RAM64 and allow local network access. It looks for Conquest on
   launch and reconnects if the connection drops. **Stop LAN** ends the
   coordinator session. Use the platform controls above to stop just this device.

The apps browse for `_power-ram64._tcp.local.` over Bonjour or mDNS.
While LAN is enabled, Conquest also announces its math port on the
selected subnet every three seconds over UDP 47664. Android can use
this announcement if multicast DNS is filtered. The phone connects
back to the sender's private IPv4 address. Allow incoming connections
to Conquest on that network and check that the Wi-Fi network allows
devices to reach each other.

**Use a trusted network only.** Discovery and the open math connection
provide no authentication or encryption. Anyone on the subnet can imitate
a host or a worker, see numeric inference inputs or send wrong results.
The protocol carries bounded FP32 add, multiply and matrix multiply tiles.
Native apps also advertise `rank=1` to rank blocks of 4,096 numeric scores
for full-vocabulary sampling. The coordinator checks returned positions
against its scores and can sort locally if a response is late. Selection
and the vocabulary stay on the host. Greedy selection
and small candidate lists stay local.
It never exposes the control UI, raw memory, files or executable code.
An app checks each frame and replies with only that tile's result.

Conquest on macOS and Linux can also distribute intermediate activations
from native audio, image, video and vision models. It uses the same serial
and LAN workers for residual additions, channel gates and portions of CPU
attention. The app needs no model files. Activations can still reveal
information about the input, so use these workers only on a trusted LAN.
The host continues its share of the work and recomputes a missing or late
tile locally. A fused GPU path can keep the entire attention calculation on
the host. Worker counts show completed tiles and do not imply a speedup.
Set `POWER_RAM64_TRACE=1` on the inference host to log accepted media
results or `POWER_RAM64=0` to disable distribution.

**High power mode.** In Conquest open **Worker pool**, stop any
current LAN session, then select **Start LAN**. **High power** starts
checked. Clear it to use ordinary tiles. Conquest restores your choice on
the same interface and subnet. Sessions saved before this option was
remembered keep using ordinary tiles until restarted. This option sends
numeric model weights over the unencrypted LAN. Enable it only for models
you can share with every participant on that network.

Native apps with at least 32 MiB selected advertise `q8=1`. Each can hold a
different 4,096-row output projection in memory, up to 8.5 MiB. The app
receives rows with operation 8 and scores each subsequent vector with
operation 9, using the selected CPU limit. It discards the shard on
replacement, disconnection or reconfiguration. No model installation is
needed. The x86-64 AVX2/FMA Qwen V11 decoder on Mac and Linux can split
compatible tied Q8 heads with block size 64 and widths up to 2,048.
Up to eight workers can share at most a quarter of the output rows.
The host processes late or missing rows locally. Slow links can see no
speedup. Existing USB boards retain the smaller tile protocol.

The LAN workers appear in Power Intelligence. They are separate from
the optional Python solver's manual pairing pool. Power Intelligence
splits eligible blocks across USB and LAN, splits LAN rows across apps,
then waits for matching finite outputs before committing the block.
Timeouts or malformed replies trigger local fallback. A worker can
still supply a plausible but incorrect numeric answer. Load measures
time spent on requests, including transfer latency, over two seconds.
Small or infrequent blocks can leave most of a device idle.

### Build the apps

From the Diamond root, `make platform` builds and verifies the apps in
`build/package/ram64/apps/`. On macOS it builds Web, Windows, Linux, Android,
macOS, iOS and the iOS simulator. On Linux it builds Web, Windows, Linux
and Android. Select one target or a space-separated list with `PLATFORM`.

```sh
make platform
make platform PLATFORM=android
make platform PLATFORM="windows linux"
```

The build compiles the shared web page once for all selected apps. The
[RAM64 apps workflow](../.github/workflows/ram64-apps.yml) tests that page
on loopback and reuses it in each packaging job. To follow the same process
locally, run these commands in order.

```sh
make platform PLATFORM=web
python3 RAM64/app/test.py
(cd RAM64/app && go test -race ./lan/...)
make platform PLATFORM="windows linux macos ios simulator android" REUSE_PAGE=1
```

Use Clang with `wasm-ld` for the web build. Set `WASM_CC` to select a
compiler. The smoke test uses Node 22.14+ and Python with `websockets`.
All native packages use Go 1.24+, with LLVM resource tools for Windows.
On Linux install `librsvg2-bin` for icons. On macOS install Xcode 26 for
iOS continued processing support. Set
`LLVM_BIN` if the LLVM tools are outside the search path. Android needs
a JDK, SDK platform 36 with build tools 36.1.0 under `ANDROID_HOME`,
and NDK r28 or later under `ANDROID_NDK_HOME` or the SDK's `ndk` folder.
The board commands below are for the bare-metal devices.

## Connect the boards

Build the USB images with `make -C RAM64 release`, then follow
[Flashing and rollback](#flashing-and-rollback) one device at a time.
Earlier RAM64 images require a boot update. Start the hardware dashboard with

```sh
python3 RAM64/samples/solver.py --http 8765 --open
```

Open [the compute center](http://127.0.0.1:8765/) if the server is
already running. Select **Matrix multiply** and **Run calculation**.
For a quick check choose **Enter values** before running and leave the
two prefilled matrices in place. Expect rows `19 22` and `43 50`.

Connect a normally booted board with a USB data cable. Both J36s use the
same image and each needs its own OTG data port. A valid RAM64 HELLO reply
adds a card. J36 numbers follow the serial path during the server session.
Hover over a card for its port. Moving a cable may change the number.
On macOS a separate line shows recent MediaTek and Qualcomm download-mode
connections. These are samples every two seconds and can miss short events.
They never count as workers. Only one program should own each serial link.

### Compute pool and Power Intelligence

Each card shows the bytes RAM64 makes available to jobs. The USB HELLO
reply reports the number of FP32 words in that pool. It has no installed
DRAM field. The expanded USB images expose **2,927.375 MiB** across two
J36 Ultras and one Pixi 7. The host reserves the first 3 MiB on each board
for solver inputs and outputs, leaving **2,918.375 MiB** for `Memory`. Existing
24 MiB and 12 MiB workers keep their old limits until each boots the new
image. The center accepts a mix of old and new workers.

The [memory profiles](memory_map.py) apply only to these 1 GiB boards at
the physical USB boot entry. They are fixed layouts. Verify the exact
board, DRAM capacity and loader layout before installing. The J36 profile
uses the [board memory description](../device/j36-ultra/generate_dts.py)
and [MVII LK layout](../MVII/lk/linker.ld). It excludes LK, the splash
workspace, scanout, connectivity EMI, crash log and ramdisk. The 9006W
profile follows the captured Diamond 6.12.121 early memory map through
`0xbfffffff`. It excludes USB DMA, the ramdisk, splash, secure firmware,
modem, WCNSS and the 1 MiB MBA reservation at `0x8e700000`. The J13
has no confirmed map of the regions its loader and display still use.

USB workers clear their initial contiguous pools before accepting jobs. Additional
64 KiB pages are zeroed before first access, including partial writes.
A full-page ZERO discards the page logically. It is not a secure erase.
The firmware translates word offsets across the free regions for reads,
writes, clearing and math. No command accepts a physical address. Only the
fixed-address USB entry enables these mappings. The monitor entry at offset +4 with null callbacks can also test the
physical map without a host. Relocated and native simulations keep their
small pools. The expanded images have been
tested in QEMU and require physical verification.

Power Engine's native inference workers auto-discover RAM64 on macOS
and Linux. When this dashboard runs in USB mode it owns the ports and
accepts local FP32 tiles over `~/.ram64/compute.sock`. Its Power
Intelligence counter is separate from the manual job history. Busy
workers return control to the engine for local execution. With the
dashboard closed the engine connects directly. Simulator sessions do
not register. The two projects coordinate through `~/.ram64/usb.lock`.

During single-token Qwen V11 decoding, Power Intelligence sends up to
one Q8 key-scaling block per token across the connected workers. The host
runs the large weight projections and processes later layers while the
block is in flight. If it arrives late, the host finishes scaling locally.
Prompt processing can use successive blocks. The worker count shows
available devices. More devices can increase transfer time for small tiles.
Conquest reports the last round-trip time per device, including transfer.
The load meter measures time spent on requests, separate from CPU usage.

Native audio, image, video and vision pipelines in Conquest can also send
parts of their tensor additions, gating operations and attention matrix
products to available workers. The host continues with independent work
and computes a tile locally if the reply is late. **Inference blocks**
adds completed USB and LAN blocks. Each worker's tile count also includes
completed work that missed the host deadline. The counters measure work
done and cannot predict a speedup. External model services that handle
their own inference cannot distribute these operations through Conquest.

Use trusted boards only. Inference shares tensor data, including some
weights and activations, in volatile memory. Launch Power Engine with
`POWER_RAM64=0` to disable sharing or `POWER_RAM64_TRACE=1` to log
block timings and worker counts. An already running older dashboard must
be restarted before launching the updated engine.

The product string is `RAM64`. The shared test IDs
[J36 1209:0001](https://pid.codes/1209/0001/),
[Pixi 1209:0002](https://pid.codes/1209/0002/) and
[J13 1209:0003](https://pid.codes/1209/0003/) are for private testing only.
They are non-unique. Obtain assigned IDs before manufacturing, selling or
redistributing devices. The serial string is intentionally absent so
identical boards are addressed by connection. USB uses one CDC function,
bulk OUT/IN 01/81 and interrupt IN 82. Send one request at a time and
drain the reply. Port speed is informational over USB.

## Try the solver

From the Diamond root on a Mac with Python 3.10+, a C compiler, the
`arm-none-eabi` GCC toolchain and `qemu-system-arm` on PATH, run

```sh
make -C RAM64 demo
```

This starts [the solver](http://127.0.0.1:8764/) on loopback. It launches
three independent ARM guests, multiplies two generated matrices once, then
waits. Choose **Enter values** to provide actual rows or **Repeat** to keep
solving until **Stop**. Hover for zero-based coordinates. CSV includes all
values even when the heatmap is sampled. Ctrl+C closes the server and guests.

* `make -C RAM64 native` uses the host C compiler and Python alone. It runs
  the same math and protocol code in three local test processes.
* `make -C RAM64 test` builds the raw images and runs the available tests.
* `make -C RAM64 check` packs all boards, tests the containers and performs
  offline dry runs through the Diamond flasher for J36 and Pixi. This needs
  the flasher and an existing matching Pixi 7 ARM32 Diamond boot image.
* `python3 RAM64/samples/solver.py --demo --http 8766` uses another local
  port. The demo enables QEMU semihosting for the test monitor, so only use
  your own local builds.

Speed includes the round trip to the worker. Card speed covers its most
recent tile. The output panel measures the full job. Load measures time
spent transferring data and computing during the preceding two seconds.
Totals count completed tiles. Simulated rates depend on the host computer.

## Build and inspect the boot images

```sh
python3 RAM64/build.py --pack
# For a different matching Pixi 7 QCDT source, use
# python3 RAM64/build.py --pack --pixi-boot /path/to/alcatel-pixi7/boot.img
```

The default packed images include the same USB drivers as the release.
Development builds keep `worker.elf`, `worker.bin` and `image.json` under
`build/stage/ram64/<board>/`. The USB `--pack` build publishes the boot
images and manifests to `build/package/ram64/boards/<board>/`. Custom UART
images stay in staging. The JSON file lists
the entry, addresses, pool size and hashes. For USB builds `ram_bytes`
gives the full capacity, `initial_ram_bytes` gives the startup pool and
`extra_ranges` lists physical [start, end) byte intervals. Only use a container if its
SHA-256 matches the current manifest. A raw build does not refresh boot.img.

| Board | Container and physical entry | USB compute pool | USB release |
| --- | --- | ---: | --- |
| J36 Ultra | MTK component headers, `0x80008000` | 1,011.875 MiB | [MT6592 MUSB](firmware/usb_mt6592.c), latched MVII LK display. |
| Alcatel Pixi 7 / 9006W | Qualcomm QCDT, `0x80008000` | 903.625 MiB | [MSM8916 ChipIdea](firmware/usb_msm8916.c), diamond and USB status on a matching framebuffer. |
| Joinet J13 | Raw ARM Image and uncompressed newc, `0x00008000` | 12 MiB | [GS702C Actions AOTG](firmware/usb_gs702c.c), preserves the loader display. |

The J36 header carries the literal `rdinit=/init` token required by
[Diamond LK](../MVII/lk/src/lib.rs). RAM64 ignores its command line. The
Pixi packer extracts only the device-tree table from the reference image.
The J13 packer verifies its output with the existing board parser.

### Flashing and rollback

Build the dedicated installation set from the Diamond root with
`make -C RAM64 release`. It uses the local J36 and Pixi ARM32 Diamond
packages, the J13 factory backup in `firmware/joinet-j13/`, and QEMU.
Keep each `build/package/ram64/boards/<board>/boot.img` with its adjacent
`image.json`. The demo build uses a separate path.

**Writing replaces the current boot image.** If the current boot must remain
in place, use the offline checks only. This installer does not capture the
current boot. Keep a known-good backup and verify access to the independent
recovery path first. Existing apps, recovery and partition layouts are
outside the selected write. Long-term power stability is untested.
A failed boot may require restoring from download mode.

Choose one board. Only connect the intended device. Without `--write` these
commands verify both directions offline.

```sh
board=j36-ultra   # or alcatel-pixi7 or joinet-j13
python3 RAM64/flash.py "$board"
python3 RAM64/flash.py "$board" --restore
```

* **J36 Ultra** targets BOOTIMG. Start the write command below, then follow
  the Diamond flasher prompt. Hold Power + L1 while connecting the powered-off
  unit through OTG. The [flashing guide](../docs/build-and-flash.md) calls
  for a connected battery. Do not flash a board that keeps restarting on
  USB power. The separate `./flash j36-ultra splash --reboot --dry-run`
  checks the optional LK installer for UBOOT. This replaces the bootloader
  when run without `--dry-run`. RAM64 itself only needs a BOOTIMG update.
  The diamond depends on the installed MVII LK display setup.
* **Pixi 7 / 9006W** targets boot through Qualcomm EDL. Follow the
  [Diamond EDL instructions](../docs/build-and-flash.md#pixi-7-edl-cable).
  Verify the board independently. USB ID 05c6:9008 alone cannot identify it.
  After readback use a normal USB data cable. After a successful startup
  calculation the worker searches the reserved 20 MiB display area starting
  at 0x83000000 for a 512-byte-aligned 600 × 1024 BGR888 frame. It checks
  a sample first, then verifies the full CRC of up to four candidates.
  Only one matching reference Diamond or RAM64 frame enables drawing.
  An ambiguous match or too many candidates leaves the display untouched.
  There is no display refresh loop or display register programming.
  A different splash, address or inactive scanout can leave the prior image
  visible even when the job succeeds.
* **J13** uses stock recovery. Hold Volume Down while connecting USB. Run
  `adb root` in recovery and wait for `adb devices` to show recovery. The
  RAM64 installer verifies the local stock backups, tests a temporary copy
  of the FAT volume and uses Diamond's recovery file installer to stage
  and verify only `actb/boot.img`. Select Reboot system now after remount
  verification. Never write a boot image directly over actb. The worker
  starts its AOTG driver after the embedded job.
  Recovery ADB is only used during installation. To update an existing
  RAM64 installation, restore stock first so the installer can recognize
  the previous boot file.

To replace boot after checking the selected board and recovery method, run

```sh
python3 RAM64/flash.py "$board" --write
```

Wait for the tool to verify the write before restarting. To recover, use
the same download or recovery procedure with the following command.

```sh
python3 RAM64/flash.py "$board" --restore --write
```

Restore uses the checksummed local Diamond release for J36 and Pixi, and
the verified **factory boot** for J13. These may differ from the previously
installed versions.

### On-device controls

On the J36 diamond screen, press **Power**, **Menu**, **A** or **Start**
to open the menu. **X** opens Wi-Fi, **Select** opens Interface and
**Y** shows recent notifications. In menus, press **A** to choose or
**B** to go back. The D-pad moves through lists and the Wi-Fi keyboard.
Hold a direction to repeat. **L1** or **Volume +** moves up
and **R1** or **Volume −** moves down. Vertical stick input works after
the stick returns to center. Keys held at startup must be released first.

On Pixi, press Power or a volume key to open the menu. Use Volume +/− to
move and Power to choose. If only Volume + is available, tap it to advance
or hold it for 800 ms to choose. The Pixi boot kernel carries its own
controls so they can run even when the loader omits the ramdisk.

**Resume** restores the current display. Reboot and shutdown ask for
confirmation with Cancel selected. External power may wake the board again.
Use **Language** for the same nine languages as Diamond. Notices clear
automatically and remain in **Notifications** until the next boot.

On J36, choose **Wi-Fi** and select a network. The keyboard follows
Diamond's layout. Press **A** to type, **X** to delete, **Y** to show or
hide the password, **Start** to connect or **B** to cancel. Tap **Select**
for Shift or hold for Caps Lock. Use **123** for numbers, **Select** to
toggle symbols and **ABC** to return to letters. **Off** disconnects
and forgets the network. **Interface → USB Bridge** keeps the profile
and switches the worker back to USB.

J36 supports visible open or WPA2-PSK/CCMP networks. After association
the Wi-Fi page shows DHCP until the board has an IPv4 lease. A silent
server triggers a retry after 20 seconds, starting with a broadcast
request on the second attempt. After three attempts the board reconnects.
**Wi-Fi connected** confirms an address. **Conquest online** confirms a
separate worker connection. Enable LAN in Conquest on the same trusted
subnet. The board listens for UDP announcements on port 47664 and queries
the `_power-ram64._tcp.local` service. Any compatible host on that subnet
can offer math jobs. The worker initiates an unencrypted WebSocket
connection and accepts bounded matrix multiply, add and multiply tiles.

A successful join saves one profile and enables reconnection on boot.
New profiles use **Auto**. A configured USB data host takes priority on
OTG. A manual join overrides Auto for the current boot. An explicit
**Wi-Fi** selection stays wireless only.
After a link failure the saved profile retries after 3, 10 and then
30 seconds between attempts. **Scan unavailable** indicates a scan error.
**DHCP retry** means the board is waiting for an address.
The SSID and the WPA2 derived key, when applicable, are stored unencrypted.
Treat that key as sensitive. The typed password is cleared when leaving
the keyboard. Two CRC-checked 512-byte records occupy reserved padding
after the ramdisk, outside the kernel, ramdisk contents and Pixi DT.
Reflashing boot resets settings. If the expected boot header, board tags
or storage controller are unavailable, changes remain in RAM and the
menu reports save failure. Neither recovery nor user data is allocated.

The menu and network protocol have offline tests. Physical button mapping,
power transitions, persistence, J36 radio association and LAN throughput
still need hardware testing. Pixi uses its matched splash framebuffer.
Its Wi-Fi page checks for Qualcomm control channels and the tablet's
own calibration data. The [WCNSS handoff](PIXI.md) requires a running
radio. Pixi still needs USB for compute.
J13 retains its original RAM64 worker.

The offline build uses a source subset of [lwIP 2.2.1](https://download.savannah.nongnu.org/releases/lwip/lwip-2.2.1.zip)
in [NO_SYS mode](https://www.nongnu.org/lwip/2_1_x/group__lwip__nosys.html).
The [license](firmware/panel/lwip-LICENSE) accompanies the sources. The
J36 driver in `MVII/wifi` uses the two WMT patches and WLAN firmware in
`device/j36-ultra/firmware/mediatek/mt6592`.

### Automatic USB startup on J36 and Pixi 7

J36 and Pixi USB images marked `usb-configured-v2` park at
cold boot. The boot CPU runs the USB peripheral and status display.
A data host assigns an address and selects the CDC configuration to
start RAM initialization, the secondary CPUs and the first calculation.
A Pixi on a wall charger or power-only cable stays parked. A J36 can
also start the worker when Wi-Fi is selected, before DHCP finishes.
A bus reset preserves the existing worker and its RAM.
This feature handles startup. It does not power down a running worker
when the host goes idle.

The J36 build reporting USB revision 1.04 waits for half a second of
configured, unsuspended USB and five input samples of at least 4.6 V
at 125 ms intervals before starting compute over OTG. Reset, disconnect
or suspend restarts that wait. A reading below 4.4 V or a failed input
check pauses bulk work until the input qualifies again. The worker spreads
the initial 24 MiB RAM clear across USB polls. After startup it returns to
idle polling between USB transfers while continuing to watch USB events
and service power. With the RAM64 LK backlight setting,
30 seconds on the diamond reduces backlight duty from 12% to 6%. Opening
a menu restores 12%. The diamond stays on screen.

Build the paired J36 LK and all board images and run offline installer checks
from the repository root with `make -C RAM64 release`. The J36 bootloader
is a separate UBOOT image. The regular Diamond package stays in place.

| Device | File | Destination |
| --- | --- | --- |
| Both J36 Ultras | `build/package/ram64/boards/j36-ultra/boot.img` | BOOTIMG |
| Both J36 Ultras | `build/package/ram64/boards/j36-ultra/ram64-lk.img` | UBOOT |
| Alcatel Pixi 7 | `build/package/ram64/boards/alcatel-pixi7/boot.img` | boot |

The J36 RAM64 LK recognizes the paired worker marker, keeps the display
dim, and hands off to the worker's USB control endpoint after checking
the boot image digest. The worker shows **WAITING FOR LINK**.
**Keep the two J36 images paired.** A RAM64 LK with a pre-parking boot
image can show **HOLD POWER TO START** and go dark after the diamond.
The old worker has no `PK01` marker. The matching pair resolved this in
the reported J36 test. This does not establish long-term idle stability.

On a J36, USB enumeration starts before loading settings. If there is no
data host, the worker opens the controls after a two-second wait. With a
saved network, **Auto** tries Wi-Fi after three seconds without a configured
USB host. A brief hub reset does not start a radio scan. Choose **Wi-Fi** to
use LAN even when an OTG data host is present. **Wi-Fi** keeps
compute wireless even while reconnecting. **USB Bridge** disables Wi-Fi.
The radio waits for stable input power. The cable can stay connected for power.

For a USB-only recovery boot, hold **B** before the diamond appears and
keep it down through USB enumeration or the two-second wait. This skips
the panel, settings reads and Wi-Fi for one boot. To keep the menus and
skip only automatic Wi-Fi, press **B** during the first three seconds
after controls start. Both shortcuts leave the saved network unchanged.
The updated RAM64 LK shows **RAM64 STOPPED** on a failed paired handoff
or an exception caught by its vectors. Record the reason and any address
on screen. An abrupt power loss can still blank the display.

For a new installation, install BOOTIMG first. Verify startup from the
existing LK before changing UBOOT. If the matching RAM64 LK is already
installed, only BOOTIMG needs updating. The RAM64 boot installer never
writes UBOOT. Check the separate LK image offline with

```sh
./flash j36-ultra lk --image build/package/ram64/boards/j36-ultra/ram64-lk.img --dry-run
```

Only omit `--dry-run` with one stable board and the power conditions in
the [J36 flashing guide](../docs/build-and-flash.md). The flasher must
confirm the live UBOOT layout and back up the slot. Never attempt an LK
write on a board that loses power intermittently.

### Pixi 7 charge display

The Pixi needs only the new boot image. [Charge parking](firmware/pixi_park.c)
works without charger boot arguments. The boot CPU waits between USB
polls and checks the power status every two seconds.

* **CHARGING** means the PM8916 reports USB input, battery presence and
  active fast charge. **USB POWER** means input is present but fast charge
  is unconfirmed. **CHARGE MODE** means input status is unknown.
  **UNPLUGGED** means the PMIC reported loss of input. There is no
  percentage estimate. The loader must leave a unique recognized splash
  for the status to appear. The framebuffer is updated on transitions.

The firmware uses the
[SPMI observer](https://github.com/torvalds/linux/blob/v6.12/drivers/spmi/spmi-pmic-arb.c)
and the same status bits as the [9006W monitor](../device/alcatel-9006w/mainline/pm8916-diamond-monitor.c).
It leaves charger controls, limits and protections to the OEM handoff.
It cannot enable a disabled charger, recover a battery below the OEM
threshold, or prevent a reset before the loader starts RAM64.

If the tablet is depleted, follow the [9006W manual, pp. 76–78](https://nasupport.alcatelmobile.com/hc/en-us/article_attachments/115004553008#page=39).
Use the approved 5 V / 2 A charger and allow at least 20 minutes before
trying to start. Never flash during a restart loop. If it cannot hold
power, get the battery and charging path serviced first.

### USB bring-up

The J36 port uses [Diamond’s MT6592 PHY sequence](../device/j36-ultra/linux/j36_mt6592_usb_phy.c)
and the [MUSB controller layout](https://github.com/torvalds/linux/blob/master/drivers/usb/musb/musb_regs.h).
The J36 rechecks the RTC power hold at handoff and every half second.
Failed transactions retry after 100 ms. A polling fallback services power
if the hardware counter stops advancing.
It uses the [LK power helpers](../MVII/lk/park_charge.c) to restore a lost
hold and service an existing charger watchdog during initialization, polling
and math. This leaves voltage and current limits unchanged. It cannot
correct insufficient power or a reset before LK hands
off. Repeated preloader appearances alone do not establish the reset cause.
The USB configuration declares a 500 mA bus-powered device. A descriptor
cannot supply power or change the preloader's power budget.

On a batteryless J36, **Check USB adapter** in Wi-Fi means the radio
is waiting for stable input. RAM64 samples the MT6323 charger input
using the [Diamond VCHR divider](../device/j36-ultra/linux/j36_mt6592_pmic.c).
It requires five readings of at least 4.6 V spaced 125 ms apart before
radio startup and pauses on readings below 4.4 V, failed measurements
or an enumerated host suspending the bus. A power-only cable can supply
the board without a USB data session. The worker staggers radio startup
after RAM initialization, checks the VCN33 settings and requires the
radio's own front-end probe. Scans listen for beacons before association.
These checks cannot detect every short voltage dip or measure available
current. An unavailable radio does not prevent choosing USB compute.

The J36 switches the LED to blue and draws a small code when RAM64 takes
over from LK. The code changes only at transitions. The controller handles
USB setup while RAM64 clears the initial pool in 16 KiB chunks. Data
requests wait until the first 24 MiB are initialized. The LED turns green and
the code disappears when the pool is ready on the selected transport.
On Wi-Fi the connection notice follows a successful DHCP lease.
The dashboard additionally requires a valid HELLO reply.

| J36 code | Stage |
| --- | --- |
| USB 01 | RAM64 entry before floating-point setup |
| USB 02 | Power service started |
| USB 03–04 | PHY clocks and tuning, then controller reattach |
| USB 05 | Waiting for a USB bus reset, with up to two retries |
| USB 06–07 | Bus reset received, then control transfers |
| USB 08 | Configured and finishing memory initialization |
| USB 09 | Red LED, RTC hold could not be confirmed |
| USB 10 | Red LED, startup matrix check failed |
| USB 11 | Red LED, USB clocks stayed gated |
| USB 12 | Checking the control panel checksum |
| USB 13–14 | Entering and returning from panel initialization |
| USB 15–16 | Configuring memory and starting the other CPU cores, then running the startup check |
| USB 17 | Control panel checksum failed, USB-only fallback |
| USB 18 | OTG input check pending or failed. Bulk work waits for stable input. |

The Pixi uses the [MSM8916 clock sequence](https://github.com/msm8916-mainline/lk2nd/blob/main/platform/msm8916/acpuclock.c),
[USB register map](https://github.com/msm8916-mainline/lk2nd/blob/main/platform/msm_shared/hsusb.h)
and [session control](https://github.com/torvalds/linux/blob/master/drivers/usb/chipidea/ci_hdrc_msm.c).
It assumes powered PHY rails at handoff. The controller's queue heads,
transfer descriptors and packet buffers use 8 KiB at 0x80d00000, outside
the worker pool. USB status only updates when the stage changes. A code
that stays visible identifies the last stage reached.

| Pixi code | Stage |
| --- | --- |
| USB 01–03 | PLL vote, USB clock source, then clock branches and reset |
| USB 04–05 | Controller capabilities, then link reset |
| USB 06–07 | PHY tuning, then ULPI session setup |
| USB 08–09 | Peripheral mode, then DMA and controller start |
| USB 10 | Waiting for the host to reset the bus |
| USB 11 | Bus reset seen, waiting for setup |
| USB 12 | Control transfers, awaiting configuration |
| USB 13 | Data endpoint setup and configuration status |
| USB 14 | Transfer failure after configuration |

The label clears on configuration. A dashboard card additionally confirms
the math handshake. The J13 port uses the stock GS702C controller offsets
and the [Actions AOTG register layout](https://github.com/LeMaker/linux-actions/blob/7f697bae5f80090b20b4a58ea27ed578411e028f/drivers/usb/aotg/aotg_regs.h).
All three drivers poll on the boot CPU. They assume the loader has set up
the board's supply rails and do not implement suspend or charge management.

### Pixi 7 static splash

For a Pixi already running RAM64, the following optional EDL command keeps
boot intact and replaces the Microsoft splash in the separate splash
partition. It shows the diamond from the loader onward, even if the worker
fails to start. Use the boot-only update above instead if you want the
diamond to indicate the startup calculation passed. The splash flasher
backs up the original partition before writing. Keep that backup.

```sh
./flash alcatel-pixi7 splash --image build/package/ram64/boards/alcatel-pixi7/splash.img --reboot
```

To return to the local Diamond splash, repeat the command with
`build/package/arm/alcatel-pixi7/splash.img`. Restoring boot alone leaves
the splash partition unchanged.

### Standalone job

All three reset paths multiply the matrices in [boot-job.json](samples/boot-job.json)
once and compare against an independently computed result. Edit the file and
rebuild to change the job. Supported inputs are rectangular integer matrices
with dimensions 1–32 and values from −511 to 511. These bounds keep partial
sums exact in FP32. The result remains at mailbox + 16512 in row-major FP32
until a client reuses the scratch space. State 3 means the calculation failed.
The manifest contains the expected answer. With USB connected, read the
first words via GET before starting another job. The QEMU tests inspect
memory directly. They exercise missing-clock handling on J36 and Pixi,
the J36 pool boundary, and matching, relocated, ambiguous and unknown
Pixi frames, without emulating a physical USB bus. The [pool tests](tests/test_pool.py)
run the release binaries at their physical entry in a sparse QEMU guest.
They check the boundaries of all banks, guard reserved regions and run
matrix operations with operands and output crossing three different gaps.

## Multicore startup

The J36 and Pixi boot images use SMP v2 by default. Their USB headers
carry an `SMP2` marker. The installer checks this marker, the maximum
core count, the reserved memory ranges and the USB parking mode before
any device access. `build.py --smp` and `make -C RAM64 parked` remain
aliases for the release build. The installer accepts the old `--smp`
flag for both boards and selects exactly the same bytes either way.

| Board | Maximum CPU count | Managed memory |
| --- | ---: | ---: |
| J36 Ultra | 8 | 1,011.875 MiB |
| Alcatel Pixi 7 | 4 | 903.625 MiB |
| Joinet J13 | 1 | 12 MiB |

The J13 keeps its existing image until its secondary CPU startup sequence
and extended memory map are verified. Keep the batteryless boards on
stable power. More active cores can increase power demand. The current
images still need sustained idle and load tests on the actual hardware.

SMP v1 reported only CPU 0 on both J36s and the Pixi during device testing.
That build counted acknowledgements but did not record the startup stage.
SMP v2 adds a targeted wake interrupt after each CPU release. The J36
uses the MT6592 release protocol from the Diamond board port and the
[MediaTek wake sequence](https://github.com/torvalds/linux/blob/master/arch/arm/mach-mediatek/platsmp.c#L63-L76).
It starts CPUs 1–3 before bringing up the second cluster. A power timeout
in the second cluster leaves the first cluster available.
The Pixi follows the MSM8916 [CPU handoff](https://github.com/torvalds/linux/blob/v6.12/arch/arm/mach-qcom/platsmp.c),
[SCM boot address](https://github.com/torvalds/linux/blob/v6.12/drivers/firmware/qcom/qcom_scm.c)
and [ACC mapping](https://github.com/torvalds/linux/blob/v6.12/arch/arm64/boot/dts/qcom/msm8916.dtsi).
The controller tests use simulated registers. QEMU uses PSCI to start
each secondary in a stub that requires a GICv2 wake interrupt. The tests
exercise full and partial startup and CPU 0 fallback. The actual ROM,
power domains and secure monitor still require testing on the boards.
The mailbox and stacks occupy a separate 128 KiB reservation. Only cores
that acknowledge startup receive rows. CPU 0 owns USB, power servicing,
page initialization and tensors that cross physical gaps. Other cores
sleep between jobs. A single row needs only one core.

Restart the Python solver once with `python3 RAM64/samples/solver.py`
and refresh [Compute Center](http://127.0.0.1:8764/). On SMP v2 the card
shows the number of CPUs that acknowledged startup, how many completed the
last tile, and the first startup error if any. For a full-width test, run
a matrix multiply with at least eight contiguous rows per J36 and four per
Pixi. The small built-in boot job uses only two rows.

Hover over the SMP line or inspect `nodes[].smp` in `/state` for per-CPU
masks. Bit 0 represents the boot CPU. `released` and `signalled` count
only secondaries. `online` and `last` include the boot CPU. An online mask
of `0xff` means all eight J36 cores acknowledged startup and `0x0f` means
all four Pixi cores did. A timeout with `online=1` means no secondary
acknowledged in time. The CPU2 HELLO extension keeps CPU1 and the original
eight-byte HELLO available to older clients.

The J36 image reports power checks, PMIC errors, skipped charger
service and RTC hold restores.
It polls every half second while idle and retries a failed transaction
after 100 ms. On revision 1.03 the Python solver requests the optional
`PWR1` breakdown. `no_input` counts checks where the PMIC's CHRDET bit
was clear. `watchdog_off` counts checks where CHRDET was set and the
inherited watchdog was disabled. Both count toward `skipped`. Neither
counter measures voltage. Charging limits and enables stay unchanged.

To keep an idle trace across a disconnect, run this with the solver's port.

```sh
python3 RAM64/samples/watch_power.py --http 8765 | tee j36-power.log
```

This reads solver telemetry every two seconds without opening serial
ports. Sudden power loss can happen between samples. A last good sample
alone cannot establish why the board went dark.

## Hardware handoff

The program expects a privileged 32-bit ARM handoff with accessible DRAM,
the MMU and data cache off, and VFPv3 available. It enables VFP, clears its
initial pool and runs on the boot CPU by default. The experimental
multicore images also start secondary CPUs. GPU, DSP and controller SRAM
remain untouched.
With the menu closed, the display updates only on status changes. The J36 path assumes the live 640 × 480 Diamond
LK framebuffer at `0x82700000`. The display can still require panel power.

* Entry **+0** runs the embedded job. Release builds at the board load
  address then own the USB controller. The mailbox is unavailable during
  USB operation. Unpacked development builds publish HELLO at load address +
  64 KiB and idle in WFE. A coherent external producer waits for state 1,
  copies a frame at byte 12, publishes state 2 with a memory barrier and
  signals an ARM event. It waits for state 1 again before reading the reply.
  An ordinary USB cable does not create this producer.
* Entry **+4** takes exact-length receive and send callbacks in r0 and r1
  and an optional trusted `struct resources *` in r2. See
  [worker.h](firmware/worker.h). Both callbacks return zero on success.
  The [QEMU monitor](firmware/monitor.c) demonstrates the contract. It is
  separate from the packed images. The simulator exercises this entry for
  interactive jobs. Cold-start tests exercise +0 at a relocated address.
* Entry **+8** selects the existing J36 UART0 code on that board. It falls
  back to the default entry on the other boards.

The host discovers RAM64 on macOS and Linux. For a specified port use
`python3 RAM64/samples/solver.py --port /dev/cu.YOUR_BRIDGE --open`. Repeat
`--port` for multiple devices. Select only a dedicated RAM64 link running
at 115200 8N1. The dashboard requires a valid handshake and never deploys
firmware. Standard Diamond debug ports use a different protocol.

## Memory and storage

The host reserves the first 3 MiB of each node for the math buffers.
`Memory` maps the remaining RAM first, followed by each worker's private
temporary file. Offsets use 32-bit words. The mapping is volatile and bound
to the original workers. Rebuild it after a disconnect. Reads and writes
can cross nodes. A failed multi-node write may have partly completed.

A trusted monitor can provide a larger validated contiguous RAM span
beginning at `worker.ram`. For storage the firmware requests all
filesystem-available bytes rounded down to 4 KiB. The monitor must reserve
a new private zero-filled temporary file and release it on shutdown.
The worker reports zero spill space if the filesystem callbacks are missing
or reservation fails. Neither simulator ever requests the host's full disk.
Each simulated volume is capped at 128 MiB.

The compute pool does not allocate eMMC space. The only persistent board
writes are the two provisioned settings records described above. The worker
protocol has no raw-sector commands. J13 has no physical storage backend.

## Host API and wire format

From the Diamond root after building, a small standalone client looks like this.

```python
from RAM64.host.ram64 import Fleet, Memory, decode, encode, solve

with Fleet("qemu") as fleet:
    nodes = fleet.snapshot()
    pool = Memory(nodes)
    pool.write(0, encode([1, 2, 3, 4]))
    a = decode(pool.read(0, 4))
    answer, counts = solve(nodes, "matmul", a, [5, 6, 7, 8], 2, 2, 2)
    assert answer == [19, 22, 43, 50]
```

`solve(nodes, op, left, right, m, n, k=0)` accepts flat row-major matrices.
Matmul uses M×K and K×N. Add and mul use equal shapes. Supply an empty right
operand for ReLU, SiLU, tanh-approximation GELU, softmax, RMSNorm and LayerNorm.
Normalization operates per row with epsilon 1e-5 and no affine parameters.
Bounds are 1–4096 rows and 1–512 columns or inner values. The scheduler
splits rows into tiles of up to 64, caches the right-hand matrix per worker,
and retries unfinished tiles on surviving workers.

Frames use eleven little-endian uint32 fields followed by up to 4096 FP32
words. The last header field is CRC-32 over the header with that field
zeroed plus the payload. Opcodes follow the enum in `worker.h`.

| Direction | Header fields in order |
| --- | --- |
| Request | magic `R6M1`, sequence, op, A, B, output, M, N, K, payload words, CRC |
| Reply | magic, sequence, op, status, RAM words, board ID, solved tiles, max payload words, max dimension, payload words, CRC |

HELLO returns a little-endian uint64 spill capacity in bytes. SAVE and LOAD
use A for the RAM word offset, B and output for the low and high halves of
the file word offset, and N for the count. Requests are range checked.
The protocol accepts math and buffer operations only.
