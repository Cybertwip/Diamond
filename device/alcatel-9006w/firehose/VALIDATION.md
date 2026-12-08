# Alcatel Pixi2-7TMO programmer validation

The public `PIXI2-7TMO_NPRG.bin` is a cryptographically intact, signed ELF32 ARM
programmer. Its signed hardware identity and its root certificate match a public
EDL report for **Alcatel 9006W-2ATBUS1**. This is substantially stronger evidence
than matching only the MSM8916 chipset or trusting the collection's folder name.
The file has not been executed on the user's physical unit.

## Artifact

This bundle calls the file `prog_firehose.mbn` for the documented command line.
It is byte-for-byte identical to the original `.bin`; no conversion or patching
was performed.

- Repository: https://github.com/programmer-collection/alcatel
- Pinned commit: `16dec5ec2bac1900f4c410d2e7c72a2df8945759`
- Path: `Pixi2-7TMO/PIXI2-7TMO_NPRG.bin`
- Size: 104,004 bytes
- SHA-256: `9da07dbe925d832a93a9aae02b7a3f1837adce443f8af4833d38d65c606c74c4`
- The binary contains the Firehose configure/program/patch/read/rawmode XML
  vocabulary and reports `Version: L8916_0.0.3` and eMMC support.

## Independent device evidence

The April 17, 2018 firmware-dump report at
https://forum.gsmhosting.com/vbb/f826/report-bugs-issues-nck-box-dongle-premium-v2-here-1331248-print/index82.html
identifies the model as 9006W-2ATBUS1, MSM8916, 32-bit, with:

- Logged hardware ID: `15004200E1507000`.
- Root certificate hash: `56B7CE50C89798F11269C4C036176ACB33E49EB64ABB9A168EBA81D19C0572B7`.
- A loader starts and reads the device's partition information.

The candidate's attestation certificate contains HW_ID `007050E100420015`,
OEM_ID `0042`, MODEL_ID `0015`, SW_ID `0000000000000003` and the organization
`TCL for pixi2_7 TMO`. Reversing the logged hardware-ID byte display produces
exactly the signed hardware ID. The SHA-256 of the candidate's root DER
certificate exactly matches the hash in the independent device report.

The collection README describes this folder as "9007w". That label conflicts
with the embedded identities and the independent 9006W report; it was not used
as proof of compatibility.

## Cryptographic checks performed

| Check | Result |
| --- | --- |
| Attestation certificate at `0x1188`, 1,239 DER bytes | Signature verified against intermediate |
| Intermediate certificate at `0x165f`, 1,078 DER bytes | Signature verified against root |
| Root certificate at `0x1a95`, 1,087 DER bytes | Self-signature verified; expected SHA-256 matches |
| ELF and program-header segment | SHA-256 matches the signed hash table |
| Executable load segment | SHA-256 matches the signed hash table |
| Hash-segment self-entry | Required zero digest verified |
| Image hash-segment RSA signature | Verified using the signed SW_ID/HW_ID and Qualcomm's legacy SHA-256 construction |

The MBN v3 hash header begins at `0x1000`. Its signed region is 136 bytes
(40-byte header plus three 32-byte hash entries); the 256-byte signature begins
at `0x1088`. The signature was checked against the complete expected RSA
encoded message, including padding, not just compared against a trailing digest.
The method follows Qualcomm's primary technical overview, *Secure Boot and
Image Authentication*, 2016 technical overview (PDF dated 11.30.16 in its URL), pages 11-13:
https://www.qualcomm.com/content/dam/qcomm-martech/dm-assets/documents/secure-boot-image-authentication_11.30.16.pdf

`verify_loader.py` reproduces these read-only checks and writes the complete
machine-readable result in `evidence.json`. It needs Python and the
`cryptography` package. It neither changes the loader nor contacts hardware.

## Partition descriptors

No measured sector table, GPT binary, rawprogram0.xml or patch0.xml was found in
the programmer collection or the examined 9006W root-guide repository.
The root guide at https://github.com/thehinduhustler/alcatel-9006w-root-guide
(commit `5d3ad66dea36c9d1029a0f2b0ace4e79a13c02d5`) publishes by-name fstab entries
and checksums, while expressly omitting its 33-partition backup. Those names,
checksums and partition sizes cannot supply missing start sectors.

To establish compatibility with the user's unit, compare that unit's Sahara
hardware identity and root certificate hash to the values above, and confirm
the exact 9006W model/storage variant. Storage initialization and successful
read-only GPT acquisition are still hardware checks. Any generated write XML
must come from that measured GPT and actual selected image files, preserving
device-specific calibration and identity data unless their restoration was
explicitly requested. A generic patch0.xml cannot establish missing geometry.
