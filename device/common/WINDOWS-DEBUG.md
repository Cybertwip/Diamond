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
plus an ext4 app SD card. Wine profiles use separate directories by installed app ID, apart from
Linux and Android state. This is a storage layout, not an isolation guarantee
between untrusted Windows apps using the same guest UID. The Windows package is exposed read-only; its
application can write its own Wine profile. The runner does not elevate the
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
`zlib1.dll` required by `user32.dll`. The Wine server wrapper runs the
i386 binary through Box86. The launcher lets Wine use the session's
private `/tmp` and keeps the persistent profile on ext4.

On a Joinet J13, a test PE32 console program printed its expected output
and exited successfully under Box86 0.3.9 in stock recovery RAM. This
used the Windows catalog helper, a disposable profile and links to
read-only Wine DLLs to fit the RAM disk. Initial setup took several
minutes. Normal SD profiles allow Wine to populate its own system files.

For a repeat test, open the same program again immediately, then once
more after the server has exited. Check the output and exit status on
each run. This test covers launching a console executable. Application
graphics and game compatibility require separate checks in Diamond.
