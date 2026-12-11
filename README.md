# Diamond

Diamond is a lightweight Linux operating system and shared dashboard for handhelds and tablets. Current ARM32 targets: **J36 Ultra (MT6592)** and **Alcatel OneTouch Pixi 7 / 9006W (MSM8916)**. Both use the same carousel, settings, battery meter, notification system and application presentation, adapted to their hardware. Joinet J13 supports ARMv7 diagnostic deployment under its stock Android kernel; firmware booting and partition flashing are not yet supported.

For paired USB deployment, APK installation, and application logs, see [App deployment](device/common/APP-DEPLOYMENT.md).

This is the **r22.3.17 source update** (applied over r22.3.16), not a compiled release. The current changes and validation limits are in `VALIDATION_R22_3_17.json`. Existing validation records describe earlier revisions. No new boot, apps or other built firmware images are shipped.

## Build

From the extracted `Diamond` directory, on macOS or Linux:

```sh
make tools
DIAMOND_JOBS=16 make alcatel-pixi7
DIAMOND_JOBS=16 make j36-ultra
```

On macOS the build uses Multipass (`darkos-r36` by default; set `DIAMOND_VM` to change it). Keep your existing VM, kernel cache, J36 signing key (`J36_UPDATE_KEY`) and ARMhf sysroot (`J36_ARM_SYSROOT`). The pinned kernel branch is `linux-6.12.y`; `make kernel-refresh` deliberately advances the selected revision. The dashboard builders fetch any missing locked Cargo dependencies before compiling offline. APT caches and generated fonts stay in the build workspace.

Pixi 7 and J36 Ultra use one worker-side ARMhf build cache. On Multipass it lives under
`/home/ubuntu/diamond-work/shared-build-cache/arm`; on native Linux it is under
`$DIAMOND_WORK_ROOT/shared-build-cache/arm`. Android builds reuse a configured Debian toolchain
when only source changes, and retry failed compiles in the same source-keyed workspace. Both
boards reuse exact completed APK Starter/ATL/ART and Box86 binaries. Changed runtime sources get an
isolated build workspace with the existing pinned upstream source and compiler caches. Debian runtime
and SDK downloads reuse authenticated archives; all native board images, generated kernel configs,
modules, and DTBs remain board-specific.

The first build on this cache layout creates a new shared toolchain; older board-local trees are
not deleted. A changed Debian package set, archive keyring, or refresh label still requires a new
toolchain, but existing package downloads remain reusable. To intentionally pick up newer Debian
toolchain packages without deleting any caches, keep a new explicit label for both builds, e.g.
`export DIAMOND_RUNTIME_REFRESH=security-20261211`. Reuse the same VM and work root on subsequent
builds; a new VM or work root starts cold.

`device/<board>/device.json` records the reviewed model geometry and compatibility. Normal Alcatel builds no longer require a personal stock boot or GPT dump. Do not change model offsets to force acceptance: the flasher checks the actual board, partition layout and supported bootloader. Preserve OEM radio/calibration data. The capture-specific persistent BOOT-tail logger remains available only with an explicitly validated per-device capture.

Output: `build/package/arm/<board>/` (boot, apps, splash and release metadata); reports: `build/reports/arm/<board>/`. Always use matching images from one successful build.

### Build disk usage

Multipass runs now delete their uploaded source archive after extraction and clean their own run directory and temporary transfer files after success, failure or Ctrl+C. An active VM worker retains an exclusive directory lock; if cleanup cannot acquire it or the VM is unreachable, the build prints a cleanup warning rather than deleting a running worker's sources. Kernel trees, compiler/Cargo/APT caches, current host releases and automatic rollback archives are untouched. Use `DIAMOND_KEEP_VM_RUN=1 make alcatel-pixi7` (or `make j36-ultra`) only when intentionally retaining a run for debugging.

To remove accumulated sessions from older releases, **first stop all Diamond builds**. Then run from the Mac:

