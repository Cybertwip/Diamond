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
for the private SD profile. PC Mode hands writes to the computer while the
private profile remains writable. An active installer can delay the handoff
until it has closed the files it is writing.

During tablet startup, the app supervisor starts Wine's server in the
background for an existing, initialized shared SD prefix. It does not
open the Windows tiles, start X11, run wineboot or execute an SD program.
The server and foreground clients share the Wine socket directory under
`/run/user/65534`. They use separate temporary directories. If the card
or prefix is unavailable at boot, normal on-demand startup still works.
Opening the Windows catalog leaves Wine's server alone. First-time setup,
repairs and guest processes wait for a user to open a Windows program.

The supervisor rejects a missing or unsuitable card. A USB deployment can
write beside its executable under `Z:\volumes\Installed\<id>` and change
its own output on later launches. The original uploaded files stay protected.
Replacing or removing the deployment removes files created beside it, so
keep persistent saves on the shared C drive or back them up first.
Programs using the same Wine prefix can modify its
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

The same launcher runs selected executables on all boards. An installer
controls its own extraction. The catalog never executes nearby scripts.
It runs the selected EXE even if an installed game has a similar name.
An installer can start a child program itself. Tiles read the executable's PE
version resource and prefer FileDescription, then ProductName, then the
existing filename label. Display names never change the launch path or
the saved tile order. Existing completed programs from older
SD layouts remain discoverable without the original installer. The ARM32
Wine build disables Quartz's incompatible optional DirectShow probe for
`haloce.exe`. For the installed game in the private SD profile the ARM32
runner also requests windowed startup at 640 pixels wide and skips the
intro video. These options do not apply to the installer.

## Windows graphics

A working dashboard GPU does not establish Wine's renderer. On DRM devices
the supervisor checks the render node and GLX presentation through VirtualGL.
On ARMhf devices with a matched Android PowerVR SGX stack, the shared
`windows-gles` bridge presents offscreen GLES2 surfaces to X11. Its probe
checks the driver name and verifies a rendered pixel under the guest UID.
The bridge opens the resolved vendor libraries so that EGL and GLES share
the same context. The supervisor creates private nodes for the SGX service,
allocator and synchronization driver using the registered device numbers.
The dashboard retains control of the framebuffer.
If no accelerated path passes, Wine disables OpenGL, WineD3D and WineVulkan.
Programs importing those libraries may exit with status 53. Ordinary GDI
windows and the installer UI remain available.

On builds with Windows USB diagnostics, `gpu-sgx` means the startup probe
passed. `live-sgx-context` records a successful context inside a guest
process. Neither establishes game compatibility or a frame rate. A
`gpu-probe-failed` or `live-gpu-unavailable` event means the corresponding
check failed. Compare the guest's GL renderer with the active driver.
Wine can report a compatibility adapter name to a Direct3D application.

On the shared dashboard, dismissing a task or losing its foreground
process returns to the most recently used live task, usually the launcher.
If that was the last task, Diamond keeps the dashboard selection and
scroll position. Browsing previews does not change the order. A background
exit leaves the foreground app in place.

USB Debug retains the exit code, the last recognized
live warning and the first recognized Direct3D failure from that run.
Only fixed categories are exposed. A warning alone cannot identify the
cause of a crash.

The launcher prepares or repairs the shared SD prefix only when needed.
Android, Windows and Virtua use the same collection and hand the selected
entry to the dashboard through each launcher's private session directory.
The supervisor gives each guest its own window surface, input channel and
process group. Swipe up to see the preview, swipe sideways to switch cards
and swipe a card up to close just that task. Wine services
holding the diagnostic pipe open cannot block the return.
The X11 bridge keeps Wine dialogs at
their requested size, including the coordinates of their buttons.

On supported kernels, Diamond activates [RAM64](hyperram/README.md) during
startup. Its logical maximum is 16× Linux-visible RAM. Check `/proc/swaps`
and `/sys/block/diamond-ram64/ram64_stats` for actual use. On other kernels,
tablets with up to 1 GiB of RAM and no active swap can use an idle zram
device at half the physical capacity. Both paths use volatile memory.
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
