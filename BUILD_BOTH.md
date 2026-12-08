# Build both boards from the single r9 source ZIP

This cumulative ZIP contains the complete Diamond checkout with all earlier
Qualcomm tool fixes, the OEM programmer, both board ports and the shared build
runner. No earlier update ZIP is needed. It contains no kernel checkout or
prebuilt replacement kernel. Keep your existing 9006W capture and J36 signing
key: those are local inputs, not generic firmware supplied by this archive.

Both targets enter `build-device.sh` → `device/common/build.py`, use one
upstream Git cache, and build in separate board worktrees. The default remains
the J36 pipeline's moving `linux-6.12.y` stable branch. `make kernel-refresh`
fetches its current head once; the two subsequent builds use that same cached
revision. The exact commit and version are recorded in each package. This is
the latest revision of the selected 6.12 branch, not a claim that 6.12 is the
newest Linux release series.

| Command | Hardware profile | Published directory |
| --- | --- | --- |
| `make j36-ultra` or plain `make` | MediaTek MT6592, ARMv7, J36 board drivers and Mali/Lima runtime | `build/package/j36-ultra/` |
| `make alcatel-pixi7` | Qualcomm MSM8916, ARM32, Pixi 9006W board drivers and Diamond framebuffer/touch runtime | `build/package/alcatel-pixi7/` |
| `make tools-qualcomm` | Native host Go tools with libusb | `build/package/tools/` |

The targets share build orchestration and upstream source selection. Each
retains its own device tree, drivers, boot image format and flash protocol.

## 1. Extract one complete checkout and select the existing capture

On your Mac, extract into a fresh directory so local edits in the old checkout
remain available:

```sh
mkdir -p "$HOME/Projects/diamond-r9"
unzip -q "$HOME/Downloads/Diamond_Dual_Board_r9.zip" -d "$HOME/Projects/diamond-r9"
cd "$HOME/Projects/diamond-r9/Diamond"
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

On macOS the shared runner creates or reuses Ubuntu 24.04 VM `darkos-r36`,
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

Prepare or verify the existing BusyBox and rebuild the native host tools:

```sh
make alcatel-busybox
make tools-qualcomm
```

The BusyBox step is idempotent for the matching file and preserves a different
existing file. Host binaries are rebuilt for your Mac; Linux executables are
not copied into the host tools directory.

## 4. Compile J36 Ultra

```sh
make j36-ultra -j16
```

The existing J36 stages compile its LK, upstream kernel, MT6592 patches and
board modules, Rust init/dashboard, apps filesystem and signed update. The
release includes Mali/Lima by default; `make mali` is no longer required.

The existing private update key must match
`device/j36-ultra/resources/update-public.pem`. The default key location remains
`~/Library/Application Support/PowerEngine/Licensing/keys/diamond-j36-update.pem`.
If yours is elsewhere, set `J36_UPDATE_KEY` to that key before building. The
pipeline does not generate a replacement key or change the device's verifier.

The completed package is:

```text
build/package/j36-ultra/boot.img
build/package/j36-ultra/mixos-lk.img
build/package/j36-ultra/mixos-apps.img
build/package/j36-ultra/MVIIFlash.bin
build/package/j36-ultra/update.ctw
build/package/j36-ultra/kernel-source.json
build/package/j36-ultra/SHA256SUMS
```

For a kernel/driver-only compile without the apps image or signing key, use
`make kernel -j16`. That publishes kernel components under the same board
directory and preserves the prior complete package in that board's stage.
It deliberately does not leave an older `boot.img` beside the new kernel.

## 5. Compile Alcatel Pixi 7

```sh
make alcatel-pixi7 -j16
```

`make alcatel-9006w -j16` remains an alias. This target compiles the selected
upstream kernel with the MSM8916 profile, a fresh 9006W DT/QCDT, HX8279A panel
driver, upstream Goodix/storage/USB/modem transport drivers, the real Diamond
dashboard and `mixos-target`. It assembles the configfs USB console and UI in
the RAM filesystem, then generates an image-specific boot-only flash plan.

The completed package is:

```text
build/package/alcatel-pixi7/boot.img
build/package/alcatel-pixi7/rawprogram0.xml
build/package/alcatel-pixi7/dashboard
build/package/alcatel-pixi7/mixos-target
build/package/alcatel-pixi7/kernel.config
build/package/alcatel-pixi7/kernel-build-manifest.json
build/package/alcatel-pixi7/kernel-source.json
build/package/alcatel-pixi7/driver-config-report.json
build/package/alcatel-pixi7/SHA256SUMS
```

Additional config, DT, image and build reports are included. `boot.img` is the
Alcatel boot-partition image. The programmer remains at
`device/alcatel-9006w/firehose/prog_firehose.mbn`. No `patch0.xml` is required
for this boot-only update. `make alcatel-kernel -j16` exports a self-contained
kernel product manifest and its files without building a boot image.

The old stock-kernel USB diagnostic path is explicit:
`make alcatel-diagnostic`, which writes under
`build/package/alcatel-pixi7/diagnostic/`. It is not the normal Diamond target.

## 6. Check both packages

```sh
(cd build/package/j36-ultra && shasum -a 256 -c SHA256SUMS)
(cd build/package/alcatel-pixi7 && shasum -a 256 -c SHA256SUMS)
python3 - <<'PY'
import json
from pathlib import Path
revisions = []
for board in ('j36-ultra', 'alcatel-pixi7'):
    data = json.loads((Path('build/package') / board / 'kernel-source.json').read_text())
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

