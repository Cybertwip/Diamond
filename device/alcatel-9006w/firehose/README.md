# Alcatel Pixi2-7 TMO Firehose programmer

`prog_firehose.mbn` is an unmodified filename alias of
`Pixi2-7TMO/PIXI2-7TMO_NPRG.bin` from
[programmer-collection/alcatel](https://github.com/programmer-collection/alcatel/blob/16dec5ec2bac1900f4c410d2e7c72a2df8945759/Pixi2-7TMO/PIXI2-7TMO_NPRG.bin).
It is a signed ELF32 ARM programmer, 104,004 bytes.

Its signed hardware ID is `007050E100420015`; its root certificate SHA-256 is
`56b7ce50c89798f11269c4c036176acb33e49eb64abb9a168eba81d19c0572b7`.
Both match an independent [9006W-2ATBUS1 EDL dump report](https://forum.gsmhosting.com/vbb/f826/report-bugs-issues-nck-box-dongle-premium-v2-here-1331248-print/index82.html).
The original collection README labels this folder `9007w`; the embedded signing
identity and independent 9006W report are the evidence for this candidate.
It has not yet been executed on the user's device.

The certificate-chain signatures, executable and header hashes, and the
Qualcomm image signature were verified. See [VALIDATION.md](VALIDATION.md) and
[evidence.json](evidence.json) for the reproducible checks and their limits.
To rerun the checks with Python and the `cryptography` package:

```sh
python3 device/alcatel-9006w/firehose/verify_loader.py \
  device/alcatel-9006w/firehose/prog_firehose.mbn
```

The whole-file SHA-256 is:

```text
9da07dbe925d832a93a9aae02b7a3f1837adce443f8af4833d38d65c606c74c4
```

## Rawprogram and patch XML

The programmer is executable code uploaded to RAM. It does not provide the
device's partition offsets. This directory therefore contains no fabricated
stock `rawprogram0.xml` or `patch0.xml`.

An exact-model [9006W Dump XML package is advertised by Top-GSM](https://top-gsm.ir/product/%D9%81%D8%A7%DB%8C%D9%84-%D9%81%D9%84%D8%B4-alcatel-onetouch-9006w/),
but its download requires payment. [GSMFileShop's matching firmware listing](https://gsmfileshop.com/index.php?a=downloads&b=file&id=102851)
redirects its download to sign-in. Those archives were not obtained or inspected;
their actual XML contents and image compatibility are unverified.

The board's capture and XML helpers read the owner's GPT and stock boot first,
then generate a boot-only `rawprogram0.xml` from the measured partition range.
That update preserves the GPT and requires no `patch0.xml`; omit `-patch`.
A full stock restore needs the complete matching firmware package and all
images referenced by its descriptors.

## Firmware terms

The original repository does not provide a license grant for this proprietary
TCL/Qualcomm firmware binary. Its original notices and terms remain applicable;
it is not relicensed under Diamond's source-code licenses. The provenance and
validation files identify exactly what was obtained and checked.
