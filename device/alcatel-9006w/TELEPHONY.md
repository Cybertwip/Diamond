# 9006W drivers and telephony support

The Alcatel build includes an explicit downstream Qualcomm board and modem
kernel profile. **Calls, SMS and mobile data still require matching firmware,
a compatible radio userspace stack, and testing on the actual unit.** The
diagnostic BusyBox image does not provide that userspace stack.

## What the build includes

`make alcatel-pixi7` and `make alcatel-9006w` use the same board builder.
Their behavior depends on which kernel input is selected:

| Kernel input | Driver behavior |
| --- | --- |
| Captured `stock-boot.img`, the default | Preserve the exact existing kernel and device-tree payload. Its compiled drivers remain present. The builder does not claim to change or inspect their configuration. |
| Explicit `--kernel-image` | Package that prebuilt kernel and report its driver configuration as unknown. |
| Explicit `--kernel-source` | Build the selected device defconfig, merge the three configuration fragments below, run `olddefconfig`, reject any required symbol that did not resolve, then compile kernel/modules. Matching modules from this build are included when building the diagnostic ramdisk with BusyBox. |

Source builds apply:

- `linux/mixos.config`: initramfs, devtmpfs, filesystems, input, networking and console requirements.
- `linux/msm8916-drivers.config`: SDHCI storage, MSM pin control, PMIC/SPMI,
  charging/battery interfaces, USB, MDSS display, KGSL GPU, Pronto WLAN and
  MSM8x16 audio/codec interfaces.
- `linux/msm8916-modem.config`: modem boot/lifecycle, shared-memory control,
  QMI transport, RMNET data and DSP audio transport.

