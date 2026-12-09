# Current validation: r22

The current source/build evidence is in [VALIDATION_R22.json](VALIDATION_R22.json).
It covers the new source-built Alcatel kernel, target helper, J36 key/reset
components and LK/PID1, splash-format/rendering checks and the host flash gates.
No r22 physical device was accessed or flashed by this validation environment.
Earlier measurements below retain their original revision scope.

# Diamond r21 full Alcatel runtime validation

The cumulative source deliverable is `Diamond_Dual_Board_r21.zip`. Follow
[QUICK_START_R21.md](QUICK_START_R21.md) for four numbered rebuild/flash steps.
The complete machine-readable current record is [VALIDATION_R21.json](VALIDATION_R21.json).
Historical r20/r19 records follow this section and describe their original
validation dates; they do not override the current status below.

## Confirmed baseline and current scope

The user's r20 test confirms Diamond display output and a working USB shell.
Its status transcript identifies the MSM framebuffer, Goodix touch controller,
eMMC apps mount and persistent BOOT-tail log. The same transcript reports only
CPU0 online and an unavailable secure-firmware EDL call. Those two inherited
constraints remain; no new software EDL or SMP success is claimed.

r21 adds real application processes, Phone/Wi-Fi services, touch/landscape
integration, WCNSS/modem/audio dependencies, PMIC measurements and final
power-off preparation. All were built and checked offline. No r21 tablet was
flashed or tested by this environment. Compilation and fixture tests are not
proof of a physical radio link, call audio, charge gauge or successful power-off.

## Actual compiled and assembled products

The production source-kernel builder used Linux 6.12.121 at commit
`9d1a0a88d90ae4f45ec1a123b0a20ffd35ae54e4` with GCC 14 ARM hard-float. The normal source
policy remains the shared J36 moving `linux-6.12.y` pipeline. This validation
commit is a receipt, not a new pin or bundled kernel snapshot.

The kernel build verifies **37 compiled/linked driver entries**. Its
uncompressed memory span ends 2,120,368 bytes before the captured
ramdisk address. The existing panel/USB handoff and reserved 2 MiB BOOT-tail
logger remain in place. Independent Android-header and CPIO checks verify the
final packaged kernel, QCDT, dashboard, helper, supervisor and runtime scripts.

The real final components were assembled using the production board release
function, then passed through normal shared package validation and publication.
Component build caches were reused to avoid downloading another compiler tree.
This exercised the complete boot/apps assembly and package split, without
claiming that macOS/Multipass or a fresh empty-cache build ran here.

| Product | Actual bytes | SHA-256 |
| --- | ---: | --- |
| Source-built zImage | 4,913,408 | `c37450d2ad8d2154b36ae92fff01d90637205a72e326df7c8c7f377b1c1da425` |
| QCDT | 55,296 | `429fadc9c0ede305672406bae81fb2def0758aeff026221fe35b984ed4d800c2` |
| Static ARM dashboard | 1,817,484 | `a6010dc4874a269191ca5e3fba68c7df6b3e2512e3832ab64583a2388ef56b61` |
| boot.img | 7,630,848 | `496a98d45a069254bc8e55604c3a83460f16cdc2734b13847ea8efbbfa22a434` |
| mixos-apps.img | 826,277,888 | `f57d3a4ec031f651bf99877aedccba39e9d9d7db7a35334216456596c005ac45` |

These hashes identify this validation build. Apps package updates, a different
source selection and each boot build's log activation ID can produce different
hashes on another build. The downloadable ZIP contains cumulative source and
original reference/loader assets, not these rebuilt boot/apps images.

## Complete app payload and real activation gate

The private ARMhf runtime contains 389 authenticated Debian packages plus
source-built openxcloud and the board's native applications/helpers. Dependency
inspection checked 1106 ARM ELF objects with no unresolved DT_NEEDED names.
Actual ARM execution checked browser/media/ModemManager/mixer version output,
Python/Tk/D-Bus imports and supervisor/input protocols. The dashboard's exact
ARM release binary rendered four QEMU previews at 1024x600.

The final compact ext4 image is **826,277,888 bytes
(788 MiB)**. It has no journal and no default growth allowance, and
was checked with e2fsck. It is sized from actual payload content; the old
145.8 MB minimal Alcatel image did not contain this full app/runtime set.
J36's separately measured image is not forced to the same size or content.

An independent debugfs extraction of this actual image was verified with the
exact `verify_release` function and ARM BusyBox extracted from its matching
boot.img, under QEMU. Every regular-file digest and relative-link contract is
included in this check. This gate caught a non-ASCII Debian certificate filename;
the builder now gives that certificate an ASCII content-derived name without
changing its certificate bytes or the CA bundle, and rejects other unsupported
manifest paths early. The final image passes the unchanged strict boot verifier.
No host filesystem mounts or physical devices were used by this check.

## Executed tests

| Check | Result and scope |
| --- | --- |
| Mainline driver/DT/PMIC tests with real kernel products | 118 passed, no skips |
| Capture-bound radio/firmware tests | 8 passed, including actual capture case |
| Broad board Python regression | 408 passed, 1 capture-environment skip; that case passed separately above |
| Native dashboard | 68 passed; actual ARM build and 4 QEMU previews |
| Native service/UI/audio backend | 29 passed |
| Target helper Go |38 top-level tests passed; nested cases also passed |
| Storage/profile/session | 28 passed; transactional fixtures, no device writes |
| Shared build / shared release | 31 / 7 passed |
| Final application-runtime contracts |17 passed |
| Actual ARM BusyBox/apps/ext4 tests |25 passed |
| Actual final boot/apps manifest and content |Passed with the matching boot's verifier and BusyBox |

Counts overlap: several targeted suites are also in the broad Python run.
They must not be added into a misleading unique-test total. The broad run
preceded the last certificate-path correction; its affected focused suite and
actual image gate were repeated afterward. Reports retain the exact scopes.

## Shutdown, data and hardware limits

A 1.2-second Power-key hold and the Power control open the same menu. Power off
uses the real target helper, stops owned processes, verifies the modem is
stopped while rmtfs remains available, waits for children to exit, flushes and
unmounts private data, then requests Linux POWER_OFF. The PM8916 final prepare
handler executes disable/settle/type4/enable/readback before PS_HOLD release.
If preparation fails, the release guard prevents that final power transition.
Restart remains a separate operation; the OEM emergency long-hold reset is
preserved. Physical power-off with and without a charger is still untested.

Original modem/persist/NV sources are read-only. Private NV copies and app state
can persist only in a validated existing userdata/Diamond directory. Unknown,
encrypted, unsuitable or foreign storage is preserved; explicit RAM fallback
or unavailable status is reported. No userdata formatting is performed.

Wi-Fi and modem bring-up, battery identification, physical touch/orientation,
speaker/headphone playback and actual app responsiveness require tablet tests.
ModemManager call/SMS/SIM control is implemented; two-way call audio and a
mobile-data APN interface are not implemented. Battery percentage remains
unknown rather than inferred from an unverified cell profile. Xbox tokens are
not persisted; device-code sign-in uses another device.

A complete Xvfb display smoke test was blocked by this sandbox's AF_UNIX socket
restriction. Version/import tests and UI previews passed, but are not evidence
of a full browser or Xbox display session. The application path uses software
rendering; GPU acceleration and streaming performance are not claimed.

Every prior r20 source member is retained. 295 J36/MVII/host-tool and entry-point
files are byte/mode-identical to r20. Shared orchestration only gains the
required full-runtime dependencies/validation. No private capture, original
radio state, signing key, downloaded SDK or full kernel source tree is bundled.

## Historical r20 validation

The following is the original r20/r19 record. Its pending r20 hardware claims
are superseded by the user's successful r20 boot and USB-shell report above.

---

# Diamond r20 framebuffer and USB connection validation

The cumulative source deliverable is `Diamond_Dual_Board_r20.zip`. Use the
numbered commands in [ALCATEL_EMMC_LOGS.md](ALCATEL_EMMC_LOGS.md). The attached
r19 capture now confirms visible framebuffer console output and records the
dashboard's next failure: `no fb0 device node`. r20 supplies the missing kernel
interface, gives the dashboard ownership of the text console's graphics mode,
and connects the USB controller to the PMIC cable detector already used by its
PHY. Physical r20 dashboard rendering and USB enumeration remain untested.

## What the latest capture establishes

`evidence(8).zip` has SHA-256
`a067d74e68db72cdc48587086c5427927b54f07263564b6497a7cef2348f17d4`.
ZIP CRCs, member lengths/hashes, Android image checksum and both GPT copies
were checked. Offline BOOT-tail decoding reproduces the attached console text.
The original GPT and aboot bytes are unchanged. These were local file checks;
no tablet or other physical device was accessed.

The full BOOT partition SHA-256 is
`def2995ee2c141a54c46e0eb7e12b6914d2b680349e2cb3a6e23924b37b95058`.
Its installed image and logger activation IDs both equal
`43c971d5eaa645058dfcd427013cdddc`. The console contains 72,426 decoded source
bytes. Its record format is structurally checked but has no payload checksum
or atomic-write guarantee. The ID identifies a build, not a unique power-on;
freshness remains `matching-image-unknown-boot-attempt`.

The log records successful MSM DRM initialization, framebuffer-console
registration, HX8279A panel probe, eMMC access and verified apps activation.
The r19 ARM32 display-domain handoff no longer returns the preceding KMS
`EBUSY`. The user's visible panel/text observation independently agrees with
that progress. All three saved userspace checkpoints work and show the same
missing-node dashboard failure, including the checkpoint after 66 seconds.
This establishes a userspace framebuffer-interface problem rather than a short
registration delay. The sanitized record is
[r19-hardware-log-analysis.json](device/alcatel-9006w/mainline/r19-hardware-log-analysis.json).

## Framebuffer interface and graphics ownership

The configuration extracted from the actual uploaded kernel has framebuffer
console, DRM fbdev emulation, `CONFIG_FB_CORE` and devtmpfs enabled, but
`CONFIG_FB_DEVICE` disabled. In this exact Linux source, that option controls
the userspace character driver and framebuffer device registration independently
of fbcon. Kernel console text can therefore work while `/dev/fb0` cannot exist
as a usable framebuffer interface. Fabricating a node would not supply the
missing driver operations.

r20 explicitly requests `CONFIG_FB_DEVICE=y` in the board's allnoconfig
profile. Both the source builder and product importer require the resolved
framebuffer options. The build also verifies hashed ARM `fb_chrdev.o` and
`fbsysfs.o` products and their specific final-linked `fb_register_chrdev` and
`fb_device_create` functions. The real uploaded configuration is rejected by
the new gate; changing only its missing option passes that capability check.
See [framebuffer-device-evidence.json](device/alcatel-9006w/mainline/framebuffer-device-evidence.json).

The dashboard now opens and retains `/dev/tty0` with `O_NOCTTY`, verifies its
character-device type, and changes text mode to graphics mode before unblanking
and presenting the framebuffer. It restores only a transition it owns, on
ordinary return/error paths, including unblank failure. Existing graphics mode
is left alone. Absent/unsupported VT interfaces preserve stock-kernel no-VT
compatibility. Printk and persistent logging continue independently.

The release uses `panic=abort`; default signal termination, fatal signals and
SIGKILL do not guarantee Rust cleanup or VT restoration. This is not a crash
recovery protocol. Tests inject device/ioctl operations and never modify the
host console. Two independent read-only reviews found no blocking ownership,
ioctl ABI or cleanup-order defect.

The exact MSM fbdev implementation already supplies GEM/PRIME mmap and DRM
blank/pan operations. The logged virtual-address warning is a separate sysmem
drawing-helper warning; it does not prove userspace mmap failure. No speculative
mmap or panel-sequence correction was added.

## USB VBUS connection and saved diagnostics

At all three captured checkpoints, configfs binds `ci_hdrc.0`, ttyGS0 exists,
and the PMIC extcon reports `USB=1`, while the UDC remains `not attached` with
unknown speed. The uploaded DT connects that PMIC supplier to the PHY only.
ChipIdea reads its own VBUS extcon from the controller node; the PHY property
does not provide this controller input.

r20 adds `extcon = <&pm8916_usbin>` to `&usb`, following the matching upstream
MSM8916 peripheral-board arrangement. A compiled-DT gate verifies enabled
ancestors, peripheral role, the actual connected PHY, the PM8916 SID0 input at
`0x1300`, and both consumers' resolved provider. It rejects missing, unrelated,
unresolved, disabled and malformed references. The missing connection and its
source consumption path are verified; physical enumeration after correction
and the precise cause of the old unattached state are not proven.
See [usb-vbus-dt-evidence.json](device/alcatel-9006w/mainline/usb-vbus-dt-evidence.json).

The existing three finite startup snapshots now also record the framebuffer's
sysfs device number and whether `/dev/fb0` is missing, a character device, a
symlink or another type. There are still eight bounded records per checkpoint,
with a 160-byte source limit per record. The helper does not open the framebuffer
or storage, and remains a background observation path.

## Executed r20 validation

| Check | Result |
| --- | --- |
| Production source-kernel builder | ARM32 kernel, DT and driver build passed |
| Upstream source | Linux 6.12.121, commit `9d1a0a88d90ae4f45ec1a123b0a20ffd35ae54e4` |
| Compiler | Debian GCC 14.2.0, ARM hard-float target |
| Compiler warning/error lines | 0 |
| Compiled and linked driver entries | 22, including both framebuffer interface objects |
| Mainline tests | 103 passed, no skips; includes real kernel and DT products |
| Kernel-product tests | 18 passed |
| Mainline integration tests | 21 passed |
| Runtime packaging tests | 11 passed |
| Startup snapshot tests | 6 passed |
| Unique Python tests | 159 passed, no skips |
| Native framebuffer/VT tests | 13 passed, including eight new guard tests |
| Actual ARM dashboard | Static ARM EABI5 hard-float release compiled with pinned Rust 1.85.1 |
| Production boot packer | Source kernel/QCDT, new dashboard and current scripts assembled successfully |
| Independent BOOT/CPIO inspection | Header checksum, compiled payloads, all current runtime assets and reserved-tail bounds verified |

The validation kernel is 3,822,944 bytes, SHA-256
`344f98af93d841c4d3b63b5b86ac8805f8a0346448bf9db567277d78ab763092`.
The QCDT is 53,248 bytes, SHA-256
`1d03559dc16624458ca9c5b0cb641d04c81466600ca81933b70d97bd62e281c4`.
The new dashboard is 1,692,116 bytes, SHA-256
`f9799b8b1c81a40a78dc57a671ec522127cb5d1208d8c8088e1414cc3fa49ef7`.
All 42 inputs recorded by its production source receipt still match.

The assembled validation BOOT prefix is 6,131,712 bytes, with 59 CPIO members.
It fits before the reserved 30 MiB boundary, and the uncompressed kernel memory
span fits before the captured ramdisk address. This assembly uses the newly
compiled UI with validated captured BusyBox, mixos-target and apps-contract
inputs. It does not claim a fresh apps filesystem or complete release
publication. The build's generated logging ID also means another packed BOOT
can have a different whole-image hash.

Normal builds still acquire the upstream source through the shared J36-derived
pipeline. No source-kernel snapshot, replacement kernel binary, private capture
or signing key is bundled. Native macOS/Multipass execution, a complete apps
release, the separate stock recovery package and physical r20 testing were not
run here. Use the guide to build and install the matching normal apps/boot pair.

The working J36 sources, flash transports, shared orchestration, stock recovery
inputs and BOOT-tail geometry are preserved. The mainline secondary-CPU and SCM
EDL limitations remain separate; r20 does not claim a software EDL round trip
from normal Diamond. The stock recovery shell remains the established fallback.

## Historical r19 validation

The following section records r19 before the latest hardware capture. Its
hardware-pending statements describe that earlier delivery; the confirmed
panel/fbconsole and saved userspace snapshots above supersede them.

---

# Diamond r19 display and startup-log validation

The cumulative source deliverable is `Diamond_Dual_Board_r19.zip`. Follow
[ALCATEL_EMMC_LOGS.md](ALCATEL_EMMC_LOGS.md) for the numbered commands.
This revision corrects an ARM32 MDP5 DMA-domain ownership failure identified
from the r18 console, and adds finite userspace snapshots to that saved log.
No r19 display or USB hardware success is claimed.

## What the attached hardware evidence now proves

`evidence(7).zip` has SHA-256
`f0932332c9c86efef7fa7a136494d00c92c33abe533cbc2dba1d500cc2a54dbe`.
Its member hashes/lengths, Android image-header checksum and both GPT copies
were independently checked. Offline decoding of the captured BOOT tail
reproduces the attached `emmc-bootlog.txt` byte for byte. The original GPT and
aboot bytes are unchanged. No hardware was accessed during this analysis.

