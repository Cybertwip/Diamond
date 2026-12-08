# 9006W modem drivers and telephony boundary

The normal r9 Alcatel target uses upstream Linux from the same moving branch
as J36. It compiles MSM8916 modem transport and lifecycle drivers. It does not
yet supply a working phone service stack, calls, SMS or mobile data.

## What is compiled

`mainline/pixi7.config` is the active source profile. The build checks its
resolved options and representative ARM objects/final linked functions. The
reported source is the actual shared upstream commit, not the earlier vendor
3.10 source.

| Layer | Mainline components | Purpose |
| --- | --- | --- |
| Modem lifecycle | `CONFIG_REMOTEPROC`, `CONFIG_QCOM_Q6V5_MSS`, SCM, firmware loader | Authenticate/load and manage the modem processor using upstream interfaces. |
| Shared memory and signaling | `CONFIG_QCOM_SMEM`, `CONFIG_QCOM_SMP2P`, `CONFIG_QCOM_SMSM`, `CONFIG_RPMSG_QCOM_SMD` | Shared-memory channels, state and interrupts. |
| Control transport | `CONFIG_QRTR`, `CONFIG_QRTR_SMD` | Upstream Qualcomm IPC Router transport for a compatible userspace control stack. |
| Packet transport | `CONFIG_QCOM_BAM_DMUX`, BAM DMA and networking | Modem data multiplexing; compiling it does not establish a connected bearer. |
| Remote filesystem memory | `CONFIG_QCOM_RMTFS_MEM` and capture-derived reservations | Kernel-side shared-memory resource; a matching userspace storage service is still needed. |

`kernel-build-manifest.json`, `kernel-config-report.json` and
`driver-config-report.json` report what was built and validated. They explicitly
state that telephony userspace is not included. The normal target has no
stock-kernel fallback. The separate `make alcatel-diagnostic` target reuses stock
and reports observed configuration without claiming a source compile.

## What is still required for a working radio

The upstream MSS driver requests `mba.mbn`, `modem.mdt` and matching split
`modem.bXX` files through `/lib/firmware`. Those must match this unit's firmware
and modem; an unrelated MSM8916 donor's blobs are not a supported substitute.
The current captured boot/GPT inputs do not provide that complete firmware set.

The next runtime work is a compatible remote-filesystem service, QRTR/QMI radio
control, network/bearer configuration, SIM management and integration with the
actual audio/voice stack. That also needs device-side validation. Compiling
transport drivers or exposing a node does not show that modem boot, SIM access,
SMS, voice or a data connection works.

The boot-only update does not rewrite radio firmware, modem state, calibration,
GPT or userdata. The Diamond RAM runtime does not automatically mount internal
Android partitions or run its proprietary RIL daemons. The imported Android
reference includes donor metadata and a 64-bit RIL path; the actual runtime
here is ARM32. Copying those service declarations into init would not provide
working mainline radio integration.

## Source references

The moving-branch source is fetched and its exact commit recorded by the build:

- [Upstream Q6V5 MSS driver](https://git.kernel.org/pub/scm/linux/kernel/git/stable/linux.git/tree/drivers/remoteproc/qcom_q6v5_mss.c?h=linux-6.12.y)
- [Upstream MSM8916 device tree](https://git.kernel.org/pub/scm/linux/kernel/git/stable/linux.git/tree/arch/arm64/boot/dts/qcom/msm8916.dtsi?h=linux-6.12.y)
- [Upstream QRTR SMD transport](https://git.kernel.org/pub/scm/linux/kernel/git/stable/linux.git/tree/net/qrtr/smd.c?h=linux-6.12.y)
- [Upstream BAM-DMUX](https://git.kernel.org/pub/scm/linux/kernel/git/stable/linux.git/tree/drivers/net/wwan/qcom_bam_dmux.c?h=linux-6.12.y)

The previous downstream ABI/profile is retained separately in
[TELEPHONY_VENDOR_R8.md](TELEPHONY_VENDOR_R8.md). Its 3.10 configuration symbols,
Android IPC interfaces and build instructions are historical and are not the
current mainline target.
