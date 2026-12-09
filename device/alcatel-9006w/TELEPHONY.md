# 9006W r21 modem, Phone and audio integration

The normal Alcatel target builds an ARM32 MSM8916 kernel from the same selected
upstream source as J36 and includes actual QRTR, rmtfs and ModemManager
userspace. The native Phone application uses a restricted D-Bus broker for real
SIM, call and SMS operations. The apps image also includes Wi-Fi services and
an ALSA media route. None of these new physical radio/audio operations has yet
been validated on the user's tablet.

## Compiled and packaged components

| Layer | Included implementation | Readiness requirement |
| --- | --- | --- |
| Modem lifecycle | Upstream Q6V5 MSS, SCM, SMEM, SMP2P, SMSM and remoteproc | The tablet's firmware must accept its matching MBA/modem files. |
| Radio control | QRTR SMD, qrtr-ns, real ModemManager/QMI libraries | A running modem must expose its actual QMI services. |
| Remote filesystem | Kernel RMTFS memory plus real rmtfs process | Service14 must appear in the QRTR registry before modem startup. |
| SIM and messaging | ModemManager APIs, native Phone UI and broker | Unique modem/SIM, correct unlock state and exposed capability. |
| Voice call control | Create/start, answer, hangup, DTMF and real call state | Firmware/carrier voice support; no call is placed on app startup. |
| Media audio | QDSP6 transport, captured internal MSM8916/PM8916 codecs, ALSA PCM and mixer setup | Running modem/DSP and the exact Diamond-Pixi7 sound card. |
| Cellular packet transport | BAM-DMUX and networking kernel components | This source delivery does not implement an APN/mobile-data connection UI. |

`kernel-build-manifest.json` records linked drivers; `application-runtime.json`
records the real userspace package closure and compiled helper/Xbox client.
`diamond-build.json` sets `telephony_userspace_included=true` while keeping
hardware radio/audio validation false. The normal target never substitutes the
old vendor kernel. The separately named diagnostic target remains a recovery
image using the user's original stock kernel.

## Firmware and private modem state

The firmware loader validates the live GPT and the capture-bound modem/persist
partition geometry before mounting those sources read-only. It exposes only
allowlisted matching `mba.mbn`, `modem.mdt` and split modem files, with WCNSS
firmware/calibration handled separately. Imported donor NV is not selected as
a fallback when the tablet's calibration is absent.

Before starting the modem, the service manager creates bounded private copies
of modemst1, modemst2, fsg and fsc in the prepared Diamond data directory.
Existing valid private copies are preserved so modem updates are retained.
The original radio/calibration partitions are never written by this path.
The actual QRTR service registration is checked before the kernel is asked
to start the modem processor.

During shutdown, the manager confirms the modem has stopped while rmtfs is
still running, then terminates and reaps the owned services before unmounting
their data. An unconfirmed modem or process stop reports an error and preserves
the required service/storage resources for an explicit retry.

## What Phone does

The UI shows the actual modem state, carrier, signal, calls and stored messages.
It validates D-Bus object ownership before answering or ending a call. SIM PIN
entry is allowed only for the corresponding PIN lock and is never retried
automatically. SMS sends use Create followed by Send exactly once. Back closes
the Phone window but does not end a carrier call; the title-bar call indicator
returns to the active call. Hang up is explicit.

Phone and Wi-Fi run as UID1000 and may call only the broker's bounded API.
Browser, Xbox, media and native games run as UID65534 and have no permission to
call that privileged API. Passwords/PINs/message contents are not command-line
arguments or public diagnostic-state fields.

## Remaining hardware and feature boundaries

The media mixer route is not a modem voice DSP route. Two-way cellular call
audio is not configured; the Phone app says so. A successful call-control API
request does not prove that either participant can hear audio. Modem boot,
SIM access, registration, voice signaling, SMS and media playback all need
actual tablet verification. Cellular APN/bearer setup is not exposed in this
revision. No emergency-calling behavior is claimed.

The r20 working-device log still shows an unavailable SCM EDL operation and
only CPU0 online after secure-firmware coldboot rejection. This release does
not override those firmware checks. Software EDL remains available only through
the separately inspected stock recovery path when its readiness checks pass.

For current runtime operation and battery/power behavior, read
[ALCATEL_RUNTIME_R21.md](../../ALCATEL_RUNTIME_R21.md). The historical downstream
RIL/configuration discussion remains in [TELEPHONY_VENDOR_R8.md](TELEPHONY_VENDOR_R8.md).

## Primary implementation references

- [ModemManager Voice API](https://www.freedesktop.org/software/ModemManager/api/latest/gdbus-org.freedesktop.ModemManager1.Modem.Voice.html)
- [ModemManager Call API](https://www.freedesktop.org/software/ModemManager/api/latest/gdbus-org.freedesktop.ModemManager1.Call.html)
- [ModemManager Messaging API](https://www.freedesktop.org/software/ModemManager/api/latest/gdbus-org.freedesktop.ModemManager1.Modem.Messaging.html)
- [Upstream rmtfs](https://github.com/linux-msm/rmtfs)
- [Upstream QRTR tools](https://github.com/linux-msm/qrtr)
- [Upstream Q6V5 MSS driver](https://git.kernel.org/pub/scm/linux/kernel/git/stable/linux.git/tree/drivers/remoteproc/qcom_q6v5_mss.c?h=linux-6.12.y)
