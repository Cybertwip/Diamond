# Windows applications on Diamond (experimental)

The paired deploy protocol can stage a native 32-bit x86 Windows executable
(`.exe`) or a folder with its relative executable, DLLs and assets. A deploy
receipt confirms staging only. The app starts via the same isolated debug runner
and stdio/process controls as a Linux debug app, not via a host shell.

The J36 Ultra and Pixi 7 apps builders can stage an experimental Windows guest:
`DIAMOND_WINE32=1 make j36-ultra` or `DIAMOND_WINE32=1 make alcatel-pixi7`.
Build and install the **board's** resulting apps image before testing. The
default apps image does not contain Wine. The Wine build step needs network
access to signed Debian trixie i386 package indices; it pins Wine32/libwine,
verifies the guest package files against those indices, and does not install
anything on the build host. At the time of verification, it added about 781 MiB
before filesystem overhead. The image must still fit the board's apps partition;
the opt-in does not resize it or drop other apps.

Windows debug starts require the trusted image's real ARMhf Box86 and i386 Wine
plus an ext4 app SD card. Wine profiles are isolated by installed app ID from
Linux and Android state. The Windows package is exposed read-only; its
application can write its own Wine profile. The runner does not elevate the
application or download a Windows runtime when it starts. If the required
Wine or SD storage is missing, the runner reports an unavailable runtime
instead of trying to execute PE on the Linux host.

Only normal user-mode i386 PE32 graphical and console programs are in scope.
Windows x64/ARM, .NET/Mono, drivers, MSI deployment and arbitrary game or
Direct3D compatibility are not promised. An ARM loader/package check does not
by itself qualify this feature for production: smoke-test startup, stdout,
stderr and stop with a known-good native PE32 on each physical board first.
