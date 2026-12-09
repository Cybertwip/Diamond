# Diamond UI on the Alcatel 9006W

This directory contains the Alcatel entry point and Linux device adapters for
Diamond's existing Rust dashboard. The `alcatel-9006w` Cargo feature builds the
same `dashboard` executable from `device/j36-ultra/rust`, reusing its original
CPU renderer, atlas typography, shaded home objects, animated carousel and
menu-card drawing code. It does not run the J36 main function or initialize its
Mali/Lima worker, MediaTek power controls, storage formatting, USB mode switching,
audio services, Wi-Fi scripts or application-volume assumptions.

## What this build does

- Opens the kernel's fb0 interface, queries the actual visible/virtual geometry,
  offsets, row stride and color bitfields, takes graphics ownership of the
  foreground virtual console when available, then displays touch setup on first
  use or the home screen when calibration is already saved.
- Discovers the Goodix evdev device by its name and capabilities. It queries
  the controller's axis ranges and supports Type A, Type B and legacy single
  touch. Swipe left/right to select a home tile; tap a tile to open it.
- Provides touch-operated display settings: brightness through the unique mainline
  PWM backlight (or the observed legacy `lcd-backlight` LED), light/dark theme and rotation. Rotation applies
  to rendered pixels and touch coordinates together.
- Shows live kernel, framebuffer, touch, USB, backlight and battery information.
  A reported battery percentage is shown as reported by the driver; the UI
  does not calibrate or reinterpret the fuel gauge.
- Lists the files already exposed at `/storage/Device`. The UI does not mount,
  format, erase or repair Android or external storage.
- Offers **Enter EDL**, followed by a separate confirmation screen. Only that
  confirmation executes `/sbin/mixos-target edl`. The helper owns the validated
  identity and kernel-readiness checks, filesystem sync and `RESTART2("edl")` request.

The Games, Media, Firefox and Xbox tiles retain the original Diamond artwork.
The full matching apps image supplies their application runtime; the dashboard
starts its supervised private Xvfb display and composites the application below
the native title bar. App failures are recorded in
`/run/diagnostics/apps-runtime.log`. GPU acceleration is not claimed.

Theme, orientation and completed touch calibration are saved under
`/run/mixos-userdata/mixos`. The storage service determines whether this is
persistent eMMC data or RAM fallback. The USB shell remains managed by the
independent init/console supervisor. The UI does not change USB gadget settings.

## CPU rendering and measured touch setup

Input and application lifecycle checks run independently of redraws, with an
8 ms polling interval when the work fits that budget. Visible changes and
animations are limited to a 33 ms frame interval; this is a scheduling limit,
not a measured hardware frame rate. Home objects animate briefly after input
and then settle. Static pages wait for a visible change. The background is
cached, framebuffer conversion writes contiguous rows in small transpose tiles,
and an identical frame does not issue another display commit. Common 32-bit
layouts use direct channel packing; other formats use small lookup tables.
Padding, scanout offsets, opaque alpha and all four rotations remain checked.

On first use, follow the five crosshairs and lift your finger after every tap.
The cross turns amber while a contact is held and the guide acknowledges the
press before waiting for release. All five taps are collected before fitting;
the third tap no longer triggers a premature fit rejection and restart. Each
well-spread three-point candidate is checked against its two independent
held-out points before the best valid transform is saved.
Dragged, multiple-finger, degenerate or inconsistent samples do not complete
setup. Volume **+** restarts the guide; Volume **-** skips it without overwriting
an earlier calibration. **Settings → Calibrate touch** opens it again. The
`--calibrate-touch` launch option forces the guide even with a saved transform.
The guide never requires an already accurate touch mapping to reach a button.
The actual `Diamond Pixi7 volume keys` input is accepted for the retry button.
Per-point press/release and fit rejection diagnostics are recorded in
`/run/diagnostics/diamond.log`. Changing a transform after every contact has
released no longer consumes the next new tap; held contacts still require a
release before they can operate a remapped control.

The saved transform uses normalized controller coordinates before display
rotation, so the same correction applies to taps and multitouch gamepad
contacts in either landscape direction. Held contacts and already decoded
events cannot become new control presses when the transform changes.

