> Current cumulative update: **r22**. Follow [QUICK_START_R22.md](QUICK_START_R22.md)
> for the current numbered commands, boot-key shortcut and separate splash install.
> The lower-level build options documented below remain available.

# Build both boards from the single r21 source ZIP

## Current update: r21 full Alcatel runtime, touch and power

The cumulative archive is `Diamond_Dual_Board_r21.zip`. Follow
[QUICK_START_R21.md](QUICK_START_R21.md) for the four numbered commands using
your existing capture. No earlier ZIP needs to be applied.

The user confirmed r20 boots Diamond and provides its USB shell. The captured
status reports a working MSM framebuffer and Goodix touchscreen. r21 retains
that boot path and adds the actual ARMhf application runtime: Firefox ESR,
openxcloud, FFplay, native-executable launching, and Phone/Wi-Fi applications
connected to real system services. The dashboard keeps a touchable Back button
in the title bar, supports swipe/tap navigation and only the two landscape
orientations, and provides a power menu and volume controls.

The board build now includes WCNSS/WCN36xx networking, modem/audio transport,
MPU6050 orientation input, read-only PM8916 battery/charger measurements and a
verified PMIC power-off preparation sequence. These additions are compiled and
checked; r21 radio, audio, orientation polarity and physical power-off remain
tablet tests. Voice-call control is implemented, but two-way call audio is not
configured. Battery percentage requires identification of the fitted cell and
is not fabricated. See [VALIDATION.md](VALIDATION.md) and
[ALCATEL_RUNTIME_R21.md](ALCATEL_RUNTIME_R21.md) for exact scope.

Both targets enter `build-device.sh` → `device/common/build.py`, use one
upstream Git cache, and build in separate board worktrees. The default remains
the J36 pipeline's moving `linux-6.12.y` stable branch. `make kernel-refresh`
fetches its current head once; the two subsequent builds use that same cached
revision. The exact commit and version are recorded in each package. This is
the latest revision of the selected 6.12 branch, not a claim that 6.12 is the
newest Linux release series.

| Command | Hardware profile | Published directory |
| --- | --- | --- |
| `make j36-ultra` or plain `make` | MediaTek MT6592, ARMv7, J36 board drivers and Mali/Lima runtime | `build/package/arm/j36-ultra/` |
| `make alcatel-pixi7` | Qualcomm MSM8916, ARM32, Pixi 9006W drivers, touch dashboard and full ARMhf applications | `build/package/arm/alcatel-pixi7/` |
| `make alcatel-diagnostic` | Original 9006W ARM32 kernel/QCDT and current BusyBox recovery reader | `build/package/arm/alcatel-pixi7-diagnostic/` |
| automatic native host tools | One `flash` binary with MediaTek and Qualcomm support | `build/package/tools/` |

The targets share build orchestration and upstream source selection. Each
retains its own device tree, drivers, boot image format and flash protocol.

## Existing setup: routine builds need no Multipass startup commands

After extracting this version and selecting your existing capture/VM, run the
normal targets. The runner starts the installed macOS service and VM as needed;
the service-start operation uses the native sudo password prompt. A running
service/VM is reused. The build runs as your normal user. Both normal board
targets build native host tools automatically; Alcatel also prepares or
validates its static BusyBox before entering the board build. The one-time dependency
steps below do not need repeating for a working r9 environment.

```sh
make j36-ultra -j16
make alcatel-pixi7 -j16
```

On old Apple GNU Make 3.81, `-j16` can reach a child as an unnumbered `-j`.
Use `DIAMOND_JOBS=16 make j36-ultra` or `DIAMOND_JOBS=16 make alcatel-pixi7`
when an exact job count is required. Stale jobserver descriptors are removed
before child Make/Cargo invocations.

Use `make kernel-refresh` when intentionally advancing the shared kernel branch,
not as a required service-start command before each build.

## Architecture selection

The current board profiles default to 32-bit ARM. Standard GNU Make accepts
the selection as a variable, while the shared runner accepts the requested
two-argument option:

```sh
make j36-ultra ARCHITECTURE=32 -j16
make alcatel-pixi7 ARCHITECTURE=32 -j16
./build-device.sh alcatel-pixi7 --architecture 32 --jobs 16
```

The reserved 64-bit forms are:

```sh
make alcatel-pixi7 ARCHITECTURE=64 -j16
./build-device.sh alcatel-pixi7 --architecture 64 --jobs 16
```

GNU Make itself does not accept `make --architecture 64`; use the Make variable
or the runner option above. Output namespaces are `build/package/arm/BOARD/`
and `build/package/arm64/BOARD/`. Native host tools stay in `build/package/tools/`.

