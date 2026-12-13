# USB mode across a Windows port reset

Applicable to the J36 Ultra and Alcatel Pixi 7. The device's selected role is
separate from the host's current enumeration state. There may be one expected
disconnect/reconnect when switching roles, because the host must see different
descriptors, but a bus reset or suspend on a still-powered cable is not a new
selection. Standard is still automatic and is not a popup option.

- J36 keeps the attachment and current role while actual OTG VBUS is present.
  When only the board's less reliable charger/link signals are available, it
  distinguishes brief host resets from sustained peer loss. A genuine unplug
  or switch to an OTG host adapter still clears the selection. Charge Only
  intentionally has no enumerated device.
- Pixi uses the upstream power supply signal, not host enumeration status.
  Brief low readings do not end the USB session; consecutive low samples
  spanning at least two seconds return it to automatic Standard. This is a
  device-mode behavior match, not a change to the port's power or OTG role.
  If the gamepad helper unexpectedly exits, the supervisor first retries the
  same saved protocol on that attachment. After two retries it reports the
  failure and returns to Standard, never opening PC Mode to recover a gamepad.
- The GIP implementation uses WinUSB descriptors. A live USB/WinUSB device
  is not evidence that Windows loaded a native Xbox/XInput controller driver
  or that a given game supports it. Check recognition and in-game input
  separately rather than treating successful VID/PID enumeration as success.

## Hardware acceptance

1. Start with a data cable to a direct Windows USB port. Confirm one popup
   appears and dismissal leaves Standard untouched. On J36, use an app card
   containing the gamepad helper.
2. In PC Mode, copy and read back a disposable test file on the dedicated public
   volume. Suspend/resume Windows or let the port idle, keeping the cable in
   place. Confirm the device does not show a new popup or silently change
   modes. Verify the public volume again, safely eject before changing mode,
   and never use the raw system partition for this test.
3. Enter Charge Only. Expect no USB data device in Device Manager. Leave it
   idle and confirm it does not reappear as PC Mode. Physically unplug and plug
   back in; confirm a new popup and the automatic Standard role until selected.
4. For a baseline controller test select HID in **Settings → Gamepad Protocol**,
   then Gamepad in the popup. Check the Windows Game Controllers panel
   (`joy.cpl`) and the intended game separately, including directions, axes,
   triggers and releases. Repeat after sleep/resume. Then repeat with GIP,
   noting separately whether Device Manager identifies WinUSB and whether
   the specific controller-aware app actually receives input.
5. Repeat the same PC/Charge/HID checks on macOS as a regression test. If the
   issue persists, capture the board and build, selected protocol, timestamp
   and Device Manager identity. On Pixi capture
   `/run/diagnostics/usb-mode.log`; on J36 capture the init log around
   `Diamond: applying USB mode` / `upstream USB attachment ended` and the
   `/usb/config/pc-mode.log` file when available.
