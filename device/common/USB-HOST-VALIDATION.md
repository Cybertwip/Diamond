# USB power, host detection and port resets

On the J36 Ultra and Alcatel Pixi 7, incoming USB power without a configured
host shows **Charge Only**. A wall adapter should never open the mode menu.
The discovery gadget stays available so a computer can finish enumerating
later. Once configured, the computer gets one prompt for that connection.
On Pixi, manual **Charge Only** leaves the idle discovery interface bound
so the host can maintain its USB power allowance. Explicit diagnostic boots
still disconnect the console. J36 disconnects its data gadget.

On Pixi, the powered controller starts with a 100 mA budget, which the
PM8916 policy rounds down to a 90 mA setting if battery checks pass. USB
configuration, suspend, unbind and disconnect change the budget. There is
no dedicated-charger identification or higher wall-adapter allowance.
The mode label describes USB use. Check the battery status separately
because system load can exceed the available input.

The device's selected role is
separate from the host's current enumeration state. There may be one expected
disconnect/reconnect when switching roles, because the host must see different
descriptors, but a bus reset or suspend on a still-powered cable is not a new
selection. Standard is still automatic and is not a popup option.

- J36 keeps the attachment and current role while actual OTG VBUS is present.
  When only the board's less reliable charger/link signals are available, it
  distinguishes brief host resets from sustained peer loss. A genuine unplug
  or switch to an OTG host adapter still clears the selection. Charge Only
  intentionally has no enumerated device.
- Pixi requires incoming power and two configured samples on its own USB
  controller to open the menu. After selection, consecutive low power samples
  spanning at least two seconds end the session. On exit from a mode or
  failure of a helper, Pixi checks power and enumeration again.
  If the gamepad helper unexpectedly exits, the supervisor first retries the
  same saved protocol on that attachment. After two retries it reports the
  failure and resumes automatic detection.
- Input Protocol offers GIP with WinUSB descriptors and a companion HID interface in the same USB configuration. The companion reports controls until the GIP host enables input, then releases them. Human Interface offers HID alone. A live USB/WinUSB device
  is not evidence that Windows loaded a native Xbox/XInput controller driver
  or that a given game supports it. Check recognition and in-game input
  separately rather than treating successful VID/PID enumeration as success.

## Hardware acceptance

Plug in a wall adapter before boot and again with the dashboard running.
Verify **Charge Only** appears without a popup, including after screen unlock.
Remove power and verify Standard returns. On J36 also attach an OTG accessory
and check that supplying power leaves the accessory usable without a popup.

1. Start with a data cable to a direct Windows USB port. Confirm one popup
   appears and dismissal leaves Standard untouched. On J36, use an app card
   containing the gamepad helper.
2. In PC Mode, copy and read back a disposable test file on the J36 public
   volume or the DIAMOND FAT32 image on an ext4 SD card on Pixi. On Pixi,
   confirm the second tap and check that Storage can list the same files.
   Suspend/resume Windows or let the port idle, keeping the cable in
   place. Confirm the device does not show a new popup or silently change
   modes. Verify the exported volume again, safely eject before changing mode,
   and never use the raw system partition for this test.
3. Enter Charge Only. J36 should disappear from Device Manager. On Pixi,
   expect the idle discovery port with no shell, disk or debug service. Leave it
   idle and confirm it does not reappear as PC Mode. Physically unplug and plug
   back in; confirm a new popup and the automatic Standard role until selected.
4. For a baseline controller test select **Human Interface** in **Settings → GAMEPAD**,
   then Gamepad in the popup. Check the Windows Game Controllers panel
   (`joy.cpl`) and the intended game separately, including directions, axes,
   triggers and releases. Repeat after sleep/resume. Then repeat with **Input Protocol**,
   noting separately whether Device Manager identifies WinUSB and whether
   the specific controller-aware app actually receives input.
5. Repeat the same PC/Charge/HID checks on macOS as a regression test. If the
   issue persists, capture the board and build, selected protocol, timestamp
   and Device Manager identity. On Pixi capture
   `/run/diagnostics/usb-mode.log`; on J36 capture the init log around
   `Diamond: applying USB mode` / `upstream USB attachment ended` and the
   `/usb/config/pc-mode.log` file when available.