The installed image's ID and the backend activation ID both equal
`e5b53bb042344b95993024cecaf1c017`. The console contains 66,796 decoded source
bytes, including Linux 6.12.121, `/init` at 0.322 seconds, eMMC at 0.654 seconds,
logger registration at 1.127 seconds and the apps mount at 1.559 seconds.
This is hardware confirmation of the r18 corrected logger and mainline
userspace startup. It supersedes the earlier zero-tail uncertainty.

The ring is structurally valid and matches the installed build. It has no
checksum/atomic-write guarantee and its ID is not a per-attempt identifier;
freshness remains `matching-image-unknown-boot-attempt`. The full BOOT SHA-256
is `4e2b942198cd660d0a21be7d35e15be26793aaa7832a3ebb395515ba8e79a624`.
Raw captures and complete user logs are not bundled. The sanitized analysis is
[r18-hardware-log-analysis.json](device/alcatel-9006w/mainline/r18-hardware-log-analysis.json).

## Reproduced display obstruction and correction

The printed failure is: MDP5 v1.6 at 0.468117 seconds, KMS failure at
0.484708 seconds, then component bind `-16` and a propagated panel probe error.
The exact source's 16 ms delay precedes private IOMMU address-space creation;
this identifies a different stage from panel preparation/DCS writes.

The captured kernel enables `CONFIG_ARM_DMA_USE_IOMMU`. ARM DMA setup already
attaches an unmanaged domain to MDP5. The original MSM code attempts a second
attachment without giving up that owner, and the IOMMU core returns `EBUSY`.
The regression executes the original C function and reproduces this error.
A primary upstream maintainer report describes the same MSM/ARM32 ownership
mechanism on another board; it corroborates the source diagnosis without
proving this tablet's post-correction display operation.

The board-owned patch releases only the known ARM mapping for
`alcatel,9006w` / `qcom,mdp5`, checks that it is still the current owner and that
the group contains only this device, and retains ordinary IOMMU enforcement.
It allocates the candidate before handoff and fixes detach-before-free ordering
on KMS address-space allocation failure. The group is a static SoC group; the
public membership check and legacy detach API are separate operations.

Sixteen tests compile and execute the actual patched C functions. They cover
reference ownership, original failure, foreign/shared groups, other boards,
allocation/attach failures, retries, rebind, ARM-disabled builds and idempotent
patch application. Independent review also checked the related upstream ARM
detach-order hazard: this board uses `QCOM_IOMMU`, whose page tables use the
IOMMU provider device and are freed after detach returns, rather than the
legacy `MSM_IOMMU` client-device path affected by that separate problem.
See [drm-dma-domain-evidence.json](device/alcatel-9006w/mainline/drm-dma-domain-evidence.json).

## Saved userspace observations

The old log shows successful USB PHY, ChipIdea and gadget probes. Those do not
prove a host connection, and runtime USB/dashboard messages previously stayed
in RAM. The r19 helper takes three background checkpoints after scheduled
delays of 2, 10 and 65 seconds, with eight records each. It reads UDC, extcon,
gadget binding, provider state and 160-byte log fragments, then exits.

The helper retains one verified `/dev/kmsg` descriptor, preserving per-open
rate limiting. Each message is escaped and bounded below the exact kernel's
1024-byte write limit. The largest measured control-heavy test record is
688 bytes; the calculated worst-case record is 728 bytes. Three checkpoints
produce at most 24 records. The helper never opens storage or changes USB
configuration, and is absent from stock recovery images. A stuck kernel sysfs
read could stall the helper, but the background hook does not gate PID 1.

The real captured BusyBox contains all required applets; its matching build
configuration supports the used `head`, `tail` and `stat` forms. Six behavioral
shell tests and eleven runtime packaging tests pass. The shell tests use host
applet stand-ins and local files, not an actual ARM execution environment.

## This revision's executed validation

| Check | Result |
| --- | --- |
| Production source-kernel builder | Full ARM32 kernel, DT and modules build passed |
| Upstream source | Linux 6.12.121, commit `9d1a0a88d90ae4f45ec1a123b0a20ffd35ae54e4` |
| Compiler | Debian GCC 14.2.0, ARM hard-float target |
| Compiler warning/error lines | 0 |
| Compiled and linked driver entries | 20, including the MSM IOMMU object |
| Kernel product importer | All configuration, DT, object and provenance receipts accepted |
| Mainline suite | 87 passed, including 16 display-domain tests |
| Startup helper | 6 passed |
| Runtime packaging | 11 passed |
| Unique Python tests | 104 passed, no skips |
| Normal/recovery ramdisk assembly | Current scripts assembled with actual captured static ARM assets |
| Ramdisk inspection | Current helper in mainline only; current init and all expected ARM binaries match |

The compiled validation kernel is 3,820,888 bytes, SHA-256
`f93d60e72f1d7c1d62a175c64844bb598de0d1ae4ffb1f81dc13a9aa4c61406d`.
The QCDT is 53,248 bytes and unchanged from r18, SHA-256
`97021b8f29505288b1533d2fd657322de198b6803f282a0a95243ed53c5375b2`.
The linked image/BSS memory span fits before the captured ramdisk address.
The `6.12.121-diamond-pixi7-dirty` release identifies the source-owned board
patches; no kernel snapshot or replacement kernel binary is delivered.

The original r18 source archive was the cumulative baseline. All 232 paths
containing J36 or under `MVII/`, all 20 paths containing `/qdl/`, and all nine
Alcatel Go target-production files remain byte-identical. Shared orchestration,
flash transports, panel sequencing, CPU policy, SCM/EDL paths, BOOT-tail bounds
and the validated original stock recovery inputs are unchanged.

The full kernel builder and ramdisk assembly were run here. The ramdisk check
reuses validated target binaries from the hardware capture; it does not claim
a fresh UI/apps compile. Full release publication, the stock diagnostic package,
native macOS/Multipass and physical r19 testing were not rerun. The user guide
builds the complete matching apps/boot pair on the user's existing environment.
Historical r18/r17 validation records below remain labeled by revision.

## Remaining hardware work

Test the newly compiled pair. Successful display output would validate the
handoff on hardware; a later failure can still occur in panel preparation or
modesetting. The new userspace snapshots should distinguish USB binding,
cable/UDC state and console startup failures. Allow about two minutes before
returning to EDL for a new capture.

The recorded early secondary-CPU setup failure and unavailable mainline SCM
EDL call are separate unresolved limitations. r19 does not change them or
promise cable-free EDL from normal Diamond. The earlier working stock-kernel
BusyBox recovery retains `mixos-status` and its verified legacy EDL route.

## Historical r18 validation

The following records describe the previous r18 delivery before the latest
hardware capture. Their hardware-pending statements reflect that earlier
point in time; the confirmed persistence above supersedes them.

---

# Diamond r18 MMC logger correction validation

The single cumulative deliverable is `Diamond_Dual_Board_r18.zip`. Follow
[ALCATEL_EMMC_LOGS.md](ALCATEL_EMMC_LOGS.md) for the numbered commands.
This revision corrects the parent-device check in the Alcatel eMMC console
backend. It does not claim a solved mainline black screen.

## Actual uploaded evidence

The new evidence archive has SHA-256
`690f43b9c940c1f43db74f78d4499d7b804edba1fe62612e9739f6faedf34409`.
Its normal BOOT image contains a 6.12.121 mainline kernel with
`CONFIG_DIAMOND_BOOTLOG=y`, pstore/console/zone enabled and logging ID
`4dd0dda15f3a4f8b961df4cd29164264`. The Android checksum verifies; both GPT
header/array CRCs verify and the partition copies agree. The entire reserved
2 MiB BOOT tail is zero.

The uploaded kernel has `CONFIG_MMC_BLOCK_MINORS=8`; the verified BOOT partition
number is 23. Linux assigns an extended major (259) to partitions outside the
parent disk's consecutive minor range. The r17 code checked that child number
against MMC major 179, rejecting the correct BOOT partition before logger
registration. r18 checks `disk_devt(bdev->bd_disk)` instead. The controller,
non-removable property, UUID, volume name, index, sector geometry, installed
image/header ID and reserved-tail limits are retained.

The two separate terminal logs show a functioning stock 3.10.49 diagnostic USB
shell and `mixos-status` reaching saved-log decoding. The read-only recovery
reader therefore works on this tablet. The captured normal BOOT image and the
later recovery shell are different image roles; a missing recovery image ID
is expected. Neither the zero tail nor successful recovery proves how far the
mainline kernel ran.

Source evidence and exact primary-source references are recorded in
[bootlog-numbering-evidence.json](device/alcatel-9006w/mainline/bootlog-numbering-evidence.json).
No private captures or pasted logs are bundled in the source archive.

## Reproduced defect and regression

The test extracts the actual production `diamond_bootlog_is_emmc()` and
`diamond_bootlog_identity()` functions and compiles them with block-device and
controller fixtures. With the original predicate restored in a temporary copy,
it compiles but fails the first valid extended-MMC-partition assertion. With
the correction, legacy and extended partition numbering pass and **17 identity
mismatches** are rejected. These include a non-MMC parent even when the child
reports major 179, the SD slot, removable media, wrong partition number,
geometry, UUID, name and absent metadata. The fixture does not open storage.

The existing Go reader also passes a new complete bounded-read regression with
parent `179:0` and BOOT partition 23 at `259:17`, including GPT identity checks,
console decoding and closure of both handles. Its production code is unchanged.

## This revision's executed validation

| Check | Result |
| --- | --- |
| Production Alcatel kernel builder | Full ARM32 kernel, DT and modules build passed |
| Upstream source | Linux 6.12.121, commit `9d1a0a88d90ae4f45ec1a123b0a20ffd35ae54e4` |
| Cross compiler | Debian GCC 14.2.0, ARM hard-float target |
| Compiler warning/error lines | 0 |
| Compiled and linked driver entries | 19, including the corrected console backend |
| Product importer | All generated kernel/config/DT/driver receipts accepted |
| Mainline Python suite | 71 passed |
| Boot-log build binding | 6 passed |
| Log decoder | 14 passed |
| Offline collector integration | 3 passed |
| Diagnostic package guards | 8 passed |
| Python total | 102 passed, no skips |
| Target helper Go suite | 28 top-level tests; 110 passing test events including subtests |

The actual validation kernel is 3,820,568 bytes, SHA-256
`82f55e3c2bf715a9f249f0de470fb74a7866cbc5b5cb085b095caad623c76476`.
Its build release string is `6.12.121-diamond-pixi7-dirty`, identifying the
source-owned board patches on this full tagged checkout. This does not freeze
the moving source branch or change the user's compiler selection.
The compiled QCDT is byte-identical to r17:
`97021b8f29505288b1533d2fd657322de198b6803f282a0a95243ed53c5375b2`.
The final image/BSS memory-span check passes before the captured ramdisk start.
Pstore still initializes at filesystem-init level and the async attach worker
at the following synchronous filesystem-init level.

All 163 existing J36 files, all 19 qdl-directory files and all nine Go target
production files were compared with the delivered r17 ZIP and remain
byte-identical. The single normal build-report revision field is now `r18`.
There is no change to the mainline configuration, flash transport, log format,
reserved tail, stock recovery kernel, panel sequence or CPU setup.

The production kernel builder was run directly, as used by the shared board
pipeline. Full apps/boot publication, diagnostic-package reconstruction,
native macOS/Multipass execution and physical-device testing were not rerun
locally in r18. The earlier r17 full-pipeline results below remain historical
results, not new r18 claims. The numbered guide builds the complete matching
apps/boot pair on the user's existing environment.

## Remaining hardware question

This corrects a deterministic logger rejection **if MMC initializes**. It does
not establish that the failed mainline attempt reached storage. After building
and attempting r18, another EDL capture can show whether the corrected logger
saved messages. Storage, worker progress and completed writes are still needed;
there is no pre-MMC or panic-safe persistence guarantee. The image ID identifies
a build, not an individual boot attempt. No agent opened or flashed a tablet.

## Historical r17 validation

The following records describe the previously delivered r17 build. Their
hardware-pending statements reflect the evidence available at that time.

---

# Diamond r17 persistent-log and recovery validation

The single cumulative source deliverable is `Diamond_Dual_Board_r17.zip`.
The numbered user workflow is [ALCATEL_EMMC_LOGS.md](ALCATEL_EMMC_LOGS.md).
All results in this section are host compilation, synthetic tests, offline
evidence inspection or package preflight. No tablet was opened or flashed.

## Implemented logging and recovery

The Alcatel source profile builds a pstore/zone console backend bound to the
original validated internal eMMC BOOT partition. Its final 2 MiB is reserved;
the captured original tail contains only zero bytes. The BOOT image prefix must
fit before byte 31,457,280. Normal and diagnostic package validation and flash
plans enforce this bound without resizing the partition.

The logger checks the actual SDCC1 eMMC, partition UUID/name/index/start/size,
logical sector size, disk capacity, Android image extent and matching runtime /
stored-header activation IDs before registering. It starts from an asynchronous
`fs_initcall_sync` worker. A conditional board patch makes the pstore filesystem
available at `fs_initcall`, and a private mount permits zone recovery without
PID 1. This was checked against the selected Linux source and actual linked
initcall symbols. J36 retains its normal behavior.

The console replays buffered printk messages once storage becomes available.
It writes through synchronous normal-context block I/O and refreshes Linux
6.12's cached `f_iocb_flags` after setting `O_DSYNC`. Interrupt, atomic, panic
and shutdown contexts refuse direct I/O; pstore's deferred worker can flush
when execution is suitable. No panic-safe raw MMC write path is claimed.

The diagnostic target builds a separate BusyBox ramdisk around the original
stock kernel and QCDT. Independent inspection verifies byte equality of those
components and both complete command-line fields, including vendor bytes after
their NUL terminators. A final integration check caught and corrected an
unintended field normalization; the new regression test rejects that case.

Both actual images contain the current target helper and the `mixos-status`
alias with the expected `diamond` or `recovery` profile role. The reader checks
primary-GPT hash/CRC and exact disk/BOOT identity, uses verified read-only block
nodes, and limits access to the GPT prefix plus BOOT header/tail. No write,
mount, erase or generic path/offset interface is exposed. The EDL collector
decodes the already-captured full BOOT file without extra device reads.

## Final test results

| Python suite | Tests | Result |
| --- | ---: | --- |
| alcatel | 359 | Passed |
| mainline | 70 | Passed |
| common-build | 31 | Passed |
| release | 7 | Passed |
| host-tools | 5 | Passed |
| Total | 472 | No failures, errors or skips |

The Python runs used the actual original capture, ARM BusyBox under QEMU, and
the compiled r17 DTB/source/dtc fixtures. A stale shared Make test was updated
to assert the separate diagnostic builder's actual dispatch. The final Alcatel
suite was rerun after the header-preservation correction.

| Host Go run | Passed cases | Result |
| --- | ---: | --- |
| standard | 170 top-level / 269 subtests | Passed |
| libusb | 171 top-level / 269 subtests | Passed |
| diagnostic-race | 28 top-level / 96 subtests | Passed |

The reader's separate Go module also passed 27 top-level tests (109 test
events), including retained status/EDL behavior. The actual packaged ARM helper
was then executed under QEMU with `mixos-status --help`, exit 0. No device nodes
were opened by that help-only execution.

The normal shared build and `make alcatel-diagnostic` both passed. A complete
ARM kernel, DT and modules compile had zero warnings; final normal publication
passed all image/report inventories. The native Linux libusb host binary and
Darwin amd64 no-CGO cross-build passed. The Darwin check is a compile check,
not a native macOS USB or Multipass test.

Independent review verified the actual Android header checksums, embedded
configuration and helper, activation IDs, compiled driver/link receipts, package
release IDs, read-only apps identity and all three final `flash --dry-run`
preflights. All **199 protected baseline file hashes** matched afterward.
The original BusyBox input retained its bytes and mode 0644; packaged BusyBox
has executable mode 0755. The 17 previously validated qdl source files remained
byte-identical to the trace1 baseline.

## Measured validation builds

The selected shared upstream cache was Linux 6.12.121, commit
`9d1a0a88d90ae4f45ec1a123b0a20ffd35ae54e4`, branch `linux-6.12.y`.
The source-built kernel has 19 checked compiled/link driver entries,
including `fs/pstore/diamond-bootlog.o`. The logger's final initcall follows
pstore filesystem initialization. These are resolved build records; the source
ZIP contains no Linux checkout or prebuilt replacement kernel.

| Local validation artifact | Bytes | SHA-256 |
| --- | ---: | --- |
| Normal `boot.img` | 6,127,616 | `3c0257c12eeae068ea2961daf373767ed22d9592e2768cbcd9be0e355ee62b0d` |
| Normal `mixos-apps.img` | 6,291,456 | `5d837dfe89d1cd7bc623349446974f69edfc7e16ce709971cca773a1d5cf7f83` |
| Diagnostic `boot.img` | 9,105,408 | `2a32dc832f22abad510a4779b1a3f1f1ecea2e00796c65af1caf9b2a0d1b4ede` |