The MT6592 J36 is ARMv7 and cannot run an ARM64 kernel. The current Alcatel
MSM8916 port uses the measured ARM32 boot layout and ARM32 kernel/runtime profile;
an ARM64 boot port has not been implemented. Both full board targets therefore
reject `64` before tool preparation, VM startup or output creation. This selector
does not claim a working ARM64 image merely by changing a directory name.

## 1. Extract one complete checkout and select the existing capture

On your Mac, extract into a fresh directory so local edits in the old checkout
remain available:

```sh
mkdir -p "$HOME/Projects/diamond-r21"
unzip -q "$HOME/Downloads/Diamond_Dual_Board_r21.zip" -d "$HOME/Projects/diamond-r21"
cd "$HOME/Projects/diamond-r21/Diamond"
export ALCATEL_INPUT_DIR="$HOME/Projects/Diamond/firmware/alcatel-9006w"
```

That input path is the capture directory from your earlier build. Change it if
you moved the original checkout. It must contain `capture.json`, its referenced
primary/backup GPT files, and the complete `stock-boot.img`. The builder verifies
their hashes and GPT CRCs again. The stock boot supplies measured load addresses,
board selectors, wiring and panel data; the normal build compiles a new kernel
and a new mainline device tree. Do not recapture just to recompile.

## 2. Prepare the Mac build tools once

If these tools are already installed for the J36 pipeline, keep using them.
For a fresh setup:

```sh
brew install python go libusb pkg-config llvm lld openssl@3
brew install --cask multipass
python3 -m venv .venv
. .venv/bin/activate
python3 -m pip install Pillow pyserial
export PATH="$(brew --prefix llvm)/bin:$(brew --prefix lld)/bin:$HOME/.cargo/bin:$PATH"
```

J36's LK is built on the host and requires Rust plus the bare-metal ARM target:

```sh
if [ ! -x "$HOME/.cargo/bin/rustup" ]; then
  curl --proto '=https' --tlsv1.2 -sSf https://sh.rustup.rs | sh -s -- -y --profile minimal
fi
"$HOME/.cargo/bin/rustup" target add armv7a-none-eabi
```

