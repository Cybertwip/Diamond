# Alcatel display takeover

The initial framebuffer is filled with the native Microsoft artwork before the
first DRM commit. The panel driver adopts a live panel only when its GPIOs and
DCS power-mode reply agree; it still follows the captured reset sequence when
that check fails.

The Linux 6.12 MDP5 path stops the bootloader's timing engines before replacing
the ARM DMA/IOMMU mapping. Its DSI pre-enable path also resets the PHY and DSI
controller before the panel's prepare callback can run. A successful panel
power-mode read therefore does not prove that the original video stream or a
complete new frame is visible. Previously the retained-panel enable path
skipped the frame-boundary check, and the cold-start backlight guard ran too
late to protect the earlier host-controller takeover.

`drm-takeover-backlight.patch` calls the board-specific guard before MDP5
initialization changes clocks, timing engines or IOMMU ownership. The guard
resolves the captured panel's `backlight` phandle and uses the already bound
backlight driver. Missing, disabled, unbound or failing backlight devices stop
the takeover; there are no direct PWM or PMIC register writes. A missing driver
returns probe deferral so the display can be retried after it binds.

Both the adopted-panel and cold-start paths now wait for two observed vblank
boundaries, covering a complete new video frame. DRM core restores illumination
only after the panel enable callback succeeds. A missing CRTC, a timeout or a
failed initialization leaves the guard in place. The first framebuffer's
Microsoft pixels are unchanged, and no later kernel repaint can overwrite the
Diamond spinner or dashboard.

This prevents Linux's controller takeover from deliberately exposing an
uninitialized video interval. Because the driver must stop the previous stream
while replacing its DMA ownership, that transition can briefly darken the
panel. An OEM aboot flash before Linux begins cannot be changed by this kernel
patch. The source changes and simulated ordering tests do not establish a
physically seamless boot; that still needs a device video or display timing
measurement.

Validation uses the production C guard, the complete patched upstream
`mdp5_kms_init`, and the complete production panel driver. The fixtures check
early guard ordering, balanced device/node references, probe deferral, error
paths, exact board gating, and retained-panel frame readiness. The capture
used for wiring and command generation remains stock boot SHA-256
`3ef71674442952d1b7ad1725debec3769406c3edfa9662206b02479d297fce90`.
