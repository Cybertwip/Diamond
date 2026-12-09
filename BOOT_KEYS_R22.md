# Volume-button download shortcut

## Gesture

Hold Volume Up and Volume Down together while starting the device. Once the
installed detector observes both continuously for two seconds, it prompts for
release. Release **both** within eight seconds; after 100 ms continuously
released it makes one normal platform download-mode request. Releasing early,
an input error or a lost event restarts/cancels the hold. Holding indefinitely
cancels rather than creating a reset loop. Auto-repeat is not a new press.

Use the release prompt, not a fixed delay from pressing Power: bootloader and
panel startup times differ. This shortcut does not replace a hardware entry
method for failures that occur before the relevant software executes.

## Alcatel OneTouch Pixi 7 4G / 9006W

The captured board wiring provides Volume Up on active-low TLMM GPIO107, with
the stock pull-up and debounce, and Volume Down on PM8916 RESIN. The generated
DT enables both. A board-scoped PMIC input-driver open callback samples the
already-held RESIN state; it does not rely on the next press edge.

`runtime/init` invokes the internal `mixos-target boot-keys` helper immediately
after device-node creation, before application services, USB gadget setup or
user-data activation. The helper requires PID1 as its parent, early uptime,
root, this exact device-tree identity, and the kernel's supported EDL ABI.
It validates native platform input ancestry/driver/OF identities, evdev
capabilities and the actual character-device number. USB or virtual keyboards
do not trigger the shortcut. Current held state is seeded at open; subsequent
changes use the event stream. Dropped-event recovery resets the hold timer.

Normal detection is bounded to six seconds. A latched hold gets up to eight
additional seconds to release. The one-attempt marker is in RAM. Console
messages go to `/run/diagnostics/boot-keys.log` and the kernel log, including
`Boot keys: EDL selected. Release BOTH volume buttons now.` The established
kernel console may already be writing its reserved BOOT-tail log; this feature
does not promise that all of Linux has performed zero storage writes.

The kernel first uses the available Qualcomm BOOT download-mode call. If that
call is unavailable on this exact board, it uses the SCM IO-write path confirmed
in the original captured stock kernel, with the exact TCSR download-mode
resource. SCM failures are propagated. This is not a guessed direct-memory
write and does not force a different SCM calling convention. The readiness ABI
is `msm8916-scm-edl-v2`; the `method` file identifies the selected path.

The normal shell command `mixos-target edl` shares the supported handler. Help,
status and normal startup do not request EDL merely because the handler exists.
Physical acceptance of the new SCM fallback remains a tablet test.

## J36 Ultra / MT6592

The two volume controls are separate keypad matrix bits, so the detector can
observe them simultaneously. The source LK path samples them after the
existing PMIC handoff and a 60 ms settle. With no chord held, it continues.
With both held, it initializes the normal display, presents the hold prompt,
then shows the release prompt and green LED once armed.

The PID1 fallback executes after the boot-input modules load and before update
selection, writable data setup or ordinary services. The recovery-runtime path
does not run this detector. It requires the J36 kernel readiness ABI at
`/sys/kernel/j36_brom/ready` (`mt6592-boot-misc-v1`) and native board inputs.

The explicit `reboot2("brom")` handler uses the existing MT6592 BOOT_MISC
USBDL/RESET_CTL path, checks its latch and only then requests the watchdog reset.
A failed latch is rolled back and does not trigger SWRST. The PMIC power-off
intent/charging paths are separate and remain in place.

The earliest detector is in `mixos-lk.img`, which is a separate UBOOT image.
Flashing only `boot.img` installs the PID1 fallback, not a new LK. The explicit
`flash j36-ultra splash` action installs LK after validating a live named PMT and
preserving a complete backup. It stops if that location cannot be established.

## Boundaries

These are board-specific implementations for the two tested source profiles,
not generic hooks for every Qualcomm or MediaTek device. Both image builds,
input policy tests and platform reset checks can be validated here, but there
is no attached tablet or handheld to verify the physical transitions. An
ordinary USB data cable is needed once the host must communicate with EDL or
BROM; the shortcut removes the need for a special cable to request that mode.