The normal activation ID in this local build is `32e666d1a863425995c6f293953af1c6`.
The packager generates a new image ID and apps identity for later builds;
your locally built file hashes are therefore not expected to equal this table.
Both local image prefixes end well before the protected log tail.

## Actual old evidence and limits

The supplied `evidence(4).zip` has SHA-256
`9053dfe6ba67901d0f181df4bfbddcfcd211beadc9d6ef1fd263693a66ed89d5`.
Only its explicit BOOT member was extracted for the new decoder check. Its
tail header is zero, the installed r16 image has no activation ID, and the
result is `unavailable` with zero decoded console bytes. The archive stayed
byte-identical. New r17 logs cannot be recovered retroactively from that boot.

Persistence requires eMMC initialization, worker progress and completed I/O.
Messages lost before that point, overwritten from RAM, or interrupted during
a flush may be unavailable. This is an upstream console-zone format with no
checksum or transactional guarantee. Length/cursor checks cannot exclude a
torn payload. A matching ID identifies an image build, not its latest boot
attempt; recovery without a normal image ID reports saved records as unbound.

The black-screen cause, OEM acceptance, normal hardware boot and actual eMMC
log persistence remain unverified. A future log should identify the last
recorded startup stage; an empty log alone cannot prove Linux never ran.
The added tracing and synchronous I/O also change timing. No new panel-power,
CPU, modem or bootloader behavior is inferred from the absence of USB.

## Historical r16 trace validation

The sections below retain their original revision-specific results.

---

# Diamond r16 trace update validation

The single cumulative deliverable is `Diamond_Dual_Board_r16_trace1.zip`.
[ALCATEL_TRACE.md](ALCATEL_TRACE.md) contains the current four steps: extract,
run `make tools`, enter EDL, and collect with `--kernel-log`. The installed
image is retained for this attempt. Normal Alcatel image builds remain revision
r16 and continue through the existing shared upstream-source pipeline.

## Latest installed-image evidence

The latest uploaded `evidence(3).zip` is 8,790,777 bytes, with SHA-256
`060a8b4666acaa8ad52be1fa870354f80cd6d40f1468021e1dafab4bb6562aa2`.
Its archive checks, manifest member lengths/hashes, both GPT CRCs, partition
geometry and Android boot checksum pass. The GPTs and OEM aboot are unchanged
from the preceding capture.

| Item | Result |
| --- | --- |
| Installed command line | Exactly one `cpuidle.off=1`; the intended r16 idle option is present. |
| Meaningful padded boot image | 5,771,264 bytes; SHA-256 `ca1f9fb2db6311b5f40af9cac01612b17f98e070d864fe590096bdd282b2ca00`. |
| Earlier user-reported local file | SHA-256 `a99f4bdef7bae8c5c8bb2b69b5f94a6b57198907ae430b21bc7b8050fb3082ee`; different from the captured meaningful image. |
| Kernel and QCDT | Byte-identical to the preceding capture. The zImage remains `fd44dfa96985ca3e91d9dd9556ed1fa9e21b3a2d391557dc9f93da779f3feaf1`. |
| Initramfs | Same 56 entries, names and modes. Only `etc/mixos-apps.conf` and the dashboard contents changed. |
| Dashboard difference | 2,077 bytes differ, all within `.rodata`; executable code and other sections are identical. Exact changed asset provenance was not established. |
| BusyBox, init and USB helpers | Byte-identical to the preceding capture; BusyBox still matches the known-working binary. |
| Installed apps partition | Not included; no installed-apps match or mismatch is established. |
| Linux startup trace | Not present in this ordinary storage capture. |

The checks establish the installed idle option and image integrity. They do
not establish successful Linux execution or exact equality with the earlier
`a99f4b...` local file. The different hash is not, by itself, evidence of
corruption or a reason to flash again.

The preceding two attachments were identical captures of the pre-r16 installed
image, collected with the r16 host helper. Their optional diagnostic attempt
timed out before a complete, ACK-terminated first fingerprint was saved. The
old error did not retain response progress. That timeout does not establish
zero USB bytes, empty DDR, an unsupported command or an authentication failure.

## Scope of the host update

Only `tools/internal/qdl/pixi7_printk.go` and its test file change executable
source behavior from the delivered r16 archive. Failure reporting now records
address-echo acceptance, ACK acceptance, decoded versus requested bytes,
completed XML document/byte counts, newly received wire bytes, initial pending
bytes, pending bytes at failure and a bounded hexadecimal prefix. The prefix
contains at most 64 raw bytes, rendered as at most 128 hexadecimal characters.
The error remains wrapped with `%w`, preserving timeout/cancellation identity.

`xml_documents` and `xml_bytes` count completed framed envelopes, including
ones subsequently rejected; they are not counts of accepted valid messages.
`pending_prefix_hex` is the remaining buffer after existing padding/framing
handling and need not be the start of the original USB response.

All request bytes, fixed ranges, timeouts, identity gates, ACK requirements and
save rules are unchanged. There are no additional device commands, reads or
retries. A partial response is still an error and cannot become a successful
saved fingerprint. Successful diagnostic output and normal public flash
behavior are unchanged. The existing Python collector includes the richer
error in the result JSON and evidence manifest.

This is a diagnostic improvement. It is not a demonstrated fix for the black
screen. No new kernel, device-tree, BusyBox, runtime, shared-build or J36 change
is included. The native tool is rebuilt locally by `make tools`; that target
does not start Multipass or compile a target image.

## Additional source review

Read-only comparison of the captured stock and installed mainline paths found
matching CPU identities, ACC/SAW bases, secondary-CPU power sequencing and SPM
initial values. ARM32 SCM convention selection and cold/warm boot flags were
reviewed. The timer MMIO resources, 19.2 MHz rate, interrupt cells and SMEM/RPM
memory locations also agree with the compared stock descriptions. Static
differences in other timer properties did not demonstrate a hardware fault.

Potential unbounded firmware/SPM waits are not evidence of an observed hang.
`cpuidle.off=1` does not bypass every early firmware or SPM initialization call.
No further boot change was justified by this review. The actual unmodified OEM
programmer dispatches its ordinary `peek` handler with the field names and
response shape used by the existing reader; static inspection does not prove
that the live device completed that request.

## Current validation

| Check | Actual result |
| --- | --- |
| Standard affected Go suites | 165 top-level tests and 269 subtests passed; no skipped or failed tests. |
| libusb affected Go suites | 166 top-level tests and 269 subtests passed; no skipped or failed tests. |
| Diagnostic race detector | 16 top-level tests and 59 subtests passed. |
| New failure cases | Silence, address echo only, partial data, missing ACK, incomplete XML, bounded binary prefix, cancellation, rejected trailing document and prebuffered input. |
| Darwin cross-compile | amd64 without CGO passed; this is not a native macOS USB test. |
| Native host build | Linux amd64 `make tools` with libusb passed; the public `./flash --help` command passed without opening USB. |
| Independent review | Passed: unchanged device operations and strict success criteria; bounded progress record and preserved error identity. |
| Source stability | All affected source hashes remained unchanged during testing. |
| Protected files | All protected source, capture, prior package/report and immutable archive hashes are unchanged; original BusyBox mode remains 0644. |

Kernel, Python and board-build code are unchanged. Their previous r16 test/build
results are historical below and were not rerun for this host-only change.
No physical device, native Mac USB session, live RAM capture or successful
display/USB boot was tested in this workspace. DDR retention and log freshness
remain uncertain. A failed diagnostic does not prove that Linux never ran.

## Historical r16 validation record

The following section records the previous source/image update. Its build and
flash instructions are historical for this host-only diagnostic attempt; use
[ALCATEL_TRACE.md](ALCATEL_TRACE.md) now.

# Diamond shared pipeline r16 validation

The single cumulative deliverable is `Diamond_Dual_Board_r16.zip`.
[ALCATEL_UPDATE.md](ALCATEL_UPDATE.md) has four numbered stages: extract, try
read-only startup-log capture, build Alcatel, and write the matching pair if
proceeding with a hardware test. J36 is working and needs no rebuild or flash.
No kernel tree, replacement prebuilt kernel, device capture or signing key is
bundled. The configured shared upstream source pipeline is retained.

## Confirmed r15 failure and actual installed image

The user confirmed that **Alcatel OneTouch Pixi 7 4G / 9006W / MSM8916** still
has a black screen and no tablet USB after r15. The supplied `evidence.zip`
was validated independently: member lengths/hashes, both GPT CRCs and their
agreement, and actual boot/aboot partition bounds all match the capture.

| Captured item | Verified result |
| --- | --- |
| Installed boot partition | 33,554,432 bytes; meaningful padded Android image is 5,771,264 bytes |
| Meaningful boot-image SHA-256 | `bb6d8473b1000303d7fa8495bc003e4a44b62e42e9c9eebb12b8f782a0b3a8f6` |
| Android boot checksum | Matches the declared kernel, ramdisk and QCDT components |
| Installed kernel | `6.12.121-diamond-pixi7+`; ARM32; Ubuntu GCC 13.3/binutils 2.42 |
| Installed zImage SHA-256 | `fd44dfa96985ca3e91d9dd9556ed1fa9e21b3a2d391557dc9f93da779f3feaf1` |
| Panel/DT | All four QCDT selector IDs match r15; actual compiled code contains its ASIS acquisition and power/bias sequence |
| BusyBox/runtime | Known BusyBox SHA matches; all 56 ramdisk entries match local r15 except the expected separate-build apps identity |
| ARM32 ABI | Required options and real linked time32 handlers are present |
| Installed apps | Not included in this evidence; no matching-apps or mismatching-apps claim is made |

This rules out a stale r14 panel implementation in the supplied installed
image. It does not establish that the tablet reached Linux, PID 1 or USB setup.
Differences from the local GCC 14.2 kernel match the observed toolchain changes;
the binary alone does not establish an exact Git commit. Earlier build reports
and the reference source identify the compared `9d1a0a88d90ae4f45ec1a123b0a20ffd35ae54e4`
revision. Partition bytes after the header-declared image can retain old data;
their nonzero content is not a corrupt-image diagnosis.

The actual OEM `aboot`, inspected read-only, supports the ARM32 QCDTv3 path and
relocates the DT to `0x81e00000` and initrd to `0x82000000`, with the kernel at
`0x80008000`. The nominal header tag address is not its effective DT address.
The captured image's decompressor workspace ends below those regions. Its
normal libfdt lookup accepts omitted unit addresses, and command-line append
preserves all arguments. No demonstrated handoff/address defect justifies a
bootloader replacement or speculative RAM/SMP/CMA change. Derived observations
are in [boot-audit-evidence.json](device/alcatel-9006w/mainline/boot-audit-evidence.json).

## Demonstrated idle-policy gap and r16 correction

The actual stock kernel receives `lpm_levels.sleep_disabled=1`. Its bound
boolean and branch in `lpm_cpuidle_enter` force index zero, whose captured
idle-state description is WFI. The installed mainline kernel has no handler
for that downstream parameter. Its CPU power-domain phandles still lead to
`qcom,idle-state-spc`; that lookup can supply standalone power-collapse states
to qcom-spm-cpuidle even with the PSCI driver disabled.

The Alcatel stock-command-line adapter now translates the demonstrated
shallow-idle request into exactly one effective **`cpuidle.off=1`**. The installed
mainline implementation recognizes this parameter and uses the architecture's
normal WFI fallback. It does not busy-poll. It also does not skip SPM probing,
the cpuidle probe's earlier SCM warm-boot-address call, hotplug or every suspend
path. Deeper-idle power saving is unavailable while this compatibility policy
is selected.

The adapter follows the actual vendor boolean parser, handles duplicate and
quoted arguments, and preserves the `--` PID1 argument boundary. A complete
explicit `--cmdline` override, including an empty one, is kept verbatim. False
or absent legacy policy does not inject the new override. The change is only
in the Alcatel boot command line; the source kernel, configuration, DT and
BusyBox/runtime are retained. The derivation and source references are in
[idle-policy-evidence.json](device/alcatel-9006w/mainline/idle-policy-evidence.json).

**This corrects a verified policy mismatch. It does not prove that deeper idle
caused the black screen or that r16 boots.** There is still no live startup trace.

## Optional retained printk evidence

The existing evidence helper now accepts `--kernel-log`. The default command
still reads only both GPT copies and the validated named `aboot`/`boot`
partitions. The optional path first hashes the installed zImage. Only the exact
known image above can invoke the compiled diagnostic reader.

The reader uses the unchanged, hash-checked OEM programmer's ordinary `peek`
handler. It first checks 492 bytes of known kernel code and three small metadata
regions. Only if the code hash, static pointers, sizes and ring bounds match
does it read the fixed descriptor/info and text arrays. It then repeats the
control reads and requires equality. The nine files total **541,276 bytes**.
The profile is compiled into the native tool and also used by the offline
decoder; it is not a caller-selected address map. Changed pointers are never
followed, and no RAM scan or fallback address range is attempted.

Actual OEM disassembly confirms the expected address echo, 51-byte hexadecimal
log batches and final ACK. The parser rejects malformed, missing or excess
bytes, unexpected XML, NAK, authorization-related responses, raw mode, and
extra ACKs. Each accepted XML document is at most 4 KiB after framing; the
inherited wire receive buffer has its separate 2 MiB cap. A snapshot has a
180-second deadline, initialization plus snapshot 270 seconds, and the Python
subprocess 300 seconds. The operation requests no storage writes or reset.

The offline decoder checks the fixed fingerprint and metadata again. It renders
only bounded finalized records with matching IDs, sequences and text ownership.
Reserved, committed, reusable, lost or inconsistent records are omitted with
explicit counts; terminal control bytes are escaped. Raw files are preserved.
The decoder and fixed profile derive from this actual uploaded kernel, not a
System.map from the differently compiled local kernel.

A completed collection publishes one `evidence.zip`, with the normal storage
files, manifest, bounded raw snapshot files and `kernel-log-result.json`.
A valid snapshot also produces `kernel-log.txt`; a valid empty ring is explicitly
`no-finalized-records`. Optional transport/decoder failure still permits the
completed storage archive. Unsafe optional paths/files are preserved locally
but excluded. A failure to publish the optional result is recorded in the main
manifest; existing files are never overwritten. Normal protected-input and
archive-hash validation remain mandatory.

**Limits:** EDL entry or power loss may clear DDR. Missing/invalid data does not
prove Linux never executed. Stable controls do not prove all records survived,
and retained data may be from an earlier boot of the same image. This command
has not been exercised on the tablet. Run it before replacing r15 if possible;
a different kernel hash automatically skips RAM reads and still yields storage
evidence for independent profiling.

## Current r16 validation

| Check | Result and scope |
| --- | --- |
| Relevant Python suites | **392 passed, zero skipped/failed:** 326 Alcatel and 66 mainline. |
| Command-line integration | 20 focused tests, including real boot packing and explicit overrides; included above. |
| Offline printk decoder | 22 synthetic tests covering exact file bounds, identity/layout, empty/torn/lost states, ID/sequence/text wraps and safe output; included above. |
| Evidence integration | 18 new tests plus 19 existing storage-helper tests; real GPT/archive validation with simulated transport. Includes optional failure, identity change, input preservation, one ZIP and stale output rejection. |
| Standard Go suites | 162 top-level tests and 262 subtests passed for the affected qdl/flash packages. |
| libusb Go suites | 163 top-level tests and 262 subtests passed for those packages. |
| Diagnostic race run | 13 top-level tests and 52 subtests passed under the race detector. |
| Cross-platform compile | Darwin amd64 without CGO compiled; this is not a native Mac USB test. |
| Normal shared Alcatel build | Passed on Linux with native tools/libusb, source-cache/kernel validation, real runtime build, initramfs, compact apps and paired publication. This was an incremental source build, not a fresh whole-kernel rebuild. |
| Source preservation | J36, shared builders and Alcatel runtime/target tools match delivered r15. The only modified existing Go file adds a private diagnostic dispatch; normal public flash behavior is unchanged. |
| Protected inputs | Original capture, actual BusyBox, uploaded evidence, previous delivered ZIP and prior image/report packages retained their hashes. |

### Measured local r16 package

| Product | Bytes | SHA-256 |
| --- | ---: | --- |
| `boot.img` | 5,783,552 | `3b1cb7af28a233f449048dece79cf13519d67e2c5b947072d8bdfa2a19e80bfa` |
| `mixos-apps.img` | 5,242,880 | `5b92afd8af16a051b458132b3cb7cb56fbada2f7acdf85a6bbe5a70f424f1129` |

The boot report contains exactly one `cpuidle.off=1`; the source-built kernel,
DT and configuration are unchanged from local r15. Local validation uses GCC
14.2; the user's captured kernel used GCC 13.3, so their kernel hashes differ.
The shared source selector remains the moving `linux-6.12.y` branch, with
`make kernel-refresh` as its deliberate refresh command. The recorded validation
revision is not a hard-coded new source pin. Each package has a new apps binding;
install its apps/boot pair together. The 5 MiB apps image describes this local
Alcatel dashboard/helper/BusyBox payload, not full J36 application parity.

