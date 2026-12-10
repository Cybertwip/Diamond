# Diamond r22.2 — full-screen spinner follow-up

This cumulative source update includes all r22.2 changes and corrects the
spinner background on both J36 Ultra and Alcatel 9006W. Use
`Diamond_Dual_Board_r22_3_Source.zip` for normal builds. The smaller
`Diamond_Shared_Dashboards_r22_3_Source.zip` is already contained in
the complete archive and is provided for source review/integration.

## Display behavior

The display's actual visible width and height determine the background clear.
The diamond and captions retain a uniform scale and stay centered. The same
background continues through the entire visible display, including extra
width or height. At the J36's native 640×480 size the artwork is unchanged.

The shared `boot_splash::Viewport` is used by the Alcatel boot animator, the
J36 PID1 animator and the J36 dashboard's launch/power splash presenter. Its
640×480 constants describe artwork coordinates only; they never limit the
display clear to a 4:3 area. It accepts the queried dimensions and preserves
row padding, scanout offsets and adjacent virtual pages at presentation.

Full replacements are completed in RAM before being committed. J36 enables
dirty animation updates only after a successful full-frame presentation. A
failed handoff or write forces a full retry, so inherited splash pixels cannot
remain around a small successfully redrawn diamond. Subsequent dirty updates
retain the complete background and use the same scaled geometry.

The J36 dashboard retires queued GPU work when presenting a CPU splash, so
the prepared full-screen image reaches the scanout instead of a previous GPU
batch. Alcatel uses the existing shared display lock and dashboard readiness
handshake. Its logical landscape frame still rotates through the validated
framebuffer layout once.

## Source changes

| Source | Change |
| --- | --- |
| `device/j36-ultra/rust/src/boot_splash.rs` | Shared dimension-aware viewport, opaque extended background, proportional artwork, transformed dirty bounds |
| `device/j36-ultra/rust/src/bin/init.rs` | Full-screen presentation, preserved padding/offsets, complete first-frame retries |
| `device/j36-ultra/rust/src/bin/dashboard.rs` | Shared splash viewport and correct CPU/GPU presentation ownership |
| `device/alcatel-9006w/diamond-ui/boot_animation.rs` | Full-screen background and regression coverage for both landscape scanouts |

## Build

From the extracted `Diamond` directory, retain your existing capture/signing
configuration and run the normal targets:

```sh
DIAMOND_JOBS=16 make alcatel-pixi7
DIAMOND_JOBS=16 make j36-ultra
```

Use the matching boot and apps outputs from the resulting build. See
`QUICK_START_R22.md` for the complete build/installation instructions. The
Microsoft splash artwork itself does not need to be replaced for this
userspace presentation correction.

## Validation and limits

`VALIDATION_FULLSCREEN_R22_2.json` records the tests and ARM program builds for
this follow-up. Coverage includes native 4:3, 1024×600, 1280×720, tall and odd
dimensions; complete visible-pixel replacement; opacity; proportional
geometry; 16/24/32-bit scanout; padding and offsets; mapped/file-write paths;
dirty/full-frame equivalence; and failed first-frame retries. An integration
test takes the Alcatel's 1024×600 logical spinner through both opposite
600×1024 physical landscape scanouts at the reported 2432-byte stride.

Earlier validation in `VALIDATION_R22_2.json` is retained as the baseline.
Kernel, firmware, touch and service changes from that release remain included.
This follow-up has no attached-device validation and does not establish
physical boot smoothness, timing or frame rate. The delivered ZIPs contain
source/build assets, not newly built firmware images or validation programs.