These Rust commands use the [official rustup installer](https://www.rust-lang.org/tools/install).
J36 retains its existing Rust build; Alcatel's static dashboard builder uses its
recorded isolated Rust toolchain. The shared kernel build uses the Linux ARM
cross compiler installed inside the VM.

## 3. Refresh the shared kernel and prepare the Linux VM

```sh
export DIAMOND_VM="${DIAMOND_VM:-${J36_VM:-darkos-r36}}"
make kernel-refresh
```

On macOS the shared runner automatically starts the installed Multipass system
service when needed, with a native sudo prompt, then creates or reuses Ubuntu 24.04 VM `darkos-r36`,
installs Linux build dependencies and refreshes the kernel cache there. For a
new VM it requests up to 8 vCPUs, 8 GiB RAM and 40 GiB disk. Set
`export DIAMOND_VM=your-existing-builder` before this step to use a different
shared VM. Use the same selection for both targets.

The existing J36 ARMhf sysroot and its Mesa/application build prerequisites
are retained in `/home/ubuntu/j36-ultra-work/`; the runner reuses that board
work directory. If you used another builder, set `DIAMOND_VM` to that VM. A
brand-new VM does not contain that existing sysroot; see the J36 prerequisites
below before requesting a full J36 release. Kernel-only and Alcatel builds do
not need it.

J36's complete userspace build also needs rustup in that Linux VM. This one-time
command preserves an existing rustup installation:

```sh
multipass exec "${DIAMOND_VM:-darkos-r36}" -- bash -lc '
  if [ ! -x "$HOME/.cargo/bin/rustup" ]; then
    curl --proto "=https" --tlsv1.2 -sSf https://sh.rustup.rs | sh -s -- -y --profile minimal
  fi
  "$HOME/.cargo/bin/rustup" target add armv7-unknown-linux-musleabihf
'
```

Normal board builds now prepare the native `flash` tool and Alcatel BusyBox
as part of the same command. Existing matching inputs are validated and reused.
An explicit custom BusyBox is checked and preserved. Host binaries are compiled
for the Mac, never copied from the Linux VM. `make tools` and
`make alcatel-busybox` remain optional maintenance commands.

## 4. Compile J36 Ultra

```sh
make j36-ultra -j16
```

The existing J36 stages compile its LK, upstream kernel, MT6592 patches and
board modules, Rust init/dashboard, apps filesystem and signed update. The
release includes Mali/Lima by default; `make mali` is no longer required.
The apps image is compact by default and its actual size is recorded in
`build/reports/arm/j36-ultra/apps-image.json`. r14 creates the filesystem from
the staged content with proportional metadata, no journal for the read-only
internal mount, and no default growth headroom. Existing app payloads are
preserved. An installed original/r9 signed-update verifier needs one
legacy migration package before accepting compact CTW02 updates:

```sh
J36_APPS_IMAGE_MODE=legacy make j36-ultra ARCHITECTURE=32 -j16
```

Install that full-size update using the existing flow, then use normal compact
builds afterward. Directly flashing a matching new boot/apps pair is the other
existing installation route. See `device/j36-ultra/APPS_PACKAGING.md` for details.
Firefox is retained: current Ladybird requires an ARM32 engine port and is not
a working replacement in this release.

The existing private update key must match
`device/j36-ultra/resources/update-public.pem`. The default key location remains
`~/Library/Application Support/PowerEngine/Licensing/keys/diamond-j36-update.pem`.
If yours is elsewhere, set `J36_UPDATE_KEY` to that key before building. The
pipeline does not generate a replacement key or change the device's verifier.

The completed package is:

```text
build/package/arm/j36-ultra/boot.img
build/package/arm/j36-ultra/mixos-apps.img
build/package/arm/j36-ultra/firmware-version.txt
build/package/arm/j36-ultra/release.json
build/package/arm/j36-ultra/SHA256SUMS
build/package/arm/j36-ultra/MVIIFlash.bin
build/package/arm/j36-ultra/mixos-lk.img
build/package/arm/j36-ultra/update.ctw
```

Build reports and configuration files are under `build/reports/arm/j36-ultra/`.
The intermediate `sd-root` remains in the Linux board work directory. Its
normal runtime symlinks are not exported and no longer cause the reported
`package contains a link or special file .../sd-root/.../mixshutdown` failure.
Published packages still require verified regular files.

For a kernel/driver-only compile without the apps image or signing key, use
`make kernel -j16`. Actual kernel products go to the reports directory and the
package receives a kernel-only receipt with no flashable images. The previous
complete package/report pair is preserved in the board stage. A kernel-only
build deliberately does not leave an older `boot.img` beside a new kernel.

## 5. Compile Alcatel Pixi 7

```sh
make alcatel-pixi7 ARCHITECTURE=32 -j16
```

`make alcatel-9006w -j16` remains an alias. This target prepares BusyBox,
compiles the selected upstream kernel with the MSM8916 profile, a fresh 9006W
DT/QCDT, HX8279A panel driver, upstream Goodix/storage/USB/modem transport drivers,
the real Diamond dashboard and `mixos-target`, then builds both images.

The completed package has the same core layout as J36:

```text
build/package/arm/alcatel-pixi7/boot.img
build/package/arm/alcatel-pixi7/mixos-apps.img
build/package/arm/alcatel-pixi7/firmware-version.txt
build/package/arm/alcatel-pixi7/release.json
build/package/arm/alcatel-pixi7/SHA256SUMS
build/package/arm/alcatel-pixi7/prog_firehose.mbn
```

All detailed config, DT, driver, kernel, boot, apps and build reports, standalone
executables and development XML descriptions are under
`build/reports/arm/alcatel-pixi7/`. They are not required to flash a copied release
directory. The release manifest carries the image/loader hashes and the measured
partition identity. No user-supplied rawprogram or patch file is required.

The apps image is a compact ext4 filesystem for the captured `system`
partition. It contains the compiled dashboard, `mixos-target`, BusyBox and the
full ARMhf runtime: Firefox ESR, FFplay, openxcloud, native executable launching,
Phone/Wi-Fi interfaces and their actual system services. Boot verifies partition
geometry, filesystem UUID, release identity, and the complete file/link manifest,
then mounts it read-only. The embedded dashboard and independent USB console
remain available if apps are absent or mismatched. Modem call control and SMS
are implemented; two-way voice audio still requires DSP routing and a device
test. See [ALCATEL_RUNTIME_R21.md](ALCATEL_RUNTIME_R21.md).

`make alcatel-kernel -j16` exports source-built kernel products into reports
without claiming a flashable full release. The explicit stock-kernel recovery
target, `make alcatel-diagnostic`, publishes its separate boot-only package under
`build/package/arm/alcatel-pixi7-diagnostic/` and its reports under
`build/reports/arm/alcatel-pixi7-diagnostic/`. The normal Diamond package remains
in `build/package/arm/alcatel-pixi7/`.

## 6. Check both packages

```sh
(cd build/package/arm/j36-ultra && shasum -a 256 -c SHA256SUMS)
(cd build/package/arm/alcatel-pixi7 && shasum -a 256 -c SHA256SUMS)
python3 - <<'PY'
import json
from pathlib import Path
revisions = []
for board in ('j36-ultra', 'alcatel-pixi7'):
    data = json.loads((Path('build/package/arm') / board / 'release.json').read_text())['kernel']
    revisions.append(data['commit'])
    print(board, data['version'], data['branch'], data['commit'])
if len(set(revisions)) != 1:
    raise SystemExit('The two packages used different upstream revisions; refresh once and rebuild both.')
PY
```

Do not put a refresh between the two builds if they should use the same
upstream head. A later update is `make kernel-refresh`, followed by the two
build commands again. Existing modified worktrees and previous packages are
preserved; source conflicts fail with a message instead of resetting edits.
`DIAMOND_KERNEL_URL` and `DIAMOND_KERNEL_BRANCH` are explicit developer
overrides. Another kernel series may need board patch changes before it builds.

## 7. Flash the matching apps and boot images

The normal tool is `./flash`; `diamond` means `boot.img` and `apps` means
`mixos-apps.img`. First inspect the plans without opening USB:

```sh
./flash j36-ultra apps --dry-run
./flash j36-ultra diamond --dry-run
./flash alcatel-pixi7 apps --dry-run
./flash alcatel-pixi7 diamond --dry-run
```

The apps operation replaces the existing Android system partition. Alcatel's
GPT/stock-boot capture does not back up stock system. Keep a separate system
backup if Android restoration is required.

Start the command and wait for `Waiting for ...`, then connect the relevant
board in download mode. The tool waits indefinitely for that connection;
Ctrl+C cancels. Use only your board's
two commands, waiting for success before starting the next:

```sh
./flash j36-ultra apps --yes
./flash j36-ultra diamond --yes --reboot
```

```sh
./flash alcatel-pixi7 apps --yes
./flash alcatel-pixi7 diamond --yes --reboot
```

`--yes` skips the `FLASH` prompt while keeping all package, board, live partition
and readback checks. Without it, confirmation happens before device waiting.
Image preparation also finishes before the short download window begins.
Board loaders and resident-session reuse are internal. `--reboot` requests a
normal boot only after verification; place it on the last image write. Omit it
to leave the device in download mode and power on manually. A failed or canceled
operation does not request a reboot. `./flash list` is an immediate device listing.

From the working stock-kernel recovery shell, `mixos-target edl` requests
software EDL through its supported kernel handler. The successful r20 mainline
boot still reports SCM EDL unavailable and only CPU0 online; r21 retains those
constraints. Use the stock recovery shell or the working hardware EDL route,
including after a failed normal boot. Diamond display and the USB shell are
user-confirmed in r20. The expanded r21 apps, radio, touch/orientation, audio
and shutdown paths need a tablet test. If either UI or USB fails, allow about
two minutes for the saved startup checkpoints, then collect evidence as shown
in [ALCATEL_EMMC_LOGS.md](ALCATEL_EMMC_LOGS.md).

See [FLASHING.md](FLASHING.md) for the complete four-step guide, optional device
selection, copied packages and first-boot checks. Do not use old `qdl` or
`mvii-flash` flag recipes for the normal r21 workflow.

## Linux equivalent

The same Make targets build locally on Linux. Install the kernel dependencies
listed in `device/j36-ultra/build-in-vm.sh`, plus Pillow, Rust/rustup, Clang/LLD
and LLVM tools for the complete J36 host stages. Run the Rust target additions
locally instead of through `multipass exec`. Alcatel's normal compiler prefix
is `arm-linux-gnueabihf-`; explicit compiler paths can be passed through
`ALCATEL_ARGS`. Linux and macOS share source selection and publication logic.

## Existing J36 userspace prerequisites

The full J36 pipeline expects its prepared Debian 13 ARMhf sysroot at
`/home/ubuntu/j36-ultra-work/armhf-chroot`, or a VM-side path in
`J36_ARM_SYSROOT`. It uses that sysroot for the original Mesa, graphics,
networking and application stages. The shared runner preserves this existing
J36 workflow rather than substituting an unrelated root filesystem. Read
`device/j36-ultra/README.md` and `device/j36-ultra/build-usb.sh` for its required
packages: wpasupplicant, dhcpcd-base, libssl3t64 and dependencies, musl-dev,
libdrm/expat/zlib/libc development files, apt indexes and dpkg/copyright
metadata. The shared VM installs the host Meson/Ninja/pkg-config and Python
Mako/PLY/Jinja2 tools. Its kernel/Alcatel dependency installation does not
claim to manufacture a complete J36 app sysroot.
