# Deploy and inspect Diamond apps over USB

J36 Ultra, Alcatel Pixi 7 and Joinet J13 share Diamond USB Debug over USB
CDC ACM. The host signs a fresh device challenge. The first pairing requires
approval on the device. The protocol carries deployment and app lifecycle
commands. The old diagnostic console (where
available) and BusyBox are separate tools. Debug mode should be enabled
only while developing.

Run `./diamond-debug` at the repository root or use the packaged
`build/package/tools/diamond-debug`. Both recognize the original MixOS and
current Diamond USB greetings. When upgrading from an earlier tool name,
pair again so the device recognizes the new host key.

- J36: turn on **PC Debug** and select **PC Mode**.
- On the J13 running Diamond, enable **Settings → USB → USB Debug**.
  The deployment service requires the apps runtime and private internal
  storage. A device advertising only `flash-diagnostics` needs an updated
  boot image or a working runtime before it can accept native packages.
- Pixi: connect the cable and use **Settings → USB → USB Debug**. The
  attachment popup still offers only PC Mode, Charge Only and Gamepad.
  Automatic Standard does not start an unpaired root console on a normal
  full boot. For the old miniterm console, explicitly boot with
  `diamond.usb_console=on`; that diagnostic boot does not offer paired USB Debug.
- Run `python3 tools/diamond-debug.py devices --json` then
  `python3 tools/diamond-debug.py pair`. Compare the pairing prompt to the
  host fingerprint before approving. Use `--port` when more than one board
  is connected.

The host requires Python 3 and OpenSSH's `ssh-keygen`; Windows serial
transport also requires pyserial. Firmware and the app image must match.

## Launch an installed game

Deploy the directory with a stable application ID and the executable path
relative to the package root. A subsequent deployment under the same ID
updates that game. The Games page and a USB run with no arguments select
the same installed entry on J36, Pixi and J13.

```sh
./diamond-debug deploy ./export my-game --exec PowerGame
./diamond-debug run my-game
./diamond-debug app-status my-game --json
./diamond-debug logs my-game
```

To test from the handheld, skip the run command and select the package in
Games. On J36, the VIRTUA mirror can lag behind a deployment until local
storage resumes. The package is available while copying is pending. Diamond
checks the owner marker before merging the mirror with a package card.
Unmanaged games remain available through the file browser. On tablets the
board must have verified its private app volume before the cards appear.

The host serializes requests on each port. An interrupted upload leaves the
installed package in place until the new package passes verification and
commits.

### Resuming large packages on J36 Ultra

Update the dashboard and use the matching host tool or rebuilt PowerEngine
editor. For package files of 4 MiB or more, the J36 acknowledges each
1 MiB chunk after checking its CRC and writing the bytes to private storage.
It checks the SHA-256 digest of the whole file before accepting it.
Smaller files and older firmware use the original transfer protocol.

After a stalled chunk, the host reconnects on the same port, authenticates
again and asks the receiver where to resume. It retries twice without
progress. If the cable was unplugged, reconnect and repeat the same deploy
command promptly. The bridge holds one interrupted upload for up to five
minutes while the service stays running. Resume requires the same paired
computer, application ID, package type and manifest. A different package,
a service restart or a reboot can require starting over.

Keep USB connected throughout the deployment. With the matching apps update,
large payloads can use encrypted local Wi-Fi or Ethernet while USB carries
commands and acknowledgements. A 12 Mbit/s USB link can use this route
immediately. On high-speed USB, the host measures actual throughput first.
It tries the network if throughput falls below 3 MiB/s and at least 16 MiB
remain. It returns to USB if the network is slower or unavailable.

## APK / ATL

```sh
python3 tools/diamond-debug.py install ./demo.apk app-demo
python3 tools/diamond-debug.py install ./bundle.apkm app-demo
python3 tools/diamond-debug.py run app-demo --follow
python3 tools/diamond-debug.py app-status app-demo --json
python3 tools/diamond-debug.py logs app-demo --follow
python3 tools/diamond-debug.py stop app-demo
```

