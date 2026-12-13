# Legacy Diamond host-side component OTA (v1)

For current firmware, see [Diamond updates](../../docs/updates.md) for signed
split packages, the Wi-Fi notification and installation before dashboard startup.

The first delivery path runs on the Mac/Linux host. A static HTTPS site
publishes authenticated metadata and content-addressed images. The existing
USB recovery transports install them. This legacy flow selects complete
components. The boot component is an Android-format boot image with the
kernel, device tree where applicable, and ramdisk together.

| Board | Update units | Physical verification |
| --- | --- | --- |
| J36 Ultra | Boot and apps images; release only independently compatible artifacts | OTA skips the pre-write resume comparison; final storage readback still verifies the completed writes |
| Alcatel Pixi 7 | Boot and sealed apps are a matched pair; boot pins the apps verity root and layout | GPT and model checks remain mandatory. Use programmer-computed SHA-256 where supported, otherwise verify by streamed image readback. A mismatched digest or uncertain transport stops rather than weakening checks. |

The Pixi 7 installer keeps a verified cache so a matching blob doesn't have
to download again, even if it is part of a changed pair. It verifies both
plans before opening USB, writes apps then boot, and does not reboot between
them. The hardware does not provide an atomic A/B slot switch. Keep a known
good recovery package and use a stable USB/power connection. If interrupted
or if firmware was written outside this workflow, do not reuse a receipt as
proof of state: re-establish the baseline with an appropriate full recovery.

## Feed contract

Mount the feed root at `https://cybertwip.com/ota/diamond/v1/`.

- `<channel>/<board>/latest.json` is exact UTF-8 JSON, at most 64 KiB.
- `<channel>/<board>/latest.json.sig` is a *binary detached* RSA PKCS#1
  v1.5/SHA-256 signature over the exact JSON bytes. Distribute the release
  public key (PEM) independently; never publish the signing private key.
- The JSON keys are `schema` (integer 1), `board`, `channel`, `sequence`
  (strictly increasing positive integer), and `components`. Each entry has
  `id`, `version`, `size` in bytes, `sha256` (lowercase hex), and `path` exactly
  `blobs/<sha256>`. Supported IDs: `kernel`, `apps`, `flash-metadata`.
- Keep the desired current entries in subsequent manifests, even when the
  referenced bytes already exist. Publish immutable blobs before switching
  the manifest/signature pair together. Do not rewrite blob content or
  reuse a sequence number. Send the two release files without CDN caching
  or content transformations. An inconsistent pair fails signature checks.
- The signed `flash-metadata` blob contains a ZIP of exactly `release.json`,
  `SHA256SUMS`, and the native loader (`MVIIFlash.bin` or
  `prog_firehose.mbn`). These three files come from the **same successful
  native build** as the image receipts. Do not add splash, GPT, userdata or
  calibration updates to the OTA feed. Pixi 7 online distribution requires
  the portable model package, not a device-specific capture.
- If a signed release omits `flash-metadata`, an operator may provide an
  independently trusted matching native package with `--package`; its
  selected image receipts still must match the signed feed.

## Host workflow

Rebuild the host flasher after switching to this feature branch
(`make tools`), then check the plan, without attaching USB:

```sh
./flash j36-ultra ota --key diamond-release-public.pem
./flash j36-ultra ota --key diamond-release-public.pem --preflight
```

Use `--feed-dir /path/to/v1` to validate or flash a copied signed feed offline.
A plan normally compares against `--installed path/to/latest.json` and the
adjacent `.sig`. Use only the receipt from the same physical device and same
channel. It is host-side evidence of a completed prior flash, not a live
device attestation. Without one, the planner reports all offered components.
The client rejects older sequences and same-sequence substitutions when an
installed receipt is supplied.

An actual install requires `--apply`, a new `--receipt` directory, and either
a known `--installed` receipt or explicit `--bootstrap`. Only after all
selected components verify does it write the new receipt. Use `--device`
where the native transport supports pinned selection and only connect the
intended unit. The CLI never automatically reboots a paired update.

```sh
./flash j36-ultra ota --key diamond-release-public.pem \
  --installed receipts/j36-device-1/current/latest.json \
  --apply --receipt receipts/j36-device-1/next
```

Source tests cover signature failures, replay, content hash/length, signed
offline staging, component selection, partition preflight, and simulated
flash verification. These are not hardware validation. The Pixi SHA-256
command is implemented using the Firehose format from
[Qualcomm QDL](https://github.com/qualcomm/qdl/blob/master/src/firehose.c);
actual support by the bundled programmer must be tested on hardware.
