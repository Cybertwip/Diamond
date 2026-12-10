# Shared dashboards — r22.3 source subset

This directory structure is a focused source subset of the complete
`Diamond_Dual_Board_r22_3_Source.zip`. The full archive already contains every
file here. Use the full archive for normal board builds, firmware packaging
and flashing; this subset is for reading or integrating the common UI code.

## Entry points

| File | Responsibility |
| --- | --- |
| `device/j36-ultra/rust/src/shared_dashboard.rs` | Common J36 presentation used by both boards |
| `device/j36-ultra/rust/src/boot_splash.rs` | Shared full-screen spinner background and proportional artwork viewport |
| `device/alcatel-9006w/diamond-ui/native_splash.rs` | Native vector facets and antialiased CPU fallback |
| `device/alcatel-9006w/runtime/gpu-render.c` | Adreno EGL/GBM/KMS worker and confirmed scanout release |
| `device/alcatel-9006w/diamond-ui/boot_animation.rs` | Alcatel early spinner and display-ownership handoff |
| `device/j36-ultra/rust/src/bin/dashboard.rs` | J36 entry point and board adapter |
| `device/alcatel-9006w/diamond-ui/ui.rs` | Alcatel board/service/touch adapter |
| `device/alcatel-9006w/diamond-ui/input.rs` | Raw evdev, calibration capture and displayed-coordinate decoding |
| `device/alcatel-9006w/diamond-ui/calibration.rs` | Five-point raw-controller to native-panel transform |
| `device/alcatel-9006w/diamond-ui/fbdev.rs` | Landscape scanout and its matching inverse coordinate mapping |
| `device/alcatel-9006w/diamond-ui/app_bridge.rs` | App pixels and pointer coordinates inside the same landscape viewport |
| `device/alcatel-9006w/diamond-ui/orientation.rs` | Captured Kionix/MPU sensor matrices and two-landscape policy |
| `device/alcatel-9006w/diamond-ui/radio_status.rs` | Real, freshness-checked modem quality for the antenna |

The Rust crate, UI assets, splash include files, Alcatel GPU worker, its tests
and UI builder are included. The full source archive additionally contains the kernel profiles,
charger, sensor drivers, firmware helpers, app supervisor and board packagers.
It also contains the updated flash tool's reboot-only commands. Those host
tool sources belong to the complete archive, rather than this UI subset.

## Host checks

Use Rust 1.85.1 or the normal repository-managed toolchain. From the `Diamond`
root, the two dashboard adapters can be tested with:

```sh
cargo test --manifest-path device/j36-ultra/rust/Cargo.toml --locked --bin dashboard
cargo test --manifest-path device/j36-ultra/rust/Cargo.toml --locked --features alcatel-9006w --bin dashboard
```

The Alcatel feature selects the Qualcomm adapter without executing J36 hardware
initialization. `diamond-ui/README.md` documents the calibration basis and its
one-time migration from v1/v2 to the corrected native-panel v3 basis. No compiled dashboards or firmware are included.