### Hardware and remaining limits

No device was attached, flashed or booted in this workspace. No native
Mac/Multipass execution, live RAM diagnostic read, physical display transition,
USB enumeration or EDL reboot roundtrip was tested here. The stock-kernel
BusyBox shell remains the user's known-working baseline; normal r16 builds
continue using upstream source. The existing Ladybird/application-parity,
radio userspace, charging and other hardware limitations remain documented in
the board guides. Successful local tests and readback do not establish a
successful physical boot.

## Historical r15 validation

The following record preceded the user's confirmed failed r15 hardware test.
Its successful build and driver checks did not establish a working tablet.

# Diamond shared pipeline r15 validation

The single cumulative deliverable is `Diamond_Dual_Board_r15.zip`.
[ALCATEL_UPDATE.md](ALCATEL_UPDATE.md) contains four numbered stages for the
current Alcatel-only rebuild and test. The complete shared setup remains in
[BUILD_BOTH.md](BUILD_BOTH.md). No kernel source snapshot, replacement prebuilt
kernel, private capture or signing key is bundled.

## Confirmed r14 result

The user confirmed that the **Alcatel OneTouch Pixi 7 4G / 9006W / MSM8916**
still has a black screen and no tablet USB after testing r14. J36 works and is
not the target of this correction. The actual Mac reports identify:

| Field | User's r14 value |
| --- | --- |
| Kernel version | `6.12.121` |
| Source commit | `9d1a0a88d90ae4f45ec1a123b0a20ffd35ae54e4` |
| Panel profile | `hx8279a`, HX8279A wsvga video mode dsi panel |
| Kernel console selection | `console=tty0` |
| Boot image bytes | 5,771,264 |
| Boot SHA-256 | `c97d1d880caa8b61363bc6a9ad41f3f6303c221bdd457ed0c4804643872d4c36` |

These reports establish the expected r14 source and console policy. They do not
identify whether execution reached the mainline kernel, PID 1 or USB setup.
The earlier stock-kernel BusyBox shell remains the working comparison baseline.

## Verified missing panel lifecycle and r15 correction

Read-only analysis of the actual captured stock kernel recovered its symbol
table and the `dsi_panel_device_register` / `mdss_dsi_panel_power_ctrl` paths.
The GPIO property-to-global assignments and all four captured DT entries agree:

| Function | GPIO | Active level |
| --- | ---: | --- |
| External panel power | 119 | High |
| Positive bias | 113 | High |
| Negative bias | 114 | High |

After enabling its regulators, stock drives 119 high, waits 10 ms, drives 113
then 114 high, waits another 10 ms and proceeds to reset/initialization. The
two delays are established from the actual call constants, loop counts and
captured `CONFIG_HZ=100`. Shutdown asserts reset, then lowers 114, 113 and 119
before releasing regulators. The previous mainline panel port left those three
external control lines unmanaged.

r15 implements this sequence. It acquires reset and power/bias descriptors with
`GPIOD_ASIS`, preserving bootloader levels until preparation. Checked GPIO
direction changes establish the ordered outputs. Partial initialization failure
attempts every reverse cleanup step and preserves the original error. Regulator
references are tracked across cleanup failures. Remove/shutdown retry pending
cleanup even when DRM skipped unprepare after a failed prepare. Unprepare logs
errors and clears the DRM prepared state so the next prepare can retry pending
cleanup before taking another regulator reference.

The compiled DT validator rejects missing GPIOs, wrong controllers, changed pin
numbers or reversed polarity. The report includes the sequence and the hash of
`device/alcatel-9006w/mainline/panel-power-evidence.json`. That small source
evidence file records the derivation; it contains no captured binary.

**This proves a missing driver lifecycle, not the cause of the r14 no-USB
failure.** Stock continuous-splash and LP11 conditions can retain an existing
bootloader configuration. Live panel selection, actual kernel entry and physical
display/USB output remain unobserved. The runtime, shared providers and a public
bootloader reference were audited without finding another demonstrated defect.
No speculative memory, SMP, CMA or firmware-call change was added.

## Current r15 validation

| Check | Result and scope |
| --- | --- |
| Relevant Python suites | **343 passed, zero skips, failures or errors:** Alcatel 277 and mainline 66. The unchanged common and Go suites were not rerun; their r14 results remain below. |
| Actual panel C driver | **11 test methods / 24 isolated scenarios** compile the complete production driver with simulated GPIO/regulator/DSI and DRM-core behavior. Covers acquisition, exact ordering, each prepare/cleanup GPIO failure, DCS and regulator failures, retries and removal/shutdown. Included in the 66 mainline tests. |
| Capture and DT tests | **36 passed**, including the protected actual stock image and newly compiled full board DT. Included in the mainline suite. |
| Evidence helper | **19 tests passed**, with real GPT parsing/CRC validation and simulated transport. Covers identity ambiguity/change, GPT mismatch, partial failures, output preservation and bounded read-only operations. Included in the Alcatel suite. |
| Normal shared Alcatel build | Passed on Linux: native tools, existing BusyBox validation, source kernel/driver/DT compilation, dashboard/helper, initramfs, compact apps and paired publication. The incremental run reused the shared source cache. |
| Compiled DT comparison | All four QCDTv3 selector IDs retained. Each embedded DT differs from local r14 by exactly the three panel power/bias properties; no other node/property changes. |
| Kernel comparison | Configuration is byte-identical to local r14. Among 18 recorded compiled driver objects, only the panel object changed. Boot load fields and command line are unchanged. Embedded kernel/QCDT match their build manifest. |
| Runtime preservation | Known-working BusyBox retained exactly. `/init`, target helper and USB supervisor are byte-identical to r14. Only `etc/mixos-apps.conf` changes inside the ramdisk, binding the newly generated apps release. |
| Portable flash dry runs | Both new-image checks passed: apps with `--yes --dry-run`, Diamond with `--yes --reboot --dry-run`. A freshly built CGO-disabled tool performs no USB access. |
| Source scope | Every existing J36 board/build, shared build, flash/host tool and Alcatel runtime/target-tool file compared with the delivered r14 ZIP is byte-identical. All 165 entries in the pre-task J36 inventory also match. |
| Protected inputs | Original capture, BusyBox and earlier published image/report pairs retained their hashes through the build. |

### Measured local Alcatel package

| Product | Bytes | SHA-256 |
| --- | ---: | --- |
| `boot.img` | 5,783,552 | `d877494416b7ca24dfa10b5e2fbff90eacaee66e471d20bc79a66ec0f1387c08` |
| `mixos-apps.img` | 5,242,880 | `dc0ff9c13beea96e9a9cc808d18b8ef99e5720ffff83fb4a672d5216ceb006e9` |
| Source-built zImage | 3,805,640 | `06670b2f83a40d0a0e12b648df0a65422700d88da1c1242fb8bc4e7d7e0a8682` |

The shared moving source selector resolved to the same `6.12.121` commit shown
above. This is the validation run's identity, not a new hard-coded source pin or
a promise that a later refreshed build produces the same hashes. The 5 MiB apps
size describes this local Alcatel dashboard/helper/BusyBox payload; it is not a
measurement of the user's complete J36 applications. Apps UUID/release binding
changes in this pair, so install newly built boot and apps together.

## Read-only evidence collection if USB remains absent

The new `device/alcatel-9006w/collect-boot-evidence.py` accepts the existing
capture directory and an optional exact device ID. From fresh Qualcomm EDL it
uses the restricted private read adapter and verified bundled OEM programmer.
It pins the selected USB identity and rechecks it before every read.

Its only reads are the bounded primary and backup GPT extents, then the exact
live named `aboot` and `boot` partitions. Both GPTs must pass CRC, pair,
geometry and complete-hash equality with the original validated capture before
either partition read. It uses eMMC USER, LUN 0 and 512-byte sectors; no storage
write, erase, reset or bootloader replacement operation is available.

The current image is named `boot-current.img`, never `stock-boot.img`. Each
collection uses a new directory. A completed `evidence.zip` includes both GPT
copies, `aboot.bin`, `boot-current.img` and `evidence.json`. It verifies archive
member hashes and publishes without replacing an existing file. Partial data
and an incomplete record remain on failure; baseline files are revalidated and
never replaced. The helper has been tested with simulated transport, not a live
tablet. Its output supports investigation; collection alone does not prove the
cause of a boot failure.

### Remaining limits

No physical Alcatel flash, boot, panel transition, USB enumeration or reboot
roundtrip was performed here. A Mac/Multipass execution was not performed in
this workspace. The user must test the new pair on the actual tablet. If it
still produces no tablet USB, the focused guide gives the evidence command for
the actual OEM handoff and installed-image investigation. J36 is unchanged and
does not need a rebuild or write. The existing Ladybird/application-parity and
telephony-userspace limitations are unchanged.

## Historical r14 validation

The following record predates the user's confirmed r14 failure above. Its
successful local build/tests did not establish a successful physical boot.

# Diamond shared pipeline r14 validation

This record describes the source and checks delivered in the one cumulative
`Diamond_Dual_Board_r14.zip`. The numbered build and installation commands are
in `BUILD_BOTH.md` and `FLASHING.md`. No source-kernel snapshot, replacement
prebuilt kernel, local device capture or private signing key is bundled.

## User evidence and the limit of this update

The user confirmed the hardware as **Alcatel OneTouch Pixi 7 4G, model 9006W,
Qualcomm MSM8916**. The earlier captured-stock-kernel BusyBox USB shell worked.
The r13 mainline build still produced backlight with a black screen and no
USB tablet device or serial port. A successful host write/readback and a
successful source build do not establish that the tablet booted.

The user also supplied a J36 `apps-image.json` with `mode: compact` but no size
saving. Its exact measured values were:

| Measurement from the user's J36 image | Bytes |
| --- | ---: |
| Physical apps slot and image size | 1,258,291,200 |
| Regular file contents (unique file bytes) | 734,693,390 |
| Used filesystem blocks | 786,001,920 |
| Free filesystem blocks | 472,289,280 |
| Minimum returned by the old shrink step | 1,258,291,200 |

This confirms an ineffective shrink of that particular filesystem. It does
not establish that the complete J36 payload could fit in the smaller Alcatel
image. Their release names match, but their application contents differ:
J36 includes its browser/media/game runtimes; Alcatel currently contains the
compiled Diamond dashboard, target helper and BusyBox utilities. Full Alcatel
application parity and the Ladybird port remain unfinished. This update does
not delete J36 applications to obtain a smaller image.

## Shared compact-image correction

The old algorithm initialized a filesystem at full partition capacity before
shrinking it. This left partition-sized metadata and a journal, and for the
user's J36 tree the minimum remained the entire slot. Both internal apps mounts
are read-only, and updates replace the image as a unit.

The common builder now creates a content-sized filesystem with a proportional
inode budget, no journal in compact mode, and zero default extra growth
headroom. It checks the populated filesystem, shrinks it, rounds its final
length to a whole MiB, and checks again. File data, permissions, hardlinks,
symlinks and copied metadata are retained. Legacy full-size CTW01 migration
images keep their existing construction path and journal. Physical partition
offsets and capacities are unchanged. Signed compact packages still use CTW02.

The complete new J36 apps image has not been built here: the user's application
sysroot and matching private signing key are local to their build environment.
The actual old J36 report is recorded above. Synthetic ext4 fixtures test the
new sizing and preservation behavior; they are not a browser-size comparison
or a measurement of the complete new J36 bundle.

## Alcatel early-console correction

The exact working stock kernel had `CONFIG_SERIAL_MSM` and
`CONFIG_SERIAL_MSM_HSL` disabled; `CONFIG_SERIAL_MSM_HS` and
`CONFIG_SERIAL_MSM_SMD` were enabled. Its UART2 device-tree node was `status =
"ok"`. The audit does **not** treat the stock UART2 node as disabled.

The mainline port enabled the MSM physical UART console, set `serial0` stdout,
enabled UART2 at 0x078b0000, and converted the stock `ttyHSL0` command-line
selection to active `ttyMSM0`. In the exact upstream source used for the build,
`__msm_console_write` waits without a timeout for TX-ready while holding a UART
spinlock with IRQs disabled. Console clock initialization also ignores its
clock/OPP setup return values. This is a possible pre-USB/pre-init blocking path
that the working stock-kernel baseline did not activate. It is not proof that
this path caused the user's observed failure; an unconnected UART cable alone
does not establish a faulty transmit path.

r14 disables the physical MSM console and UART2 in the board defaults, removes
the serial stdout aliases, and filters physical HSL/MSM console and early-console
arguments from the normal captured command line. It adds `console=tty0` when
needed. An explicit manual command line remains an explicit override. PRINTK,
VT/framebuffer console, USB ACM and the USB controller remain compiled in.
Normal builds continue through the shared moving `linux-6.12.y` source pipeline.
No speculative panel GPIO, RAM placement, SMP/PSCI or CPU-idle change is included.
The previous ARM32 ABI, A53 PLL and verified USB PHY corrections remain.

## Explicit normal reboot after verification

Both unified flash profiles accept `--reboot`; the default remains manual
power-on. Use the option only on the final image write. Preparation and any
confirmation happen before indefinite cancellable connection waiting.

Qualcomm requests the existing Firehose reset only after layout validation,
image write, full readback hash verification and a final cancellation check.
For J36, the existing payload's final write-transaction reboot flag is used.
All earlier ranges are verified, and the final data is read back and compared
before FINISH triggers normal boot. A final already-matching range is written
and verified once when this flag is requested because the unchanged payload
does not support a zero-length final write. No payload command or security
bypass was added. The historical standalone J36 reboot command returns to BROM
and is not used for this normal-boot operation.

Errors or cancellation before the final reboot request do not request a reboot.
A missing reboot acknowledgment is reported as an unconfirmed reboot after an
already verified image; the operation is not replayed. A protocol acknowledgment
does not establish operating-system startup. `--yes` skips only the typing
prompt, and `--dry-run --reboot` performs no device access.

## Current r14 results

| Check | Result and scope |
| --- | --- |
| Python integration suites | **426 passed, zero skipped or failed:** common 117, Alcatel 258, mainline 51. Uses real e2fsprogs, Ed25519 producer/reader fixtures, compiled DT/source checks, actual ARM BusyBox and QEMU where applicable. |
| Go standard suite | **157 top-level tests and 225 subtests passed.** Six packages have no tests; no individual test was skipped. |
| Go libusb suite | **158 top-level tests and 225 subtests passed.** |
| Targeted Go race suite | **37 top-level tests and 80 subtests passed.** |
| Native Linux tool and Darwin cross-build | Native libusb `flash` built through the normal shared build; Darwin amd64 CGO-disabled cross-build passed. Native macOS USB runtime was not executed. |
| Existing J36 payload protocol | Actual unchanged START/DATA/READ/FINISH C handlers compiled and executed in a stub-I/O fixture; active-transaction READ preserves transaction state, normal boot follows the final FINISH. Source and payload binary match r13. |
| Normal shared Alcatel build | Passed: native tools, validation of existing BusyBox, incremental source kernel/drivers/DT, compiled dashboard/helper, initramfs, compact apps and paired publication. Prior captures, BusyBox and published packages remained unchanged. |
| Boot products | Actual embedded IKCONFIG equals exported configuration. All four QCDT selectors retain stock identities/load fields, omit physical UART stdout and disable UART2. Kernel console is `tty0`; PRINTK/VT/ACM/UDC remain. Prior PHY, PLL and ARM32 ABI checks pass. |
| Apps content | All eleven files and every manifest-covered payload verified; boot/app BusyBox equals the protected working baseline. No journal; read-only filesystem check passed. |
| Real Alcatel compaction comparison | Repacked the unchanged r13 tree from **140 MiB to 5 MiB**; every extracted path, mode and file hash preserved. Actual ARM BusyBox identifies it as ext4 under QEMU. |
| Large and metadata-heavy ext4 fixtures | 256 MiB non-sparse payload with 2,270 files, 905 directories and 53 symlinks fits below 300 MiB. Additional 4,000-link and 4,000-xattr cases pass. Genuine capacity failures preserve prior outputs; legacy 1,200 MiB construction remains. These are synthetic fixtures, not a full J36 measurement. |
| Portable flash dry runs | **Eight passed** from outside the checkout: both Alcatel actions, with/without `--yes`, with/without `--reboot`. No device was opened, waited for, or written. |
| Independent package review | Exact six release files, complete checksums, report/release binding, filesystem UUID/release/manifest binding and before/after SHA-256 equality passed. |

### Measured final Alcatel package

| Product | Bytes | SHA-256 |
| --- | ---: | --- |
| `boot.img` | 5,781,504 | `79e1d7b32db80eefa36adb4c68b3ae2d219e6e8e6581dd964c33886e91d1a11f` |
| `mixos-apps.img` | 5,242,880 | `db5974c89aab0c2392588024779da5db4715670d60a8808c7ac4c85aa8afe5df` |
| Source-built kernel zImage | 3,804,728 | `858fe46056bd910c782556c073087aa4d9920e0ce0b400e342752a0dab68af38` |