The actual captured stock DT has both `goodix,panel-coords` and
`goodix,display-coords` set to `[0, 0, 600, 1024]` in all four board entries.
The newer boot log reports Goodix X `0..599`, Y `0..1023` and ten slots. These
agree on dimensions but do not identify a physical finger's screen orientation;
the UI measures that relationship instead of guessing an axis inversion.
Calibration corrects orientation and bounded affine offset/scaling. It cannot
recover coordinates already clipped or lost by a driver/controller range
mismatch; that would require investigating the raw touch input first.

Host tests and ARM QEMU previews check the implementation. They do not establish
tablet FPS, physical touch accuracy or additional online CPUs. The captured
single-CPU/no-GPU limitations are not changed by this UI code.

## r20 startup correction and hardware status

The r19 capture shows the kernel framebuffer console and HX8279A display
initializing, and the user reports display output. The apps release activates,
but the dashboard repeatedly reports `no fb0 device node` and never creates
its first-frame marker. That kernel omitted `CONFIG_FB_DEVICE`. The r20
mainline profile enables and checks the actual userspace framebuffer character
driver and device registration implementations; the kernel console alone is
not sufficient for this dashboard.

r20 also adds an Alcatel-only virtual-console guard. It takes `KD_GRAPHICS`
ownership before unblanking so framebuffer-console text cannot overwrite the
UI during normal rendering. The expected sequence is startup text followed
by Diamond when the runtime succeeds. The ARM dashboard has been compiled
with this adapter; source/build validation is recorded in
[VALIDATION.md](../../../VALIDATION.md). r20/r21 dashboard startup is now
confirmed by the user's captured first-frame logs. The performance and
calibration changes above still require a new tablet test. The J36 rendering
path is unchanged.

Persistent startup snapshots include `fb0.dev`, `fb0.node`, `ui-ready` and a
bounded dashboard-log fragment. If startup still fails, follow the numbered
[eMMC log guide](../../../ALCATEL_EMMC_LOGS.md) after about two minutes.
Mainline USB and software EDL are separate interfaces: the r19 capture does
not establish host enumeration, and its SCM EDL path is unavailable. Use
hardware EDL or the working stock recovery shell for log collection.

## Build and launch

The normal package build is `make alcatel-pixi7 ARCHITECTURE=32 -j16`; it prepares
the toolchain and packages the dashboard in both matching boot/apps images.
For a standalone development executable, the board wrapper accepts:

```sh
python3 device/alcatel-9006w/build-diamond-ui.py --prepare-toolchain \
  --output build/stage/alcatel-pixi7/dashboard \
  --stage build/stage/alcatel-pixi7/ui-build
```

The underlying Cargo command is:

```sh
cargo build --release --target armv7-unknown-linux-musleabihf \
  --features alcatel-9006w --bin dashboard
```

The ARMv7 musl build uses the bundled Rust linker with
`-C link-self-contained=yes -C target-feature=+crt-static`. It does not need an
Android linker, shared libc, GPU library or runtime font directory. Retain the
font license files from `device/j36-ultra/assets/ui` with distributed packages.

Init launches:

```sh
/opt/mixos/bin/dashboard
```

An explicit rotation overrides the saved orientation:

```sh
/opt/mixos/bin/dashboard --rotation 90
```

Supported launch values are `90` and `270`; the default is `90`. The live
adapter retains landscape output for the actual framebuffer dimensions.
The framebuffer's visible dimensions come from ioctl results. There is no
hardcoded assumption that the displayed image is 600x1024, that a line is
2400 bytes, or that a 32-bit mode uses one particular RGBA ordering.

The first successful framebuffer commit writes `/run/mixos-ui-ready` with
`fbdev-commit-completed`. That marker means the driver's commit call returned;
it does not establish that the panel has been visually verified or that touch
has been tested on the physical tablet. Fatal display errors return to the
supervisor and are logged to stderr; the USB console remains independent.

## Offline previews

The exact renderer can produce a PPM image without opening any hardware,
reading sysfs, mounting filesystems or starting target services:

```sh
dashboard --render-preview home.ppm --width 1024 --height 600
dashboard --render-preview settings.ppm --preview-page settings
dashboard --render-preview edl.ppm --preview-page edl
dashboard --render-preview calibration.ppm --preview-page calibration
dashboard --render-preview landscape.ppm --width 1024 --height 600
```

`--preview-page` accepts `home`, `settings`, `device`, `edl`, `power` and `calibration`.
`--preview-select 0..6` selects one of the seven home objects. Preview
screens identify themselves as previews and use no invented hardware readings.