## 7. Alcatel first-boot installation, when ready to test hardware

Compilation does not flash. The new upstream-kernel board port has not been
booted on the tablet here. In particular, display rail handoff, charging policy,
panel/touch operation and software EDL need physical validation. Keep the
working stock backup and the hardware EDL route you already demonstrated.

First inspect the newly generated write plan without opening USB:

```sh
./build/package/tools/qdl \
  -programmer device/alcatel-9006w/firehose/prog_firehose.mbn \
  -storage emmc -max-payload 8192 -timeout 15s \
  -rawprogram build/package/alcatel-pixi7/rawprogram0.xml \
  -dry-run
```

It should contain exactly one boot program operation derived from your capture.
The sector count comes from this image; do not reuse an earlier image's count.
In a working tablet shell, the explicit software request is:

```sh
mixos-target status
mixos-target edl
```

On mainline the helper requires `/sys/kernel/diamond_edl/ready` to identify the
registered MSM8916 handler. A successful build or a readiness marker does not
prove the hardware reset roundtrip. This command needs a running kernel and
shell; an early boot failure still requires the independent hardware route.

Back on the Mac, use a fresh EDL session with one tablet connected:

```sh
./build/package/tools/qdl list
./build/package/tools/qdl \
  -device auto -wait 0 \
  -programmer device/alcatel-9006w/firehose/prog_firehose.mbn \
  -storage emmc -max-payload 8192 -timeout 15s \
  -rawprogram build/package/alcatel-pixi7/rawprogram0.xml \
  -debug
```

Confirm the displayed plan at the tool's `FLASH QUALCOMM` prompt. It writes
`boot.img` and resets after success. `-firehose` is only for a programmer already
running; USB 9008 enumeration alone is not evidence of that state. Do not use
J36's MTK images or `MVIIFlash.bin` as a Qualcomm programmer.

When the console returns, reopen its current port without local echo:

```sh
python3 -m serial.tools.miniterm /dev/cu.usbmodem14301 115200 --eol LF
```

Use `ls /dev/cu.usbmodem*` if macOS assigned a different port. In the tablet shell:

```sh
uname -a
mixos-target status
cat /proc/fb
cat /proc/bus/input/devices
cat /run/diagnostics/diamond.log
cat /sys/kernel/diamond_edl/ready
```

The intended boot starts the Diamond dashboard alongside the USB shell. The
Alcatel runtime includes the home UI, touch navigation, brightness, theme,
orientation, RAM settings and EDL action. It does not yet provide a working
radio service stack, Wi-Fi/audio services or the J36 apps filesystem. See
`device/alcatel-9006w/mainline/README.md` and `TELEPHONY.md` for the exact
driver/runtime boundary.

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
