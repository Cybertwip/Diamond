# Pixi 7 splash handoff

The OEM 9006W bootloader displays a static splash. Linux then replaces the
MDSS/MDP5/DSI and IOMMU state. Until those drivers can safely adopt the
existing running scanout, the protected interval cannot be assumed to be
zero. The backlight guard still darkens the panel before ownership changes
and only releases it after the board observes two fresh vblanks. Removing
that guard could show a white or invalid frame.

This change prepares the kernel's matching Microsoft image before the
guard dims the old scanout, so allocation and decoding are no longer on
the normal dark path. The first kernel-owned scanout uses the completed
image, not the bootloader's memory. Once the native MSM framebuffer can be
confirmed lit and there are no active VT display writers, the early CPU
spinner updates the already displayed buffer in place instead of requesting
a new fbdev modeset on every frame. Unknown, unlit or incompatible scanouts
keep the original commit path. The dashboard still takes ownership through
the existing lock and writes its first full frame.

Host tests cover the production DRM guard running before register/DMA
changes, warm-cache ownership and failure, and committed versus in-place
spinner behavior against private mappings. A physical cold boot is still
required to measure the remaining OEM-to-kernel black interval. Compare the
splash, spinner, and dashboard log markers against that boot; this change
does not modify the OEM bootloader or implement a charging screen there.