These are validation-build identities, not promised hashes for a later build.
The kernel source cache resolved to commit
`9d1a0a88d90ae4f45ec1a123b0a20ffd35ae54e4`, version `6.12.121`, through the
shared moving-branch selector. It is not a new hard-coded source pin.

The final apps image has 128 inodes and no journal. Its shrink minimum is
4,509,696 bytes; whole-MiB alignment adds 733,184 bytes. No extra headroom was
requested. There are 4,621,300 logical source-file bytes and 4,485,120 used
filesystem bytes; sparse/zero extents account for file lengths and occupied
blocks being different measures. The captured physical system partition remains
2,147,483,648 bytes. Boot embeds the newly generated UUID/release/manifest binding,
so install the newly built boot/apps pair together.

Both boot and apps contain the same 1,152,216-byte ARM BusyBox as the known
working baseline, SHA-256
`cd04052b8b6885f75f50b2a280bfcbf849d8710c8e61d369c533acf307eda064`.

### Remaining physical and feature limits

No physical device was flashed or booted here. Actual Alcatel bootloader
acceptance, panel output, USB enumeration and software EDL remain hardware-test
questions. Removing the UART dependency is not a claim that the r13 black-screen
cause is proven or fixed on the tablet. Native macOS USB and requested reboot
behavior likewise need device testing. The complete J36 signed application
release was not rebuilt here; its exact new apps size must be read from the
user's build report. Ladybird replacement, full Alcatel browser/media/game
parity and telephony userspace are not completed by this update.


## Historical r13 validation

The following record is preserved for comparison. Its physical-boot status was
superseded by the user's failed r13 test above. Its no-reboot policy describes
the r13 interface; r14 retains that default and adds the explicit option.

# Diamond shared pipeline r13 validation

Prepared on 8 December 2026. The single cumulative source deliverable is
`Diamond_Dual_Board_r13.zip`. It includes both board targets and all earlier
source changes, the unmodified OEM programmer, and the numbered
[build](BUILD_BOTH.md) and [flash](FLASHING.md) guides. Upstream kernel trees,
new compiled images, private captures and signing keys are not bundled.

## J36 connection timing and the new `--yes` option

The user's J36 appeared briefly as `usb:020:014` or `usb:020:015`, then had
already left download mode by the time the `FLASH` prompt was answered. The
old command also failed immediately when no device was present. Inspection
found another delay: its backend hashed the complete apps image after device
selection. The reported image was 1,258,291,200 bytes.

The normal board commands now finish local package validation, any manual
confirmation, immutable image copying, loader preparation and backend image
hashing before polling for the download connection. `--yes` skips the prompt
and retains the remaining checks. The output identifies board, source image,
destination and hash. The user should wait for **`Waiting for ...`**, then
connect the J36 in download mode.

The discovery loop has no deadline and polls every 100 ms. Automatic selection
can follow address changes when the device disappears before a session starts.
An explicit selector remains pinned. Ambiguous devices, changed identity and
permission failures still stop with an error. `flash list` returns immediately;
`--dry-run` does not enumerate or open USB.

The retry marker is limited to pre-session disappearance. Once loader startup
or a storage transaction begins, a failure is reported instead of automatically
replaying a possibly partial write. J36 verifies its live MBR/EBR apps mapping
before apps writes. Alcatel checks both GPT copies against the release capture.
Existing board bounds, package checks and readback verification remain active.
No automatic reset or reboot is requested on success, cancellation or failure.

Ctrl+C cancels the host wait and active protocol I/O. Real Linux PTY tests
exposed an existing serial problem: `os.File.Read` could wait in Go's runtime
poller despite a nonblocking file descriptor. The transport now uses `RawConn`
callbacks for single nonblocking syscalls, allowing its timeout/context loop
to run. Cancellation also propagates through frame, HELLO, ACK and readback
loops. The board path uses normal error unwinding to close its transport and
remove its private snapshot.

## Alcatel: confirmed r12 failure and additional source defects

The user confirmed that r12 still produced a black screen and no tablet USB
after manual power-on. Their local reports identify revision r12, kernel
`6.12.121` at `9d1a0a88d90ae4f45ec1a123b0a20ffd35ae54e4`, and all three required
ARM32 ABI options with real legacy time/futex handlers. This is evidence that
the r12 correction was present, not evidence of a stale build. No target boot
log is available, so the exact point of failure remains unknown.

### USB PHY encoding and iteration

Two definite defects were found in the actual r12 source/products:

1. The comma-separated DT expression applied `/bits/ 8` only to its first
   pair. The compiled property contained 26 bytes instead of eight.
2. The upstream PHY loop used a zero address as its terminator, but the first
   captured tuning pair legitimately has offset zero. It skipped all four
   tuning writes.

The board now emits one eight-byte array, `0044016202240313`. The source patch
iterates a recorded pair count, accepts valid offset/value zero, rejects odd
byte counts, and preserves the existing write/reset order. The resulting
captured register/value pairs are:

| ULPI register | Value |
| --- | --- |
| `0x80` | `0x44` |
| `0x81` | `0x62` |
| `0x82` | `0x24` |
| `0x83` | `0x13` |

The builder checks the actual compiled DT bytes before publishing. Its managed
source receipt records the patch hash and resulting upstream source hash.
Regression tests compile the production DTS expression and actual patched PHY
functions with stubbed hardware I/O, including empty/missing/odd data, zero
offsets/values, access errors and reset ordering. Independent comparison of all
four final QCDT entries found that this property is the only semantic DT change
from r12.

### Missing clock provider and target USB wait

The enabled APCS node declares the A53 PLL as a clock supplier, but r12 omitted
`CONFIG_QCOM_A53PLL`. APCS supplies the RPM mailbox and its CPU clock child.
The missing provider can initially defer supplier-linked probes; the CPU clock
child also directly needs it. The kernel's ten-second deferred-probe fallback
may relax some inferred links, so this is not proof of a permanent RPM block
on the user's tablet.

r13 builds the PLL driver into the kernel and independently requires it during
product import, even when an old receipt omits it. Its object and final-link
init symbol were checked. The target runtime's background USB-controller wait
also changes from ten to sixty seconds, with elapsed-time logging and tests
for a controller appearing after twelve seconds. This bounded target startup
wait is separate from the host flash tool's indefinite wait.

The r12 Thumb/KUSER/time32 corrections remain enabled. The audit found no
demonstrated reason to alter load addresses, ARM32 SMP startup, PSCI or panel
GPIO sequencing. Boot fields/selectors still match stock, and actual kernel
and decompression bounds fit below the ramdisk. Panel rail handoff and the
live panel variant remain unverified. These source fixes do not establish a
successful physical boot.

## Current r13 results

| Check | Observed result |
| --- | --- |
| Python suites | **411 passed**, zero skips/errors/failures: common 113, Alcatel 254, mainline 44. Actual ARM BusyBox/QEMU, e2fsprogs, captured stock boot, compiled DT, dtc and C compiler were used. Every test-output block was inspected. |
| Full Go suite | **152 top-level tests + 196 subtests** passed without libusb; **153 + 196** passed with libusb. No test failures or skips; six packages have no test files. |
| Go package counts | `cmd/mvii-flash`: 111 top-level tests; `internal/qdl`: 33 without libusb / 34 with it; `internal/qdlcli`: 8. |
| Focused race gate | **32 top-level tests + 51 subtests** passed with `-race`, including polling, confirmation, partial-write no-replay/no-reset and real Linux PTY cases. |
| Host compilation | Native Linux libusb flash built through the normal shared pipeline. Darwin amd64 CGO-disabled cross-build passed. A compile-only Linux overlay checked the edited Darwin libusb Go/Cgo source against Linux headers; neither check is native macOS USB validation. |
| Normal Alcatel build | Passed: automatic native tools, BusyBox validation, source kernel, dashboard/helper, actual apps filesystem, boot/initramfs and paired publication. Kernel stage took 12.697 seconds; final incremental shared build took 12.287 seconds. |
| Kernel | **179** requested config settings and **18** representative compiled/linked driver objects verified, including PHY and A53 PLL. Real time32 handlers remain distinct from `sys_ni_syscall`. |
| Boot handoff | Stock page size, load addresses, architecture and selectors retained. Effective CPU method remains `qcom,msm8916-smp`; PSCI remains disabled. Kernel end `0x80820be0` remains below ramdisk `0x81000000`. |
| Apps binding | Actual ext4 UUID, release marker and all ten payload hashes match the boot-pinned configuration. Embedded and apps dashboards match. |
| Actual flash dry runs | All four passed from `/tmp`: Alcatel diamond/apps, each with and without `--yes`. Correct destinations, automatic reboot disabled and no device access. |
| Release inventory | Exactly six files: boot.img, mixos-apps.img, firmware-version.txt, prog_firehose.mbn, release.json and SHA256SUMS. Reports remain separate. Package/report inventories were unchanged by verification. |
| Input preservation | Capture manifest, supplied BusyBox and every protected prior r9/r11/r12 package/report file retained their SHA-256 hashes. |
| Hardware limits | No physical flash, boot, display, USB-console or EDL-restart test here. Native macOS USB timing/Multipass and a new complete J36 signed apps release were not executed. |

The validation used the existing shared Git cache at `linux-6.12.y`, commit
`9d1a0a88d90ae4f45ec1a123b0a20ffd35ae54e4`, version `6.12.121`. It is not a fresh
network claim about the branch head. The normal pipeline still resolves the
selected moving branch; `make kernel-refresh` explicitly advances it. No
replacement prebuilt kernel or kernel checkout is included in the source ZIP.

The recorded test commands, from the checkout root, are:

```sh
python3 -m unittest discover -s tests -v
python3 -m unittest discover -s device/alcatel-9006w/tests -v
python3 -m unittest discover -s device/alcatel-9006w/mainline -v
```

From `tools/`:

```sh
go test -count=1 ./...
go test -count=1 -tags libusb ./...
go test -count=1 -race ./cmd/mvii-flash -run 'TestBoard|TestMTKFeedNoReset'
```

The captured-input tests used `ALCATEL_TEST_STOCK_BOOT`,
`ALCATEL_TEST_MAINLINE_DTB`, `ALCATEL_TEST_KERNEL_SOURCE` and `ALCATEL_TEST_DTC`.
ARM runtime tests used `DIAMOND_TEST_ARM_BUSYBOX` and `QEMU_ARM`. Tests may skip
dependency-specific cases on other hosts; none skipped in this recorded gate.
Device/mount operations in fixtures remain mocked, except the explicit real
Linux PTY transport checks.

## Actual r13 validation products

| Product | Bytes | SHA-256 |
| --- | ---: | --- |
| boot.img | 5,787,648 | `93d1a9e541ba3493cfa0b626f2cd31233c506fc0da1a5042da030f2fbda5e35b` |
| mixos-apps.img | 146,800,640 | `4c98f216128fd977854bc398950b7360515a25314a85b6f218234b5b518f5f8a` |
| source-built zImage | 3,810,680 | `d0d1e485285d166034d8d4029365b53f6836983557aa7a6a49797609b4b61918` |

These measurements describe this validation build, not mandatory hashes for
future builds. Filesystem UUIDs/timestamps can change. Use the two Alcatel
images from the same newly built release. Updating only the host flash tool
does not require rebuilding existing J36 images.

Physical r13 Alcatel boot remains to establish. J36 still uses its existing
browser/runtime. Ladybird ARM32, Alcatel browser/media/game ports, radio
services and complete panel/charging bring-up remain unfinished; this release
does not claim those results.

## Historical records

The records below describe earlier validation builds. The user subsequently
confirmed that r12 still failed to produce display or tablet USB; its valid
ABI corrections are retained, but its build success was not hardware success.

# Historical r12 validation

Prepared on 8 December 2026. The single cumulative source deliverable is
`Diamond_Dual_Board_r12.zip`. It contains both board targets, all prior source
changes, the OEM programmer and the numbered [build](BUILD_BOTH.md) and
[flash](FLASHING.md) guides. New compiled images, upstream kernel trees, private
captures and signing keys are not bundled. Rebuild against the existing capture.

## Why this revision is necessary

The user reported a black screen and no tablet USB after installing the r11
boot/apps pair and manually cycling power. Hardware recovery subsequently
returned the same 9006W to Qualcomm `05c6:9008`, confirmed by `./flash list`.
There was no target boot log, so the absence of USB did not locate the failure.

Two actual r11 binary/configuration mismatches were then established:

1. **The kernel disabled Thumb execution, but the dashboard starts in Thumb-2.**
   The dashboard's ELF entry is `0x1396f1`; its first instructions at `0x1396f0`
   are Thumb-2. With `CONFIG_ARM_THUMB=n`, the matching kernel source clears
   `HWCAP_THUMB` and does not set Thumb state in `start_thread`. That is a direct
   dashboard launch incompatibility, independent of the display wiring.
2. **The kernel omitted legacy ARM time/futex syscalls used by the runtime.**
   `CONFIG_COMPAT_32BIT_TIME=n` left `sys_futex_time32`, `sys_nanosleep_time32`
   and `sys_clock_gettime32` at the same address as `sys_ni_syscall`, `0xc003f560`.
   QEMU syscall traces of the exact BusyBox and Go helper confirmed use of these
   interfaces. `CONFIG_FUTEX=y` alone does not provide ARM's legacy syscall 240.
   BusyBox's failed `sleep` calls can collapse the USB controller's polling
   delay; this is a plausible route to absent USB, not a confirmed device trace.

The old configuration SHA-256 was
`59e21fb0115303c4cbc37ca49efe564a7f88cbf16af71fca48930b982554e7ce`.
The source evidence is in the resolved kernel's `arch/arm/kernel/setup.c`,
`arch/arm/include/asm/processor.h`, `arch/arm/tools/syscall.tbl`, and the time/futex
implementations; the compiled evidence is the actual dashboard and `System.map`.

The explicit `allnoconfig` profile now enables:

```text
CONFIG_ARM_THUMB=y
CONFIG_KUSER_HELPERS=y
CONFIG_COMPAT_32BIT_TIME=y
```

`KUSER_HELPERS` restores the standard ARM helper ABI. No particular executed
kuser call was established as a cause of this failure. BusyBox's observed
startup path was ARM, so this record does not claim that PID 1 is Thumb.

## Enforcement and actual compiled result

The source builder validates the options before compilation, then rejects
missing legacy syscall symbols or aliases of the unsupported-syscall handler.
The product importer and boot packager independently require the runtime
configuration even if an old receipt omits the options from its requirement
list. New regression tests cover those omissions and handler aliasing.

| Actual r12 symbol | Linked address | Result |
| --- | --- | --- |
| `sys_ni_syscall` | `0xc003fae8` | Unsupported-syscall reference |
| `sys_futex_time32` | `0xc00a0814` | Real implementation |
| `sys_nanosleep_time32` | `0xc008ff30` | Real implementation |
| `sys_clock_gettime32` | `0xc0099ce4` | Real implementation |

The published config SHA-256 is
`30a63607476628f02a35436a4fc8c6d529bdf51d104d99bdcdf2f440d8e74145`.
The ABI change was compiled through the normal shared runner in
112.91 seconds, followed by a 9.947-second
incremental publication with the final r12 metadata. The source/cache remained
`linux-6.12.y`, commit `9d1a0a88d90ae4f45ec1a123b0a20ffd35ae54e4`, version `6.12.121`.
This validates the recorded cached revision; it is not a fresh network check
for the branch head. Normal user builds still resolve the shared moving branch,
and `make kernel-refresh` explicitly advances it. No replacement kernel is
embedded in the source archive.

## Current r12 results

