# Windows applications on Diamond (experimental)

The paired deploy protocol can stage a native 32-bit x86 Windows executable
(`.exe`) or a folder with its relative executable, DLLs and assets. A deploy
receipt confirms staging only. The app starts via the same isolated debug runner
and stdio/process controls as a Linux debug app, not via a host shell.

The J36 Ultra and Pixi 7 ARM32 apps builders stage the experimental Windows
guest by default (`DIAMOND_WIN32=1`). Build and install the **board's** matching
OS and apps images before testing. To build without Wine, use
`DIAMOND_WIN32=0 make j36-ultra` or `DIAMOND_WIN32=0 make alcatel-pixi7`.
The old `DIAMOND_WINE32` spelling remains an alias; `DIAMOND_WIN32` wins if both
are set. The Wine build step needs network
access to signed Debian trixie i386 package indices; it pins Wine32/libwine,
verifies the guest package files against those indices, and does not install
anything on the build host. At the time of verification, it added about 781 MiB
before filesystem overhead. The image must still fit the board's apps partition;
the default does not resize it, drop other apps, or silently disable Wine.
Use the explicit opt-out if capacity is tight.

Windows debug starts require the trusted image's real ARMhf Box86 and i386 Wine
plus an ext4 app SD card. Windows programs share the hidden
`.diamond-windows/wine/prefix` directory on that card. The guest path
`/home/diamond-app` is a private bind mount of the card's `.diamond-windows`
directory. Wine uses that mount for its home, registry and C drive. The
launcher keeps configuration, data and caches on the same card. Session
sockets and temporary runtime files can still use `/tmp`.
Installers can write beside their executable under `Z:\volumes\SD\windows`
or `Z:\volumes\DIAMOND\windows` while Diamond owns the volume. This
allows installers to create or replace files in that directory. Use `C:`
for the private SD profile. Portable package keys are relative to the volume
directory, so moving the mount points leaves existing extractions usable.

During tablet startup, the app supervisor starts Wine's server in the
background for an existing, initialized shared SD prefix. It does not
open the Windows tiles, start X11, run wineboot or execute an SD program.
The server and foreground clients share the Wine socket directory under
`/run/user/65534`. They use separate temporary directories. If the card
or prefix is unavailable at boot, normal on-demand startup still works.
First-time setup and repairs run when the user opens a Windows program.

The supervisor rejects a missing or unsuitable card. The Windows package
is exposed read-only. Programs using the same Wine prefix can modify its
registry and files, so use only trusted programs. The runner does not elevate the
application or download a Windows runtime when it starts. If the required
Wine or SD storage is missing, the runner reports an unavailable runtime
instead of trying to execute PE on the Linux host.

Only normal user-mode i386 PE32 graphical and console programs are in scope.
Windows x64/ARM, .NET/Mono, drivers, MSI deployment and arbitrary game or
Direct3D compatibility are not promised. An ARM loader/package check does not
by itself qualify this feature for production: smoke-test startup, stdout,
stderr and stop with a known-good native PE32 on each physical board first.

## Verification status

The ARM32 stager checks Debian Wine32 10.0 and copies the i386 MinGW
`zlib1.dll` required by `user32.dll`. The shared Windows runner sets
`WINEPATH` to the image's Windows module directories on every launch.
Wine's builtin search path alone misses MinGW DLLs that wineboot leaves
outside the prefix. A console test that only loads kernel32 won't catch
this. Test an executable that imports USER32 and WINMM at startup on both
a new and an existing profile. A missing zlib1 dependency can produce
exit 53 before the application's entry point.

For an extracted portable package, the catalog checks for a small regular
file named `Windowed Mode.bat` next to the selected executable. Only a
single literal line naming that same executable with `-window` selects
windowed startup. The catalog never executes a script or forwards its
contents as arguments. The native helper supplies fixed arguments
after the usual executable checks. For the portable `haloce.exe` windowed
shortcut, the helper passes `-window -novideo` to skip the intro movies
and lets the game choose its Direct3D rendering path. Installed programs,
loose EXEs and MSI packages keep their normal startup behavior.
The ARM32 helper also declines the optional DirectShow probe for that
shortcut. Wine's Quartz module can otherwise load an incompatible
GStreamer decoder even when the movies are skipped. Suppressing only
the decoder causes a delay-load exception.

After an application crash the launcher returns to the tiles without
a crash banner. USB Debug retains the exit code, the last recognized
live warning and the first recognized Direct3D failure from that run.
Only fixed categories are exposed. A warning alone cannot identify the
cause of a crash. On devices with up to 512 MiB of RAM, software rendering
uses synchronous llvmpipe to avoid allocating additional worker stacks.

The launcher finishes unpacking the portable program before starting Wine.
It prepares or repairs the shared SD prefix only when needed. During program
execution the supervised launcher keeps its PID and releases the GTK tile
renderer. A small waiter drains diagnostics, waits for the same child and
reopens the collection with the result. The X11 bridge keeps Wine dialogs at
their requested size, including the coordinates of their buttons.

On tablets with up to 1 GiB of RAM and no active swap, opening Windows can
activate an unused kernel zram device. Its logical size is half of RAM.
Kernels with a physical memory limit cap compressed storage at a quarter
of RAM. This uses volatile memory and creates no swap file on the card.
Compare free swap, page activity and allocation stalls during startup.
Signal 9 alone does not identify which process or kernel service stopped Wine.

The Wine server wrapper runs the
i386 binary through Box86. The launcher lets Wine use the session's
private `/tmp` and keeps the persistent profile on ext4.

On a Joinet J13 in stock recovery, a PE32 console program printed its
expected output and exited with status 0 on three successive launches
through the Windows catalog helper and Box86 0.3.9. The first run took
307 seconds including profile setup. An immediate relaunch took 3.2
seconds. After a 15-second pause, longer than the Wine server's 8-second
timeout, the next launch took 12.5 seconds. This last check exercises
loading the saved registry in a fresh server.

The test used a disposable profile and links to read-only Wine DLLs to
fit the RAM disk. Normal SD profiles allow Wine to populate their own
system files. Startup times on SD can differ. Application graphics and
game compatibility require separate checks in Diamond.

To test the two libc calls used by Wine during startup and registry
loading, set `DIAMOND_TEST_BOX86` to the command that runs the ARMhf
Box86 build and run `python3 tests/test_box86_execution.py` on Linux.
The test needs `x86_64-linux-gnu-gcc` and runs the guest with and
without dynamic recompilation.
