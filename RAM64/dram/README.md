# RAM64 for J36 Ultra

These two images are alternative bootable workers for Diamond's **1 GiB MT6592 J36 Ultra** profile. Each goes in `BOOTIMG`. Flashing one replaces the other. Both keep the board's existing DRAM initialization, timing and refresh settings. The 16× feature runs in software.

| File in `build/package/ram64/j36-ultra/` | Purpose |
| --- | --- |
| `ram64.img` | Standard Diamond USB worker with 1,011.875 MiB of mapped DRAM, including solver scratch |
| `dram.img` | Adaptive solver with a 15.763671875 GiB logical window for compressible data and a 3 MiB compatibility window for older USB clients |

Each image has a matching `.img.sha256` file. Keep it beside the image. **RAM contents are volatile.** Power loss and reboot discard them.

## Build and check

The worker and host sources are part of Diamond. The build uses Python 3, GNU Make and the Arm GNU bare-metal toolchain. Offline tests also need a native C compiler, QEMU's `qemu-system-arm` and the Diamond flash tool.

```sh
cd ~/Projects/Diamond
make dram
make test-dram
```

Set `CROSS_COMPILE` to override the default `arm-none-eabi-` prefix. Diamond keeps these images and checksums in its `build/package/ram64/j36-ultra/` directory and intermediates in `build/stage/`. The build checks the J36 component headers, ARM entry, worker digest, physical map and control panel before publishing the pair.

## Flash one worker

First check the plan from the Diamond checkout. Each command requires an explicit `--image` path. These checks do not open a device.

```sh
cd ~/Projects/Diamond
./flash j36-ultra dram --image ~/Projects/Diamond/build/package/ram64/j36-ultra/dram.img --yes --reboot --dry-run
./flash j36-ultra ram64 --image ~/Projects/Diamond/build/package/ram64/j36-ultra/ram64.img --yes --reboot --dry-run
```

Confirm the board is the supported 1 GiB model, keep it on stable power and retain a known-good boot image. With one J36 connected as directed by Diamond, use this command for Hyper Memory.

```sh
./flash j36-ultra dram --image ~/Projects/Diamond/build/package/ram64/j36-ultra/dram.img --yes --reboot
```

To return to the standard RAM64 worker, use the following command instead.

```sh
./flash j36-ultra ram64 --image ~/Projects/Diamond/build/package/ram64/j36-ultra/ram64.img --yes --reboot
```

The commands use Diamond's bundled MVII programmer. They verify the image after writing and reboot only after successful verification. Omit `--yes` for interactive confirmation or `--reboot` to leave the board stopped. Diamond reads the checksum beside the selected file. These two commands reject `--package` and an image tagged for the other worker.

**USB auto-start requires the matching RAM64 LK.** Neither command changes UBOOT or the preloader. If the board still has a different LK, see the J36 pairing instructions in `Diamond/RAM64/README.md` before changing the loader. Hold **B** before the diamond appears and through USB enumeration to skip the panel and Wi-Fi for one boot. Restoring a full Diamond OS boot image requires its own known-good board package.

## Prefer Wi-Fi in Conquest

Flashing replaces the boot image's saved settings. After flashing, enable **Start LAN** in Conquest on a trusted network. Open **Wi-Fi** on the J36, join that network and wait for **Conquest online**. New profiles use **Auto**. With revision 1.04, Auto uses a configured OTG data host and avoids starting the radio on the same supply. A manual join overrides this for the current boot. Choose **Interface → Wi-Fi** for wireless-only jobs. Previously saved wireless-only selections stay in effect.