| Check | Observed result |
| --- | --- |
| Shared Python integration | **113 tests passed**, zero skips, failures or errors. Real e2fsprogs, OpenSSL and libsodium were available. |
| Alcatel Python regression | **249 tests passed**, zero skips, failures or errors, including actual ARM BusyBox under QEMU and real ext4 image cases. Block/mount behavior in runtime fixtures remains mocked. |
| Mainline capture/ABI suite | **32 tests passed**, zero skips, failures or errors, using the actual captured stock boot and the new compiled DTB. |
| Total Python regression | **394 tests passed**. Each complete test-output block was inspected. |
| Normal Alcatel pipeline | Passed: native host tools, validated BusyBox, source kernel, dashboard/helper, real apps image, initramfs/boot and paired clean publication. |
| Compiled kernel | All **178** requested configuration settings and **17** representative compiled/linked driver objects verified, plus the runtime ABI handlers above. |
| Boot handoff | Page size, architecture, load addresses and QCDT selectors match stock. QCDT is byte-identical to r11. Effective CPU startup remains `qcom,msm8916-smp`, with PSCI disabled. |
| Kernel/ramdisk bounds | Uncompressed kernel ends at `0x80820be0`; ramdisk begins at `0x81000000`, leaving 8,254,496 bytes between them. |
| Boot/apps binding | Actual ramdisk configuration matches reports; actual ext4 UUID, release marker and all ten manifest payload hashes verified by read-only inspection. Embedded and apps dashboards match. |
| Real package dry runs | Both minimal Alcatel actions passed from `/tmp` using the published package. No device was opened and automatic reboot was disabled. |
| Published package | Exactly six files: boot.img, mixos-apps.img, firmware-version.txt, prog_firehose.mbn, release.json and SHA256SUMS. Reports remain separate. |
| Preservation | The capture manifest, supplied BusyBox, and every prior r9/r11 published package/report file retained their SHA-256 hashes. |
| Panel report | Fixed a local-name reuse that mislabeled the captured panel as `splash`; the previous generated command header was already correct. |
| Unchanged protocol scope | Go protocol/frontend sources were not changed and their r11 suites were not repeated. The native libusb tool was rebuilt by the actual normal pipeline and exercised by both package dry runs. |
| Physical/Mac limits | No physical flash, boot, display, USB-console or EDL-restart test was performed here. Mac Multipass startup/native libusb build and a new complete J36 signed apps release were not executed for r12. |

The recorded Python commands are:

```sh
python3 -m unittest discover -s tests -v
python3 -m unittest discover -s device/alcatel-9006w/tests -v
```

From `device/alcatel-9006w/mainline/`:

```sh
python3 -m unittest -v test_captured
```

The captured-input tests used `ALCATEL_TEST_STOCK_BOOT` and
`ALCATEL_TEST_MAINLINE_DTB`. Runtime tests used `DIAMOND_TEST_ARM_BUSYBOX` and
`QEMU_ARM`. Dependency-specific cases may skip on a host without those inputs;
none skipped in this recorded gate.

## Actual r12 validation products

| Product | Bytes | SHA-256 |
| --- | ---: | --- |
| boot.img | 5,787,648 | `09c9f0279e79ed98ddcd97f0acb03bf94d3505c47a9d2083f91e3c08620086c8` |
| mixos-apps.img | 146,800,640 | `2c6b8851d030f8b1648f285dc8a772caad886e08e0b9a4d73b8b3980905a28ae` |
| source-built zImage | 3,810,560 | `5a1b9df6ac72de59cbf1f353f51af3e0159d5a83813f5ff15423cbbb4a09656b` |

These measurements describe this validation build, not required hashes for a
future build. Filesystem UUIDs and timestamps can change. Install the two images
from the same newly generated release; the boot pins its apps identity.

## What remains to establish on the tablet

The verified ABI blockers are corrected. **A successful physical boot has not
yet been established for r12.** The panel's live variant and power/bias GPIO
sequencing remain unverified; the current port relies on bootloader rail
handoff. The audit found no reason to change CPU startup, load addresses, panel
variant or GPIO sequence speculatively. No such changes were made.

J36 still uses its existing board profile and browser/runtime. Ladybird ARM32,
Alcatel browser/media/game ports and functional telephony remain unfinished.
Those are not claims made by this ABI correction. The numbered guides retain
the shared pipeline, compact flash interface, automatic tool/BusyBox preparation
and Multipass startup behavior.

## Historical records

The records below describe earlier builds. In particular, the successful r11
compile/package checks preceded the user's failed hardware boot and did not
catch the ABI mismatches corrected above.

# Historical r11 validation

Prepared on 8 December 2026. The deliverable is one cumulative
`Diamond_Dual_Board_r11.zip`, containing the complete source checkout and
[BUILD_BOTH.md](BUILD_BOTH.md) / [FLASHING.md](FLASHING.md). Earlier ZIPs are not
required. The archive retains the OEM programmer and board sources, but excludes
new build images, upstream kernel checkouts, private captures and signing keys.

## Current r11 results

| Check | Observed result |
| --- | --- |
| Common Python integration | **113 tests passed, zero skips** with real e2fsprogs, OpenSSL and libsodium. Includes the J36 staging-symlink regression, native tools, BusyBox workflow routing, architecture guards, Multipass fixtures and paired release publication/rollback. |
| Alcatel Python regression | **247 tests passed, zero skips**, including actual ext4 construction, boot/apps binding, captured partition limits, runtime verification, missing/mismatched apps fallback and original capture protection. |
| Go protocol and frontend | **141 top-level tests passed** without libusb and **142 passed** with libusb. Covers both board/actions, malformed/mismatched packages, confirmation, immutable confirmed inputs, live GPT checks, readback and no-reset transport behavior. |
| Native flash tool | Actual Linux libusb-enabled `flash` build passed. Public help exposes board/action, list, device/package selection and USB-free dry run. Normal builds do not require a separate qdl executable. |
| Actual normal Alcatel pipeline | **Passed** through the shared runner, including automatic native host tool build, read-only validation of existing BusyBox, incremental source kernel build, dashboard/helper stages, both images and clean paired publication. |
| Source kernel | Reused the existing Git source/cache at `linux-6.12.y`, commit `9d1a0a88d90ae4f45ec1a123b0a20ffd35ae54e4`, version `6.12.121`. The normal Make pipeline refreshed configuration, rebuilt configuration/version objects and relinked zImage; it did not copy the previous packaged kernel. All 175 requested config settings and 17 representative compiled driver objects were verified. |
| Dashboard/helper | Cargo reused the unchanged compiled ARM32 dashboard after checking its source. The Go helper build was invoked. New apps content and boot initramfs were assembled from the actual outputs. |
| Real Alcatel apps | Built a real 140 MiB ext4 image within the captured 2 GiB system partition. Contains the Alcatel dashboard, target helper, BusyBox and small utilities. The matching boot pins geometry, UUID, release and file manifest. |
| ARM runtime check | Actual ARM BusyBox ash and verification applets passed under QEMU. A separately built real apps image was extracted using read-only debugfs and accepted by the same verifier. Device/block/mount operations were mocked; this is not a physical filesystem-mount test. |
| Portable real-package dry runs | Both `flash alcatel-pixi7 diamond --package ... --dry-run` and `apps` passed from `/tmp` using the actual published package, without the reports directory or any device access. |
| Published directory | Exactly six Alcatel files: boot.img, mixos-apps.img, firmware-version.txt, prog_firehose.mbn, release.json and SHA256SUMS. Detailed config, XML, executable and build evidence was published separately. |
| Preservation | Capture manifest, selected BusyBox and every prior r9 published package file retained its original SHA-256. Paired publication tests exercise rollback and preserve the prior release on failure. |
| Physical and Mac limits | No USB/device flashing, physical boot, display/touch/charging/EDL test, actual Mac libusb build or Mac Multipass startup was performed here. A complete new J36 signed apps release was not rebuilt; it still needs the user's prepared ARMhf sysroot and matching private key. |

The final recorded Python commands are:

```sh
python3 -m unittest discover -s tests -v
python3 -m unittest discover -s device/alcatel-9006w/tests -v
```

The ARM applet fixture used `DIAMOND_TEST_ARM_BUSYBOX` and `QEMU_ARM` pointing
to the actual pinned runtime and QEMU. It copies the test binary before setting
its executable bit, preserving the original input. Dependency-specific tests
may skip on a host missing those dependencies; none skipped in this recorded gate.

## Actual r11 Alcatel validation products

| Product | Bytes | SHA-256 |
| --- | ---: | --- |
| boot.img | 5,783,552 | `1448de71177b2fea0d592cdeebc8720f494d6f481ac5d54b1f409ef187f9e961` |
| mixos-apps.img | 146,800,640 | `b5914d78f013e8161b243d2dae70284556b793c842d9ba551687df02a9c0c3c1` |
| source-built zImage | 3,805,816 | `d2343d35e649b8de6c0b06ebea73785a87c3e85ed0f3938fba40498d5710d7d0` |

These are validation products, not hard-coded future image identities. A new
build may change timestamps, filesystem UUIDs and hashes. Use its own complete
package and manifest. Both full board targets continue to use the moving J36
kernel pipeline; the source archive contains no replacement kernel snapshot.

## Attached build logs and fixes

The older J36 log reached successful kernel, boot and apps image creation before
failing when a packaging check traversed `artifacts/sd-root/.../mixshutdown`.
That path is a legitimate staged runtime symlink. The collector now checks only
the complete declared release artifact inventory; exported/published packages
still reject links and special files. Tests cover stale, missing, duplicate and
injected inventory entries as well as symlink/FIFO replacements.

The old Make jobserver descriptor warning is addressed by removing inherited
dead jobserver variables before subprocess builds and passing explicit selected
jobs. Apple Make 3.81 may omit the original numeric job count; `DIAMOND_JOBS=16`
or the runner's `--jobs 16` selects it deterministically. The automatic Multipass
startup behavior introduced in r10 remains in the normal pipeline.

The newer attached Alcatel log was a successful source-kernel/dashboard build,
not another failure. r11 adds the actual apps filesystem and clean portable
package/report separation to that pipeline.

## Scope retained from earlier work

The J36 ARMv7 profile and current Alcatel ARM32 port reject unsupported 64-bit
full builds early. Firefox remains the J36 browser; Ladybird replacement is
unfinished, as recorded in the compatibility audit. Alcatel's new apps image
does not contain those J36 browser/media/game ports or radio services. A compiled
modem transport driver does not establish functional telephony.

The records below are historical. Their old filenames, paths and flash commands
describe those releases, not the current compact `flash` interface.

# Historical r10 validation

Prepared on 8 December 2026. The current deliverable is the single cumulative
`Diamond_Dual_Board_r10.zip`. It contains the complete source checkout, both
board adaptations, all earlier Qualcomm fixes, the OEM programmer and numbered
[build instructions](BUILD_BOTH.md). Earlier update archives are not required.
Generated replacement kernels, downloaded upstream kernel/toolchain checkouts,
private captures and signing keys are excluded. Baseline reference assets remain.

## r10 results

This update changes architecture selection and package paths, automatic macOS
Multipass startup, and J36 application-image/update packaging. It preserves the
shared moving `linux-6.12.y` source selector and both r9 kernel/driver profiles.
The actual r9 kernel and full Alcatel builds below remain historical evidence;
r10 does not claim a new kernel build or physical-device test.

| Check | Observed result |
| --- | --- |
| Final common integration suite | **94 tests passed, zero skips**, using real e2fsprogs 1.47.2, OpenSSL and libsodium where required. This includes 33 shared source/build/architecture/worker tests, 22 mocked Multipass lifecycle tests, 16 ext4 image tests, 19 C update-reader tests and four real producer/reader integration tests. |
| Alcatel regression suite | **220 tests passed** after the namespace changes. Synthetic ARM32 and ARM64 manual boot inputs package to their matching default directories; the normal ARM64 board build is refused before capture access. |
| Architecture routing | Make forwards `ARCHITECTURE=32|64` as `--architecture 32|64`. Current full board profiles support 32 only. Both 64-bit requests stop before tool preparation, downloads, VM startup or output creation. Explicit opposite-architecture namespace aliases are refused. |
| Architecture provenance | Package source receipts include integer `architecture` and normalized `kernel_arch`; VM imports reject mismatches. Current outputs are `build/package/arm/j36-ultra/` and `build/package/arm/alcatel-pixi7/`. Native tools remain in `build/package/tools/`. |
| Existing build state | Established ARM32 J36 work directories and its ARMhf app/sysroot inputs remain in use. Source refresh remains architecture independent. |
| Multipass lifecycle | Tests cover local service start with native sudo, parallel Make's controlling terminal, noninteractive failure, running/stopped/suspended/transient VM states, valid absence before launch, authentication errors, malformed listings, configured endpoints and bounded readiness waits. No password is read or stored by Python. |
| Real ext4 construction | Compact and legacy images were created with e2fsprogs, checked before/after resizing, and inspected with debugfs. Payload hashes, links and modes survive. Capacity failures and changed-source/output-alias cases preserve prior published files. |
| Compact signed updates | Real Ed25519 production/verification tests cover CTW02 compact and full 1,200 MiB CTW01 packages, exact payload offsets/chunk tables, wrong keys, tampering, truncation, geometry bounds, regular-file installation and readback. Original-verifier constraints reject CTW02 and accept the legacy migration package. No block device is written by these tests. |
| ARM compile of changed verifier | Actual production `usb-debug.c`, including the changed `ctw.h`, compiled as an ARMv7 hard-float object with GCC 14.2.0, `-Wall -Wextra -Werror`, and no warnings. This was an object compile, not a linked release or device execution. |
| Ladybird compatibility | Inspected official commit `b4397215b63e87ad45ec455f4c61a5eb779e3328` and verified a focused ARM32 pointer-width probe. The current engine requires 64-bit pointers and address regions unavailable to ARM32. No full browser build or browser-size comparison was performed. Firefox remains on J36; Alcatel has no packaged browser. |
| Independent integration review | No blocker found in native sudo handling, unchanged partition capacity, image-report export, authenticated CTW01/CTW02 geometry or migration instructions. |
| macOS / physical hardware | No actual Mac daemon/VM startup, new full J36 apps release, ARM64 board boot or tablet flash/boot was executed for r10. Those remain local validation steps. |

The 94-test integration command is:

```sh
python3 -m unittest discover -s tests -v
```

The separate Alcatel regression command is:

```sh
python3 -m unittest discover -s device/alcatel-9006w/tests -p 'test_*.py'
```

The Linux validation environment supplies e2fsprogs 1.47.2, a native C compiler,
OpenSSL and libsodium. Tests requiring unavailable external dependencies may
skip in a different local environment; there were no skips in the recorded
94-test final gate. No additional kernel rebuild is implied by these commands.

### Measured image-compaction fixture

A synthetic tree with 4,194,368 logical source bytes produced:

| Mode | Image size | Extracted payload SHA-256 |
| --- | ---: | --- |
| Compact | 95,420,416 bytes (91 MiB) | `2b07811057df887086f06a67edc6ebf911de8b6741156e7a2eb1416a4b8b1b2e` |
| Legacy full slot | 1,258,291,200 bytes (1,200 MiB) | `2b07811057df887086f06a67edc6ebf911de8b6741156e7a2eb1416a4b8b1b2e` |

This checks filesystem mechanics. It is **not** the complete J36 apps tree and
is **not** a Firefox/Ladybird size comparison. Your build's `apps-image.json`
records the achieved size and remaining filesystem space. The physical
partition retains its original 1,200 MiB capacity.

An original/r9 signed-update verifier must first receive one compatible
`J36_APPS_IMAGE_MODE=legacy` build carrying the new boot verifier, then reboot,
before it can install compact CTW02 updates. The existing raw workflow can
instead flash a matching new boot/apps pair. The production public key and the
requirement for the user's matching private signing key are unchanged.

For details, see [APPS_PACKAGING.md](device/j36-ultra/APPS_PACKAGING.md),
[MULTIPASS.md](device/common/MULTIPASS.md), and
[LADYBIRD_COMPATIBILITY.md](device/j36-ultra/LADYBIRD_COMPATIBILITY.md).

## Historical r9 validation

The following records the actual kernel/runtime builds completed for r9.
Its unqualified package paths describe that release. Current paths include
`arm/` as documented above; build products from these historical checks are not
extra downloads required by the single r10 ZIP.

### r9 results

Both normal board targets now use `build-device.sh` and
`device/common/build.py`, the same moving upstream source cache, separate board
worktrees, common host/VM orchestration, and checked package publication.
`make j36-ultra` publishes to `build/package/j36-ultra/`;
`make alcatel-pixi7` publishes to `build/package/alcatel-pixi7/`.
The MediaTek MT6592 and Qualcomm MSM8916 profiles remain board-specific.

