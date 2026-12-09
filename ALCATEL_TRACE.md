# Historical r16 retained-RAM attempt

The current workflow is [ALCATEL_EMMC_LOGS.md](ALCATEL_EMMC_LOGS.md) in the
single r20 archive. The attempt below returned an address echo but no kernel
bytes. It is retained as history, not the current build/flash instructions.

---

# Alcatel r16 trace update: four steps, host tools only

This cumulative source ZIP adds failure-progress reporting to the existing
fixed Alcatel kernel-log read. It does not change the kernel, DT, BusyBox,
apps runtime or normal flash commands. The normal Alcatel image build remains
revision r16. Keep the image already installed for this diagnostic attempt.

The latest supplied capture has exactly one `cpuidle.off=1`. Its kernel and
QCDT match the preceding Mac build, and its Android boot checksum validates.
It therefore contains the intended r16 idle policy. Its meaningful boot-image
hash is `ca1f9fb2db6311b5f40af9cac01612b17f98e070d864fe590096bdd282b2ca00`,
which differs from the earlier local-file hash `a99f4b...3082ee`. We do not
claim that it is that exact earlier file or infer corruption from that difference.
The new capture contains no Linux startup messages.

The earlier optional RAM attempt timed out before a complete fingerprint was
saved. The old error discarded whether the loader echoed the address, returned
some data, or omitted the final acknowledgement. This tool update preserves
those progress facts in the same evidence archive, with no extra device read.
It is a diagnostic improvement, not a demonstrated black-screen fix.

## 1. Extract the one cumulative ZIP

Run in Mac Terminal:

```sh
mkdir -p "$HOME/Projects/diamond-r16-trace1"
unzip -q "$HOME/Downloads/Diamond_Dual_Board_r16_trace1.zip" -d "$HOME/Projects/diamond-r16-trace1"
cd "$HOME/Projects/diamond-r16-trace1/Diamond"
export ALCATEL_INPUT_DIR="$HOME/Projects/Diamond/firmware/alcatel-9006w"
```

The exported directory must contain the original validated stock capture.
Adjust that path only if the earlier checkout moved. This complete ZIP contains
the cumulative sources; no earlier ZIP needs overlaying.

## 2. Rebuild only the native host tools

```sh
make tools
```

This does not build or flash a kernel or apps image. The existing Mac Go,
pkg-config and libusb setup is used. No Multipass run is needed for this target.

## 3. Enter a fresh hardware EDL session

Use the working hardware route on the Alcatel, then check:

```sh
./flash list alcatel-pixi7
```

Expect its Qualcomm `05c6:9008` interface. If possible, enter EDL after the failed
boot without removing power. EDL entry itself may still clear DDR; retained
memory and log freshness are not guaranteed. Connect only this EDL device, or
pass its exact current `--device` ID to the capture command below.

## 4. Collect and attach the newly printed evidence ZIP

```sh
python3 device/alcatel-9006w/collect-boot-evidence.py --kernel-log
```

The command performs the same validated storage reads and fixed diagnostic
attempt as r16. It checks the installed kernel hash, then a code fingerprint
and static metadata before any larger log arrays. The update adds no device
command, read or retry. Existing fixed sizes, identity checks and time limits
remain in force; collection does not write storage or request a reboot.

If the first range fails, its error now records address-echo and ACK state,
decoded/requested bytes, completed XML documents, transport bytes received and
pending framing bytes. A pending prefix is hex-encoded and limited to 64 bytes.
Partial data still fails the range; it is never treated as a valid fingerprint.
The Python helper stores this error in `kernel-log-result.json` and its main
manifest while preserving the completed storage evidence.

The XML counts describe completed framed documents, including documents that
are subsequently rejected; they do not mean accepted valid messages. The hex
prefix shows the unconsumed buffer at failure after existing padding/framing
handling, rather than necessarily the first bytes received from USB.

Attach the single **new** `evidence.zip` whose path this run prints under:

```text
build/diagnostics/alcatel-pixi7/<timestamp-random>/evidence.zip
```

Attach it even if the retained log is unavailable. If the overall storage
capture fails, paste the error instead; partial output is preserved. Ctrl+C
interrupts the operation. A complete log can show a failed startup stage;
progress-only errors can show whether a response began, address/data arrived,
or the final ACK was missing. They do not establish that the RAM diagnostic
path is inherently unusable. Neither outcome alone proves physical boot success.

The normal source build/flash instructions remain in [ALCATEL_UPDATE.md](ALCATEL_UPDATE.md).
They are not needed to perform these four diagnostic steps. J36 is preserved.
