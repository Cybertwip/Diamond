# RAM64 handover

Work from `~/Projects/Diamond` for software. The standalone `~/Projects/RAM64` checkout owns the Mega capacitor-bank sketch, KiCad files, connections and pin tables, English and Spanish illustrations and electrical checks. PowerEngine keeps its own bundled copy of the Arduino library and its Space project.

## Build and find each product

Run these targets from the Diamond root. Each works independently. Checks do not upload or flash hardware.

| Product | Build | Verify | Output relative to Diamond |
| --- | --- | --- | --- |
| [RAM64 Arduino library](arduino/RAM64/README.md) | `make arduino` | `make test-arduino` | `build/package/ram64/arduino/RAM64.zip` |
| [Mega simulator and serial panel](mega/README.md) | `make mega` | `make test-mega` | `build/package/ram64/mega/` |
| [HyperRAM launcher](HyperLauncher/README.md) | `make hyper` | `make test-hyper` | `build/package/hyperram/` |
| [J36 Ultra workers](dram/README.md) | `make dram` | `make test-dram` | `build/j36-ultra/{dram,ram64}.img` and matching SHA-256 files |
| [LAN worker apps](README.md) | `make platform PLATFORM=macos` | Build includes package checks | `build/package/ram64/apps/macos/` |

The Mega panel uses Rust and Cargo. On macOS use `make mega PLATFORM="macos windows"` for RAM64.app and RAM64-Windows-x64.zip. Windows needs the GNU x64 Rust target, MinGW-w64, zip and unzip. Build the Linux executable on Linux. The app starts in simulation mode. Select **Simulator → Run** for the offline demo.

HyperRAM builds HyperRAM.app and HyperRAM-macOS.zip on macOS, HyperRAM-Windows.zip and HyperRAM-Linux.zip with Java, and HyperRAM-debug.apk when its Android SDK is installed. Use `PLATFORM=macos`, `windows`, `linux` or `android` to select a single target. The macOS allocator operates on compatible native processes. Windows and Linux clients use the supplied block API. Android exposes the capacity through Intent extras and tests its own pool.

## Arduino development

1. Install the ZIP in Arduino IDE, or compile with Arduino CLI and `--library "$PWD/RAM64/arduino/RAM64"`. Install the `arduino:avr` core. Set `ARDUINO_CLI` to the executable if necessary.
2. Start with **Examples → RAM64 → Exhaustion**. This standalone sketch needs no external wiring. Uploading replaces the existing sketch. Use a spare board, open Serial Monitor at 115200 baud and reset. **SharedHeap** tests ordinary C++ allocation alongside compressed handles.
3. Reserve an arena explicitly. `RAM64_DEFINE_HEAP(512)` once at file scope supplies the AVR malloc family and Arduino new/delete. Use `ram64_alloc(ram64_heap(), bytes)`, `ram64_write` and `ram64_read` for compressed data. Ordinary pointers stay at fixed addresses in the same arena. The [library guide](arduino/RAM64/README.md) covers a separate C++ pool and failure handling.
4. `make test-arduino SANITIZE=1` checks the ZIP, runs host tests with sanitizers and compiles both examples for Uno and Mega. The four builds are under `build/stage/ram64-arduino/`. The real SRAM and stack still limit each sketch.

In Space's AVR simulator the Mega verified 65,536 bytes from a 4,096-byte arena and the Uno verified 8,192 from 512 bytes. The test fills the entire logical allocation with per-page repeating patterns, rejects another allocation and checks every byte. Arbitrary data can exhaust storage earlier. The hardware capacitor bank is independent.

## PowerEngine and Space

The canonical library is `RAM64/arduino/RAM64/`. PowerEngine reads `External/arduino/libraries/RAM64` and bundles the AVR library objects for its offline browser compiler. Rebuild the editor after a library change. The editor's native compiler embeds the library at build time.