| Check | Observed result |
| --- | --- |
| Shared upstream | Both actual builds used `linux-6.12.y`, Linux `6.12.121`, commit `9d1a0a88d90ae4f45ec1a123b0a20ffd35ae54e4` from the official stable Git repository. This is a resolved branch head, not a hard-coded build pin. |
| Actual J36 kernel build | PASS, exit 0 through `build-device.sh j36-ultra --kernel-only --host linux --jobs 8`. Built the ARMv7 kernel, MT6592 DT, all six external board modules, and built-in PMIC/input checks. Published a verified kernel-only package. |
| Actual full Alcatel build | PASS, exit 0 through `build-device.sh alcatel-pixi7 --host linux --jobs 8`. Compiled the upstream ARM32 kernel, new mainline DT/QCDT, static Diamond dashboard, EDL helper, initramfs, boot image and capture-bound boot-only XML, then published the complete package. |
| Alcatel driver evidence | All 175 requested configuration settings resolve. Seventeen representative ARM driver objects and their named entry points are present in final `vmlinux`, including the EDL path. |
| Alcatel DT | Fresh 53,248-byte QCDTv3 differs from the captured vendor DT. Its four board selection tuples exactly match the actual captured table. Captured panel commands, timing and wiring are translated to the current bindings. The old vendor DT and 3.10 configuration are not injected into the mainline kernel. |
| ARM32 memory bounds | The linked kernel's Image+BSS span is 8,481,696 bytes, physical `0x80008000` through `0x8081eba0`, below the captured ramdisk address `0x81000000`. Source build and final packer check this evidence and the complete new ramdisk interval. This does not establish bootloader relocation or decompressor workspace behavior. |
| Common pipeline tests | 26 tests passed, including source-cache ownership, moving revision selection, both board routes, VM argument/transfer plans, job counts and package publication. |
| Mainline-specific tests | 27 tests passed, including all five optional checks using the actual capture and compiled DT. No optional tests were skipped in this final gate. |
| Alcatel regression tests | 216 tests passed, including capture integrity, kernel/boot provenance, memory bounds, USB PTY supervision, configfs ownership, runtime packaging and environment-selected BusyBox preparation. |
| Go regression gate | Four tested packages passed: protocol core, shared CLI, MVII routing and target helper. The standalone `qdl` command also compiled. |
| Diamond UI | 39 tests passed natively and the same 39 passed as actual static ARMv7 code under QEMU. The final release binary was rebuilt by the full pipeline. These tests do not emulate the physical panel or touch controller. |
| Independent binary audit | 218 checks passed using separate boot/newc/ELF/XML parsing and package hashing. Verified exact compiled kernel/DT, configuration, 54 initramfs entries, executables, runtime scripts, source receipts and unchanged original captures. |
| Offline flash plans | Current Go `qdl` and `mvii-flash -backend qdl` dry runs returned identical one-operation boot plans: LUN 0, start 400480, 11,284 sectors of 512 bytes. No USB device was opened or storage modified. |
| Package inventories | Both actually produced packages have complete SHA256SUMS inventories; a second review independently verified them and their common source revision. |
| Full J36 signed release | Not executed here. The existing pipeline, VM work directory, ARMhf application/sysroot inputs and private signing key behavior are preserved. The user must retain those local prerequisites for `make j36-ultra`. |
| Intel macOS VM | Command construction, transfers and publication are covered by tests. A physical Mac/Multipass build was not executed here; actual compilation was on Linux x86_64. |
| Physical tablet | The new r9 mainline boot, visible Diamond UI, touchscreen and software EDL roundtrip have not been tested on the tablet. The earlier user-confirmed r6 stock-kernel USB shell remains the hardware baseline. |

### Exact validation build products

| Product | Size | SHA-256 |
| --- | ---: | --- |
| J36 zImage | 7,954,944 bytes | `6fe0a464f705e8799e0406acb65a4c186eb93285709413e0cac73859ab976f33` |
| Alcatel zImage | 3,805,800 bytes | `d2545a321da5bc591858ab048f1b1508681f4b82451eefedb4469cfd0878cc8e` |
| Alcatel QCDT | 53,248 bytes | `605c764dfdad30315bffda1491dda3816b0aa58c1de5eb011242fdb4afee5a35` |
| Alcatel boot.img | 5,777,408 bytes | `613b8c7b05cfb6256c47f0e1a840cf5509b9232991e06df19abfc2c692b2474d` |
| Diamond dashboard | 1,690,700 bytes | `3d6cb403381591760f596c22d09561c82dd637bc21c32e7339820664ac4a42cc` |
| mixos-target | 1,769,656 bytes | `f33306c4bb7b9ff5bdc467914e1cc0b65d90e480aa6b9883382e42e778a3de10` |

A subsequent branch refresh or compiler/build timestamp can change these
hashes and image sizes. Use each newly generated image's own XML and checksum
inventory. The normal build downloads the selected source and records the
resolved commit plus board changes; it does not use these hashes as a kernel pin.

### Runtime wiring and remaining hardware work

The Alcatel initramfs starts the actual Diamond framebuffer/evdev dashboard
and an independent configfs ACM USB root shell. The dashboard recognizes
Goodix touch and the upstream PMIC key names, uses the mainline PWM backlight,
and exposes an explicit EDL action. `mixos-target edl` requires the registered
mainline readiness ABI before issuing its reboot request. Its kernel handler
uses the evidenced MSM8916 SCM command and warm reset sequence.

The panel's complete power/bias GPIO sequence is not established by the
available capture; this port depends on bootloader-enabled panel rails.
Goodix VDDIO wiring is also unspecified. Charger/BMS drivers compile, but their
board nodes remain disabled pending battery and charging-policy validation.
The modem transport drivers compile; modem firmware and radio userspace are
not included. Calls, SMS, cellular data, Wi-Fi, Bluetooth, camera and board
audio are not represented as operational. The Alcatel runtime provides the
Diamond home UI, settings and console, not the J36 application filesystem.

These boundaries are recorded in the generated reports and in
`device/alcatel-9006w/mainline/README.md` and `TELEPHONY.md`. Compilation does
not flash a device. The numbered guide includes the optional first hardware
test and the capture-derived boot-only installation commands.

## Historical r8 validation

Everything below is retained as a release-time record. Its vendor-kernel
profile, image hashes, separate-archive references and target descriptions
do not describe r9 and are not prerequisites for the single r9 ZIP.

### Diamond 9006W r8 validation

Prepared on 8 December 2026. This section records the completed source-kernel,
Diamond UI and boot-package work. The earlier reports below are historical;
their diagnostic default-target descriptions and image hashes do not describe r8.

## Completed r8 checks

| Check | Observed result |
| --- | --- |
| Real `make alcatel-pixi7 -j16` on Linux x86_64 | PASS, exit 0. Compiled source kernel, DT and modules; built static ARM dashboard and helper; packaged 81 initramfs entries and generated boot-only XML. |
| Source-built kernel | ARM32 Linux `3.10.49-diamond-9006w-r8+`, zImage 8,453,112 bytes. Its hash differs from the captured stock kernel. |
| Driver compilation and linkage | 21 representative board-driver ARM objects checked; each named entry point and address is present in the final vmlinux. |
| Configuration | All 95 requested settings resolve, including all 66 settings from the three original runtime/board/modem fragments. Final embedded IKCONFIG equals the resolved configuration. There are 42 recorded changes from captured stock. |
| Modules | 14 regular module files from this build match the manifest and packaged initramfs byte for byte. No wholesale module autoload is configured. |
| Board tree | Recompiled 168,372-byte DTB payload and 172,032-byte QCDTv3 are byte-for-byte identical to the captured tree. All four selection tuples, panel/touch descriptions and battery property bytes match. |
| Source/bootstrap | Fresh fetch/checkout of the pinned kernel and real validation of the pinned GCC archive/tree; four patches apply to the pristine checkout and accept an idempotent repeat. |
| UI compilation | Static ARM32 musl dashboard built by Rust 1.85.1 with feature `alcatel-9006w`; no dynamic interpreter. Shared Diamond renderer/assets with Alcatel fbdev/evdev startup. |
| UI tests/execution | 36 host tests and 36 actual ARMv7 musl tests under QEMU passed. Five previews were rendered by the final ARM release binary and inspected. |
| Regression gate | `make test-qualcomm` PASS: all four Go packages and 188 Python tests. Includes complete VM export inventory, input protection, source-product binding, module/driver receipts and supervisor startup/rotation tests. |
| Shell syntax | Both build wrappers and init/USB/Diamond supervisors pass their shell syntax checks. |
| Independent binary audit | 170 checks passed using separate boot/GPT/newc/ELF parsers. Original captures remain unchanged; exact packaged executables/scripts/modules/licenses and metadata were verified. |
| Write plan | Go `qdl` and `mvii-flash -backend qdl` dry runs agree on one boot-only program operation. No USB access or flashing performed. |
| Package inventory | Every file in the actual full-build output is covered exactly once by SHA256SUMS; metadata matches the selected capture and source-built Diamond runtime. |
| Physical tablet | r8 hardware boot, panel, touch and software EDL roundtrip remain untested. The user-confirmed r6 stock-kernel USB root shell is the earlier baseline. |
| Intel macOS VM | Transfer/build/export command plan covered by tests; no real Multipass build was executed on a Mac here. Actual compilation was performed on Linux. |

The 36 + 36 UI logic tests ran before three presentation-only text corrections.
The final release executable and all five previews were rebuilt after those
corrections. The receipt states that boundary; no physical framebuffer or touch
controller was emulated by the preview mode.

## Exact delivered image

| Property | Value |
| --- | --- |
| Boot image | 10,631,168 bytes |
| Image SHA-256 | `538eb2a8bbd3db47963252bacb08ad0a8645e27c40aee14e54f8d83761f81b03` |
| Source kernel SHA-256 | `63a335dfb17b616e8ec73057256d1f41e76cdfa749e4b4fc947a41232cd352b6` |
| Compiled QCDT SHA-256 | `d01ab95d753d7893e2ab85b8ab10602e660d73b164364d4b08f1cafb09934a97` |
| Dashboard SHA-256 | `350a2d2ad36df57d3ba09ac26cad70cb6d7c6ebcf43fa55edab5eb1d2dfcedf7` |
| Helper SHA-256 | `a50a5e835dbb670dbb1490a242e38cb36d46d6fbfa8d9b5bfb6397cc8251aca1` |
| Write geometry | eMMC LUN 0; 512-byte sectors; start 400480; 20,764 sectors; last 421243 inclusive |
| Measured boot capacity | 65,536 sectors / 33,554,432 bytes |

The source kernel is related vendor source at
`9f357467cef16b34bae36692f20cc6d51d555a67`, with four recorded patches.
It is not represented as the exact `gae251e7` source of stock. The missing
battery includes are reconstructed from measured data rather than invented.
The kernel build report records source, toolchain, configuration, patch,
compiled object and linked-symbol hashes. The complete corresponding kernel
source snapshot is supplied separately as `Diamond_9006W_Kernel_Source_r8.tar.gz`.

Successive recompiles can produce different hashes: the compiled PFT driver
embeds C `__DATE__` and `__TIME__` strings. The source/settings are recorded,
but byte-identical regeneration is not promised. A locally built image must
use its own adjacent XML and checksum inventory.

## Runtime integration and limits

The ramdisk contains the exact Alcatel `/init`, BusyBox, independent USB
console and Diamond supervisors, `/opt/mixos/bin/dashboard`,
`/sbin/mixos-target`, matching modules and font license notices. No J36 PID1
is packaged. The UI maps the actual fbdev geometry/stride/bitfields, commits
through the driver and reads Goodix evdev ranges. It preserves RAM preferences
across dashboard restarts and exposes an explicit confirmed EDL action.

A successful framebuffer ioctl and `/run/mixos-ui-ready` marker are software
observations; they do not establish a visible physical screen. The tablet
still needs the source-kernel boot, display and touch test described in
[DIAMOND_R8.md](device/alcatel-9006w/DIAMOND_R8.md).

The source Image is 21,227,124 bytes and its text-through-BSS span is 24,598,152.
The stock Image is 17,964,436 bytes. Stock header load addresses are retained;
the known-working stock Image already exceeds the nominal header gap to the
ramdisk. Therefore that header gap alone does not establish LK's relocation
or placement. The report preserves this unresolved hardware boundary rather
than claiming a source build proves bootloader acceptance.

Kernel WLAN/audio/modem interfaces are compiled. Matching firmware, userspace
radio/audio/network services and application runtimes are not supplied by that
fact. Diamond reports missing game/browser/media runtimes. Settings are in RAM,
and internal Android filesystems are not automatically mounted or formatted.
Calls, SMS, cellular data, audio playback and Wi-Fi connections have not been
validated or advertised as working.

The boot bundle includes the machine-readable build, UI, driver, DT, binary
verification and checksum reports. Exact source implementations are under
`device/alcatel-9006w/kernel/`, `diamond-ui/` and `runtime/` in the source ZIP.

## Historical validation through r7

### Validation of the Qualcomm / Alcatel source adaptation

Updated for the 8 December 2026 r7 handoff. This report describes checks actually
run on this source. The archive is a source deliverable; generated test fixtures,
host binaries, downloaded toolchains, build directories and Git internals are
excluded.

## r7 software EDL and the confirmed r6 shell

The newly supplied transcript shows a working `diamond-9006w#` prompt, successful
`uname -a`, and execution of the ARM32 target helper on Linux
3.10.49-gae251e7. This supersedes the r6 pre-handoff absence of shell output
recorded below. The user also read SoC ID `206` at `/sys/devices/soc0/soc_id`
and the exact `/proc/cpuinfo` Hardware name `Qualcomm Technologies, Inc MSM8916`.
The old helper's DT-only identity condition would reject this actual runtime,
because neither live device-tree path is exported.

r7 adds the requested `edl` command, retains `reboot-edl`, and validates the
confirmed legacy identity when DT is unavailable. Readable conflicting DT/SoC
identity is rejected. The target-only action syncs, then makes one
`RESTART2("edl")` request. Host builds have no restart syscall implementation;
tests inject that action. Status directly reads the working `ttyGS0` node,
includes legacy identity, and avoids the write-only ACM transport attribute.

Checks actually performed for this update:

| Check | Result |
| --- | --- |
| Go target helper | PASS: unit tests with race detection; `go vet`; both command spellings, exact legacy identity, conflicting/missing identities, privilege/host/output refusals |
| Static ARM32 helper | PASS: Go 1.25.5 / CGO0 / GOARM7 build; valid ELF, no PT_INTERP or PT_DYNAMIC; no ARM execution in the build environment |
| Runtime/packaging tests | PASS: 15 tests, including real host PTY shell command/response and restart after exit |
| RAM installer tests | PASS: 11 focused cases, including full-size modeled transfer, acknowledgement/echo failures, checksum failure, static-ELF validation, and host watchdog |
| Real PySerial 3.4 / host PTY | PASS: 1769656-byte helper, 3073 frames, complete-byte comparison and executable mode; deliberate bad SHA rejected without executable publication |
| PTY receiver scope | Native bash/coreutils substitute for BusyBox; no USB tablet operation or target executable invocation |
| BusyBox 1.31 compatibility review | Removed unsupported timeout `-k`; verified `read -r -t -n` and `timeout -s`; one-byte serial reads avoid per-ACK timeout delays |
| Actual `make alcatel-pixi7 -j16` | PASS: 8773632-byte r7 image with new helper and banner |
| Independent image checks | PASS: 30 checks; unchanged captured kernel/QCDT/BusyBox; only target helper and console banner differ from r6 ramdisk; original backup hashes preserved |
| QDL and mvii-flash offline plans | PASS: identical single boot write, LUN 0, sector 400480, 17136 sectors, 8773632 bytes; no device access or patches |

The prebuilt helper SHA-256 is
`2391618e50fb74f10fd045ffc54b7ac2e03e84e8cb617b8cbb24632851aa01cf`.
The r7 boot SHA-256 is
`3d57f53f4755b4f8a3365a13a51a74d127638974af15205b00df9976e7530c34`.
Use its newly generated XML: the prebuilt r7 image contains 17136 sectors,
whereas the prebuilt r6 image contained 17128. Locally built images can differ.

The receiver installs only to a fresh directory on the existing `/run` tmpfs,
checks the final byte count and hash, and does not execute the helper or replace
the boot image. This provides a way to try software EDL entry from the already
working r6 shell without first flashing. The new helper's physical EDL roundtrip,
the r7 boot image on hardware, a rendered Diamond UI, and telephony operation
remain unverified. No modem firmware or radio userspace is added by r7.

The older sections are release-time records; their hardware status is
superseded by the observations at the start of this section.

## r6 console compatibility fix and observed USB progress

The user's Mac now enumerates `Diamond 9006W diagnostic`, VID/PID `18d1:0001`,
on `/dev/cu.usbmodem14301`. The port disappears when that tablet is unplugged.
The custom startup has reached USB gadget setup. A bounded host probe reported
DSR and CD asserted, a completed host write of 51 command bytes, and zero bytes
received over its 15-second capture. That host write is not evidence of command
execution on the tablet; no interactive shell response has been observed.

Source review found that r5 requests a target tty baud change before its shell.
The related vendor gserial implementation has no `set_termios` callback and
defaults to B9600, so the tty fallback preserves the old speed and BusyBox's
readback check rejects the requested 115200. r6 removes the speed request,
retains one RDWR tty descriptor across configuration and shell sessions, uses
BusyBox `setsid -c`, and sends a short versioned banner before the prompt.
Only that script changes inside the new ramdisk. The related source is evidence
for the correction, not proof of the exact build provenance of the stock kernel.

Checks actually run for r6:

