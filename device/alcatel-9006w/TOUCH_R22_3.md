# Alcatel GT967 touch correction in r22.3

The supplied stock boot image establishes the missing mounting transform. Its
GT967 controller configuration is **1024 × 600**, although the native display
and stock input axes are **600 × 1024**. The actual model-specific stock driver
reports native X from controller Y and native Y from `1024 - controller X`.
The generic Goodix source in the public repository does not contain that
model-specific implementation.

Earlier mainline DT declared the display dimensions as the controller
dimensions and omitted the stock swap/inversion. That let a horizontal physical
gesture change the dashboard's vertical coordinate. It also clipped controller
X values above 599 before calibration, which an affine calibration could not
recover.

## Corrected coordinate path

The DT now declares raw controller dimensions 1024 × 600, applies
`touchscreen-inverted-x`, then `touchscreen-swapped-x-y`. Linux's common
touchscreen helper applies those operations in that order and swaps the reported
axis ranges too. It publishes native evdev X 0…599 and Y 0…1023. The dashboard
applies measured residual calibration to that native basis, then performs its
existing landscape rotation once. Both landscape directions remain supported;
portrait remains excluded.

Upstream Goodix uses pixel counts minus one for axis maxima, so the corresponding
native expression is `(controller_y, 1023 - controller_x)`. Stock's inclusive
maximum convention used 1024 for the subtraction. This is a one-pixel endpoint
convention; it does not change the physical orientation.

The binary identity, instruction addresses and embedded configuration hash are
recorded in [mainline/touch-mount-evidence.json](mainline/touch-mount-evidence.json).
The build checks the captured stock identity and the actual compiled DT properties.
No extracted stock kernel or touch firmware is distributed with this correction.

## One calibration after upgrading

Rebuild and install the corrected kernel/DT together with the dashboard.
The new `v3-kernel-native-panel` calibration encoding deliberately ignores saved
v1/v2 matrices: those were measured before the kernel mounting correction.
The five-cross guide therefore appears once after the upgrade. Tap each cross
and lift the finger before proceeding to the next one. Existing language,
theme and landscape preferences are retained.

The sparse ABS-axis and tracking-ID fixes remain in place. A controller may omit
an unchanged coordinate when reusing a slot, including on the third tap.

## Bounded mapping capture

The new dashboard writes its input device, axis ranges, native dimensions,
landscape orientation, calibration matrix and gesture summaries to:

```sh
cat /run/diagnostics/touch-input.log
```

Each completed or cancelled gesture includes its first/last actual evdev
coordinates, normalized values, calibrated native panel coordinates and logical
screen coordinates. `out_of_range_frames` identifies samples which exceed the
advertised evdev ranges. Motion packets are counted in memory; they are not
individually written to disk. Capture stops after 96 records or 64 KiB, whichever
comes first.

To start a fresh capture on r22.3:

```sh
: > /run/diagnostics/touch-trace
```

Wait at least two seconds for the input scan, then perform one left-to-right
swipe, one top-to-bottom swipe and three separate taps. Read the log again with
`cat`. A horizontal physical swipe should vary `logical` X, with roughly stable
logical Y. A vertical physical swipe should vary logical Y. The log explicitly
marks `dispatch=calibration-raw` while the five-cross guide is active; outside
the guide it uses `dispatch=logical`.

This capture does not grab the evdev device, change firmware, or alter touch
calibration. The trace request is consumed by the dashboard. These trace files
are produced by the new source and are not expected to exist on an older image.

## Display ownership and touch activation

Landscape changes wait for the previous GPU presenter to confirm restoration
of fb0. The dashboard commits the complete new landscape frame before switching
input coordinates. Initialization and retirement continue in the background;
the main loop keeps polling services and physical keys. Fingers held across an
ownership change must be lifted before they can press a newly displayed control.

At boot, `/run/mixos-ui-ready` means the dashboard has prepared its framebuffer
and requests the spinner to retire. `/run/mixos-splash-release` separately
confirms that retirement. Its states are `pending`, `confirmed`, `unconfirmed`,
or `not-started` when init did not launch an animator. Target taps and dashboard
GPU startup wait for `confirmed` or `not-started`.

The GPU worker reports a dedicated exit status if scanout restoration fails.
That state inhibits coordinate changes and target actions, while USB diagnostics
remain available. The dashboard records it at
`/run/mixos-gpu-scanout-unconfirmed`; recovery requires a confirmed display reset
or reboot. A successful memory copy or an exited worker alone cannot establish
that the new pixels are being scanned out. A five-second retirement deadline
requests termination of a stalled worker without asserting successful restore.

## Validation scope

Tests verify the actual supplied kernel's mapping instructions and 1024 × 600
embedded configuration, run independent controller-coordinate fixtures through
the real upstream touchscreen helper, validate the compiled DT contract, and
feed the corresponding evdev frames through the dashboard to its carousel.
They retain calibration, sparse-axis, third-tap, held-contact and both-landscape
regressions. The source tests do not replace a touch test on the physical tablet.