```sh
cd ~/Projects/Diamond
make check-arduino
# After intentionally editing the Diamond library, update the PowerEngine copy.
make sync-arduino
make check-arduino
cd ~/Projects/PowerEngineV3/PowerEngine
cmake --build build/Release/stage --target PowerEngine --config Release --parallel 4
(cd Sandbox/Science/Space/plugins/drone/arduino/testdata && go test -count=1 -v -run TestRAM64 .)
node_bin=node
if test -x "$HOME/emsdk/node/24.19.0_64bit/bin/node"; then
  node_bin="$HOME/emsdk/node/24.19.0_64bit/bin/node"
fi
"$node_bin" Sandbox/Science/Space/Technical/web/arduino-test.mjs
```

Override the checkout with `POWERENGINE=/path/to/PowerEngine`. Sync replaces matching library files, refreshes the two web bundles and updates their index. The IDE sketchbook is a separate install. On this Mac it lives in `~/Documents/Arduino/libraries/RAM64`. Update it from the ZIP after library changes.

Restart PowerEngine. Open **Sandbox/Science/Space → Factory Builder → Mechanics → Build → Boards**. Select the Uno or Mega, then open Logic and load a fresh Vision, Motion + Vision, Proximity + Vision or generated sensor array sketch. Compile and run the simulation. Camera sketches store 32-byte frames and generated arrays use a four-byte event history. If a record cannot fit, the history is cleared and the newest record is retried. Existing saved source and HEX are preserved. See Space's `Technical/ARDUINO.md` for wiring, upload and replay tests.

## Launch Ultimate with HyperRAM

Select **2 GB physical** for the tested 32 GB logical limit. The 1.5 GB writable cache accommodates the startup buffers in this configuration. Close the old launcher and start the new one. In the GUI select PowerEngine.app and supply `--game --project` followed by the full absolute project path. The GUI does not expand shell variables. From Terminal use the following command.

```sh
engine="$HOME/Projects/PowerEngineV3/PowerEngine"
launcher="$HOME/Projects/Diamond/build/package/hyperram/HyperRAM.app/Contents/MacOS/HyperRAM"
cd "$engine"
"$launcher" --run 2048 "$engine/build/Release/package/bin/PowerEngine.app" \
  --game --project "$engine/Sandbox/Ultimate" --no-conquest
```

The packaged launcher reached the first guest frame with a temporary save profile and background Conquest disabled. On the test Mac the guest log reported 10.64 seconds to that frame. Before the change, a guest thread stopped during initialization and there was no first frame within 50 seconds. Check for `first rendered guest frame` in the log. This was a startup check. Longer sessions or smaller budgets can still hit a guest fault handler or the physical limit. The four-thread working-set test exercises contiguous allocations and cache reuse. The separate **Exhaustion Test** verifies compressed evictions and restores. HyperRAM does not change the target's signed permissions.

## Update the panel's embedded hardware files

Edit the sketch or wiring assets in the hardware checkout. Regenerate the guides there if needed. Use these commands to publish a matching snapshot to Diamond. The snapshot lets ordinary builds run without the hardware checkout.

```sh
cd ~/Projects/RAM64
python3 -B validation/check_wiring.py
cd ~/Projects/Diamond
python3 -B RAM64/mega/sync_hardware.py ~/Projects/RAM64
python3 -B RAM64/mega/sync_hardware.py ~/Projects/RAM64 --check
make test-mega
make mega
```

## J36 Ultra

Both images target the same BOOTIMG slot on the supported 1 GiB MT6592 profile. Choose **one**. Use dram.img for the adaptive solver or ram64.img for the standard worker. Keep the matching checksum beside the selected image. The 15.76 GiB figure is a logical ceiling for compressible data. An offline test does not establish power stability on a physical board.

```sh
cd ~/Projects/Diamond
make test-dram
./flash j36-ultra dram --image "$PWD/build/j36-ultra/dram.img" --yes --reboot --dry-run
```

The dry run does not write the device. See [the board instructions](dram/README.md) before flashing. Keep the explicit `--image` path.


## Migration backups on this Mac

Diamond holds local copies of the earlier firmware and launcher in `build/stage/ram64-before-migration.F8Wnivfa/` and the original simulator, its build cache and desktop packages in `build/stage/ram64-mega-original.f5gjXiPP/`. These are ignored build artifacts. Keep them outside the build tree before cleaning it if you need a long-term archive. Use the source directories and package paths above for new work.
