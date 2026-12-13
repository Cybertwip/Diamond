# Camera kernel coverage

| Board | USB Video Class | Built-in camera |
|---|---|---|
| J36 Ultra / MT6592 | The boot ramdisk stages ARM V4L2/UVC modules and their load order at `/usb/system/camera-modules`. Init checks for a UVC video-control interface on its MUSB host before loading them. OTG role and VBUS policy stay unchanged. | No identified sensor, board route or matching upstream MT6592 camera capture pipeline. J36's current generated DT has no camera node or endpoint. |
| Alcatel Pixi 7 9006W / MSM8916 | ARM V4L2/UVC and the ChipIdea host implementation are built into the mainline kernel. The production board DT is still **peripheral only**: USB Debug/PC/charge behavior and existing PM8916 VBUS-input policy are unchanged. A locally plugged-in USB webcam cannot work until the board's host role is verified and enabled. | Linux has a [MSM8916 CAMSS driver](https://docs.kernel.org/6.12/admin-guide/media/qcom_camss.html), but this board's sensor identity, power/clock and CSI endpoints are not established for mainline. No sensor node is enabled. |
| Joinet J13 / Actions ATM7051H candidate | Stock USB and camera capability alone do not establish a Diamond kernel port. | The [stock inventory](../joinet-j13/device.json) shows `camera_gc0309` and `camera_host`. The stock I²C label is not enough to derive a mainline bus address or pin configuration. `act_vout` is an output, not another camera. The [kernel-source audit](../joinet-j13/KERNEL_PORT.md) is still unresolved. |

The camera switch cycles between available V4L2 capture devices and inputs.
It becomes active when another camera is available. IP streaming only needs
a network connection to the camera. Neither feature requires a modem.

## Pixi evidence and next validation

- The [pinned related vendor board DTS](https://github.com/pixi7-lineage/android_kernel_alcatel_msm8916/blob/9f357467cef16b34bae36692f20cc6d51d555a67/arch/arm/boot/dts/pixi2_7_tmo/msm8916-mtp.dts) comments out its proposed FAN54015 boost supply and USB ID GPIO 110. The [captured mainline evidence](../alcatel-9006w/mainline/usb-vbus-dt-evidence.json) verifies a PM8916 VBUS **input**, not a safe host source or ID switch. Confirm the populated USB power-switch hardware, ID and external VBUS readings, no backfeed, and device-to-host transitions before enabling the production role.
- The [related vendor camera include](https://github.com/pixi7-lineage/android_kernel_alcatel_msm8916/blob/9f357467cef16b34bae36692f20cc6d51d555a67/arch/arm/boot/dts/pixi2_7_tmo/msm8916-camera-sensor-mtp.dtsi) lists a generic rear CCI slot and alternatives `hi258_pop10` and `gc2145_pop10` on the same front control lines. Its OV5645 block is commented out and the [captured stock configuration](../alcatel-9006w/kernel/config/stock-captured.config) does not enable these named sensor options. The vendor repository is related, not the exact stock revision. The OEM camera HAL inventory lists many candidate libraries and does not prove which modules are populated. Obtain stock active camera probe IDs, rails/clock/reset sequencing, exact CSI lanes and endpoint direction, and then verify the media graph and real frames before enabling a sensor.
- Use the [read-only 9006W evidence collector](../alcatel-9006w/CAMERA-EVIDENCE.md) on an already authorized stock tablet or a saved original BOOT image. Neither path opens a sensor or records any media.
- Do not expose a hard-coded camera model in userspace. Probe Linux capture capabilities, and treat absent nodes and disconnects as unavailable rather than selecting EEPROM, metadata-only or output nodes.

No firmware or hardware is flashed or modified by these build steps. Physical webcam enumeration and capture need device testing. A powered OTG hub may be needed where the webcam exceeds the verified host current budget.