Both images use the panel and USB driver from Diamond. Rescan waits for stable input and a settled USB data link before it tears down the old association and starts a passive scan. A saved network retries after 3 seconds, then 10 seconds, then every 30 seconds. **Scan unavailable** indicates a scan error. **Connection failed** indicates a join failure. **DHCP retry** indicates the board is waiting for an address. If the board restarts, see the [reconnection checks](#if-a-j36-worker-keeps-reconnecting) below.

| J36 interface | Job routing |
| --- | --- |
| **Wi-Fi** | Wireless only. USB jobs stay blocked even while Wi-Fi reconnects. |
| **Auto** | USB when a host is configured. Tries the saved Wi-Fi profile after three seconds without a configured USB host. |
| **USB Bridge** | Stops Wi-Fi and enables USB compute and page operations. |

For LAN operation on a J36 that restarts with OTG alone through a hub, use the stable DC USB input and leave OTG disconnected. **USB 18** means the board is waiting for stable OTG input. Compute starts after five input samples of at least 4.6 V spaced 125 ms apart. Bulk work pauses if the measured input falls below 4.4 V or a sample fails. This guard cannot catch every transient or detect how much current the hub can provide. Conquest keeps the wired J36 serial session open between jobs and checks idle workers with a single HELLO.

In wireless mode the board keeps USB power negotiation active and discards USB job data. When a J36 is online over Wi-Fi, Conquest stops reopening a J36 serial port after it fails the handshake. It probes a silent port again after 30 seconds, when the wireless sessions change or when the port disappears and returns. Other responsive wired boards stay available. After updating Conquest, quit the old process completely and relaunch the new app. Look for **Adaptive scratch** on the J36 card. Older Hyper Memory firmware still reports 3 MiB.

With the updated app and `dram.img`, Wi-Fi keeps up to 1,024 recent operands and results in a private, compressed directory. Each entry holds at most 4,096 FP32 values, giving a 16 MiB logical cache at full tile size. Conquest checks for an exact byte match and can send a reference to an acknowledged entry. The J36 expands it before computing. The card counts reused operands. If the pool is tight, the board can decline to cache a tile and Conquest sends the data inline next time. Disconnecting releases the cache.

The original Wi-Fi job limits still apply to each transmitted tile. Matrix multiplication, addition and multiplication are supported. The network cannot read USB pages or address physical RAM. Older Conquest versions continue sending inline tiles. Use USB Bridge for resident tensor operations and page transfers.

For Q8 key scaling, both images advertise `scale=1`. Conquest sends one FP32 multiplier per 16 values when all 16 multipliers match exactly. A 512-value multiply takes 2,200 request bytes and 2,056 reply bytes, excluding transport headers. Older workers accept the full inline multiply. Neither format advances the compressed directory. **Last tile payload** measures request and reply bits divided by elapsed time for that exchange, including computation and network latency.

### If a J36 worker keeps reconnecting

Both boot images use Diamond's J36 power loop. CPU0 keeps checking the power hold while USB clocks are gated and between received network frames. A missing charger signal gets another check after 100 ms. Radio teardown and restart wait for stable power. These changes leave charging limits and DRAM timings unchanged.

Use the updated Conquest app with the existing adaptive `dram.img`. Conquest allows 280 ms for an inference job. A **late tile** means the caller can continue locally while Conquest waits up to three seconds from dispatch for the J36 reply. During this interval the board stays connected and skips new assignments. Conquest validates the late reply and synchronizes the tile cache before assigning more work. A closed connection, invalid reply or expired link timeout still ends the session. A new worker number indicates a reconnect.

### If the boot logo appears again

The current images support power monitoring over Wi-Fi. When both ends support it, the usual two-second heartbeat reports worker uptime, sampled charger input, minimum positive reading, readings below 4.4 V, conversion errors, power-service errors, missing input and RTC hold restorations. It uses the measurements already made by the radio and power checks. USB control traffic remains responsive without restarting fast polling while wireless compute is selected.

The worker pool shows live workers only. Conquest logs a J36 leaving LAN with its most recent uptime, input voltage and minimum reading when available. Compare the log with the live card after reconnecting. Continuing uptime suggests a network reconnect. A low uptime can indicate a reboot or a wrap of the millisecond counter after about 49.7 days. Voltage readings can miss short dips. They cannot establish the cause of a reset.

On macOS, the following read-only command shows recent enumerations. The MediaTek preloader followed by RAM64 on the same port confirms the board went through its boot sequence. Repeated RAM64 entries alone can also occur on USB link resets.

```sh
/usr/bin/log show --last 1h --style compact --info --predicate 'process == "kernel" AND eventMessage CONTAINS "enumerated" AND (eventMessage CONTAINS "RAM64" OR eventMessage CONTAINS "MT65xx Preloader")'
```

If USB is disconnecting or the board is restarting, leave the firmware alone until the connection is stable. Try a known-good cable directly on a different port, changing one thing at a time. Replacing a boot image resets the saved Wi-Fi settings.

## Use Hyper Memory over USB

Select **Interface → USB Bridge** and close Conquest and other programs using the board's serial port. From `~/Projects/Diamond`, inspect the counters once or monitor them. The client selects a single RAM64 device. You can give it a specific serial path with `--port`.

```sh
python3 RAM64/dram/hyper.py info
python3 RAM64/dram/hyper.py --watch
python3 RAM64/dram/hyper.py --json info
```

For a page test, choose a disposable page. The following example overwrites the final page, verifies it, saves a copy and releases it. The input must be exactly 16,384 bytes. The read command only creates a new file.

```sh
python3 -c 'with open("page.bin", "xb") as f: f.write(bytes(range(256))*64)'
python3 RAM64/dram/hyper.py write 1033087 page.bin
python3 RAM64/dram/hyper.py read 1033087 copy.bin
cmp page.bin copy.bin
python3 RAM64/dram/hyper.py trim 1033087 1
```

The standard Diamond Python `ram64.Memory([node])` interface supports arbitrary word-aligned transfers. The existing `SAVE` and `LOAD` operations carry data through scratch. The host's `storage` field reports the virtual window. No eMMC file or host swap backs that window. `hyper_info` (opcode 15) returns the counters decoded in [hyper.py](hyper.py). `hyper_trim` (opcode 16) releases whole pages using word offset `b` and word count `n`. A trimmed page reads as zeros. Trimming does not securely erase physical memory.

## Solve directly on resident matrices

Use `python3 RAM64/dram/hyper.py solve OP A B OUT M N [K]` in USB Bridge mode. All three offsets count **FP32 words** from the beginning of the logical store. The output must be disjoint from both inputs. For unary operations pass zero for B. The following example overwrites and then trims the first three pages. It multiplies two 2 × 2 matrices and feeds their result directly into ReLU.

```sh
python3 -c 'import struct; open("matrices.bin","xb").write(struct.pack("<8f",1,2,3,4,5,6,7,8).ljust(16384,bytes(1)))'
python3 RAM64/dram/hyper.py write 0 matrices.bin
python3 RAM64/dram/hyper.py solve matmul 0 4 4096 2 2 2
python3 RAM64/dram/hyper.py solve relu 4096 0 8192 2 2
python3 RAM64/dram/hyper.py read 2 result.bin
python3 -c 'import struct; print(struct.unpack("<4f",open("result.bin","rb").read(16)))'
python3 RAM64/dram/hyper.py trim 0 3
```

Expect `(19.0, 22.0, 43.0, 50.0)`. Opcodes 18–26 cover `matmul`, `add`, `mul`, `relu`, `softmax`, `rmsnorm`, `silu`, `layernorm` and `gelu`. The Python API is `hyper.solve(node, op, a, b, out, m, n, k=0)`. It splits larger row counts across requests. N and K each have a maximum of 4,096. For matrix multiplication, the K × N right operand must fit in 1,048,576 words. Each request handles up to 1,048,576 words per tensor and 16,777,216 multiply-accumulates. These bounds keep individual commands finite and allow up to 12 MiB of active scratch per request.

The worker borrows space from the unused end of the last physical bank, expands input pages, runs the available CPU lanes and stores compressed results. It can split work into smaller row or column groups and use a 48 KiB buffer inside the metadata reservation when the pool is fragmented or nearly full. Every command releases its workspace, including on failure. Each request pins the prior output until success, so replacing an existing tensor can temporarily need space for both versions. A failed request rolls back its own output. Earlier successful requests remain committed.

`hyper_stats` (opcode 17) reports active, last and peak workspace bytes, completed commands, compute tiles, small-buffer uses and Wi-Fi hits. Commands run serially so active bytes should read zero after a job. The original `scratch_bytes` field still measures the direct USB compatibility window.

## How much fits

The logical limit is `16 × (1,061,027,840 − 3,145,728) = 16,926,113,792 bytes`, or 1,033,088 logical pages. All-zero pages consume no payload. Each other page uses lossless word-based compression with a raw fallback. Identical pages share a copy after a full equality check. Modifying one leaves its other references intact.

The firmware reserves 3 MiB for legacy USB transfers and math, 6 MiB for metadata and buffers, and 33 KiB to stage replacements. About 1,002.84 MiB remain for 512-byte allocation slots and temporary workspace. Unique, incompressible pages fit about **972.45 MiB** after slot overhead. The remaining logical addresses can be used only if enough data compresses, repeats or stays zero.

A failed `SAVE` returns `Hyper Memory full` without changing the prior contents of either page in that request. Larger host writes consist of multiple requests. Earlier successful chunks remain committed. Read the live backing usage to decide when to trim.

## Test coverage

The native test writes and reads back the full logical window using distinct pages with long repeated runs. That test uses 528,941,056 bytes of allocated slots plus metadata. A constrained allocator test checks failed writes, reference counts, forced hash collisions and randomized partial updates. The ARM tests load the actual image payloads in QEMU through Diamond's diagnostic mailbox and exercise high offsets, all bank gaps, the last physical slot, solver isolation and malformed ranges. The flash tests use offline plans only.

Hardware boot, USB enumeration, the physical DRAM layout and sustained operation still need validation on the target board.
