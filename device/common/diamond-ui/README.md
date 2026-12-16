# Shared touch dashboard

The [dashboard binary](../../j36-ultra/rust/src/bin/dashboard.rs) builds the
J36 Ultra interface by default. The `touch-dashboard` feature selects the
shared tablet event loop in [ui.rs](ui.rs). Both use the same Rust crate,
Home scene, mesh rotation, drawing routines, settings, on-screen keyboard,
USB picker and pairing revocation code.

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

The card service chooses the public volume and owns mode transitions.
[volumes.rs](volumes.rs) lists the card only while that service reports
it ready. For a shared FAT32 image, the [directory reader](../../j36-ultra/rust/src/virtua.rs)
opens the backing image read-only for each scan. This lets the computer
own FAT writes while Storage displays the folders. The J13 uses that
reader in Standard mode as well. See the [J13 storage notes](../../joinet-j13/KERNEL_PORT.md#sd-storage-on-the-stock-kernel).

## Power and redraws

The touch and handheld dashboards share the [gauge reader](../../j36-ultra/rust/src/battery_gauge.rs).
They check online power supplies independently of the battery's charging
label. If measured capacity stays below its previous level for 15 seconds
on external power, they defer automatic update checks. A sustained gain
for 30 seconds or disconnecting power restores normal polling. Estimated
percentages never trigger this policy.

Touch dashboards pause redundant black frames after the lock frame
reaches the display. They read unchanged application frames less often
and back off further during battery loss. New pixels or input resume
responsive polling. This leaves Home animation, screen brightness and
hardware charging controls unchanged.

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
