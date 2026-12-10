# r22.3 graphics and display ownership

## Actual rendering paths

| Component | Presentation |
| --- | --- |
| Alcatel boot spinner | Shared diamond facets rendered at native output resolution through Freedreno GLES2, GBM and KMS |
| Alcatel dashboard | Shared J36 UI triangles and glyph atlas through the same Adreno worker |
| Alcatel fallback | Native CPU framebuffer, with antialiased spinner edges and cached static background |
| External applications | Existing private Xvfb/XWD software bridge; the dashboard retires GPU ownership while this bridge is active |
| J36 | Existing Lima path, shared full-display splash viewport and source LK/PID1 handoff |

The captured Alcatel GPU is Adreno 306, with a 400 MHz maximum stock operating
point. The mainline board now enables the upstream A306 node. Build-time checks
require the captured chip/register profile and validate the compiled enabled
node, its IOMMU wiring and upstream 19.2/400 MHz operating points. The package
gets only the two A300 command-processor firmware files from authenticated
Debian firmware-qcom-soc packages, retaining their hashes and license notice.
No modem or per-device calibration is substituted by this GPU package.

The dynamically linked worker lives inside the existing verified application
image. The dashboard remains a static ARM binary. The early RAM boot runtime
copies the two verified firmware files to its firmware search directory before
opening a GPU context. The kernel's prepared Microsoft framebuffer remains
visible while this setup runs.

## Native resolution and full-screen clearing

The Alcatel physical scanout is 600 × 1024. Each landscape scene is 1024 × 600;
the vertex shader maps it to the physical panel for either 90° or 270°. It does
not render a 640 × 480 bitmap and enlarge it. The shared facet geometry retains
the diamond's proportions while the background covers every visible pixel.

The GLES worker requests four samples, then two, then a supported zero-sample
configuration if the device cannot supply multisampling. Its diagnostic report
records the actual sample count. The CPU spinner samples coverage at triangle
edges and restores only the animation region after its first full clear.

Both boards' common splash viewport clears the complete queried display.
Stride padding and pixels outside the visible framebuffer are preserved.
Tests cover square-ish, widescreen, portrait, odd-size, padded and offset
framebuffers. The original shared fixed-point facet geometry remains the
source of the J36 artwork.

## Scanout and pacing

`runtime/gpu-render.c` requires an already active native DSI connector and
mode. It creates linear scanout buffers and acknowledges a frame only after
the KMS page-flip completion event. Normal presentation does not change the
panel mode or read rendered pixels back to the CPU. Mesa software renderers
such as llvmpipe and softpipe are rejected by this hardware path.

A completed GPU frame has already waited for the panel's vblank. The UI does
not add the previous fixed frame delay on top of it. The CPU dashboard retains
its 33 ms pacing ceiling; the native CPU spinner has a 16.667 ms ceiling.
These are pacing policies, not measured tablet frame rates.

The worker records the renderer string, actual sample count, completed-frame
count, elapsed average FPS, role and state in:

```sh
cat /run/diagnostics/renderer.json
tail -n 60 /run/diagnostics/boot-splash.log
```

A successful running hardware path reports `freedreno-gbm-kms` and a supported
Adreno/FD renderer. `ready-before-first-frame` means context setup completed;
only `presenting` with completed frames establishes successful presentation.
The report can remain after the last GPU session, so read its role/state and
monotonic timestamp. Application-bridge frames are not GPU frames.

## Ownership and error handling

A display writer lock serializes prepared dashboard/spinner frames. A separate
GPU owner lock prevents two workers from owning scanout simultaneously. The
first dashboard-ready marker requests release of the spinner after the CPU
backing framebuffer has been prepared; it is not itself proof of GPU release.
The release marker and child exit outcome determine when target touches and
landscape transactions can proceed.

On normal exit, the worker restores the prepared fb0 using a completed page
flip. Emergency mode restoration is reserved for a failed restore flip. The
single cleanup event deadline is 1.5 seconds, and the Rust owner gives the
worker a longer bounded retirement interval. Polling remains active during a
rotation transaction; the input basis changes after confirmed display release
and the new frame commit.

If both restoration methods fail, CLOSEFB preserves active/pending framebuffer
references without deliberately disabling the display. This API is checked
before the first presentation. Exit status 3 means restoration is unconfirmed;
it must not be interpreted as a successful CPU fallback or coordinate change.
Unexpected failure of CLOSEFB is reported as `preservation-failed`; no guarantee
of retained pixels is made for a broken DRM interface. No unbounded keeper
process is created.

## White-flash boundary

The kernel's first fbdev image is the native Microsoft artwork, prepared before
its first commit. The board-specific takeover guard turns off the bound panel
backlight before MDP clock/timing/IOMMU changes and DSI reset. Both retained and
cold panel paths require two observed frame boundaries before normal backlight
restoration. See
[TAKEOVER_R22_3.md](device/alcatel-9006w/mainline/TAKEOVER_R22_3.md).

This prevents the identified Linux takeover sequence from deliberately exposing
an illuminated uninitialized frame. A brief dark interval is possible because
the current upstream driver performs a cold controller takeover. A flash
produced by OEM code before Linux begins is outside this kernel guard. The
Alcatel OEM aboot image has not been replaced or patched here.

## Validation boundary

The current source has host tests, an actual ARM renderer compile, a full
Alcatel kernel/DT/link build, and shared J36 LK/PID1 builds. The final combined
receipt is [VALIDATION_R22_3.json](VALIDATION_R22_3.json). Unit fixtures exercise
actual production cleanup functions and GLSL coordinate transforms, including
late events, failed restores and CLOSEFB errors. They do not measure physical
Adreno performance, panel illumination, battery behavior or touch accuracy.

The earlier runtime log showed only one CPU brought online after an SCM SMP
failure. This update does not claim to repair that separate CPU bring-up issue.
The new direct GPU path removes CPU scaling/readback from dashboard/spinner
presentation, while application performance still depends on the software
bridge and the available CPU.