Choose one of the two install commands. Use the complete, unencrypted
`.apkm` archive for a split app. A configuration split such as
`split_config.armeabi_v7a.apk` needs the matching `base.apk`. APK Starter
checks the package identity, version and signer of the parts before selecting
the compatible splits. The managed installer accepts supported RSA and DSA
v2 signatures. The Android runtime and available ABIs determine whether an
installed app can run.

`install` waits for the supervised guest installer to finish. Launch separately
with `run`. Use `deploy` to stage a package without installing it. The CLI app
ID names the deployment. A compatible APK Starter/ATL apps image and a writable
ext4 Android environment are required.

## Windows apps

```sh
python3 tools/diamond-debug.py install ./portable-folder win-demo --exec bin/demo.exe
python3 tools/diamond-debug.py run win-demo --follow
python3 tools/diamond-debug.py app-status win-demo --json
python3 tools/diamond-debug.py logs win-demo --follow
python3 tools/diamond-debug.py stop win-demo
```

Windows install copies the complete directory, including libraries and assets.
The saved executable path is relative to that directory. You can omit
`--exec` when there is exactly one executable. Add `--run` for immediate launch.

| Image | Portable Windows executables | Runtime |
| --- | --- | --- |
| J36 and Pixi 7 ARM32 | x86 PE32 | Box86 and Wine32 |
| [Experimental Pixi 7 ARM64](../../docs/build-and-flash.md#experimental-pixi-7-arm64-build) | x86 PE32 and x64 PE32+ | Box64 and Wine WoW64 |

Use a native GUI or console executable. The runner rejects DLLs, drivers,
managed executables, ARM PE and MSI debug entry points. Windows requires
the private writable ext4 SD volume. New programs share the hidden
`.diamond-windows/wine/prefix` directory on that card. The ARM64 runtime
uses `prefix64` alongside it to keep the two Wine architectures separate.
The public `windows/` folder contains files supplied by the user.

The dashboard initializes Wine before launching the first program and
checks for a C drive, registry and Windows desktop components. When the
registry exists but Explorer, the X11 driver or User32 is missing or
empty, the launcher runs the packaged `wineboot.exe -u` in the same
SD prefix and rechecks those files before starting the program. If the update
succeeds but leaves any of those files missing or empty, the launcher installs
the matching module from the read-only Wine runtime in that directory. This
step preserves nonempty files and refuses links.
If there is one working legacy prefix
for that architecture, the dashboard can reuse it in place. Existing
installed apps still use the prefix that contains them. The launcher
does not merge registries, move saves or delete old profiles.

Apps builds include Wine by default (`DIAMOND_WIN32=1`). Set
`DIAMOND_WIN32=0` to omit it. A successful transfer confirms staging.
Launching requires the matching runtime on the device.

Both types use the same start/stop/status and stdout/stderr launch logs as
native Linux debug deployments. This does not add a general remote shell,
transport USB Android Debug Bridge, native JDWP, WinDbg, or breakpoint-level
debugger attachment.

## PowerEngine

Select a paired Diamond device in the editor and use the Linux target for
its reported architecture. J13 accepts native ARMv7 hard-float packages.
The editor can reuse unchanged package files and follow stdout and stderr.
PowerEngine's debug build accepts `--power-bridge-debug` and a session ID.
It reads breakpoint and continue commands from its own read-only exchange
directory and emits structured debug events on stdout.

## Stock Joinet J13

When the J13 is running its original Android OS, the same host entry point
can use **authorized stock ADB** for supported APKs.

```sh
python3 tools/diamond-debug.py --stock-j13 install ./demo.apk
python3 tools/diamond-debug.py --stock-j13 run com.example.demo
python3 tools/diamond-debug.py --stock-j13 app-status com.example.demo
python3 tools/diamond-debug.py --stock-j13 stop com.example.demo
```

The helper validates the stock model, build, and kernel before any app
action. It only reports logs if the stock `logcat` can isolate one running
app PID; it does not fall back to collecting system-wide logs. Windows apps
and the Diamond lifecycle service are unavailable on the current stock
J13 port.
