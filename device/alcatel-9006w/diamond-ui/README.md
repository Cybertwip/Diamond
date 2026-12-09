# Shared Diamond dashboard and Alcatel adapter

Both board entry points use the presentation in
`device/j36-ultra/rust/src/shared_dashboard.rs`. That file owns the common
background, status bar, six-tile home, settings grid, device list, file list,
footer controls and power overlay. The existing J36 language picker, fonts,
icons and home models are also used by the touch adapter.

The J36 entry point remains in `device/j36-ultra/rust/src/bin/dashboard.rs`.
The `alcatel-9006w` Cargo feature selects `diamond-ui/ui.rs` for the Alcatel
framebuffer, input, application supervisor and service adapter. Building this
feature does not start or initialize J36 board services.

## Capability differences

The Alcatel home has the same six tiles and layout. Touch makes the shared
tiles, footer controls and menu rows actionable. The touch settings page adds
calibration, the opposite landscape side and automatic landscape selection.
The two supported sides on the captured 600×1024 panel are 90° and 270°.
Portrait is not an automatic-rotation destination. J36 remains in its native
landscape when it has no verified accelerometer.

Phone capability adds an antenna immediately to the left of the battery. Tap
the antenna to open or return to Phone. It reads the root broker's atomic
`/run/mixos-radio-status` snapshot; missing, malformed or stale measurements
produce an explicit unknown state. A connected USB cable does not imply
charging. The battery label uses measured capacity when available and the
battery's actual charging status; an unavailable capacity remains `BAT ?`.

The common power menu contains **SHUTDOWN**, **REBOOT** and **SUSPEND**. The
Alcatel adapter reports suspend as unavailable until its system resume path
has been verified. Its clock editing and warm-boot actions likewise do not
claim support from the presence of a menu row. The top bar has neither a
Power button nor a Diamond title.

## Touch coordinate contract

Normal touch processing has one defined order:

1. Read the controller's reported X/Y minima and maxima from evdev.
2. Normalize its raw coordinates to 0…1.
3. Apply the measured controller-to-native-panel affine matrix.
4. Convert the native panel point into the currently displayed landscape.
5. Deliver that same logical point to dashboard gestures and touch controls.
   Application input then removes only the 78-pixel title bar and clips held
   contacts to the application viewport; it does not rotate the point again.

Calibration uses `CalibrationTouch` events containing raw normalized samples
in the integer range 0…1,000,000. Capture bypasses every saved matrix and the
display rotation. Only the displayed target positions are converted once
into native panel coordinates. All five complete press/release samples are
validated before the matrix is saved. Unchanged ABS coordinates are retained
across tracking IDs, including the second and third calibration taps.

The saved matrix encoding is:

```text
v2-raw-normalized-to-native-panel,a,b,c,d,e,f
```

It maps `panel_x = a*raw_x + b*raw_y + c` and
`panel_y = d*raw_x + e*raw_y + f` before display rotation. Legacy `v1` entries
are deliberately not interpreted as this basis. On the first start after the
upgrade, a legacy entry causes the five-tap guide to open; other preferences
remain loaded. Completing the guide replaces it with the new encoding.
Skipping keeps calibration unset, so a later startup asks again. Physical
Volume + restarts the guide and Volume − skips it. No old matrix influences
the new measurements.

The orientation transition commits the new displayed frame before input
accepts that orientation. Events queued for the previous display are
discarded and live contacts are queried again. A finger already held must
release; a fresh finger after that release is accepted. Completing calibration
also commits the new dashboard page before processing its mapped events.

## Validation

Run the board suites from the full source tree with the supported Rust
toolchain:

```sh
cargo test --manifest-path device/j36-ultra/rust/Cargo.toml --bin dashboard
cargo test --manifest-path device/j36-ultra/rust/Cargo.toml --features alcatel-9006w --bin dashboard
```

The tests include an independent J36 layout reference at 640×480 and
1024×600 in both skins; hardcoded portrait touch traces for both landscape
sides; calibrated axis swaps/inversions; vertical-versus-horizontal carousel
gestures; taps on rendered controls; the first tap after calibration; and
application framebuffer markers with matching cropped pointer commands.
These are software and emulation checks, not a claim of physical tablet
verification.
