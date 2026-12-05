# J36 Ultra minimal runtime

- Dedicated ARMv7 Linux kernel and board support for MT6592 J36 Ultra.
- Stock-LK boot image with static Rust USB initialization and no distribution rootfs.
- 4 MiB USB image with a controller-driven Rust 3D game library.
- 19 MiB Mali USB image with Mesa 24.3.4 Lima, EGL, GBM and GLES2, with CPU fallback.
- Both images build successfully and pass filesystem and checksum validation.
- Removed legacy Rockchip device builds, Debian image assembly, and Qt dashboard.
- Extracted MVII deployment tools into the independent `tools/` Go module.
- Hardware boot and GPU acceleration remain to be tested on the physical device.