Running the actual ARM executable under user-mode QEMU checks its static ABI
and rendering path. It does not test the tablet's fbdev/evdev implementation:

```sh
qemu-arm-static -cpu cortex-a7 dashboard --render-preview home-arm.ppm
```

## Device adapter details

`fbdev.rs` uses the native Linux `fb_var_screeninfo` and `fb_fix_screeninfo`
layouts. It accepts bounded, packed truecolor modes with 16, 24 or 32 bits per
pixel and validates channel overlap, bit widths, stride, offsets and mapping
bounds before writing. RGB channels are converted to the reported bitfields;
reported alpha bits are set opaque. Padding and pixels outside the selected
viewport are preserved. The adapter maps fb0, obtains the VT guard, requests
`FB_BLANK_UNBLANK`, issues a memory barrier after copying pixels, and calls `FBIOPAN_DISPLAY` with the
existing mode and viewport. It does not write display registers or physical
memory. The legacy MDSS implementation waits for its queued pan commit; mainline uses MSM DRM fbdev emulation. Hardware display validation remains necessary.

`console.rs` opens `/dev/tty0` with `O_NOCTTY`; Linux resolves that descriptor
to the foreground VT at open time. `KDGETMODE` reads its current mode through
an integer pointer, while `KDSETMODE` passes an integer mode value. Only a
transition from text to graphics is owned by the guard. A console already in
graphics mode is left unchanged. If `/dev/tty0` is absent or the known stock
kernel does not support VT ioctls, framebuffer startup can proceed without
takeover. Other failures are returned to the supervisor.

Taking graphics mode can blank the framebuffer, so explicit unblanking happens
after takeover. An unblank or subsequent rendering error restores an owned
text mode through the retained descriptor; normal exit does the same. There
is no guarantee of restoration after a panic abort, fatal signal or power
loss. The guard neither switches VTs nor creates device nodes. Kernel logging
and the persistent console continue while framebuffer text output is hidden.

`input.rs` decodes the native evdev record size (16 bytes on ARM32, 24 bytes on
a 64-bit test host). Touch changes become UI events only at `SYN_REPORT`.
Type B coordinate values are cached per slot because Linux can omit unchanged
coordinates across tracking IDs. Resynchronization queries current tracking
IDs and coordinates. Multi-finger gestures, contact handoffs and `SYN_DROPPED`
cancel an in-progress tap; a held contact must be released before it can
activate another control. A swipe or a drag that leaves and returns to the
same button does not confirm EDL.

Framebuffer tests cover ABI sizes, the observed padded stride, RGBA conversion,
RGB565, nonzero scanout offsets, invalid layouts and rotation inverses. Input
tests cover ARM32/64 record decoding, Type A/Type B contacts, coordinate reuse,
multi-touch cancellation and dropped frames. UI tests cover preview bounds,
swipes and the separate EDL tap. VT tests exercise the production acquisition,
unblanking and cleanup order with a fake backend; they never open the host's
console. These tests do not substitute for a hardware
boot, panel check and touch test.

## Primary source references

- [Linux framebuffer ABI in the pinned board kernel](https://github.com/pixi7-lineage/android_kernel_alcatel_msm8916/blob/9f357467cef16b34bae36692f20cc6d51d555a67/include/uapi/linux/fb.h).
- [Linux input ABI in the pinned board kernel](https://github.com/pixi7-lineage/android_kernel_alcatel_msm8916/blob/9f357467cef16b34bae36692f20cc6d51d555a67/include/uapi/linux/input.h).
- [Related MSM MDSS framebuffer implementation](https://github.com/pixi7-lineage/android_kernel_alcatel_msm8916/blob/9f357467cef16b34bae36692f20cc6d51d555a67/drivers/video/msm/mdss/mdss_fb.c).
- [Linux multi-touch protocol](https://www.kernel.org/doc/html/latest/input/multi-touch-protocol.html).

The related source explains the interface behavior; it is not represented as
the exact source revision of the user's stock `3.10.49-gae251e7` binary.

SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later.

## Early boot animation (r22.1)

`dashboard --boot-splash` opens the queried framebuffer without changing the
VT or clearing it before rendering. It starts before apps verification, renders
the shared animated Diamond, and commits only fully prepared frames. A shared
flock serializes its writes with dashboard presentation. Dashboard readiness
is published under the lock after a successful first commit; the spinner
checks readiness under the lock before every write. The rebuilt kernel supplies
the preceding Microsoft frame and disables framebuffer console text.
