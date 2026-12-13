# Pixi 7: distinguish a stuck display from a system freeze

The reported stop after minutes at the dashboard, with the USB serial console
also unavailable, is **not confirmed fixed** by the rendering, power, or
boot-handoff changes. A WCNSS firmware watchdog is real, but prior runs still
answered the USB console *after* that watchdog; a WCNSS crash alone does not
establish that Linux hung.

The dashboard reuses previously acknowledged rendering buffers. It also stops
painting when scanout is unconfirmed, rather than spending the remainder of
the boot drawing frames it cannot show. It still polls services and keeps the
last known display ownership policy; it does not override the KMS interlock
or issue a reboot.

## Test on the device

1. Note the image revision and start with normal Wi-Fi and graphics. Use the
   same cable/power conditions that previously reproduced the failure; avoid
   switching USB mode mid-test. Verify the console responds and leave Home
   open well past the usual failure point. Repeat with the screen locked if
   Home survives.
2. If the screen stops and the console still accepts input, run these twice
   a few seconds apart *before* restarting:
   ```sh
   cat /proc/uptime /run/diagnostics/dashboard-heartbeat
   cat /run/diagnostics/renderer.json
   tail -n 80 /run/diagnostics/diamond.log
   dmesg | tail -n 100
   ```
   Increasing uptime but unchanged dashboard heartbeat indicates a userspace
   stall, not a full system halt. Increasing heartbeat with queued GPU work
   but no completed frames points toward the display path. A locked or
   static page may legitimately stop completing frames; check the same
   heartbeat's page and screen state before calling it stuck.
3. If serial is gone too, note whether its USB device disappeared or is
   still enumerated but unresponsive. On the first restart, save the bounded
   previous-boot log (persistent eMMC Diamond data required):
   ```sh
   cat /run/diamond-data/system/diagnostics/previous.log
   ```
   It includes the boot ID, system uptime, last heartbeat with frame counts,
   dashboard memory and scheduling state, USB binding, radio state, and the
   kernel log tail. An absent last error is not proof that the system never
   hung: the recorder captures every 20 seconds and cannot run after a
   whole-system halt. A missing serial device alone also does not identify
   a kernel hang; USB gadget mode and cable state can remove the console.

If the normal boot reproduces the failure, change **one** variable per boot.
Use the existing explicit persistent diagnostic markers from the root serial
shell. Create only the marker for the test, then sync and restart normally:

- Compare framebuffer-only versus Adreno: create a root-owned empty
  `/run/diamond-data/system/diagnostic-gpu-off` with mode `0600`.
  Confirm `framebuffer-recovery` in
  `/run/diagnostics/dashboard-renderer-policy`.
- Compare WCNSS omitted versus started: remove the GPU marker before creating
  a root-owned empty `/run/diamond-data/system/diagnostic-wifi-off` with mode
  `0600`. Confirm `WCNSS cold-start omitted` in
  `/run/diagnostics/services-state.json`. This test turns off Wi-Fi but
  does not turn off the modem.

Each marker can be created with `(umask 077; touch PATH)` using its exact path
above. After the comparison, remove the marker you created and restart to
restore the ordinary boot. Copy the previous snapshot after each run before
booting again, which would replace it.
