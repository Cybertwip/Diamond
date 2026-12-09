# Microsoft splash research and implementation

The custom artwork uses the four-color Microsoft mark and a white Microsoft
wordmark on black. It is generated artwork for this Diamond build; it is not a
Microsoft OEM signature or a claim that the system runs Windows.

## Alcatel: dedicated OEM splash partition

The user's captured GPT identifies `splash` at sector **4,915,200**, length
**16,384 sectors of 512 bytes** (8 MiB). The captured, unmodified `aboot.bin` is
1 MiB with SHA-256
`e6c9f7d46e9202279e6086c65109037a4132537423ec7c62021432a4c9639d79`.

Inspection of that loader establishes the actual format:

| Field | Required format |
|---|---|
| Header | 512 bytes, `SPLASH!!` at byte zero |
| Width/height | 600 and 1024, little-endian 32-bit fields |
| Payload | Tightly packed BGR888, 24 bits per pixel |
| Payload offset | 512 bytes |
| Image length | 1,843,712 bytes including header |
| Compression | None; this loader does not decode RLE24 |

The subsequently supplied **evidence(9).zip** contains the full original
partition. Its SHA-256 is
`44283aeacbeab7a3b0e85fc19440b8da8fbb4066b7ed385fe27fc83801329c47`.
The real header is exactly `SPLASH!!`, 600×1024, followed by zero header
metadata. Decoding its payload produces the upright portrait Alcatel Pixi 7
logo and “Powered by Android” screen. All 6,544,896 bytes after the raw image
are zero in this capture; the updater still preserves the entire tail.
This validates the captured format offline, not the replacement's appearance
on hardware. See `device/alcatel-9006w/mainline/splash-evidence-r22.json`.

The loader's MMC path reads the header, requires dimensions matching its
framebuffer and copies the sector-aligned pixel bytes directly into it. Its
HX8279A and HX8279A-TXD configurations agree on geometry and depth. Linux's
later 32-bit framebuffer is not evidence for the earlier splash pixel depth.

The research profile records the captured-binary function addresses and
register-format observations in `device/alcatel-9006w/splash.py`. The related
CAF/Little Kernel sources explain the structures and display setup:

- [CAF-derived aboot implementation](https://github.com/msm8916-mainline/lk2nd/blob/f991546f23c0faa9e65e6e56bd9bf4d8a7503528/app/aboot/aboot.c)
- [CAF-derived MDP5 display implementation](https://github.com/msm8916-mainline/lk2nd/blob/f991546f23c0faa9e65e6e56bd9bf4d8a7503528/platform/msm_shared/mdp5.c)
- [Qualcomm logo generator](https://git.codelinaro.org/clo/la/device/qcom/common/-/raw/LA.VENDOR.14.3.0.r1-11500-lanai.0/display/logo/logo_gen.py)

The newer generator corroborates BGR order only. Its compressed options and
other prefix formats must not be applied to this old raw-only OEM reader.
Replacing Android's boot animation would not replace this first splash.

The normal build packs `splash.img`. The separate `./flash alcatel-pixi7 splash`
action verifies both live GPT copies and the exact inspected `aboot` digest,
backs up all 8 MiB of the original splash partition, validates the actual saved
header, writes only the new image
prefix and verifies its readback. The rest of the splash partition is retained.
No `aboot`, bootloader signature, partition table or modem/NV data is modified.

The artwork starts in 1024×600 logical landscape and is rotated clockwise into
600×1024 native memory order. That is an explicit rendering choice. The physical
landscape side of the OEM display has not yet been observed with this artwork;
the report records it as unverified rather than inferring it from Linux's
separate orientation code.

## Alcatel kernel and userspace handoff (r22.1)

The rebuilt kernel disables `CONFIG_FRAMEBUFFER_CONSOLE` while retaining
printk, the persistent logger, and the independent USB shell. Its board-gated
MSM fbdev path fills the first native scanout with the identical Microsoft
asset before framebuffer registration and the initial modeset. The measured
2,432-byte stride is respected; padding is untouched. No OEM framebuffer
address is mapped and no background kernel painter runs.

The early `dashboard --boot-splash` process starts before apps verification.
It prepares a complete Diamond frame before presenting it. The main dashboard
publishes `/run/mixos-ui-ready` under the shared display lock after its first
successful commit. The spinner checks the marker under that same lock, so it
cannot overwrite the completed dashboard. The physical panel-reset interval
between OEM and DRM still requires hardware observation.

## J36: source LK and Linux handoff

The normal J36 boot path renders through
`device/j36-ultra/rust/src/boot_splash.rs` and the shared C renderer under
`device/j36-ultra/linux/`. `MVII/lk/logo.jpg` was used by a decode unit test,
so replacing that JPEG alone would not change normal boot.

The 640×480 Microsoft artwork is encoded without color quantization into a
bounded palette/row stream, reused by the source LK and kernel/decompressor.
The r22.1 userspace renderer is a live Diamond spinner, with an explicit separate
LK branding entry point. PID1 prepares the complete first frame and native
pixel conversion before releasing the kernel splash. Readiness publication
and frame presentation use the same lock through dashboard handoff.
Status/error captions, progress indication, charging view
and boot-key prompts remain functional. The bitmap changes no panel timing,
scanout address or PMIC setting.

`mixos-lk.img` is the preloader-loadable image for the UBOOT slot. The optional
`./flash j36-ultra splash` command requires a live named PMT that confirms its
expected location and size. The reference scatter address alone is insufficient.
The command saves the full original 2 MiB partition first. If PMT proof is
unavailable, it stops without writing; the updated `boot.img` still carries
the Linux splash and boot-key fallback. The new source LK does not alter ROM
or any splash that might be drawn before LK executes.

## Reproducible assets and inspection

All source artwork, converted previews, the conversion script and provenance
are under `device/common/splash/`. `assets.json` records their byte sizes and
SHA-256 values, including decompressed pixel hashes. The original imagegen
master is retained; aspect ratio is preserved with black letterboxing. Normal
board builds consume the checked generated assets without needing Pillow.

To regenerate the assets after deliberately editing the master, use the
included `generate.py` with a Python environment containing Pillow. Rebuild
the board afterward so its package hashes and splash reports are regenerated.

The offline Alcatel packer can inspect an image or an original full backup:

```sh
python3 device/alcatel-9006w/splash.py inspect \
  build/package/arm/alcatel-pixi7/splash.img
```

It can also pack an exact logical-landscape PNG into a new, separate file:

```sh
python3 device/alcatel-9006w/splash.py pack \
  device/common/splash/alcatel-landscape.png --rotation cw \
  --output microsoft-splash-preview.img
```

The latter command requires Pillow and refuses to overwrite an existing file.
It does not access USB or flash a partition. The normal board builder produces
the image included in the release manifest; do not substitute an unrecorded
preview file into a published package.

Physical appearance, preferred landscape side and mode-entry behavior remain
device tests. Retain the first original backup before changing either board's
splash.