| Check | Result |
| --- | --- |
| Complete Python board-tool suite | PASS: 121 tests |
| New host serial probe | PASS: 14 focused fake-serial tests, syntax compilation and CLI help; no real USB ports opened in the build environment |
| USB runtime suite | PASS: 8 tests, including a real host PTY command/response, controlling-terminal access and a second working shell after exit |
| PTY test scope | Native host utilities substitute for BusyBox; numeric target baud and `stty -F` are rejected by the shim; returned complete markers cannot be satisfied by input echo |
| Actual `make alcatel-pixi7 -j16` | PASS: 8769536-byte image using the validated captured kernel/QCDT and unchanged static BusyBox/target helper |
| Independent binary comparison and provenance | PASS: 30 checks; only `sbin/mixos-usb-console` changes within the ramdisk; stock kernel/QCDT exact; stock/GPT inputs and r5 image unchanged |
| Both Go QDL entry points, offline dry-run | PASS: identical single boot write, LUN 0, sector 400480, 17128 sectors, 8769536 bytes; no patches or device access |
| Source archive and ZIP validation | Recorded in the archive manifest and packaging receipts after packaging |

The r6 boot image SHA256 is
`a7d74a0a9e8da7439cabfbd709c9f3ebd1c0f8f60c349fd14ef6099fb7cf4631`.
The original stock boot remains
`3ef71674442952d1b7ad1725debec3769406c3edfa9662206b02479d297fce90`.
The new image requires its new 17128-sector XML; the r5 descriptor covered
17124 sectors. The corrected runtime has not yet been tested on the tablet.

The user confirmed that stock Android's `adb reboot edl` was their only working
EDL route. The running diagnostic gadget provides no ADB service, and its
`mixos-target reboot-edl` command needs a working shell. Installing r6 therefore
depends on establishing a recovery/EDL route from the current state. The host
probe does not provide that route or modify the installed image.

Primary source review:

- [Related vendor u_serial.c](https://raw.githubusercontent.com/pixi7-lineage/android_kernel_alcatel_msm8916/9f357467cef16b34bae36692f20cc6d51d555a67/drivers/usb/gadget/u_serial.c): B9600 initialization, no termios callback, and reset-on-last-close behavior.
- [Related vendor tty_ioctl.c](https://raw.githubusercontent.com/pixi7-lineage/android_kernel_alcatel_msm8916/9f357467cef16b34bae36692f20cc6d51d555a67/drivers/tty/tty_ioctl.c): fallback preserving hardware terminal attributes.
- [Official BusyBox 1.31.0 source](https://busybox.net/downloads/busybox-1.31.0.tar.bz2): `coreutils/stty.c` readback validation and `util-linux/setsid.c` support for `-c`.
- [Alcatel 9006W manual](https://nasupport.alcatelmobile.com/hc/en-us/article_attachments/115004553008): restart and recovery-menu entry; it does not document direct EDL entry.

## r5 actual-device input validation and USB diagnostic runtime

The user supplied the binary primary/backup GPT, full stock boot partition, and
their generated diagnostic boot image. Unlike the earlier transcript-only
checks below, these files were parsed and their hashes/CRCs validated. Both GPT
copies agree. The old generated image preserves the stock ARM32 kernel and QCDT
exactly. The supplied boot partition is 32 MiB at sector 400480 (LUN 0, 512-byte
sectors); no donor-tree partition numbers were used.

The actual stock kernel contains a 102217-byte embedded configuration, SHA-256
`dc210488c0ce0ca8d7c3f7187ced73daeba5795baf0fa17b0bed106d756136db`.
It disables devtmpfs, VT, and the HSL serial driver named by the stock cmdline,
and includes Android USB ACM. r5 changes init and gadget setup accordingly,
adds a static target status/explicit EDL helper, and records observed kernel
configuration without claiming source fragments were applied.

Checks run for r5:

| Check | Result |
| --- | --- |
| Complete Python board-tool suite | PASS: 106 tests, including bounded IKCONFIG parsing, mocked USB sysfs setup, runtime packaging, and input/source preservation |
| Static Go target helper | PASS: 9 top-level tests and 18 subcases with race detection; `go vet`; Linux ARMv7/CGO0 cross-build with Go 1.25.5 |
| Actual `make alcatel-pixi7 -j16` using the supplied stock/GPT and verified BusyBox | PASS: 8767488-byte image, below measured 33554432-byte capacity |
| Source configuration observation | PASS: extracted stock IKCONFIG matches the independently inspected configuration exactly; fragments_applied remains empty |
| Both compiled QDL CLI entry points, offline dry-run | PASS: one boot program operation, start 400480, 17124 sectors, 8767488 bytes; no USB access, patches or other operations |
| Build command/source review | PASS: relative Go paths resolved before changing directory; early alias protection covers new staged outputs and runtime source files |
| Original stock/GPT backup preservation | PASS: source captures are read-only build inputs; no replacement or hardware write requested |

The binary candidate is delivered separately from the source archives. The
generic source ZIP does not contain the user's stock boot/GPT captures or built
candidate. The USB console, bootloader acceptance, framebuffer/input operation,
and explicit EDL return are not hardware-tested. The user reported only
`adb reboot edl` as their demonstrated EDL route; both queried Android boot-lock
properties were empty. Neither result establishes acceptance of an unsigned
replacement boot image or recovery after failure before Android starts.

The older sections below describe evidence as it existed at each release;
their former absence of a complete capture is superseded by the r5 binary
validation. No new modem firmware, Android radio stack, or Diamond dashboard
is included in this diagnostic runtime.

## r4 direct-read compatibility update

The user's next r3 run accepted the complete programmer through Sahara with
END_OF_IMAGE status zero and DONE status zero. The running Firehose returned a
configure ACK for target 8916/eMMC, advertising 8192 bytes to the target and 4096
bytes from the target. This is positive user-reported programmer-startup and
configure evidence. The subsequent read delivered binary bytes containing the
GPT signature followed by a finished-sector log. r3 incorrectly parsed them as
the expected opening XML ACK and retained a failed partial backup.

r4 adds explicit `read -read-mode direct` to both Go CLI entry points and
`--read-mode direct` to the capture helper. The generic default remains standard.
Direct mode preserves exactly the requested number of opaque bytes, then
requires a terminal ACK; a missing initial ACK never changes write behavior.
Success progress is emitted only after the terminal ACK in both read modes.

Checks run for r4:

| Check | Result |
| --- | --- |
| Full Go suite, `go test -race -tags libusb -count=1 ./...` | PASS |
| New direct-read protocol tests | PASS: leading zeros/whitespace, XML-like sector contents, fragmented reads, multiple 4096-byte target chunks, raw and terminal XML in one buffer, terminal NAK/missing ACK/truncation, and pending-control rejection before sending a read |
| USB-enabled `make tools-qualcomm` and `go vet -tags libusb ./...` | PASS |
| Independent review against the r3 archive | PASS |
| CLI mode preflight and offline dry-run | PASS: direct mode is read-only, invalid modes are rejected, selected mode is reported, and dry-run creates no backup files |
| Capture/GPT suite | PASS: 22 Python tests, including propagation of direct mode through all five capture reads and invalid-mode rejection before output creation |

These tests use synthetic data and protocol transcripts. No complete physical
GPT/boot backup or r4 hardware read has yet been observed; programmer startup
and configure succeeded in the user's r3 trace. The source archive contains no
fabricated real-device GPT/XML or recovered data from the displayed log.

## r3 Sahara status diagnostic update

The user subsequently ran the r2 binary on macOS: its `Firehose TX` trace was
followed by `Sahara packet 0x4 (length 16)`. That is an END_OF_IMAGE reply,
not its status code. r2 did not print the embedded image ID/status, so that trace
does not prove that a programmer was authenticated, rejected, or running.

r3 decodes those fields during an unexpected Sahara reply, retains statuses
received before HELLO during upload, and names the phase of receive timeouts.
It does not reset the target, switch protocols, or send DONE in response to an
unsolicited packet. The instructions now begin with a fresh EDL session and
`-programmer`; `-firehose` is reserved for an already successful session.

Checks run for r3:

| Check | Result |
| --- | --- |
| Full Go suite, `go test -race -tags libusb -count=1 ./...` | PASS |
| `go vet -tags libusb ./...` | PASS |
| USB-enabled `make tools-qualcomm`, followed by inspection of the rebuilt qdl diagnostic strings | PASS |
| Four added protocol regression groups | PASS: early END_OF_IMAGE/status errors, all receive-timeout phases, complete fragmented END_OF_IMAGE replies before/after configure, and truncated replies that must not become silence/retries |
| Independent source review against the r2 archive and pinned upstream status table | PASS |

The diagnostics preserve numeric unknown statuses and distinguish status zero
from a rejection. The incomplete-packet tests check that no configure is sent
after a Sahara header and that no configure retry follows a partial reply.
This is host-side validation. The r3 executable has not been run on the user's
tablet, and no successful physical storage read is claimed.

## r2 follow-up validation for the build and Firehose fixes

The follow-up source has been rebuilt and checked after the reported macOS
Firehose configure timeout. Results run for the r2 source:

| Check | Result |
| --- | --- |
| Full Go suite, `-race -tags libusb -count=1` | PASS: 111 top-level tests (78 MVII, 26 qdl core, 7 qdl CLI) |
| Board helper suite | PASS: 71 Python tests |
| USB-enabled `make tools-qualcomm` | PASS |
| `go vet -tags libusb ./...` | PASS |
| Headless GUI/Qualcomm routing suite | PASS |
| Actual pinned MSM8916 `defconfig` / merged fragments / `olddefconfig` | PASS: all 66 requested selections resolved; fragment hashes rechecked |
| Signed programmer certificate chain, segment hashes and image signature | PASS; unmodified file at the requested `firehose/` path |
| Actual official BusyBox download and diagnostic initramfs build | PASS; ARM binary was inspected, not executed |
| Capture, boot packaging and XML generation with a synthetic device | PASS; both rebuilt Go CLI entry points accept the generated XML in offline dry-run |
| Default, `j36-ultra`, and `alcatel-pixi7` Make dispatch | PASS; J36 default/explicit paths pass `J36_JOBS=16` for `-j16` |
| Shell syntax, Python compilation and patch whitespace | PASS |

New protocol regressions exercise self-closing XML/attribute escaping, startup
logs that block outgoing configure, a silently discarded initial configure,
delayed and fragmented ACKs without duplicate OUT commands, bounded retries,
duplicate configure responses, returned Sahara packets and signed-validation
startup messages. Storage commands are never automatically retried.

The Python tests cover dynamic-length GPT acquisition (including 66-sector
primary tables), both GPT CRCs and agreement, no-write capture behavior,
stock/image provenance, no-argument builds, architecture changes, fresh module
staging, runtime rebuilding, corrupted inputs, and preservation of backups when
output/report/Kbuild paths overlap inputs.

The synthetic boot/GPT/BusyBox fixtures are excluded from this ZIP. No generated
XML is presented as a physical 9006W's partition layout.

### Physical result reported by the user

On macOS the earlier tools enumerated `05c6:9008`, interface 0, bulk endpoints
`0x81` and `0x01`, with an empty serial. The programmer's whole-file hash matched.
The Sahara upload routine returned without error, but Firehose configure timed
out before any requested storage read. At the r2 handoff the corrected source
had not been retested on that device. The later r2 Sahara reply is recorded in
the r3 section above. Successful programmer execution remains unconfirmed.

No full vendor kernel/modules cross-compilation, Alcatel boot, or working
calls/SMS/mobile-data test is claimed. Source Kconfig resolution validates
selection compatibility, not hardware operation. The remaining sections retain
the original adaptation's baseline checks and limitations.

## Environment

- Linux x86-64 build host.
- Go 1.25.5; module retains its existing Go 1.23 requirement.
- Python 3.12.16.
- GCC/cgo and libusb development headers; installed libusb runtime reported
  version 1.0.28.11946 during the discovery attempt.
- Fyne `ci` headless driver for GUI tests.

## Results

| Check | Result | Meaning |
| --- | --- | --- |
| `go test -race -tags libusb -count=1 -json ./...` | PASS, 106 top-level tests | Existing MVII regressions plus Qualcomm protocol, transport-selection and CLI checks; no race reports |
| MVII package in that run | PASS, 78 tests | Includes existing MediaTek flashing tests and Qualcomm routing/target isolation |
| qdl core package in that run | PASS, 21 tests | Includes transcript subtests, sparse images, malformed input and changed-identity failures |
| qdl shared CLI in that run | PASS, 7 tests | Argument order, conflicting flags, preflight, dry-run and backup destination handling |
| `go test -tags gui,ci,libusb -count=1 ./cmd/mvii-flash -run 'TestGUI\|TestQualcomm'` | PASS, 13 tests | Headless GUI/routing checks, including shared busy state and input snapshots |
| `python3 -m unittest discover -s device/alcatel-9006w/tests -v` | PASS, 24 tests | Boot-image layout, architecture, DT bounds, initramfs, geometry conversion and output/input alias protection |
| `go vet -tags libusb ./...` | PASS | Go static checks |
| `make tools-qualcomm` | PASS | All six Go host commands build with the libusb backend |
| macOS ARM64, `CGO_ENABLED=0 go build ./cmd/...` | PASS | Offline/portable code compiles; no macOS USB runtime validation |
| macOS x86-64, `CGO_ENABLED=0 go build ./cmd/...` | PASS | Offline/portable code compiles; no macOS USB runtime validation |
| Windows x86-64, `CGO_ENABLED=0 go build ./cmd/...` | PASS | Offline/portable code compiles; no Windows USB runtime validation |
| Compiled `mvii-flash` Qualcomm JSON dry-run | PASS | Synthetic 768-byte image plans two 512-byte sectors without opening USB |
| Compiled standalone `qdl` JSON dry-run | PASS | Same plan and byte count using qdl-style positional arguments |
| Compiled repeated-backend routing smoke check | PASS | Final Qualcomm backend value wins before any MTK path is entered |
| Compiled missing-image preflight check | PASS | Fails on the missing image before USB initialization |
| Imported device tree | PASS, 236 files | Every imported byte, size and SHA-256 matches the pinned source clone |
| New shell entry point and diagnostic init syntax | PASS | `bash -n` / `sh -n` |
| `git diff --check` | PASS | Modified tracked source has no patch whitespace errors |

Counts are top-level tests; parameterized subtests are additional checks inside
those tests. The GUI/routing suite overlaps with a routing test in the main Go
suite, so its count should not be added as a unique-test total.

## Cases exercised

The tests exercise Sahara 32/64-bit image requests, programmer-range and
authentication errors, short transfers, coalesced Sahara/Firehose handoff,
Firehose ACK/NAK state, payload renegotiation, final-sector padding, sparse
RAW/FILL/DONT_CARE behavior and CRC checks, XML/binary framing during reads,
bounded responses, cancellation, integer overflow and required XML attributes.

Selection tests reject ambiguous or changed device identities before interface
claiming. GUI tests reject programmer/XML/image changes while confirmation is
open, including same-size changes with the original modification time restored.
The CLI revalidates its plan and programmer digest after confirmation.

Alcatel tests cover stock-header preservation, ARM32/ARM64 matching, appended DTB
and QCDT validation, partition capacities, observed-sector conversion, geometry
identity/overlap errors, static BusyBox checks, cpio encoding, and direct,
symlink or hardlink output aliases to input/backup files. Normal generated-output
rebuilds remain supported through atomic replacement.

## Physical USB limitation observed

The compiled USB-enabled tools were invoked for live listing. The installed
libusb runtime failed to initialize because this execution environment does not
expose a mounted USB sysfs and cannot initialize its udev hotplug monitor:

```text
libusb: sysfs not mounted
libusb: could not initialize udev monitor
libusb: error starting hotplug event monitor
qdl: initialize libusb: LIBUSB_ERROR_OTHER
```

This is recorded as a **blocked live-enumeration check**, not a successful device
detection. No connected Qualcomm target was enumerated, programmed, read back,
reset or booted in this build environment. The subsequent user-reported macOS
enumeration and Firehose timeout are recorded in the follow-up results below. USB descriptor matching and transfer behavior were tested with
host-side fixtures/transcripts. Native macOS/Windows USB execution and the native
GUI display have not been exercised.

## Device build limitation

The supplied Android device repository contains no actual vendor kernel source,
stock boot image or verified 9006W device tree. The follow-up includes a signed
programmer candidate with verified signing evidence; device acceptance through
a successful Firehose configure/read remains unconfirmed.
No real vendor kernel was compiled and no final Alcatel MixOS gaming image was
built. The source includes executable build/packaging tools and a diagnostic
runtime so the exact device components can be supplied without importing J36
register maps, flash offsets or unverified donor calibration.

An ACK from Firehose is a successful programmer response. This implementation
does not claim an independent automatic readback comparison of every programmed
byte. Use the explicit read path when a separate comparison is required.

## Reproduce

```sh
make tools-qualcomm
make test-qualcomm
cd tools
go test -race -tags libusb ./...
go vet -tags libusb ./...
go test -tags gui,ci,libusb ./cmd/mvii-flash -run 'TestGUI|TestQualcomm'
```

`SOURCE_REVISIONS.json` identifies the three pinned repositories.
`device/alcatel-9006w/SOURCE-MANIFEST.json` identifies every imported device-tree
file. `ARCHIVE_MANIFEST.json` records the files packaged in this source archive.