The source profile was checked against
[`pixi7-lineage/android_kernel_alcatel_msm8916`, revision
`9f357467cef16b34bae36692f20cc6d51d555a67`](https://github.com/pixi7-lineage/android_kernel_alcatel_msm8916/tree/9f357467cef16b34bae36692f20cc6d51d555a67),
using its actual
[`arch/arm/configs/lineage_9006w_defconfig`](https://github.com/pixi7-lineage/android_kernel_alcatel_msm8916/blob/9f357467cef16b34bae36692f20cc6d51d555a67/arch/arm/configs/lineage_9006w_defconfig).
All **66 requested symbols** survived an actual `defconfig` → fragment merge →
`olddefconfig` run. `linux/KCONFIG-VALIDATION.json` records the revision,
fragment/source hashes, symbol definitions and resolved values. This establishes
configuration compatibility; a complete source kernel/modules build and hardware
telephony operation were not validated here.

`build/stage/alcatel-9006w/driver-config-report.json` records the chosen kernel
mode, kernel hash, applied fragments and resolved driver symbols. Stock/prebuilt
reports use unknown values instead of copying a previous source build's
configuration. `boot.img.json` states whether matching modules were packaged.
Fresh module staging prevents old modules from another kernel build entering
the new ramdisk. An explicit prebuilt `--ramdisk` remains the caller's runtime
and module responsibility.

## The modem interfaces this kernel actually uses

| Layer | Selected kernel interfaces | Purpose |
| --- | --- | --- |
| Modem lifecycle | `MSM_PIL`, `MSM_PIL_MSS_QDSP6V5`, `MSM_SUBSYSTEM_RESTART`, `MSM_SYSMON_COMM`, `MSM_SCM`, firmware loader | Load/authenticate the modem image and manage its processor lifecycle. |
| Control transport | `MSM_SMEM`, `MSM_SMD`, `MSM_SMP2P`, `IPC_ROUTER`, `MSM_IPC_ROUTER_SMD_XPRT`, `QMI_ENCDEC`, `MSM_QMI_INTERFACE` | Shared-memory channels, notifications, downstream IPC routing and QMI kernel APIs. |
| Userspace channel endpoints | `MSM_SMD_PKT`, `SERIAL_MSM_SMD` | Packet and streaming SMD device interfaces where described by the actual device tree. |
| Mobile packet data | `SPS`, `MSM_BAM_DMUX`, `MSM_RMNET_BAM`, `RMNET_DATA`, `RMNET_DATA_FC`, traffic-control dependencies | BAM multiplexing, RMNET interfaces and MAP data/flow control. |
| Audio transport | `MSM_QDSP6_APRV3`, `MSM_ADSP_LOADER`, `SND_SOC_MSM_QDSP6V2_INTF`, `SND_SOC_QDSP6V2`, MSM8x16 codec/machine support | AP/DSP audio transport used by compatible voice/audio userspace. |

These meanings and dependencies come from the pinned kernel's
[Qualcomm SoC Kconfig](https://github.com/pixi7-lineage/android_kernel_alcatel_msm8916/blob/9f357467cef16b34bae36692f20cc6d51d555a67/drivers/soc/qcom/Kconfig),
[RMNET BAM Kconfig](https://github.com/pixi7-lineage/android_kernel_alcatel_msm8916/blob/9f357467cef16b34bae36692f20cc6d51d555a67/drivers/net/ethernet/msm/Kconfig),
[RMNET data Kconfig](https://github.com/pixi7-lineage/android_kernel_alcatel_msm8916/blob/9f357467cef16b34bae36692f20cc6d51d555a67/net/rmnet_data/Kconfig),
and [MSM audio Kconfig](https://github.com/pixi7-lineage/android_kernel_alcatel_msm8916/blob/9f357467cef16b34bae36692f20cc6d51d555a67/sound/soc/msm/Kconfig).

The downstream socket implementation registers `AF_MSM_IPC`; its ABI and SMD
devices must be supported by the selected userspace. Enabling a generic USB QMI,
MHI or upstream QRTR option does not replace this implementation. A Linux radio
manager must be integrated with the transport actually exposed by this kernel;
this package does not claim automatic compatibility with an unmodified radio
manager. See the pinned
[IPC Router socket implementation](https://github.com/pixi7-lineage/android_kernel_alcatel_msm8916/blob/9f357467cef16b34bae36692f20cc6d51d555a67/net/ipc_router/ipc_router_socket.c).

## Firmware and persistent device state

The MSM8916 device-tree source identifies a loadable modem named `modem`, enables
its authentication path and describes its memory, clocks and signaling. The
peripheral loader requests a `.mdt` metadata image and matching numbered `.bNN`
segments. Those files must come from firmware for the exact device/build and
must be available through the running kernel's firmware-loading path. Keep the
device's existing radio calibration and persistent modem state in place. A
generic MSM8916 firmware set or a donor device's persistent data does not
establish compatibility.

Primary sources:
[MSM8916 modem node](https://github.com/pixi7-lineage/android_kernel_alcatel_msm8916/blob/9f357467cef16b34bae36692f20cc6d51d555a67/arch/arm/boot/dts/qcom/msm8916.dtsi),
[modem processor driver](https://github.com/pixi7-lineage/android_kernel_alcatel_msm8916/blob/9f357467cef16b34bae36692f20cc6d51d555a67/drivers/soc/qcom/pil-q6v5-mss.c),
[peripheral firmware loader](https://github.com/pixi7-lineage/android_kernel_alcatel_msm8916/blob/9f357467cef16b34bae36692f20cc6d51d555a67/drivers/soc/qcom/peripheral-loader.c).

The imported Android tree mounts its `modem` partition as read-only VFAT at
`/firmware` and declares `rmt_storage`, `qmuxd`, `netmgrd` and Qualcomm RIL
components. These are useful architectural references, but the same imported
tree contains known Idol 3 donor remnants, including a 64-bit RIL path. They are
not a verified set of binaries for this ARM32 9006W kernel. The adaptation does
not copy those donor radio libraries into the runtime.

References:
[imported fstab](https://github.com/pixi7-lineage/android_device_alcatel_9006W/blob/39d036f2db2686803bc8a8aaa5ab842ece0e8514/rootdir/etc/fstab.qcom),
[Android services](https://github.com/pixi7-lineage/android_device_alcatel_9006W/blob/39d036f2db2686803bc8a8aaa5ab842ece0e8514/rootdir/etc/init.qcom.rc),
[radio product configuration](https://github.com/pixi7-lineage/android_device_alcatel_9006W/blob/39d036f2db2686803bc8a8aaa5ab842ece0e8514/product/qcom-radio.mk).

The diagnostic init keeps internal filesystems unmounted and does not bring up
the modem or start radio services. Providing firmware files alone therefore
does not enable registration, calls or SMS. A complete runtime must implement
SIM/radio management, data sessions/APNs, routing/DNS, call/SMS services, audio
routing, suitable permissions, and the device's required persistent-storage
services. Voice service availability also depends on what the device, modem
firmware and network support.

## Building the source profile

After obtaining the exact source checkout and its supported cross compiler:

```sh
make alcatel-kernel ALCATEL_ARGS='--kernel-source /path/to/android_kernel_alcatel_msm8916 --arch arm --defconfig lineage_9006w_defconfig --cross-compile /path/to/toolchain/bin/arm-eabi-'
```

For a complete boot image, use the image target with `--kernel-source`, the
captured stock boot/geometry, matching vendor DT image, and BusyBox inputs
described in `README.md`. A source build fails if the selected kernel cannot
satisfy the required board or modem symbols. Source presence and a passing
configuration check do not replace a hardware boot/driver test.

## EDL is a separate stage

The host's qdl/Firehose USB driver transfers firmware in EDL. The modem drivers
above run later inside Linux. A successful Sahara programmer upload followed
by a Firehose configure timeout is an EDL programmer/protocol handoff failure;
adding Linux telephony config cannot make that programmer respond. The capture
and flash commands must complete successfully before the resulting boot image
can be evaluated on hardware. The programmer's canonical path in this package
is `device/alcatel-9006w/firehose/prog_firehose.mbn`.
