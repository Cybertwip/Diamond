# J13 kernel source intake

The owner supplied `https://github.com/jericho23/linux-atm702x`, branch
`atm702x-3.10-dev`, as a candidate Actions kernel reference. The upstream
README explicitly says the kernel is not currently working and will fail to
build. Do not treat it as a validated firmware. The reported J13 stock kernel
is 3.4.0+ and the board string is `atm7051H_demo_q88_hd`; exact silicon and
physical board revision remain unverified. Stock kernel inventory is in
`device.json`.

## Read-only local source inventory

From the Diamond root (Python 3.9+):

```sh
git clone --single-branch --branch atm702x-3.10-dev https://github.com/jericho23/linux-atm702x.git ../linux-atm702x
python3 device/joinet-j13/kernel-source-audit.py ../linux-atm702x > j13-kernel-source-report.json
```

The script reads source files and Git revision metadata, without executing
candidate kernel code or contacting the tablet. It reports version, potential
board defconfigs and source references for observed peripherals. Text matches
are not validation; inspect driver code, board registration, dependencies,
clock/regulator definitions and build configuration before compiling.

Prefer an exact board-matched stock BSP, if available. A 3.4-to-3.10 port must
account for the proprietary Actions storage driver, PowerVR SGX540 ABI,
RTL8723CS, GSLX680, MC3230, GC0309, ATC260x, HDMI and framebuffer support. A
shared SoC family does not establish board compatibility.

Other owner-supplied candidate archives (contents unavailable for review):

- https://cloud.mail.ru/public/MSV9/Rk5JtGRQD
- https://cloud.mail.ru/public/CCDF/WWti7ssKZ
- https://drive.google.com/file/d/1nbEfb45S_gRi0bcwyikb33HQ3RyeGp4F/view

Preserve the original archives and record their SHA-256 digests. Do not execute
included binaries or use them to flash the tablet on the basis of filenames.
The existing `adfu-package.py` provides offline inspection of local Actions
compound firmware packages; consult its `--help` for its supported inputs.

## Recovery status

Linux's restart path is distinct from the boot ROM's ADFU protocol. A kernel
source tree alone does not establish a native recovery reboot command. Existing
USB-reset and normal Android diagnostic reboot behavior are unchanged. Firmware
installation remains disabled; no new ADFU requests or writes are introduced.
