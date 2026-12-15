# RAM64 on the Alcatel Pixi 7 (9006W)

The Pixi USB device revision is `0x0102` in this build. The USB identity,
compute protocol, four CPU lanes, RAM map, settings location and charger
policy are unchanged.

## Display

The worker verifies the inherited 600 × 1024 display before drawing. It
uses aligned 32-bit stores for groups of four BGR pixels. The boot path
enables the instruction cache after relocating the controls and leaves
the data-cache and USB DMA configuration alone.

Moving the cursor within a page redraws the two changed rows. A page
change, scrolling, a new message or worker startup invalidates the menu.
Closing the menu restores the underlying diamond or charging symbol, and
an expired notification only erases its 536 × 54 area. The worker leaves
an unchanged display latched.

## Wi-Fi handoff

**USB is still required for compute.** The Wi-Fi page checks for a
running Pronto radio. Opening that page or pressing Retry checks the
9006W SMEM v11 allocation tables and reads the local persist directory.
It leaves an absent radio, a busy channel and an active WLAN HAL alone.

With a fresh `WCNSS_CTRL` endpoint, the worker opens SMD, requests the
firmware version and accepts only a 1.x reply. It streams the tablet's own
29,816-byte `WCNSS_qcom_wlan_nv.bin` in up to 3,072-byte fragments using the
default upstream framing. It reads one sector per poll, waits for a positive
acknowledgement and waits for cold-boot completion if the radio requests it.
The reader only uses the two supported paths under the verified 9006W
persist partition. Calibration data stays on the tablet.

| Wi-Fi page | Meaning |
| --- | --- |
| SMEM V11 | The shared-memory layout is readable. |
| WCNSS_CTRL OFF or – | Pronto is closed or has no control channel. |
| PRONTO BUSY | The endpoint is in use or its layout cannot be safely claimed. |
| PRONTO FW? | Waiting for the firmware version. |
| PRONTO NV TX, ACK? or CBC? | Transferring NV or waiting for firmware confirmation. |
| PRONTO NV OK | The firmware acknowledged NV. This alone provides no network link. |
| PRONTO TIME, ERROR or DOWN | A deadline expired, a reply was invalid or the channel changed. |
| PRONTO NO NV or NV ERR | The OEM file was unavailable, unreadable or rejected. |

Starting Pronto from power-off still needs the matching OEM firmware
segments, board power and clock sequencing and the existing authorized
SCM/PAS startup. WLAN HAL commands, DXE packet transport and association
remain outstanding. Control and NV handoff are tested with simulated
peers. On-device radio operation and frame times remain unverified.

The register and packet layouts follow Linux 6.12's
[MSM8916 Pronto node](https://github.com/torvalds/linux/blob/v6.12/arch/arm64/boot/dts/qcom/msm8916.dtsi#L2302-L2378),
[APCS mailbox](https://github.com/torvalds/linux/blob/v6.12/drivers/mailbox/qcom-apcs-ipc-mailbox.c),
[Qualcomm SMD](https://github.com/torvalds/linux/blob/v6.12/drivers/rpmsg/qcom_smd.c)
and [WCNSS control](https://github.com/torvalds/linux/blob/v6.12/drivers/soc/qcom/wcnss_ctrl.c)
drivers.