```sh
multipass exec darkos-r36 -- bash -c '
find /home/ubuntu/diamond-work/runs -mindepth 1 -maxdepth 1 -type d -exec rm -rf -- {} +
find /tmp -maxdepth 1 -user ubuntu -type f \( -name "diamond-*-input.tar.gz" -o -name "diamond-*-output.tar.gz" \) -delete
df -h /
'
```

This frees guest filesystem space. The Mac's virtual disk backing file may not immediately shrink. Inspect other large VM caches with `multipass exec darkos-r36 -- du -h --max-depth=2 /home/ubuntu/diamond-work` and the Mac's archived releases with `du -sh build/stage/diamond/boards/*/previous-releases` (or locate `previous-releases` under `build/stage`). Do not remove current releases or intentionally saved rollback images while a build is active.

Phone and Alice now navigate between single-screen views rather than split panels; the slide animation retains the live widgets and unsent drafts. Actual calls, SMS and audio still depend on working hardware services.


## Flashing

See [signed component OTA](device/common/COMPONENT-OTA.md) for the targeted host update workflow on this feature branch.

Before writing anything, save your data, connect a healthy battery and charge to **at least 50%** as a practical precaution, preferably more. Use a reliable USB data cable and port; do not disconnect during writing or verification. The J36 needs its battery for stable operation; recovery with no battery or low charge may reset repeatedly. Alcatel flashing without its battery has not been validated. Do not assume the same recovery sequence is safe on other Qualcomm or MediaTek boards.

**Alcatel Pixi 7 (Qualcomm EDL):** start the appropriate `./flash alcatel-pixi7 ...` command first. Use the installed Volume Up + Volume Down recovery gesture when Diamond can reach its early boot input handler, or the model-specific OEM service recovery procedure when it cannot boot. Connect the data cable and confirm that the expected Qualcomm download device and model are detected. Use only a suitable verified service cable for hardware recovery; do not short or modify the conductors of an ordinary powered USB cable. Other Qualcomm variants are not supported merely because they share a chipset.

