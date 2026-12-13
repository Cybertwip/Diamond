# Pre-kernel charging park

Charging park means the device remains in its board bootloader after a powered-off USB/DC wake. It presents a charging screen without reading or entering Diamond's Linux kernel. USB Charge Only mode in the Dashboard and a kernel/initramfs charging screen are different features.

| Board | Pre-kernel status | What Diamond changes |
| --- | --- | --- |
| J36 Ultra (MT6592) | Implemented in the source-built graphical MVII LK | The loader's park decision runs before the splash and Linux image read. A known USB wake or stored park request remains in park even if the cable disappears during initial sampling. A real preloader Power wake and an explicit OS Restart retain their existing boot behavior. |
| Alcatel Pixi 7 / 9006W (MSM8916) | Not supported by the current Diamond boot chain | The current model has a hash-gated OEM `aboot` and a separate raw splash asset. Replacing pixels in `splash` cannot add charger detection, a key loop, or a boot decision. Diamond has no validated OEM charging-policy interface or compatible replacement `aboot` for this board. The OEM loader and its backup are untouched. |
| Joinet J13 (Actions ATM702x family) | Not supported by the current Diamond diagnostic port | The J13 boots stock Android; Diamond runs only authorized ADB diagnostics. ADFU cannot install firmware using Diamond and no exact-model OEM bootloader link/recovery round trip is verified. Stock behavior is unchanged. |

On Pixi 7, the [charger-only screen in boot.img](../alcatel-9006w/BOOT-HANDOFF.md#charging-after-linux-starts)
uses the shared park artwork once Linux has started. It requires an explicit
charger-mode boot and leaves the OEM loader in control during earlier stages.

## J36 Ultra behavior

- Plugged-in charger wakes stay in the graphical LK charging screen. The stock PMIC charging limits, negotiated current, and protection remain unchanged.
- To start Diamond from park, release Power and hold it again for about two seconds. A held key at cable insertion, an unreadable key, a timer stall, or an excessive timing gap doesn't satisfy the hold. Confirmed low-charge gating is unchanged.
- A confirmed unplug while still parked uses the existing power-off path instead of continuing into Linux. A diagnostic headless LK cannot show the screen; use the existing supported graphical JD9365 build on this model.
- The existing BROM key path still runs before parking. This change does not carry an authorization to flash, alter the J36 stock preloader, or modify Pixi/J13 recovery interlocks.

## Verification and remaining work

Run `cargo test --manifest-path MVII/lk/Cargo.toml --locked --lib -- --skip generated_boot_image` for the bootloader policy and renderer tests. The skipped test expects an independently compiled J36 Android boot container. `python3 MVII/lk/tests/boot_sampler.py` and `python3 MVII/lk/tests/brom_reset.py` run the existing register fixtures for LK keys and recovery. Final hardware validation must check off → cable → park, immediate unplug, interrupted Power holds, explicit restart, and both existing BROM routes. A host-side pass does not show that the physical LCD/PMIC behaved correctly.

Before extending pre-kernel parking to Pixi 7 or J13, identify a documented off-mode charging interface or an authorized, board-specific loader with verified PMIC, display, power-key and recovery behavior. Then validate cold cable wake, detach, low charge and OEM recovery on the exact hardware. Do not write a guessed Qualcomm `aboot` or Actions bootloader and do not report a Linux screen as pre-kernel support.