**J36 Ultra (MediaTek BROM):** start the appropriate `./flash j36-ultra ...` command first. With the device powered off and battery connected, hold **Power + L1** while quickly plugging the USB data cable into its **OTG** port (the owner's reported recovery sequence). Keep the buttons held until detection. If it resets before detection, recharge and retry; do not flash an unstable board. J36 Ultra is the only currently supported MediaTek board.

**Joinet J13 (Actions ADFU):** with the battery connected and adequately charged, turn the tablet completely off. Hold **Volume Up** and connect the USB data cable. This procedure was confirmed on the owner's tablet. Run the following read-only detection command before connecting it:

```sh
python3 -m pip install pyusb
./flash joinet-j13 adfu probe --wait 60
```

Expected USB ID: `10d6:10d6`, configuration 1, vendor-specific interface 0, bulk OUT/IN endpoints with 512-byte maximum packets. The probe reads standard USB descriptors only, and rejects multiple devices or a different interface layout. It expects alternate setting 0; this field was not shown in the supplied descriptor log. A matching result does not verify the board identity, authorize any firmware operation, or establish partition offsets. ADFU native list/dump, loader, firmware writes and recovery reboot are not supported. Use authorized ADB for the existing diagnostics and logical volume backups; use the verified OEM recovery utility and matching firmware for recovery.

Inspect a local OEM Actions compound `.fw` package natively on macOS or Linux, without Windows, USB or firmware writes:

```sh
./flash joinet-j13 adfu package-info stock.fw > j13-package.json
```

The inspector recognizes the compound directory format documented by the [Linaro Actions firmware extractor](https://github.com/96boards-bubblegum/linaro-adfu-tool/blob/master/tools/extract_actions_fw.py), checks member bounds and overlap, and reports SHA-256 for the package and each member. `--sha256 DIGEST` optionally verifies a separately obtained package digest. This format reference targets S900; compatibility with the J13's actual stock package remains untested. Offsets refer only to the local package, never physical NAND/eMMC. No loader upload, execution, authentication bypass, partition writes or reboot commands are implemented. Unknown containers fail closed. A documented ATM7029B-compatible OEM protocol and matching firmware are still required to enable native recovery.

Install the appropriate board's matching pair in download mode. Wait for successful verification after each command:

```sh
./flash alcatel-pixi7 apps --yes
./flash alcatel-pixi7 diamond --yes --reboot
```

```sh
./flash j36-ultra apps --yes
./flash j36-ultra diamond --yes --reboot
```

Update the splash separately if needed: `./flash <board> splash --yes`. `--yes` skips the interactive confirmation only; layout checks and readback remain required. `./flash list <board>` lists compatible connected devices. `./flash <board> --reboot` requests a normal restart using its supported download transport without writing an image (Alcatel/J36 only; J13 supports a normal Android reboot after verified diagnostic deployment). Use `--dry-run` to check local flash inputs. Never proceed after a verification or identity mismatch.

### Automatic in-memory image planning

Use the existing commands; no manual plan or JSON file is required. Rebuild the native tool after applying the source update (`make tools`). Every Alcatel/J36 image action, including diagnostic, splash and dry-run, automatically computes 1 MiB SHA-256 blocks and logical groups up to 64 MiB. The digest is compared with the selected package before opening USB. Until the transport supplies a verified live baseline, the conservative plan selects the complete image; this does not implement differential raw writes or increase the 512 KiB J36 transaction limit. The existing device and partition checks, confirmation and post-write verification remain unchanged. List, backup, probe and reboot-only commands are not image writes and do not need an image plan.

```sh
./flash j36-ultra diamond --yes
./flash j36-ultra apps --yes --reboot
./flash alcatel-pixi7 apps --yes
./flash alcatel-pixi7 diamond --yes --reboot
./flash joinet-j13 --yes
```

J13 diagnostic deployment automatically reuses an identical diagnostic pair only after fresh byte-for-byte ADB readback. A missing, corrupt or incomplete cached pair is transferred into a new directory without overwriting the old files. J13 ADFU firmware writes remain disabled. The manual local `plan`, `delta` and `apply-delta` utilities are retained for offline image analysis; they are optional. They cannot establish device identity or authorize raw writes.

### Joinet J13 discovery and cameras

Collect inventory with the J13 connected over ADB:

```sh
make joinet-j13-inventory > j13-hardware.txt 2>&1
```

The supplied inventory identifies Actions ATM702X / `gs702c`, board `atm7051H_demo_q88_hd`, ARMv7 and 512 MiB reported RAM. GSLX680 touch, MC3230 acceleration, RTL8723CS SDIO Wi-Fi, GC0309 camera, ATC260x power/audio and the Actions HDMI controller are recorded in `device/joinet-j13/device.json`. Android telephony flags do not prove physical cellular hardware. Stock SurfaceFlinger reports PowerVR SGX540 GLES 2.0 (1.12@2701748); all four CPUs are online and the maximum reported frequency is 1308000 kHz. This strongly suggests ATM7029B, but exact silicon identification is not yet independently verified.

The owner confirmed stock build `Joinet J13 QUAD CORE 20171218 GQ 0309`, incremental `eng.root.20170802.181907`, Linux `3.4.0+` (#14, 2017-03-22). Stock mounts: actb=/misc (vfat), actc=/system (ext4), actd=/data (ext4), acte=/cache (ext4), actg=/mnt/media (vfat), acth=/system/vendor/app (vfat). The role of acta is unconfirmed. These are logical volumes, not verified physical offsets. Repeat the HDMI inventory with a monitor attached and identify the physical PCB revision; obtain matching stock Actions firmware for the GC0309/RTL8723CS configuration. Actions ADFU is the OEM recovery family, not MediaTek BROM. The Volume Up entry procedure and USB enumeration are now owner-confirmed; a successful recovery round-trip remains unverified. Use the matching manufacturer firmware and documented recovery route; do not flash a different J13 variant or guess addresses. A related legacy source reference is <https://github.com/jericho23/linux-atm702x>; exact board support is unverified. The firmware catalog at <https://www.cfirmware.com/index.php?a=downloads&b=folder&id=5147> lists the candidate `atm7051h_demo_q88_hd_8703bs_cob_demo_160621_large` (655 MB), a different Wi-Fi variant. Download could not be retrieved or verified here. Use only for offline inspection, not as a replacement image; J13 RTL8723CS driver integration requires board-matched evidence.

Build the local ARMv7 diagnostic binaries and deploy over authorized USB debugging:

```sh
make joinet-j13
./flash joinet-j13 --dry-run
./flash joinet-j13 diagnostic --yes
# Optional normal Android reboot after verified diagnostic deployment:
./flash joinet-j13 diagnostic --yes --reboot
```

`./flash joinet-j13` defaults to diagnostics, checks the complete observed stock identity, prompts unless `--yes` is given, stages only BusyBox and mixos-target in a content-addressed `/data/local/tmp/diamond-j13-*` directory and verifies both by ADB readback before execution. An identical pair is reused; incomplete or damaged copies are never overwritten. `--serial` selects one authorized device if multiple are connected. It never writes firmware partitions; `diamond`, `apps`, `splash` and `firmware` are explicitly rejected. `--reboot` requests a normal Android reboot, not ADFU. No J13 boot image is generated. Request the exact stock `.fw` package and documented recovery procedure from <https://joinet.com/contacto/>; the different RTL8703AS/MediaTek firmware variants are not compatible evidence. `mixos-target brom` and `mixos-target adfu` return a clear unsupported-programmatic-recovery result; it does not change device state. The verified OEM recovery round-trip is a prerequisite to an installable port.

Read-only J13 storage inventory and backups (authorized ADB, no firmware writes):

```sh
./flash joinet-j13 partition list > j13-partitions.json
./flash joinet-j13 partition dump actc --output j13-system.img --yes
./flash joinet-j13 partition dump acth --output j13-vendor-apps.img --yes
```

Only the identified, read-only stock system and vendor-app volumes with matching live sizes are supported for backup. Each successful backup includes an SHA-256 receipt. User data, misc, cache, unidentified boot volumes and raw offsets are excluded. Stock Android may deny block reads; the command stops without publishing an incomplete backup, and does not request elevated privileges. These backup commands require Android/ADB; they do not operate in ADFU mode and establish no physical offsets or restore capability. Passing `--transport adfu` explicitly returns an unsupported-transport error.

`device/common/camera/camera_probe.c` is a shared Linux V4L2 discovery component for onboard capture devices and USB UVC cameras. It checks capture capabilities rather than treating all video nodes as cameras. A full Camera app, dashboard tile and board sensor/ISP drivers still need integration. The probe does not stream or record.

## Using Diamond

- **Games, Media, Firefox, Storage, Xbox, Alice, Phone and Settings:** browse and launch from the 3D carousel only (touch on Alcatel, controller navigation on J36). Home controller hints appear only when a controller is connected on Alcatel. Phone and Alice remain visible on both boards; cellular actions require a supported modem and SIM. On J36 Phone is presently an unavailable-service placeholder.
- **Input:** gamepads use A to confirm and B to go back; on touch devices, tap the equivalent on-screen actions. Horizontal gestures navigate home tiles, and long lists scroll vertically. Use Settings to recalibrate or choose either landscape orientation. Alcatel samples its bound accelerometer independently at 8 Hz and applies a 320 ms whole-scene half-turn with eased overshoot; app processes remain alive and touch is resynchronized after the transition. Hold the tablet sufficiently upright: gravity alone cannot distinguish a flat 180-degree yaw. J13 requires a verified MC3230 mounting transform and display adapter before using this behavior. On Alcatel, an upward swipe starting at the bottom edge of an open app opens the application menu; Resume retains the running app, Close exits it. This menu does not freeze the game or provide J36's background-app manager yet.
- **Volume:** volume keys run independently of app execution. Successful adjustments display feedback; missing audio hardware is logged rather than presented as a system error.
- **Battery:** blue 80–100%, green 50–79%, yellow 20–49%, red 0–19%. Both dashboards prefer kernel capacity, then valid charge or energy counters from the same battery supply. Alcatel may display a marked approximate `~` percentage from the stock voltage/temperature table when not charging, or from a reported open-circuit voltage. Loaded charging voltage alone is not used as percentage. If no gauge is exposed, charging is shown without an invented percentage. This is not yet a PM8916 fuel-gauge implementation and charging limits remain unchanged. Voltage is in Device Info.
- **Wi-Fi:** select a network in Settings and enter its credentials. The indicator reflects actual network state. The broker starts independently of radio firmware and PolicyKit, with bounded restart attempts after exit and readiness checks for its D-Bus name and socket. A missing socket is reported before submitting a Wi-Fi operation. Wi-Fi waits for the broker, reports confirmed service errors, and reconciles uncertain operations by request ID instead of repeating network changes. Cellular signal strength remains unknown until the modem provides a valid measurement.
- **Notifications:** Settings → Notifications → Alert/None controls pop-up alerts. Alice receives SMS; supported managed-app overlays allow inline replies and incoming-call Answer/Decline actions. The background service and notification history do not rely on a foreground application. On Alcatel, compact alerts slide down from the top using the J36 system-notification easing; SMS alerts retract, calls remain until resolved, and touch outside a passive banner remains available. Phone and Alice use shared styled cards, action colors and scrollable lists. Arbitrary apps that bypass the presentation bridge are not yet composited.
- **Contacts:** SIM-backed contacts and in-memory name resolution are shared by Phone and Alice. Import/export is limited to `.Diamond-contacts` on a verified SD card; no USB or internal contact export. Complex USIM writes remain limited.
- **Xbox:** sign in through Microsoft's device-code flow. Access depends on plan, title eligibility, region and other account conditions. The modal uses the pinned egui 0.37.0 Id::unique API without suppressing warnings. Catalog hydration accepts wrapped and direct product-ID maps; service failures have explanatory dialogs instead of raw JSON. On verified J36 internal storage, the new profile mount retains non-secret settings/history/catalog data; Alcatel uses its existing app-data storage. Sign-in tokens remain memory-only until a protected credential store is supported. Sign-in, catalog and streaming against the live service have not been verified by this checkpoint.

### USB modes

Supported modes depend on the board. On J36, **Standard** uses normal OTG host operation; **Charge Only** disables data operation for charging; **PC Mode** presents the configured USB device/storage connection (requires the supported SD boot path); **Gamepad (HID/GIP)** presents the handheld as a controller to a compatible computer. Alcatel currently uses its normal USB diagnostic connection; equivalent gadget modes are not all implemented. Safely eject exposed storage and exit PC mode before removing a card or switching modes. USB modes are separate from firmware download modes.

## Diagnostics and remaining work

On Alcatel, open the actual enumerated `/dev/cu.usbmodem*` serial device at 115200 baud using `python3 -m serial.tools.miniterm`. Run `mixos-status` or inspect `/run/diagnostics/boot-phase`, `renderer.json`, `services-state.json`, `/run/mixos-radio-status`, `/proc/asound/cards`, and the firmware/modem/Wi-Fi/audio logs in `/run/diagnostics/`. Wait until application-image verification completes before assessing services. Use BusyBox explicitly if a shell applet link is missing.

Alcatel portable-profile firmware queries now keep the successful layout-validation banner out of machine-readable partition/address responses and separate diagnostic stderr. This fixes a confirmed cause of the NV path rejection and potential factory MAC fallback. Wi-Fi and modem start independently once their prerequisites are ready. A Wi-Fi link-up preflight now exposes the actual kernel rejection before supplicant startup. WCNSS crashes, modem startup and ALSA registration must still be resolved from live logs. The stock battery voltage estimate is not a fuel-gauge reading; r22.3.14 rejects loaded charging voltage as a charge percentage. PMIC charging limits remain unchanged. The current PM8916 telemetry does not establish net battery current. The status utility now reports available capacity, voltage, OCV, current, charge and energy counters. Wi-Fi stages the signed upstream wireless regulatory database from the authenticated runtime package and requests a kernel reload without changing regulatory limits; acceptance and connectivity must be confirmed. The modem must remain running continuously for two seconds before ModemManager startup; this improves failure classification, not DSP firmware compatibility. The last Alcatel white-bar handoff fix and static Microsoft artwork are preserved. When the dashboard verifies the already-lit Alcatel MSM framebuffer and a dummy-only console, it skips the extra KD_GRAPHICS and FBIOBLANK sequence. Unknown display state retains the old guarded path. The earlier kernel takeover still protects against exposing incomplete scanout; uninterrupted physical display across that handoff is not established. J36 now targets a five-second Microsoft logo hold from LK across early boot, followed by the animated Diamond instead of the static C-renderer fallback. Real handoff timing and boot-slot fit still need verification. Both animated Diamond spinners use the shared 85% boot scale and aspect-aware full-screen background. Alcatel starts its native CPU renderer immediately, converts only the changing spinner region after the first full frame, and deliberately keeps the early boot presenter CPU-only in r22.3.8. The dashboard renders its first frame in RAM, requests the boot presenter to stop, waits up to 12 seconds for confirmed release, then commits the first frame before probing input or starting its service clients. In r22.3.13 Adreno is preferred by default after the first safe framebuffer commit. GPU acknowledgments are polled instead of blocking the UI; at most one frame is in flight. r22.3.14 also retries failed GPU startup at most three times and polls outstanding frames more frequently. r22.3.15 keeps the existing framebuffer mapped during asynchronous Adreno startup without issuing a competing FBIOPAN_DISPLAY modeset. Failed handshakes close and reap the worker before returning to ordinary framebuffer commits. The worker publishes `gpu-dashboard-phase` before potentially blocking initialization operations, plus exact GL/EGL failures in `gpu-dashboard-startup.json`. A zero-frame worker is not hardware presentation. Set `mixos.gpu=off` for explicit framebuffer recovery. Automatic rotation still waits until the first frame and handoff are complete; an unconfirmed GPU release remains a safety stop. The early spinner is still CPU-only and external Xvfb applications are not hardware accelerated. The Alcatel dashboard restores continuous icon rotation. Inspect `/run/diagnostics/dashboard-startup`, `dashboard-last-exit`, `dashboard-heartbeat`, `dashboard-renderer-policy`, `/run/mixos-dashboard-handoff`, `/run/mixos-splash-release`, `/run/mixos-ui-ready`, `diamond.log` and `boot-splash.log` for startup failures. The expected startup stage is `first-frame-committed`. Inspect `gpu-dashboard-startup.json` (when present), `renderer.json`, `diamond-services.log` and `services-state.json` separately. An unconfirmed release never authorizes a new display writer. Phone reports actual modem capability flags, SIM, operator, registration and measured signal; an unavailable measurement is not shown as zero signal. Real 60 FPS, panel/rotation, sound card and call audio, modem/Wi-Fi stability, accurate battery capacity, all-core CPU bring-up, general application acceleration, secure Xbox credential persistence and current authenticated Xbox protocol/streaming parity remain device/integration work. The Alcatel application menu is an overlay, not a full scheduler-level pause. The new Rust and full firmware builds have not been compiled in this environment; the earlier focused J36 C rendering check belongs to r22.3.5. Use the validation record to distinguish source checks from hardware results.

Board-specific source: `device/alcatel-9006w/`, `device/j36-ultra/`; common build/splash: `device/common/`; shared UI: `device/j36-ultra/rust/`; Xbox client: `apps/openxcloud/`. Imported 9006W reference: <https://github.com/pixi7-lineage/android_device_alcatel_9006W>. Retain license notices and provenance records.


J13 diagnostic battery check (stock Android, after diagnostic deployment): run `mixos-target battery` using the exact target path printed by diagnostic deployment. This reads the ATC260x battery supply, reports valid kernel capacity and available current/voltage/counters, and never invents a percentage. No native J13 Wi-Fi or fuel-gauge port is claimed. The closest ATM7051H Q88 HD RTL8703BS firmware candidate could not be retrieved for inspection; the J13 uses RTL8723CS and the candidate is not verified for installation.
